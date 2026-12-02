"""人物出现索引重建：passage 存在时用正文补 03 的截断，瘦库（无 passage）优雅跳过。

P0-2 的口径：
- 03 索引里超过约 40 卷的条目被截断成「…另N卷」，截断的卷号在文件里不存在；
- 所以额外用 person 表 2–4 字姓名建 trie、扫一遍 passage，把真实出现的卷补进来；
- 每行 `person_mention.origin` 记 index/corpus/both；
- `is_primary` 仍以 03 的 ★ 为准，另补「person.book_code/juan 与卷一致即本传」。
"""
from __future__ import annotations

import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

from wk import db, entities, person  # noqa: E402

DB = ROOT / "data" / "wenku.db"
SOURCES = ROOT / "sources"


class TestCorpusRebuild(unittest.TestCase):
    """合成小库：一张书、两卷、两段正文，验证 origin 与 meta 统计。"""

    @classmethod
    def setUpClass(cls) -> None:
        import tempfile

        cls.tmp = tempfile.TemporaryDirectory(prefix="wk-mentions-")
        path = pathlib.Path(cls.tmp.name) / "synthetic.db"
        conn = db.open_db(path)
        db.create_schema(conn)
        conn.execute(
            "INSERT INTO book(id,code,title,folder,dynasty,era_from,era_to) "
            "VALUES(1,'测试书','测试书','测试书','测试',1,2)")
        for vid, juan in ((1, "卷一"), (2, "卷二")):
            conn.execute(
                "INSERT INTO volume(id,book_id,juan,juan_label,category,title,path,"
                "line_count,sha256,canonical) VALUES(?,?,?,?,?,?,?,?,?,1)",
                (vid, 1, juan, juan, "列传", juan, f"测试书/{juan}.md", 3, "x"))
        conn.executemany(
            "INSERT INTO passage(volume_id,seq,line_start,line_end,kind,confidence,raw,char_len)"
            " VALUES(?,?,?,?,?,?,?,?)",
            [(1, 1, 1, 1, "原文", 1.0, "岳飞字鹏举，相州汤阴人。", 12),
             (2, 1, 1, 1, "原文", 1.0, "李自成，米脂人。", 8)])
        conn.commit()
        cls.conn = conn
        cls.counts = entities.load(conn, SOURCES)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.conn.close()
        cls.tmp.cleanup()

    def test_origin_column_exists(self) -> None:
        cols = {r[1] for r in self.conn.execute("PRAGMA table_info(person_mention)")}
        self.assertIn("origin", cols)

    def test_corpus_pairs_added(self) -> None:
        """语料补充按 person 表的姓名扫：岳飞在册 → 补出「卷」；李自成不在册，靠 locate 兜底。"""
        self.assertGreaterEqual(self.counts["mentions_corpus"], 1)
        rows = self.conn.execute(
            "SELECT m.origin, COUNT(*) FROM person_mention m JOIN person p ON p.id=m.person_id "
            "WHERE p.name='岳飞' GROUP BY m.origin").fetchall()
        self.assertIn("corpus", {r[0] for r in rows})

    def test_meta_stats(self) -> None:
        meta = {r["key"]: r["value"] for r in self.conn.execute("SELECT key,value FROM meta")}
        self.assertEqual(int(meta["mentions.corpus_pairs"]), self.counts["mentions_corpus"])
        self.assertGreaterEqual(int(meta["mentions.corpus_pairs_total"]), 1)
        self.assertIn("mentions.index_rows", meta)

    def test_locate_uses_rebuilt_mentions(self) -> None:
        info = person.locate(self.conn, "岳飞")
        self.assertTrue(info["exists"])
        self.assertGreaterEqual(len(info["mentions"]), 1)
        self.assertEqual(info["mentions"][0]["book"], "测试书")

    def test_locate_fallback_on_corpus_only_person(self) -> None:
        """李自成不在 02/03，但正文命中 → locate 走兜底而不是只给 hint。"""
        info = person.locate(self.conn, "李自成")
        self.assertFalse(info["exists"])
        self.assertIsNotNone(info["fallback"])
        self.assertGreaterEqual(info["fallback"]["segments"], 1)
        self.assertEqual(info["fallback"]["examples"][0]["book"], "测试书")
        self.assertIn("全文命中", person.render(info))


@unittest.skipUnless(DB.exists() and DB.stat().st_size > 50_000_000, "全库尚未构建")
class TestRealMentions(unittest.TestCase):
    """全库回归：岳飞/苏轼/诸葛亮 的出现卷数必须与正文实测一致（03 截断已补）。"""

    @classmethod
    def setUpClass(cls) -> None:
        cls.conn = db.open_db(DB, readonly=True)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.conn.close()

    def _mentions(self, name: str) -> int:
        return len(person.locate(self.conn, name)["mentions"])

    def test_yuefei_volumes(self) -> None:
        n = self._mentions("岳飞")
        self.assertGreaterEqual(n, 64, f"岳飞出现卷补齐不足：{n}")
        self.assertLessEqual(n, 72, f"岳飞出现卷异常膨胀：{n}")

    def test_sushi_volumes(self) -> None:
        n = self._mentions("苏轼")
        self.assertGreaterEqual(n, 104, f"苏轼出现卷补齐不足：{n}")
        self.assertLessEqual(n, 114, f"苏轼出现卷异常膨胀：{n}")

    def test_zhugeliang_volumes(self) -> None:
        n = self._mentions("诸葛亮")
        self.assertGreaterEqual(n, 200, f"诸葛亮出现卷补齐不足：{n}")
        self.assertLessEqual(n, 212, f"诸葛亮出现卷异常膨胀：{n}")

    def test_origin_distribution(self) -> None:
        rows = dict(self.conn.execute(
            "SELECT origin, COUNT(*) FROM person_mention GROUP BY origin").fetchall())
        self.assertGreater(rows.get("corpus", 0), 0)
        self.assertGreater(rows.get("both", 0), 0)
        self.assertGreater(rows.get("index", 0), 0)

    def test_meta_rebuild_stats(self) -> None:
        meta = {r["key"]: r["value"] for r in self.conn.execute("SELECT key,value FROM meta")}
        self.assertGreater(int(meta["mentions.corpus_pairs"]), 100_000)
        self.assertGreater(int(meta["mentions.truncated"]), 1000)

    def test_lizicheng_fallback(self) -> None:
        info = person.locate(self.conn, "李自成")
        self.assertFalse(info["exists"])
        self.assertIsNotNone(info["fallback"])
        self.assertGreater(info["fallback"]["segments"], 10)
        self.assertEqual(info["fallback"]["examples"][0]["book"], "明史")
        self.assertIn("《明史·卷三百九》", person.render(info))


if __name__ == "__main__":
    unittest.main()
