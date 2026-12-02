"""两级检索：卷级 bigram FTS 粗筛 → 段级精确子串校验。

- 多词：按 `[\\s,，、;；]+` 切分，默认 AND（每个词都要在同一段落命中），`mode='or'` 为 OR；
- 2 字及以上：`vol_fts` 用重叠二元字 MATCH 粗筛卷，再在候选卷的段落里 `instr` 精确匹配；
  多词 AND 时卷级取各词候选卷的交集、OR 时取并集（被 cap 截断的集合不参与约束，
  宁可多扫几卷也不漏）；
- 1 字：无法切二元字，退化为段落 `instr`（不设卷级候选，命中即由段级校验兜底）；
- 繁简／异体：每个词分别用 zhconv 生成查询变体，任一变体命中即算该词（原文展示不改写）。

零假阳性：段级条件是对每个词的 `instr` 组合，没有 FTS 的模糊性参与最终判定。
"""
from __future__ import annotations

import re
import sqlite3
from collections import Counter
from dataclasses import dataclass, field
from typing import Iterable

from . import classify

_ORDER = {"列传": 0, "本纪": 1, "编年": 2, "世家": 3, "载记": 4, "志": 5, "表": 6, "其他": 7}
_SEP_RE = re.compile(r"[\s,，、;；]+")
CAP = 400          # 卷级候选上限：达到上限说明集合被截断，不能当完整集合用于约束


@dataclass
class Evidence:
    book: str
    code: str
    path: str
    juan: str
    juan_label: str
    category: str
    line_start: int
    line_end: int
    kind: str
    text: str
    match: str = ""


def variants(term: str) -> list[str]:
    out = [term]
    try:
        import zhconv  # type: ignore

        for target in ("zh-cn", "zh-tw"):
            v = zhconv.convert(term, target)
            if v and v not in out:
                out.append(v)
    except Exception:
        pass
    return out


def _bigram_expr(term_fold: str) -> str | None:
    grams: list[str] = []
    prev = ""
    for ch in term_fold:
        if ch.isspace():
            prev = ""
            continue
        if prev:
            grams.append(prev + ch)
        prev = ch
    if not grams:
        return None
    # 用前 8 个二元字做路由（足够收敛，且避免长句把候选压到 0）
    return " AND ".join(f'"{g}"' for g in grams[:8])


def candidate_volumes(conn: sqlite3.Connection, term: str, cap: int = CAP) -> list[int]:
    """卷级粗筛：返回 FTS 命中的卷 id（最多 cap 条；无 bigram 或 FTS 不可用时为空）。"""
    expr = _bigram_expr(classify.fold(term))
    if not expr:
        return []
    try:
        rows = conn.execute(
            "SELECT rowid FROM vol_fts WHERE vol_fts MATCH ? LIMIT ?", (expr, cap)
        ).fetchall()
    except sqlite3.OperationalError:
        return []
    return [r[0] for r in rows]


def split_terms(term: str) -> list[str]:
    """多词检索的切分：空白／逗号／顿号／分号。返回去空片段（保序）。"""
    return [t for t in _SEP_RE.split((term or "").strip()) if t]


def _candidate_ids(conn: sqlite3.Connection, word: str, cap: int = CAP) -> set[int] | None:
    """单个词的候选卷集合；`None` ＝这个词不能提供约束。

    不能约束的情形：单字没有 bigram、`vol_fts` 不可用（瘦库／分库老库）、FTS 查不到
    （索引可能为空或滞后——旧版就按「无约束」处理）、命中被 cap 截断。空集合一律当
    「不可约束」而不是「确定不存在」：错杀整条 AND 的代价远大于多扫一遍正文。
    """
    expr = _bigram_expr(classify.fold(word))
    if not expr:
        return None
    try:
        rows = conn.execute(
            "SELECT rowid FROM vol_fts WHERE vol_fts MATCH ? LIMIT ?", (expr, cap)
        ).fetchall()
    except sqlite3.OperationalError:
        return None
    ids = {r[0] for r in rows}
    if not ids or len(ids) >= cap:
        return None
    return ids


def _volume_constraint(conn: sqlite3.Connection, words: list[str],
                       mode: str) -> tuple[set[int] | None, bool]:
    """多词的卷级约束：(候选卷, 是否确定为空)。

    AND 取可约束词的交集；OR 只有在每个词都可约束时才取并集，否则放弃卷级约束
    （段级 instr 才是最终判据，这里只做加速）。
    """
    sets = [_candidate_ids(conn, w) for w in words]
    if mode == "or":
        if any(s is None for s in sets):
            return None, False
        out = set().union(*sets) if sets else set()
        return out, not out
    known = [s for s in sets if s is not None]
    if not known:
        return None, False
    out = set(known[0])
    for s in known[1:]:
        out &= s
    if not out:                          # 候选卷交集为空 → 不可能有段落同时含全部词
        return None, True
    return out, False


def _word_clause(column: str, group: list[str]) -> str:
    """一个词的全部繁简变体：任一命中即算该词命中。"""
    return "(" + " OR ".join([f"instr({column}, ?) > 0"] * len(group)) + ")"


def search(conn: sqlite3.Connection, term: str, *, book: str | None = None,
           category: str | None = None, kind: str | None = None,
           limit: int = 8, excerpt: int = 160, mode: str = "and") -> list[Evidence]:
    """检索：多词默认 AND，`mode='or'` 为 OR；每个词保留繁简变体。"""
    words = split_terms(term)
    if not words:
        return []
    mode = "or" if str(mode or "").lower() == "or" else "and"
    groups = [variants(w) for w in words]
    ids, empty = _volume_constraint(conn, words, mode)
    if empty:
        return []

    where: list[str] = ["v.canonical=1"]
    params: list[object] = []
    if book:
        where.append("(b.code = ? OR b.title = ? OR b.folder = ?)")
        params += [book, book, book]
    if category:
        where.append("v.category = ?")
        params.append(category)
    if ids is not None:
        where.append(f"v.id IN ({','.join('?' * len(ids))})")
        params += sorted(ids)
    joiner = " AND " if mode == "and" else " OR "
    where.append("(" + joiner.join(_word_clause("p.raw", g) for g in groups) + ")")
    for g in groups:
        params += g
    if kind in ("原文", "译文", "待核"):
        where.append("p.kind = ?")
        params.append(kind)
    def fetch(extra: list[str], extra_params: list[object], cap: int) -> list[sqlite3.Row]:
        sql = f"""
            SELECT p.id AS pid, p.line_start, p.line_end, p.kind, p.raw,
                   v.id AS vid, v.path, v.juan, v.juan_label, v.category,
                   b.title, b.code
            FROM passage p
            JOIN volume v ON v.id = p.volume_id
            JOIN book b ON b.id = v.book_id
            WHERE {' AND '.join(where + extra)}
            LIMIT {cap}
        """
        return conn.execute(sql, params + extra_params).fetchall()

    rows = list(fetch([], [], 400))
    primary: set[int] = set()
    for w in words:
        primary |= _primary_volumes(conn, w)
    if primary:
        # 常见词（如「飞」「城」）命中远超 400 段，LIMIT 400 会把本传卷挤出行集；
        # 人名的本传优先是既有契约，单独补一次本传卷查询，保证它进入候选。
        seen = {r["pid"] for r in rows}
        marks = ",".join("?" * len(primary))
        extra = fetch([f"v.id IN ({marks})"], sorted(primary), 80)
        rows += [r for r in extra if r["pid"] not in seen]
    flat = [t for g in groups for t in g]
    vol_hits = Counter(r["vid"] for r in rows)   # 命中段落越多的卷，越可能是该词的主题卷

    # 排序：本传优先 → 原文优先 → 卷类 → 卷号 → 段序
    def key(r):
        head = r["raw"].lstrip("　 >")
        starts = any(head.startswith(t) for t in flat)
        strong = starts and len(r["raw"].strip()) >= 20   # 开传式段落优先，纯篇名行压后
        return (
            0 if r["vid"] in primary else 1,
            0 if strong else 1,
            -vol_hits.get(r["vid"], 0),
            0 if starts else 1,
            0 if r["kind"] == "原文" else 1,
            _ORDER.get(r["category"], 9),
            r["path"],
            r["line_start"],
        )

    evs: list[Evidence] = []
    for r in sorted(rows, key=key)[:limit]:
        evs.append(
            Evidence(
                book=r["title"], code=r["code"], path=r["path"], juan=r["juan"],
                juan_label=r["juan_label"] or "", category=r["category"] or "",
                line_start=r["line_start"], line_end=r["line_end"],
                kind=r["kind"], text=_excerpt(r["raw"], flat, excerpt),
            )
        )
    return evs


def _primary_volumes(conn: sqlite3.Connection, term: str) -> set[int]:
    """人名检索时把其本传卷排到前面（person_mention.is_primary）。"""
    try:
        rows = conn.execute(
            "SELECT pm.volume_id FROM person_mention pm "
            "JOIN person p ON p.id=pm.person_id "
            "WHERE p.name=? AND pm.is_primary=1", (term,)).fetchall()
    except sqlite3.OperationalError:
        return set()
    return {r[0] for r in rows}


def _excerpt(raw: str, terms: Iterable[str], width: int) -> str:
    """以最早出现的检索词为中心截取；同位置取更长的词（多词 AND 时更好看上下文）。"""
    best: tuple[int, str] | None = None
    for t in terms:
        i = raw.find(t)
        if i < 0:
            continue
        if best is None or i < best[0] or (i == best[0] and len(t) > len(best[1])):
            best = (i, t)
    if best is None:
        return raw[: width * 2]
    i, t = best
    a = max(0, i - width // 2)
    b = min(len(raw), i + len(t) + width // 2)
    return ("…" if a else "") + raw[a:b] + ("…" if b < len(raw) else "")


def search_exact(conn: sqlite3.Connection, text: str, limit: int = 30) -> list[sqlite3.Row]:
    """按归一化文本找段落（引文核验用）。返回 passage+volume+book 行。"""
    needle = classify.norm(text)
    if len(needle) < 2:
        return []
    cids = candidate_volumes(conn, needle[:20])
    sql = """
        SELECT p.id, p.line_start, p.line_end, p.kind, p.raw,
               v.path, v.juan, v.juan_label, v.category, v.book_id,
               b.title, b.code
        FROM passage p JOIN volume v ON v.id=p.volume_id JOIN book b ON b.id=v.book_id
    """
    params: list[object] = []
    if cids:
        sql += f" WHERE v.id IN ({','.join('?' * len(cids))})"
        params += cids
    sql += " LIMIT 5000"
    out = []
    for r in conn.execute(sql, params):
        if needle in classify.norm(r["raw"]):
            out.append(r)
            if len(out) >= limit:
                break
    return out


def juan_title(conn: sqlite3.Connection, book: str, juan: str) -> str:
    row = conn.execute(
        "SELECT title FROM volume WHERE juan=? AND book_id=(SELECT id FROM book WHERE code=? OR title=? LIMIT 1)",
        (juan, book, book),
    ).fetchone()
    return row["title"] if row and row["title"] else ""
