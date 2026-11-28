"""cases / tables / indexes 模块：案件出处、表卷可用性、卷名与政权／缺陷。

三条硬口径都在这里钉住：
- 案件「出处」必须拆成多条 citation（一份案件索引里有一行到多段《书·卷》引用）；
- 表卷「占位」卷**没有表体**，`render()` 必须写出「不得编造条目」，且不得含表内人名；
- `juan_title`／`dynasty_rule`／`corpus_defect` 与 05／00／06 三份索引的实测行数一致。

重库断言走 skipUnless（库没建完或正被别的进程写入时跳过），纯格式断言不依赖数据库。
"""
from __future__ import annotations

import os
import sqlite3
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

from wk import cases, db, indexes, tables  # noqa: E402

SOURCES = ROOT / "sources"
DB_PATH = Path(os.environ.get("HQ_DB") or (ROOT / "data" / "wenku.db"))

# 功臣世表里确有的人物；占位卷的渲染里一个都不许出现（不许编造表内条目）
TABLE_NAMES = ("徐达", "常遇春", "蓝玉", "汤和", "张玉", "李文忠")

PLACEHOLDER = {
    "book_code": "明史", "juan": "卷一百七", "title": "功臣世表三", "status": "占位",
    "note": '正文仅"（表略）/（略）"，表体与序文均无；表体见 06 机读稿 224册',
    "path": "24明史文白/现代文/107_卷一百七·表第八.md", "ocr_no": "224", "pdf_volume": None,
}
TEXT_ONLY = {
    "book_code": "史记", "juan": "卷十七", "title": "汉兴以来诸侯王年表第五", "status": "仅文字",
    "note": "有序文/说明文字，但无表格本体（表体未电子化）；表体见 06 机读稿 003册",
    "path": "01史记文白/现代文/017_卷十七·汉兴以来诸侯王年表第五_文白对照.md",
    "ocr_no": "003", "pdf_volume": None,
}
WITH_TABLE = {
    "book_code": "清史稿", "juan": "卷一百七十七", "title": "军机大臣年表二", "status": "有表体",
    "note": "文本式年表（逐年条目），可检索",
    "path": "26清史稿文白/现代文/177_卷一百七十七·表十七.md", "ocr_no": None, "pdf_volume": None,
}


# ---------------------------------------------------------------- 无库断言
class TableRenderTest(unittest.TestCase):
    """render() 的措辞是铁律的一部分：占位卷必须写明「无表体，不得编造条目」。"""

    def test_placeholder_render_forbids_inventing(self):
        text = tables.render(PLACEHOLDER)
        self.assertIn("不得编造条目", text)
        self.assertIn("无表体", text)
        self.assertIn("明史", text)
        self.assertIn("卷一百七", text)
        for name in TABLE_NAMES:
            self.assertNotIn(name, text, "占位卷渲染不得出现表内人名（等于编造）")

    def test_text_only_render_warns(self):
        text = tables.render(TEXT_ONLY)
        self.assertIn("不得编造条目", text)
        self.assertIn("无表格本体", text)

    def test_with_table_render_points_to_body(self):
        text = tables.render(WITH_TABLE)
        self.assertIn("有表体", text)
        self.assertNotIn("无表体", text)
        self.assertIn("26清史稿文白/现代文/177_卷一百七十七·表十七.md", text)

    def test_missing_render(self):
        text = tables.render({"status": "未收录"})
        self.assertIn("未收录", text)
        self.assertIn("不得编造条目", text)


class PathAndParseTest(unittest.TestCase):
    """路径换算与出处拆分：索引是 Windows 写法，库里是 POSIX，转换必须可逆且不留残渣。"""

    def test_to_posix_roundtrip(self):
        raw = "24明史文白\\现代文\\131_卷一百三十一_顾时_文白.md"
        self.assertEqual(indexes.to_posix(raw), "24明史文白/现代文/131_卷一百三十一_顾时_文白.md")
        self.assertEqual(indexes.to_windows(indexes.to_posix(raw)), raw)
        self.assertEqual(indexes.to_posix("./data/00资治通鉴/唐纪/a.md"), "00资治通鉴/唐纪/a.md")

    def test_index_file_accepts_three_forms(self):
        for base in (ROOT, SOURCES, SOURCES / "indexes"):
            self.assertTrue(indexes.index_file(base, "05-卷名总表.md").is_file(), base)

    def test_parse_citations_skips_unknown_path(self):
        vols = {"24明史文白/现代文/131_卷一百三十一_顾时_文白.md": {"vid": 1}}
        source = ("《明史·卷一百三十一·顾时》24明史文白\\现代文\\131_卷一百三十一_顾时_文白.md:121"
                  "「…练兵。」（原文）；"
                  "《明史·卷九百》24明史文白\\现代文\\900_不存在.md:7「…」（译文）")
        cits, skipped = cases.parse_citations(source, vols)
        self.assertEqual(len(cits), 1)
        self.assertEqual(skipped, 1)
        book, juan, path, line, quote, kind = cits[0]
        self.assertEqual((book, juan, line, kind), ("明史", "卷一百三十一·顾时", 121, "原文"))
        self.assertEqual(path, "24明史文白/现代文/131_卷一百三十一_顾时_文白.md")

    def test_citation_without_kind_marker_is_ignored(self):
        cits, skipped = cases.parse_citations("《明史·卷三》x.md:1「…」", {})
        self.assertEqual((cits, skipped), ([], 0))


class IndexesLoadHermeticTest(unittest.TestCase):
    """内存库 + 最小索引：4 列「主题速查」段不算卷目，路径查不到的行跳过并计数。"""

    def test_load_minimal_indexes(self):
        import tempfile

        conn = sqlite3.connect(":memory:")
        conn.row_factory = sqlite3.Row          # 与 db.open_db 一致
        db.create_schema(conn)
        conn.execute("INSERT INTO book(id,code,title,folder,dynasty) VALUES(1,'明史文白','明史','24明史文白',NULL)")
        conn.execute(
            """INSERT INTO volume(id,book_id,juan,title,path,line_count,sha256,canonical)
               VALUES(1,1,'卷一百','某篇','24明史文白/现代文/100_某篇.md',20,'x',1)""")
        with tempfile.TemporaryDirectory() as tmp:
            idx = Path(tmp) / "indexes"
            idx.mkdir()
            (idx / "00-目录索引.md").write_text(
                "| 序号 | 书名 | **朝代（政权）** | 文件夹 | 子目录 | 文件数 | 命名 | 覆盖 |\n"
                "| --- | --- | --- | --- | --- | --- | --- | --- |\n"
                "| 24 | 明史 | **明** 1368–1644／朱 | `24明史文白` | `现代文` | 1 | x | y |\n",
                "utf-8")
            (idx / "05-卷名总表.md").write_text(
                "# 主题速查\n"
                "24明史文白｜卷一百｜列传｜某篇\n"                       # 4 列，无路径
                "# 全部卷目\n"
                "24明史文白｜卷一百｜列传｜某篇（含：甲、乙）｜24明史文白\\现代文\\100_某篇.md\n"
                "24明史文白｜卷九百｜列传｜不存在｜24明史文白\\现代文\\900_不存在.md\n",
                "utf-8")
            (idx / "06-表卷与原件索引.md").write_text("", "utf-8")
            got = indexes.load(conn, Path(tmp))
        self.assertEqual(got["juan_title"], 1)
        self.assertEqual(got["dynasty_rule"], 12)
        self.assertEqual(got["corpus_defect"], 1)            # 只登记「三国志 卷四」
        self.assertEqual(db.get_meta(conn, "indexes.juan_title_skipped"), "1")
        row = conn.execute("SELECT * FROM juan_title").fetchone()
        self.assertEqual((row["book_code"], row["juan"], row["note"]), ("明史", "卷一百", "甲、乙"))
        dynasty = conn.execute("SELECT dynasty FROM book WHERE id=1").fetchone()[0]
        self.assertIn("明 1368", dynasty)                    # 回填时洗掉 ** 标记
        conn.close()


# ---------------------------------------------------------------- 全库断言
_STATE: dict[str, object] = {"conn": None, "why": "", "tables": 0, "cases": 0, "indexes": {}}


def full_conn() -> sqlite3.Connection:
    conn = _STATE["conn"]
    if isinstance(conn, sqlite3.Connection):
        return conn
    if _STATE["why"]:
        raise unittest.SkipTest(str(_STATE["why"]))
    why = ""
    try:
        if not DB_PATH.is_file():
            why = "全库不存在：%s" % DB_PATH
        else:
            conn = db.open_db(DB_PATH)
            volumes = conn.execute("SELECT count(*) FROM volume").fetchone()[0]
            if volumes < 4000:
                why = "全库未建完（volume=%d < 4000）" % volumes
            else:
                conn.execute("BEGIN IMMEDIATE")     # 构建/enrich 正在进行时这里会抛 locked
                conn.rollback()
                # 先 tables 再 indexes：顺便验证 indexes 的表卷缺陷汇总能读到 table_volume
                _STATE["tables"] = tables.load(conn, SOURCES)
                _STATE["cases"] = cases.load(conn, SOURCES)
                _STATE["indexes"] = indexes.load(conn, SOURCES)
                _STATE["conn"] = conn
                return conn
    except sqlite3.Error as exc:
        why = "全库暂不可写（可能正在 build/enrich）：%s" % exc
    _STATE["why"] = why
    raise unittest.SkipTest(why)


class CaseLoadTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.conn = full_conn()

    def test_load_counts(self):
        self.assertEqual(_STATE["cases"], 254)
        self.assertEqual(self.conn.execute("SELECT count(*) FROM case_rec").fetchone()[0], 254)
        self.assertEqual(
            self.conn.execute("SELECT count(*) FROM case_citation").fetchone()[0], 504)
        self.assertEqual(db.get_meta(self.conn, "cases.citation_skipped"), "0")

    def test_every_citation_points_at_a_volume(self):
        orphan = self.conn.execute(
            "SELECT count(*) FROM case_citation c LEFT JOIN volume v ON v.path=c.path "
            "WHERE v.id IS NULL").fetchone()[0]
        self.assertEqual(orphan, 0)

    def test_find_huweiyong(self):
        rows = cases.find(self.conn, "胡惟庸案")
        self.assertTrue(rows)
        self.assertEqual(rows[0]["name"], "胡惟庸案")
        cits = rows[0]["citations"]
        self.assertTrue(cits, "案件必须有出处引用")
        self.assertEqual(cits[0]["book_code"], "明史")
        self.assertIn(cits[0]["quote_kind"], ("原文", "译文"))
        self.assertTrue(cits[0]["path"].endswith(".md"))
        self.assertGreater(cits[0]["line"], 0)

    def test_find_fenshu_kongru(self):
        rows = cases.find(self.conn, "焚书坑儒")
        self.assertTrue(rows)
        cits = rows[0]["citations"]
        self.assertGreaterEqual(len(cits), 2)
        for c in cits:
            self.assertIn(c["quote_kind"], ("原文", "译文"))
            self.assertTrue(c["quote"])
            self.assertTrue(c["juan"])

    def test_find_missing(self):
        self.assertEqual(cases.find(self.conn, "不存在的案子"), [])

    def test_load_is_idempotent(self):
        before = self.conn.execute("SELECT count(*) FROM case_citation").fetchone()[0]
        self.assertEqual(cases.load(self.conn, SOURCES), 254)
        after = self.conn.execute("SELECT count(*) FROM case_citation").fetchone()[0]
        self.assertEqual(before, after)


class TableLoadTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.conn = full_conn()

    def test_load_counts(self):
        self.assertEqual(_STATE["tables"], 166)
        self.assertEqual(self.conn.execute("SELECT count(*) FROM table_volume").fetchone()[0], 166)
        self.assertEqual(self.conn.execute("SELECT count(*) FROM ocr_volume").fetchone()[0], 38)

    def test_status_distribution(self):
        got = dict(self.conn.execute(
            "SELECT status,count(*) FROM table_volume GROUP BY status").fetchall())
        self.assertEqual(got, {"有表体": 2, "仅文字": 12, "占位": 123, "极短": 29})

    def test_status_with_table(self):
        info = tables.status(self.conn, "清史稿", "卷一百七十七")
        self.assertEqual(info["status"], "有表体")
        self.assertEqual(info["book_code"], "清史稿")
        self.assertIn("军机大臣年表", info["title"])
        self.assertTrue(info["path"].endswith(".md"))

    def test_status_placeholder_forbids_inventing(self):
        info = tables.status(self.conn, "明史", "卷一百七")
        self.assertEqual(info["status"], "占位")
        self.assertEqual(info["ocr"]["no"], "224")
        self.assertIn("明史", info["ocr"]["pdf_volume"])
        text = tables.render(info)
        self.assertIn("不得编造条目", text)
        for name in TABLE_NAMES:
            self.assertNotIn(name, text)

    def test_status_nanming_shilu_not_table(self):
        self.assertEqual(tables.status(self.conn, "明史", "卷四十七"), {"status": "未收录"})
        self.assertEqual(tables.status(self.conn, "无此书", "卷一"), {"status": "未收录"})

    def test_status_accepts_folder_or_code(self):
        for name in ("26清史稿文白", "清史稿文白", "清史稿"):
            self.assertEqual(tables.status(self.conn, name, "卷一百七十七")["status"], "有表体")

    def test_case_status_render_never_raises(self):
        self.assertIn("未收录", tables.render(tables.status(self.conn, "明史", "卷四十七")))


class IndexLoadTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.conn = full_conn()

    def test_counts(self):
        counts = _STATE["indexes"]
        self.assertGreaterEqual(counts["juan_title"], 4300)
        self.assertGreaterEqual(counts["dynasty_rule"], 11)
        self.assertGreaterEqual(counts["corpus_defect"], 1)
        self.assertEqual(counts["juan_title"],
                         self.conn.execute("SELECT count(*) FROM juan_title").fetchone()[0])
        self.assertEqual(counts["juan_title"], 4408)      # 05「全部卷目」一行一卷
        self.assertEqual(self.conn.execute("SELECT count(*) FROM juan_title").fetchone()[0], 4408)

    def test_juan_title_rows(self):
        row = self.conn.execute(
            "SELECT * FROM juan_title WHERE book_code='明史' AND juan='卷三百九'").fetchone()
        self.assertIsNotNone(row)
        self.assertIn("流贼", row["title"])
        self.assertEqual(row["category"], "列传")
        note = self.conn.execute(
            "SELECT note FROM juan_title WHERE note IS NOT NULL LIMIT 1").fetchone()
        self.assertIsNotNone(note, "「（含：…）」应拆进 note 供查询")

    def test_dynasty_rules(self):
        names = {r[0] for r in self.conn.execute("SELECT name FROM dynasty_rule")}
        self.assertIn("宋·刘宋", names)
        self.assertIn("宋·赵宋", names)
        self.assertGreaterEqual(len(names), 11)
        row = self.conn.execute("SELECT * FROM dynasty_rule WHERE name='宋·刘宋'").fetchone()
        self.assertEqual(row["regime"], "刘宋")
        self.assertIn("06宋书文白", row["books"])
        self.assertIn("元嘉", row["anchors"])

    def test_book_dynasty_backfilled_clean(self):
        dirty = self.conn.execute(
            "SELECT count(*) FROM book WHERE dynasty LIKE '%*%' OR dynasty LIKE '%`%'"
        ).fetchone()[0]
        self.assertEqual(dirty, 0, "回填要洗掉 markdown 标记")
        row = self.conn.execute(
            "SELECT dynasty FROM book WHERE folder='03后汉书文白'").fetchone()
        self.assertIn("东汉", row["dynasty"])
        self.assertEqual(db.get_meta(self.conn, "indexes.book_dynasty_filled"), "27")

    def test_defects(self):
        mine = list(self.conn.execute(
            "SELECT * FROM corpus_defect WHERE kind IN ('正文错位','表卷不可用') ORDER BY id"))
        self.assertEqual(len(mine), 11)             # 1 条坏卷 + 10 部书各 1 条表卷汇总
        self.assertTrue(any(r["book_code"] == "三国志" and r["juan"] == "卷四" for r in mine))
        self.assertTrue(any(r["book_code"] == "明史" for r in mine))
        self.assertTrue(any(r["book_code"] == "清史稿" for r in mine))
        note = [r["note"] for r in mine if r["book_code"] == "明史"][0]
        self.assertIn("占位 13 卷", note)
        self.assertIn("不得编造条目", note)
        # 0 字节空卷由 ingest 登记（kind=空文件），本模块不重复写、也不删
        empties = self.conn.execute(
            "SELECT count(*) FROM corpus_defect WHERE kind='空文件'").fetchone()[0]
        self.assertEqual(empties, 19)
        # 重跑 indexes.load 不会把缺陷行翻倍
        before = self.conn.execute("SELECT count(*) FROM corpus_defect").fetchone()[0]
        indexes.load(self.conn, SOURCES)
        self.assertEqual(
            self.conn.execute("SELECT count(*) FROM corpus_defect").fetchone()[0], before)

    def test_table_stats_fallback_matches_table_volume(self):
        """table_volume 未载入时（enrich 里 indexes 先跑）缺陷汇总必须与载入后一致。"""
        vols = indexes.volume_index(self.conn)
        path = indexes.index_file(SOURCES, "06-表卷与原件索引.md")
        from_db = indexes.table_status_stats(self.conn, path, vols)
        try:
            self.conn.execute("DELETE FROM table_volume")
            from_index = indexes.table_status_stats(self.conn, path, vols)
        finally:
            tables.load(self.conn, SOURCES)         # 无论断言成败都恢复，别影响后续断言
        self.assertEqual(from_db, from_index)


def tearDownModule():
    conn = _STATE.get("conn")
    if isinstance(conn, sqlite3.Connection):
        conn.close()


if __name__ == "__main__":
    unittest.main()
