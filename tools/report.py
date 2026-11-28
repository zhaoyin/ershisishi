#!/usr/bin/env python3
"""生成验收报告：docs/baseline/audit-report.md。

内容：规模、零丢失重建、结构计数、性能基准、已知缺口。
用法：python3 tools/report.py [--db data/wenku.db] [--corpus corpus]
"""
from __future__ import annotations

import argparse
import json
import pathlib
import subprocess
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

from wk import audit, db  # noqa: E402


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=str(ROOT / "data" / "wenku.db"))
    ap.add_argument("--corpus", default=str(ROOT / "corpus"))
    args = ap.parse_args(argv)

    conn = db.open_db(args.db, readonly=True)
    cnt = audit.counts(conn)
    meta = {r["key"]: r["value"] for r in conn.execute("SELECT key,value FROM meta")}
    t0 = time.time()
    rb = audit.rebuild(conn, pathlib.Path(args.corpus))
    build_ms = (time.time() - t0) * 1000

    bench = subprocess.run(
        [sys.executable, str(ROOT / "tools" / "bench.py"), "--db", args.db, "--json"],
        capture_output=True, text=True,
    )
    try:
        perf = json.loads(bench.stdout)
    except json.JSONDecodeError:
        perf = {"error": bench.stderr[-500:]}

    kind = dict(conn.execute("SELECT kind, sum(char_len) FROM passage GROUP BY kind"))
    total_chars = sum(kind.values())
    lines = [
        "# 二十四史与资治通鉴验收报告",
        "",
        f"生成时间：{time.strftime('%Y-%m-%d %H:%M:%S')}",
        "",
        "## 规模",
        "",
        f"- 书 {cnt.books}｜卷 {cnt.volumes}（canonical {cnt.canonical}／重复件 {cnt.variants}）",
        f"- 段 {cnt.passages}（原文 {cnt.originals}／译文 {cnt.translations}）",
        f"- 归一化字数 {cnt.chars:,}；原文 {kind.get('原文',0)/total_chars:.1%}／译文 {kind.get('译文',0)/total_chars:.1%}／待核 {kind.get('待核',0)/total_chars:.1%}",
        f"- 库体积 {pathlib.Path(args.db).stat().st_size/1e6:.1f} MB",
        "",
        "## 零丢失审计（字节级重建）",
        "",
        f"- 文件：{rb.files - len(rb.mismatches)}/{rb.files} 字节全等",
        f"- 未覆盖行：{rb.uncovered_lines}",
        f"- 耗时：{rb.seconds:.1f}s（{build_ms:.0f} ms 含读盘）",
        f"- 失败：{rb.mismatches or '无'}",
        "",
        "## 性能（P95，单进程冷启动）",
        "",
    ]
    for k, v in perf.items():
        if k == "fails" or v is None:
            continue
        lines.append(f"- {k}: {v:.1f} ms" if isinstance(v, (int, float)) else f"- {k}: {v}")
    lines += [
        "",
        f"- 门槛结论：{'PASS' if not perf.get('fails') else 'FAIL ' + '; '.join(perf['fails'])}",
        "",
        "## 语料与构建元信息",
        "",
    ]
    for k in sorted(meta):
        lines.append(f"- {k}: {meta[k]}")
    lines += [
        "",
        "## 已知缺口",
        "",
        "- 通鉴 201–219 共 19 个 0 字节空卷（上游缺文），已登记 `corpus_defect`。",
        "- `待核` 段约 10.3%，为文言／白话词频边界段，引用时须标注，`verify` 会提示。",
        "- WorkBuddy 薄包不含数据：`platform/workbuddy/sources.json` 的 sha256／size 须在发布前填写。",
        "- 21 部书之外的索引（07 帝王）仍有部分行未映射到卷（emperor 少于 07 行数）。",
    ]
    out = ROOT.parents[2] / "docs" / "baseline" / "audit-report.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"报告写入 {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
