#!/usr/bin/env python3
"""发布清单落地与上传：把分库资产清单改写成真实镜像，并可一键上传。

默认只打印命令（dry-run）。真正上传要显式加 --execute，且各自需要凭证：
  GitHub：已登录的 gh CLI（gh auth status）
  Gitee ：环境变量 GITEE_TOKEN（仓库写权限）
  COS   ：本机 coscmd 或 rclone（脚本只生成命令，不代管凭证）

用法：
  python3 tools/publish.py --owner your-name --repo ershisishi --tag 1.2.0
  python3 tools/publish.py --owner your-name --repo ershisishi --tag 1.2.0 --execute --github
  python3 tools/publish.py --verify-local
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_RELEASE = ROOT / "dist" / "release"


def load_sources(path: Path) -> dict:
    return json.loads(path.read_text("utf-8"))


def apply_mirrors(doc: dict, owner: str, repo: str, bucket: str, region: str) -> dict:
    out = json.loads(json.dumps(doc))
    for m in out.get("mirrors", []):
        m["base"] = (m["base"].replace("{owner}", owner).replace("{repo}", repo)
                     .replace("{bucket}", bucket).replace("{region}", region))
    return out


def verify_local(release: Path, doc: dict) -> list[str]:
    bad: list[str] = []
    for name, spec in doc["assets"].items():
        p = release / "assets" / name
        if not p.exists():
            bad.append(f"缺文件 {name}")
            continue
        if p.stat().st_size != spec["size"]:
            bad.append(f"大小不符 {name}")
            continue
        digest = hashlib.sha256(p.read_bytes()).hexdigest()
        if digest != spec["sha256"]:
            bad.append(f"sha256 不符 {name}")
    return bad


def _assets(release: Path) -> list[Path]:
    return sorted((release / "assets").glob("*.xz"))


def github_cmd(release: Path, doc: dict, tag: str) -> str:
    assets = " ".join(str(p) for p in _assets(release))
    title = f"二十四史与资治通鉴 {tag}"
    notes = release / "release-notes.md"
    return (f'gh release create "{tag}" {assets} --title "{title}" '
            f'--notes-file "{notes}"')


def gitee_curl(release: Path, doc: dict, tag: str, owner: str, repo: str) -> str:
    lines = [
        f'curl -sS -X POST "https://gitee.com/api/v5/repos/{owner}/{repo}/releases" \\',
        '  -d "access_token=$GITEE_TOKEN" -d "tag_name=' + tag + '" \\',
        '  -d "name=二十四史与资治通鉴 ' + tag + '" -d "body=$(cat ' + str(release / "release-notes.md") + ')"',
        "# 取返回的 release id 后逐个上传附件：",
        'for f in ' + str(release / "assets") + '/*.xz; do',
        f'  curl -sS -X POST "https://gitee.com/api/v5/repos/{owner}/{repo}/releases/$REL_ID/attach_files" \\',
        '    -F "access_token=$GITEE_TOKEN" -F "file=@$f";',
        "done",
    ]
    return "\n".join(lines)


def cos_cmd(release: Path, bucket: str, region: str, tag: str) -> str:
    return (f"# 任选其一\n"
            f"coscmd upload -r {release / 'assets'}/ /{tag}/\n"
            f"rclone copy {release / 'assets'}/ cos:{bucket}-{region}/{tag}/ --checksum")


def do_github(release: Path, doc: dict, tag: str) -> int:
    try:
        auth = subprocess.run(["gh", "auth", "status"], capture_output=True, text=True)
    except FileNotFoundError:
        print("✗ 未安装 gh CLI", file=sys.stderr)
        return 2
    if auth.returncode != 0:
        print("✗ gh 未登录：先运行 gh auth login", file=sys.stderr)
        return 2
    title = f"二十四史与资治通鉴 {tag}"
    notes = release / "release-notes.md"
    create = subprocess.run(
        ["gh", "release", "create", tag, *map(str, _assets(release)),
         "--title", title, "--notes-file", str(notes)],
        capture_output=True, text=True)
    if create.returncode != 0 and "already exists" not in (create.stderr or ""):
        print(create.stderr, file=sys.stderr)
        return create.returncode
    up = subprocess.run(["gh", "release", "upload", tag, *map(str, _assets(release)), "--clobber"],
                        capture_output=True, text=True)
    print(up.stdout or up.stderr)
    return up.returncode


def do_gitee(release: Path, doc: dict, tag: str, owner: str, repo: str) -> int:
    token = os.environ.get("GITEE_TOKEN")
    if not token:
        print("✗ 需要环境变量 GITEE_TOKEN", file=sys.stderr)
        return 2
    base = f"https://gitee.com/api/v5/repos/{owner}/{repo}"
    body = (release / "release-notes.md").read_text("utf-8")
    data = urllib.parse.urlencode({
        "access_token": token, "tag_name": tag,
        "name": f"二十四史与资治通鉴 {tag}", "body": body,
    }).encode()
    req = urllib.request.Request(f"{base}/releases", data=data, method="POST")
    with urllib.request.urlopen(req, timeout=30) as resp:
        rel = json.loads(resp.read())
    rid = rel.get("id")
    print(f"release id={rid}")
    import mimetypes
    for p in _assets(release):
        boundary = "----ershisishi" + str(int(time.time()))
        ctype = mimetypes.guess_type(p.name)[0] or "application/octet-stream"
        with open(p, "rb") as f:
            payload = (
                f"--{boundary}\r\nContent-Disposition: form-data; name=\"access_token\"\r\n\r\n{token}\r\n"
                f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{p.name}\"\r\n"
                f"Content-Type: {ctype}\r\n\r\n"
            ).encode() + f.read() + f"\r\n--{boundary}--\r\n".encode()
        req = urllib.request.Request(
            f"{base}/releases/{rid}/attach_files", data=payload, method="POST",
            headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
        with urllib.request.urlopen(req, timeout=120) as resp:
            print(p.name, resp.status)
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--release", default=str(DEFAULT_RELEASE))
    ap.add_argument("--owner", default="YOUR_GITHUB")
    ap.add_argument("--repo", default="ershisishi")
    ap.add_argument("--bucket", default="ershisishi")
    ap.add_argument("--region", default="ap-guangzhou")
    ap.add_argument("--tag", default="1.2.0")
    ap.add_argument("--execute", action="store_true", help="真正执行上传（默认 dry-run）")
    ap.add_argument("--github", action="store_true")
    ap.add_argument("--gitee", action="store_true")
    ap.add_argument("--cos", action="store_true")
    ap.add_argument("--verify-local", action="store_true")
    ap.add_argument("--install-manifest", action="store_true",
                    help="把改写后的清单写入 platform/workbuddy/sources.json")
    args = ap.parse_args(argv)

    release = Path(args.release)
    src = release / "sources.json"
    if not src.exists():
        sys.exit(f"找不到 {src}：先运行 tools/release.py")
    doc = apply_mirrors(load_sources(src), args.owner, args.repo, args.bucket, args.region)

    if args.verify_local:
        bad = verify_local(release, doc)
        print("本地资产校验：" + ("PASS" if not bad else "FAIL " + "; ".join(bad[:5])))
        return 0 if not bad else 1

    final = release / "sources-final.json"
    final.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", "utf-8")
    print(f"清单写入：{final}")
    if args.install_manifest:
        dst = ROOT / "platform" / "workbuddy" / "sources.json"
        dst.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", "utf-8")
        print(f"已安装到技能包：{dst}")

    if args.github:
        print("\n# GitHub")
        print(github_cmd(release, doc, args.tag))
        if args.execute:
            return do_github(release, doc, args.tag)
    if args.gitee:
        print("\n# Gitee（需要 GITEE_TOKEN）")
        print(gitee_curl(release, doc, args.tag, args.owner, args.repo))
        if args.execute:
            return do_gitee(release, doc, args.tag, args.owner, args.repo)
    if args.cos:
        print("\n# 腾讯 COS")
        print(cos_cmd(release, args.bucket, args.region, args.tag))
    if not (args.github or args.gitee or args.cos):
        print("未指定 --github/--gitee/--cos，只落地清单；上传时加对应开关。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
