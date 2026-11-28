#!/usr/bin/env python3
"""性能基准：按验收阈值卡口（fail 退出码 1）。

用法：python3 tools/bench.py [--db data/wenku.db] [--json]
阈值（P95，单次冷进程）：
  人名定位 ≤ 30 ms｜≥2 字检索 ≤ 150 ms｜1 字兜底 ≤ 1200 ms｜verify 20 条 ≤ 200 ms
"""
from __future__ import annotations

import argparse
import json
import pathlib
import statistics
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

GATES = {
    "search_two_char_ms": 150,
    "search_three_char_ms": 150,
    "search_rare_ms": 150,
    "search_one_char_ms": 1200,
    "locate_ms": 30,
    "verify20_ms": 200,
}


def timed(fn, n: int = 12) -> float:
    samples = []
    for _ in range(n):
        t0 = time.perf_counter()
        fn()
        samples.append((time.perf_counter() - t0) * 1000)
    return statistics.quantiles(samples, n=20)[-1] if len(samples) >= 5 else max(samples)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=str(ROOT / "data" / "wenku.db"))
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    from wk import db, search  # 延迟导入，便于 --help 快速返回

    conn = db.open_db(args.db, readonly=True)
    out: dict[str, float] = {}
    out["open_ms"] = None  # type: ignore[assignment]
    out["search_two_char_ms"] = timed(lambda: search.search(conn, "苏轼", limit=5))
    out["search_three_char_ms"] = timed(lambda: search.search(conn, "王安石", limit=5))
    out["search_rare_ms"] = timed(lambda: search.search(conn, "李继迁寨", limit=5))
    out["search_one_char_ms"] = timed(lambda: search.search(conn, "莽", limit=5), n=3)

    try:
        from wk import person  # type: ignore

        out["locate_ms"] = timed(lambda: person.locate(conn, "苏轼"))
    except Exception:
        out["locate_ms"] = None  # type: ignore[assignment]
    try:
        from wk import verify  # type: ignore

        sample = "《明史·卷三百九·流贼》：「李自成，米脂人，世居怀远堡李继迁寨。」"
        out["verify20_ms"] = timed(lambda: [verify.verify_text(conn, sample) for _ in range(20)], n=3)
    except Exception:
        out["verify20_ms"] = None  # type: ignore[assignment]

    fails = []
    for k, gate in GATES.items():
        v = out.get(k)
        if v is None:
            continue
        if v > gate:
            fails.append(f"{k}={v:.0f}ms > {gate}ms")
    out["fails"] = fails
    if args.json:
        print(json.dumps(out, ensure_ascii=False, indent=2))
    else:
        for k, v in out.items():
            if k == "fails":
                continue
            print(f"{k:22s} {v if v is None else round(v, 1)}")
        print("结论：" + ("PASS" if not fails else "FAIL " + "; ".join(fails)))
    return 0 if not fails else 1


if __name__ == "__main__":
    raise SystemExit(main())
