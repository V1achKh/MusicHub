"""Indexed metadata for collection pages and incremental local matching."""
import json

from imports import normalized
from .store import decode_cursor, encode_cursor, stable


def install(c):
    c.executescript('''
        CREATE TABLE IF NOT EXISTS shelf_items(
            id TEXT PRIMARY KEY, external INTEGER NOT NULL, artist TEXT NOT NULL,
            title TEXT NOT NULL, album TEXT NOT NULL);
        CREATE INDEX IF NOT EXISTS shelf_artist ON shelf_items(artist,title,id);
        CREATE INDEX IF NOT EXISTS shelf_title ON shelf_items(title,artist,id);
        CREATE INDEX IF NOT EXISTS shelf_album ON shelf_items(album,artist,title,id);
        CREATE TABLE IF NOT EXISTS shelf_revision(id INTEGER PRIMARY KEY CHECK(id=1), value INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS shelf_local(id TEXT PRIMARY KEY, artist TEXT NOT NULL, title TEXT NOT NULL);
        CREATE INDEX IF NOT EXISTS shelf_local_name ON shelf_local(artist,title,id);
        CREATE TABLE IF NOT EXISTS shelf_dirty(artist TEXT NOT NULL,title TEXT NOT NULL,PRIMARY KEY(artist,title));
        CREATE INDEX IF NOT EXISTS im_source_page ON im_source(record_id,source);
    ''')
    imported = "SELECT id,0,mh_normalize(json_extract(data,'$.artist')),mh_normalize(json_extract(data,'$.title')),mh_normalize(json_extract(data,'$.album')) FROM im_record"
    external = 'SELECT id,1,mh_normalize(artist),mh_normalize(title),mh_normalize(album) FROM external_wishlist'
    c.execute('BEGIN IMMEDIATE')
    if c.execute('SELECT 1 FROM shelf_revision WHERE id=1').fetchone() is None:
        c.execute('INSERT INTO shelf_items '+imported)
        c.execute('INSERT INTO shelf_items '+external)
        c.execute('INSERT INTO shelf_local SELECT id,mh_normalize(artist),mh_normalize(title) FROM tracks WHERE available=1')
        c.execute('''INSERT OR IGNORE INTO shelf_dirty SELECT l.artist,l.title FROM shelf_local l
            WHERE EXISTS(SELECT 1 FROM shelf_items s WHERE s.artist=l.artist AND s.title=l.title AND s.external=0)''')
        c.execute('INSERT INTO shelf_revision VALUES(1,0)')

    revision = 'UPDATE shelf_revision SET value=value+1 WHERE id=1;'
    for table, projection in (('im_record',imported),('external_wishlist',external)):
        for event in ('INSERT','UPDATE','DELETE'):
            change = (f'DELETE FROM shelf_items WHERE id=old.id;' if event=='DELETE' else
                      f'INSERT OR REPLACE INTO shelf_items {projection} WHERE id=new.id;')
            c.execute(f'''CREATE TRIGGER IF NOT EXISTS shelf_{table}_{event} AFTER {event} ON {table}
                BEGIN {change} {revision} END''')
    for event in ('INSERT','UPDATE','DELETE'):
        c.execute(f'''CREATE TRIGGER IF NOT EXISTS shelf_source_{event} AFTER {event} ON im_source
            BEGIN {revision} END''')

    mark = '''INSERT OR IGNORE INTO shelf_dirty SELECT l.artist,l.title FROM shelf_local l
        WHERE l.id={ref}.id AND EXISTS(SELECT 1 FROM shelf_items s
        WHERE s.artist=l.artist AND s.title=l.title AND s.external=0);'''
    remove = mark.format(ref='old')+' DELETE FROM shelf_local WHERE id=old.id;'
    add = '''INSERT INTO shelf_local SELECT new.id,mh_normalize(new.artist),mh_normalize(new.title)
        WHERE new.available=1;'''+mark.format(ref='new')
    for event,body,when in (
        ('INSERT',add,''), ('DELETE',remove,''),
        ('UPDATE OF artist,title,album,duration,available',remove+add,
         'WHEN old.artist IS NOT new.artist OR old.title IS NOT new.title OR old.album IS NOT new.album '
         'OR old.duration IS NOT new.duration OR old.available IS NOT new.available'),
    ):
        c.execute(f'''CREATE TRIGGER IF NOT EXISTS shelf_track_{event.split()[0]} AFTER {event} ON tracks {when}
            BEGIN {body} END''')


SORT = {'artist':'s.artist,s.title,s.id','title':'s.title,s.artist,s.id','album':'s.album,s.artist,s.title,s.id'}
STATUS = {'available','wishlist','unmatched'}


def page(c, params, wishlist):
    limit = int(params.get('limit',50))
    sort = params.get('sort','artist')
    source = params.get('source','')
    status = params.get('status','')
    query = normalized(params.get('q'))
    if not 1<=limit<=100 or sort not in SORT or (status and status not in STATUS) or len(source)>100 or len(query)>200:
        raise ValueError('Invalid collection page options')
    version = c.execute('SELECT value FROM shelf_revision WHERE id=1').fetchone()[0]
    catalog = c.execute("SELECT value FROM settings WHERE key='catalog_version'").fetchone()
    signature = stable(wishlist,version,catalog[0] if catalog else '',sort,source,status,query)
    offset = decode_cursor(params.get('cursor',''),signature)
    filters = ['(s.external=1 OR EXISTS(SELECT 1 FROM im_source n WHERE n.record_id=s.id))']
    values = []
    if not wishlist:
        filters.append('s.external=0')
    if wishlist:
        filters.append('COALESCE(t.available,0)=0')
    if status:
        filters.append({'available':'t.available=1','wishlist':'s.external=0 AND COALESCE(t.available,0)=0',
                        'unmatched':'s.external=1'}[status])
    if source:
        filters.append('(e.source=? OR EXISTS(SELECT 1 FROM im_source n WHERE n.record_id=s.id AND n.source=?))')
        values.extend((source,source))
    if query:
        # A Unicode-normalized prefix range can use the three SQLite sort indexes.
        upper = query.rstrip(chr(0x10ffff))
        upper = upper[:-1]+chr(ord(upper[-1])+1) if upper else None
        clauses = []
        for name in ('artist','title','album'):
            clauses.append(f'(s.{name}>=? AND s.{name}<?)' if upper else f's.{name}>=?')
            values.extend((query,upper) if upper else (query,))
        filters.append('('+' OR '.join(clauses)+')')

    rows = c.execute('''SELECT s.id,s.external,r.data,r.localid,t.available,
            e.source,e.provider_id,e.title,e.artist,e.album,e.official_url,e.created
        FROM shelf_items s LEFT JOIN im_record r ON r.id=s.id LEFT JOIN tracks t ON t.id=r.localid
        LEFT JOIN external_wishlist e ON e.id=s.id WHERE '''+' AND '.join(filters)+
        ' ORDER BY '+SORT[sort]+' LIMIT ? OFFSET ?', [*values,limit+1,offset]).fetchall()
    ids = [r['id'] for r in rows[:limit] if not r['external']]
    sources, editions = {}, {}
    if ids:
        marks = ','.join('?' for _ in ids)
        for r in c.execute(f'SELECT DISTINCT record_id,source FROM im_source WHERE record_id IN ({marks}) ORDER BY source',ids):
            sources.setdefault(r['record_id'],[]).append(r['source'])
        for r in c.execute(f'SELECT record_id,data FROM im_release_entry WHERE record_id IN ({marks}) ORDER BY record_id,edition',ids):
            editions.setdefault(r['record_id'],[]).append(json.loads(r['data']))
    items = []
    for row in rows[:limit]:
        ident = row['id']
        if row['external']:
            fields = ('id','source','provider_id','title','artist','album','official_url','created')
            items.append(dict({k:row[k] for k in fields},sources=[row['source']],status='unmatched'))
        else:
            items.append(dict(json.loads(row['data']),id=ident,track_id=row['localid'],sources=sources[ident],
                              editions=editions.get(ident,[]),status='available' if row['available'] else 'wishlist'))
    return {'items':items,'next_cursor':encode_cursor(offset+limit,signature) if len(rows)>limit else None}
