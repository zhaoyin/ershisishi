"""wk.entities / wk.person 的真实全库回归。

为什么要复制一份临时库：`entities.load()` 会 DELETE + 重写 person 四张表，直接跑在
`data/wenku.db` 上会污染别人正在用/正在统计的全量库。因此这里只从现成库把
`book` + `volume` 两张结构表复制进临时库（`entities.load` 与 `person.locate` 只依赖
这两张表＋四张人物表），再在临时库里灌索引——卷号、路径、跳过量都与全量库一致，
全量断言（persons/mentions 计数）同样成立。

`data/wenku.db` 由别的流程构建，可能还没建好：先等最多 2 分钟（`WK_TEST_WAIT` 秒），
仍不可用就现场用 `tools/wenku.py build` 建一份到临时目录。
"""
from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

from wk import db, entities, person  # noqa: E402

SOURCE_DB = Path(os.environ.get("WK_TEST_DB") or (ROOT / "data" / "wenku.db"))
SOURCES = ROOT / "sources"
WAIT = float(os.environ.get("WK_TEST_WAIT", "120"))

_TMPDIR: tempfile.TemporaryDirectory | None = None
CONN: sqlite3.Connection
COUNTS: dict[str, int] = {}
INFO: dict[str, dict] = {}
FULL = False          # 库里是否 4408 卷齐全（否则单人断言无意义，跳过）


# ------------------------------------------------------------------ 环境准备


def _volume_count(path: Path) -> int:
    if not path.exists():
        return -1
    try:
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        try:
            return int(conn.execute("SELECT COUNT(*) FROM volume").fetchone()[0])
        finally:
            conn.close()
    except sqlite3.Error:
        return -1


def _wait_source() -> Path | None:
    t0 = time.time()
    while True:
        if _volume_count(SOURCE_DB) > 0:
            return SOURCE_DB
        if time.time() - t0 >= WAIT:
            return None
        time.sleep(5)


def _build_fallback() -> Path:
    """现场建库（只在 data/wenku.db 不可用时走）：book/volume 与全量一致。"""
    assert _TMPDIR is not None
    dst = Path(_TMPDIR.name) / "fallback.db"
    subprocess.run(
        [sys.executable, str(ROOT / "tools" / "wenku.py"), "build",
         "--corpus", str(ROOT / "corpus"), "--db", str(dst)],
        check=True, capture_output=True, text=True,
    )
    return dst


def _slim_copy(src: Path, dst: Path) -> None:
    """把真实库的 book/volume 结构表复制进临时库（不含 passage，快且够用）。"""
    s = sqlite3.connect(f"file:{src}?mode=ro", uri=True)
    try:
        inner = db.open_db(dst)
        db.create_schema(inner)
        books = s.execute(
            "SELECT id,code,title,folder,dynasty,era_from,era_to FROM book").fetchall()
        vols = s.execute(
            "SELECT id,book_id,juan,juan_label,category,title,path,line_count,"
            "sha256,canonical,variant_of FROM volume").fetchall()
        inner.executemany(
            "INSERT INTO book(id,code,title,folder,dynasty,era_from,era_to) "
            "VALUES(?,?,?,?,?,?,?)", books)
        inner.executemany(
            "INSERT INTO volume(id,book_id,juan,juan_label,category,title,path,"
            "line_count,sha256,canonical,variant_of) VALUES(?,?,?,?,?,?,?,?,?,?,?)", vols)
        inner.commit()
        inner.close()
    finally:
        s.close()


def setUpModule() -> None:
    global _TMPDIR, CONN, COUNTS, INFO, FULL
    _TMPDIR = tempfile.TemporaryDirectory(prefix="wk-entities-")
    src = _wait_source()
    if src is None:
        _build_fallback.__doc__ = "data/wenku.db 不可用，现场 build 一份"
        src = _build_fallback()
    dst = Path(_TMPDIR.name) / "wk-entities.db"
    _slim_copy(src, dst)

    CONN = db.open_db(dst)
    FULL = CONN.execute("SELECT COUNT(*) FROM volume").fetchone()[0] >= 4000
    COUNTS = entities.load(CONN, SOURCES)
    # 幂等：再灌一次，四张表行数必须一模一样
    COUNTS_AGAIN = entities.load(CONN, SOURCES)
    if COUNTS_AGAIN != COUNTS:
        raise AssertionError(f"load() 非幂等：{COUNTS} vs {COUNTS_AGAIN}")
    for name in ("苏轼", "张居正", "李密", "李自成", "秦始皇"):
        INFO[name] = person.locate(CONN, name)


def tearDownModule() -> None:
    global _TMPDIR
    try:
        CONN.close()
    except Exception:
        pass
    if _TMPDIR is not None:
        _TMPDIR.cleanup()
        _TMPDIR = None


def _require_full(case: unittest.TestCase) -> None:
    if not FULL:
        case.skipTest("全量库未就绪（卷数 < 4000），跳过单人断言")


# ------------------------------------------------------------------ 断言


class TestPersonLocate(unittest.TestCase):
    def test_01_sushi(self) -> None:
        """苏轼：字子瞻，本传在宋史卷三百三十八。"""
        _require_full(self)
        info = INFO["苏轼"]
        self.assertTrue(info["exists"])
        self.assertEqual(info["courtesy"], "子瞻")
        self.assertIsNotNone(info["primary"])
        self.assertEqual(info["primary"]["book"], "宋史")
        self.assertIn("三百三十八", info["primary"]["juan"])
        self.assertTrue(info["primary"]["path"].startswith("20宋史文白/"))

    def test_02_zhang_juzheng(self) -> None:
        """张居正：本传在明史，路径是 corpus 内 POSIX 相对路径。"""
        _require_full(self)
        info = INFO["张居正"]
        self.assertTrue(info["exists"])
        self.assertEqual(info["courtesy"], "叔大")
        self.assertEqual(info["primary"]["book"], "明史")
        self.assertTrue(info["primary"]["path"].startswith("24明史文白/"))

    def test_03_limi_same_name_not_merged(self) -> None:
        """李密：晋·李密（令伯）与隋·李密（玄邃）是两行，且互相列为同名异人。"""
        _require_full(self)
        info = INFO["李密"]
        self.assertTrue(info["exists"])
        self.assertGreaterEqual(len(info["persons"]), 2)
        courtesies = {p["courtesy"] for p in info["persons"]}
        self.assertIn("令伯", courtesies)          # 晋·李密
        self.assertIn("玄邃", courtesies)          # 隋·李密
        self.assertGreaterEqual(len(info["same_name"]), 2)
        # 同名行确实落成不同的 person.id（没有被并成一行）
        ids = {p["id"] for p in info["persons"]}
        self.assertEqual(len(ids), len(info["persons"]))
        dup = CONN.execute(
            "SELECT COUNT(*) FROM person WHERE name='李密' AND duplicate_of IS NOT NULL"
        ).fetchone()[0]
        self.assertGreaterEqual(dup, 1)

    def test_04_li_zicheng_absent_with_hint(self) -> None:
        """李自成：02/03 本就不收他，不得抛异常，hint 指向全文检索。"""
        info = INFO["李自成"]
        self.assertIs(info["exists"], False)
        self.assertIsNone(info["primary"])
        self.assertEqual(info["persons"], [])
        self.assertTrue(info["hint"])
        self.assertIn("全文检索", info["hint"])
        self.assertIn("search", info["hint"])

    def test_05_render_text(self) -> None:
        """render() 人读文本含「本传」与「字：」。"""
        _require_full(self)
        text = person.render(INFO["苏轼"])
        self.assertIn("本传", text)
        self.assertIn("字：", text)
        self.assertIn("苏轼", text)
        self.assertIn("子瞻", text)
        # 未立目的人也能渲染（给提示，不抛异常）
        absent = person.render(INFO["李自成"])
        self.assertIn("李自成", absent)
        self.assertIn("全文检索", absent)

    def test_06_full_counts(self) -> None:
        """全量口径：person ≥ 24000、mention ≥ 200000、alias/emperor 非空。

        mention 的 250000 这个数是按「03 列出的路径 169,661 ＋ 被『…另N卷』截断的
        85,556 卷」估的；被截断的卷在索引文件里没有路径，映射不到 volume_id（该列
        NOT NULL），所以真正能入库的只有列出的路径——跨同名异人分摊后实测 208,927 行。
        因此按可入库口径断言，并单独断言截断量，把缺口钉在数据源而非解析逻辑上。
        """
        _require_full(self)
        self.assertGreaterEqual(COUNTS["persons"], 24000, f"counts={COUNTS}")
        self.assertGreaterEqual(COUNTS["mentions"], 200000, f"counts={COUNTS}")
        self.assertGreaterEqual(entities.LAST_STATS["mention_truncated_juan"], 80000,
                                "03 的『…另N卷』截断量异常，缺口归因不再成立")
        self.assertGreater(COUNTS["aliases"], 0)
        self.assertGreater(COUNTS["emperors"], 200)

    def test_08_mention_origin_and_corpus_skip(self) -> None:
        """瘦库（只复制 book/volume）没有 passage：正文重建跳过，origin 列照样建好。

        全库回归（岳飞/苏轼/诸葛亮 卷数、origin 分布）在 tests/test_mentions_rebuild.py。
        """
        cols = {r[1] for r in CONN.execute("PRAGMA table_info(person_mention)")}
        self.assertIn("origin", cols)
        self.assertEqual(COUNTS.get("mentions_corpus"), 0)
        self.assertEqual(entities.LAST_STATS["mention_corpus_pairs"], 0)
        self.assertEqual(entities.LAST_STATS["scan_seconds"], 0)
        self.assertGreater(entities.LAST_STATS["mention_index_pairs"], 100000)
        # 03 的两条统计已经写进 meta，瘦库也能读到（便于 doctor 报口径）
        meta = {r["key"]: r["value"] for r in CONN.execute(
            "SELECT key,value FROM meta WHERE key LIKE 'mentions.%'")}
        self.assertIn("mentions.index_rows", meta)
        self.assertIn("mentions.truncated", meta)

    def test_07_emperor(self) -> None:
        """帝王：07 本纪索引立了 emperor，personal_name/年号/路径都在。"""
        if not FULL:
            self.skipTest("全量库未就绪（卷数 < 4000）")
        info = INFO["秦始皇"]
        self.assertTrue(info["exists"])
        self.assertIsNotNone(info["emperor"])
        self.assertEqual(info["emperor"]["personal_name"], "赵政")
        self.assertIn("史记", info["emperor"]["path"])
        self.assertGreater(COUNTS["emperors"], 200)


if __name__ == "__main__":
    unittest.main(verbosity=2)
