"""分类器与解析器测试：与旧实现一致性 + 原始字节可还原。"""
from __future__ import annotations

import importlib.util
import pathlib
import random
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

from wk import classify  # noqa: E402

CORPUS = ROOT / "corpus"
LEGACY = ROOT.parent / "ershisishi-wenbai" / "tools" / "rag.py"


def load_legacy():
    sys.path.insert(0, str(LEGACY.parent))
    spec = importlib.util.spec_from_file_location("legacy_rag", LEGACY)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@unittest.skipUnless(LEGACY.exists(), "旧技能已于 2026-11-28 验收后删除，跳过一致性对照（备份见 backups/）")
class TestLegacyParity(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.legacy = load_legacy()
        files = sorted(CORPUS.rglob("*.md"))
        random.seed(42)
        cls.files = random.sample(files, 60)

    def test_file_mode_matches(self):
        diff = 0
        for p in self.files:
            t = p.read_text("utf-8", errors="replace")
            a = classify.file_mode(t)[0]
            b = self.legacy.file_mode(t)[0]
            if a != b:
                diff += 1
        self.assertEqual(diff, 0, f"file_mode 与旧实现不一致 {diff}/60")


class TestParseLossless(unittest.TestCase):
    def test_rebuild_matches_bytes(self):
        files = sorted(CORPUS.rglob("*.md"))
        random.seed(7)
        for p in random.sample(files, 120):
            data = p.read_bytes()
            text = data.decode("utf-8", errors="replace")
            parsed = classify.parse(text)
            lines = text.split("\n")
            arr: list[str | None] = [None] * len(lines)
            for h in parsed.headings:
                arr[h.line - 1] = h.raw
            for b in parsed.blocks:
                arr[b.line_start - 1:b.line_end] = b.raw.split("\n")
            rebuilt = "\n".join("" if x is None else x for x in arr)
            self.assertEqual(rebuilt, text, f"重建不一致：{p}")

    def test_blocks_are_classified(self):
        p = CORPUS / "24明史文白" / "现代文" / "309_卷三百九_流贼_文白.md"
        parsed = classify.parse(p.read_text("utf-8"))
        kinds = {b.kind for b in parsed.blocks}
        self.assertIn("原文", kinds)
        self.assertIn("译文", kinds)

    def test_quote_mode_books_detect_original_in_blockquote(self):
        # 晋书原文写在 > 引用块里
        p = CORPUS / "05晋书文白" / "晋书现代文" / "001_《晋书》文白对照·卷一·帝纪第一.md"
        if not p.exists():
            self.skipTest("晋书卷一文件不在预期路径")
        parsed = classify.parse(p.read_text("utf-8"))
        quoted = [b for b in parsed.blocks if b.raw.lstrip().startswith(">")]
        self.assertTrue(quoted, "晋书应有引用块")
        kinds = [b.kind for b in quoted]
        self.assertGreaterEqual(kinds.count("原文"), len(kinds) * 0.8)
        self.assertNotIn("译文", kinds)


class TestBigram(unittest.TestCase):
    def test_bigram_split(self):
        self.assertEqual(classify.bigrams("李自成"), "李自 自成")
        self.assertEqual(classify.bigrams("苏 轼"), "")  # 空白处断二元字


if __name__ == "__main__":
    unittest.main()
