#!/usr/bin/env python3
"""真实端到端验收：从真实镜像（或本地 HTTP 源）走一遍「新用户首次使用」。

模拟内容：
  1. 空缓存下只下载 catalog.db.xz，校验 sha256；
  2. 首问「李自成」→ 自动按需下载相关书 → 命中《明史·卷三百九》；
  3. 二问「苏轼」→ 再按需下载 → 命中《宋史·卷三百三十八》；
  4. locate/verify/story 各一条；记录首次耗时、下载书数、失败项；
  5. 生成 docs/baseline/acceptance-report.md。

用法：
  python3 tools/accept_remote.py --base https://cdn.example.com/1.2.0
  python3 tools/accept_remote.py --base http://127.0.0.1:8765      # 本地 HTTP 源自测
"""
from __future__ import annotations

import argparse
import hashlib
import json
import lzma
import shutil
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

from wk import library  # noqa: E402


def fetch(url: str) -> bytes:
    with urllib.request.urlopen(url, timeout=120) as resp:
        return resp.read()


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", required=True, help="镜像根地址，资产名直接拼在后面")
    ap.add_argument("--release", default=str(ROOT / "dist" / "release"))
    ap.add_argument("--keep", action="store_true")
    args = ap.parse_args(argv)

    base = args.base.rstrip("/")
    release = Path(args.release)
    # 优先用镜像上随 Release 一起发布的 sources.json（与资产同源，sha256 才匹配）
    try:
        sources = json.loads(fetch(f"{base}/sources.json"))
        print("清单来源：Release sources.json")
    except Exception:
        sources = json.loads((release / "sources.json").read_text("utf-8"))
        print("清单来源：本地 dist/release/sources.json")

    work = Path(tempfile.mkdtemp(prefix="ershisishi-accept-"))
    checks: list[tuple[str, bool, str]] = []
    timings: dict[str, float] = {}
    downloaded: list[str] = []

    def check(name: str, ok: bool, detail: str = "") -> None:
        checks.append((name, ok, detail))
        print(("PASS " if ok else "FAIL ") + name + (f"  {detail}" if detail else ""))

    try:
        # 1. catalog
        t0 = time.perf_counter()
        spec = sources["assets"]["catalog.db.xz"]
        data = fetch(f"{base}/catalog.db.xz")
        check("catalog 下载", len(data) == spec["size"], f"{len(data)/1e6:.1f} MB")
        check("catalog sha256", sha(data) == spec["sha256"])
        (work / "catalog.db").write_bytes(lzma.decompress(data))
        timings["catalog_download_s"] = time.perf_counter() - t0

        # 2. 首次检索：按需下载
        mirrors = [{"id": "accept", "base": base + "/{asset}"}]
        (work / "sources.json").write_text(json.dumps(
            {"build_id": sources["build_id"], "assets": sources["assets"],
             "mirrors": mirrors}, ensure_ascii=False), "utf-8")
        lib = library.Library(work / "catalog.db", auto_fetch=True)
        t0 = time.perf_counter()
        evs = lib.search("李自成", limit=3)
        timings["first_query_s"] = time.perf_counter() - t0
        downloaded = [p.name for p in work.glob("book-*.db")]
        check("首问命中明史本传", any(e.book == "明史" and "卷三百九" in e.juan for e in evs),
              f"{len(evs)} 段，下载 {len(downloaded)} 本书")
        check("首问自动下载", len(downloaded) >= 1, f"{downloaded[:3]}")
        check("首问耗时 < 15 s", timings["first_query_s"] < 15,
              f"{timings['first_query_s']:.2f}s（含下载）")

        # 3. 第二问：再按需下载
        t0 = time.perf_counter()
        evs2 = lib.search("苏轼", limit=3)
        check("二问命中宋史本传", any(e.book == "宋史" and "卷三百三十八" in e.juan for e in evs2))
        timings["second_query_s"] = time.perf_counter() - t0
        check("二问耗时 < 10 s", timings["second_query_s"] < 10, f"{timings['second_query_s']:.2f}s")

        # 4. catalog-only 能力
        from wk import person

        info = person.locate(lib.conn, "苏轼")
        check("locate 字子瞻", info.get("courtesy") == "子瞻")

        good = "《明史·卷三百九·流贼》：「李自成，米脂人，世居怀远堡李继迁寨。」"
        checks_v = lib.verify(good)
        check("引文核验正样本", not [c for c in checks_v if c["status"] == "FAIL"])
        bad = "《宋史·卷三百九·流贼》：「李自成，米脂人，世居怀远堡李继迁寨。」"
        checks_b = lib.verify(bad)
        check("引文核验负样本", bool([c for c in checks_b if c["status"] == "FAIL"]))

        # 5. 抽签
        from wk import story

        picks1 = story.draw(lib.conn, seed=7)
        picks2 = story.draw(lib.conn, seed=7)
        check("抽签确定性", picks1[0]["ticket"] == picks2[0]["ticket"], picks1[0]["ticket"])
        lib.close()
    finally:
        report = ROOT.parents[2] / "docs" / "baseline" / "acceptance-report.md"
        report.parent.mkdir(parents=True, exist_ok=True)
        ok = all(c[1] for c in checks)
        lines = [
            "# 端到端验收报告", "",
            f"- 镜像：`{base}`",
            f"- 时间：{time.strftime('%Y-%m-%d %H:%M:%S')}",
            f"- 结论：**{'PASS' if ok else 'FAIL'}**",
            "",
            "## 检查项", "",
            "| 项 | 结果 | 说明 |", "|---|---|---|",
        ]
        for name, passed, detail in checks:
            lines.append(f"| {name} | {'PASS' if passed else 'FAIL'} | {detail} |")
        lines += ["", "## 耗时", ""]
        for k, v in timings.items():
            lines.append(f"- {k}: {v:.2f}s")
        report.write_text("\n".join(lines) + "\n", "utf-8")
        print(f"\n报告：{report}")
        if not args.keep:
            shutil.rmtree(work, ignore_errors=True)
        code = 0 if ok else 1
    return code


if __name__ == "__main__":
    raise SystemExit(main())
