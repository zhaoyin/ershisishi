#!/usr/bin/env python3
"""金标评测：一批实测查询，断言期望的《书·卷》落在 top-k 证据块里。

金标怎么来的：每条都是在本库上实际跑 `search` 得到的结果（人物取本传、事件取首见
纪传、表卷取该志、多词取 AND/OR 的命中卷），**不是凭记忆写的**。语料或检索口径改动
后跑一遍，能立刻看出召回是否退化。

用法：

```bash
python3 tools/eval.py                  # 用 data/wenku.db，默认 top-5
python3 tools/eval.py --db /path/wenku.db --top 3
```

数据库不存在时打印 SKIP 并以退出码 0 结束（打包/CI 里没建库不算失败）。
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))

from wk import db, search, verify  # noqa: E402

DEFAULT_DB = ROOT / "data" / "wenku.db"

# (query, 期望书名, 期望卷次, mode) —— 期望值全部来自本库实测
GOLDEN: list[tuple[str, str, str, str]] = [
    # 人物本传
    ("岳飞", "宋史", "卷三百六十五", "and"),
    ("苏轼", "宋史", "卷三百三十八", "and"),
    ("诸葛亮", "三国志", "卷三十五", "and"),
    ("张居正", "明史", "卷二百十三", "and"),
    ("王安石", "宋史", "卷三百二十七", "and"),
    ("李密", "新唐书", "卷八十四", "and"),
    ("胡惟庸", "明史", "卷三百八", "and"),
    ("李自成", "明史", "卷三百九", "and"),
    # 事件
    ("安史之乱", "旧唐书", "卷九", "and"),
    ("巫蛊", "汉书", "卷六", "and"),
    ("党锢", "后汉书", "卷六十七", "and"),
    ("澶渊", "宋史", "卷二百七十八", "and"),
    ("赤壁", "三国志", "卷五十五", "and"),
    ("天宝", "旧唐书", "卷九", "and"),
    ("土木之变", "明史", "卷一百六十七", "and"),
    # 表卷（志）
    ("艺文志", "清史稿", "卷一百四十六", "and"),
    ("食货志", "旧五代史", "卷一百四十六", "and"),
    ("选举志 进士", "金史", "卷四十四", "and"),
    ("兵志 马政", "金史", "卷四十四", "and"),
    # 多词 AND / OR
    ("李自成 米脂", "明史", "卷三百九", "and"),
    ("秦桧 岳飞", "宋史", "卷三百六十五", "and"),
    ("郑和 西洋", "明史", "卷三百四", "and"),
    ("岳飞 郾城 兀术", "宋史", "卷四百七十三", "and"),
    ("岳飞 郾城", "宋史", "卷三百六十五", "or"),
]


def _same_juan(a: str | None, b: str | None) -> bool:
    return verify._juan_eq(verify._juan_key(a or ""), verify._juan_key(b or ""))


def run(conn, top: int) -> tuple[int, list[str]]:
    passed = 0
    lines: list[str] = []
    for query, book, juan, mode in GOLDEN:
        evs = search.search(conn, query, limit=top, mode=mode)
        pos = next((i for i, e in enumerate(evs, 1)
                    if e.book == book and _same_juan(e.juan, juan)), None)
        if pos is not None:
            passed += 1
            lines.append(f"PASS {query}｜{mode.upper()} → 《{book}·{juan}》 top{pos}")
        else:
            got = "、".join(f"《{e.book}·{e.juan}》" for e in evs) or "（无结果）"
            lines.append(f"FAIL {query}｜{mode.upper()} → 期望《{book}·{juan}》，top{top} 内：{got}")
    return passed, lines


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="eval", description="金标评测：期望的《书·卷》是否在 top-k")
    ap.add_argument("--db", default=str(DEFAULT_DB), help="SQLite 单库路径（默认 data/wenku.db）")
    ap.add_argument("--top", type=int, default=5, help="每条查询检查的 top-k（默认 5）")
    ap.add_argument("--quiet", action="store_true", help="只打失败项与汇总")
    args = ap.parse_args(argv)

    path = Path(args.db)
    if not path.exists():
        print(f"SKIP 未找到数据库：{path}（先 build，或用 --db 指定）")
        return 0
    conn = db.open_db(path, readonly=True)
    try:
        passed, lines = run(conn, max(1, args.top))
    finally:
        conn.close()
    if not args.quiet:
        for line in lines:
            print(line)
    else:
        for line in lines:
            if line.startswith("FAIL"):
                print(line)
    total = len(GOLDEN)
    print(f"结论：通过 {passed}/{total}（top{args.top}）")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
