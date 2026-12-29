"""V2.2B retention helpers. Run migration with all writers stopped."""
import contextlib
import fcntl
import re
import sqlite3
from pathlib import Path

COLUMNS = ['id','group_name','content','collected_at','sender','message_time','capture_status']
HASH_FILE = re.compile(r'[0-9a-f]{64}\.(png|tmp)\Z')

@contextlib.contextmanager
def locked(path, nonblocking=False):
    path = Path(path)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with path.open('a') as f:
        fcntl.flock(f, fcntl.LOCK_EX | (fcntl.LOCK_NB if nonblocking else 0))
        yield

def connect(path):
    db = sqlite3.connect(Path(path).resolve().as_uri()+'?mode=rw', uri=True, timeout=30)
    db.execute('PRAGMA busy_timeout=30000')
    return db

def migrated(db):
    row = db.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='messages'").fetchone()
    return bool(row and 'AUTOINCREMENT' in row[0].upper())

def migrate(db):
    """Keep IDs, file identity and existing group anchors; no content deleted."""
    if migrated(db):
        return
    if [r[1] for r in db.execute('PRAGMA table_info(messages)')] != COLUMNS:
        raise RuntimeError('Unknown messages schema; refusing migration')
    if db.execute("SELECT 1 FROM sqlite_master WHERE tbl_name='messages' AND (type='trigger' OR (type='index' AND name!='idx_messages_group_time'))").fetchone():
        raise RuntimeError('Unexpected messages index/trigger; review manually')
    for (table,) in db.execute("SELECT name FROM sqlite_master WHERE type='table'"):
        if any(r[2]=='messages' for r in db.execute('PRAGMA foreign_key_list('+chr(34)+table.replace(chr(34),chr(34)*2)+chr(34)+')')):
            raise RuntimeError('Foreign key references messages; review manually')
    db.execute('BEGIN IMMEDIATE')
    try:
        db.execute("""CREATE TABLE messages_v22b_new (
            id INTEGER PRIMARY KEY AUTOINCREMENT, group_name TEXT NOT NULL,
            content TEXT NOT NULL, collected_at TEXT NOT NULL, sender TEXT,
            message_time TEXT, capture_status TEXT NOT NULL)""")
        db.execute('INSERT INTO messages_v22b_new SELECT * FROM messages')
        db.execute('DROP TABLE messages')
        db.execute('ALTER TABLE messages_v22b_new RENAME TO messages')
        db.execute('CREATE INDEX idx_messages_group_time ON messages(group_name,collected_at)')
        db.commit()
    except Exception:
        db.rollback()
        raise

def high_water(db):
    if not migrated(db):
        raise RuntimeError('Run --migrate with services stopped before retention')
    seq = db.execute("SELECT seq FROM sqlite_sequence WHERE name='messages'").fetchone()
    return max(seq[0] if seq else 0, db.execute('SELECT COALESCE(MAX(id),0) FROM messages').fetchone()[0])

def has_table(db, name):
    return bool(db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone())

def old_predicate(db):
    queued = " AND NOT EXISTS (SELECT 1 FROM image_ocr o WHERE o.message_id=messages.id AND o.ocr_status='queued')" if has_table(db,'image_ocr') else ''
    return "julianday(collected_at)<julianday(?) AND id<=?" + queued

def purge(db, cutoff, previous_checkpoint, expired_ids):
    """Delete only expired previously acknowledged rows, after remote success."""
    db.execute('BEGIN IMMEDIATE')
    try:
        db.execute("CREATE TEMP TABLE IF NOT EXISTS retention_expired(id INTEGER PRIMARY KEY)")
        db.execute("DELETE FROM retention_expired")
        db.executemany("INSERT INTO retention_expired VALUES (?)", ((i,) for i in expired_ids))
        predicate=old_predicate(db)+" AND id IN (SELECT id FROM retention_expired)"
        args=(cutoff,previous_checkpoint)
        count=db.execute('SELECT COUNT(*) FROM messages WHERE '+predicate,args).fetchone()[0]
        if has_table(db,'image_ocr'):
            db.execute('DELETE FROM image_ocr WHERE message_id IN (SELECT id FROM messages WHERE '+predicate+')',args)
        # Once OCR rows are removed, use explicit ID/age predicate BUT protect remaining queued rows.
        db.execute('DELETE FROM messages WHERE '+predicate,args)
        for table,col in [('pending_captures','last_seen'),('recovery_events','collected_at')]:
            if has_table(db,table):
                db.execute(f'DELETE FROM {table} WHERE julianday({col})<julianday(?)',(cutoff,))
        if has_table(db,'sync_log'):
            db.execute("""DELETE FROM sync_log WHERE julianday(collected_at)<julianday(?)
              AND id NOT IN (SELECT MAX(id) FROM sync_log GROUP BY group_name)""",(cutoff,))
        db.commit()
        return count
    except Exception:
        db.rollback()
        raise

def clean_images(db, folder, cutoff_epoch):
    """Caller and capture use same lock; only managed, unreferenced old files."""
    folder=Path(folder)
    if not folder.is_dir() or folder.is_symlink():
        return 0
    with locked(folder/'.retention.lock'):
        refs=set()
        if has_table(db,'image_ocr'):
            for h,p in db.execute('SELECT image_hash,image_path FROM image_ocr'):
                if h: refs.add(h+'.png')
                if p: refs.add(Path(p).name)
        count=0
        for p in folder.iterdir():
            if p.name in refs or not HASH_FILE.fullmatch(p.name) or p.is_symlink() or not p.is_file():
                continue
            if p.stat().st_mtime < cutoff_epoch:
                p.unlink()
                count+=1
        return count
