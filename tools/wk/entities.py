"""人物／帝王结构化索引：把 02／03／07 与 meta 三表灌进 person / person_mention /
person_alias / emperor 四张表。

口径与取舍
----------
- **02-人物字号索引**：每行 `名｜字：某｜路径[｜异文：某]`；同一人跨书会有多行。
  以 `(名, 字)` 为人物键——同名的不同人（晋·李密字令伯 / 北齐·李密字希邕 /
  隋·李密字法主、玄邃）自然分行，不被合并。乙区（待核：称谓残留、无姓人名、噪声）
  照常入库但 `note='乙区待核'`；单字名（「国」「宣」这类代词残留）与 6 字以上的
  身份前缀条目（「宣皇帝讳懿」）不予立目。
- **03-人物出现索引**：每行 `名｜N卷｜★本传路径；…｜提及：路径；…`，★ 开头记
  `is_primary=1`。该索引把同名异人**合并成一条**（755 条，行内带「⚠同名异人」），
  无法再按人切分，故这些卷统一挂到该名下的每个人物行——这正是索引的原意（谁在哪
  卷出现），查阅时仍须按朝代/字核对。超过约 40 卷的条目被截断成「…另N卷」，被截断
  的卷号在文件里并不存在，只能丢弃（计数见 LAST_STATS['mention_truncated']）。
  **所以 03 之后还有一步正文重建**：库里若有 passage 表且非空，就用 person 表的
  2–4 字姓名建 trie、分批扫一遍正文，把 (姓名, 卷) 对补进来，与 03 行合并去重；每行
  的 `origin` 记 `index`／`corpus`／`both`，便于区分口径。`is_primary` 仍以 03 的 ★
  为准，并补一条「person.book_code/juan 与该卷一致即为本传」的判定。没有 passage 的
  瘦库（测试里的临时库）自动跳过这一步，行为与旧版 03 口径一致。
- **07-帝王本纪索引**：`检索键｜朝代·号｜《书·卷·篇名》｜年号 …｜自称行摘｜路径[｜⚠]`。
  历代帝王不进 02/03（本纪卷首只写「讳某」），故按检索键首个名字立 person 行再写
  emperor；路径带 `data/` 前缀，去掉后匹配 `volume.path`。
- **meta**：`name_blocklist.md` 的屏蔽词条（名级/行级）先剔除；`extra_names.md` 补录
  进 person（`is_extra=1`），行内 ｜/、 分隔的多个名字各立一行并互为「异文」；
  `aliases.md` 的 ｜ 分组进 `person_alias(kind='异文')`。
- **路径**：索引里是 Windows 写法（`20宋史文白\\现代文\\338_…md`），`\\`→`/`、去 `data/`
  前缀后按 `volume.path` 反查 `volume.id`；查不到的一律跳过并计数，不抛错（语料与索引
  允许不同步）。

幂等：`load()` 每次先清空这四张表再写，可反复调用。
"""
from __future__ import annotations

import re
import sqlite3
import time
from pathlib import Path

from . import db

INDEX_FILES = {
    "courtesy": "02-人物字号索引.md",
    "mentions": "03-人物出现索引.md",
    "emperors": "07-帝王本纪索引.md",
}
META_FILES = {
    "aliases": "aliases.md",
    "extra": "extra_names.md",
    "blocklist": "name_blocklist.md",
}

# person.source 取值，便于反查一条人物记录从哪来
SRC_COURTESY = "02-人物字号索引"
SRC_MENTIONS = "03-人物出现索引"
SRC_EXTRA = "extra_names"
SRC_EMPEROR = "07-帝王本纪索引"

NOTE_YI = "乙区待核"
NOTE_MENTIONS = "仅03出现索引立目（05篇名/补录）"
NOTE_EXTRA = "extra_names 手工补录"

_NAME_RE = re.compile(r"^[\u4e00-\u9fff]{2,5}$")
_TRUNC_RE = re.compile(r"…另(\d+)卷")
_BAR = "｜"

# 最近一次 load() 的解析统计（跳过/截断/来源分布）。load 的返回值受契约约束只给四张表行数。
LAST_STATS: dict[str, int] = {}


# ---------------------------------------------------------------- 基础工具


def _resolve_dirs(sources: Path) -> tuple[Path, Path]:
    """允许传入 skill 根、sources/ 或 sources/indexes/ 三种写法。"""
    src = Path(sources)
    idx = src / "indexes" if (src / "indexes").is_dir() else src
    meta = next((c for c in (src / "meta", src.parent / "meta", idx) if c.is_dir()), idx)
    return idx, meta


def _lines(path: Path) -> list[str]:
    if not path.exists():
        return []
    return path.read_text("utf-8", errors="replace").splitlines()


def norm_path(raw: str) -> str | None:
    """索引路径 → volume.path：反斜杠换正斜杠、去 data/ 前缀。"""
    p = (raw or "").strip().replace("\\", "/")
    while p.startswith("./"):
        p = p[2:]
    if p.startswith("data/"):
        p = p[len("data/"):]
    if not p or not p.endswith(".md"):
        return None
    return p


def is_name(tok: str) -> bool:
    """2–5 个汉字才算人名（挡掉「讳懿」「宣皇帝讳懿」「长子建」以外的噪声与单字残留）。"""
    return bool(_NAME_RE.match(tok))


# ---------------------------------------------------------------- 解析各索引


def load_blocklist(lines: list[str]) -> tuple[set[str], set[tuple[str, str | None]]]:
    """名级 `词条｜理由` 全剔；行级 `词条｜字：某｜理由` 只剔这一对。"""
    names: set[str] = set()
    pairs: set[tuple[str, str | None]] = set()
    for ln in lines:
        s = ln.strip()
        if not s or s.startswith("#"):
            continue
        parts = [p.strip() for p in s.split(_BAR)]
        head = parts[0]
        if not head:
            continue
        if len(parts) >= 2 and parts[1].startswith("字："):
            pairs.add((head, parts[1][2:].strip()))
        else:
            names.add(head)
    return names, pairs


def load_groups(lines: list[str]) -> list[list[str]]:
    """meta 里 ｜/、 分隔的成组名字（aliases.md 与 extra_names.md 共用）。

    行内非人名的部分（如 extra_names.md 里跟在名字后的说明「「海」不在姓氏白名单…」）
    会被 is_name 过滤掉。
    """
    groups: list[list[str]] = []
    for ln in lines:
        s = ln.strip()
        if not s or s.startswith("#"):
            continue
        toks = [t.strip() for t in re.split(r"[｜、]", s)]
        toks = [t for t in toks if is_name(t)]
        if toks:
            groups.append(toks)
    return groups


def parse_courtesy(lines: list[str]) -> list[dict]:
    """02-人物字号索引 → [{name,courtesy,alias,path,zone}]（附录「号」段不解析）。

    附录段是 `号：某｜路径`，只有「号」的字面值、不关联人名，故跳过。
    """
    zone = "甲"
    rows: list[dict] = []
    for ln in lines:
        if ln.startswith("# 甲区"):
            zone = "甲"
            continue
        if ln.startswith("# 乙区"):
            zone = "乙"
            continue
        if ln.startswith("# 附录"):
            zone = "号"
            continue
        if zone == "号" or ln.startswith("#") or ln.startswith(">") or _BAR not in ln:
            continue
        parts = [p.strip() for p in ln.split(_BAR)]
        name = parts[0]
        if not is_name(name):
            continue
        courtesy = alias = path = None
        for q in parts[1:]:
            if not q:
                continue
            if q.startswith("字："):
                courtesy = q[2:].strip() or None
            elif q.startswith("异文："):
                alias = q[3:].strip() or None
            elif path is None and q.endswith(".md"):
                path = q
        if courtesy is None and alias is None and path is None:
            continue
        rows.append({"name": name, "courtesy": courtesy, "alias": alias,
                     "path": path, "zone": zone})
    return rows


def _split_paths(s: str) -> list[str]:
    out: list[str] = []
    for tok in s.split("；"):
        t = tok.strip().lstrip("★").strip()
        if not t or not t.endswith(".md") or _TRUNC_RE.search(t):
            continue
        out.append(t)
    return out


def parse_mentions(lines: list[str]) -> list[dict]:
    """03-人物出现索引 → [{name,primary:[path],mentions:[path]}]（★ 项进 primary）。"""
    out: list[dict] = []
    for ln in lines:
        if ln.startswith("#") or ln.startswith(">") or _BAR not in ln:
            continue
        parts = [p.strip() for p in ln.split(_BAR)]
        name = parts[0]
        if not is_name(name):
            continue
        rest = parts[2:]
        if rest and rest[0].startswith("⚠"):        # ⚠同名异人 提示栏
            rest = rest[1:]
        primary: list[str] = []
        mentions: list[str] = []
        for field in rest:
            if field.startswith("提及：") or field.startswith("提及:"):
                mentions += _split_paths(field[3:])
            else:
                primary += _split_paths(field)
        out.append({"name": name, "primary": primary, "mentions": mentions})
    return out


def parse_emperors(lines: list[str]) -> list[dict]:
    """07-帝王本纪索引 → [{label,keys,temple,era,path,note}]。

    `label` ＝ 第 2 栏「朝代·号」原样（如 `汉·高祖`），用来给帝王记录做去重键：检索键
    本身不可当身份（「高祖」跨 5 位皇帝重复、「寄奴/刘裕」同人两行）。路径恒在第 6 栏
    （⚠ 标记只追加在行尾），体例变动时兜底扫描 .md 栏。
    """
    out: list[dict] = []
    for ln in lines:
        if ln.startswith("#") or ln.startswith(">") or _BAR not in ln:
            continue
        parts = [p.strip() for p in ln.split(_BAR)]
        if len(parts) < 6:
            continue
        path = norm_path(parts[5])
        if path is None:
            path = next((p for p in (norm_path(x) for x in parts[1:]) if p), None)
        if path is None:
            continue
        keys = [k.strip() for k in re.split(r"[、]", parts[0]) if is_name(k.strip())]
        if not keys:
            continue
        court = parts[1]
        label = court or keys[0]
        temple = court.split("·", 1)[1].strip() if "·" in court else court
        era = parts[3]
        if era.startswith("年号"):
            era = era[2:].strip()
        if not era or "未抽到" in era:
            era = None
        note = parts[6] if len(parts) > 6 else None
        out.append({"label": label, "keys": keys, "temple": temple or None,
                    "era": era, "path": path, "note": note})
    return out


# ---------------------------------------------------------------- 灌库


def _volume_index(conn: sqlite3.Connection) -> dict[str, dict]:
    sql = """SELECT v.id, v.path, v.juan, v.juan_label, b.code, b.title
               FROM volume v JOIN book b ON b.id = v.book_id"""
    return {
        r["path"]: {"vid": r["id"], "juan": r["juan"], "juan_label": r["juan_label"],
                    "code": r["code"], "title": r["title"], "path": r["path"]}
        for r in conn.execute(sql)
    }


# ---------------------------------------------------------------- 正文重建人物出现


def _passage_ready(conn: sqlite3.Connection) -> bool:
    """瘦库（只复制了 book/volume 的临时库）没有 passage：跳过重建，保持 03 口径。"""
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='passage'").fetchone()
    if row is None:
        return False
    try:
        return conn.execute("SELECT 1 FROM passage LIMIT 1").fetchone() is not None
    except sqlite3.OperationalError:
        return False


def _build_trie(names: list[str]) -> dict:
    """2–4 字姓名 → 前缀树；终结点存 "" 键（值＝姓名）。"""
    root: dict = {}
    for name in names:
        node = root
        for ch in name:
            nxt = node.get(ch)
            if nxt is None:
                nxt = {}
                node[ch] = nxt
            node = nxt
        node[""] = name
    return root


def _scan_passages(conn: sqlite3.Connection, names: list[str]) -> tuple[dict[str, set[int]], float]:
    """一次性扫 passage（fetchmany 分批，不把全表读进内存），收集 (姓名, 卷) 对。

    只认 2–4 字姓名，扫描器展开到固定 4 层——比逐字带计数器快一倍（实测 82.8M 字约
    13 s）；`trie.get` 落空即剪枝，非姓氏首字不进内层循环。
    """
    trie = _build_trie(names)
    pairs: dict[str, set[int]] = {}
    t0 = time.perf_counter()
    cur = conn.execute("SELECT volume_id, raw FROM passage")
    while True:
        rows = cur.fetchmany(4000)
        if not rows:
            break
        for row in rows:
            vid, raw = row[0], row[1]
            n = len(raw)
            for i in range(n - 1):
                node = trie.get(raw[i])
                if node is None:
                    continue
                node = node.get(raw[i + 1])
                if node is None:
                    continue
                hit = node.get("")
                if hit is not None:
                    pairs.setdefault(hit, set()).add(vid)
                if i + 2 < n:
                    node2 = node.get(raw[i + 2])
                    if node2 is None:
                        continue
                    hit = node2.get("")
                    if hit is not None:
                        pairs.setdefault(hit, set()).add(vid)
                    if i + 3 < n:
                        node3 = node2.get(raw[i + 3])
                        if node3 is not None:
                            hit = node3.get("")
                            if hit is not None:
                                pairs.setdefault(hit, set()).add(vid)
    return pairs, time.perf_counter() - t0


class _Ctx:
    """一次 load() 的解析现场：人物表、别名、提及、跳过计数。"""

    def __init__(self, conn: sqlite3.Connection, sources: Path):
        self.conn = conn
        self.idx_dir, self.meta_dir = _resolve_dirs(sources)
        self.vols = _volume_index(conn)
        self.vol_by_key: dict[tuple[str, str], int] = {}
        for v in self.vols.values():          # 书代码＋卷号 → 卷 id（本传判定用）
            self.vol_by_key.setdefault((v["code"], v["juan"] or ""), v["vid"])
        self.persons: dict[tuple[str, str | None], dict] = {}
        self.by_name: dict[str, list[dict]] = {}
        self.aliases: dict[tuple[int, str, str], None] = {}
        self.mentions: dict[tuple[int, int], int] = {}
        self.origin: dict[tuple[int, int], str] = {}   # index/corpus/both
        self.has_primary: set[int] = set()
        self.emperors: list[dict] = []
        self.block_names: set[str] = set()
        self.block_pairs: set[tuple[str, str | None]] = set()
        self.st: dict[str, int] = {
            "seen_courtesy": 0, "skip_courtesy": 0,
            "seen_mention": 0, "skip_mention": 0,
            "seen_emperor": 0, "skip_emperor": 0,
            "mention_truncated": 0, "mention_truncated_juan": 0,
            "mention_index_rows": 0, "mention_index_pairs": 0,
            "mention_corpus_pairs": 0, "mention_corpus_total": 0,
            "mention_both_pairs": 0,
            "blocked": 0,
        }

    def add(self, name: str, courtesy: str | None, *, note: str | None = None,
            is_extra: int = 0, source: str | None = None) -> dict | None:
        if name in self.block_names or (name, courtesy) in self.block_pairs:
            self.st["blocked"] += 1
            return None
        key = (name, courtesy)
        if key in self.persons:
            return self.persons[key]
        row = {"name": name, "courtesy": courtesy, "hao": None, "note": note,
               "is_extra": is_extra, "source": source, "book_code": None,
               "juan": None, "duplicate_of": None}
        self.persons[key] = row
        self.by_name.setdefault(name, []).append(row)
        return row

    def first(self, name: str) -> dict | None:
        rows = self.by_name.get(name)
        return rows[0] if rows else None

    def resolve(self, path: str | None, kind: str) -> dict | None:
        p = norm_path(path or "")
        if p is None:
            return None
        vol = self.vols.get(p)
        if vol is None:
            self.st[f"skip_{kind}"] += 1
        else:
            self.st[f"seen_{kind}"] += 1
        return vol

    def mark(self, pid: int, vol: dict, primary: bool, origin: str = "index") -> None:
        key = (pid, vol["vid"])
        if primary:
            self.mentions[key] = 1
            self.has_primary.add(pid)
        elif key not in self.mentions:
            self.mentions[key] = 0
        prev = self.origin.get(key)
        self.origin[key] = origin if prev in (None, origin) else "both"

    def alias(self, pid: int, text: str, kind: str = "异文") -> None:
        text = (text or "").strip()
        if is_name(text):
            self.aliases[(pid, text, kind)] = None


def load(conn: sqlite3.Connection, sources: Path) -> dict[str, int]:
    """解析 02/03/07 与 meta，写入 person/person_mention/person_alias/emperor。

    返回 {'persons': n, 'mentions': n, 'aliases': n, 'emperors': n,
    'mentions_corpus': 正文重建补出的行数}。
    幂等：重复调用先清空这四张表再写（含 origin 列）。
    库里没有 passage（瘦库）时跳过正文重建，只按 03 索引建库。
    """
    db.ensure_extensions(conn)
    ctx = _Ctx(conn, sources)
    ctx.block_names, ctx.block_pairs = load_blocklist(
        _lines(ctx.meta_dir / META_FILES["blocklist"]))

    # ---------- 1. 02 字号索引：以 (名, 字) 立人物行，路径＝该人「字」的出处卷
    courtesy_lines = _lines(ctx.idx_dir / INDEX_FILES["courtesy"])
    courtesy_rows = parse_courtesy(courtesy_lines)
    own_paths: dict[tuple[str, str | None], list[dict]] = {}
    own_alias: dict[tuple[str, str | None], list[tuple[str, str]]] = {}
    for r in courtesy_rows:
        key = (r["name"], r["courtesy"])
        row = ctx.add(r["name"], r["courtesy"],
                      note=NOTE_YI if r["zone"] == "乙" else None, source=SRC_COURTESY)
        if row is None:
            continue
        if r["path"]:
            vol = ctx.resolve(r["path"], "courtesy")
            if vol:
                own_paths.setdefault(key, []).append(vol)
                if row["book_code"] is None:
                    row["book_code"], row["juan"] = vol["code"], vol["juan"]
        if r["alias"]:
            own_alias.setdefault(key, []).append((r["alias"], "异文"))

    # ---------- 2. extra_names 手工补录（同组内互为异文）；先于 03，才能保住 is_extra
    for group in load_groups(_lines(ctx.meta_dir / META_FILES["extra"])):
        for tok in group:
            if not ctx.by_name.get(tok):
                ctx.add(tok, None, note=NOTE_EXTRA, is_extra=1, source=SRC_EXTRA)
        for tok in group:
            row = ctx.persons.get((tok, None))
            if row is None:
                continue
            for other in group:
                if other != tok:
                    own_alias.setdefault((tok, None), []).append((other, "异文"))

    # ---------- 3. aliases.md 的 ｜ 分组（同名多行时只挂第一行，避免重复计数）
    for group in load_groups(_lines(ctx.meta_dir / META_FILES["aliases"])):
        for tok in group:
            row = ctx.first(tok)
            if row is None:
                continue
            for other in group:
                if other != tok:
                    own_alias.setdefault((tok, row["courtesy"]), []).append((other, "异文"))

    # ---------- 4. 03 出现索引：同名异人的卷挂到该名下每个人物行
    mention_lines = _lines(ctx.idx_dir / INDEX_FILES["mentions"])
    mention_rows = parse_mentions(mention_lines)
    ctx.st["mention_index_rows"] = len(mention_rows)
    for ln in mention_lines:
        m = _TRUNC_RE.search(ln)
        if m:
            ctx.st["mention_truncated"] += 1
            ctx.st["mention_truncated_juan"] += int(m.group(1))
    for r in mention_rows:
        prim_vols = [v for v in (ctx.resolve(p, "mention") for p in r["primary"]) if v]
        ment_vols = [v for v in (ctx.resolve(p, "mention") for p in r["mentions"]) if v]
        targets = ctx.by_name.get(r["name"])
        if not targets:
            row = ctx.add(r["name"], None, note=NOTE_MENTIONS, source=SRC_MENTIONS)
            targets = [row] if row else []
        for row in targets:
            if row["book_code"] is None and prim_vols:
                row["book_code"], row["juan"] = prim_vols[0]["code"], prim_vols[0]["juan"]
            row.setdefault("_prim", []).extend(prim_vols)
            row.setdefault("_ment", []).extend(ment_vols)

    # ---------- 5. 07 帝王本纪：立 person（帝王不进 02/03）+ emperor
    # 检索键不能当人物键：「高祖」在 5 行不同皇帝上重复、「寄奴/刘裕」是同一人两行，
    # 按检索键首项去重会既错并又错拆。改用「朝代·号」（第 2 栏）作帝王记录名——它把
    # 同一皇帝分卷/分书的多行合并、把不同朝代的同名庙号分开；全部检索键进 person_alias，
    # 因此「秦始皇」「汉高祖」「高祖」仍可按检索键命中。
    for r in parse_emperors(_lines(ctx.idx_dir / INDEX_FILES["emperors"])):
        label = r["label"]
        row = ctx.first(label) or ctx.add(label, None, source=SRC_EMPEROR)
        if row is None:
            continue
        vol = ctx.resolve(r["path"], "emperor")
        if vol is None:
            continue
        if row["book_code"] is None:
            row["book_code"], row["juan"] = vol["code"], vol["juan"]
        row.setdefault("_prim", []).append(vol)     # 本纪卷＝帝王的本传
        for key in r["keys"]:
            own_alias.setdefault((row["name"], row["courtesy"]), []).append((key, "检索键"))
        if row.get("_emperor"):        # 同一皇帝的第二卷：并入同一条帝王记录
            continue
        row["_emperor"] = True
        ctx.emperors.append({"row": row, "temple": r["temple"], "era": r["era"],
                             "personal": r["keys"][0], "vol": vol, "path": vol["path"]})

    # ---------- 6. 清理后写库（幂等）
    for tbl in ("person_mention", "person_alias", "emperor", "person"):
        conn.execute(f"DELETE FROM {tbl}")

    order = list(ctx.persons.values())
    seen: set[str] = set()
    for row in order:
        if row["name"] in seen:
            row["duplicate_of"] = row["name"]       # 同名异人：另有同名的别条
        else:
            seen.add(row["name"])
        cur = conn.execute(
            """INSERT INTO person(name,courtesy,hao,born,died,note,is_extra,
                                  book_code,juan,duplicate_of,source)
               VALUES(?,?,?,NULL,NULL,?,?,?,?,?,?)""",
            (row["name"], row["courtesy"], row["hao"], row["note"], row["is_extra"],
             row["book_code"], row["juan"], row["duplicate_of"], row["source"]))
        row["_pid"] = int(cur.lastrowid)

    for key, vols in own_paths.items():
        row = ctx.persons.get(key)
        if row is not None:
            row.setdefault("_own", []).extend(vols)

    for row in order:
        pid = row["_pid"]
        for vol in row.get("_prim", ()):
            ctx.mark(pid, vol, True)
        for vol in row.get("_ment", ()):
            ctx.mark(pid, vol, False)
        for vol in row.get("_own", ()):
            ctx.mark(pid, vol, pid not in ctx.has_primary)
        for text, kind in own_alias.get((row["name"], row["courtesy"]), ()):
            ctx.alias(pid, text, kind)
    ctx.st["mention_index_pairs"] = len(ctx.mentions)

    # ---------- 6b. 正文重建：03 的「…另N卷」在文件里没有卷号，只能丢弃；改用 passage
    # 直接扫名字，把每个名字真实出现的卷补齐，并与 03 行合并（origin 记来源）。
    if _passage_ready(conn):
        names = [n for n in ctx.by_name if 2 <= len(n) <= 4]
        pairs, seconds = _scan_passages(conn, names)
        ctx.st["mention_corpus_total"] = sum(len(v) for v in pairs.values())
        for name, vids in pairs.items():
            for row in ctx.by_name.get(name, ()):
                pid = row["_pid"]
                own = ctx.vol_by_key.get((row["book_code"], row["juan"] or ""))
                for vid in vids:
                    ctx.mark(pid, {"vid": vid}, vid == own, origin="corpus")
        ctx.st["scan_seconds"] = int(round(seconds))

    # 本传判定（补充 03 缺 ★ 的情形）：person 记录里的 书代码＋卷号 就是本传卷。
    for row in order:
        code, juan = row["book_code"], row["juan"]
        if not code or not juan:
            continue
        vid = ctx.vol_by_key.get((code, juan))
        key = (row["_pid"], vid)
        if vid is not None and key in ctx.mentions:
            ctx.mentions[key] = 1
            ctx.has_primary.add(row["_pid"])

    ctx.st["mention_corpus_pairs"] = sum(1 for v in ctx.origin.values() if v == "corpus")
    ctx.st["mention_both_pairs"] = sum(1 for v in ctx.origin.values() if v == "both")

    conn.executemany(
        "INSERT OR IGNORE INTO person_mention(person_id,volume_id,line,is_primary,origin) "
        "VALUES(?,?,NULL,?,?)",
        [(pid, vid, flag, ctx.origin.get((pid, vid), "index"))
         for (pid, vid), flag in ctx.mentions.items()])
    conn.executemany(
        "INSERT OR IGNORE INTO person_alias(person_id,alias,kind) VALUES(?,?,?)",
        list(ctx.aliases))
    conn.executemany(
        "INSERT OR IGNORE INTO emperor(person_id,temple,era_names,personal_name,"
        "volume_id,path) VALUES(?,?,?,?,?,?)",
        [(e["row"]["_pid"], e["temple"], e["era"], e["personal"],
          e["vol"]["vid"], e["path"]) for e in ctx.emperors])
    conn.commit()

    counts = {
        "persons": conn.execute("SELECT COUNT(*) FROM person").fetchone()[0],
        "mentions": conn.execute("SELECT COUNT(*) FROM person_mention").fetchone()[0],
        "aliases": conn.execute("SELECT COUNT(*) FROM person_alias").fetchone()[0],
        "emperors": conn.execute("SELECT COUNT(*) FROM emperor").fetchone()[0],
        "mentions_corpus": ctx.st["mention_corpus_pairs"],
    }
    LAST_STATS.clear()
    LAST_STATS.update(ctx.st)
    ctx.st.setdefault("scan_seconds", 0)
    LAST_STATS.setdefault("scan_seconds", 0)
    LAST_STATS.update({
        "persons": counts["persons"],
        "persons_courtesy": sum(1 for r in order if r["source"] == SRC_COURTESY),
        "persons_mentions_only": sum(1 for r in order if r["source"] == SRC_MENTIONS),
        "persons_extra": sum(1 for r in order if r["is_extra"]),
        "persons_emperor": sum(1 for r in order if r.get("_emperor")),
        "same_name_rows": sum(1 for r in order if r["duplicate_of"]),
    })
    for key, value in (
        ("mentions.index_rows", ctx.st["mention_index_rows"]),
        ("mentions.index_pairs", ctx.st["mention_index_pairs"]),
        ("mentions.truncated", ctx.st["mention_truncated"]),
        ("mentions.truncated_juan", ctx.st["mention_truncated_juan"]),
        ("mentions.corpus_pairs", ctx.st["mention_corpus_pairs"]),
        ("mentions.corpus_pairs_total", ctx.st["mention_corpus_total"]),
        ("mentions.both_pairs", ctx.st["mention_both_pairs"]),
        ("mentions.scan_seconds", ctx.st["scan_seconds"]),
        ("mentions.total", counts["mentions"]),
    ):
        db.set_meta(conn, key, str(value))
    conn.commit()
    return counts
