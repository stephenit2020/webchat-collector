import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import wechat_collector_v22a as collector
import image_ocr
import retention_v22b as retention
import google_sync_v22b as sync

OLD='2026-01-01T00:00:00+00:00'
NEW='2026-01-04T00:00:00+00:00'
CUT='2026-01-03T00:00:00+00:00'

class Sheet:
    def __init__(self,id,title,header,source=None,checkpoint=None):
        self.id=id; self.title=title; self.col_count=len(header)
        self.header=header; self.source=source; self.checkpoint=checkpoint
    def row_values(self,row): return self.header if row==1 else []
    def acell(self,cell):
        return type('Cell',(),{'value':self.source if cell=='B2' else self.checkpoint})()

class Book:
    def __init__(self,checkpoint='2',source='source',fail=False):
        self.sheets={name:Sheet(i,name,head,source,checkpoint) for i,(name,head) in enumerate([
            ('Status',['field','value']),('Messages',sync.HEAD),('Sync_Log',sync.LOG_HEAD),('Image_OCR',sync.OCR_HEAD)])}
        self.fail=fail; self.calls=[]
    def batch_update(self,body):
        self.calls.append(body)
        if self.fail: raise RuntimeError('simulated network failure')

class Tests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.folder=Path(self.tmp.name)
        self.db=collector.open_db(self.folder/'db')
        self.addCleanup(self.db.close)
        image_ocr.init(self.db)
    def add(self,ts=OLD,content='hello'):
        with self.db:
            return self.db.execute("INSERT INTO messages(group_name,content,collected_at,capture_status) VALUES ('test',?,?,'initial')",(content,ts)).lastrowid
    def ids(self): return [r[0] for r in self.db.execute('SELECT id FROM messages ORDER BY id')]
    def migrate(self): retention.migrate(self.db)
    def run_sync(self,book):
        with patch('google_sync_v22b.get_sheet',side_effect=lambda b,n,*args:b.sheets[n]):
            return sync.run(book,self.db,'source',CUT,self.folder,1767484800)
    def test_migration_preserves_id_and_anchor(self):
        self.add(); self.add()
        with self.db: self.db.execute("INSERT INTO group_state VALUES ('test','anchor')")
        self.migrate(); self.migrate()
        self.assertEqual(self.ids(),[1,2])
        self.assertEqual(self.db.execute('SELECT last_view FROM group_state').fetchone()[0],'anchor')
        self.assertEqual(retention.high_water(self.db),2)
        with self.db: self.db.execute('DELETE FROM messages')
        self.assertEqual(retention.high_water(self.db),2)
        self.assertEqual(self.add(),3)
    def test_expired_acknowledged_only(self):
        self.migrate(); self.add(); self.add(); self.add(NEW); self.add()
        book=Book()
        self.assertEqual(self.run_sync(book),(2,0,2))
        self.assertEqual(self.ids(),[3,4])
        self.assertEqual(len(book.calls),1)
        req=book.calls[0]['requests']
        self.assertEqual(len(req),8)
        msg=req[0]['updateSheetProperties']['properties']['gridProperties']
        # Status is last, Messages first.
        self.assertEqual(msg['rowCount'],3)
        self.assertEqual(req[-1]['updateCells']['rows'][2]['values'][1]['userEnteredValue']['numberValue'],4)
        self.run_sync(Book(checkpoint='4'))
        self.assertEqual(self.ids(),[3])
    def test_queued_ocr_retained(self):
        self.migrate(); mid=self.add(); image_ocr.mark(self.db,mid,'queued')
        self.run_sync(Book(checkpoint='1'))
        self.assertEqual(self.ids(),[mid])
        self.assertEqual(self.db.execute('SELECT count(*) FROM image_ocr').fetchone()[0],1)
    def test_network_failure_never_deletes(self):
        self.migrate(); self.add(); self.add()
        with self.assertRaisesRegex(RuntimeError,'network failure'): self.run_sync(Book(fail=True))
        self.assertEqual(self.ids(),[1,2])
    def test_wrong_source_and_ahead_checkpoint(self):
        self.migrate(); self.add()
        for book in (Book(source='other',checkpoint='1'),Book(checkpoint='99')):
            with self.assertRaises(RuntimeError): self.run_sync(book)
            self.assertFalse(book.calls)
        self.assertEqual(self.ids(),[1])
    def test_safe_image_cleanup(self):
        import os
        self.migrate()
        old=self.add(); fresh=self.add(NEW)
        digest='a'*64; shared=self.folder/(digest+'.png'); shared.write_bytes(b'test')
        orphan=self.folder/('b'*64+'.png'); orphan.write_bytes(b'test')
        other=self.folder/'other.png'; other.write_bytes(b'test')
        for p in (shared,orphan,other): os.utime(p,(1,1))
        image_ocr.mark(self.db,old,'completed',digest=digest,path=shared)
        image_ocr.mark(self.db,fresh,'completed',digest=digest,path=shared)
        self.run_sync(Book())
        self.assertTrue(shared.exists()); self.assertFalse(orphan.exists()); self.assertTrue(other.exists())
        self.assertEqual(self.db.execute('SELECT message_id FROM image_ocr').fetchall(),[(fresh,)])
    def test_empty_and_formula_literal(self):
        self.migrate(); mid=self.add(content='=1+2')
        self.run_sync(Book(checkpoint='0'))
        book=Book(checkpoint='0')
        self.run_sync(book)
        val=book.calls[0]['requests'][1]['updateCells']['rows'][1]['values'][3]
        self.assertEqual(val,{'userEnteredValue':{'stringValue':'=1+2'}})
        book=Book(checkpoint=str(mid)); self.run_sync(book)
        self.assertEqual(self.ids(),[])
        self.assertEqual(book.calls[0]['requests'][0]['updateSheetProperties']['properties']['gridProperties']['rowCount'],2)
        self.assertEqual(retention.high_water(self.db),mid)
    def test_unmigrated_refused(self):
        self.add()
        with self.assertRaisesRegex(RuntimeError,'migrate'): self.run_sync(Book(checkpoint='1'))
    def test_new_rows_during_sync_not_purged(self):
        self.migrate(); self.add()
        book=Book(checkpoint='1')
        orig=book.batch_update
        def concurrent(body):
            orig(body)
            self.add(OLD)
        book.batch_update=concurrent
        self.run_sync(book)
        self.assertEqual(self.ids(),[2])
    def test_oversize_refused(self):
        self.migrate(); self.add()
        book=Book(checkpoint='1')
        with patch('google_sync_v22b.MAX_REQUEST_BYTES',1):
            with self.assertRaisesRegex(RuntimeError,'request size'): self.run_sync(book)
        self.assertFalse(book.calls)
        self.assertEqual(self.ids(),[1])

if __name__=='__main__': unittest.main()
