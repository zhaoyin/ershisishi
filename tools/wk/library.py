"""分库运行时：catalog.db + 按需打开的 book-*.db。

- 路由：catalog.book_fts（书级二元字倒排）给出候选书；
- 加载：候选书的 book-<id>.db 与 catalog 同目录；缺失且允许自动下载时按
  catalog 同目录的 `sources.json` 下载并校验 sha256，随后解压（.xz）；
- 检索：逐书调用 `wk.search`，合并后按「原文→卷类→路径→行号」排序。
"""
from __future__ import annotations

import hashlib
import json
import lzma
import sqlite3
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

from . import classify, db, search


class BookMissing(RuntimeError):
    """分库缺失且未允许自动下载。"""


class DataNotReady(RuntimeError):
    """分库缺书（或覆盖不全）：此时不能把"零命中"当成「无据」。

    检索结果为空有三种含义：库里没有、那些书没读到、书级索引没覆盖到未下载的书。
    后两种说成「无据」会把真答案判成"本库未载"，对以"查不到就说查不到"为铁律的技能是最坏的一种错。
    """

    def __init__(self, missing=None, *, present: int | None = None, total: int | None = None):
        self.missing = list(missing or [])
        parts: list[str] = []
        if self.missing:
            shown = "、".join(self.missing[:5]) + ("…" if len(self.missing) > 5 else "")
            parts.append(f"{len(self.missing)} 部书的库没读到（{shown}）")
        if present is not None and total and present < total:
            parts.append(f"只下载了 {present}/{total} 部")
        detail = "；".join(parts) or "本次没读到数据"
        hint = "先运行 bootstrap 下载（或检查网络后重试）"
        if present is not None and total and present < total:
            hint += "；罕见词可能落在未下载的书里，可 bootstrap --all 下全，或 --book <书> 指定再查"
        super().__init__(
            f"数据未就绪：{detail}，无法判定「无据」。{hint}。不要据此答「本库未载」。"
        )


def book_label(book_id: int) -> str:
    """缺书提示用：书号 + 分卷库文件名。"""
    return f"book-{book_id}.db"


@dataclass
class RouteInfo:
    book_id: int
    code: str
    title: str


class Library:
    def __init__(self, catalog: Path, *, auto_fetch: bool = True):
        self.catalog_path = Path(catalog)
        self.dir = self.catalog_path.parent
        self.auto_fetch = auto_fetch
        self._cat = db.open_db(self.catalog_path, readonly=True)
        self._book_conns: dict[int, sqlite3.Connection] = {}
        self._books = {
            r["id"]: RouteInfo(r["id"], r["code"], r["title"])
            for r in self._cat.execute("SELECT id,code,title FROM book")
        }

    # ---------------------------------------------------------------- 基础
    @property
    def conn(self) -> sqlite3.Connection:
        return self._cat

    def book_path(self, book_id: int) -> Path:
        return self.dir / f"book-{book_id}.db"

    def close(self) -> None:
        for c in self._book_conns.values():
            c.close()
        self._cat.close()

    def book_conn(self, book_id: int) -> sqlite3.Connection:
        """按需打开某一本书的分卷库（story show 等外部调用用）。"""
        return self._book_conn(book_id)

    def _open_available(self, ids, missing: list[str]):
        """按 id 顺序打开分卷库；缺书／坏库记进 missing 并跳过。"""
        for bid in ids:
            try:
                yield bid, self._book_conn(bid)
            except (BookMissing, OSError, sqlite3.DatabaseError):
                missing.append(book_label(bid))

    def _book_conn(self, book_id: int) -> sqlite3.Connection:
        if book_id in self._book_conns:
            return self._book_conns[book_id]
        path = self.book_path(book_id)
        if not path.exists():
            if not self.auto_fetch:
                raise BookMissing(f"缺少 {path.name}：先运行 bootstrap 下载该书")
            fetch_asset(self.dir, path.name + ".xz")
        conn = db.open_db(path, readonly=True)
        self._book_conns[book_id] = conn
        return conn

    # ---------------------------------------------------------------- 路由
    def route(self, term: str, limit: int = 8) -> list[int]:
        expr = _bigram_expr(classify.fold(term))
        if not expr:
            return []
        try:
            rows = self._cat.execute(
                "SELECT rowid FROM book_fts WHERE book_fts MATCH ? LIMIT ?", (expr, limit)
            ).fetchall()
        except sqlite3.OperationalError:
            return []
        return [r[0] for r in rows]

    def route_multi(self, term: str, mode: str = "and", limit: int = 8) -> list[int]:
        """多词路由：AND 取各词路由书的交集，OR 取并集；单字词无法路由时按无约束处理。"""
        words = search.split_terms(term)
        if len(words) <= 1:
            return self.route(term, limit)
        routes = [set(self.route(w, limit)) for w in words]
        if str(mode or "").lower() == "or":
            out = set().union(*routes) if routes else set()
            return sorted(out)
        known = [r for r in routes if r]
        if len(known) != len(routes):     # 有词路由不到（单字／生僻词）：不强行取交集
            return []
        return sorted(set.intersection(*known)) if known else []

    def present_books(self) -> list[int]:
        return [bid for bid in self._books if self.book_path(bid).exists()]

    def total_books(self) -> int:
        return len(self._books)

    def book_id_for(self, name: str) -> int | None:
        """--book 取值（书代码／书名／目录名）→ book id；不认就返回 None。"""
        key = (name or "").strip()
        if not key:
            return None
        for bid, info in self._books.items():
            if key in (info.code, info.title):
                return bid
        for row in self._cat.execute("SELECT id,folder FROM book"):
            if key in (row["folder"] or ""):
                return row["id"]
        return None

    def _coverage(self):
        return len(self.present_books()), self.total_books()

    # ---------------------------------------------------------------- 检索
    def search(self, term: str, *, limit: int = 8, **kw) -> list[search.Evidence]:
        want = max(1, int(limit))
        asked = self.book_id_for(kw.get("book") or "") if kw.get("book") else None
        if asked is not None:
            ids = [asked]                            # 指定了书就别再路由
        else:
            ids = self.route_multi(term, kw.get("mode", "and")) or self.present_books()
        evs: list[search.Evidence] = []
        missing: list[str] = []
        tried: set[int] = set()
        for bid, conn in self._open_available(ids, missing):
            tried.add(bid)
            evs.extend(search.search(conn, term, limit=limit, **kw))
            if len(evs) >= want:      # 够了就停：避免为了补足条数多下几十 MB
                break
        if not evs:                   # 路由挑错书：再扫一遍已下载的书
            rest = [bid for bid in self.present_books() if bid not in tried]
            for _, conn in self._open_available(rest, missing):
                evs.extend(search.search(conn, term, limit=limit, **kw))
                if len(evs) >= want:
                    break
        if not evs:
            present, total = self._coverage()
            if missing or present < total:
                raise DataNotReady(missing, present=present, total=total)
        _ORDER = {"列传": 0, "本纪": 1, "编年": 2, "世家": 3, "载记": 4, "志": 5, "表": 6, "其他": 7}
        evs.sort(key=lambda e: (0 if e.kind == "原文" else 1, _ORDER.get(e.category, 9), e.path, e.line_start))
        return evs[:limit]

    def locate_fallback(self, term: str, limit: int = 5) -> dict | None:
        """分库版的未立目兜底：只扫已下载的分卷库，数命中段/卷并取前 limit 段示例。

        与单库版 `person._fallback` 口径一致（段数/卷数是真实统计，不是 5 段示例的
        低报）；缺书进 `missing`，由渲染层提示「只检索了已下载的书」。
        """
        examples: list[search.Evidence] = []
        segments = 0
        volumes = 0
        missing: list[str] = []
        for _, conn in self._open_available(self.present_books(), missing):
            try:
                row = conn.execute(
                    "SELECT COUNT(*), COUNT(DISTINCT volume_id) FROM passage "
                    "WHERE instr(raw, ?) > 0", (term,)).fetchone()
            except sqlite3.OperationalError:
                continue
            segments += int(row[0])
            volumes += int(row[1])
            if len(examples) < limit:
                examples.extend(search.search(conn, term, limit=limit - len(examples)))
        if segments == 0:
            return None
        return {
            "segments": segments,
            "volumes": volumes,
            "examples": [{"book": e.book, "juan": e.juan, "path": e.path,
                          "line": e.line_start, "kind": e.kind}
                         for e in examples[:limit]],
            "missing": missing,
        }

    def search_exact(self, text: str, limit: int = 30) -> list[sqlite3.Row]:
        needle = classify.norm(text)
        if len(needle) < 2:
            return []
        ids = self.route(needle[:20]) or self.present_books()
        out: list[sqlite3.Row] = []
        missing: list[str] = []
        for _, conn in self._open_available(ids, missing):
            out.extend(search.search_exact(conn, text, limit=limit))
            if len(out) >= limit:
                break
        if not out:
            present, total = self._coverage()
            if missing or present < total:
                raise DataNotReady(missing, present=present, total=total)
        return out[:limit]

    def verify(self, text: str):
        """分库核验：按答案自称的《书》去找对应分卷库逐本核验（书名错配会自然暴露为查无此文）。"""
        import re

        from . import verify as verify_mod

        cited = [m for m in re.findall(r"《([^》]+)》", text)]
        ids: list[int] = []
        for raw in cited:
            title = raw.split("·")[0].strip()
            row = self._cat.execute("SELECT id FROM book WHERE title=? OR code=?", (title, title)).fetchone()
            if row and row[0] not in ids:
                ids.append(row[0])
        if not ids:  # 答案没写书名：退回按引文路由，取命中率最高的一本
            ids = self.route(re.sub(r"[《》「」“”\"\s]", "", text)[:20])[:2]
        checks: list[dict] = []
        missing: list[str] = []
        for _, conn in self._open_available(ids, missing):
            checks.extend(verify_mod.verify_text(conn, text))
        if not checks:
            # catalog 有 book/volume 表、没有 passage 表：书目能核，引文核不了
            try:
                checks = verify_mod.verify_text(self._cat, text)
            except sqlite3.OperationalError:
                checks = [{
                    "category": "引文", "status": "WARN", "quote": "",
                    "detail": "分库模式：答案没写《书名》，无法定位分卷库核验；引用必须注明《书·卷》",
                }]
        if not any(c.get("category") == "禁述" for c in checks):
            # 事实卡在 catalog 里（分卷库没有这张表）：禁述检查始终按 catalog 做
            checks.extend(verify_mod.banned_checks(self._cat, text))
        if missing:
            checks.append({
                "category": "分库", "status": "WARN", "quote": "",
                "detail": f"缺 {'、'.join(missing[:3])}，相关引文未核验；先运行 bootstrap 下载",
            })
        if not checks and missing:
            raise DataNotReady(missing)
        return checks


def _bigram_expr(term_fold: str) -> str | None:
    grams: list[str] = []
    prev = ""
    for ch in term_fold:
        if ch.isspace():
            prev = ""
            continue
        if prev:
            grams.append(prev + ch)
        prev = ch
    if not grams:
        return None
    return " AND ".join(f'"{g}"' for g in grams[:8])


def fetch_asset(data_dir: Path, asset_name: str) -> Path:
    """按 data_dir/sources.json 下载并解压单个资产；返回落地文件路径。"""
    manifest_path = data_dir / "sources.json"
    if not manifest_path.exists():
        raise BookMissing(f"缺少 {asset_name} 且没有 sources.json，无法自动下载")
    doc = json.loads(manifest_path.read_text("utf-8"))
    spec = doc.get("assets", {}).get(asset_name)
    if not spec or not spec.get("sha256"):
        raise BookMissing(f"sources.json 未登记 {asset_name} 或缺少 sha256")
    target = data_dir / asset_name.replace(".xz", "")
    last_err: Exception | None = None
    for mirror in doc.get("mirrors", []):
        spec_m = (mirror.get("assets") or {}).get(asset_name, spec)
        url = mirror["base"].replace("{asset}", asset_name).replace("{build}", doc.get("build_id", ""))
        try:
            part = target.with_suffix(target.suffix + ".part")
            with urllib.request.urlopen(url, timeout=30) as resp, open(part, "wb") as f:
                while chunk := resp.read(1 << 20):
                    f.write(chunk)
            data = part.read_bytes()
            if hashlib.sha256(data).hexdigest() != spec_m["sha256"]:
                raise ValueError("sha256 不匹配")
            if asset_name.endswith(".xz"):
                target.write_bytes(lzma.decompress(data))
            else:
                part.replace(target)
            part.unlink(missing_ok=True)
            return target
        except Exception as exc:      # 逐个源重试
            last_err = exc
            continue
    raise BookMissing(f"下载 {asset_name} 失败：{last_err}")


def passages_of(conn: sqlite3.Connection, path: str, start: int, end: int,
                context: int = 0) -> list[dict]:
    """取某卷 [start,end] 行范围的正文段（可带上下文行）；供 story show 打印窗口用。"""
    row = conn.execute(
        "SELECT id FROM volume WHERE path=? ORDER BY canonical DESC LIMIT 1", (path,)).fetchone()
    if row is None:
        return []
    lo = max(0, int(start) - max(0, int(context)))
    hi = int(end) + max(0, int(context))
    out = []
    for r in conn.execute(
        "SELECT line_start,line_end,kind,raw FROM passage "
        "WHERE volume_id=? AND line_end>=? AND line_start<=? ORDER BY seq",
        (row["id"], lo, hi),
    ):
        out.append({"line_start": r["line_start"], "line_end": r["line_end"],
                    "kind": r["kind"], "raw": r["raw"]})
    return out
