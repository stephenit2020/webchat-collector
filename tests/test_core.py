import json
import tempfile
import unittest
from pathlib import Path

import wechat_collector_v21 as c
import google_sync as s


def node(role, name, children=None, **extra):
    return {'role': role, 'name': name, 'children': children or [], **extra}


class CollectorTests(unittest.TestCase):
    def test_synthetic_tree(self):
        tree = {'tree': node('window', 'WeChat', [
            node('list', '会话', [node('list item', '测试群\n摘要', states={'selected': True})]),
            node('list', '消息', [node('list item', 'synthetic one'), node('list item', 'synthetic two')]),
            node('button', '2条新消息')])}
        self.assertEqual(c.selected_group(tree), '测试群')
        self.assertEqual(c.messages(tree), ['synthetic one', 'synthetic two'])
        self.assertTrue(c.unread_banner(tree))

    def test_page_overlap(self):
        self.assertEqual(c.merge_pages(['a', 'b'], ['b', 'c']), ['a', 'b', 'c'])
        self.assertIsNone(c.merge_pages(['a'], ['c']))
        self.assertEqual(c.known_suffix(['a', 'b'], ['a', 'b', 'c']), (2, 2))
        self.assertEqual(c.known_suffix(['a'], ['a', 'a']), (None, 0))

    def test_storage_and_snapshot(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'test.db'
            db = c.open_db(path)
            try:
                self.assertEqual(c.save_v2(db, 'test', ['a', 'b'], [], True), (2, 'initial'))
                self.assertEqual(c.save_v2(db, 'test', ['a', 'b', 'c'], [], True), (1, 'overlap'))
                self.assertEqual(c.save_v2(db, 'test', ['a', 'b', 'c'], [], True), (0, 'overlap'))
                for _ in range(2):
                    self.assertEqual(c.save_v2(db, 'test', ['x', 'y'], ['anchor_missing'], True), (0, 'pending_gap+anchor_missing'))
                self.assertEqual(db.execute('SELECT COUNT(*), MAX(attempts) FROM pending_captures').fetchone(), (1, 2))
                self.assertEqual(json.loads(db.execute('SELECT last_view FROM group_state').fetchone()[0]), ['a', 'b', 'c'])
                self.assertEqual(c.save_v2(db, 'test', ['c', 'd'], ['bottom_unverified'], False), (0, 'deferred_bottom+bottom_unverified'))
                self.assertEqual(db.execute('SELECT COUNT(*) FROM messages').fetchone()[0], 3)
                self.assertEqual(c.save_v2(db, 'test', ['b', 'c', 'd'], [], True), (1, 'overlap'))
            finally:
                db.close()
            ro = s.connect_db(path)
            try:
                high, rows, logs, health = s.snapshot(ro, 2)
                self.assertEqual(high, 4)
                self.assertEqual([r[0] for r in rows], [3, 4])
                self.assertEqual(health[0][-1], 2)
                self.assertTrue(logs)
                self.assertEqual(s.snapshot(ro, 4)[1], [])
                with self.assertRaises(RuntimeError):
                    s.snapshot(ro, 5)
            finally:
                ro.close()
            self.assertEqual(s.identity(path), s.identity(path))

    def test_clean_values(self):
        self.assertEqual(s.clean([None, '=1+1', 3]), ['', '=1+1', 3])
        with self.assertRaises(ValueError):
            s.clean(['x' * 50001])


if __name__ == '__main__':
    unittest.main()
