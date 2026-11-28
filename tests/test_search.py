"""两级检索测试：2 字词、3+ 字词、假阳性剔除、卷级路由。"""
from __future__ import annotations

import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

from wk import db, format, search  # noqa: E402

DB = ROOT / "data" / "wenku.db"


@unittest.skipUnless(DB.exists() and DB.stat().st_size > 50_000_000, "全库尚未构建")
class TestSearch(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.conn = db.open_db(DB, readonly=True)

    @classmethod
    def tearDownClass(cls):
        cls.conn.close()

    def test_two_char_name(self):
        evs = search.search(self.conn, "苏轼", limit=3)
        self.assertTrue(evs)
        self.assertIn("苏轼", evs[0].text)
        self.assertEqual(evs[0].kind, "原文")

    def test_three_char(self):
        evs = search.search(self.conn, "李自成", limit=5)
        self.assertTrue(any(e.book == "明史" for e in evs))
        self.assertTrue(any("李自成" in e.text for e in evs))

    def test_rare_four_char(self):
        evs = search.search(self.conn, "李继迁寨", limit=5)
        self.assertTrue(evs)
        self.assertTrue(all("李继迁寨" in e.text for e in evs))

    def test_traditional_query(self):
        simp = search.search(self.conn, "苏轼", limit=5)
        trad = search.search(self.conn, "蘇軾", limit=5)
        self.assertTrue(trad)
        self.assertTrue({e.path for e in simp} & {e.path for e in trad})

    def test_false_positive_filtered(self):
        evs = search.search(self.conn, "王安石的", limit=10)
        for e in evs:
            self.assertIn("王安石的", e.text)

    def test_book_filter(self):
        evs = search.search(self.conn, "李自成", book="明史", limit=5)
        self.assertTrue(evs)
        self.assertTrue(all(e.book == "明史" for e in evs))

    def test_candidate_volumes_nonempty(self):
        self.assertTrue(search.candidate_volumes(self.conn, "王安石"))

    def test_render_contract(self):
        evs = search.search(self.conn, "李自成", limit=2)
        out = format.render(evs, header="# test")
        self.assertIn("[E1] 《明史·", out)
        self.assertIn(" [原文]", out)


if __name__ == "__main__":
    unittest.main()
