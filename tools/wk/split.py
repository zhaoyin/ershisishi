"""分库：把单库拆成 catalog.db（元数据＋书级路由索引）与 book-*.db（正文与卷级倒排）。

- catalog：书/卷元数据、人物、案件、故事窗、表卷、政权、缺陷、索引文档，以及 `book_fts`
  （每本书整体文本的重叠二元字倒排，只用于「这个词可能在哪几本书」的路由）。
- book-<id>.db：该书自己的 book/volume/heading/passage/vol_fts，卷 id 与 catalog 一致。
- 运行时由 `wk.library.Library` 打开 catalog，按需打开（或下载）分卷库。
"""
from __future__ import annotations

import hashlib
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path

from . import classify, db

CATALOG_TABLES = [
    "meta", "book", "volume", "person", "person_mention", "person_alias", "emperor",
    "person_fact",
    "case_rec", "case_citation", "story_window", "juan_title", "table_volume",
    "ocr_volume", "dynasty_rule", "event_alias", "corpus_defect", "ocr_passage",
    # reference_doc（21 MB 的索引全文）不进分库：分库以正文检索为主，索引文档保留在单库版

]

BOOK_DDL = """
CREATE TABLE book(id INTEGER PRIMARY KEY, code TEXT, title TEXT, folder TEXT,
                  dynasty TEXT, era_from INTEGER, era_to INTEGER);
CREATE TABLE volume(id INTEGER PRIMARY KEY, book_id INTEGER, juan TEXT, juan_label TEXT,
                    category TEXT, title TEXT, path TEXT, line_count INTEGER,
                    sha256 TEXT, canonical INTEGER, variant_of INTEGER);
CREATE TABLE passage(id INTEGER PRIMARY KEY, volume_id INTEGER, seq INTEGER,
                     line_start INTEGER, line_end INTEGER, kind TEXT, confidence REAL,
                     raw TEXT, char_len INTEGER);
CREATE INDEX passage_vol ON passage(volume_id, seq);
CREATE INDEX passage_kind ON passage(kind);
CREATE TABLE heading(id INTEGER PRIMARY KEY, volume_id INTEGER, line INTEGER, raw TEXT);
CREATE VIRTUAL TABLE vol_fts USING fts5(bigram, content='', tokenize='unicode61', detail=none);
CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT);
"""


@dataclass
class SplitReport:
    books: int = 0
    catalog_bytes: int = 0
    book_files: list[tuple[str, int]] = field(default_factory=list)
    seconds: float = 0.0


def settle_source(path: Path) -> None:
    """源库若是 WAL，先 checkpoint 并收回 DELETE。

    为什么必须做：分库时要 `ATTACH` 源库再逐表/逐书复制；源库处于 WAL 时，
    书库连接切 `journal_mode=DELETE` 会抛 `database is locked`（实测可复现），
    整个 split 半途而废。单库交付形态本来也要求没有 -wal/-shm，这里顺手收口。
    """
    conn = sqlite3.connect(str(path), timeout=10)
    try:
        mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
        if str(mode).lower() == "wal":
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            conn.execute("PRAGMA journal_mode=DELETE")
    finally:
        conn.close()


def _copy_table(conn: sqlite3.Connection, src: str, table: str) -> int:
    cols = [r[1] for r in conn.execute(f"PRAGMA {src}.table_info({table})")]
    if not cols:
        return 0
    collist = ",".join(f'"{c}"' for c in cols)
    conn.execute(f'CREATE TABLE "{table}" AS SELECT {collist} FROM {src}."{table}"')
    n = conn.execute(f'SELECT count(*) FROM "{table}"').fetchone()[0]
    return n


def build(src_db: Path, out_dir: Path, verbose: bool = False) -> SplitReport:
    import time

    t0 = time.time()
    settle_source(src_db)
    out_dir.mkdir(parents=True, exist_ok=True)
    for p in out_dir.glob("*.db"):
        p.unlink()
    rep = SplitReport()

    conn = db.open_db(src_db, readonly=True)
    conn.execute("ATTACH DATABASE ? AS src", (str(src_db),))

    cat = out_dir / "catalog.db"
    if cat.exists():
        cat.unlink()
    c = sqlite3.connect(cat)
    c.executescript("PRAGMA journal_mode=OFF;")
    c.execute("ATTACH DATABASE ? AS src", (str(src_db),))
    for table in CATALOG_TABLES:
        _copy_table(c, "src", table)
    # 常用索引
    c.executescript("""
        CREATE INDEX IF NOT EXISTS person_name ON person(name);
        CREATE INDEX IF NOT EXISTS alias_text ON person_alias(alias);
        CREATE INDEX IF NOT EXISTS mention_vol ON person_mention(volume_id, is_primary);
        CREATE INDEX IF NOT EXISTS mention_person ON person_mention(person_id, is_primary);
        CREATE INDEX IF NOT EXISTS case_name ON case_rec(name);
        CREATE INDEX IF NOT EXISTS story_book ON story_window(book_code);
        CREATE INDEX IF NOT EXISTS volume_book ON volume(book_id, juan);
        CREATE VIRTUAL TABLE IF NOT EXISTS book_fts USING fts5(
            bigram, content='', tokenize='unicode61', detail=none);
    """)

    books = conn.execute("SELECT id,code,title FROM book ORDER BY id").fetchall()
    for b in books:
        # 书级路由索引（紧凑版）：卷题 + 每卷前 400 字 + 本书人物名 + 案件关键词 + 故事窗首句
        # 全量正文索引要 38 MB；紧凑版约 2 MB，名字/事件/卷题都能路由，罕见深层词由
        # `Library.search` 回落到"已下载的书"并提示 --book。
        parts: list[str] = []
        for r in conn.execute(
            "SELECT juan_label,title,path FROM src.volume WHERE book_id=?", (b["id"],)
        ):
            parts.append((r["juan_label"] or "") + " " + (r["title"] or "") + " " + (r["path"] or ""))
        for r in conn.execute(
            "SELECT p.raw FROM src.passage p JOIN src.volume v ON v.id=p.volume_id "
            "WHERE v.book_id=? AND p.seq=1", (b["id"],)
        ):
            parts.append((r[0] or "")[:400])
        for r in conn.execute(
            "SELECT DISTINCT p.name FROM src.person_mention m JOIN src.volume v ON v.id=m.volume_id "
            "JOIN src.person p ON p.id=m.person_id WHERE v.book_id=?", (b["id"],)
        ):
            parts.append(r[0])
        for r in conn.execute(
            "SELECT name,keywords FROM src.case_rec WHERE id IN "
            "(SELECT case_id FROM src.case_citation WHERE book_code=?)", (b["title"],)
        ):
            parts.append((r[0] or "") + " " + (r[1] or ""))
        for r in conn.execute(
            "SELECT first_sentence FROM src.story_window WHERE book_code=?", (b["title"],)
        ):
            parts.append((r[0] or "")[:60])
        text = "\n".join(parts)
        c.execute("INSERT INTO book_fts(rowid,bigram) VALUES(?,?)",
                  (b["id"], classify.bigrams(classify.fold(text))))

        dst = out_dir / f"book-{b['id']}.db"
        if dst.exists():
            dst.unlink()
        bc = sqlite3.connect(dst)
        bc.executescript("PRAGMA journal_mode=OFF;")
        bc.executescript(BOOK_DDL)
        bc.execute("ATTACH DATABASE ? AS src", (str(src_db),))
        bc.execute("INSERT INTO book SELECT * FROM src.book WHERE id=?", (b["id"],))
        bc.execute("INSERT INTO volume SELECT * FROM src.volume WHERE book_id=?", (b["id"],))
        bv = [r[0] for r in conn.execute("SELECT id FROM src.volume WHERE book_id=?", (b["id"],))]
        if bv:
            marks = ",".join("?" * len(bv))
            bc.execute(f"INSERT INTO passage SELECT * FROM src.passage WHERE volume_id IN ({marks})", bv)
            bc.execute(f"INSERT INTO heading SELECT * FROM src.heading WHERE volume_id IN ({marks})", bv)
            rows = bc.execute(
                f"SELECT p.volume_id, p.raw FROM passage p WHERE p.volume_id IN ({marks})", bv
            ).fetchall()
            by_vol: dict[int, list[str]] = {}
            for vid, raw in rows:
                by_vol.setdefault(vid, []).append(classify.norm(raw))
            bc.executemany("INSERT INTO vol_fts(rowid,bigram) VALUES(?,?)",
                           [(vid, classify.bigrams("\n".join(parts))) for vid, parts in by_vol.items()])
        for key, val in (("build_id", db.get_meta(conn, "build_id") or ""),
                         ("split", "1"), ("book_code", b["code"])):
            bc.execute("INSERT OR REPLACE INTO meta(key,value) VALUES(?,?)", (key, val))
        bc.commit()
        bc.execute("PRAGMA journal_mode=DELETE")
        bc.commit()
        bc.close()
        size = dst.stat().st_size
        rep.book_files.append((dst.name, size))
        if verbose:
            print(f"  {dst.name}  {size/1e6:.1f} MB", flush=True)
        rep.books += 1

    c.commit()
    c.execute("PRAGMA journal_mode=DELETE")
    c.commit()
    c.close()
    conn.close()
    rep.catalog_bytes = cat.stat().st_size
    rep.seconds = time.time() - t0
    return rep


def manifest(out_dir: Path, build_id: str) -> dict:
    assets = {}
    for p in sorted(out_dir.glob("*.db")):
        data = p.read_bytes()
        assets[p.name] = {"size": len(data), "sha256": hashlib.sha256(data).hexdigest()}
    return {"build_id": build_id, "assets": assets}
