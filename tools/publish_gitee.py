#!/usr/bin/env python3
"""Gitee 国内镜像发布：校验令牌 → 建仓库（可选）→ 建 Release → 上传 28 个资产
→ 写回 package 清单 → 用真实 Gitee URL 跑端到端验收。

令牌只从文件读取，不打印、不进日志：
  ~/.config/ershisishi/gitee.token   （chmod 600，内容只有令牌本身）

用法：
  python3 tools/publish_gitee.py --check-token
  python3 tools/publish_gitee.py --all            # 建仓/上传/写清单/验收（推荐）
  python3 tools/publish_gitee.py --all --accept   # 上传后立即跑 accept_remote
"""
from __future__ import annotations

import argparse
import json
import mimetypes
import os
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RELEASE = ROOT / "dist" / "release"
TOKEN_FILE = Path(os.environ.get("GITEE_TOKEN_FILE",
                                 Path.home() / ".config" / "ershisishi" / "gitee.token"))
API = "https://gitee.com/api/v5"
TAG = "v1.2.0"
REPO_NAME = "ershisishi"


def token() -> str:
    if not TOKEN_FILE.exists():
        sys.exit(f"找不到令牌文件：{TOKEN_FILE}\n"
                 "请把 Gitee 私人令牌写进去：\n"
                 f"  mkdir -p {TOKEN_FILE.parent} && chmod 700 {TOKEN_FILE.parent}\n"
                 f"  printf '%s' '你的令牌' > {TOKEN_FILE} && chmod 600 {TOKEN_FILE}")
    if TOKEN_FILE.stat().st_mode & 0o077:
        print(f"⚠ {TOKEN_FILE} 权限过宽，请 chmod 600", file=sys.stderr)
    return TOKEN_FILE.read_text("utf-8").strip()


def api(method: str, path: str, *, data: dict | None = None,
        multipart: bytes | None = None, headers: dict | None = None,
        timeout: int = 60) -> tuple[int, dict | list | None]:
    url = f"{API}{path}"
    h = dict(headers or {})
    body = None
    if data is not None:
        body = urllib.parse.urlencode(data).encode()
        h.setdefault("Content-Type", "application/x-www-form-urlencoded")
    if multipart is not None:
        body = multipart
    req = urllib.request.Request(url, data=body, method=method, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            ctype = resp.headers.get("Content-Type", "")
            if "json" in ctype:
                return resp.status, json.loads(raw or b"{}")
            return resp.status, {"raw": raw[:200].decode("utf-8", "replace")}
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        try:
            payload = json.loads(raw or b"{}")
        except Exception:
            payload = {"raw": raw[:200].decode("utf-8", "replace")}
        return exc.code, payload


def whoami(tok: str) -> str:
    code, me = api("GET", f"/user?access_token={urllib.parse.quote(tok)}")
    if code != 200 or not isinstance(me, dict):
        sys.exit(f"令牌校验失败（HTTP {code}）：{me}")
    return me.get("login") or me.get("name")


def ensure_repo(tok: str, owner: str, private: bool) -> None:
    code, repo = api("GET", f"/repos/{owner}/{REPO_NAME}")
    if code == 200:
        print(f"仓库已存在：{owner}/{REPO_NAME}")
        return
    code, out = api("POST", "/user/repos", data={
        "access_token": tok, "name": REPO_NAME, "private": str(private).lower(),
        "description": "二十四史与资治通鉴：中国史书全文检索库（SQLite 分库资产与 WorkBuddy 技能）",
        "auto_init": "false", "has_issues": "true",
    })
    if code not in (200, 201):
        sys.exit(f"建仓失败（HTTP {code}）：{out}")
    print(f"已建仓库：{owner}/{REPO_NAME}（private={private}）")


def push_code(owner: str) -> None:
    """把本仓库 main 与 v1.2.0 推到 Gitee（令牌经 askpass 读取，不出现在命令行）。"""
    url = f"https://gitee.com/{owner}/{REPO_NAME}.git"
    probe = subprocess.run(["git", "ls-remote", url, "refs/heads/main"],
                           capture_output=True, text=True)
    if probe.returncode == 0 and probe.stdout.strip():
        print("Gitee 仓库已有 main，跳过代码推送")
        return
    ask = Path("/tmp/ershisishi-gitee-askpass.sh")
    ask.write_text(
        "#!/bin/sh\n"
        "case \"$1\" in\n"
        "  *Username*) echo '" + owner + "' ;;\n"
        "  *Password*) cat '" + str(TOKEN_FILE) + "' ;;\n"
        "esac\n", encoding="utf-8")
    ask.chmod(0o700)
    env = dict(os.environ, GIT_ASKPASS=str(ask), GIT_TERMINAL_PROMPT="0")
    r = subprocess.run(["git", "push", url,
                        "refs/heads/main:refs/heads/main",
                        "refs/tags/v1.2.0:refs/tags/v1.2.0"],
                       capture_output=True, text=True, env=env)
    print(r.stdout.strip() or r.stderr.strip())
    if r.returncode != 0:
        sys.exit("代码推送到 Gitee 失败：请确认令牌有 projects 权限")
    ask.unlink(missing_ok=True)


def release_by_tag(tok: str, owner: str) -> dict | None:
    code, rel = api("GET", f"/repos/{owner}/{REPO_NAME}/releases/tags/{TAG}?access_token={urllib.parse.quote(tok)}")
    return rel if code == 200 and isinstance(rel, dict) else None


def create_release(tok: str, owner: str, notes: str) -> dict:
    code, rel = api("POST", f"/repos/{owner}/{REPO_NAME}/releases", data={
        "access_token": tok, "tag_name": TAG, "name": f"二十四史与资治通鉴 {TAG}",
        "body": notes, "target_commitish": "main",
    })
    if code not in (200, 201):
        sys.exit(f"创建 Release 失败（HTTP {code}）：{rel}")
    return rel


def existing_assets(tok: str, owner: str, rid: int) -> set[str]:
    code, rel = api("GET", f"/repos/{owner}/{REPO_NAME}/releases/{rid}?access_token={urllib.parse.quote(tok)}")
    names: set[str] = set()
    if code == 200 and isinstance(rel, dict):
        for a in rel.get("assets") or []:
            if isinstance(a, dict) and a.get("name"):
                names.add(a["name"])
    return names


def upload(tok: str, owner: str, rid: int, path: Path, have: set[str]) -> bool:
    if path.name in have:
        print(f"  已有，跳过 {path.name}")
        return True
    boundary = "----ershisishi" + uuid.uuid4().hex
    ctype = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    head = (
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"access_token\"\r\n\r\n{tok}\r\n"
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{path.name}\"\r\n"
        f"Content-Type: {ctype}\r\n\r\n"
    ).encode()
    payload = head + path.read_bytes() + f"\r\n--{boundary}--\r\n".encode()
    code, out = api("POST", f"/repos/{owner}/{REPO_NAME}/releases/{rid}/attach_files",
                    multipart=payload,
                    headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
                    timeout=300)
    ok = code in (200, 201)
    print(("  ✓ " if ok else f"  ✗ HTTP {code} ") + path.name)
    if not ok:
        print(f"    {out}")
    return ok


def update_manifest(owner: str) -> None:
    p = ROOT / "platform" / "workbuddy" / "sources.json"
    doc = json.loads(p.read_text("utf-8"))
    base = f"https://gitee.com/{owner}/{REPO_NAME}/releases/download/{{build}}/{{asset}}"
    mirrors = [m for m in doc.get("mirrors", []) if m.get("id") != "gitee"]
    mirrors.append({"id": "gitee", "region": "cn", "base": base})
    doc["mirrors"] = mirrors
    p.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", "utf-8")
    print(f"已写回 Gitee 镜像：{base}")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check-token", action="store_true")
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--private", action="store_true", help="Gitee 仓库设为私有（资产仍需可匿名下载）")
    ap.add_argument("--accept", action="store_true", help="上传后跑 accept_remote")
    ap.add_argument("--owner", help="Gitee 登录名（默认用令牌查询）")
    args = ap.parse_args(argv)

    tok = token()
    owner = args.owner or whoami(tok)
    print(f"Gitee 账号：{owner}（令牌来自 {TOKEN_FILE}）")
    if args.check_token:
        print("令牌校验：OK")
        return 0
    if not args.all:
        print("未指定 --all，只做了令牌校验。")
        return 0

    ensure_repo(tok, owner, args.private)
    push_code(owner)
    rel = release_by_tag(tok, owner) or create_release(
        tok, owner, (RELEASE / "release-notes.md").read_text("utf-8"))
    rid = rel.get("id")
    print(f"Release {TAG} id={rid}")
    have = existing_assets(tok, owner, rid)
    ok = 0
    for path in sorted((RELEASE / "assets").glob("*.xz")):
        ok += upload(tok, owner, rid, path, have)
    print(f"上传完成：{ok}/28")
    update_manifest(owner)
    subprocess.run([sys.executable, str(ROOT / "tools" / "build_workbuddy_pkg.py"), "--strict"], check=False)
    if args.accept:
        base = f"https://gitee.com/{owner}/{REPO_NAME}/releases/download/{TAG}"
        return subprocess.run([sys.executable, str(ROOT / "tools" / "accept_remote.py"),
                               "--base", base]).returncode
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
