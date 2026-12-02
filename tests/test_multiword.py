"""多词检索与问句归一的回归：AND 零假阳性、OR 放宽、ask 不再把整串当子串。

多词口径（P0-1）：按 `[\\s,，、;；]+` 切分，默认 AND（每个词都要在同一段落命中），
`mode='or'` 为 OR；卷级 FTS 粗筛取交集/并集，段级逐词 `instr` 才是最终判据。
"""
from __future__ import annotations

import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

from wk import db, search  # noqa: E402

DB = ROOT / "data" / "wenku.db"
sys.path.insert(0, str(ROOT / "tools"))
import wenku  # noqa: E402


class TestSplitTerms(unittest.TestCase):
    def test_space_comma_semicolon(self) -> None:
        self.assertEqual(search.split_terms("李自成 米脂"), ["李自成", "米脂"])
        self.assertEqual(search.split_terms("李自成，米脂、明史;流贼；安史"),
                         ["李自成", "米脂", "明史", "流贼", "安史"])

    def test_blank(self) -> None:
        self.assertEqual(search.split_terms(""), [])
        self.assertEqual(search.split_terms("  \n\t "), [])


class TestQuestionTerms(unittest.TestCase):
    def test_event_question(self) -> None:
        """「安史之乱是怎么回事」→ 检索词「安史之乱」，不再整串当子串。"""
        self.assertEqual(wenku.question_terms("安史之乱是怎么回事"), ["安史之乱"])

    def test_split_on_de(self) -> None:
        self.assertEqual(wenku.question_terms("李自成的米脂是哪里"), ["李自成", "米脂"])

    def test_short_fragments_dropped(self) -> None:
        self.assertEqual(wenku.question_terms("为什么"), [])
        self.assertEqual(wenku.question_terms("？"), [])


@unittest.skipUnless(DB.exists() and DB.stat().st_size > 50_000_000, "全库尚未构建")
class TestMultiwordSearch(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.conn = db.open_db(DB, readonly=True)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.conn.close()

    def test_and_requires_every_word_in_one_passage(self) -> None:
        evs = search.search(self.conn, "李自成 米脂", limit=5, excerpt=2000)
        self.assertTrue(evs)
        for ev in evs:
            self.assertIn("李自成", ev.text, ev.path)
            self.assertIn("米脂", ev.text, ev.path)

    def test_and_hits_ming_309(self) -> None:
        evs = search.search(self.conn, "李自成 米脂", limit=8)
        self.assertTrue(any(e.book == "明史" and "三百九" in (e.juan or "") for e in evs))

    def test_three_words_all_present(self) -> None:
        evs = search.search(self.conn, "岳飞 郾城 兀术", limit=5, excerpt=4000)
        self.assertTrue(evs)
        for ev in evs:
            for word in ("岳飞", "郾城", "兀术"):
                self.assertIn(word, ev.text, ev.path)

    def test_or_is_superset(self) -> None:
        and_evs = search.search(self.conn, "岳飞 郾城", limit=20, excerpt=4000)
        or_evs = search.search(self.conn, "岳飞 郾城", limit=20, mode="or", excerpt=4000)
        self.assertTrue(or_evs)
        self.assertGreater(len(or_evs), len(and_evs))
        for ev in or_evs:      # OR 的每条至少命中一个词
            self.assertTrue("岳飞" in ev.text or "郾城" in ev.text, ev.path)

    def test_and_impossible_combination_is_empty(self) -> None:
        """两个词分属不同段落：AND 必须 0 结果（不是 0 段里的假阳性）。"""
        evs = search.search(self.conn, "李继迁寨 郾城", limit=5, excerpt=4000)
        self.assertEqual(evs, [])

    def test_single_word_unchanged(self) -> None:
        evs = search.search(self.conn, "李自成", limit=5)
        self.assertTrue(any(e.book == "明史" for e in evs))
        self.assertTrue(all("李自成" in e.text for e in evs))

    def test_one_char_word_does_not_zero_and(self) -> None:
        """单字词没有 bigram，不得把 AND 的交集算成空集而误杀。"""
        evs = search.search(self.conn, "李自成 驿", limit=5, excerpt=4000)
        self.assertTrue(evs)
        for ev in evs:
            self.assertIn("李自成", ev.text)
            self.assertIn("驿", ev.text)

    def test_primary_volume_ranked_first(self) -> None:
        """本传排序仍生效：多词命中里岳飞本传（宋史卷三百六十五）排第一。"""
        evs = search.search(self.conn, "秦桧 岳飞", limit=3)
        self.assertTrue(evs)
        self.assertEqual(evs[0].book, "宋史")
        self.assertIn("三百六十五", evs[0].juan or "")


if __name__ == "__main__":
    unittest.main()
