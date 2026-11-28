"""08 案件索引 → case_rec / case_citation；按案件名反查出处。

行格式：`案件名｜时代·类型｜当事人｜检索词｜出处｜按语`。两处要留神：
- 按语列自带 `｜`（`别名：…｜编者按：…`），整行会切出 6 列以上——前 5 列固定，
  余下全部并回「按语」，不要把别名丢进出处。
- 「出处」是多段引用：`《书名·卷次》<Windows 路径>:<行>「摘句」（原文|译文）；《…》…`。
  用正则逐段拆成 `case_citation`；路径按 `volume.path` 反查不到的行跳过（`meta: cases.citation_skipped`）。
  摘句里的 `…` 是索引自带的截断标记，照录不动——引用时以回库核验（verify）为准。
"""
from __future__ import annotations

import re
import sqlite3
from pathlib import Path

from . import db, indexes

_SEP = "｜"
# 《书·卷…》路径:行「摘句」（原文|译文）——路径不含「」:；，摘句不含」
_CITATION_RE = re.compile(
    r"《(?P<ref>[^》]+)》(?P<path>[^「」:；]+?\.md):(?P<line>\d+)"
    r"「(?P<quote>[^」]*)」（(?P<kind>原文|译文)）"
)


def _cases(path: Path) -> tuple[list[list[str]], int]:
    """切出案件行（列数 ≥6）；返回（行列表, 被丢弃的短行数）。"""
    rows: list[list[str]] = []
    short = 0
    for line in path.read_text("utf-8", errors="replace").splitlines():
        if not line.strip() or line.startswith("#") or line.startswith(">"):
            continue
        cells = [c.strip() for c in line.split(_SEP)]
        if len(cells) < 6:
            short += 1
            continue
        rows.append(cells)
    return rows, short


def parse_citations(source: str, vols: dict[str, dict]) -> tuple[list[tuple], int]:
    """「出处」列 → (book_code, juan, path, line, quote, quote_kind) 列表。"""
    out: list[tuple] = []
    skipped = 0
    for m in _CITATION_RE.finditer(source or ""):
        ref = m.group("ref")
        parts = ref.split("·")
        book = parts[0].strip()
        juan = "·".join(p.strip() for p in parts[1:]) or None
        posix = indexes.to_posix(m.group("path"))
        if posix not in vols:
            skipped += 1
            continue
        out.append((book, juan, posix, int(m.group("line")),
                    m.group("quote"), m.group("kind")))
    return out, skipped


def load(conn: sqlite3.Connection, sources: Path) -> int:
    """08-案件索引 → case_rec（254）＋ case_citation，返回案件数。"""
    path = indexes.index_file(sources, "08-案件索引.md")
    vols = indexes.volume_index(conn)
    rows, short = _cases(path)

    conn.execute("DELETE FROM case_citation")
    conn.execute("DELETE FROM case_rec")
    n_cit = 0
    cit_skipped = 0
    for name, era_type, persons, keywords, source, *rest in rows:
        era, _, category = era_type.rpartition("·")
        if not era:                        # 只有「类型」没有时代
            era, category = era_type, None
        note = _SEP.join(rest).strip() or None
        cur = conn.execute(
            "INSERT INTO case_rec(name,era,category,persons,keywords,note) VALUES(?,?,?,?,?,?)",
            (name, era or None, category or None, persons or None, keywords or None, note),
        )
        case_id = cur.lastrowid
        cits, skipped = parse_citations(source, vols)
        cit_skipped += skipped
        conn.executemany(
            """INSERT INTO case_citation(case_id,book_code,juan,path,line,quote,quote_kind)
               VALUES(?,?,?,?,?,?,?)""",
            [(case_id, b, j, p, ln, q, k) for b, j, p, ln, q, k in cits],
        )
        n_cit += len(cits)
    db.set_meta(conn, "cases.records", str(len(rows)))
    db.set_meta(conn, "cases.citations", str(n_cit))
    db.set_meta(conn, "cases.short_rows", str(short))
    db.set_meta(conn, "cases.citation_skipped", str(cit_skipped))
    conn.commit()          # meta 与数据同一事务提交：留下未提交事务会锁住其它连接
    return len(rows)


def _citation_dict(r: sqlite3.Row) -> dict:
    return {"book_code": r["book_code"], "juan": r["juan"], "path": r["path"],
            "line": r["line"], "quote": r["quote"], "quote_kind": r["quote_kind"]}


def find(conn: sqlite3.Connection, name: str) -> list[dict]:
    """按案件名查案；查不到时退一步按别名/检索词包含匹配。返回含 citations 的字典列表。"""
    key = (name or "").strip()
    if not key:
        return []
    rows = list(conn.execute("SELECT * FROM case_rec WHERE name=? ORDER BY id", (key,)))
    if not rows:
        rows = list(conn.execute(
            "SELECT * FROM case_rec WHERE name LIKE ? OR keywords LIKE ? ORDER BY id",
            ("%" + key + "%", "%" + key + "%"),
        ))
    out: list[dict] = []
    for r in rows:
        cits = list(conn.execute(
            "SELECT book_code,juan,path,line,quote,quote_kind FROM case_citation "
            "WHERE case_id=? ORDER BY id", (r["id"],)))
        out.append({
            "id": r["id"], "name": r["name"], "era": r["era"], "category": r["category"],
            "persons": r["persons"], "keywords": r["keywords"], "note": r["note"],
            "citations": [_citation_dict(c) for c in cits],
        })
    return out
