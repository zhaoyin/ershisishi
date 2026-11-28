"""CLI 冒烟：每条命令可执行、输出契约成立、退出码正确。"""
from __future__ import annotations

import os
import pathlib
import re
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
PY = sys.executable
CLI = str(ROOT / "tools" / "wenku.py")
DB = ROOT / "data" / "wenku.db"


sys.path.insert(0, str(ROOT / "tools"))
import wk  # noqa: E402


def run(*args: str, env=None) -> subprocess.CompletedProcess:
    return subprocess.run([PY, CLI, *args], capture_output=True, text=True, cwd=ROOT, env=env)


@unittest.skipUnless(DB.exists() and DB.stat().st_size > 50_000_000, "全库尚未构建")
class TestCli(unittest.TestCase):
    def test_version(self):
        r = run("--version")
        self.assertEqual(r.stdout.strip(), f"ershisishi {wk.__version__}")

    def test_search(self):
        r = run("search", "李自成")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("[E1] 《明史·", r.stdout)
        self.assertIn("[原文]", r.stdout)

    def test_search_json(self):
        import json

        r = run("search", "苏轼", "--json")
        data = json.loads(r.stdout)
        self.assertTrue(data["evidence"])
        self.assertIn("kind", data["evidence"][0])

    def test_ask_person(self):
        r = run("ask", "苏轼字什么")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("字：子瞻", r.stdout)

    def test_ask_biography(self):
        r = run("ask", "李自成的生平")
        self.assertIn("[E1] 《明史·卷三百九", r.stdout)

    def test_locate(self):
        r = run("locate", "苏轼")
        self.assertEqual(r.returncode, 0)
        self.assertIn("字：子瞻", r.stdout)
        self.assertIn("本传", r.stdout)

    def test_case(self):
        r = run("case", "胡惟庸案")
        self.assertIn("胡惟庸案", r.stdout)
        self.assertIn("《明史", r.stdout)

    def test_table(self):
        r = run("table", "清史稿", "卷一百七十七")
        self.assertIn("有表体", r.stdout)

    def test_story_draw(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = {**os.environ, "HANQING_DRAW_LOG": os.path.join(tmp, "draw.md")}
            r = run("story", "draw", "--seed", "7", env=env)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertRegex(r.stdout, r"签号 #[0-9A-F]{6}")
            self.assertIn("story show", r.stdout)      # 抽完就要告诉模型正文怎么取
            log = pathlib.Path(tmp, "draw.md").read_text("utf-8")
            self.assertIn("｜", log)                    # 抽到即记账，--no-repeat 才有依据

    def test_story_show_roundtrip(self):
        draw = run("story", "draw", "--book", "24明史文白", "--seed", "3",
                   env={**os.environ, "HANQING_DRAW_LOG": os.devnull})
        self.assertEqual(draw.returncode, 0, draw.stderr)
        ticket = re.search(r"签号 (#[0-9A-F]{6})", draw.stdout).group(1)
        show = run("story", "show", ticket)
        self.assertEqual(show.returncode, 0, show.stderr)
        self.assertIn(ticket, show.stdout)
        self.assertIn("[原文]", show.stdout)

    def test_story_show_unknown_ticket(self):
        r = run("story", "show", "#FFFFFF")
        self.assertEqual(r.returncode, 1)
        self.assertIn("不对应任何故事窗", r.stderr)

    def test_verify_positive_and_negative(self):
        with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False, encoding="utf-8") as f:
            f.write("《明史·卷三百九·流贼》：「李自成，米脂人，世居怀远堡李继迁寨。」\n")
            good = f.name
        r = run("verify", good)
        self.assertNotIn("FAIL ", r.stdout)
        with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False, encoding="utf-8") as f:
            f.write("《宋史·卷三百九·流贼》：「李自成，米脂人，世居怀远堡李继迁寨。」\n")
            bad = f.name
        r2 = run("verify", bad)
        self.assertEqual(r2.returncode, 1)
        self.assertIn("书名错配", r2.stdout)

    def test_doctor_and_stat(self):
        self.assertEqual(run("doctor").returncode, 0)
        self.assertIn('"books": 27', run("stat").stdout)

    def test_audit(self):
        r = run("audit", "--corpus", "corpus")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("4408/4408", r.stdout.replace("文件重建：", ""))


if __name__ == "__main__":
    unittest.main()
