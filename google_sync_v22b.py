#!/usr/bin/env python3
"""Opt-in rolling Sheets snapshot, then prune acknowledged expired local data."""
import argparse
import json
import logging
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

from google_sync_v22a import ROOT, SCOPES, HEAD, LOG_HEAD, identity, get_sheet, clean
from retention_v22b import connect, migrate, high_water, has_table, old_predicate, purge, clean_images, locked

OCR_HEAD=['message_id','group_name','collected_at_utc','image_hash','ocr_text','ocr_confidence','ocr_status','processing_ms','updated_at_utc','detail']
MAX_REQUEST_BYTES=2_000_000

def snapshot(db, cutoff, checkpoint):
    db.execute('BEGIN')
    try:
        high=high_water(db)
        if checkpoint<0 or checkpoint>high:
            raise RuntimeError('Remote checkpoint exceeds local ID high-water; review database identity')
        expired=[r[0] for r in db.execute('SELECT id FROM messages WHERE '+old_predicate(db),(cutoff,checkpoint))]
        expired_set=set(expired)
        messages=[r for r in db.execute('SELECT id,group_name,collected_at,content,sender,message_time,capture_status FROM messages ORDER BY id') if r[0] not in expired_set]
        ocr=[]
        if has_table(db,'image_ocr'):
            ocr=[r for r in db.execute("""SELECT o.message_id,m.group_name,m.collected_at,o.image_hash,o.ocr_text,o.ocr_confidence,o.ocr_status,o.processing_ms,o.updated_at,o.detail FROM image_ocr o JOIN messages m ON m.id=o.message_id ORDER BY o.message_id""") if r[0] not in expired_set]
        logs=db.execute('SELECT id,group_name,collected_at,visible_count,new_count,status FROM sync_log ORDER BY id DESC LIMIT 200').fetchall()
        health=[]
        for (group,) in db.execute('SELECT DISTINCT group_name FROM sync_log ORDER BY group_name'):
            last=db.execute('SELECT collected_at,status,new_count FROM sync_log WHERE group_name=? ORDER BY id DESC LIMIT 1',(group,)).fetchone()
            pending=db.execute('SELECT COUNT(*) FROM pending_captures WHERE group_name=? AND (julianday(last_seen)>=julianday(?) OR julianday(last_seen) IS NULL)',(group,cutoff)).fetchone()[0]
            health.append([group,*last,pending])
        db.commit()
        return high,messages,ocr,logs,health,expired
    except Exception:
        db.rollback()
        raise

def cell(x):
    if x is None or x=='': return {}
    if isinstance(x,(int,float)): return {'userEnteredValue':{'numberValue':x}}
    return {'userEnteredValue':{'stringValue':str(x)}}

def update_tab(ws, rows, cols):
    # updateCells clears unused values in its range. Grid stays compact; one atomic
    # spreadsheet batch includes all tabs and the checkpoint. No append/row-ID mapping.
    n=max(2,len(rows))
    return [
        {'updateSheetProperties':{'properties':{'sheetId':ws.id,'gridProperties':{'rowCount':n,'columnCount':max(cols,ws.col_count),'frozenRowCount':1}},'fields':'gridProperties(rowCount,columnCount,frozenRowCount)'}},
        {'updateCells':{'range':{'sheetId':ws.id,'startRowIndex':0,'endRowIndex':n,'startColumnIndex':0,'endColumnIndex':max(cols,ws.col_count)},'rows':[{'values':[cell(x) for x in clean(r)]} for r in rows],'fields':'userEnteredValue'}}
    ]

def validate_header(ws, header):
    first=ws.row_values(1)
    if first and first!=header:
        raise RuntimeError(f'{ws.title}: unexpected header; dedicated tabs required')

def run(book, db, source, cutoff, image_dir, cutoff_epoch, dry_run=False):
    status=get_sheet(book,'Status',250,5)
    messages=get_sheet(book,'Messages',1000,7)
    logs=get_sheet(book,'Sync_Log',201,6)
    ocr=get_sheet(book,'Image_OCR',1000,10)
    marker=status.acell('B2').value
    raw_checkpoint=status.acell('B3').value
    if marker!=source:
        if marker or raw_checkpoint or any(w.row_values(2) for w in (messages,logs,ocr)):
            raise RuntimeError('Spreadsheet source mismatch or existing unowned rows')
        checkpoint=0
    else:
        if raw_checkpoint in (None,''):
            raise RuntimeError('Missing remote checkpoint')
        checkpoint=int(raw_checkpoint)
    validate_header(messages,HEAD)
    validate_header(logs,LOG_HEAD)
    validate_header(ocr,OCR_HEAD)
    validate_header(status,['field','value'])
    high,rows,images,recent,health,expired=snapshot(db,cutoff,checkpoint)
    stamp=datetime.now(timezone.utc).isoformat(timespec='seconds')
    status_rows=[['field','value'],['source_id',source],['last_exported_id',high],
        ['last_sync_utc',stamp],['local_max_id',high],['backlog_id_range',0],
        ['notes','V2.2B compact rolling rows; collection times UTC; never run V2.2A sync on this sheet'],
        ['group_name','last_capture_utc','last_capture_status','last_new_count','pending_snapshots_total'],
        *health]
    requests=[]
    for ws, data, cols in [(messages,[HEAD,*rows],7),(ocr,[OCR_HEAD,*images],10),
                            (logs,[LOG_HEAD,*recent],6),(status,status_rows,5)]:
        requests.extend(update_tab(ws,data,cols))
    body={'requests':requests}
    if len(json.dumps(body,ensure_ascii=True).encode())>MAX_REQUEST_BYTES:
        raise RuntimeError('Rolling snapshot exceeds safe request size; no data deleted. Review retention/volume.')
    if dry_run: return len(rows),len(images),len(expired)
    book.batch_update(body)  # Google confirmation required before any local deletion
    count=purge(db,cutoff,checkpoint,expired)
    files=clean_images(db,image_dir,cutoff_epoch)
    logging.info('checkpoint=%d messages=%d ocr=%d expired_deleted=%d image_files_deleted=%d',high,len(rows),len(images),count,files)
    return len(rows),len(images),count

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--db',type=Path,default=ROOT/'data/wechat_live.db')
    p.add_argument('--image-dir',type=Path,default=None,help='Must match collector --ocr-dir')
    p.add_argument('--retention-hours',type=int,default=48)
    mode=p.add_mutually_exclusive_group(required=True)
    mode.add_argument('--migrate',action='store_true',help='Offline schema migration, no deletion')
    mode.add_argument('--dry-run',action='store_true',help='Local-only preview, no deletion or Google access')
    mode.add_argument('--apply',action='store_true',help='Actually sync and permanently purge expired data')
    a=p.parse_args()
    if a.retention_hours<1: p.error('retention-hours must be positive')
    os.umask(0o077)
    logging.basicConfig(level=logging.INFO,format='%(asctime)s %(levelname)s %(message)s')
    cutoff=datetime.now(timezone.utc)-timedelta(hours=a.retention_hours)
    image_dir=a.image_dir or a.db.parent/'ocr-images'
    with locked(a.db.with_name(a.db.name+'.sync-v22b.lock'),nonblocking=True):
        db=connect(a.db)
        try:
            if a.migrate:
                migrate(db)
                print('Migration OK; local ID high-water:',high_water(db))
            elif a.dry_run:
                high,rows,images,logs,health,expired=snapshot(db,cutoff.isoformat(),high_water(db))
                print(f'cutoff_utc={cutoff.isoformat()} high_water={high} retained_messages={len(rows)} expired_candidates_max={len(expired)} (actual depends on remote checkpoint)')
            else:
                import gspread
                client=gspread.service_account(filename=os.environ['GOOGLE_SERVICE_ACCOUNT_FILE'],scopes=SCOPES)
                client.set_timeout(60)
                book=client.open_by_key(os.environ['GOOGLE_SHEET_ID'])
                run(book,db,identity(a.db),cutoff.isoformat(),image_dir,cutoff.timestamp())
        finally:
            db.close()

if __name__=='__main__':
    main()
