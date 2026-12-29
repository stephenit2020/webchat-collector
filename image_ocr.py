"""Capture only newly committed image rows that can be mapped to the newest view."""
import base64, hashlib, logging, os, time
from pathlib import Path
from retention_v22b import locked
from wechat_collector_v211 import items, lists, messages, now
LOG=logging.getLogger('wechat-collector')

def init(db):
    db.execute('PRAGMA busy_timeout=15000')
    db.executescript('''CREATE TABLE IF NOT EXISTS image_ocr (
      message_id INTEGER PRIMARY KEY, image_hash TEXT, image_path TEXT,
      ocr_text TEXT NOT NULL DEFAULT '', ocr_confidence REAL,
      ocr_status TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0,
      processing_ms INTEGER, updated_at TEXT NOT NULL, detail TEXT NOT NULL DEFAULT ''
    ); CREATE INDEX IF NOT EXISTS idx_image_ocr_status ON image_ocr(ocr_status,message_id);''')

def mark(db,mid,status,detail='',digest=None,path=None):
    with db:
        db.execute('''INSERT INTO image_ocr(message_id,image_hash,image_path,ocr_status,updated_at,detail)
        VALUES (?,?,?,?,?,?) ON CONFLICT(message_id) DO UPDATE SET image_hash=excluded.image_hash,
        image_path=excluded.image_path,ocr_status=excluded.ocr_status,updated_at=excluded.updated_at,detail=excluded.detail''',
        (mid,digest,str(path) if path else None,status,now(),detail))

def plan(current,newest,inserted):
    # The inserted sequence is exactly the suffix selected by the existing collector.
    # No content-only lookup of the generic string 图片.
    if not newest or not inserted or current[-len(newest):]!=newest or current[-len(inserted):]!=[t for _,t in inserted]: return {}
    return {len(newest)-len(inserted)+i:mid for i,(mid,t) in enumerate(inserted)
            if t.strip()=='图片' and len(newest)-len(inserted)+i>=0}

def tool(api,name,**args):
    return api.request('tool',{'name':name,'arguments':args})

def capture_one(api,group,wid,b,offset):
    before=api.request('desktop'); ids={w['id'] for w in before['windows']}; pid=None
    if before.get('focus')!=wid: raise RuntimeError('main window not focused')
    try:
        tool(api,'click',at=[b['x']+offset,b['y']+b['h']//2],count=2)
        for _ in range(6):
            time.sleep(.6); after=api.request('desktop')
            found=[w for w in after['windows'] if w['id'] not in ids and w.get('mapped',True) and w.get('focused') and str(w.get('app_id','')).lower()=='wechat']
            if len(found)==1: pid=found[0]['id']; break
        if pid is None: raise RuntimeError('no verified new preview; inspect UI')
        time.sleep(.6)
        raw=base64.b64decode(tool(api,'screenshot',window=pid)['image'],validate=True)
        if not raw.startswith(b'\x89PNG\r\n\x1a\n'): raise RuntimeError('invalid screenshot')
        return raw
    finally:
        if pid is not None:
            desk=api.request('desktop')
            if desk.get('focus')!=pid: raise RuntimeError('preview lost focus; inspect UI')
            tool(api,'key',keys='Escape'); time.sleep(.8)
            desk=api.request('desktop')
            if desk.get('focus')!=wid or any(w['id']==pid and w.get('mapped',True) for w in desk['windows']): raise RuntimeError('preview did not close')
            api.checked_tree(group,wid)

def capture_new(api,db,group,current,newest,inserted,status,folder,offset,limit):
    images=[mid for mid,t in inserted if t.strip()=='图片']
    if not images: return
    for mid in images: mark(db,mid,'not_captured','Outside verified newest view or capture budget')
    if not status.startswith(('overlap','initial')) or any(f in status for f in ('page_overlap_missing','restore_bottom_unverified','unread_banner','bottom_unverified')): return
    targets=plan(current,newest,inserted)
    if not targets: return
    folder.mkdir(mode=0o700,parents=True,exist_ok=True)
    w=api.window(); wid=w['id']; tree=api.checked_tree(group,wid)
    if messages(tree)!=newest: return
    for index,mid in list(targets.items())[:limit]:
        try:
            w=api.window(); tree=api.checked_tree(group,wid)
            if w['id']!=wid or not w.get('focused') or w.get('scale',1)!=1 or messages(tree)!=newest: raise RuntimeError('layout or chat changed')
            nodes=[n for n in items(tree,'消息') if isinstance(n.get('name'),str) and n['name'].strip()]
            n=nodes[index]; b=n.get('bounds'); area=lists(tree,'消息')[0].get('bounds')
            if not b or not area or not n.get('states',{}).get('showing') or not (0<offset<b['w']) or b['y']<area['y'] or b['y']+b['h']>area['y']+area['h'] or not area['x']<=b['x']+offset<area['x']+area['w']:
                mark(db,mid,'not_captured','Image row not fully visible'); continue
            raw=capture_one(api,group,wid,b,offset)
            digest=hashlib.sha256(raw).hexdigest(); path=folder/(digest+'.png')
            with locked(folder/'.retention.lock'):
                if not path.exists():
                    temp=path.with_suffix('.tmp'); temp.write_bytes(raw); os.replace(temp,path)
                mark(db,mid,'queued',digest=digest,path=path.resolve())
            LOG.info('%s: OCR queued message_id=%d',group,mid)
        except Exception as exc:
            mark(db,mid,'capture_failed',str(exc)); LOG.warning('%s: OCR capture stopped: %s',group,exc); break

