#!/usr/bin/env python3
import argparse,csv,io,logging,os,sqlite3,subprocess,time
from pathlib import Path
from image_ocr import init,now

def parse_tsv(raw):
    lines={}; scores=[]
    for r in csv.DictReader(io.StringIO(raw),delimiter='\t'):
        t=(r.get('text') or '').strip()
        if not t: continue
        key=tuple(r[k] for k in ('page_num','block_num','par_num','line_num'))
        lines.setdefault(key,[]).append(t)
        try:
            c=float(r['conf'])
            if c>=0: scores.append(c)
        except (ValueError,TypeError): pass
    return '\n'.join(' '.join(v) for v in lines.values()),sum(scores)/len(scores) if scores else None

def work(db,lang):
    row=db.execute("SELECT message_id,image_hash,image_path,attempts FROM image_ocr WHERE ocr_status='queued' ORDER BY message_id LIMIT 1").fetchone()
    if not row:return False
    mid,h,path,attempts=row; start=time.monotonic()
    try:
        cached=db.execute("SELECT ocr_text,ocr_confidence,ocr_status FROM image_ocr WHERE image_hash=? AND ocr_status IN ('completed','low_confidence','no_text') AND message_id!=? LIMIT 1",(h,mid)).fetchone()
        if cached: text,conf,status=cached
        else:
            out=subprocess.run(['tesseract',path,'stdout','-l',lang,'--psm','3','tsv'],capture_output=True,text=True,timeout=60,check=True)
            text,conf=parse_tsv(out.stdout); status='no_text' if not text else ('low_confidence' if conf is None or conf<50 else 'completed')
        detail=''
    except Exception as exc:
        text,conf='',None; status='failed' if attempts+1>=3 else 'queued'; detail=str(exc)[:500]
    with db: db.execute('UPDATE image_ocr SET ocr_text=?,ocr_confidence=?,ocr_status=?,attempts=attempts+1,processing_ms=?,updated_at=?,detail=? WHERE message_id=?',(text,conf,status,round((time.monotonic()-start)*1000),now(),detail,mid))
    logging.info('message_id=%s status=%s',mid,status); return True

def main():
    p=argparse.ArgumentParser();p.add_argument('--db',type=Path,required=True);p.add_argument('--lang',default='chi_sim+eng');p.add_argument('--once',action='store_true');a=p.parse_args()
    os.umask(0o077);logging.basicConfig(level=logging.INFO);db=sqlite3.connect(a.db,timeout=15);init(db)
    while True:
        found=work(db,a.lang)
        if a.once:break
        time.sleep(2 if found else 10)
if __name__=='__main__':main()
