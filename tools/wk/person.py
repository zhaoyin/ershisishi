"""人物档案：按姓名定位 person / person_mention / emperor 并渲染成人读文本。

`locate()` 只读索引建出来的四张表（见 `entities.load`），不碰正文；要证原文仍须回
`search` 读卷。同名异人在这里**不合并**：`persons` 给全部同名条目，
`primary` 取其中最可能与提问匹配的一条（优先有本传、卷数多、且书与该人物记录一致者），
`same_name` 把其余条目列为警告。
"""
from __future__ import annotations

import sqlite3

from . import cli_hint

_PERSON_SQL = """SELECT id,name,courtesy,hao,book_code,juan,note,is_extra,
                        duplicate_of,source
                   FROM person WHERE name=? ORDER BY id"""

_ALIAS_SQL = """SELECT p.id,p.name,p.courtesy,p.hao,p.book_code,p.juan,p.note,
                       p.is_extra,p.duplicate_of,p.source
                  FROM person_alias a JOIN person p ON p.id=a.person_id
                 WHERE a.alias=? ORDER BY p.id"""

_MENTION_SQL = """SELECT v.path,v.juan,v.juan_label,b.title,b.code,m.line,m.is_primary
                    FROM person_mention m
                    JOIN volume v ON v.id=m.volume_id
                    JOIN book b ON b.id=v.book_id
                   WHERE m.person_id=?
                   ORDER BY m.is_primary DESC, b.id, v.id"""

_EMPEROR_SQL = """SELECT temple,era_names,personal_name,path
                    FROM emperor WHERE person_id=?"""


def _hint(name: str) -> str:
    return (
        f"「{name}」在 02-人物字号索引与 03-人物出现索引均未立目（也不在 extra_names 补录）。"
        f"这不等于史无其人：异体字／繁简差异／以单名或称谓出现都会漏收。"
        f"改用全文检索确认——`{cli_hint('search', name)}`；"
        f"帝王先查 07-帝王本纪索引，无名无传者再判「正史未见记载」，"
        f"严禁编造字号与事迹。"
    )


def _rows(conn: sqlite3.Connection, sql: str, arg: object) -> list[sqlite3.Row]:
    try:
        return list(conn.execute(sql, (arg,)))
    except sqlite3.OperationalError:      # 空库／未建表：当作无立目
        return []


def _rank(conn: sqlite3.Connection, rows: list[sqlite3.Row]) -> list[sqlite3.Row]:
    """同名多条目排序：有本传的优先，其次卷数多者，最后按 id 稳定。"""
    if len(rows) < 2:
        return rows
    ids = [r["id"] for r in rows]
    stat: dict[int, tuple[int, int]] = {}
    q = ("SELECT person_id, COUNT(*) n, SUM(is_primary) p FROM person_mention "
         f"WHERE person_id IN ({','.join('?' * len(ids))}) GROUP BY person_id")
    try:
        for r in conn.execute(q, ids):
            stat[r["person_id"]] = (int(r["p"] or 0), int(r["n"] or 0))
    except sqlite3.OperationalError:
        return rows
    return sorted(rows, key=lambda r: (-stat.get(r["id"], (0, 0))[0],
                                       -stat.get(r["id"], (0, 0))[1], r["id"]))


def locate(conn: sqlite3.Connection, name: str) -> dict:
    """按姓名（或异文别名）返回人物档案；查不到不抛异常，只在 hint 里指路全文检索。"""
    key = (name or "").strip()
    rows = _rows(conn, _PERSON_SQL, key) or _rows(conn, _ALIAS_SQL, key)
    rows = _rank(conn, rows)

    info: dict = {
        "name": key, "exists": bool(rows),
        "courtesy": None, "hao": None,
        "persons": [], "primary": None, "mentions": [], "same_name": [],
        "emperor": None, "hint": "",
    }
    if not rows:
        info["hint"] = _hint(key)
        return info

    best = rows[0]
    info["courtesy"] = best["courtesy"]
    info["hao"] = best["hao"]
    info["persons"] = [{"id": r["id"], "name": r["name"], "courtesy": r["courtesy"],
                        "book_code": r["book_code"], "juan": r["juan"],
                        "note": r["note"]} for r in rows]

    rows_m = _rows(conn, _MENTION_SQL, best["id"])
    info["mentions"] = [{"book": m["title"], "juan": m["juan"], "path": m["path"],
                         "line": m["line"], "is_primary": int(m["is_primary"])}
                        for m in rows_m]

    # 只认索引标了 ★／02「字」出处卷的行；没有就返回 None（不拿随机一条冒充本传）
    prim = [m for m in rows_m if m["is_primary"]]
    if prim:
        # 本传优先取与本条记录同书的那一卷（如李密·玄邃 → 旧唐书，而非晋书）
        same = [m for m in prim if best["book_code"] and m["code"] == best["book_code"]]
        pick = (same or prim)[0]
        info["primary"] = {"book": pick["title"], "juan": pick["juan"],
                           "juan_label": pick["juan_label"], "path": pick["path"],
                           "line": pick["line"]}

    info["same_name"] = [{"name": r["name"], "book_code": r["book_code"],
                          "juan": r["juan"]} for r in rows[1:]]

    for r in rows:
        emp = _rows(conn, _EMPEROR_SQL, r["id"])
        if emp:
            e = emp[0]
            info["emperor"] = {"temple": e["temple"], "era_names": e["era_names"],
                               "personal_name": e["personal_name"], "path": e["path"]}
            break
    return info


def render(info: dict) -> str:
    """人读文本：一行概要 + 字号 + 本传 + 出现卷（最多 10）+ 同名异人警告。"""
    name = info.get("name") or ""
    if not info.get("exists"):
        return f"{name}｜未立目\n{info.get('hint', '')}".rstrip()

    courtesy = info.get("courtesy")
    hao = info.get("hao")
    persons = info.get("persons") or []
    zihao = f"字：{courtesy}" if courtesy else "字：—"
    if hao:
        zihao += f"｜号：{hao}"

    primary = info.get("primary") or {}
    mentions = info.get("mentions") or []
    head_bits = [name, zihao]
    if primary:
        head_bits.append(f"本传 {primary.get('book') or ''}·{primary.get('juan') or ''}")
    head_bits.append(f"出现 {len(mentions)} 卷")
    if len(persons) > 1:
        head_bits.append(f"同名 {len(persons)} 条")
    emperor = info.get("emperor")
    if emperor:
        bits = [emperor.get("temple") or "帝纪"]
        if emperor.get("personal_name"):
            bits.append(emperor["personal_name"])
        if emperor.get("era_names"):
            bits.append(f"年号 {emperor['era_names']}")
        head_bits.append("帝王 " + "/".join(bits))

    out = ["｜".join(head_bits), "", "字号", f"  {zihao}"]

    out.append("本传")
    if primary:
        line = f"（第 {primary['line']} 行）" if primary.get("line") else ""
        label = primary.get("juan_label") or ""
        for tail in ("译文", "白话", "现代文"):
            if label.endswith(tail):
                label = label[: -len(tail)].rstrip(" 　·")
        juan = primary.get("juan") or ""
        if label.startswith(juan):
            label = label[len(juan):].lstrip("· 　")
        out.append(f"  《{primary.get('book')}》{primary.get('juan') or ''}"
                   f"{('·' + label) if label and label != primary.get('juan') else ''}{line}")
        out.append(f"  {primary.get('path') or ''}")
    else:
        out.append("  03 索引未标 ★ 本传；按下方出现卷逐卷核。")

    rest = [m for m in mentions if not primary or m["path"] != primary.get("path")]
    if rest:
        shown = rest[:10]
        out.append(f"出现卷（显示 {len(shown)}/{len(rest)}）")
        for i, m in enumerate(shown, 1):
            star = "★" if m["is_primary"] else " "
            out.append(f"  {star}{i:>2}. {m['book']} {m['juan'] or ''}  {m['path']}")
        if len(rest) > len(shown):
            hidden = len(rest) - len(shown)
            books: dict[str, int] = {}
            for m in rest[len(shown):]:
                books[m["book"]] = books.get(m["book"], 0) + 1
            top = "、".join(f"{b}{n}" for b, n in
                            sorted(books.items(), key=lambda kv: -kv[1])[:5])
            out.append(f"  …另 {hidden} 卷（{top}）")

    same = info.get("same_name") or []
    if same:
        out.append(f"同名异人（另 {len(same)} 条，勿合并叙述）")
        for r in same:
            out.append(f"  ⚠ {r['name']}｜{r['book_code'] or '—'}·{r['juan'] or '—'}")

    notes = {p.get("note") for p in persons if p.get("note")}
    for n in sorted(notes):
        out.append(f"注：{n}")
    return "\n".join(out)
