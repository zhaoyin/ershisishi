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

    # ---------------------------------------------------------- 多词 / ask
    def test_search_multiword_and(self):
        r = run("search", "李自成 米脂", "--limit", "3")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("[E1] 《明史·卷三百九", r.stdout)
        self.assertIn("多词 AND", r.stdout)

    def test_search_multiword_any(self):
        r = run("search", "李自成 米脂", "--any", "--limit", "3")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("多词 OR", r.stdout)
        self.assertIn("判定：有据", r.stdout)

    def test_ask_event_question(self):
        """问句归一后按多词 AND 检索：「安史之乱是怎么回事」不再整串当子串。"""
        r = run("ask", "安史之乱是怎么回事")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("检索词「安史之乱」", r.stdout)
        self.assertIn("判定：有据", r.stdout)

    def test_ask_unknown_question_keeps_verdict(self):
        r = run("ask", "量子纠缠是怎么回事")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("判定：无据", r.stdout)

    # ---------------------------------------------------------- locate 兜底 / 事实卡
    def test_locate_fallback(self):
        r = run("locate", "李自成")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("未立目，但全文命中", r.stdout)
        self.assertIn("《明史·卷三百九》", r.stdout)

    def test_person_fact_without_person_row(self):
        """事实卡独立于 person 表：刘恒未立目，但 facts/刘恒.md 有生卒与锚点。"""
        r = run("person", "刘恒", "--facts")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("未立目", r.stdout)
        self.assertIn("生卒 ?–前157", r.stdout)
        self.assertIn("锚点（8）", r.stdout)

    def test_person_facts_absent_card(self):
        r = run("person", "苏轼", "--facts")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("无事实卡", r.stdout)

    def test_person_facts(self):
        r = run("person", "岳飞", "--facts")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("生卒 1103–1142", r.stdout)
        self.assertIn("锚点（19）", r.stdout)
        self.assertIn("禁述（4 条", r.stdout)
        self.assertIn("365·117", r.stdout)

    # ---------------------------------------------------------- JSON 契约
    def test_case_json(self):
        import json

        r = run("case", "胡惟庸案", "--json")
        data = json.loads(r.stdout)
        self.assertTrue(data["found"])
        self.assertEqual(data["cases"][0]["name"], "胡惟庸案")
        self.assertTrue(data["cases"][0]["citations"])

    def test_table_json(self):
        import json

        r = run("table", "清史稿", "卷一百七十七", "--json")
        data = json.loads(r.stdout)
        self.assertEqual(data["status"], "有表体")
        self.assertIn("path", data)
        self.assertIn("ocr_no", data)

    def test_verify_json(self):
        import json

        with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False,
                                         encoding="utf-8") as f:
            f.write("《宋史·卷三百六十五》：「岳飞字鹏举」\n")
            path = f.name
        r = run("verify", path, "--json")
        data = json.loads(r.stdout)
        self.assertEqual(data["fail"], 0)
        self.assertTrue(data["checks"])
        self.assertIn("ok", data)
        self.assertIn("warn", data)

    def test_verify_banned(self):
        with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False,
                                         encoding="utf-8") as f:
            f.write("《宋史·卷三百六十五》：「岳飞字鹏举」。岳飞谋反。\n")
            path = f.name
        r = run("verify", path)
        self.assertEqual(r.returncode, 1)
        self.assertIn("禁述", r.stdout)
        self.assertIn("FAIL", r.stdout)

    def test_story_json(self):
        import json

        with tempfile.TemporaryDirectory() as tmp:
            env = {**os.environ, "HANQING_DRAW_LOG": os.path.join(tmp, "draw.md")}
            draw = run("story", "draw", "--seed", "7", "--json", env=env)
            self.assertEqual(draw.returncode, 0, draw.stderr)
            data = json.loads(draw.stdout)
            self.assertTrue(data["picks"])
            pick = data["picks"][0]
            self.assertRegex(pick["ticket"], r"^[0-9A-F]{6}$")

            show = run("story", "show", "#" + pick["ticket"], "--json")
            sdata = json.loads(show.stdout)
            self.assertEqual(sdata["ticket"], pick["ticket"])
            self.assertEqual(sdata["path"], pick["path"])
            self.assertIn("line_start", sdata)
            self.assertTrue(sdata["passages"])

            nxt = run("story", "next", sdata["path"], str(sdata["line_start"]), "--json")
            self.assertEqual(nxt.returncode, 0, nxt.stderr)
            ndata = json.loads(nxt.stdout)
            self.assertIn("options", ndata)

            answer = pathlib.Path(tmp) / "answer.txt"
            answer.write_text(f"续 #{pick['ticket']} →《某书·某卷》\n", "utf-8")
            chk = run("story", "check", str(answer), "--json")
            cdata = json.loads(chk.stdout)
            self.assertEqual(cdata["fail"], 0)
            self.assertIn("checks", cdata)

    def test_audit(self):
        r = run("audit", "--corpus", "corpus")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("4408/4408", r.stdout.replace("文件重建：", ""))


if __name__ == "__main__":
    unittest.main()
