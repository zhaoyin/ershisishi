"""两级检索：卷级 bigram FTS 粗筛 → 段级精确子串校验。

- 2 字及以上：`vol_fts` 用重叠二元字 MATCH 粗筛卷，再在候选卷的段落里 `instr` 精确匹配；
- 1 字：退化为段落 LIKE（带 LIMIT，命中即停）；
- 繁简／异体：用 zhconv 生成查询变体，任一变体命中即算（原文展示不改写）。
"""
from __future__ import annotations

import re
import sqlite3
from collections import Counter
from dataclasses import dataclass, field
from typing import Iterable

from . import classify

_ORDER = {"列传": 0, "本纪": 1, "编年": 2, "世家": 3, "载记": 4, "志": 5, "表": 6, "其他": 7}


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


def candidate_volumes(conn: sqlite3.Connection, term: str, cap: int = 400) -> list[int]:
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


def _variants_clause(column: str, terms: list[str]) -> tuple[str, list[str]]:
    clause = " OR ".join([f"instr({column}, ?) > 0"] * len(terms))
    return f"({clause})", list(terms)


def search(conn: sqlite3.Connection, term: str, *, book: str | None = None,
           category: str | None = None, kind: str | None = None,
           limit: int = 8, excerpt: int = 160) -> list[Evidence]:
    if not term.strip():
        return []
    terms = variants(term)
    ids = candidate_volumes(conn, term)
    where: list[str] = ["v.canonical=1"]
    params: list[object] = []
    if book:
        where.append("(b.code = ? OR b.title = ? OR b.folder = ?)")
        params += [book, book, book]
    if category:
        where.append("v.category = ?")
        params.append(category)
    if ids:
        where.append(f"v.id IN ({','.join('?' * len(ids))})")
        params += ids
    clause, tparams = _variants_clause("p.raw", terms)
    where.append(clause)
    params += tparams
    if kind in ("原文", "译文", "待核"):
        where.append("p.kind = ?")
        params.append(kind)
    sql = f"""
        SELECT p.id AS pid, p.line_start, p.line_end, p.kind, p.raw,
               v.id AS vid, v.path, v.juan, v.juan_label, v.category,
               b.title, b.code
        FROM passage p
        JOIN volume v ON v.id = p.volume_id
        JOIN book b ON b.id = v.book_id
        WHERE {' AND '.join(where)}
        LIMIT 400
    """
    rows = conn.execute(sql, params).fetchall()
    primary = _primary_volumes(conn, term.strip())
    vol_hits = Counter(r["vid"] for r in rows)   # 命中段落越多的卷，越可能是该词的主题卷

    # 排序：本传优先 → 原文优先 → 卷类 → 卷号 → 段序
    def key(r):
        head = r["raw"].lstrip("　 >")
        starts = any(head.startswith(t) for t in terms)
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
                kind=r["kind"], text=_excerpt(r["raw"], terms, excerpt),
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
    for t in terms:
        i = raw.find(t)
        if i >= 0:
            a = max(0, i - width // 2)
            b = min(len(raw), i + len(t) + width // 2)
            return ("…" if a else "") + raw[a:b].replace("\n", "\n") + ("…" if b < len(raw) else "")
    return raw[: width * 2]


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
