"""零丢失审计测试：字节级重建 + 结构计数。"""
from __future__ import annotations

import pathlib
import sqlite3
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

from wk import audit, db  # noqa: E402

DB = ROOT / "data" / "wenku.db"
CORPUS = ROOT / "corpus"


@unittest.skipUnless(DB.exists() and DB.stat().st_size > 50_000_000, "全库尚未构建")
class TestZeroLoss(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.conn = db.open_db(DB, readonly=True)

    @classmethod
    def tearDownClass(cls):
        cls.conn.close()

    def test_rebuild_all_files(self):
        rep = audit.rebuild(self.conn, CORPUS)
        self.assertEqual(rep.mismatches, [])
        self.assertEqual(rep.files, 4408)
        self.assertEqual(rep.uncovered_lines, 0)

    def test_counts(self):
        c = audit.counts(self.conn)
        self.assertEqual(c.books, 27)
        self.assertEqual(c.volumes, 4408)
        self.assertEqual(c.canonical, 4391)   # 梁书 17 组 _译/_en 重复件
        self.assertEqual(c.variants, 17)
        self.assertGreater(c.passages, 500_000)

    def test_kind_share(self):
        rows = dict(
            self.conn.execute("SELECT kind, sum(char_len) FROM passage GROUP BY kind")
        )
        total = sum(rows.values())
        self.assertGreaterEqual(rows["原文"] / total, 0.55)
        self.assertGreaterEqual(rows["译文"] / total, 0.20)
        self.assertLessEqual(rows["待核"] / total, 0.15)

    def test_every_nonempty_volume_has_passage(self):
        n = self.conn.execute(
            "SELECT count(*) FROM volume v WHERE v.line_count > 1 AND NOT EXISTS "
            "(SELECT 1 FROM passage p WHERE p.volume_id=v.id)"
        ).fetchone()[0]
        self.assertEqual(n, 0)

    def test_empty_files_recorded_as_defects(self):
        empties = self.conn.execute("SELECT count(*) FROM volume WHERE line_count=1").fetchone()[0]
        self.assertEqual(empties, 19)
        defects = self.conn.execute(
            "SELECT count(*) FROM corpus_defect WHERE kind='空文件'"
        ).fetchone()[0]
        self.assertEqual(defects, 19)

    def test_manifest_and_build_meta(self):
        for key in ("schema_version", "build_id", "corpus_manifest", "passages"):
            self.assertTrue(db.get_meta(self.conn, key), key)

    def test_reference_docs_searchable(self):
        n = self.conn.execute("SELECT count(*) FROM reference_doc").fetchone()[0]
        self.assertGreaterEqual(n, 8)


if __name__ == "__main__":
    unittest.main()
