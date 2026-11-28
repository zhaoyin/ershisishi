#!/usr/bin/env python3
"""拉取上游语料到本技能目录（开发者/CI 用，避免把 244 MB 语料提交进仓库）。

默认从上游仓库 zip 包下载，然后组装：
  <repo>/data/        → corpus/
  <repo>/0*.md        → sources/indexes/
  <repo>/tools/{aliases,aliases_events,extra_names,name_blocklist,cases}.md → sources/meta/

用法：
  python3 tools/fetch_corpus.py --force
  python3 tools/fetch_corpus.py --ref main --dest .
"""
from __future__ import annotations

import argparse
import shutil
import sys
import tempfile
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_URL = ("https://codeload.github.com/whewgg/"
               "skill-The-Twenty-Four-Histories-history/zip/refs/heads/{ref}")
META = ("aliases.md", "aliases_events.md", "extra_names.md", "name_blocklist.md", "cases.md")


def fetch(url: str, tmp: Path) -> Path:
    zip_path = tmp / "upstream.zip"
    print(f"下载 {url}")
    with urllib.request.urlopen(url, timeout=300) as resp, open(zip_path, "wb") as f:
        shutil.copyfileobj(resp, f)
    with zipfile.ZipFile(zip_path) as z:
        z.extractall(tmp / "up")
    roots = [p for p in (tmp / "up").iterdir() if p.is_dir()]
    if not roots:
        sys.exit("压缩包结构异常：找不到顶层目录")
    return roots[0]


def install(src: Path, dest: Path, force: bool) -> tuple[int, int]:
    data = src / "data"
    if not data.is_dir():
        sys.exit(f"上游缺少 data/：{src}")
    books = [p for p in data.iterdir() if p.is_dir()]
    files = list(data.rglob("*.md"))
    if len(books) != 27 or len(files) != 4408:
        print(f"⚠ 上游计数异常：{len(books)} 部 / {len(files)} 文件（期望 27 / 4408）")

    corpus = dest / "corpus"
    if corpus.exists():
        if not force:
            sys.exit(f"{corpus} 已存在；要覆盖请加 --force")
        shutil.rmtree(corpus)
    shutil.copytree(data, corpus)

    idx = dest / "sources" / "indexes"
    idx.mkdir(parents=True, exist_ok=True)
    for md in sorted(src.glob("0*.md")):
        shutil.copyfile(md, idx / md.name)
    meta = dest / "sources" / "meta"
    meta.mkdir(parents=True, exist_ok=True)
    for name in META:
        p = src / "tools" / name
        if p.exists():
            shutil.copyfile(p, meta / name)
    return len(books), len(files)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--ref", default="main")
    ap.add_argument("--url", default=DEFAULT_URL)
    ap.add_argument("--dest", default=str(ROOT))
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args(argv)

    with tempfile.TemporaryDirectory(prefix="ershisishi-corpus-") as td:
        src = fetch(args.url.format(ref=args.ref), Path(td))
        books, files = install(src, Path(args.dest), args.force)
    print(f"完成：{books} 部书 / {files} 个文件 → {Path(args.dest)/'corpus'}")
    print("下一步：python3 tools/wenku.py build --corpus corpus && python3 tools/wenku.py enrich --sources sources")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
