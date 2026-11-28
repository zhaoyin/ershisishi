"""引文核验器（wk.verify）测试。

两套库：

- 小库：测试自己从 corpus 复制 4 卷到临时目录，用 `ingest.build` 建库，覆盖全部判据，
  不依赖后台的全量构建；
- 全库 `data/wenku.db`：27 部规模的正样本与译文误引，未就绪（构建中／meta 未写）则整类 skip。

样本一律从库里取（`search_exact` 回捞真实句子），只有「查无此文」是构造的假引文。
"""
from __future__ import annotations

import re
import shutil
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

from wk import classify, db, ingest, search, verify  # noqa: E402

CORPUS = ROOT / "corpus"
INDEXES = ROOT / "sources" / "indexes"
FULL_DB = ROOT / "data" / "wenku.db"
FIXTURES = Path(__file__).resolve().parent / "fixtures" / "verify"

# 小库只取四卷：明史 309（正样本/说话人）、明史 310（卷次不符）、史记 卷一（译文）、宋史 卷一（书目）
MINI_FILES = (
    "24明史文白/现代文/309_卷三百九_流贼_文白.md",
    "24明史文白/现代文/310_卷三百十_土司_文白.md",
    "01史记文白/现代文/001_卷一·五帝本纪第一_文白对照.md",
    "20宋史文白/现代文/001_卷一·本纪第一.md",
)

SPEAKER_QUOTE = "苦我民耳"    # 明史卷三百九崇祯语，见「帝出宫，登煤山……叹息曰」
MING_OK = (FIXTURES / "answer_ming_ok.txt").read_text("utf-8").strip()
MING_BAD = (FIXTURES / "answer_ming_badbook.txt").read_text("utf-8").strip()


def _open_ro(path: Path) -> sqlite3.Connection:
    """只读连接：全库可能正在被后台重建，读它不能带写事务。"""
    return db.open_db(path, readonly=True)


def _build_mini(target: Path) -> Path:
    corpus = target / "corpus"
    for rel in MINI_FILES:
        dst = corpus / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(CORPUS / rel, dst)
    path = target / "mini.db"
    conn = db.open_db(path)
    ingest.build(conn, corpus, INDEXES)
    conn.close()
    return path


def _statuses(checks: list[dict]) -> list[tuple[str, str]]:
    return [(c["category"], c["status"]) for c in checks]


def _fails(checks: list[dict], category: str) -> list[dict]:
    return [c for c in checks if c["category"] == category and c["status"] == "FAIL"]


def _translation_sample(conn: sqlite3.Connection, limit: int = 8):
    """挑一个可当样本的译文句：`search_exact` 唯一命中且仍判为译文。"""
    rows = conn.execute(
        "SELECT raw FROM passage WHERE kind='译文' ORDER BY id LIMIT ?", (limit * 12,)
    ).fetchall()
    for row in rows:
        body = row["raw"].replace("**【译文】**", "")
        for sent in classify.iter_sentences(body):
            sent = sent.strip().lstrip(">").strip()
            if not 10 <= len(classify.norm(sent)) <= 60:
                continue
            hits = search.search_exact(conn, sent)
            if len(hits) == 1 and hits[0]["kind"] == "译文":
                return hits[0], sent
    return None, None


def _speech_sample(conn: sqlite3.Connection):
    """挑一段真实的「某人…曰："引语"」，返回 (库中写法的人名, 引语, 命中行)。"""
    pat = re.compile(r'(自成|李自成)[^。！？"\n]{0,4}曰："([^"\n]{6,40})"')
    for row in conn.execute("SELECT raw FROM passage WHERE kind='原文' ORDER BY id"):
        m = pat.search(row["raw"])
        if m is None:
            continue
        hits = search.search_exact(conn, m.group(2))
        if len(hits) == 1:
            return m.group(1), m.group(2), hits[0]
    return None, None, None


class MiniDBTest(unittest.TestCase):
    """自建小库上的判据测试（不依赖全量构建）。"""

    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = Path(tempfile.mkdtemp(prefix="hq-verify-"))
        cls.dbpath = _build_mini(cls.tmp)
        w = sqlite3.connect(cls.dbpath)      # 人物断言用的人造档案
        try:
            w.execute(
                "INSERT INTO person(name,courtesy,hao,book_code,juan)"
                " VALUES('苏轼','子瞻','东坡居士','宋史文白','卷三百三十八')"
            )
            w.execute(
                "INSERT INTO person(name,courtesy,hao,book_code,juan)"
                " VALUES('李自成','鸿基',NULL,'明史文白','卷三百九')"
            )
            w.commit()
        finally:
            w.close()
        cls.conn = _open_ro(cls.dbpath)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.conn.close()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    # ------------------------------------------------------------ 正样本

    def test_positive_answer_all_ok(self):
        checks = verify.verify_text(self.conn, MING_OK)
        self.assertTrue(checks, "正样本应至少出「书目」「引文」两条")
        self.assertEqual([c for c in checks if c["status"] != "OK"], [], checks)
        self.assertEqual(verify.summarize(checks), (len(checks), 0, 0))

    def test_positive_with_surrounding_prose(self):
        # 引文前带叙述文字时，「最近的《书·卷》」仍要取到那一条
        text = "李自成的出身，" + MING_OK
        checks = verify.verify_text(self.conn, text)
        self.assertEqual([c for c in checks if c["status"] != "OK"], [], checks)

    def test_missing_source_is_empty(self):
        # 同一引文改注《宋史》：书目/书名都要拦
        checks = verify.verify_text(self.conn, MING_BAD)
        bad = _fails(checks, "书名错配")
        self.assertTrue(bad, f"应报书名错配，实际 {_statuses(checks)}")
        self.assertIn("宋史", bad[0]["detail"])
        self.assertIn("明史", bad[0]["detail"])

    def test_juan_mismatch(self):
        text = "《明史·卷三百十》：「李自成，米脂人，世居怀远堡李继迁寨。」"
        checks = verify.verify_text(self.conn, text)
        bad = [c for c in checks if c["status"] == "FAIL" and "卷次不符" in c["detail"]]
        self.assertTrue(bad, f"应报卷次不符，实际 {_statuses(checks)}")

    def test_ellipsis_truncated_quote(self):
        text = "《明史·卷三百九》：「李自成，米脂人，世居…李继迁寨。」"
        checks = verify.verify_text(self.conn, text)
        self.assertEqual(_fails(checks, "引文"), [])
        self.assertIn(("引文", "OK"), _statuses(checks))

    # ------------------------------------------------------------ 译文误引

    def test_translation_quoted_as_original(self):
        hit, sent = _translation_sample(self.conn)
        if hit is None:
            self.skipTest("小库里没有「唯一命中且判为译文」的句子")
        text = f"《{hit['title']}·{hit['juan']}》：「{sent}」"
        checks = verify.verify_text(self.conn, text)
        self.assertTrue(
            _fails(checks, "译文误引"),
            f"译文当原文引应 FAIL，实际 {_statuses(checks)}",
        )

    def test_translation_quoted_with_annotation(self):
        hit, sent = _translation_sample(self.conn)
        if hit is None:
            self.skipTest("小库里没有可用的译文句")
        text = f"《{hit['title']}·{hit['juan']}》译文：「{sent}」"
        checks = verify.verify_text(self.conn, text)
        self.assertEqual(_fails(checks, "译文误引"), [], f"带译文标注不应报，{checks}")
        # 标注写在上一行（常见写法）也要认
        text = f"以下为《{hit['title']}·{hit['juan']}》译文：\n「{sent}」"
        checks = verify.verify_text(self.conn, text)
        self.assertEqual(_fails(checks, "译文误引"), [], f"跨行标注不应报，{checks}")

    # ------------------------------------------------------------ 查无此文

    def test_fabricated_quote(self):
        text = "对此，《明史》无载：「此事《明史》不载虚构句子」。"
        checks = verify.verify_text(self.conn, text)
        self.assertTrue(_fails(checks, "引文"), f"应报查无此文，实际 {_statuses(checks)}")
        self.assertIn("查无此文", _fails(checks, "引文")[0]["detail"])

    # ------------------------------------------------------------ 说话人

    def test_speaker_misattribution(self):
        if not search.search_exact(self.conn, SPEAKER_QUOTE):
            self.skipTest("小库里没有「苦我民耳」")
        text = f"《明史·卷三百九·列传第一百九十七·流贼》载：李自成曰：「{SPEAKER_QUOTE}。」"
        checks = verify.verify_text(self.conn, text)
        self.assertTrue(
            _fails(checks, "说话人"),
            f"崇祯的话安到李自成头上应 FAIL，实际 {_statuses(checks)}",
        )

    def test_speaker_correct_attribution(self):
        db_name, quote, hit = _speech_sample(self.conn)
        if hit is None:
            self.skipTest("小库里没有唯一的「某人曰：「…」」片段")
        text = f"《{hit['title']}·{hit['juan']}》载：李自成曰：「{quote}」"   # 库里作「自成进曰」
        self.assertIn(db_name, "李自成", "样本应是省姓情形，靠名字尾缀对上")
        checks = verify.verify_text(self.conn, text)
        self.assertEqual(_fails(checks, "说话人"), [], f"省姓写法不该报，{checks}")
        self.assertIn(("说话人", "OK"), _statuses(checks))

    # ------------------------------------------------------------ 人物

    def test_person_hao_as_zi(self):
        text = "《宋史·卷三百三十八》：「苏轼，字东坡。」"   # 卷不存在，只关心人物断言
        checks = verify.verify_text(self.conn, text)
        self.assertTrue(_fails(checks, "人物"), f"把号当字应 FAIL，实际 {_statuses(checks)}")
        self.assertIn("子瞻", _fails(checks, "人物")[0]["detail"])

    def test_person_courtesy_ok(self):
        text = "《明史·卷三百九》：「李自成，米脂人。」李自成，字鸿基。"
        checks = verify.verify_text(self.conn, text)
        self.assertIn(("人物", "OK"), _statuses(checks), checks)

    def test_person_unknown_is_warn(self):
        text = "《明史·卷三百九》：「李自成，米脂人。」王安石，字介甫。"
        checks = verify.verify_text(self.conn, text)
        warn = [c for c in checks if c["category"] == "人物"]
        self.assertTrue(warn, checks)
        self.assertEqual(warn[0]["status"], "WARN")
        self.assertIn("locate", warn[0]["detail"])

    # ------------------------------------------------------------ 契约

    def test_summarize_matches_list(self):
        checks = verify.verify_text(self.conn, MING_OK) + verify.verify_text(self.conn, MING_BAD)
        ok, warn, fail = verify.summarize(checks)
        self.assertEqual(ok, sum(1 for c in checks if c["status"] == "OK"))
        self.assertEqual(warn, sum(1 for c in checks if c["status"] == "WARN"))
        self.assertEqual(fail, sum(1 for c in checks if c["status"] == "FAIL"))
        self.assertEqual(ok + warn + fail, len(checks))
        self.assertEqual(verify.summarize([]), (0, 0, 0))
        self.assertTrue({c["status"] for c in checks} <= {"OK", "WARN", "FAIL"})
        for c in checks:
            self.assertEqual(
                set(c),
                {"category", "status", "quote", "detail", "book", "juan", "path", "line"},
            )
            self.assertIn(c["category"], {"书目", "引文", "书名错配", "译文误引", "说话人", "人物"})

    def test_empty_and_irrelevant_input(self):
        self.assertEqual(verify.verify_text(self.conn, ""), [])
        self.assertEqual(verify.verify_text(self.conn, "   \n\t"), [])
        self.assertEqual(verify.verify_text(self.conn, "这是一段没有引文也没有书名的评述。"), [])

    def test_short_quote_ignored(self):
        # 引文归一后不足 4 字不核（书名照核）
        checks = verify.verify_text(self.conn, "《明史》：「李自成」")
        self.assertEqual([c for c in checks if c["category"] == "引文"], [])
        self.assertIn(("书目", "OK"), _statuses(checks))


def _full_db_ready() -> bool:
    if not FULL_DB.exists():
        return False
    try:
        conn = _open_ro(FULL_DB)
    except sqlite3.Error:
        return False
    try:
        meta = {r["key"]: r["value"] for r in conn.execute("SELECT key,value FROM meta")}
        return meta.get("books") == "27" and int(meta.get("passages", "0") or 0) > 0
    except (sqlite3.Error, ValueError):
        return False
    finally:
        conn.close()


@unittest.skipUnless(_full_db_ready(), f"全库未就绪（构建中或缺 meta）：{FULL_DB}")
class FullDBTest(unittest.TestCase):
    """全量库上的回归：27 部体量下引文定位与误引判断是否仍成立。"""

    @classmethod
    def setUpClass(cls) -> None:
        cls.conn = _open_ro(FULL_DB)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.conn.close()

    def test_positive_answer_all_ok(self):
        checks = verify.verify_text(self.conn, MING_OK)
        self.assertEqual([c for c in checks if c["status"] != "OK"], [], checks)

    def test_bad_book(self):
        checks = verify.verify_text(self.conn, MING_BAD)
        self.assertTrue(_fails(checks, "书名错配"), _statuses(checks))

    def test_translation_misquote(self):
        hit, sent = _translation_sample(self.conn)
        if hit is None:
            self.skipTest("全库里没有可用的译文句样本")
        text = f"《{hit['title']}·{hit['juan']}》：「{sent}」"
        checks = verify.verify_text(self.conn, text)
        self.assertTrue(_fails(checks, "译文误引"), f"{text[:40]}… {_statuses(checks)}")

    def test_fabricated_quote(self):
        checks = verify.verify_text(self.conn, "对此，《明史》不载：「此事《明史》不载虚构句子」。")
        self.assertTrue(_fails(checks, "引文"), _statuses(checks))

    def test_speaker_misattribution(self):
        text = f"《明史·卷三百九·列传第一百九十七·流贼》载：李自成曰：「{SPEAKER_QUOTE}。」"
        checks = verify.verify_text(self.conn, text)
        self.assertTrue(_fails(checks, "说话人"), _statuses(checks))


if __name__ == "__main__":
    unittest.main()
