#!/usr/bin/env python3
"""Export V2.1 SQLite messages to a dedicated Google Sheet. No UI interaction."""
import argparse, json, logging, os, sqlite3, uuid
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SCOPES = ['https://www.googleapis.com/auth/spreadsheets']
HEAD = ['id','group_name','collected_at_utc','content','sender','message_time','capture_status']
LOG_HEAD = ['id','group_name','collected_at_utc','visible_count','new_count','status']
GROUPS = []

def utc():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')

def identity(db_path):
    p = db_path.with_name(db_path.name + '.source.json')
    s = db_path.stat()
    fingerprint = [str(db_path.resolve()), s.st_dev, s.st_ino]
    if p.exists():
        data = json.loads(p.read_text())
        if data['file'] != fingerprint:
            raise RuntimeError('Source database replaced or moved; use a new spreadsheet and source identity after review.')
        return data['id']
    data = {'file': fingerprint, 'id': str(uuid.uuid4())}
    with p.open('x') as f:
        json.dump(data, f)
    return data['id']

def connect_db(path):
    db = sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True, timeout=15)
    db.execute('PRAGMA query_only=ON')
    return db

def snapshot(db, checkpoint, limit=2000):
    # Short consistent read transaction; release before contacting Google.
    db.execute('BEGIN')
    try:
        high = db.execute('SELECT COALESCE(MAX(id),0) FROM messages').fetchone()[0]
        if high < checkpoint:
            raise RuntimeError('Database maximum ID is below remote checkpoint; refusing to overwrite.')
        msgs = db.execute('SELECT id,group_name,collected_at,content,sender,message_time,capture_status FROM messages WHERE id>? ORDER BY id LIMIT ?', (checkpoint,limit)).fetchall()
        logs = db.execute('SELECT id,group_name,collected_at,visible_count,new_count,status FROM sync_log ORDER BY id DESC LIMIT 200').fetchall()
        health = []
        groups = sorted(set(GROUPS) | {r[0] for r in db.execute('SELECT DISTINCT group_name FROM sync_log')})
        for group in groups:
            last = db.execute('SELECT collected_at,status,new_count FROM sync_log WHERE group_name=? ORDER BY id DESC LIMIT 1',(group,)).fetchone() or ('','not_seen',0)
            pending = db.execute('SELECT COUNT(*) FROM pending_captures WHERE group_name=?',(group,)).fetchone()[0]
            health.append([group,*last,pending])
        db.commit()
        return high,msgs,logs,health
    except Exception:
        db.rollback(); raise

def clean(row):
    # RAW prevents formulas. Never silently truncate overlong messages.
    result = ['' if x is None else x for x in row]
    if any(isinstance(x,str) and len(x.encode('utf-16-le'))//2 > 50000 for x in result):
        raise ValueError('Cell exceeds 50,000 UTF-16 units; message remains local. Review before retry.')
    return result

def ensure_rows(ws,n):
    if ws.row_count < n:
        ws.resize(rows=max(n,ws.row_count+500))

def write(ws, cell, rows):
    ws.update(values=[clean(r) for r in rows], range_name=cell, raw=True)

def ensure_header(ws, head):
    first=ws.row_values(1)
    if not first:
        write(ws,'A1',[head]); ws.freeze(rows=1)
    elif first != head:
        raise RuntimeError(f'{ws.title}: unexpected header; use dedicated unmodified tabs')

def get_sheet(book,title,rows,cols):
    import gspread
    try:
        return book.worksheet(title)
    except gspread.WorksheetNotFound:
        return book.add_worksheet(title=title,rows=rows,cols=cols)

def run(book,db,source):
    status=get_sheet(book,'Status',250,5)
    messages=get_sheet(book,'Messages',1000,7)
    logs=get_sheet(book,'Sync_Log',201,6)
    marker=status.acell('B2').value
    if marker and marker != source:
        raise RuntimeError('Spreadsheet belongs to another source database; refusing to write')
    if not marker:
        if messages.row_values(2) or status.acell('B3').value:
            raise RuntimeError('Existing data without source identity; use a new spreadsheet')
        write(status,'A1',[['field','value'],['source_id',source],['last_exported_id',0]])
    checkpoint=int(status.acell('B3').value or 0)
    ensure_header(messages,HEAD); ensure_header(logs,LOG_HEAD)
    high,rows,recent,health=snapshot(db,checkpoint)
    # Each SQLite ID maps to a permanent row (ID + 1). Retrying a successful
    # write after network interruption overwrites the same cells, not appends.
    if rows:
        ensure_rows(messages,rows[-1][0]+1)
        chunk=[]; start=None; previous=None; size=0
        for row in rows:
            row=clean(row)
            n=len(json.dumps(row,ensure_ascii=False).encode())
            if chunk and (row[0]!=previous+1 or len(chunk)>=200 or size+n>500000):
                write(messages,f'A{start+1}',chunk); chunk=[]; size=0
            if not chunk: start=row[0]
            chunk.append(row); previous=row[0]; size+=n
        if chunk: write(messages,f'A{start+1}',chunk)
        checkpoint=rows[-1][0]
    # Sync_Log is a bounded rolling view; pending content stays local.
    ensure_rows(logs,201)
    write(logs,'A2',[list(r) for r in recent]+[['']*6 for _ in range(200-len(recent))])
    status_rows=[['field','value','','',''],['source_id',source,'','',''],['last_exported_id',checkpoint,'','',''],['last_sync_utc',utc(),'','',''],['local_max_id',high,'','',''],['backlog_id_range',high-checkpoint,'','',''],['notes','Pending captures are excluded; times are collection times, not message times.','','',''],['group_name','last_capture_utc','last_capture_status','last_new_count','pending_snapshots_total']]+health
    ensure_rows(status,max(250,len(status_rows)))
    write(status,'A1',status_rows)
    logging.info('exported=%d checkpoint=%d local_max_id=%d',len(rows),checkpoint,high)
    sync_ocr(book,db,checkpoint)

def sync_ocr(book,db,checkpoint):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='image_ocr'").fetchone(): return
    ws=get_sheet(book,'Image_OCR',1000,10)
    head=['message_id','group_name','collected_at_utc','image_hash','ocr_text','ocr_confidence','ocr_status','processing_ms','updated_at_utc','detail']
    ensure_header(ws,head)
    rows=db.execute("""SELECT o.message_id,m.group_name,m.collected_at,o.image_hash,o.ocr_text,o.ocr_confidence,o.ocr_status,o.processing_ms,o.updated_at,o.detail FROM image_ocr o JOIN messages m ON m.id=o.message_id WHERE o.message_id<=? ORDER BY o.message_id""",(checkpoint,)).fetchall()
    # Independent refresh, including OCR completed after original message export.
    # V2.2A deliberately retains all records; no deletion or checkpoint change.
    if rows:
        ensure_rows(ws,len(rows)+1)
        for i in range(0,len(rows),100): write(ws,f'A{i+2}',rows[i:i+100])
    logging.info('OCR rows refreshed=%d',len(rows))

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--db',type=Path,default=ROOT/'data/wechat_live.db')
    p.add_argument('--dry-run',action='store_true',help='Check SQLite only; no Google access')
    a=p.parse_args(); os.umask(0o077)
    logging.basicConfig(level=logging.INFO,format='%(asctime)s %(levelname)s %(message)s')
    with connect_db(a.db) as db:
        if a.dry_run:
            high,rows,logs,health=snapshot(db,0)
            print(f'local_max_id={high}; sample_batch={len(rows)}; recent_logs={len(logs)}')
            for h in health: print(*h,sep=' | ')
            return
        import gspread
        client=gspread.service_account(filename=os.environ['GOOGLE_SERVICE_ACCOUNT_FILE'],scopes=SCOPES)
        client.set_timeout(60)
        book=client.open_by_key(os.environ['GOOGLE_SHEET_ID'])
        run(book,db,identity(a.db))

if __name__=='__main__':
    main()
