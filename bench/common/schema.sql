PRAGMA page_size=4096;
CREATE TABLE records(id INTEGER PRIMARY KEY,artist TEXT NOT NULL,title TEXT NOT NULL,edition TEXT NOT NULL,duration INTEGER NOT NULL,tags INTEGER NOT NULL);
CREATE INDEX record_artist ON records(artist,id);
CREATE VIRTUAL TABLE search USING fts5(artist,title,content='records',content_rowid='id');
CREATE TABLE imported(k TEXT PRIMARY KEY NOT NULL) WITHOUT ROWID;
