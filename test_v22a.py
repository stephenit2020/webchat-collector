import unittest,sqlite3,tempfile
from pathlib import Path
from unittest.mock import patch
import image_ocr as o
import ocr_worker as w
import wechat_collector_v22a as c
class Tests(unittest.TestCase):
 def test_mapping(self):
    self.assertEqual(o.plan(['a','图片','b','图片'],['b','图片'],[(1,'图片'),(2,'b'),(3,'图片')]),{1:3})
 def test_mismatch(self):
    self.assertEqual(o.plan(['a','图片'],['x','图片'],[(1,'图片')]),{})
 def test_insert(self):
    with tempfile.TemporaryDirectory() as d:
      db=c.open_db(Path(d)/'db'); o.init(db); ids=[]
      self.assertEqual(c.save_v2(db,'g',['a','图片'],[],True,['a','图片'],3,ids),(2,'initial'))
      self.assertEqual(ids,[(1,'a'),(2,'图片')]);db.close()
 def test_worker_cached(self):
    db=sqlite3.connect(':memory:');o.init(db);o.mark(db,1,'completed',digest='x');db.execute("UPDATE image_ocr SET ocr_text='test',ocr_confidence=90 WHERE message_id=1");db.commit();o.mark(db,2,'queued',digest='x',path='x')
    self.assertTrue(w.work(db,'eng'));self.assertEqual(db.execute('SELECT ocr_text,ocr_status FROM image_ocr WHERE message_id=2').fetchone(),('test','completed'))
 def test_worker_retries(self):
    db=sqlite3.connect(':memory:');o.init(db);o.mark(db,1,'queued',digest='x',path='x')
    with patch('ocr_worker.subprocess.run',side_effect=RuntimeError('test')):
      for _ in range(3): self.assertTrue(w.work(db,'eng'))
    self.assertEqual(db.execute('SELECT attempts,ocr_status FROM image_ocr').fetchone(),(3,'failed'))
 def test_tsv(self):
    self.assertEqual(w.parse_tsv('page_num\tblock_num\tpar_num\tline_num\tconf\ttext\n1\t1\t1\t1\t90\thello\n1\t1\t1\t1\t80\tworld\n'),('hello world',85))
if __name__=='__main__':unittest.main()
