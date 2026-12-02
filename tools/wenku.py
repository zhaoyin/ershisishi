#!/usr/bin/env python3
"""ershisishi 命令行入口。

构建：build → enrich；查询：search／locate／person／case／table／story；闸门：verify／audit／bench／doctor。
"""
from __future__ import annotations

import argparse
import functools
import json
import os
import re
import sqlite3
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))

from wk import __version__, audit, cli_hint, db, format as fmt, ingest, search  # noqa: E402
from wk.library import DataNotReady  # noqa: E402

DEFAULT_CORPUS = ROOT / "corpus"
DEFAULT_INDEXES = ROOT / "sources" / "indexes"
DEFAULT_DB = ROOT / "data" / "wenku.db"
CACHE_ROOT = Path(os.environ.get("HANQING_CACHE_DIR") or
                  (Path.home() / ".workbuddy" / "cache" / "ershisishi"))


def _cache_databases() -> list[Path]:
    """缓存目录里能直接用的库：分库版的 catalog.db 与单库版的 wenku.db，按改动时间新→旧。"""
    if not CACHE_ROOT.is_dir():
        return []
    found: list[Path] = []
    for pattern in ("**/catalog.db", "**/wenku.db"):
        found.extend(CACHE_ROOT.glob(pattern))
    return sorted(found, key=lambda p: p.stat().st_mtime, reverse=True)


def resolve_db(explicit: str | None) -> Path:
    """显式路径 > 包内 data/wenku.db > 缓存目录里最新一份（catalog.db 或 wenku.db）。

    缓存那一步是发布包的默认路径：bootstrap 只下 catalog.db，若这里不认它，
    首次使用就必须手工补 --db，而文档只把它写成兜底。
    """
    if explicit:
        p = Path(explicit)
        if p.is_dir():
            for name in ("catalog.db", "wenku.db"):
                if (p / name).is_file():
                    return p / name
        if p.exists():
            return p
    if (ROOT / "data" / "wenku.db").exists():
        return ROOT / "data" / "wenku.db"
    cands = _cache_databases()
    if cands:
        return cands[0]
    return Path(explicit) if explicit else ROOT / "data" / "wenku.db"


def _data_hint() -> str:
    """取数入口按布局分岔：仓库里没有库要 build，发布包里没有库要 bootstrap 下载。"""
    if (ROOT / "corpus").is_dir():
        return cli_hint("build", "--corpus", "corpus")
    return cli_hint("bootstrap")


def _is_split(path) -> bool:
    p = Path(path)
    return p.name == "catalog.db" or (p.is_dir() and (p / "catalog.db").exists())


def _split_catalog(path) -> Path | None:
    p = Path(path)
    if p.name == "catalog.db" and p.exists():
        return p
    if p.is_dir() and (p / "catalog.db").exists():
        return p / "catalog.db"
    return None


def _library(args):
    from wk.library import Library

    return Library(_split_catalog(resolve_db(getattr(args, "db", None))))


def _conn(args):
    path = resolve_db(getattr(args, "db", None))
    if not path.exists():
        sys.exit(
            f"数据库不存在：{path}\n"
            f"先准备数据：{_data_hint()}\n"
            f"（发布包首次使用运行 bootstrap；也可用 --db 指定已下载的 catalog.db）"
        )
    return db.open_db(path, readonly=not getattr(args, "write", False))


# ------------------------------------------------------------------ 构建
def cmd_build(args) -> int:
    corpus = Path(args.corpus)
    if not corpus.is_dir():
        sys.exit(f"语料目录不存在：{corpus}")
    dbfile = Path(args.db)
    dbfile.parent.mkdir(parents=True, exist_ok=True)
    for suffix in ("", "-wal", "-shm"):
        p = Path(str(dbfile) + suffix)
        if p.exists():
            p.unlink()
    conn = db.open_db(dbfile)
    rep = ingest.build(conn, corpus, Path(args.indexes), verbose=args.verbose)
    conn.commit()
    print(f"构建完成：{dbfile}")
    print(f"  书 {rep.books}｜卷 {rep.volumes}（canonical {rep.canonical} / 重复件 {rep.variants}）")
    print(f"  段 {rep.passages}（原文 {rep.originals} / 译文 {rep.translations}）｜字数 {rep.chars}")
    print(f"  体积 {dbfile.stat().st_size / 1e6:.1f} MB｜耗时 {rep.seconds:.1f}s")
    for m in rep.missing[:10]:
        print(f"  ⚠ 文件数不符：{m}")
    return 0


def cmd_enrich(args) -> int:
    path = resolve_db(getattr(args, "db", None))
    if not path.exists():
        sys.exit(f"数据库不存在：{path}\n先运行：{cli_hint('build', '--corpus', 'corpus')}")
    conn = db.open_db(path)
    sources = Path(args.sources)
    counts: dict[str, int] = {}
    from wk import entities

    counts.update(entities.load(conn, sources))
    for name in ("facts", "indexes", "story", "cases", "tables"):
        try:
            mod = __import__(f"wk.{name}", fromlist=["load"])
        except ImportError:
            print(f"  ⚠ 模块 wk.{name} 不存在，跳过")
            continue
        try:
            got = mod.load(conn, sources)
        except Exception as exc:  # 载入失败要暴露，不能静默
            print(f"  ✗ wk.{name}.load 失败：{exc}")
            continue
        if isinstance(got, dict):
            counts.update(got)
        elif isinstance(got, int):
            counts[name] = got
    conn.commit()
    try:  # 交付形态：单文件，不留 -wal/-shm
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        mode = conn.execute("PRAGMA journal_mode=DELETE").fetchone()[0]
        if str(mode).lower() != "delete":
            print(f"  ⚠ 未收回单文件形态（journal_mode={mode}）：打包前先关掉其它连接再重跑 enrich",
                  file=sys.stderr)
    except sqlite3.Error as exc:      # 还有别的连接在用这个库：如实提示，不静默
        print(f"  ⚠ 单文件收口失败：{exc}", file=sys.stderr)
    conn.commit()
    for k, v in counts.items():
        print(f"  {k}: {v}")
    return 0


# ------------------------------------------------------------------ 查询
def _draw_log_path() -> Path:
    """抽签台账落点：仓库布局写旧台账所在目录；发布包写缓存目录（安装目录可能只读）。"""
    override = os.environ.get("HANQING_DRAW_LOG")
    if override:
        return Path(override)
    if (ROOT / "tools").is_dir():
        return ROOT / "tools" / "_draw_log.md"
    return resolve_db(None).parent / "_draw_log.md"


def _fail_data_not_ready(func):
    """分库缺书时按工具失败退出（rc=1），不把零命中伪装成「无据」。"""
    @functools.wraps(func)
    def wrapper(args):
        try:
            return func(args)
        except DataNotReady as exc:
            sys.exit(str(exc))
    return wrapper


@_fail_data_not_ready
def cmd_search(args) -> int:
    conn = _conn(args)
    t0 = time.perf_counter()
    mode = "or" if getattr(args, "any", False) else "and"
    words = search.split_terms(args.term)
    if _is_split(resolve_db(getattr(args, "db", None))):
        lib = _library(args)
        evs = lib.search(args.term, book=args.book, category=args.category,
                         kind=args.kind, limit=args.limit, excerpt=args.excerpt,
                         mode=mode)
    else:
        evs = search.search(
            conn, args.term, book=args.book, category=args.category,
            kind=args.kind, limit=args.limit, excerpt=args.excerpt, mode=mode,
        )
    ms = (time.perf_counter() - t0) * 1000
    verdict = "判定：有据（证据块可逐字照录）" if evs else "判定：无据"
    multi = f"｜多词 {'OR' if mode == 'or' else 'AND'}：{' + '.join(words)}" if len(words) > 1 else ""
    header = f"# 检索「{args.term}」→ {len(evs)} 段｜{ms:.0f} ms{multi}"
    if args.json:
        print(fmt.to_json(evs, query=args.term, elapsed_ms=round(ms, 1),
                          terms=words, mode=mode))
    else:
        print(fmt.render(evs, header=header, verdict=verdict))
    return 0


def _require(module_name: str, hint: str):
    try:
        return __import__(f"wk.{module_name}", fromlist=["_"])
    except ImportError:
        sys.exit(f"模块 wk.{module_name} 不可用：{hint}")


def cmd_locate(args) -> int:
    conn = _conn(args)
    person = _require("person", "先运行 enrich")
    hook = None
    if _is_split(resolve_db(getattr(args, "db", None))):
        lib = _library(args)                 # catalog 没有正文：兜底按已下载分卷库统计
        hook = lib.locate_fallback
    info = person.locate(conn, args.name, fallback_hook=hook)
    if args.json:
        print(json.dumps(info, ensure_ascii=False, indent=2))
    else:
        print(person.render(info, expand=getattr(args, "facts", False)))
    return 0


_Q_PHRASES = ("是怎么回事", "怎么回事", "是怎样的", "是什么样", "是什么", "什么人",
              "为什么", "为何", "怎么样", "怎么办", "如何", "哪些", "哪个",
              "是哪里", "在哪里", "哪里",
              "简介", "生平", "介绍一下", "介绍", "讲一讲", "讲讲", "说说",
              "请问", "帮我", "查一下", "告诉我")
_PARTICLES = "吗呢吧啊呀嘛哦了的"
_Q_SPLIT = re.compile(r"[的\s，,、;；：:？?！!。]+")


def question_terms(q: str) -> list[str]:
    """问句归一：去掉疑问词/语气词，按「的」等切分，取长度≥2 的片段（保持原序）。"""
    s = (q or "").strip()
    for p in _Q_PHRASES:
        s = s.replace(p, " ")
    s = s.strip(_PARTICLES + " 　")
    parts = []
    for p in _Q_SPLIT.split(s):
        p = p.strip(_PARTICLES + " 　")
        while len(p) > 2 and p[-1] in "是在有":   # 「李自成的米脂是」→「米脂」
            p = p[:-1]
        if len(p) >= 2:
            parts.append(p)
    return parts


def _person_in_question(conn, q: str) -> str | None:
    names: list[str] = []
    try:
        names += [r[0] for r in conn.execute("SELECT name FROM person WHERE instr(?,name)>0", (q,))]
        names += [r[0] for r in conn.execute("SELECT alias FROM person_alias WHERE instr(?,alias)>0", (q,))]
    except Exception:
        return None
    return max(names, key=len) if names else None


@_fail_data_not_ready
def cmd_ask(args) -> int:
    """自然语言入口：先认人（字号/本传）；认不到人再按问句归一做多词 AND，仍无据才最词重试。"""
    conn = _conn(args)
    q = args.question.strip()
    split = _is_split(resolve_db(getattr(args, "db", None)))

    def run(term: str) -> list:
        if split:
            return _library(args).search(term, limit=args.limit)
        return search.search(conn, term, limit=args.limit)

    hit = _person_in_question(conn, q)
    if hit:
        person = _require("person", "先运行 enrich")
        print(person.render(person.locate(conn, hit)))
        print()
        evs = run(hit)
        print(fmt.render(evs, header=f"# 全文证据「{hit}」→ {len(evs)} 段",
                         verdict="判定：有据" if evs else "判定：无据"))
        print(f"\n下一步：{cli_hint('search', hit)}")
        return 0

    frags = question_terms(q)
    term = " ".join(frags) if frags else q
    evs = run(term)
    tried = term
    if not evs and len(frags) > 1:      # 只重试 1 次：退回最长片段单词检索
        term = max(frags, key=len)
        tried = f"{tried} → {term}"
        evs = run(term)
    header = f"# 问题「{q}」→ 检索词「{tried}」→ {len(evs)} 段"
    print(fmt.render(evs, header=header,
                     verdict="判定：有据" if evs else "判定：无据（本库未载，禁止凭记忆作答）"))
    return 0


def cmd_case(args) -> int:
    conn = _conn(args)
    cases = _require("cases", "先运行 enrich")
    rows = cases.find(conn, args.name)
    if args.json:
        print(json.dumps({"query": args.name, "found": bool(rows), "cases": rows},
                         ensure_ascii=False, indent=2))
        return 0
    if not rows:
        print(f"判定：无据（本库未载「{args.name}」）")
        return 0
    for r in rows:
        print(f"■ {r['name']}｜{r.get('era') or ''}｜{r.get('category') or ''}")
        print(f"  当事人：{r.get('persons') or '—'}｜检索词：{r.get('keywords') or '—'}")
        for c in r.get("citations", []):
            print(f"  《{c.get('book_code')}·{c.get('juan')}》 {c.get('path')}:{c.get('line')} [{c.get('quote_kind')}]")
            print(f"     {c.get('quote') or ''}")
        if r.get("note"):
            print(f"  按语：{r['note']}")
    return 0


def cmd_table(args) -> int:
    conn = _conn(args)
    tables = _require("tables", "先运行 enrich")
    info = tables.status(conn, args.book, args.juan)
    if args.json:
        payload = {"book": args.book, "juan": args.juan, **info}
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(tables.render(info))
    return 0


def cmd_story(args) -> int:
    conn = _conn(args)
    story = _require("story", "先运行 enrich")
    if args.action == "draw":
        try:
            picks = story.draw(
                conn, seed=args.seed, book=args.book, person=args.person,
                dynasty=args.dynasty, count=args.count, no_repeat=args.no_repeat,
                min_score=args.min_score,
                log_path=_draw_log_path(),
            )
        except ValueError as exc:
            sys.exit(f"抽签失败：{exc}")
        if not picks:
            print("抽签失败：无可用窗口")
            return 1
        if not story.record_draw(_draw_log_path(), picks):
            print("（台账写入失败：--no-repeat 本次不生效）", file=sys.stderr)
        if args.json:
            print(json.dumps({"count": len(picks), "picks": picks},
                             ensure_ascii=False, indent=2))
            return 0
        for p in picks:
            print(f"签号 #{p['ticket']}")
            print(f"  《{p.get('book')}·{p.get('juan') or ''}》 {p['path']}:{p['line_start']}-{p['line_end']}｜情节分 {p['score']}")
            print(f"  首句：{p.get('first_sentence') or ''}")
            print(f"  取正文：{cli_hint('story', 'show', '#' + p['ticket'])}")
        return 0
    if args.action == "show":
        ticket = (args.path or "").strip().lstrip("#＃").upper()
        if not ticket:
            sys.exit(f"story show 需要签号：{cli_hint('story', 'show', '#A1B2C3')}")
        row = conn.execute(
            "SELECT w.line_start, w.line_end, v.path, v.juan, v.book_id, b.title "
            "FROM story_window w JOIN volume v ON v.id=w.volume_id "
            "JOIN book b ON b.id=v.book_id WHERE upper(w.ticket)=?",
            (ticket,),
        ).fetchone()
        if row is None:
            sys.exit(f"签号 #{ticket} 不对应任何故事窗：先 story draw 抽签，手写签号无效")
        from wk.library import BookMissing, passages_of

        try:
            if _is_split(resolve_db(getattr(args, "db", None))):
                target = _library(args).book_conn(row["book_id"])
            else:
                target = conn
        except (BookMissing, OSError) as exc:
            sys.exit(f"该窗口的书库未就绪（{exc}）：先运行 bootstrap 下载这本书")
        ps = passages_of(target, row["path"], row["line_start"], row["line_end"], args.context)
        if not ps:
            sys.exit(f"该书库已打开但没有取到 {row['path']} 的正文：数据库可能不完整，先运行 bootstrap 重新下载")
        if args.json:
            payload = {"ticket": ticket, "book": row["title"], "juan": row["juan"],
                       "path": row["path"], "line_start": row["line_start"],
                       "line_end": row["line_end"], "context": args.context,
                       "passages": ps}
            print(json.dumps(payload, ensure_ascii=False, indent=2))
            return 0
        print(f"#{ticket} 《{row['title']}·{row['juan'] or ''}》 "
              f"{row['path']}:{row['line_start']}-{row['line_end']}")
        for item in ps:
            print(f"{item['line_start']:>5} [{item['kind']}] {item['raw']}")
        return 0
    if args.action == "next":
        if not args.path:
            sys.exit("story next 需要路径与行号")
        try:
            opts = story.next_options(conn, args.path, args.line)
        except ValueError as exc:
            sys.exit(f"续讲失败：{exc}")
        if args.json:
            print(json.dumps({"path": args.path, "line": args.line, "options": opts},
                             ensure_ascii=False, indent=2))
            return 0
        for o in opts:
            print(f"{o['kind']}：《{o.get('book')}》 {o['path']}:{o['line_start']}-{o['line_end']}")
            print(f"  {o.get('first_sentence') or ''}")
        return 0
    if args.action == "check":
        target = args.file or args.path
        if not target:
            sys.exit(f"story check 需要答案文件：{cli_hint('story', 'check', '答案.txt')}")
        text = sys.stdin.read() if target == "-" else Path(target).read_text("utf-8")
        checks = story.check_answer(conn, text)
        bad = [c for c in checks if c.get("status") == "FAIL"]
        if args.json:
            ok = sum(1 for c in checks if c.get("status") == "OK")
            warn = sum(1 for c in checks if c.get("status") == "WARN")
            payload = {"file": target, "checks": checks, "ok": ok, "warn": warn,
                       "fail": len(bad)}
            print(json.dumps(payload, ensure_ascii=False, indent=2))
            return 0 if not bad else 1
        for c in checks:
            print(f"{c.get('status')} {c.get('detail')}")
        return 0 if not bad else 1
    sys.exit("未知 story 动作")


@_fail_data_not_ready
def cmd_verify(args) -> int:
    conn = _conn(args)
    verify = _require("verify", "先运行 enrich")
    text = Path(args.file).read_text("utf-8") if args.file != "-" else sys.stdin.read()
    if _is_split(resolve_db(getattr(args, "db", None))):
        checks = _library(args).verify(text)
    else:
        checks = verify.verify_text(conn, text)
    ok, warn, fail = verify.summarize(checks)
    if args.json:
        payload = {"file": args.file, "checks": checks, "ok": ok, "warn": warn, "fail": fail}
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0 if fail == 0 else 1
    for c in checks:
        loc = f"{c.get('path')}:{c.get('line')}" if c.get("path") else ""
        print(f"{c['status']:4s} {c['category']}：{c.get('quote') or ''} {c.get('detail') or ''} {loc}")
    print(f"结论：{ok} OK / {warn} WARN / {fail} FAIL")
    return 0 if fail == 0 else 1


# ------------------------------------------------------------------ 闸门
def cmd_audit(args) -> int:
    if _is_split(resolve_db(getattr(args, "db", None))):
        sys.exit("audit 需要单库版：用 data/wenku.db 运行，分库版不存储可重建的原文索引")
    conn = _conn(args)
    rep = audit.rebuild(conn, Path(args.corpus))
    cnt = audit.counts(conn)
    print(f"文件重建：{rep.files - len(rep.mismatches)}/{rep.files} 字节全等"
          f"｜未覆盖行 {rep.uncovered_lines}｜{rep.seconds:.1f}s")
    for m in rep.mismatches[:20]:
        print("  FAIL", m)
    print(f"结构计数：书 {cnt.books}｜卷 {cnt.volumes}（canon {cnt.canonical}/{cnt.variants}）"
          f"｜段 {cnt.passages}（原文 {cnt.originals} / 译文 {cnt.translations}）｜字 {cnt.chars}")
    ok = not rep.mismatches and rep.uncovered_lines == 0
    print("结论：" + ("PASS" if ok else "FAIL"))
    return 0 if ok else 1


def cmd_stat(args) -> int:
    if _is_split(resolve_db(getattr(args, "db", None))):
        sys.exit("stat 需要单库版：用 data/wenku.db 运行，分库版不存储可重建的原文索引")
    conn = _conn(args)
    cnt = audit.counts(conn)
    meta = {r["key"]: r["value"] for r in conn.execute("SELECT key,value FROM meta")}
    print(json.dumps({
        "version": __version__, "books": cnt.books, "volumes": cnt.volumes,
        "canonical": cnt.canonical, "passages": cnt.passages,
        "originals": cnt.originals, "translations": cnt.translations,
        "chars": cnt.chars, "meta": meta,
    }, ensure_ascii=False, indent=2))
    return 0


def cmd_doctor(args) -> int:
    if _is_split(resolve_db(getattr(args, "db", None))):
        sys.exit("doctor 需要单库版：用 data/wenku.db 运行，分库版不存储可重建的原文索引")
    conn = _conn(args)
    fails: list[str] = []
    warn: list[str] = []
    cnt = audit.counts(conn)
    if cnt.books != 27:
        fails.append(f"书数 {cnt.books} != 27")
    if cnt.volumes != 4408:
        fails.append(f"卷数 {cnt.volumes} != 4408")
    if cnt.canonical != 4391:
        fails.append(f"canonical 卷数 {cnt.canonical} != 4391")
    chars = dict(conn.execute("SELECT kind, coalesce(sum(char_len),0) FROM passage GROUP BY kind"))
    total = sum(chars.values())
    if total:
        share = chars.get("原文", 0) / total
        if not 0.55 <= share <= 0.70:
            fails.append(f"原文占比 {share:.1%} 不在 55–70%")
    empties = conn.execute("SELECT count(*) FROM volume WHERE line_count=1").fetchone()[0]
    if empties != 19:
        warn.append(f"空卷 {empties} 个（预期 19，通鉴 201–219）")
    try:
        from wk import person, story, cases, tables  # noqa: F401
        enriched = "已建"
    except ImportError:
        enriched = "未建（运行 enrich）"
    if enriched != "已建":
        warn.append("结构化索引未建：run enrich")
    meta = {r["key"]: r["value"] for r in conn.execute("SELECT key,value FROM meta")}
    if "mentions.total" not in meta:
        warn.append("出现索引未做正文重建（缺 meta）：重跑 enrich")
    print(("PASS" if not fails else "FAIL") + " doctor")
    for f in fails:
        print("  -", f)
    for w in warn:
        print("  ⚠", w)
    if "mentions.total" in meta:
        print(f"  出现索引：03 {meta.get('mentions.index_rows', '?')} 行"
              f"｜截断 {meta.get('mentions.truncated', '?')} 条"
              f"｜入库 {meta.get('mentions.total', '?')} 行"
              f"（正文重建补 {meta.get('mentions.corpus_pairs', '0')}"
              f"，两源都有 {meta.get('mentions.both_pairs', '0')}"
              f"）")
    if "facts.cards" in meta:
        print(f"  事实卡：{meta.get('facts.cards')} 张｜锚点 {meta.get('facts.anchors')} 条"
              f"｜禁述 {meta.get('facts.banned')} 条")
    return 0 if not fails else 1


def cmd_bench(args) -> int:
    import bench as bench_mod

    return bench_mod.main(["--db", str(Path(getattr(args, "db", DEFAULT_DB)))])


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="wenku", description="二十四史与资治通鉴：二十六史与资治通鉴检索库")
    ap.add_argument("--version", action="version", version=f"ershisishi {__version__}")
    sub = ap.add_subparsers(dest="cmd", required=True)

    def add(name: str, func, help_text: str) -> argparse.ArgumentParser:
        sp = sub.add_parser(name, help=help_text)
        sp.add_argument("--db", default=None)
        sp.set_defaults(func=func)
        return sp

    b = add("build", cmd_build, "从 corpus 构建数据库")
    b.add_argument("--corpus", default=str(DEFAULT_CORPUS))
    b.add_argument("--indexes", default=str(DEFAULT_INDEXES))
    b.add_argument("--verbose", action="store_true")

    e = add("enrich", cmd_enrich, "构建人物/案件/故事窗/表卷等结构化索引")
    e.add_argument("--sources", default=str(ROOT / "sources"))

    s = add("search", cmd_search, "检索并输出证据块")
    s.add_argument("term")
    s.add_argument("--book")
    s.add_argument("--category")
    s.add_argument("--kind", choices=["原文", "译文", "待核"])
    s.add_argument("--limit", type=int, default=8)
    s.add_argument("--excerpt", type=int, default=160)
    s.add_argument("--any", action="store_true", help="多词 OR（默认 AND：每个词都要在同一段命中）")
    s.add_argument("--json", action="store_true")

    for name, func, ht in (("locate", cmd_locate, "人物定位"), ("person", cmd_locate, "人物档案")):
        p = add(name, func, ht)
        p.add_argument("name")
        p.add_argument("--facts", action="store_true", help="展开事实卡：别名/可称/锚点/禁述")
        p.add_argument("--json", action="store_true")

    ask = add("ask", cmd_ask, "自然语言提问：认人 + 证据块")
    ask.add_argument("question")
    ask.add_argument("--limit", type=int, default=6)

    c = add("case", cmd_case, "案件出处")
    c.add_argument("name")
    c.add_argument("--json", action="store_true")

    t = add("table", cmd_table, "表卷可用性")
    t.add_argument("book")
    t.add_argument("juan")
    t.add_argument("--json", action="store_true")

    st = add("story", cmd_story, "讲史抽签／续讲／校验")
    st.add_argument("action", choices=["draw", "show", "next", "check"])
    st.add_argument("path", nargs="?")
    st.add_argument("line", nargs="?", type=int, default=0)
    st.add_argument("file", nargs="?")
    st.add_argument("--seed", type=int)
    st.add_argument("--book")
    st.add_argument("--person")
    st.add_argument("--dynasty")
    st.add_argument("--count", type=int, default=1)
    st.add_argument("--no-repeat", type=int, default=4)
    st.add_argument("--min-score", type=int, default=25)
    st.add_argument("--context", type=int, default=0, help="story show：窗口前后各多读几行")
    st.add_argument("--json", action="store_true")

    v = add("verify", cmd_verify, "引文核验（交付闸）")
    v.add_argument("file")
    v.add_argument("--json", action="store_true")

    a = add("audit", cmd_audit, "零丢失审计（字节级重建）")
    a.add_argument("--corpus", default=str(DEFAULT_CORPUS))
    a.add_argument("--full", action="store_true")

    add("stat", cmd_stat, "规模统计")
    add("doctor", cmd_doctor, "完整性门槛")
    add("bench", cmd_bench, "性能基准")

    args = ap.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
