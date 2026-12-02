"""人物档案：按姓名定位 person / person_mention / emperor 并渲染成人读文本。

`locate()` 读索引与正文重建出来的四张表（见 `entities.load`），并挂上 `person_fact`
事实卡；要证原文仍须回 `search` 读卷。同名异人在这里**不合并**：`persons` 给全部同名
条目，`primary` 取其中最可能与提问匹配的一条（优先有本传、卷数多、且书与该人物记录
一致者），`same_name` 把其余条目列为警告。

02/03 未立目的人物（如李自成）不再只给一句 hint：先用 `search.search` 取正文命中，
报「未立目，但全文命中 N 段／涉及 M 卷」并给 5 个《书·卷》示例；真的查不到才回落
到原 hint。任何情况下都不凭记忆补写。
"""
from __future__ import annotations

import sqlite3

from . import cli_hint, facts, search

_PERSON_SQL = """SELECT id,name,courtesy,hao,born,died,book_code,juan,note,is_extra,
                        duplicate_of,source
                   FROM person WHERE name=? ORDER BY id"""

_ALIAS_SQL = """SELECT p.id,p.name,p.courtesy,p.hao,p.born,p.died,p.book_code,p.juan,
                       p.note,p.is_extra,p.duplicate_of,p.source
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


def _fallback(conn: sqlite3.Connection, name: str) -> dict | None:
    """未立目兜底：正文里到底有没有这个人/这个词。

    例子用 `search.search`（排序口径与 `search` 命令一致），段数/卷数单独统计——
    limit=5 只能取到 5 段，拿它当「全文命中 N 段」会低报。
    """
    try:
        hits = search.search(conn, name, limit=5)
    except sqlite3.OperationalError:      # 瘦库没有 passage 表
        return None
    if not hits:
        return None
    row = conn.execute(
        "SELECT COUNT(*), COUNT(DISTINCT volume_id) FROM passage WHERE instr(raw, ?) > 0",
        (name,)).fetchone()
    return {
        "segments": int(row[0]),
        "volumes": int(row[1]),
        "examples": [{"book": h.book, "juan": h.juan, "path": h.path,
                      "line": h.line_start, "kind": h.kind} for h in hits],
    }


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


def locate(conn: sqlite3.Connection, name: str, *, fallback_hook=None) -> dict:
    """按姓名（或异文别名）返回人物档案；查不到不抛异常，只在 hint 里指路全文检索。

    `fallback_hook(name)` 供分库版注入（catalog 没有 passage，只能按已下载的分卷库统计）；
    不传时用本库的 `_fallback`。
    """
    key = (name or "").strip()
    rows = _rows(conn, _PERSON_SQL, key) or _rows(conn, _ALIAS_SQL, key)
    rows = _rank(conn, rows)

    info: dict = {
        "name": key, "exists": bool(rows),
        "courtesy": None, "hao": None,
        "persons": [], "primary": None, "mentions": [], "same_name": [],
        "emperor": None, "hint": "", "fact": None, "fallback": None,
    }
    if not rows:
        info["fact"] = facts.get(conn, key)     # 事实卡独立于 person 表：14 张卡里 4 张没立目
        info["fallback"] = (fallback_hook(key) if fallback_hook is not None
                            else _fallback(conn, key))
        info["hint"] = _hint(key)
        return info

    best = rows[0]
    info["courtesy"] = best["courtesy"]
    info["hao"] = best["hao"]
    info["fact"] = facts.get(conn, best["name"])
    info["persons"] = [{"id": r["id"], "name": r["name"], "courtesy": r["courtesy"],
                        "born": r["born"], "died": r["died"],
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


def _trim(text: str, width: int = 70) -> str:
    """摘要行：去 markdown 强调符，超长截断。"""
    t = (text or "").replace("**", "").strip()
    return t if len(t) <= width else t[:width] + "…"


def _summary(text: str, width: int = 70) -> str:
    """identity 摘要：去强调符，行尾 `｜365·5` 的定位改写成〔365·5〕保留。"""
    head, sep, ref = (text or "").replace("**", "").strip().partition("｜")
    head = head.strip()
    if len(head) > width:
        head = head[:width] + "…"
    ref = ref.strip()
    return f"{head}〔{ref}〕" if sep and ref else head


def _fact_lines(fact: dict, expand: bool) -> list[str]:
    """事实卡段落：默认只给生卒 + 身份摘要，`expand` 再展开别名/可称/锚点/禁述。"""
    out = ["事实"]
    life = facts.lifespan(fact)
    line = f"  生卒 {life}" if life else "  生卒 —"
    summary = _summary(fact.get("identity") or "")
    if summary:
        line += f"｜{summary}"
    out.append(line)
    if not expand:
        return out
    if fact.get("aliases"):
        out.append("  别名 " + "、".join(fact["aliases"]))
    if fact.get("titles"):
        out.append("  可称 " + "、".join(fact["titles"]))
    anchors = fact.get("anchors") or []
    if anchors:
        out.append(f"  锚点（{len(anchors)}）")
        for a in anchors:
            out.append(f"    {a.get('ref') or '—'} {_trim(a.get('text') or '', 90)}")
    banned = fact.get("banned") or []
    if banned:
        out.append(f"  禁述（{len(banned)} 条，命中即 FAIL）")
        for b in banned:
            out.append(f"    · {b.get('re') or ''} → {_trim(b.get('reason') or '', 80)}")
    return out


def render(info: dict, expand: bool = False) -> str:
    """人读文本：概要 + 字号 + 事实卡 + 本传 + 出现卷（最多 10）+ 同名异人警告。

    `expand=True`（`person NAME --facts`）展开别名/可称官职/锚点/禁述。
    """
    name = info.get("name") or ""
    if not info.get("exists"):
        fact = info.get("fact") or {}
        fb = info.get("fallback")
        if fb:
            out = [f"{name}｜未立目，但全文命中 {fb['segments']} 段／涉及 {fb['volumes']} 卷"]
        else:
            out = [f"{name}｜未立目"]
        if fact:
            out.extend(_fact_lines(fact, expand))
        if fb:
            out.append(f"正文命中示例（前 {len(fb['examples'])} 段）：")
            for e in fb["examples"]:
                out.append(f"  《{e['book']}·{e['juan'] or ''}》 {e['path']}:{e['line']} [{e['kind']}]")
            if fb.get("missing"):
                lost = "、".join(fb["missing"][:5]) + ("…" if len(fb["missing"]) > 5 else "")
                out.append(f"⚠ 只检索了已下载的分卷库：缺 {lost}，相关命中未计入")
        out.append(info.get("hint", ""))
        return "\n".join(out).rstrip()

    courtesy = info.get("courtesy")
    hao = info.get("hao")
    persons = info.get("persons") or []
    zihao = f"字：{courtesy}" if courtesy else "字：—"
    if hao:
        zihao += f"｜号：{hao}"

    primary = info.get("primary") or {}
    mentions = info.get("mentions") or []
    fact = info.get("fact") or {}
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
    if fact:
        out.extend(_fact_lines(fact, expand))
    elif expand:
        out.append("事实")
        out.append(f"  无事实卡（sources/facts/{name}.md 不存在）")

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
