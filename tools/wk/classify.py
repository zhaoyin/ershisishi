"""原文/译文判定与分块解析。

判定逻辑移植自旧技能 tools/rag.py 的 file_mode / chunk_kind——**依内容判**，不看 `>` 符号，
因为晋书、宋书、旧五代史的原文就写在 `>` 引用块里。

区别只有一处：旧解析器先 strip 再存，无法还原源文件；本模块的 `parse()` 保留**未经改写的
原始行文本**（raw），另给检索用的归一化副本（norm），因此可以对 4,408 个文件做字节级重建校验。
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from typing import Iterable

MAX_BLOCK_LINES = 6
MAX_BLOCK_CHARS = 3000
MAX_CHUNK = 420

BAI_CHARS = set("的了这那们呢吗着很都就还也把被个我你他她它没")
WEN_CHARS = set("之乎者也矣焉哉乃遂亦皆毋弗勿曰其此斯乃")
_PUNCT = "，。、；：！？（）〔〕【】《》〈〉·…—～「」『』“”‘’\"'.,;:!?()[]{}<>"
_NORM_RE = re.compile(r"[\s%s]+" % re.escape(_PUNCT))
_HEAD_RE = re.compile(r"^(#+)\s*(.*)$")
_SPLIT_RE = re.compile(r"(?<=[。！？；])")
_INLINE_MARK_RE = re.compile(r"^\s*\**\s*【(译文|譯文|原文)】\s*(.*)$")


def norm(s: str) -> str:
    """去空白与标点，用于引文比对。"""
    return _NORM_RE.sub("", s)


def fold(s: str) -> str:
    """检索归一：NFKC + 去标点空白 + 可选简体化。"""
    t = unicodedata.normalize("NFKC", s)
    t = norm(t)
    try:  # zhconv 可选：缺失时降级为只做等价归一
        import zhconv  # type: ignore

        t = zhconv.convert(t, "zh-cn")
    except Exception:
        pass
    return t


def baihua_score(s: str) -> float:
    """>0 偏白话，<0 偏文言。"""
    t = norm(s)
    if len(t) < 4:
        return 0.0
    n = len(t)
    b = sum(1 for c in t if c in BAI_CHARS)
    w = sum(1 for c in t if c in WEN_CHARS)
    return (b / n) * 1.0 - (w / n) * 0.55


def is_marker(line: str) -> str | None:
    """识别 【原文】/**【译文】** 标记，返回 '原文'/'译文'/None。"""
    t = line.strip().lstrip(">").strip().strip("*").strip()
    if t in ("【原文】", "【譯文】", "【译文】"):
        return "原文" if "原" in t else "译文"
    return None


def _scores(text: str) -> tuple[list[float], list[float], bool]:
    plain: list[float] = []
    quote: list[float] = []
    tzj = False
    for raw in text.split("\n"):
        s = raw.strip()
        if not s or s.startswith("#") or is_marker(s):
            continue
        body = s.lstrip(">").strip() if s.startswith(">") else s
        if body.startswith("译：") or body.startswith("譯："):
            tzj = True
            body = body[2:].strip()
            if len(body) >= 12:
                quote.append(baihua_score(body))
            continue
        if len(body) >= 12 and not body.startswith("【"):
            (quote if s.startswith(">") else plain).append(baihua_score(body))
    return plain, quote, tzj


def file_mode(text: str) -> tuple[str, float, float]:
    """文件级判模式 → (mode, 置信度, 文言/白话分界)。"""
    plain, quote, tzj = _scores(text)
    n_marker = sum(1 for raw in text.split("\n") if is_marker(raw))
    if n_marker >= 2:
        mid = 0.0
        if plain and quote:
            mp = sorted(plain)[len(plain) // 2]
            mq = sorted(quote)[len(quote) // 2]
            mid = (mp + mq) / 2
        return "marker", 1.0, mid
    if tzj and not plain:
        return "tzj", 0.95, 0.0
    if not quote:
        return "all_orig", 0.9, 0.0
    if not plain:
        return "alt", 0.8, 0.0
    mp = sorted(plain)[len(plain) // 2]
    mq = sorted(quote)[len(quote) // 2]
    mid = (mp + mq) / 2
    if mp > mq:
        return "alt", min(1.0, 0.5 + abs(mp - mq) * 4), mid
    return "normal", min(1.0, 0.5 + abs(mq - mp) * 4), mid


def chunk_kind(chunk: str, mode: str, marker: str | None, mid: float = 0.0) -> str:
    """返回 '原文' / '译文' / '待核'。"""
    s = chunk.strip()
    if marker:
        return marker
    body = s.lstrip(">").strip()
    if body.startswith("译：") or body.startswith("譯："):
        return "译文"
    if mode in ("all_orig", "tzj"):
        return "原文"
    if mode == "marker":
        sc = baihua_score(body)
        if abs(sc - mid) < 0.006 and len(norm(body)) < 20:
            return "待核"
        return "译文" if sc > mid else "原文"
    struct = ("译文" if s.startswith(">") else "原文") if mode == "normal" else (
        "原文" if s.startswith(">") else "译文"
    )
    n = len(norm(body))
    if n < 8:
        return struct
    sc = baihua_score(body)
    content = "译文" if sc > mid else "原文"
    return struct if struct == content else "待核"


@dataclass
class Block:
    line_start: int
    line_end: int
    raw: str
    kind: str
    confidence: float


@dataclass
class Heading:
    line: int
    raw: str


@dataclass
class ParsedFile:
    mode: str
    confidence: float
    mid: float
    blocks: list[Block] = field(default_factory=list)
    headings: list[Heading] = field(default_factory=list)
    line_count: int = 0

    def volume_title(self) -> str:
        for h in self.headings:
            t = h.raw.lstrip("#").strip()
            if t:
                return t
        return ""


def parse(text: str) -> ParsedFile:
    """把整卷切块：标题行、空行、文白交界、行内标记、块长上限处断开。

    `Block.raw` 是原文的逐字拼接（含行内换行），不做 strip/合并/重排——
    这是 `audit.rebuild()` 能对 4,408 个文件做 sha256 全等比对的前提。
    """
    mode, conf, mid = file_mode(text)
    lines = text.split("\n")
    parsed = ParsedFile(mode=mode, confidence=conf, mid=mid, line_count=len(lines))

    buf: list[str] = []
    start: int | None = None
    end: int | None = None
    quote: bool | None = None
    block_marker: str | None = None   # 本段显式标记（【译文】等）
    pending_marker: str | None = None # 独立的标记行，作用于下一段

    def flush() -> None:
        nonlocal buf, start, end, block_marker
        if start is None or not buf:
            buf, start, end, block_marker = [], None, None, None
            return
        raw = "\n".join(buf)
        parsed.blocks.append(
            Block(start, end or start, raw, chunk_kind(raw, mode, block_marker, mid), conf)
        )
        buf, start, end, block_marker = [], None, None, None

    def begin(i: int, line: str) -> None:
        nonlocal start, end, block_marker, pending_marker
        start = i
        end = i
        buf.append(line)
        block_marker = pending_marker
        pending_marker = None

    for i, line in enumerate(lines, 1):
        stripped = line.rstrip("\r")
        im = _INLINE_MARK_RE.match(stripped)
        if im:
            flush()
            mk = "原文" if im.group(1) == "原文" else "译文"
            if not im.group(2).strip():
                parsed.headings.append(Heading(i, line))
                pending_marker = mk
                quote = None
                continue
            begin(i, line)
            block_marker = mk
            quote = stripped.lstrip().startswith(">")
            continue
        mk = is_marker(stripped)
        if mk is not None:
            flush()
            parsed.headings.append(Heading(i, line))
            pending_marker = mk
            quote = None
            continue
        m = _HEAD_RE.match(stripped)
        if m:
            flush()
            parsed.headings.append(Heading(i, line))
            pending_marker = None
            quote = None
            continue
        if not stripped.strip():
            flush()
            pending_marker = None
            if stripped:  # 只有空白的行也要保留，否则字节级重建对不上
                parsed.headings.append(Heading(i, line))
            continue
        q = stripped.lstrip().startswith(">")
        if buf and quote is not None and q != quote:
            flush()
        if buf and (len(buf) >= MAX_BLOCK_LINES or sum(len(x) for x in buf) >= MAX_BLOCK_CHARS):
            flush()
        if not buf:
            begin(i, line)
        else:
            buf.append(line)
            end = i
        quote = q
    flush()
    return parsed


def bigrams(s: str) -> str:
    """把规整文本切成重叠二元字，供 FTS5 unicode61 建卷级倒排。"""
    out: list[str] = []
    prev = ""
    for ch in s:
        if ch.isspace():
            prev = ""
            continue
        if prev:
            out.append(prev + ch)
        prev = ch
    return " ".join(out)


def chunks_labeled(text: str) -> tuple[str, float, list[Block]]:
    """兼容旧接口：返回 (mode, conf, blocks)。"""
    p = parse(text)
    return p.mode, p.confidence, p.blocks


def iter_sentences(text: str) -> Iterable[str]:
    return (x for x in _SPLIT_RE.split(text) if x.strip())
