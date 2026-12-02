"""分库 schema 契约：catalog 必须带上 person_fact 与 person_mention.origin。

打包/发布走 `wk.split.build`：它按 `CATALOG_TABLES` 逐表复制，列由 `_copy_table`
按源库 `PRAGMA table_info` 自动带过去。所以新增表必须进 CATALOG_TABLES，否则
WorkBuddy 分库版里 `person --facts` 与 `verify` 禁述会静默失效。
"""
from __future__ import annotations

import pathlib
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

from wk import db, person, split  # noqa: E402


class TestCatalogTables(unittest.TestCase):
    def test_person_fact_in_catalog(self) -> None:
        self.assertIn("person_fact", split.CATALOG_TABLES)

    def test_person_tables_in_catalog(self) -> None:
        for table in ("person", "person_mention", "person_alias", "emperor"):
            self.assertIn(table, split.CATALOG_TABLES)


class TestCopyTable(unittest.TestCase):
    def test_copy_carries_origin_column(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            src = pathlib.Path(tmp) / "src.db"
            dst = pathlib.Path(tmp) / "dst.db"
            s = db.open_db(src)
            db.create_schema(s)
            s.execute("INSERT INTO person(name,is_extra) VALUES('岳飞',0)")
            s.execute("INSERT INTO person_fact(name,born,died,identity,aliases,titles,"
                      "anchors,banned,source) VALUES('岳飞',1103,1142,'字鹏举','[]','[]',"
                      "'[]','[]','岳飞.md')")
            s.execute("INSERT INTO person_mention(person_id,volume_id,line,is_primary,origin) "
                      "VALUES(1,1,NULL,1,'index')")
            s.commit()

            c = db.open_db(dst)          # 分库产物是空库：表由 _copy_table 直接建
            c.execute("ATTACH DATABASE ? AS src", (str(src),))
            for table in ("person", "person_fact", "person_mention"):
                split._copy_table(c, "src", table)
            c.commit()

            fact = c.execute("SELECT name,born,died FROM person_fact").fetchone()
            self.assertEqual((fact["name"], fact["born"], fact["died"]), ("岳飞", 1103, 1142))
            cols = {r[1] for r in c.execute("PRAGMA table_info(person_mention)")}
            self.assertIn("origin", cols)
            origin = c.execute("SELECT origin FROM person_mention").fetchone()[0]
            self.assertEqual(origin, "index")
            c.close()
            s.close()


class TestBuildFromWalSource(unittest.TestCase):
    """源库停在 WAL 时 split 必须先收回 DELETE，否则书库切日志模式会 database is locked。"""

    def test_build_settles_wal_and_copies_facts(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            src = pathlib.Path(tmp) / "src.db"
            out = pathlib.Path(tmp) / "out"
            s = db.open_db(src)
            db.create_schema(s)
            s.execute("INSERT INTO book(id,code,title,folder,dynasty,era_from,era_to) "
                      "VALUES(1,'测试书','测试书','测试书','测试',1,2)")
            s.execute(
                "INSERT INTO volume(id,book_id,juan,juan_label,category,title,path,"
                "line_count,sha256,canonical) VALUES(1,1,'卷一','卷一','列传','卷一',"
                "'测试书/卷一.md',3,'x',1)")
            s.execute("INSERT INTO passage(volume_id,seq,line_start,line_end,kind,"
                      "confidence,raw,char_len) VALUES(1,1,1,1,'原文',1.0,'岳飞字鹏举。',6)")
            s.execute("INSERT INTO person(name,courtesy,is_extra,source) "
                      "VALUES('岳飞','鹏举',0,'02-人物字号索引')")
            s.execute("INSERT INTO person_mention(person_id,volume_id,line,is_primary,origin) "
                      "VALUES(1,1,NULL,1,'index')")
            s.execute("INSERT INTO person_fact(name,born,died,identity,aliases,titles,"
                      "anchors,banned,source) VALUES('岳飞',1103,1142,'字鹏举','[]','[]',"
                      "'[]','[]','岳飞.md')")
            s.commit()
            s.execute("PRAGMA journal_mode=WAL")     # 模拟"跑过测试、库停在 WAL"的现场
            s.commit()
            s.close()

            rep = split.build(src, out)
            self.assertEqual(rep.books, 1)
            c = db.open_db(out / "catalog.db", readonly=True)
            try:
                self.assertEqual(
                    c.execute("SELECT COUNT(*) FROM person_fact").fetchone()[0], 1)
                origin = c.execute("SELECT origin FROM person_mention").fetchone()[0]
                self.assertEqual(origin, "index")
                self.assertEqual(person.locate(c, "岳飞")["mentions"][0]["book"], "测试书")
            finally:
                c.close()
            probe = db.open_db(src, readonly=True)
            try:
                self.assertEqual(probe.execute("PRAGMA journal_mode").fetchone()[0], "delete")
            finally:
                probe.close()


if __name__ == "__main__":
    unittest.main()
