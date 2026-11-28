"""story 模块：签号与旧 pick_story 逐条一致、04 索引装载、抽签确定性与分层过滤。

签号兼容是硬约束——旧台账 `tools/_draw_log.md`／`tools/story_log.md` 里的 `#XXXXXX` 必须在新库
照样能对账，所以这里直接载入旧实现对比，而不是只对着自己的实现自证。
重库断言（19,711 窗、抽签）走 skipUnless：`data/wenku.db` 没建完或正被别的进程写入时跳过。
"""
from __future__ import annotations

import importlib.util
import os
import re
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

from wk import db, indexes, story  # noqa: E402

SOURCES = ROOT / "sources"
STORY_INDEX = SOURCES / "indexes" / "04-故事精选索引.md"
OLD_TOOL = ROOT.parent / "ershisishi-wenbai" / "tools" / "pick_story.py"
DB_PATH = Path(os.environ.get("HQ_DB") or (ROOT / "data" / "wenku.db"))
SEP = "｜"
TICKET_FORMAT = re.compile(r"^[0-9A-F]{6}$")
BOOK_SECTION = re.compile(r"^\S+｜\d+–\d+｜(\d+) 窗$")


def window_rows(limit: int | None = None) -> list[tuple[str, str, int, int, int, str]]:
    """04 索引的窗口行 → (路径, 书名目录, 起行, 止行, 情节分, 首句)。书节目录行只有 3 列，天然不符。"""
    out: list[tuple[str, str, int, int, int, str]] = []
    for line in STORY_INDEX.read_text("utf-8").splitlines():
        if not line.strip() or line.startswith("#") or line.startswith(">"):
            continue
        cells = [c.strip() for c in line.split(SEP)]
        if len(cells) != 5 or not all(c.isdigit() for c in cells[1:4]):
            continue
        out.append((cells[0], cells[0].split("\\")[0], int(cells[1]), int(cells[2]),
                    int(cells[3]), cells[4]))
        if limit is not None and len(out) >= limit:
            break
    return out


def old_module():
    spec = importlib.util.spec_from_file_location("old_pick_story", OLD_TOOL)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# ---------------------------------------------------------------- 无库断言
@unittest.skipUnless(OLD_TOOL.is_file(), "旧工具已随旧技能删除，跳过签号对照（历史签号已对账过）")
class TicketCompatTest(unittest.TestCase):
    """签号必须与旧实现逐条一致（旧台账的历史签号在新库可对账）。"""

    def test_50_windows_match_old_implementation(self):
        old = old_module()
        rows = window_rows(limit=50)
        self.assertEqual(len(rows), 50)
        for path, book, s, e, _score, _first in rows:
            with self.subTest(path=path, s=s, e=e):
                self.assertEqual(story.ticket(book, path, s, e),
                                 old.ticket(book, {"path": path, "s": s, "e": e}))

    def test_ticket_shape_and_pinned_values(self):
        rows = window_rows(limit=1)
        path, book, s, e, _score, _first = rows[0]
        self.assertRegex(story.ticket(book, path, s, e), TICKET_FORMAT)
        # 固定值：改算法会让旧台账全部对不上，改动必须同时改这里并说明原因
        self.assertEqual(story.ticket(book, path, s, e), "200E02")
        self.assertEqual(
            story.ticket("01史记文白",
                         "01史记文白\\现代文\\067_卷六十七·仲尼弟子列传第七_文白对照.md", 179, 199),
            "EC7963",          # 旧台账 tools/_draw_log.md 2026-09-23 01:48 那一签
        )

    def test_ticket_depends_on_raw_index_strings(self):
        """签号按索引原始字符串算：路径换成 POSIX 写法就不是同一个签（写法必须照旧）。"""
        raw = "01史记文白\\现代文\\067_卷六十七·仲尼弟子列传第七_文白对照.md"
        self.assertNotEqual(story.ticket("01史记文白", raw, 179, 199),
                            story.ticket("01史记文白", raw.replace("\\", "/"), 179, 199))


class StoryIndexTest(unittest.TestCase):
    """04 索引本身的自洽性（不依赖数据库）。"""

    def test_window_rows_equal_declared_counts(self):
        rows = window_rows()
        declared = 0
        books = 0
        for line in STORY_INDEX.read_text("utf-8").splitlines():
            m = BOOK_SECTION.match(line.strip())
            if m:
                declared += int(m.group(1))
                books += 1
        self.assertEqual(books, 27)
        self.assertEqual(declared, len(rows))
        # 本索引快照实测 19,711 窗（任务书写的 19,648 与索引自述、旧 selftest 均不符，见交付说明）
        self.assertEqual(len(rows), 19711)


# ---------------------------------------------------------------- 全库断言
_STATE: dict[str, object] = {"conn": None, "why": "", "n": 0}


def full_conn() -> sqlite3.Connection:
    """全库连接（已载入 indexes/story）；库没好或被占用就跳过整类断言。"""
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
                indexes.load(conn, SOURCES)
                _STATE["n"] = story.load(conn, SOURCES)
                _STATE["conn"] = conn
                return conn
    except sqlite3.Error as exc:
        why = "全库暂不可写（可能正在 build/enrich）：%s" % exc
    _STATE["why"] = why
    raise unittest.SkipTest(why)


class StoryLoadSkipTest(unittest.TestCase):
    """内存库 + 最小索引：路径反查不到卷的行必须跳过（不许静默丢、也不许瞎插）。"""

    def test_load_skips_unresolved_path_and_counts_it(self):
        conn = sqlite3.connect(":memory:")
        conn.row_factory = sqlite3.Row          # 与 db.open_db 一致
        db.create_schema(conn)
        conn.execute("INSERT INTO book(id,code,title,folder) VALUES(1,'明史文白','明史','24明史文白')")
        conn.execute(
            """INSERT INTO volume(id,book_id,juan,title,path,line_count,sha256,canonical)
               VALUES(1,1,'卷一百','某篇','24明史文白/现代文/100_某篇.md',20,'x',1)""")
        with tempfile.TemporaryDirectory() as tmp:
            idx = Path(tmp) / "indexes"
            idx.mkdir()
            (idx / "04-故事精选索引.md").write_text(
                "# 04-故事精选索引\n"
                "24明史文白｜1–2｜1 窗\n"                                  # 书节目录行（3 列）
                "24明史文白\\现代文\\100_某篇.md｜3｜9｜30｜首句甲\n"      # 有效窗口
                "24明史文白\\现代文\\999_不存在.md｜1｜2｜30｜首句乙\n",   # 卷查不到
                "utf-8")
            self.assertEqual(story.load(conn, Path(tmp)), 1)
        self.assertEqual(db.get_meta(conn, "story.skipped"), "1")
        row = conn.execute("SELECT * FROM story_window").fetchone()
        self.assertEqual(row["volume_id"], 1)
        self.assertEqual(row["book_code"], "明史")
        self.assertEqual(row["ticket"],
                         story.ticket("24明史文白", "24明史文白\\现代文\\100_某篇.md", 3, 9))
        conn.close()


class StoryLoadTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.conn = full_conn()

    def test_load_returns_window_count(self):
        self.assertEqual(_STATE["n"], 19711)
        self.assertEqual(
            self.conn.execute("SELECT count(*) FROM story_window").fetchone()[0], 19711)
        row = self.conn.execute(
            "SELECT count(*) FROM story_window w LEFT JOIN volume v ON v.id=w.volume_id "
            "WHERE v.id IS NULL").fetchone()[0]
        self.assertEqual(row, 0, "窗口必须都能回指到卷")
        self.assertEqual(db.get_meta(self.conn, "story.skipped"), "0")

    def test_load_is_idempotent(self):
        before = self.conn.execute("SELECT count(*) FROM story_window").fetchone()[0]
        self.assertEqual(story.load(self.conn, SOURCES), before)
        self.assertEqual(self.conn.execute("SELECT count(*) FROM story_window").fetchone()[0], before)


class StoryDrawTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.conn = full_conn()

    def test_draw_seed_is_deterministic(self):
        first = story.draw(self.conn, seed=7)
        second = story.draw(self.conn, seed=7)
        self.assertEqual(first, second)
        self.assertEqual(len(first), 1)

    def test_draw_item_shape_and_ticket_recompute(self):
        item = story.draw(self.conn, seed=7)[0]
        self.assertRegex(item["ticket"], TICKET_FORMAT)
        self.assertEqual(story.ticket(item["book"], item["raw_path"],
                                      item["line_start"], item["line_end"]), item["ticket"])
        self.assertTrue(item["path"].endswith(".md"))
        self.assertNotIn("\\", item["path"], "path 应是 POSIX，可直接 Read corpus/<path>")
        self.assertLessEqual(item["line_start"], item["line_end"])
        self.assertIsInstance(item["volume_id"], int)

    def test_draw_book_filter(self):
        picks = story.draw(self.conn, seed=1, book="11北齐书文白")
        self.assertTrue(picks)
        for p in picks:
            self.assertEqual(p["book"], "11北齐书文白")
            self.assertTrue(p["path"].startswith("11北齐书文白/"))
            self.assertEqual(p["book_code"], "北齐书")

    def test_draw_dynasty_filter_and_ambiguity(self):
        picks = story.draw(self.conn, seed=1, dynasty="刘宋", count=2)
        self.assertEqual({p["book"] for p in picks}, {"06宋书文白", "14南史文白"})
        picks = story.draw(self.conn, seed=2, dynasty="赵宋")
        self.assertTrue({p["book"] for p in picks} <= {"20宋史文白", "22金史文白"})
        with self.assertRaises(ValueError):
            story.draw(self.conn, seed=1, dynasty="宋")      # 歧义朝名必须拒绝，不许猜

    def test_draw_no_repeat_reads_log(self):
        first = story.draw(self.conn, seed=7)[0]
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "_draw_log.md"
            log.write_text("2026-09-23 01:48｜%s｜%s｜%d｜%d｜30\n"
                           % (first["book"], first["raw_path"],
                              first["line_start"], first["line_end"]), "utf-8")
            again = story.draw(self.conn, seed=7, no_repeat=1, log_path=log)[0]
        self.assertNotEqual(first["book"], again["book"])

    def test_draw_min_score_gate(self):
        """默认门槛 25（04 索引「情节分≥25 为佳」）：低分窗不会被抽到，门槛调到 0 时照常抽。"""
        self.assertGreater(
            self.conn.execute("SELECT count(*) FROM story_window WHERE score<25").fetchone()[0], 0)
        for seed in range(6):
            self.assertGreaterEqual(story.draw(self.conn, seed=seed)[0]["score"], 25)
        self.assertTrue(story.draw(self.conn, seed=1, min_score=0))
        with self.assertRaises(ValueError):          # 门槛高到没有窗口 → 明确报错，不空转
            story.draw(self.conn, seed=1, min_score=10000)

    def test_draw_person_prefers_named_window(self):
        """--person 定向要能落到「首句点名」的窗，而不是同卷别人的段落。"""
        picks = story.draw(self.conn, seed=3, person="苏辙")
        self.assertTrue(picks)
        self.assertIn("苏辙", picks[0]["first_sentence"])
        picks = story.draw(self.conn, seed=1, person="胡惟庸")
        self.assertTrue(picks)
        self.assertIn("胡惟庸", picks[0]["first_sentence"])

    def test_draw_person_without_windows_errors(self):
        with self.assertRaises(ValueError):
            story.draw(self.conn, seed=1, person="本库查无此人")

    def test_draw_count_returns_distinct_books(self):
        picks = story.draw(self.conn, seed=3, count=3)
        self.assertEqual(len(picks), 3)
        self.assertEqual(len({p["book"] for p in picks}), 3)


class StoryVerifyTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.conn = full_conn()

    def test_check_answer_matched(self):
        item = story.draw(self.conn, seed=7)[0]
        checks = story.check_answer(self.conn, "# %s\n讲个故事……" % item["ticket"])
        self.assertEqual(checks[0]["status"], "OK")
        self.assertEqual(checks[0]["ticket"], item["ticket"])
        self.assertIn(item["path"], checks[0]["detail"])

    def test_check_answer_without_ticket_is_fail(self):
        checks = story.check_answer(self.conn, "从前有个人……")
        self.assertEqual(checks[0]["status"], "FAIL")
        self.assertIn("无签号", checks[0]["detail"])

    def test_check_answer_unknown_ticket_is_fail(self):
        checks = story.check_answer(self.conn, "# 3F2A1B")
        self.assertEqual(checks[0]["status"], "FAIL")
        self.assertIn("3F2A1B", checks[0]["detail"])

    def test_check_answer_duplicate_ticket_warns(self):
        item = story.draw(self.conn, seed=7)[0]
        checks = story.check_answer(self.conn, "# %s\n……\n# %s" % (item["ticket"], item["ticket"]))
        self.assertEqual([c["status"] for c in checks], ["OK", "WARN"])


class StoryNextTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.conn = full_conn()

    def test_next_options_continue_after_line(self):
        row = self.conn.execute(
            """SELECT volume_id, min(line_start) AS first_line, count(*) AS n
                 FROM story_window GROUP BY volume_id HAVING n>=2
                 ORDER BY n DESC LIMIT 1""").fetchone()
        self.assertIsNotNone(row)
        path = self.conn.execute("SELECT path FROM volume WHERE id=?",
                                 (row["volume_id"],)).fetchone()[0]
        opts = story.next_options(self.conn, path, row["first_line"])
        self.assertTrue(opts)
        for o in opts:
            self.assertIn(o["kind"], ("同文件后续", "紧邻卷"))
            self.assertTrue(o["path"].endswith(".md"))
        same_file = [o for o in opts if o["kind"] == "同文件后续"]
        self.assertTrue(same_file)
        for o in same_file:
            self.assertEqual(o["path"], path)
            self.assertGreater(o["line_start"], row["first_line"])

    def test_next_options_accepts_windows_style_path(self):
        item = story.draw(self.conn, seed=5)[0]
        self.assertTrue(story.next_options(self.conn, item["raw_path"], 0))

    def test_next_options_unknown_path(self):
        self.assertEqual(story.next_options(self.conn, "00无此书/现代文/x.md", 1), [])


def tearDownModule():
    conn = _STATE.get("conn")
    if isinstance(conn, sqlite3.Connection):
        conn.close()


if __name__ == "__main__":
    unittest.main()
