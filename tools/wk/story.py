"""04 故事窗 → story_window；讲史抽签／续讲／签号核验。

**签号是唯一凭证**：`ticket(book, path, s, e) = sha1('book|path|s|e')[:6].upper()`，
`book`／`path` 用**索引里的原始字符串**（`01史记文白`＋反斜杠路径），与旧台账
两本台账 `_draw_log.md`／`story_log.md` 逐字一致——旧签号在新库里照样能对账。

抽签口径（与旧 pick_story.py 相同）：**分层等概率**——先等概率选书，再书内等概率选窗；
`no_repeat` 按旧台账里最近的几本书轮换（台账读不到就当没讲过，不因此抽不出签）。
`dynasty` 走 `dynasty_rule`：歧义朝名（宋/魏/齐…）拒绝并列出候选；`books` 只认整部书的目录名，
**不把通鉴算进来**——通鉴按纪分卷、窗口没有纪标签，拉全 294 卷必然抽到别朝的故事。

`draw()` 返回项的 `book` 是目录名（`01史记文白`，签号要用），`path` 是 `volume.path`
（POSIX，可直接 Read `corpus/<path>`），`raw_path` 是索引里的 Windows 写法（复算签号用）。
"""
from __future__ import annotations

import hashlib
import random
import re
import time
import sqlite3
from pathlib import Path

from . import db, indexes

_TICKET_RE = re.compile(r"[#＃]\s*([0-9A-Fa-f]{6})(?![0-9A-Fa-f])")
_SEP = "｜"

_WIN_SQL = """SELECT w.id, w.line_start, w.line_end, w.score, w.first_sentence, w.ticket,
                     v.id AS vid, v.path, v.juan, v.title AS juan_title, v.book_id,
                     b.folder, b.code, b.title AS book_title, b.dynasty
                FROM story_window w
                JOIN volume v ON v.id = w.volume_id
                JOIN book b ON b.id = v.book_id"""


# ---------------------------------------------------------------- 签号
def ticket(book: str, path: str, s: int, e: int) -> str:
    """签号：sha1(f'{book}|{path}|{s}|{e}') 前 6 位大写（旧台账同算法，逐字兼容）。"""
    raw = "%s|%s|%d|%d" % (book, path, s, e)
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:6].upper()


# ---------------------------------------------------------------- 装载
def load(conn: sqlite3.Connection, sources: Path) -> int:
    """04-故事精选索引 → story_window，返回窗口数。

    只取 5 列且第 2/3/4 列都是数字的行（文件前部的「书节目录」是 3 列：书名｜起行–止行｜N 窗）。
    路径反查不到卷的行跳过并计数（meta: story.skipped）。
    """
    path = indexes.index_file(sources, "04-故事精选索引.md")
    vols = indexes.volume_index(conn)
    rows: list[tuple[int, int, int, int, str | None, str, str]] = []
    skipped = 0
    seen: set[tuple[int, int, int]] = set()
    for line in path.read_text("utf-8", errors="replace").splitlines():
        if not line.strip() or line.startswith("#") or line.startswith(">"):
            continue
        cells = [c.strip() for c in line.split(_SEP)]
        if len(cells) != 5:
            continue
        raw_path, s, e, score, first = cells
        if not (s.isdigit() and e.isdigit() and score.isdigit()):
            continue                      # 书节目录行／说明行
        book = indexes.to_posix(raw_path).split("/")[0]
        vol = vols.get(indexes.to_posix(raw_path))
        if vol is None:
            skipped += 1
            continue
        key = (vol["vid"], int(s), int(e))
        if key in seen:
            skipped += 1
            continue
        seen.add(key)
        rows.append((vol["vid"], int(s), int(e), int(score), first or None,
                     ticket(book, raw_path, int(s), int(e)), vol["title"]))

    conn.execute("DELETE FROM story_window")
    conn.executemany(
        """INSERT INTO story_window(volume_id,line_start,line_end,score,first_sentence,ticket,book_code)
           VALUES(?,?,?,?,?,?,?)""",
        rows,
    )
    db.set_meta(conn, "story.windows", str(len(rows)))
    db.set_meta(conn, "story.skipped", str(skipped))
    conn.commit()          # meta 与数据同一事务提交：留下未提交事务会锁住其它连接
    return len(rows)


# ---------------------------------------------------------------- 抽签
def record_draw(log_path: str | Path | None, picks: list[dict]) -> bool:
    """把抽到的签追加进台账（旧格式：时间｜书名｜路径｜起行｜止行｜情节分）。

    台账只用于 `--no-repeat` 轮换，写不了（安装目录只读）就返回 False，不影响本次抽签。
    """
    if not log_path or not picks:
        return False
    p = Path(log_path)
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        fresh = not p.exists() or p.stat().st_size == 0
        with open(p, "a", encoding="utf-8") as fh:
            if fresh:
                fh.write("# 抽签记录（append-only，由 story draw 追加，不要手改）\n")
            stamp = time.strftime("%Y-%m-%d %H:%M:%S")
            for item in picks:
                cells = [stamp, item.get("book") or "", item.get("raw_path") or item.get("path") or "",
                         str(item.get("line_start") or 0), str(item.get("line_end") or 0),
                         str(item.get("score") or 0)]
                fh.write(_SEP.join(cells) + "\n")
        return True
    except OSError:
        return False


def _recent_books(log_path: str | Path | None, limit: int) -> list[str]:
    """旧台账（`时间｜书名｜路径｜起行｜止行｜情节分`）→ 最近讲过的书（去重，最新在前）。"""
    if not log_path or limit <= 0:
        return []
    p = Path(log_path)
    if not p.is_file():
        return []
    out: list[str] = []
    for line in reversed(p.read_text("utf-8", errors="replace").splitlines()):
        if not line.strip() or line.startswith("#") or line.startswith(">"):
            continue
        cells = [c.strip() for c in line.split(_SEP)]
        if len(cells) < 2 or not cells[1]:
            continue
        if cells[1] not in out:
            out.append(cells[1])
            if len(out) >= limit:
                break
    return out


def _book_hit(row: sqlite3.Row, key: str) -> bool:
    """书名／目录名／目录（含前导数字）任一命中即算；也允许子串（沿用旧 --book 口径）。"""
    return key in (row["folder"] or "") or key in (row["book_title"] or "")


def _dynasty_folders(conn: sqlite3.Connection, dynasty: str, books: list[sqlite3.Row]) -> set[str]:
    """朝名 → 本库书目录名集合。歧义朝名（宋=刘宋/赵宋）直接拒绝，不猜。"""
    rules = list(conn.execute("SELECT name,regime,books FROM dynasty_rule"))
    if not rules:
        raise ValueError("dynasty_rule 为空：先跑 indexes.load（政权消歧表未建）")
    cands = [r for r in rules if r["name"] == dynasty]
    if not cands:
        cands = [r for r in rules if (r["name"] or "").startswith(dynasty)]
    if len(cands) > 1:
        raise ValueError(
            "「%s」是歧义朝名，不能直接抽签；请二选一：%s"
            % (dynasty, "、".join(r["name"] for r in cands))
        )
    if not cands:
        cands = [r for r in rules if dynasty in (r["regime"] or "")]
    if len(cands) > 1:
        raise ValueError(
            "「%s」同时对应多个政权，请指明：%s"
            % (dynasty, "、".join(r["name"] for r in cands))
        )
    if not cands:
        raise ValueError("未知朝名：%s（可用：%s）"
                         % (dynasty, "、".join(r["name"] for r in rules)))
    rule = cands[0]
    folders = {b["folder"] for b in books if b["folder"] and b["folder"] in (rule["books"] or "")}
    if folders:
        return folders
    # books 列只给了省称（如「02／03／04／18·19」）时，退回按 book.dynasty 的政权词匹配
    tokens = [t.strip("*` ") for t in (rule["regime"] or "").split("／")]
    tokens = [t for t in tokens if t]
    return {b["folder"] for b in books
            if b["folder"] and any(t in (b["dynasty"] or "") for t in tokens)}


def draw(conn: sqlite3.Connection, *, seed: int | None = None, book: str | None = None,
         dynasty: str | None = None, person: str | None = None, count: int = 1,
         no_repeat: int = 4, log_path: str | Path | None = None,
         min_score: int = 25) -> list[dict]:
    """分层等概率抽签：先等概率选书（排除最近 no_repeat 本），再书内等概率选窗。

    `person` 定向时改按**相关度分层**：①首句点到此人 → ②此人本传卷（person_mention.is_primary）
    → ③本卷提过此人；同层内分数达标者优先，仍等概率。此时 `min_score` 不作硬门槛——
    本传分数常低于 25（苏辙传只有 13–23），硬卡只会抽到同卷别人的段落、文不对题；
    非人物抽签仍以 `min_score` 过滤。
    """
    rng = random.Random(seed) if seed is not None else random.Random()
    args: dict[str, object] = {"person": person, "like": "%%%s%%" % person,
                               "min_score": int(min_score)}
    where: list[str] = []
    primary_ids: set[int] = set()
    if person:
        # 人物定向：窗口首句点到，或本卷有该人物的提及记录（entities 建的 person_mention）
        primary_ids = {r[0] for r in conn.execute(
            "SELECT pm.volume_id FROM person_mention pm JOIN person p ON p.id=pm.person_id"
            " WHERE p.name=? AND pm.is_primary=1", (person,))}
        where.append(
            "(w.first_sentence LIKE :like OR EXISTS("
            " SELECT 1 FROM person_mention pm JOIN person p ON p.id=pm.person_id"
            " WHERE pm.volume_id=v.id AND p.name=:person))"
        )
    else:
        where.append("w.score >= :min_score")
    win_where = " WHERE " + " AND ".join(where)
    books = list(conn.execute(
        """SELECT b.id, b.folder, b.code, b.title AS book_title, b.dynasty, count(w.id) AS n
             FROM story_window w
             JOIN volume v ON v.id = w.volume_id
             JOIN book b ON b.id = v.book_id""" + win_where + """
            GROUP BY b.id ORDER BY b.id""",
        args,
    ))
    if not books:
        conds = "、".join("%s=%s" % (k, v) for k, v in
                          (("book", book), ("dynasty", dynasty), ("person", person)) if v)
        if person and not (book or dynasty):
            raise ValueError("人物「%s」名下没有故事窗（03 出现索引未收此人，或其卷无 04 窗口）；"
                             "改用 search／case 检索" % person)
        if conds:
            raise ValueError("没有符合「%s」的故事窗；换条件，或先跑 story.load" % conds)
        raise ValueError("story_window 为空：先跑 story.load")

    if book:
        books = [b for b in books if _book_hit(b, book)]
        if not books:
            raise ValueError("没有匹配「%s」的窗口书：先跑 story.load，或换书名" % book)
    if dynasty:
        folders = _dynasty_folders(conn, dynasty, books)
        books = [b for b in books if b["folder"] in folders]
        if not books:
            raise ValueError("朝名「%s」在本库没有可用窗口" % dynasty)

    recent = _recent_books(log_path, no_repeat)
    if recent:
        pool = [b for b in books if not any(name in (b["folder"] or "") or name in b["book_title"]
                                            for name in recent)]
        if pool:
            books = pool
        # 全都在最近讲过 → 轮换失效，照常抽（旧 --no-repeat 同此行为）

    want = max(1, int(count))
    if want > len(books):
        raise ValueError("候选书只有 %d 部，不够抽 %d 签；减少 count 或放宽限定" % (len(books), want))
    picked = rng.sample(books, want)

    out: list[dict] = []
    for b in picked:
        windows = list(conn.execute(
            _WIN_SQL + " WHERE v.book_id=:bid AND " + " AND ".join(where),
            dict(args, bid=b["id"]),
        ))
        if not windows:
            continue
        if person:
            windows = _person_tier(windows, person, primary_ids, int(min_score))
        w = windows[rng.randrange(len(windows))]
        out.append(_window_dict(w))
    return out


def _person_tier(windows: list[sqlite3.Row], person: str, primary_ids: set[int],
                 min_score: int) -> list[sqlite3.Row]:
    """人物定向的候选窗：首句点到 → 本传卷 → 提及卷；同层内分数达标者优先。"""
    hits = [w for w in windows if person in (w["first_sentence"] or "")]
    primary = [w for w in windows if w["vid"] in primary_ids]
    for group in (hits, primary, windows):
        if not group:
            continue
        good = [w for w in group if w["score"] >= min_score]
        return good or group
    return windows


def _window_dict(w: sqlite3.Row) -> dict:
    return {
        "ticket": w["ticket"],
        "book": w["folder"],
        "book_code": w["book_title"],
        "path": w["path"],
        "raw_path": indexes.to_windows(w["path"]),
        "juan": w["juan"],
        "juan_title": w["juan_title"],
        "line_start": w["line_start"],
        "line_end": w["line_end"],
        "score": w["score"],
        "first_sentence": w["first_sentence"],
        "volume_id": w["vid"],
    }


# ---------------------------------------------------------------- 续讲
def next_options(conn: sqlite3.Connection, path: str, line: int) -> list[dict]:
    """续讲候选：①同文件后续窗口 ②同书紧邻卷的窗口（按 volume.id 顺序找下一卷）。"""
    posix = indexes.to_posix(path)
    vol = conn.execute(
        """SELECT v.id, v.book_id, v.path, v.juan, v.title, v.line_count, b.folder
             FROM volume v JOIN book b ON b.id=v.book_id WHERE v.path=?""",
        (posix,),
    ).fetchone()
    if vol is None:
        return []
    line = int(line or 0)
    out: list[dict] = []
    for w in conn.execute(
        _WIN_SQL + " WHERE w.volume_id=? AND w.line_start>? ORDER BY w.line_start LIMIT 3",
        (vol["id"], line),
    ):
        item = _window_dict(w)
        item["kind"] = "同文件后续"
        out.append(item)
    nxt = conn.execute(
        """SELECT id FROM volume WHERE book_id=? AND canonical=1 AND id>?
            ORDER BY id LIMIT 1""",
        (vol["book_id"], vol["id"]),
    ).fetchone()
    if nxt is not None:
        for w in conn.execute(
            _WIN_SQL + " WHERE w.volume_id=? ORDER BY w.score DESC, w.line_start LIMIT 2",
            (nxt["id"],),
        ):
            item = _window_dict(w)
            item["kind"] = "紧邻卷"
            out.append(item)
    return out


# ---------------------------------------------------------------- 签号核验
def check_answer(conn: sqlite3.Connection, text: str) -> list[dict]:
    """核验答案里的签号：无签号＝自选书（按虚构处理）；查无此签＝对账失败；一签一轮。

    返回每项 `{status: OK|WARN|FAIL, ticket, detail, ...}`（与 verify 的闸门口径一致）。
    """
    found = _TICKET_RE.findall(text or "")
    if not found:
        return [{
            "status": "FAIL", "ticket": None,
            "detail": "无签号：讲史须原样带「#＋6 位十六进制」签号；没抽签就是自选书，"
                      "按虚构处理（严禁手搓签号充数）",
        }]
    out: list[dict] = []
    seen: set[str] = set()
    for raw in found:
        t = raw.upper()
        duplicate = t in seen
        seen.add(t)
        w = conn.execute(_WIN_SQL + " WHERE w.ticket=? LIMIT 1", (t,)).fetchone()
        if w is None:
            out.append({"status": "FAIL", "ticket": t,
                        "detail": "签号 #%s 对账失败：不对应任何故事窗（非抽签产生）" % t})
            continue
        item = _window_dict(w)
        item["status"] = "WARN" if duplicate else "OK"
        item["detail"] = "签号 #%s 对账一致：《%s·%s》 %s:%s-%s%s" % (
            t, w["book_title"], w["juan"] or "—", w["path"],
            w["line_start"], w["line_end"], "（同签号重复出现：一轮一签）" if duplicate else "")
        out.append(item)
    return out
