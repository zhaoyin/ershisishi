#!/usr/bin/env python3
"""发布流水线：单库 → 分库 → xz 资产 → 清单（sources.json）→ 上传命令。

用法：
  python3 tools/release.py --db data/wenku.db --out dist/release
  python3 tools/release.py --print-upload            # 只打印上传命令（gh / gitee / cos）

产物：
  <out>/data/catalog.db + book-*.db         分库原始文件
  <out>/assets/*.xz                         压缩资产（发布用）
  <out>/sources.json                        给 bootstrap 的清单（含 sha256/size/镜像）
  <out>/release-notes.md                    发布说明
"""
from __future__ import annotations

import argparse
import concurrent.futures
import hashlib
import json
import lzma
import platform
import time
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

from wk import db, split  # noqa: E402

MIRRORS = [
    {"id": "github", "region": "global",
     "base": "https://github.com/{owner}/{repo}/releases/download/{build}/{asset}"},
    {"id": "gitee", "region": "cn",
     "base": "https://gitee.com/{owner}/{repo}/releases/download/{build}/{asset}"},
    {"id": "cos", "region": "cn",
     "base": "https://{bucket}.cos.{region}.myqcloud.com/{build}/{asset}"},
]


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


def xz_asset(src: Path, dst: Path, level: int = 6) -> tuple[str, int, str]:
    data = lzma.compress(src.read_bytes(), preset=level)
    dst.write_bytes(data)
    return dst.name, len(data), hashlib.sha256(data).hexdigest()


def _fill_mirrors(owner: str, repo: str, bucket: str, cos_region: str) -> list[dict]:
    out = []
    for m in MIRRORS:
        base = (m["base"].replace("{owner}", owner).replace("{repo}", repo)
                .replace("{bucket}", bucket).replace("{region}", cos_region))
        out.append({**m, "base": base})
    return out


def build(db_path: Path, out: Path, build_id: str, jobs: int = 4,
          *, owner: str = "", repo: str = "", bucket: str = "",
          cos_region: str = "ap-guangzhou", data_dir: Path | None = None) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    data_dir = out / "data"
    assets_dir = out / "assets"
    assets_dir.mkdir(parents=True, exist_ok=True)
    for p in assets_dir.glob("*.xz"):
        p.unlink()

    if data_dir is not None and data_dir.exists() and any(data_dir.glob("catalog.db")):
        print(f"复用已构建分库：{data_dir}")
        rep = split.SplitReport(books=len(list(data_dir.glob("book-*.db"))),
                                catalog_bytes=(data_dir / "catalog.db").stat().st_size)
    else:
        rep = split.build(db_path, data_dir)
    print(f"分库完成：catalog {rep.catalog_bytes/1e6:.1f} MB，{rep.books} 本书，{rep.seconds:.1f}s")

    assets: dict[str, dict] = {}
    files = sorted(data_dir.glob("*.db"))
    t0 = time.time()
    with concurrent.futures.ThreadPoolExecutor(max_workers=jobs) as ex:
        futs = {ex.submit(xz_asset, p, assets_dir / (p.name + ".xz")): p for p in files}
        for fut in concurrent.futures.as_completed(futs):
            name, size, digest = fut.result()
            assets[name] = {"size": size, "sha256": digest}
            print(f"  {name:22s} {size/1e6:7.1f} MB", flush=True)
    print(f"压缩完成 {len(files)} 个资产，{time.time()-t0:.1f}s")

    sources = {
        "build_id": build_id,
        "primary": "catalog.db.xz",
        "assets": assets,
        "mirrors": _fill_mirrors(owner, repo, bucket, cos_region),
        "note": ("mirrors 里的 {owner}/{repo}/{bucket}/{region} 需替换为真实值；"
                 "bootstrap 先取 catalog.db.xz，运行时按需取 book-*.db.xz。"),
    }
    (out / "sources.json").write_text(json.dumps(sources, ensure_ascii=False, indent=2) + "\n", "utf-8")
    (out / "manifest.json").write_text(json.dumps(
        {"build_id": build_id, "assets": assets, "generated": time.strftime("%Y-%m-%dT%H:%M:%S")},
        ensure_ascii=False, indent=2) + "\n", "utf-8")

    total = sum(a["size"] for a in assets.values())
    notes = [
        f"# 二十四史与资治通鉴（ershisishi）{build_id}",
        "",
        f"- 分库：catalog.db + {rep.books} 本 book-*.db",
        f"- 压缩资产 {len(assets)} 个，合计 {total/1e6:.1f} MB",
        f"- 首用只需 catalog.db.xz（{assets.get('catalog.db.xz',{}).get('size',0)/1e6:.1f} MB），其余按书下载",
        "",
        "## 资产",
        "",
        "| 文件 | MB | sha256 |",
        "|---|---|---|",
    ]
    for name in sorted(assets):
        notes.append(f"| {name} | {assets[name]['size']/1e6:.1f} | `{assets[name]['sha256'][:16]}…` |")
    (out / "release-notes.md").write_text("\n".join(notes) + "\n", "utf-8")
    return sources


def print_upload(out: Path) -> None:
    print("""# GitHub（海外主源）
gh release create {build} {out}/assets/*.xz {out}/sources.json \\
  --title "二十四史与资治通鉴 {build}" --notes-file {out}/release-notes.md

# Gitee（国内；单附件 ≤100 MB，本书库单资产均小于 50 MB）
gitee release create {build} -a {out}/assets/*.xz

# 腾讯 COS（国内主源，需自定义域名或默认域名公开读）
coscmd upload -r {out}/assets/ /{build}/

# 替换 sources.json 里的占位符后再上传（owner/repo/bucket/region）""".format(build="<build_id>", out=out))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=str(ROOT / "data" / "wenku.db"))
    ap.add_argument("--out", default=str(ROOT / "dist" / "release"))
    ap.add_argument("--build-id", default=time.strftime("%Y.%m.%d"))
    ap.add_argument("--jobs", type=int, default=4)
    ap.add_argument("--print-upload", action="store_true", help="只打印上传命令")
    ap.add_argument("--data-dir", help="复用已构建的分库目录（跳过 split）")
    ap.add_argument("--owner", default="", help="GitHub/Gitee owner")
    ap.add_argument("--repo", default="", help="仓库名")
    ap.add_argument("--bucket", default="", help="腾讯 COS 桶名")
    ap.add_argument("--cos-region", default="ap-guangzhou")
    args = ap.parse_args(argv)

    out = Path(args.out)
    if args.print_upload:
        print_upload(out)
        return 0

    dbfile = Path(args.db)
    if not dbfile.exists():
        sys.exit(f"单库不存在：{dbfile}")
    sources = build(dbfile, out, args.build_id, args.jobs,
                    owner=args.owner, repo=args.repo, bucket=args.bucket,
                    cos_region=args.cos_region,
                    data_dir=Path(args.data_dir) if args.data_dir else None)
    print(f"\n清单：{out/'sources.json'}")
    print(f"资产目录：{out/'assets'}")
    print(f"首用资产：catalog.db.xz {sources['assets'].get('catalog.db.xz',{}).get('size',0)/1e6:.1f} MB")
    print("下一步：替换 sources.json 的镜像占位符 → 上传（python3 tools/release.py --print-upload）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
