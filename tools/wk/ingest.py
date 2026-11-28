"""语料 → SQLite：book / volume / passage / heading / vol_fts。

关键约束：
- `passage.raw` 保留源文件逐字文本，分块只在行边界断开，因此可以对每个文件做
  sha256 重建校验（见 audit.rebuild）。
- 卷级 FTS 用「重叠二元字 + unicode61 + content='' + detail=none」：实测 0.8 B/字，
  2 字词可原生命中；3+ 字由 bigram AND 粗筛后回到段级 `instr` 精确校验。
- 梁书存在 `_译`/`_en` 重复件：以去后缀的文件名为键，首件 canonical=1，其余 variant_of。
"""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import classify, db

_FOLDER_RE = re.compile(r"^\d+")
_JUAN_RE = re.compile(r"卷[〇零一二三四五六七八九十百千0-9]+[上下]?")
_SUFFIX_RE = re.compile(r"_(译|en)\.md$")
_CN_NUM = "〇零一二三四五六七八九十百千"


@dataclass
class BuildReport:
    books: int = 0
    volumes: int = 0
    canonical: int = 0
    variants: int = 0
    passages: int = 0
    originals: int = 0
    translations: int = 0
    chars: int = 0
    seconds: float = 0.0
    missing: list[str] = field(default_factory=list)


def book_code(folder: str) -> str:
    return _FOLDER_RE.sub("", folder)


def book_title(folder: str) -> str:
    code = book_code(folder)
    for suf in ("_文白对照", "文白对照", "文白"):
        if code.endswith(suf):
            code = code[: -len(suf)]
    return code


def load_book_table(index_path: Path) -> dict[str, dict]:
    """解析 00-目录索引.md 的“书目总表”，拿书名／朝代／期望文件数。"""
    out: dict[str, dict] = {}
    if not index_path.exists():
        return out
    for line in index_path.read_text("utf-8", errors="replace").splitlines():
        if not line.startswith("|"):
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) < 7 or not cells[0].isdigit():
            continue
        no, title, dynasty = cells[0], cells[1], cells[2]
        folder = cells[3].strip("`").strip()
        files = re.sub(r"\D", "", cells[5]) or "0"
        out[folder] = {
            "no": no,
            "title": title,
            "dynasty": dynasty,
            "folder": folder,
            "subdir": cells[4],
            "files": int(files),
        }
    return out


_TITLE_TAIL = ("译文", "白话", "现代汉译", "现代文", "文白对照")


def clean_title(line: str) -> str:
    """卷首标题行 → 干净篇名：去 #、去尾部「译文/白话」等标记。"""
    t = line.lstrip("#").strip()
    t = re.sub(r"\s+", " ", t)
    for tail in _TITLE_TAIL:
        if t.endswith(tail):
            t = t[: -len(tail)].rstrip(" 　·")
    return t


def juan_of(path: Path, title: str) -> str:
    for src in (title, path.stem):
        m = _JUAN_RE.search(src)
        if m:
            return m.group(0)
    stem = path.stem
    m = re.match(r"(\d{3,4})", stem)
    return m.group(1) if m else stem.split("_")[0]


def category_of(folder_code: str, name: str, title: str) -> str:
    t = f"{name} {title}"
    if folder_code == "资治通鉴":
        return "编年"
    for kw in ("本纪", "帝纪"):
        if kw in t:
            return "本纪"
    for kw in ("列传", "传"):
        if kw in t:
            return "列传"
    if "志" in t:
        return "志"
    if "表" in t:
        return "表"
    if "世家" in t:
        return "世家"
    if "载记" in t:
        return "载记"
    return "其他"


def build(conn: sqlite3.Connection, corpus: Path, indexes: Path | None = None,
          verbose: bool = False) -> BuildReport:
    t0 = time.time()
    rep = BuildReport()
    index_path = (indexes or (corpus.parent / "sources" / "indexes")) / "00-目录索引.md"
    table = load_book_table(index_path)

    db.create_schema(conn)
    conn.execute("DELETE FROM vol_fts")
    for tbl in ("heading", "passage", "volume", "book", "reference_doc"):
        conn.execute(f"DELETE FROM {tbl}")

    folders = sorted(p for p in corpus.iterdir() if p.is_dir())
    manifest: dict[str, str] = {}

    for book_id, folder in enumerate(folders, 1):
        meta = table.get(folder.name, {})
        code = book_code(folder.name)
        title = meta.get("title") or book_title(folder.name)
        conn.execute(
            "INSERT INTO book(id,code,title,folder,dynasty) VALUES(?,?,?,?,?)",
            (book_id, code, title, folder.name, meta.get("dynasty")),
        )
        rep.books += 1
        seen: dict[str, int] = {}   # 去重只在同一本书内做（跨书同名卷很常见，不能合并）
        if meta.get("files") and meta["files"] != len(list(folder.rglob("*.md"))):
            rep.missing.append(f"{folder.name}: 索引 {meta['files']} 文件 / 实际 {len(list(folder.rglob('*.md')))}")

        files = sorted(folder.rglob("*.md"))
        fts_rows: list[tuple[int, str]] = []
        for path in files:
            data = path.read_bytes()
            text = data.decode("utf-8", errors="replace")
            digest = hashlib.sha256(data).hexdigest()
            rel = path.relative_to(corpus).as_posix()
            manifest[rel] = digest

            parsed = classify.parse(text)
            title_line = clean_title(parsed.volume_title())
            key = str(path.relative_to(folder).with_name(_SUFFIX_RE.sub(".md", path.name))).lower()
            canon = 0 if key in seen else 1
            cur = conn.execute(
                """INSERT INTO volume(book_id,juan,juan_label,category,title,path,line_count,sha256,canonical)
                   VALUES(?,?,?,?,?,?,?,?,?)""",
                (book_id, juan_of(path, title_line), title_line,
                 category_of(code, path.name, title_line), title_line, rel,
                 parsed.line_count, digest, canon),
            )
            vid = cur.lastrowid
            if canon:
                seen[key] = vid
            else:
                conn.execute("UPDATE volume SET variant_of=? WHERE id=?", (seen[key], vid))
                rep.variants += 1
            rep.volumes += 1
            if len(data) == 0:
                conn.execute(
                    "INSERT INTO corpus_defect(book_code,juan,kind,note) VALUES(?,?,?,?)",
                    (code, juan_of(path, title_line), "空文件", f"上游 0 字节：{rel}"),
                )

            for h in parsed.headings:
                conn.execute(
                    "INSERT INTO heading(volume_id,line,raw) VALUES(?,?,?)", (vid, h.line, h.raw)
                )
            norm_parts: list[str] = []
            for seq, b in enumerate(parsed.blocks, 1):
                nm = classify.norm(b.raw)
                conn.execute(
                    """INSERT INTO passage(volume_id,seq,line_start,line_end,kind,confidence,raw,char_len)
                       VALUES(?,?,?,?,?,?,?,?)""",
                    (vid, seq, b.line_start, b.line_end, b.kind, b.confidence, b.raw, len(nm)),
                )
                rep.passages += 1
                rep.chars += len(nm)
                if b.kind == "原文":
                    rep.originals += 1
                elif b.kind == "译文":
                    rep.translations += 1
                if canon:
                    norm_parts.append(nm)
            if canon:
                fts_rows.append((vid, classify.bigrams("\n".join(norm_parts))))
            if canon:
                rep.canonical += 1

        if hasattr(conn, "executemany"):
            conn.executemany("INSERT INTO vol_fts(rowid,bigram) VALUES(?,?)", fts_rows)
        if verbose:
            print(f"  {folder.name}: {len(files)} 文件", flush=True)

    # 根目录索引文档：保留旧工具 --source index 的检索能力
    if indexes and indexes.is_dir():
        for p in sorted(indexes.glob("*.md")):
            conn.execute(
                "INSERT INTO reference_doc(name,path,kind,text) VALUES(?,?,?,?)",
                (p.stem, p.name, "index", p.read_text("utf-8", errors="replace")),
            )

    rep.seconds = time.time() - t0
    manifest_hash = hashlib.sha256(
        json.dumps(manifest, ensure_ascii=False, sort_keys=True).encode()
    ).hexdigest()
    now = time.strftime("%Y-%m-%dT%H:%M:%S")
    db.set_meta(conn, "schema_version", str(db.SCHEMA_VERSION))
    db.set_meta(conn, "build_id", f"{now}")
    db.set_meta(conn, "corpus_manifest", manifest_hash)
    db.set_meta(conn, "books", str(rep.books))
    db.set_meta(conn, "volumes", str(rep.volumes))
    db.set_meta(conn, "canonical_volumes", str(rep.canonical))
    db.set_meta(conn, "passages", str(rep.passages))
    db.set_meta(conn, "chars", str(rep.chars))
    db.set_meta(conn, "build_seconds", f"{rep.seconds:.1f}")
    conn.commit()
    # 交付形态：单文件、无 -wal/-shm 残留
    try:
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        conn.execute("PRAGMA journal_mode=DELETE")
    except sqlite3.OperationalError:
        pass
    conn.commit()
    return rep


def iter_manifest(corpus: Path):
    for p in sorted(corpus.rglob("*.md")):
        yield p.relative_to(corpus).as_posix(), hashlib.sha256(p.read_bytes()).hexdigest()
