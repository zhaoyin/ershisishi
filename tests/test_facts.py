"""事实卡：解析、入 person_fact、生卒显示、禁述核验。

卡片口径见 `wk/facts.py`：`born: 0` 是「正史不载生年」（入库 NULL），公元前为负数；
`banned` 是 `正则 => 理由`，只在答案出现该人物（人名或 ≥3 字别名）时检查。
"""
from __future__ import annotations

import pathlib
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

from wk import db, facts, person, verify  # noqa: E402

CARD = """# 事实卡 · 测试人物

> 说明行不入库

aliases: 测试人物|测大|测试公
born: 0
died: -157
identity: 字某，某地人｜1·2
title_ok: 丞相|太尉
anchor: 365·5 字某，某地人
anchor: 1566 嘉靖四十五年 上疏｜226·11
banned: (测试人物|测大).{0,6}谋反 => 本传无此记载｜365·117
banned: 精忠 => 传作「尽忠」｜365·115
banned: (未闭合 => 坏正则
"""


class TestParseCard(unittest.TestCase):
    def test_fields(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / "测试人物.md"
            path.write_text(CARD, "utf-8")
            rec, bad = facts.parse_card(path)
        self.assertEqual(rec["name"], "测试人物")
        self.assertIsNone(rec["born"])            # born: 0 ＝无下界
        self.assertEqual(rec["died"], -157)
        self.assertIn("字某", rec["identity"])
        self.assertEqual(rec["aliases"], ["测试人物", "测大", "测试公"])
        self.assertEqual(rec["titles"], ["丞相", "太尉"])
        self.assertEqual(len(rec["anchors"]), 2)
        self.assertEqual(rec["anchors"][0]["ref"], "365·5")
        self.assertEqual(rec["anchors"][1]["ref"], "226·11")   # 年份开头的条目取尾部定位
        self.assertEqual(len(rec["banned"]), 2)
        self.assertEqual(bad, 1)                  # 坏正则计数，不让整张卡失败

    def test_no_fact_keys(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / "空.md"
            path.write_text("# 只有标题\n\n随便一句话\n", "utf-8")
            rec, bad = facts.parse_card(path)
        self.assertIsNone(rec)
        self.assertEqual(bad, 0)


class TestLoadRuntime(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="wk-facts-")
        root = pathlib.Path(self.tmp.name)
        (root / "facts").mkdir()
        (root / "facts" / "测试人物.md").write_text(CARD, "utf-8")
        self.db_path = root / "facts.db"
        self.conn = db.open_db(self.db_path)
        db.create_schema(self.conn)
        self.conn.execute(
            "INSERT INTO person(name,courtesy,hao,is_extra,book_code,juan,source) "
            "VALUES('测试人物','某',NULL,0,'测试书','卷一','02-人物字号索引')")
        self.conn.commit()
        self.counts = facts.load(self.conn, root)

    def tearDown(self) -> None:
        self.conn.close()
        self.tmp.cleanup()

    def test_loaded_rows(self) -> None:
        self.assertEqual(self.counts["person_facts"], 1)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM person_fact").fetchone()[0], 1)
        meta = {r["key"]: r["value"] for r in self.conn.execute("SELECT key,value FROM meta")}
        self.assertEqual(meta["facts.cards"], "1")
        self.assertEqual(meta["facts.banned"], "2")
        self.assertEqual(meta["facts.banned_skipped"], "1")

    def test_person_born_died_backfilled(self) -> None:
        row = self.conn.execute(
            "SELECT born,died FROM person WHERE name='测试人物'").fetchone()
        self.assertIsNone(row["born"])            # born: 0 → 不写生年
        self.assertEqual(row["died"], -157)

    def test_get_and_display(self) -> None:
        fact = facts.get(self.conn, "测试人物")
        self.assertIsNotNone(fact)
        self.assertEqual(facts.lifespan(fact), "?–前157")
        info = person.locate(self.conn, "测试人物")
        self.assertIsNotNone(info["fact"])
        text = person.render(info)
        self.assertIn("生卒", text)
        self.assertIn("前157", text)
        expanded = person.render(info, expand=True)
        self.assertIn("别名", expanded)
        self.assertIn("锚点", expanded)
        self.assertIn("禁述", expanded)

    def test_triggers_ignore_short_alias(self) -> None:
        fact = facts.get(self.conn, "测试人物")
        self.assertIn("测试公", facts.triggers(fact))     # ≥3 字别名
        self.assertNotIn("测大", [t for t in facts.triggers(fact) if len(t) < 3])

    def test_banned_hits_require_name(self) -> None:
        self.assertTrue(facts.banned_hits(self.conn, "测试人物早年谋反"))
        self.assertTrue(facts.banned_hits(self.conn, "测试公精忠报国"))   # 别名触发
        self.assertEqual(facts.banned_hits(self.conn, "秦桧谋反"), [])    # 没出现该人 → 不报

    def test_verify_banned_fail(self) -> None:
        checks = verify.verify_text(self.conn, "测试人物早年谋反，被朝廷诛杀。")
        banned = [c for c in checks if c["category"] == "禁述"]
        self.assertTrue(banned)
        self.assertEqual(banned[0]["status"], "FAIL")
        self.assertIn("本传无此记载", banned[0]["detail"])
        ok, warn, fail = verify.summarize(checks)
        self.assertGreaterEqual(fail, 1)

    def test_banned_refuted_downgraded_to_warn(self) -> None:
        """「被诬谋反」是正确表述：同一句含翻案词时降级 WARN，不判 FAIL。"""
        for text in ("测试人物被诬谋反，事无实据。",
                     "所谓测试人物谋反纯属构陷。"):
            hits = facts.banned_hits(self.conn, text)
            self.assertTrue(hits)
            self.assertTrue(all(h["refuted"] for h in hits))
            checks = verify.verify_text(self.conn, text)
            banned = [c for c in checks if c["category"] == "禁述"]
            self.assertTrue(banned)
            self.assertEqual(banned[0]["status"], "WARN")
            self.assertIn("降级 WARN", banned[0]["detail"])
            _ok, _warn, fail = verify.summarize(checks)
            self.assertEqual(fail, 0)

    def test_verify_without_fact_table(self) -> None:
        """瘦库没有 person_fact：禁述维度不产生 check，也不报错。"""
        with tempfile.TemporaryDirectory() as tmp:
            conn = db.open_db(pathlib.Path(tmp) / "thin.db")
            db.create_schema(conn)
            conn.execute("DROP TABLE person_fact")
            self.assertEqual(verify.banned_checks(conn, "测试人物谋反"), [])
            conn.close()


@unittest.skipUnless((ROOT / "sources" / "facts").is_dir(), "仓库里没有事实卡")
class TestRealCards(unittest.TestCase):
    def test_all_cards_parse(self) -> None:
        cards = sorted((ROOT / "sources" / "facts").glob("*.md"))
        self.assertEqual(len(cards), 14)
        banned = 0
        for path in cards:
            rec, bad = facts.parse_card(path)
            self.assertIsNotNone(rec, path.name)
            self.assertEqual(bad, 0, f"{path.name} 有编不过的禁述正则")
            banned += len(rec["banned"])
        self.assertEqual(banned, 57)

    def test_yuefei_card(self) -> None:
        rec, _ = facts.parse_card(ROOT / "sources" / "facts" / "岳飞.md")
        self.assertEqual(rec["born"], 1103)
        self.assertEqual(rec["died"], 1142)
        self.assertIn("字鹏举", rec["identity"])
        self.assertEqual(len(rec["anchors"]), 19)
        self.assertEqual(len(rec["banned"]), 4)
        self.assertIn("精忠报国", [b["re"] for b in rec["banned"]])


if __name__ == "__main__":
    unittest.main()
