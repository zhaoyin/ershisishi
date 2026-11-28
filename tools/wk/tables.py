"""06 表卷与原件索引 → table_volume / ocr_volume；表卷可用性查询与渲染。

两段：
1. 表卷 `书名｜卷次｜篇名｜状态｜说明｜路径`（166 卷）——状态四级
   **有表体**（可检索）／**仅文字**（只有序文）／**占位**（正文仅「（表略）」）／**极短**。
2. 机读稿册表 `册号｜书名｜册次｜卷次范围｜机读状态｜原件`（38 册）——册号是繁体书名
   （史記／漢書／…），归一到简体书名后与 `book.title` 对齐，供 `table_volume.ocr_no` 回指。

铁律：占位／仅文字卷**没有表体**，只能指路到 06 机读稿或点校本原件，`render()` 必须把
「不得编造条目」写出来；机读稿是 OCR（错率 5–15%），只作线索、不得声称读过扫描件原文。

`book_code` 写 `book.title`（书名，如 `清史稿`），与 indexes/cases/story 口径一致。
"""
from __future__ import annotations

import re
import sqlite3
from pathlib import Path

from . import db, indexes

_SEP = "｜"
_OCR_NO = re.compile(r"机读稿\s*(\d+)")
_TRAD = str.maketrans({"記": "记", "漢": "汉", "書": "书", "遼": "辽"})


def _rows(path: Path) -> tuple[list[list[str]], int]:
    """06 两段的行（都以全角竖线分 6 列）；返回（行, 单列杂行数）。"""
    rows: list[list[str]] = []
    other = 0
    for line in path.read_text("utf-8", errors="replace").splitlines():
        if not line.strip() or line.startswith("#") or line.startswith(">"):
            continue
        cells = [c.strip() for c in line.split(_SEP)]
        if len(cells) != 6:
            other += 1
            continue
        rows.append(cells)
    return rows, other


def _book_title(raw: str) -> str:
    """繁体书名（史記）→ 简体书名（史记）：与 book.title 对齐。"""
    return (raw or "").strip().translate(_TRAD)


def load(conn: sqlite3.Connection, sources: Path) -> int:
    """06-表卷与原件索引 → table_volume（166）／ocr_volume（38），返回表卷行数。"""
    path = indexes.index_file(sources, "06-表卷与原件索引.md")
    vols = indexes.volume_index(conn)
    rows, other = _rows(path)

    ocr_rows: list[tuple] = []
    pdf_of: dict[str, str] = {}
    table_rows: list[tuple] = []
    skipped = 0
    for cells in rows:
        is_table = cells[3] in indexes.TABLE_STATUSES
        if is_table:
            vol = vols.get(indexes.to_posix(cells[5]))
            if vol is None:
                skipped += 1
                continue
            m = _OCR_NO.search(cells[4])
            table_rows.append((vol["title"], cells[1], cells[2], cells[3], cells[4],
                               vol["path"], m.group(1) if m else None, None))
        else:
            no = cells[0]
            if not no.isdigit():
                skipped += 1
                continue
            no = no.zfill(3)
            book = _book_title(cells[1])
            ocr_rows.append((no, book, cells[3], cells[4], cells[5]))
            pdf_of[no] = cells[5]

    conn.execute("DELETE FROM ocr_volume")
    conn.execute("DELETE FROM table_volume")
    conn.executemany(
        "INSERT INTO ocr_volume(no,book_code,juan_range,status,pdf_volume) VALUES(?,?,?,?,?)",
        ocr_rows,
    )
    conn.executemany(
        """INSERT INTO table_volume(book_code,juan,title,status,note,path,ocr_no,pdf_volume)
           VALUES(?,?,?,?,?,?,?,?)""",
        [(b, j, t, st, note, p, o, pdf_of.get(o) if o else None)
         for b, j, t, st, note, p, o, _ in table_rows],
    )
    db.set_meta(conn, "tables.table_volume", str(len(table_rows)))
    db.set_meta(conn, "tables.ocr_volume", str(len(ocr_rows)))
    db.set_meta(conn, "tables.skipped", str(skipped + other))
    conn.commit()          # meta 与数据同一事务提交：留下未提交事务会锁住其它连接
    return len(table_rows)


def _info(row: sqlite3.Row) -> dict:
    info = {
        "book_code": row["book_code"], "juan": row["juan"], "title": row["title"],
        "status": row["status"], "note": row["note"], "path": row["path"],
        "ocr_no": row["ocr_no"], "pdf_volume": row["pdf_volume"],
    }
    return info


def status(conn: sqlite3.Connection, book: str, juan: str) -> dict:
    """查某书某卷的表卷可用性；没有记录返回 `{'status': '未收录'}`。"""
    b = indexes.resolve_book(conn, book)
    if b is None:
        return {"status": "未收录"}
    j = (juan or "").strip()
    row = conn.execute(
        "SELECT * FROM table_volume WHERE book_code=? AND juan=?", (b["title"], j)
    ).fetchone()
    if row is None and j:
        row = conn.execute(
            "SELECT * FROM table_volume WHERE book_code=? AND juan LIKE ? ORDER BY id LIMIT 1",
            (b["title"], j + "%"),
        ).fetchone()
    if row is None:
        return {"status": "未收录"}
    info = _info(row)
    if row["ocr_no"]:
        ocr = conn.execute("SELECT * FROM ocr_volume WHERE no=?", (row["ocr_no"],)).fetchone()
        if ocr is not None:
            info["ocr"] = {"no": ocr["no"], "book_code": ocr["book_code"],
                           "juan_range": ocr["juan_range"], "status": ocr["status"],
                           "pdf_volume": ocr["pdf_volume"]}
    return info


def render(info: dict) -> str:
    """把 `status()` 的结果渲染成可读结论；占位卷必须写明「无表体，不得编造条目」。"""
    st = (info or {}).get("status") or "未收录"
    book = info.get("book_code") or "—"
    juan = info.get("juan") or "—"
    title = info.get("title")
    head = "《%s·%s》%s" % (book, juan, (" " + title) if title else "")
    out = [head]

    if st == "未收录":
        out.append("状态：未收录（06-表卷与原件索引里没有这一卷）")
        out.append("⇒ 无表体：本卷不是表卷、或本库未收该表；不得编造条目。")
        return "\n".join(out)

    out.append("状态：%s" % st)
    if info.get("note"):
        out.append("说明：%s" % info["note"])
    if info.get("path"):
        out.append("路径：%s" % info["path"])
    ocr = info.get("ocr") or {}
    if info.get("ocr_no") or ocr:
        out.append("机读稿：%s 册（%s·%s，%s）"
                   % (ocr.get("no") or info.get("ocr_no") or "—",
                      ocr.get("book_code") or book, ocr.get("juan_range") or "卷次范围未载",
                      ocr.get("status") or "状态未载"))
    if ocr.get("pdf_volume"):
        out.append("原件：%s" % ocr["pdf_volume"])

    if st == "占位":
        out.append("⇒ 无表体，不得编造条目：正文只有「（表略）」，表体须查 06 机读稿"
                   "（机器识别，错率 5–15%）或点校本原件，引用前必须回查原件。")
    elif st == "仅文字":
        out.append("⇒ 无表格本体：只有序文/说明文字，不得编造条目；表体见 06 机读稿或原件。")
    elif st == "极短":
        out.append("⇒ 内容极少（疑为残缺卷），不得编造条目：引用前须核对点校本原件。")
    else:
        out.append("⇒ 可检索（文本式表体）：条目照录原文，引文仍须回库核验。")
    return "\n".join(out)
