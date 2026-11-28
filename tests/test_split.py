"""分库运行时测试：catalog 路由 + 按需打开分卷库。"""
from __future__ import annotations

import pathlib
import os
import subprocess
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

from wk import db, library  # noqa: E402

SPLIT = ROOT / "dist" / "release" / "data"
CATALOG = SPLIT / "catalog.db"


@unittest.skipUnless(CATALOG.exists(), "分库尚未构建（python3 tools/release.py）")
class TestSplitLibrary(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.lib = library.Library(CATALOG, auto_fetch=False)

    @classmethod
    def tearDownClass(cls):
        cls.lib.close()

    def test_catalog_has_all_meta(self):
        c = self.lib.conn
        self.assertEqual(c.execute("SELECT count(*) FROM book").fetchone()[0], 27)
        self.assertEqual(c.execute("SELECT count(*) FROM volume").fetchone()[0], 4408)
        self.assertGreaterEqual(c.execute("SELECT count(*) FROM person").fetchone()[0], 24000)
        self.assertGreaterEqual(c.execute("SELECT count(*) FROM story_window").fetchone()[0], 19000)

    def test_route_and_search_two_books(self):
        evs = self.lib.search("李自成", limit=5)
        self.assertTrue(any(e.book == "明史" for e in evs))
        evs = self.lib.search("苏轼", limit=5)
        self.assertTrue(any(e.book == "宋史" for e in evs))

    def test_locate_on_catalog(self):
        from wk import person

        info = person.locate(self.lib.conn, "苏轼")
        self.assertEqual(info["courtesy"], "子瞻")
        self.assertEqual(info["primary"]["book"], "宋史")

    def test_verify(self):
        from wk import verify

        good = "《明史·卷三百九·流贼》：「李自成，米脂人，世居怀远堡李继迁寨。」"
        checks = self.lib.verify(good)
        self.assertTrue(checks)
        self.assertFalse([c for c in checks if c["status"] == "FAIL"])
        bad = "《宋史·卷三百九·流贼》：「李自成，米脂人，世居怀远堡李继迁寨。」"
        checks = self.lib.verify(bad)
        self.assertTrue([c for c in checks if c["status"] == "FAIL"])


@unittest.skipUnless(CATALOG.exists(), "分库尚未构建")
class TestSplitCli(unittest.TestCase):
    def run_cli(self, *args):
        # 抽签会写台账：测试一律重定向到 /dev/null，别污染仓库里的 _draw_log.md
        env = {**os.environ, "HANQING_DRAW_LOG": os.devnull}
        return subprocess.run(
            [sys.executable, str(ROOT / "tools" / "wenku.py"), *args, "--db", str(CATALOG)],
            capture_output=True, text=True, cwd=ROOT, env=env,
        )

    def test_search(self):
        r = self.run_cli("search", "李自成")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("《明史·", r.stdout)

    def test_ask(self):
        r = self.run_cli("ask", "苏轼字什么")
        self.assertIn("字：子瞻", r.stdout)

    def test_story(self):
        r = self.run_cli("story", "draw", "--seed", "7")
        self.assertRegex(r.stdout, r"签号 #[0-9A-F]{6}")

    def test_audit_refuses_split(self):
        r = self.run_cli("audit")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("单库", r.stdout + r.stderr)


if __name__ == "__main__":
    unittest.main()
