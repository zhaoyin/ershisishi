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

    def present_books(self) -> list[int]:
        return [bid for bid in self._books if self.book_path(bid).exists()]

    # ---------------------------------------------------------------- 检索
    def search(self, term: str, *, limit: int = 8, **kw) -> list[search.Evidence]:
        ids = self.route(term)
        if not ids:
            ids = self.present_books()          # 路由未命中：只在已下载的书里找
        evs: list[search.Evidence] = []
        want = max(1, int(limit))
        for bid in ids:
            try:
                conn = self._book_conn(bid)
            except (BookMissing, OSError):
                continue
            evs.extend(search.search(conn, term, limit=limit, **kw))
            if len(evs) >= want:      # 够了就停：避免为了补足条数多下几十 MB
                break
        _ORDER = {"列传": 0, "本纪": 1, "编年": 2, "世家": 3, "载记": 4, "志": 5, "表": 6, "其他": 7}
        evs.sort(key=lambda e: (0 if e.kind == "原文" else 1, _ORDER.get(e.category, 9), e.path, e.line_start))
        return evs[:limit]

    def search_exact(self, text: str, limit: int = 30) -> list[sqlite3.Row]:
        needle = classify.norm(text)
        if len(needle) < 2:
            return []
        ids = self.route(needle[:20]) or self.present_books()
        out: list[sqlite3.Row] = []
        for bid in ids:
            try:
                conn = self._book_conn(bid)
            except (BookMissing, OSError):
                continue
            out.extend(search.search_exact(conn, text, limit=limit))
            if len(out) >= limit:
                break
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
        for bid in ids:
            try:
                checks.extend(verify_mod.verify_text(self._book_conn(bid), text))
            except (BookMissing, OSError):
                continue
        if not checks:
            checks = verify_mod.verify_text(self._cat, text)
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
