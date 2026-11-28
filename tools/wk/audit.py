"""零丢失审计：字节级重建、逐行覆盖、结构计数。

`rebuild()` 是「不丢字」的机器证明：用 `passage.raw` + `heading.raw` 还原每个源文件，
与源文件 sha256 全等才算通过。任何解析 bug 都会在这里暴露。
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from pathlib import Path

import sqlite3


@dataclass
class RebuildReport:
    files: int = 0
    mismatches: list[str] = field(default_factory=list)
    uncovered_lines: int = 0
    seconds: float = 0.0


@dataclass
class CountReport:
    books: int = 0
    volumes: int = 0
    canonical: int = 0
    variants: int = 0
    passages: int = 0
    originals: int = 0
    translations: int = 0
    chars: int = 0


def counts(conn: sqlite3.Connection) -> CountReport:
    r = CountReport()
    q = lambda sql: conn.execute(sql).fetchone()[0]
    r.books = q("SELECT count(*) FROM book")
    r.volumes = q("SELECT count(*) FROM volume")
    r.canonical = q("SELECT count(*) FROM volume WHERE canonical=1")
    r.variants = r.volumes - r.canonical
    r.passages = q("SELECT count(*) FROM passage")
    r.originals = q("SELECT count(*) FROM passage WHERE kind='原文'")
    r.translations = q("SELECT count(*) FROM passage WHERE kind='译文'")
    r.chars = q("SELECT coalesce(sum(char_len),0) FROM passage")
    return r


def rebuild(conn: sqlite3.Connection, corpus: Path) -> RebuildReport:
    import time

    t0 = time.time()
    rep = RebuildReport()
    rows = conn.execute(
        "SELECT id,path,line_count,sha256 FROM volume ORDER BY id"
    ).fetchall()
    for v in rows:
        rep.files += 1
        p = corpus / v["path"]
        try:
            data = p.read_bytes()
        except OSError:
            rep.mismatches.append(f"{v['path']}: 文件缺失")
            continue
        text = data.decode("utf-8", errors="replace")
        lines = text.split("\n")
        if len(lines) != v["line_count"]:
            rep.mismatches.append(f"{v['path']}: 行数 {len(lines)} != {v['line_count']}")
            continue
        arr: list[str | None] = [None] * len(lines)
        for h in conn.execute("SELECT line,raw FROM heading WHERE volume_id=?", (v["id"],)):
            idx = h["line"] - 1
            if 0 <= idx < len(arr):
                arr[idx] = h["raw"]
        ok = True
        for ps in conn.execute(
            "SELECT line_start,line_end,raw FROM passage WHERE volume_id=? ORDER BY seq",
            (v["id"],),
        ):
            parts = ps["raw"].split("\n")
            a, b = ps["line_start"] - 1, ps["line_end"]
            if len(parts) != b - a:
                rep.mismatches.append(
                    f"{v['path']}: 段 {ps['line_start']}-{ps['line_end']} 行数不符"
                )
                ok = False
                break
            arr[a:b] = parts
        if not ok:
            continue
        for i, x in enumerate(arr):
            if x is None:
                if lines[i]:
                    rep.uncovered_lines += 1
                arr[i] = ""
        rebuilt = "\n".join(arr)  # type: ignore[arg-type]
        if hashlib.sha256(rebuilt.encode("utf-8")).hexdigest() != v["sha256"]:
            rep.mismatches.append(f"{v['path']}: 重建 sha256 不符")
    rep.seconds = time.time() - t0
    return rep
