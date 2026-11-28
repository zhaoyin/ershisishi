"""分库运行时（split catalog）与打包期数据定位的回归测试。

覆盖三类曾经真实出错、且都表现为"看似正常"的路径：

- 缓存里只有 `catalog.db` 时，不带 `--db` 应能找到它（首用默认路径）；
- 缺书不能静默变成「判定：无据」——必须抛 `DataNotReady`，让调用方按工具失败处理；
- 分库 `verify` 在缺书时不能回落到 catalog 去查引文（catalog 没有 passage 表，会抛 traceback）。

运行：python3 -m unittest tests.test_split_runtime -v
"""
from __future__ import annotations

import importlib.util
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

from wk import db  # noqa: E402
from wk import library as lib  # noqa: E402

DATA = ROOT / "dist" / "release" / "data"
CATALOG = DATA / "catalog.db"
MING = DATA / "book-25.db"          # book id 25 = 明史
BOOTSTRAP = ROOT / "platform" / "workbuddy" / "scripts" / "bootstrap.py"


def load_wenku():
    spec = importlib.util.spec_from_file_location("wenku_cli_under_test", ROOT / "tools" / "wenku.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def load_bootstrap():
    spec = importlib.util.spec_from_file_location("bootstrap_under_test", BOOTSTRAP)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@unittest.skipUnless(CATALOG.exists(), "分库产物尚未构建（dist/release/data）")
class CacheResolutionTests(unittest.TestCase):
    def test_resolve_db_finds_cached_catalog_without_explicit_path(self):
        wenku = load_wenku()
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            build = base / "cache" / "v9"
            build.mkdir(parents=True)
            (build / "catalog.db").write_bytes(b"")
            wenku.CACHE_ROOT = base / "cache"
            wenku.ROOT = base / "pkg"          # 包里没有 data/wenku.db
            self.assertEqual(wenku.resolve_db(None), build / "catalog.db")

    def test_resolve_db_accepts_directory(self):
        wenku = load_wenku()
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "catalog.db").write_bytes(b"")
            self.assertEqual(wenku.resolve_db(tmp), Path(tmp) / "catalog.db")


@unittest.skipUnless(CATALOG.exists(), "分库产物尚未构建（dist/release/data）")
class MissingBookTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = Path(self._tmp.name)
        (self.dir / "catalog.db").symlink_to(CATALOG)      # 有目录库、没有任何分卷库

    def test_search_raises_instead_of_claiming_no_evidence(self):
        library = lib.Library(self.dir / "catalog.db", auto_fetch=False)
        with self.assertRaises(lib.DataNotReady) as ctx:
            library.search("李自成")
        self.assertIn("book-25.db", ctx.exception.missing)        # 路由到明史，缺的正是它
        self.assertIn("无法判定「无据」", str(ctx.exception))
        self.assertIn("0/27", str(ctx.exception))                 # 覆盖不全也要说清楚

    def test_book_option_targets_that_book(self):
        library = lib.Library(self.dir / "catalog.db", auto_fetch=False)
        with self.assertRaises(lib.DataNotReady) as ctx:
            library.search("元嘉", book="宋书")
        self.assertEqual(ctx.exception.missing, ["book-7.db"])    # 宋书=book-7，不再乱路由

    def test_quote_without_book_citation_warns_instead_of_passing(self):
        library = lib.Library(self.dir / "catalog.db", auto_fetch=False)
        checks = library.verify("「李自成，米脂人，世居怀远堡李继迁寨。」")
        self.assertTrue(checks)
        self.assertEqual(checks[0]["status"], "WARN")
        self.assertIn("没写《书名》", checks[0]["detail"])

    def test_verify_degrades_to_warning_not_traceback(self):
        library = lib.Library(self.dir / "catalog.db", auto_fetch=False)
        checks = library.verify("《明史·卷三百九·流贼》：「李自成，米脂人，世居怀远堡李继迁寨。」")
        self.assertTrue(checks)
        self.assertTrue(all(c["status"] != "FAIL" for c in checks))
        self.assertTrue(any(c["category"] == "分库" and c["status"] == "WARN" for c in checks))

    def test_verify_without_citation_does_not_crash(self):
        library = lib.Library(self.dir / "catalog.db", auto_fetch=False)
        self.assertEqual(library.verify("这是一段没有引文的评论。"), [])


@unittest.skipUnless(MING.exists(), "分库产物尚未构建（dist/release/data）")
class PassageTests(unittest.TestCase):
    def test_passages_of_returns_window_text(self):
        conn = db.open_db(MING, readonly=True)
        row = conn.execute(
            "SELECT v.path, p.line_start, p.line_end FROM passage p "
            "JOIN volume v ON v.id = p.volume_id WHERE v.canonical = 1 LIMIT 1").fetchone()
        items = lib.passages_of(conn, row["path"], row["line_start"], row["line_end"], context=0)
        self.assertTrue(items)
        self.assertTrue(any(i["raw"] for i in items))

    def test_unknown_path_returns_empty(self):
        conn = db.open_db(MING, readonly=True)
        self.assertEqual(lib.passages_of(conn, "没这卷.md", 1, 5), [])


class BootstrapManifestTests(unittest.TestCase):
    def test_manifest_copied_into_data_dir(self):
        bootstrap = load_bootstrap()
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "sources.json"
            src.write_text(json.dumps({"build_id": "b1"}), encoding="utf-8")
            data = Path(tmp) / "data"
            data.mkdir()
            target = bootstrap.ensure_manifest(str(src), str(data))
            self.assertEqual(target, os.path.join(str(data), "sources.json"))
            self.assertEqual((data / "sources.json").read_text("utf-8"), '{"build_id": "b1"}')

    def test_missing_manifest_returns_none(self):
        bootstrap = load_bootstrap()
        with tempfile.TemporaryDirectory() as tmp:
            self.assertIsNone(
                bootstrap.ensure_manifest(str(Path(tmp) / "nope.json"), tmp))


if __name__ == "__main__":
    unittest.main()
