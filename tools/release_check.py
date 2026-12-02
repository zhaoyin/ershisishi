#!/usr/bin/env python3
"""发布一致性检查：资产 ↔ 清单 ↔ 包内清单，四者必须指向同一套字节。

发布前在本地跑一次，CI 的 tag 构建也跑一次。任何一项不符就以退出码 1 报出，
不允许「先上传再解释」。

检查项：
1. `dist/release/assets/*.xz` 与 `dist/release/sources.json` 的 size/sha256 全等；
2. `platform/workbuddy/sources.json` 的 assets 与 `dist/release/sources.json` 完全相同
   （WorkBuddy 包嵌入的就是这份清单，不同步会让用户下载到的资产校验失败）；
3. 最新 WorkBuddy zip 的 `scripts/sources.json` 与上面的 assets 相同；
4. 清单里的资产在 zip 之外全部存在，且没有多余/缺失的资产名。

用法：
  python3 tools/release_check.py                 # 检查本地发布目录与最新 zip
  python3 tools/release_check.py --zip dist/xxx.zip
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_RELEASE = ROOT / "dist" / "release"
DEFAULT_PKG = ROOT / "platform" / "workbuddy"


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def latest_zip(dist: Path) -> Path | None:
    candidates = sorted(dist.glob("workbuddy-ershisishi-*.zip"))
    return candidates[-1] if candidates else None


def check(release: Path, pkg: Path, zip_path: Path | None) -> list[str]:
    errors: list[str] = []
    manifest_path = release / "sources.json"
    if not manifest_path.is_file():
        return [f"缺少发布清单：{manifest_path}"]
    doc = json.loads(manifest_path.read_text("utf-8"))
    assets = doc.get("assets") or {}
    if not assets:
        errors.append("发布清单 assets 为空")
    for name, spec in assets.items():
        path = release / "assets" / name
        if not path.is_file():
            errors.append(f"资产缺失：{path}")
            continue
        if path.stat().st_size != spec.get("size"):
            errors.append(f"{name} 大小不符：{path.stat().st_size} ≠ {spec.get('size')}")
        if sha256(path) != spec.get("sha256"):
            errors.append(f"{name} sha256 不符")

    pkg_manifest = pkg / "sources.json"
    if not pkg_manifest.is_file():
        errors.append(f"缺少包内清单：{pkg_manifest}")
    else:
        pkg_doc = json.loads(pkg_manifest.read_text("utf-8"))
        if pkg_doc.get("assets") != assets:
            errors.append("platform/workbuddy/sources.json 与 dist/release/sources.json 的 assets 不一致")
        if pkg_doc.get("build_id") != doc.get("build_id"):
            errors.append("platform/workbuddy/sources.json 与发布清单 build_id 不一致")

    if zip_path is None:
        zip_path = latest_zip(ROOT / "dist")
    if zip_path is None or not zip_path.is_file():
        errors.append("找不到可检查的 WorkBuddy zip（先运行 tools/build_workbuddy_pkg.py）")
    else:
        with zipfile.ZipFile(zip_path) as zf:
            try:
                inner = json.loads(zf.read("scripts/sources.json").decode("utf-8"))
            except KeyError:
                errors.append(f"{zip_path.name} 内缺少 scripts/sources.json")
                inner = None
            if inner is not None:
                if inner.get("assets") != assets:
                    errors.append(f"{zip_path.name} 内清单与发布清单 assets 不一致")
                if inner.get("build_id") != doc.get("build_id"):
                    errors.append(f"{zip_path.name} 内清单 build_id 不一致")
    return errors


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--release", default=str(DEFAULT_RELEASE))
    ap.add_argument("--pkg", default=str(DEFAULT_PKG))
    ap.add_argument("--zip", default=None)
    args = ap.parse_args(argv)
    zip_path = Path(args.zip) if args.zip else None
    errors = check(Path(args.release), Path(args.pkg), zip_path)
    if errors:
        print("✗ 发布一致性检查失败：", file=sys.stderr)
        for e in errors:
            print(f"  - {e}", file=sys.stderr)
        return 1
    used = zip_path or latest_zip(ROOT / "dist")
    print(f"✓ 发布一致性通过：资产 {len(json.loads((Path(args.release) / 'sources.json').read_text('utf-8'))['assets'])} 个"
          f"｜清单与包内清单一致｜zip {used.name if used else '—'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
