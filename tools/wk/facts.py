"""事实卡 `sources/facts/*.md` → person_fact：生卒、别名、可称官职、锚点、禁述。

卡片是人工写的「可回指字段」清单，格式为逐行 `key: value`：

- `aliases`：`|` 分隔的别名（含庙号、尊号、俗称）
- `born`／`died`：整数年，公元前为负；**`born: 0` 是「正史不载生年」**（无下界，
  入库存 NULL），不是公元 0 年
- `identity`：一句话身份/籍贯摘要，行尾挂锚点（`｜365·5`）
- `title_ok`：`|` 分隔的、可据以称呼的官职/封号
- `anchor`：一条一行，`<定位> <摘句>`；定位形如 `365·117`（卷一·行）或 `汉书4·9`
- `banned`：`<正则> => <理由>`，答案出现该人物且命中正则即判 FAIL（理由里带出处）

设计取舍：

- 表只有 `person_fact` 一张，**运行时只读它**；`enrich` 之后删除 `sources/facts/`
  也不影响 `person`／`verify`。发布包（分库版）只随 catalog.db 带这张表。
- 解析不认识的键一律忽略；`banned` 编不过的条目计入 meta（`facts.banned_skipped`），
  不因为一张卡写坏就让 enrich 失败。
- 触发禁述的最小条件是答案里出现**该人物的姓名，或长度 ≥3 的别名**（如「汉文帝」
  「岳武穆」）。2 字别名（「文帝」「代王」）过于宽泛，用它们触发会把别人的事迹
  判成禁述，属误报，故不参与触发。
"""
from __future__ import annotations

import json
import re
import sqlite3
from pathlib import Path

from . import db

_KEY_RE = re.compile(r"^([a-z_]+):\s*(.*)$")
_ANCHOR_REF = re.compile(r"^([^\s「」]+·\d+[^\s「」]*)")
_ANCHOR_TAIL = re.compile(r"｜([^\s｜]+·\d+(?:、[^\s｜]+·\d+)*)")

# 参与入库的键（其余键只用于人读，不入表）
FACT_KEYS = ("aliases", "born", "died", "identity", "title_ok", "anchor", "banned")


def _parse_anchor(value: str) -> dict:
    """`365·117 飞坐系两月…` → {ref:'365·117', text:'飞坐系两月…'}。

    `1566 嘉靖四十五年…｜226·11` 这类以年份开头的条目，定位取尾部 `｜` 后的卷行号。
    """
    v = (value or "").strip()
    m = _ANCHOR_REF.match(v)
    if m:
        return {"ref": m.group(1), "text": v[m.end():].strip()}
    m = _ANCHOR_TAIL.search(v)
    if m:
        return {"ref": m.group(1), "text": v}
    return {"ref": "", "text": v}


def _split_list(value: str) -> list[str]:
    return [x.strip() for x in re.split(r"[|｜]", value or "") if x.strip()]


def _int(value: str) -> int | None:
    try:
        return int((value or "").strip())
    except ValueError:
        return None


def parse_card(path: Path) -> tuple[dict | None, int]:
    """解析一张事实卡 → (记录, 坏 banned 条数)；没有可入库字段时返回 (None, 0)。"""
    raw: dict[str, list[str]] = {}
    for line in path.read_text("utf-8", errors="replace").splitlines():
        if not line.strip() or line.startswith("#") or line.startswith(">"):
            continue
        m = _KEY_RE.match(line)
        if m is None:
            continue
        key, value = m.group(1), m.group(2).strip()
        if key in FACT_KEYS:
            raw.setdefault(key, []).append(value)
    if not raw:
        return None, 0

    banned: list[dict] = []
    bad = 0
    for item in raw.get("banned", []):
        pattern, _, reason = item.partition("=>")
        pattern = pattern.strip()
        if not pattern:
            continue
        try:
            re.compile(pattern)
        except re.error:
            bad += 1
            continue
        banned.append({"re": pattern, "reason": reason.strip()})

    born = _int(raw["born"][0]) if raw.get("born") else None
    died = _int(raw["died"][0]) if raw.get("died") else None
    rec = {
        "name": path.stem,
        "born": None if not born else born,        # 0 ＝「无下界」，入库存 NULL
        "died": died,
        "identity": (raw["identity"][0] if raw.get("identity") else None),
        "aliases": [a for line in raw.get("aliases", []) for a in _split_list(line)],
        "titles": [t for line in raw.get("title_ok", []) for t in _split_list(line)],
        "anchors": [_parse_anchor(v) for v in raw.get("anchor", [])],
        "banned": banned,
        "source": path.name,
    }
    return rec, bad


def facts_dir(sources: Path) -> Path | None:
    """允许传 skill 根、`sources/` 或 `sources/facts/`；找不到事实卡返回 None。"""
    src = Path(sources)
    for cand in (src / "facts", src):
        if cand.is_dir() and any(cand.glob("*.md")):
            return cand
    return None


def load(conn: sqlite3.Connection, sources: Path) -> dict[str, int]:
    """事实卡 → person_fact（幂等重建）；顺带回填 person.born/died。

    返回 {'person_facts': 卡数, 'facts_banned': 禁述条数, 'facts_skipped': 跳过项}。
    没有 facts 目录时不报错：清空表、写 0 统计，其余功能照旧。
    """
    conn.execute(
        """CREATE TABLE IF NOT EXISTS person_fact(
             name TEXT PRIMARY KEY, born INTEGER, died INTEGER, identity TEXT,
             aliases TEXT, titles TEXT, anchors TEXT, banned TEXT, source TEXT)"""
    )
    conn.execute("DELETE FROM person_fact")
    folder = facts_dir(sources)

    cards: list[dict] = []
    skipped = 0
    bad_banned = 0
    if folder is not None:
        for path in sorted(folder.glob("*.md")):
            rec, bad = parse_card(path)
            bad_banned += bad
            if rec is None:
                skipped += 1
                continue
            cards.append(rec)

    conn.executemany(
        """INSERT OR REPLACE INTO person_fact
           (name,born,died,identity,aliases,titles,anchors,banned,source)
           VALUES(?,?,?,?,?,?,?,?,?)""",
        [(c["name"], c["born"], c["died"], c["identity"],
          json.dumps(c["aliases"], ensure_ascii=False),
          json.dumps(c["titles"], ensure_ascii=False),
          json.dumps(c["anchors"], ensure_ascii=False),
          json.dumps(c["banned"], ensure_ascii=False), c["source"]) for c in cards],
    )

    filled = 0
    has_person = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='person'").fetchone()
    if has_person:
        for c in cards:
            if c["born"] is None and c["died"] is None:
                continue
            cur = conn.execute(
                "UPDATE person SET born=coalesce(?,born), died=coalesce(?,died) "
                "WHERE name=?", (c["born"], c["died"], c["name"]))
            filled += int(cur.rowcount or 0)

    db.set_meta(conn, "facts.cards", str(len(cards)))
    db.set_meta(conn, "facts.anchors", str(sum(len(c["anchors"]) for c in cards)))
    db.set_meta(conn, "facts.banned", str(sum(len(c["banned"]) for c in cards)))
    db.set_meta(conn, "facts.banned_skipped", str(bad_banned))
    db.set_meta(conn, "facts.skipped", str(skipped))
    db.set_meta(conn, "facts.person_rows", str(filled))
    conn.commit()
    return {"person_facts": len(cards),
            "facts_banned": sum(len(c["banned"]) for c in cards),
            "facts_skipped": skipped + bad_banned}


# ---------------------------------------------------------------- 运行期读取


def get(conn: sqlite3.Connection, name: str) -> dict | None:
    """按人物姓名取事实卡（未收录返回 None）；老库无表时同样返回 None。"""
    try:
        row = conn.execute(
            "SELECT name,born,died,identity,aliases,titles,anchors,banned,source "
            "FROM person_fact WHERE name=?", ((name or "").strip(),)).fetchone()
    except sqlite3.OperationalError:
        return None
    if row is None:
        return None
    def _load(raw):
        try:
            return json.loads(raw or "[]")
        except ValueError:
            return []
    return {
        "name": row["name"], "born": row["born"], "died": row["died"],
        "identity": row["identity"],
        "aliases": _load(row["aliases"]), "titles": _load(row["titles"]),
        "anchors": _load(row["anchors"]), "banned": _load(row["banned"]),
        "source": row["source"],
    }


def ymd(value: int | None) -> str:
    """年份显示：公元前为负数 → 「前157」。"""
    if value is None:
        return "—"
    return f"前{-value}" if value < 0 else str(value)


def lifespan(fact: dict) -> str:
    """生卒一行：`1103–1142`；生年不载作 `?–1142`。"""
    born, died = fact.get("born"), fact.get("died")
    if born is None and died is None:
        return ""
    return f"{ymd(born) if born is not None else '?'}–{ymd(died)}"


def triggers(fact: dict) -> list[str]:
    """能触发该卡禁述的名字：正名 + 长度 ≥3 的别名（短别名过宽，易误报）。"""
    out = [fact.get("name") or ""]
    out += [a for a in fact.get("aliases") or [] if len(a) >= 3]
    return [t for t in dict.fromkeys(out) if t]


_REFUTE_MARKERS = ("诬", "冤", "构陷", "莫须有", "所谓", "纯属", "并非", "不是",
                   "并无", "实无", "无实据", "不实", "栽赃", "罗织", "强加", "平反")
_SENT_SPLIT = re.compile(r"[。！？；\n]")


def _sentence_context(text: str, start: int, end: int) -> str:
    """命中处所在句（以句末标点/换行切分），用于判断是否是否定/翻案语境。"""
    left = 0
    for m in _SENT_SPLIT.finditer(text, 0, start):
        left = m.end()
    right = len(text)
    m = _SENT_SPLIT.search(text, end)
    if m:
        right = m.start()
    return text[left:right]


def banned_hits(conn: sqlite3.Connection, text: str) -> list[dict]:
    """答案里命中某人物禁述正则的条目：[{name, pattern, reason, quote, refuted, context}]。

    只在答案出现该人名（或 ≥3 字别名）时才检查这张卡，避免无关人名误报。
    `refuted=True` 表示命中所处句含「诬/冤/所谓/并非/纯属…」等否定或翻案词，
    调用方应降级为 WARN 而不是 FAIL——「岳飞被诬谋反」是正确表述，不能判错。
    """
    if not text:
        return []
    try:
        rows = conn.execute("SELECT name,aliases,banned FROM person_fact").fetchall()
    except sqlite3.OperationalError:
        return []
    out: list[dict] = []
    for row in rows:
        try:
            aliases = json.loads(row["aliases"] or "[]")
            banned = json.loads(row["banned"] or "[]")
        except ValueError:
            continue
        if not banned:
            continue
        fact = {"name": row["name"], "aliases": aliases}
        if not any(t and t in text for t in triggers(fact)):
            continue
        for item in banned:
            pattern = (item.get("re") or "").strip()
            if not pattern:
                continue
            try:
                m = re.search(pattern, text)
            except re.error:
                continue
            if m is None:
                continue
            context = _sentence_context(text, m.start(), m.end())
            out.append({
                "name": row["name"],
                "pattern": pattern,
                "reason": item.get("reason") or "",
                "quote": m.group(0),
                "refuted": any(k in context for k in _REFUTE_MARKERS),
                "context": context.strip()[:160],
            })
    return out
