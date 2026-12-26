"""Online SQLite backup, independent audio copies and verified offline restore."""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sqlite3
import sys
import tempfile
import time
import uuid
from contextlib import closing, nullcontext
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from hashlib import sha256


DATABASE = 'hub.sqlite3'
MANIFEST = 'manifest.json'
SECRETS = 'server.env.fernet'
VERSION = 1
SNAPSHOT = re.compile(r'musichub-\d{8}T\d{6}Z-[0-9a-f]{12}')
AUDIO = re.compile(r'([0-9a-f]{2})/([0-9a-f]{64})\.(mp3|flac|wav|ogg|m4a|aac|opus)')


def readonly(path):
    return sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True,timeout=30)


def file_record(path,dest=None):
    digest=sha256()
    size=0
    if dest is not None:
        dest.parent.mkdir(parents=True,exist_ok=True)
    with path.open('rb') as source, (dest.open('xb') if dest is not None else nullcontext()) as target:
        for block in iter(lambda:source.read(1024*1024),b''):
            size+=len(block)
            digest.update(block)
            if target is not None:target.write(block)
        if target is not None:
            target.flush()
            os.fsync(target.fileno())
    return {'size':size,'sha256':digest.hexdigest()}


def safe_path(root,name):
    path=PurePosixPath(name)
    if (not path.parts or path.is_absolute() or path.as_posix()!=name or
            any(part in ('.','..') or ':' in part or '\\' in part or part.endswith(('.', ' ')) or
                (os.name=='nt' and Path(part).is_reserved()) for part in path.parts)):
        raise ValueError('Unsafe path in backup')
    result=root.joinpath(*path.parts)
    if result.resolve()!=result:
        raise ValueError('Backup path traverses a link')
    return result


def encryptor():
    try:
        from cryptography.fernet import Fernet
    except ImportError as error:
        raise ValueError('Install cryptography to back up or restore the encrypted server environment') from error
    key=os.environ.get('MUSICHUB_BACKUP_KEY')
    if not key:
        raise ValueError('Set MUSICHUB_BACKUP_KEY to the separate Fernet key')
    return Fernet(key.encode('ascii'))


def private_write(path,payload):
    with os.fdopen(os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600),'wb') as target:
        target.write(payload)
        target.flush()
        os.fsync(target.fileno())


def check_database(path):
    with closing(readonly(path)) as db:
        if db.execute('PRAGMA quick_check').fetchall()!=[('ok',)]:
            raise ValueError('Backup database failed SQLite quick_check')
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='settings'").fetchone():
            raise ValueError('Not a MusicHub database')


def create(data,destination,*,managed=None,original=None,secrets=None,keep=7):
    if type(keep) is not int or keep<1:
        raise ValueError('Retention must keep at least one snapshot')
    data=Path(data).resolve()
    destination=Path(destination).resolve()
    managed=Path(managed or data/'managed').resolve()
    original=Path(original).resolve() if original is not None else None
    if original is not None and (not original.is_dir() or destination.is_relative_to(original)):
        raise ValueError('The original audio directory must exist and not contain the backup destination')
    if destination.is_relative_to(data) or destination.is_relative_to(managed):
        raise ValueError('Choose a separate backup destination')
    if not (data/DATABASE).is_file():
        raise ValueError('MusicHub database does not exist')
    encrypted=None
    if secrets is not None:
        with Path(secrets).open('rb') as source:
            contents=source.read(1024*1024+1)
        if len(contents)>1024*1024:
            raise ValueError('Server environment exceeds one MiB')
        encrypted=encryptor().encrypt(contents)

    destination.mkdir(parents=True,exist_ok=True)
    stamp=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    final=destination/f'musichub-{stamp}-{uuid.uuid4().hex[:12]}'
    with (tempfile.TemporaryDirectory(prefix='.musichub-backup-',dir=destination) as temp,
          tempfile.TemporaryDirectory(prefix='musichub-sqlite-') as sqlite_temp):
        root=Path(temp)
        database=Path(sqlite_temp)/DATABASE
        index={}
        with closing(readonly(data/DATABASE)) as source, closing(sqlite3.connect(database)) as snapshot:
            source.backup(snapshot,pages=256,sleep=.05)
            snapshot.execute('PRAGMA journal_mode=DELETE')
            with snapshot:
                for ident,filename,expected in snapshot.execute('SELECT id,local_path,sha256 FROM tracks WHERE local_path IS NOT NULL'):
                    path=Path(filename)
                    if not path.is_absolute() or not path.is_relative_to(managed) or path.resolve()!=path:
                        raise ValueError('Managed audio path is outside the configured directory')
                    rel=path.relative_to(managed).as_posix()
                    match=AUDIO.fullmatch(rel)
                    if not match or match[1]!=str(expected)[:2] or match[2]!=expected or not path.is_file():
                        raise ValueError('Managed audio is missing or has an invalid name')
                    name='managed/'+rel
                    if name not in index:
                        index[name]=file_record(path,safe_path(root,name))
                    if index[name]['sha256']!=expected:
                        raise ValueError('Managed audio checksum mismatch')
                    snapshot.execute('UPDATE tracks SET local_path=? WHERE id=?',(rel,ident))
        check_database(database)
        index[DATABASE]=file_record(database,root/DATABASE)
        if original is not None:
            for current,dirs,files in os.walk(original):
                if any((Path(current)/name).is_symlink() for name in dirs):
                    raise ValueError('Original audio contains a directory link')
                for filename in files:
                    path=Path(current)/filename
                    if not path.is_file() or path.resolve()!=path:
                        raise ValueError('Original audio contains a link or special file')
                    name='original/'+path.relative_to(original).as_posix()
                    before=path.stat()
                    index[name]=file_record(path,safe_path(root,name))
                    after=path.stat()
                    if (before.st_size,before.st_mtime_ns)!=(after.st_size,after.st_mtime_ns):
                        raise ValueError('Original audio changed during backup')
        if encrypted is not None:
            private_write(root/SECRETS,encrypted)
            index[SECRETS]=file_record(root/SECRETS)
        private_write(root/MANIFEST,json.dumps({'version':VERSION,'files':index},ensure_ascii=False).encode('utf-8'))
        root.rename(final)

    snapshots=sorted((p for p in destination.iterdir() if SNAPSHOT.fullmatch(p.name) and p.is_dir() and
                       not p.is_symlink() and (p/MANIFEST).is_file()),key=lambda p:p.name,reverse=True)
    retained={final,*[p for p in snapshots if p!=final][:keep-1]}
    for old in snapshots:
        if old not in retained:
            try:
                read_index(old)
            except (OSError,ValueError):
                continue
            shutil.rmtree(old)
    return final


def read_index(snapshot):
    with safe_path(snapshot,MANIFEST).open(encoding='utf-8') as source:
        manifest=json.load(source)
    if not isinstance(manifest,dict):raise ValueError('Unrecognized backup manifest')
    entries=manifest.get('files')
    if manifest.get('version')!=VERSION or not isinstance(entries,dict) or DATABASE not in entries:
        raise ValueError('Unrecognized backup manifest')
    for name,record in entries.items():
        if name not in (DATABASE,SECRETS) and not name.startswith(('managed/','original/')):
            raise ValueError('Unexpected backup component')
        if (not isinstance(record,dict) or type(record.get('size')) is not int or record['size']<0 or
                not re.fullmatch('[0-9a-f]{64}',str(record.get('sha256','')))):
            raise ValueError('Invalid backup checksum record')
    return entries


def verify(snapshot):
    snapshot=Path(snapshot).resolve()
    for name,record in read_index(snapshot).items():
        if file_record(safe_path(snapshot,name))!=record:
            raise ValueError('Backup checksum mismatch: '+name)
    check_database(snapshot/DATABASE)


def restore(snapshot,target):
    snapshot=Path(snapshot).resolve()
    target=Path(target).absolute()
    if target.resolve()!=target or target.is_relative_to(snapshot) or (target.exists() and (not target.is_dir() or any(target.iterdir()))):
        raise ValueError('Restore requires a new or empty directory outside the backup')
    target.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.musichub-restore-',dir=target.parent) as temp:
        root=Path(temp)
        entries=read_index(snapshot)
        for name,record in entries.items():
            path=safe_path(snapshot,name)
            if name==SECRETS:
                if file_record(path)!=record:
                    raise ValueError('Encrypted environment checksum mismatch')
                cipher=encryptor()
                from cryptography.fernet import InvalidToken
                try:
                    if record['size']>2*1024*1024:raise ValueError('Encrypted environment exceeds size limit')
                    private_write(root/'server.env',cipher.decrypt(path.read_bytes()))
                except InvalidToken as error:
                    raise ValueError('Invalid backup key or encrypted environment') from error
            elif file_record(path,safe_path(root,name))!=record:
                raise ValueError('Backup checksum mismatch: '+name)
        check_database(root/DATABASE)
        with closing(sqlite3.connect(root/DATABASE)) as db, db:
            for ident,rel,expected in db.execute('SELECT id,local_path,sha256 FROM tracks WHERE local_path IS NOT NULL'):
                name='managed/'+rel
                if not AUDIO.fullmatch(rel) or entries.get(name,{}).get('sha256')!=expected:
                    raise ValueError('Database references missing managed audio')
                db.execute('UPDATE tracks SET local_path=? WHERE id=?',(str(safe_path(target,name)),ident))
            db.execute("UPDATE jobs SET status='needs_review',error='Interrupted by restore' WHERE status IN ('running','queued')")
            if db.execute("SELECT 1 FROM sqlite_master WHERE name='mh_upload'").fetchone():
                db.execute("UPDATE mh_upload SET status='expired' WHERE status IN ('created','receiving','validated','failed')")
            db.execute('DELETE FROM sync_stage')
        if target.exists():target.rmdir()
        root.rename(target)
    return target


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    sub=parser.add_subparsers(dest='command',required=True)
    create_command=sub.add_parser('create')
    create_command.add_argument('--data-dir',type=Path,required=True)
    create_command.add_argument('--destination',type=Path,required=True)
    create_command.add_argument('--managed-dir',type=Path)
    create_command.add_argument('--original-dir',type=Path)
    create_command.add_argument('--secrets-file',type=Path)
    create_command.add_argument('--keep',type=int,default=7)
    create_command.add_argument('--interval-hours',type=int,default=0,
                                help='Repeat in this process at the given interval after the first backup')
    sub.add_parser('verify').add_argument('snapshot',type=Path)
    restore_command=sub.add_parser('restore')
    restore_command.add_argument('snapshot',type=Path)
    restore_command.add_argument('--data-dir',type=Path,required=True)
    args=parser.parse_args()
    try:
        if args.command=='create':
            if args.interval_hours<0:raise ValueError('Backup interval must be positive or zero')
            while True:
                try:
                    print(create(args.data_dir,args.destination,managed=args.managed_dir,original=args.original_dir,
                                 secrets=args.secrets_file,keep=args.keep),flush=True)
                except (OSError,ValueError,sqlite3.Error) as error:
                    if not args.interval_hours:raise
                    print(f'Scheduled backup failed: {error}',file=sys.stderr,flush=True)
                if not args.interval_hours:break
                time.sleep(args.interval_hours*3600)
        elif args.command=='verify':
            verify(args.snapshot)
            print('Backup verified')
        else:print(restore(args.snapshot,args.data_dir))
    except (OSError,ValueError,sqlite3.Error) as error:
        parser.exit(1,f'Backup failed: {error}\n')
    except KeyboardInterrupt:
        return


if __name__=='__main__':
    main()
