"""tools/eval.py：金标评测可跑、全库通过、缺库时 SKIP 且退出码 0。"""
from __future__ import annotations

import pathlib
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
PY = sys.executable
EVAL = str(ROOT / "tools" / "eval.py")
DB = ROOT / "data" / "wenku.db"


def run(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run([PY, EVAL, *args], capture_output=True, text=True, cwd=ROOT)


class TestEvalSkips(unittest.TestCase):
    def test_missing_db_skips_with_zero(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            missing = pathlib.Path(tmp) / "nope.db"
            r = run("--db", str(missing))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("SKIP", r.stdout)


@unittest.skipUnless(DB.exists() and DB.stat().st_size > 50_000_000, "全库尚未构建")
class TestEvalGolden(unittest.TestCase):
    def test_all_golden_pass(self) -> None:
        r = run("--quiet")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("通过 24/24", r.stdout)
        self.assertNotIn("FAIL", r.stdout)

    def test_top1_strict(self) -> None:
        """--top 1：本传/事件/表卷/多词的金标都应当排第一（回归排序退化）。"""
        r = run("--top", "1", "--quiet")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("通过 24/24", r.stdout)


if __name__ == "__main__":
    unittest.main()
