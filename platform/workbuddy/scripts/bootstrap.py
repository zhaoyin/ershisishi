#!/usr/bin/env python3
"""二十四史与资治通鉴 WorkBuddy 数据引导器（只依赖 Python 标准库）。

检索库（wenku.db 与按书分库）体积远超 WorkBuddy 3 MB 包体上限，因此不随技能包分发：
首次使用时由本脚本并发探测镜像、断点续传下载、校验 sha256 后解压到本地缓存。

用法：
  python3 scripts/bootstrap.py                # 首次使用：探测 + 下载 + 校验 + 解压（幂等）
  python3 scripts/bootstrap.py --check        # 只探测源状态，不下载
  python3 scripts/bootstrap.py --from PATH    # 离线兜底：手动放置数据（支持 .xz / .tar.xz / 成品库）
  python3 scripts/bootstrap.py --mirror ID    # 指定源，跳过竞速与跨源重试
  python3 scripts/bootstrap.py --json         # 机器可读输出（进度与日志走 stderr）

退出码：0 成功 / 2 清单或参数错误 / 3 网络失败。

缓存目录：<缓存根>/ershisishi/<build_id>/
  Windows  %USERPROFILE%\\.workbuddy\\cache\\ershisishi\\<build_id>
  其他     ~/.workbuddy/cache/ershisishi/<build_id>
  环境变量 HANQING_CACHE_DIR 可整体覆盖「缓存目录」（不再拼接 build_id）。
"""
from __future__ import annotations

import hashlib
import json
import lzma
import os
import shutil
import socket
import sys
import tarfile
import threading
import time
import urllib.error
import urllib.request

PROBE_BYTES = 256 * 1024
PROBE_TIMEOUT = 2.5
PROBE_GRACE = 1.0
MIN_THROUGHPUT = 50 * 1024
MAX_ATTEMPTS = 3
BLOCK = 64 * 1024
PRIMARY = "catalog.db"
USER_AGENT = "ershisishi-bootstrap/1.0"

EXIT_OK = 0
EXIT_MANIFEST = 2
EXIT_NETWORK = 3

_PLACEHOLDER = ("build", "asset")


class ManifestError(ValueError):
    """sources.json 结构或取值不合法。"""


class FetchError(RuntimeError):
    """网络层失败（可换源重试）。"""


class IntegrityError(RuntimeError):
    """下载内容与清单 sha256 不符。"""


# ---------------------------------------------------------------- 清单解析


def _plain_name(value: str) -> bool:
    """资产名 / build_id 必须是单层名字，防止拼路径时逃出缓存目录。"""
    return bool(value) and not value.startswith(".") and not any(
        ch in value for ch in ("/", "\\", "\x00")
    ) and ".." not in value


def _hex64(value: str) -> bool:
    return len(value) == 64 and all(ch in "0123456789abcdef" for ch in value)


def parse_manifest(raw) -> dict:
    """校验并规范化 sources.json。

    接受已解析的 dict 或 JSON 文本/字节，返回
    {"build_id": str, "assets": {name: {"size": int, "sha256": str, "chunks": list|None}},
     "mirrors": [{"id": str, "base": str}]}。
    失败抛 ManifestError（带中文原因），不做任何网络与磁盘动作。
    """
    if isinstance(raw, (bytes, bytearray)):
        raw = raw.decode("utf-8")
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ManifestError(f"sources.json 不是合法 JSON：{exc}") from None
    if not isinstance(raw, dict):
        raise ManifestError("sources.json 顶层必须是对象")

    build_id = raw.get("build_id")
    if not isinstance(build_id, str) or not _plain_name(build_id):
        raise ManifestError("build_id 缺失或含路径字符")

    assets_raw = raw.get("assets")
    if not isinstance(assets_raw, dict) or not assets_raw:
        raise ManifestError("assets 缺失或为空对象")
    assets = {}
    for name, spec in assets_raw.items():
        if not isinstance(name, str) or not _plain_name(name):
            raise ManifestError(f"资产名不合法：{name!r}")
        if not isinstance(spec, dict):
            raise ManifestError(f"资产 {name} 的描述必须是对象")
        size = spec.get("size", 0)
        if not isinstance(size, int) or isinstance(size, bool) or size < 0:
            raise ManifestError(f"资产 {name} 的 size 必须是非负整数")
        sha = spec.get("sha256", "")
        if not isinstance(sha, str):
            raise ManifestError(f"资产 {name} 的 sha256 必须是字符串")
        sha = sha.strip().lower()
        if sha and not _hex64(sha):
            raise ManifestError(f"资产 {name} 的 sha256 必须是 64 位十六进制")
        chunks = spec.get("chunks")
        if chunks is not None:
            if not isinstance(chunks, list) or not chunks:
                raise ManifestError(f"资产 {name} 的 chunks 必须是非空数组")
            total = 0
            norm = []
            for idx, chunk in enumerate(chunks):
                if not isinstance(chunk, dict):
                    raise ManifestError(f"资产 {name} 的第 {idx} 个分片必须是对象")
                csize = chunk.get("size")
                csha = chunk.get("sha256", "")
                if not isinstance(csize, int) or isinstance(csize, bool) or csize <= 0:
                    raise ManifestError(f"资产 {name} 的第 {idx} 个分片 size 不合法")
                if not isinstance(csha, str) or not _hex64(csha.strip().lower()):
                    raise ManifestError(f"资产 {name} 的第 {idx} 个分片 sha256 不合法")
                total += csize
                norm.append({"size": csize, "sha256": csha.strip().lower()})
            if size and total != size:
                raise ManifestError(f"资产 {name} 的分片总大小 {total} 与 size {size} 不符")
            chunks = norm
        assets[name] = {"size": size, "sha256": sha, "chunks": chunks}

    mirrors_raw = raw.get("mirrors")
    if not isinstance(mirrors_raw, list) or not mirrors_raw:
        raise ManifestError("mirrors 缺失或为空数组")
    mirrors = []
    seen_ids = set()
    for idx, mirror in enumerate(mirrors_raw):
        if not isinstance(mirror, dict):
            raise ManifestError(f"第 {idx} 个镜像必须是对象")
        mid = mirror.get("id")
        base = mirror.get("base")
        if not isinstance(mid, str) or not mid.strip():
            raise ManifestError(f"第 {idx} 个镜像的 id 缺失")
        if mid in seen_ids:
            raise ManifestError(f"镜像 id 重复：{mid}")
        if not isinstance(base, str) or not base.strip():
            raise ManifestError(f"镜像 {mid} 的 base 缺失")
        if "{asset}" not in base:
            raise ManifestError(f"镜像 {mid} 的 base 缺少 {{asset}} 占位符")
        if not base.startswith(("http://", "https://")):
            raise ManifestError(f"镜像 {mid} 的 base 必须是 http(s) 地址")
        for bad in _unknown_placeholders(base):
            raise ManifestError(f"镜像 {mid} 的 base 含未知占位符 {{{bad}}}")
        seen_ids.add(mid)
        entry = {"id": mid, "base": base}
        over = mirror.get("assets")
        if over is not None:
            if not isinstance(over, dict):
                raise ManifestError(f"镜像 {mid} 的 assets 必须是对象")
            norm = {}
            for aname, aspec in over.items():
                if not isinstance(aname, str) or not _plain_name(aname):
                    raise ManifestError(f"镜像 {mid} 的资产名不合法：{aname!r}")
                if not isinstance(aspec, dict):
                    raise ManifestError(f"镜像 {mid} 的资产 {aname} 必须是对象")
                asize = aspec.get("size", 0)
                asha = aspec.get("sha256", "")
                if not isinstance(asize, int) or isinstance(asize, bool) or asize < 0:
                    raise ManifestError(f"镜像 {mid} 的资产 {aname} size 不合法")
                if not isinstance(asha, str) or not _hex64(asha.strip().lower()):
                    raise ManifestError(f"镜像 {mid} 的资产 {aname} sha256 不合法")
                norm[aname] = {"size": asize, "sha256": asha.strip().lower(), "chunks": None}
            entry["assets"] = norm
        mirrors.append(entry)

    return {"build_id": build_id, "assets": assets, "mirrors": mirrors}


def _unknown_placeholders(base: str) -> list:
    out = []
    idx = 0
    while True:
        start = base.find("{", idx)
        if start < 0:
            return out
        end = base.find("}", start)
        if end < 0:
            return out + [base[start:]]
        token = base[start + 1:end]
        if token not in _PLACEHOLDER:
            out.append(token)
        idx = end + 1


def build_url(base: str, build_id: str, asset: str) -> str:
    return base.replace("{build}", build_id).replace("{asset}", asset)


def load_manifest(path=None) -> tuple:
    """读取 sources.json；默认先找脚本同目录，再找 ../sources.json。"""
    candidates = [path] if path else _default_sources_paths()
    tried = []
    for item in candidates:
        tried.append(str(item))
        if os.path.isfile(item):
            with open(item, "rb") as fh:
                return parse_manifest(fh.read()), item
    raise ManifestError("找不到 sources.json，已尝试：\n  " + "\n  ".join(tried))


def _default_sources_paths() -> list:
    here = os.path.dirname(os.path.abspath(__file__))
    return [os.path.join(here, "sources.json"), os.path.join(os.path.dirname(here), "sources.json")]


# ---------------------------------------------------------------- 缓存路径


def cache_data_dir(build_id: str, env=None, platform_name=None) -> str:
    """缓存目录。HANQING_CACHE_DIR 直接指定本次数据目录（不再拼 build_id）。"""
    env = os.environ if env is None else env
    platform_name = os.name if platform_name is None else platform_name
    override = (env.get("HANQING_CACHE_DIR") or "").strip()
    if override:
        return os.path.abspath(os.path.expanduser(override))
    if platform_name == "nt":
        home = env.get("USERPROFILE") or env.get("HOME") or os.path.expanduser("~")
    else:
        home = os.path.expanduser("~")
    return os.path.join(home, ".workbuddy", "cache", "ershisishi", build_id)


def asset_target(asset: str) -> str:
    """资产文件名对应的落地文件名（wenku.db.xz → wenku.db）。"""
    if asset.endswith(".tar.xz"):
        return asset[: -len(".tar.xz")]
    if asset.endswith(".xz"):
        return asset[: -len(".xz")]
    return asset


def primary_asset(manifest: dict) -> tuple:
    """主资产：落地名为 wenku.db 的那个，否则清单第一个。"""
    for name, spec in manifest["assets"].items():
        if asset_target(name) == PRIMARY:
            return name, spec
    name = next(iter(manifest["assets"]))
    return name, manifest["assets"][name]


# ---------------------------------------------------------------- 校验与探测


def sha256_file(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            buf = fh.read(1 << 20)
            if not buf:
                break
            digest.update(buf)
    return digest.hexdigest()


def pick_mirror(probes, min_throughput: int = MIN_THROUGHPUT):
    """从探测结果里挑吞吐最高的可用源；全部失败或都低于阈值时返回 None。"""
    usable = [
        p for p in probes
        if p.get("ok") and p.get("bytes", 0) > 0 and p.get("throughput", 0) >= min_throughput
    ]
    if not usable:
        return None
    return max(usable, key=lambda p: (p.get("throughput", 0), -(p.get("latency_ms") or 10 ** 9)))


def probe_mirror(mirror: dict, build_id: str, asset: str, timeout: float = PROBE_TIMEOUT) -> dict:
    """用 256 KiB Range 探测一个源，测首字节延迟与传输吞吐。"""
    url = build_url(mirror["base"], build_id, asset)
    out = {
        "id": mirror["id"], "url": url, "ok": False, "status": None,
        "bytes": 0, "latency_ms": None, "throughput": 0, "error": None,
    }
    started = time.monotonic()
    try:
        req = urllib.request.Request(
            url,
            headers={
                "Range": f"bytes=0-{PROBE_BYTES - 1}",
                "User-Agent": USER_AGENT,
                "Accept-Encoding": "identity",
            },
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            out["status"] = getattr(resp, "status", None) or resp.getcode()
            first = resp.read(1)
            first_at = time.monotonic()
            rest = resp.read(PROBE_BYTES - 1) if first else b""
            ended = time.monotonic()
        body = first + rest
        out["bytes"] = len(body)
        out["latency_ms"] = round((first_at - started) * 1000, 1)
        transfer = max(ended - first_at, 1e-6)
        out["throughput"] = int(len(rest) / transfer) if rest else 0
        out["ok"] = bool(first) and out["status"] in (200, 206)
        if not out["ok"]:
            out["error"] = f"HTTP {out['status']} 无内容"
    except (urllib.error.URLError, urllib.error.HTTPError, socket.timeout, OSError, ValueError) as exc:
        out["error"] = f"{type(exc).__name__}: {exc}"
        out["latency_ms"] = round((time.monotonic() - started) * 1000, 1)
    return out


def race_mirrors(mirrors, build_id: str, asset: str, timeout: float = PROBE_TIMEOUT) -> list:
    """并发探测全部源；超时未返回的按失败处理。"""
    results = [None] * len(mirrors)

    def run(index: int, mirror: dict) -> None:
        results[index] = probe_mirror(mirror, build_id, asset, timeout)

    threads = [
        threading.Thread(target=run, args=(i, m), daemon=True) for i, m in enumerate(mirrors)
    ]
    for thread in threads:
        thread.start()
    deadline = time.monotonic() + timeout + PROBE_GRACE
    for thread in threads:
        thread.join(max(0.0, deadline - time.monotonic()))
    for index, mirror in enumerate(mirrors):
        if results[index] is None:
            results[index] = {
                "id": mirror["id"], "url": build_url(mirror["base"], build_id, asset),
                "ok": False, "status": None, "bytes": 0, "latency_ms": None,
                "throughput": 0, "error": f"探测超时（>{timeout}s）",
            }
    return results


# ---------------------------------------------------------------- 下载与落盘


def _human_bytes(count: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if abs(count) < 1024 or unit == "GB":
            return f"{count:.1f} {unit}" if unit != "B" else f"{int(count)} B"
        count /= 1024.0
    return f"{count:.1f} GB"


def _resume_download(url: str, part_path: str, size: int, log) -> None:
    """单次 Range 续传。失败抛 FetchError，已写内容保留在 .part 里等下次续。"""
    have = os.path.getsize(part_path) if os.path.exists(part_path) else 0
    if size and have == size:
        return
    if size and have > size:
        os.remove(part_path)
        have = 0
    headers = {"User-Agent": USER_AGENT, "Accept-Encoding": "identity"}
    if have:
        headers["Range"] = f"bytes={have}-"
    req = urllib.request.Request(url, headers=headers)
    try:
        resp = urllib.request.urlopen(req, timeout=15)
    except (urllib.error.URLError, urllib.error.HTTPError, socket.timeout, OSError) as exc:
        raise FetchError(f"{type(exc).__name__}: {exc}") from None

    with resp:
        status = getattr(resp, "status", None) or resp.getcode()
        if status not in (200, 206):
            raise FetchError(f"HTTP {status}")
        mode = "ab" if (have and status == 206) else "wb"
        if have and status == 200:
            have = 0  # 服务端忽略 Range，只能重下
        written = have
        last_report = time.monotonic()
        began = last_report
        try:
            with open(part_path, mode) as fh:
                while True:
                    buf = resp.read(BLOCK)
                    if not buf:
                        break
                    fh.write(buf)
                    written += len(buf)
                    now = time.monotonic()
                    if now - last_report >= 1.0:
                        last_report = now
                        speed = (written - have) / max(now - began, 1e-6)
                        if size:
                            pct = written * 100.0 / size
                            log(f"  {_human_bytes(written)} / {_human_bytes(size)}"
                                f"（{pct:.1f}%）{_human_bytes(speed)}/s")
                        else:
                            log(f"  {_human_bytes(written)}  {_human_bytes(speed)}/s")
        except (socket.timeout, OSError) as exc:
            raise FetchError(f"传输中断：{type(exc).__name__}: {exc}") from None
    if size and written != size:
        raise FetchError(f"字节数不符：期望 {size}，实际 {written}")


def _verify_chunks(path: str, chunks) -> None:
    offset = 0
    with open(path, "rb") as fh:
        for idx, chunk in enumerate(chunks):
            fh.seek(offset)
            digest = hashlib.sha256()
            left = chunk["size"]
            while left > 0:
                buf = fh.read(min(BLOCK, left))
                if not buf:
                    raise IntegrityError(f"分片 {idx} 读不满 {chunk['size']} 字节")
                digest.update(buf)
                left -= len(buf)
            if digest.hexdigest() != chunk["sha256"]:
                raise IntegrityError(f"分片 {idx} sha256 不符")
            offset += chunk["size"]


def _copy_file(src: str, dst: str) -> None:
    """先写 .tmp 再原子替换，避免半截文件被当成成品。"""
    tmp = dst + ".tmp"
    with open(src, "rb") as fin, open(tmp, "wb") as fout:
        while True:
            buf = fin.read(1 << 20)
            if not buf:
                break
            fout.write(buf)
    os.replace(tmp, dst)


def _extract_tar_xz(src: str, data_dir: str, log) -> list:
    written = []
    with tarfile.open(src, "r:xz") as tar:
        for member in tar.getmembers():
            if not member.isfile():
                continue
            name = member.name.replace("\\", "/")
            if name.startswith("/") or ".." in name.split("/"):
                raise IntegrityError(f"压缩包内路径非法：{member.name}")
            target = os.path.join(data_dir, *name.split("/"))
            os.makedirs(os.path.dirname(target), exist_ok=True)
            tmp = target + ".tmp"
            src_file = tar.extractfile(member)
            if src_file is None:
                continue
            with src_file, open(tmp, "wb") as out:
                while True:
                    buf = src_file.read(1 << 20)
                    if not buf:
                        break
                    out.write(buf)
            os.replace(tmp, target)
            written.append(target)
            log(f"  解出 {name}")
    return written


def ensure_manifest(manifest_path: str, data_dir: str) -> str | None:
    """把清单复制进数据目录：分库运行时靠它按需下载 book-*.db。

    缓存已就绪时也要执行——老版本在这里提前 return，导致缓存里没有 sources.json，
    之后书库缺一本就只能报「缺少且没有 sources.json，无法自动下载」。
    """
    target = os.path.join(data_dir, "sources.json")
    try:
        shutil.copyfile(manifest_path, target)
        return target
    except OSError:
        return None


def _extract_xz(src: str, target: str, log) -> list:
    tmp = target + ".tmp"
    with lzma.open(src, "rb") as fin, open(tmp, "wb") as out:
        while True:
            buf = fin.read(1 << 20)
            if not buf:
                break
            out.write(buf)
    os.replace(tmp, target)
    log(f"  解出 {os.path.basename(target)}")
    return [target]


def finalize_asset(asset: str, part_path: str, data_dir: str, log) -> list:
    """把已下载的资产解压/落盘到数据目录；.xz 解完删除压缩体。"""
    try:
        if asset.endswith(".tar.xz"):
            written = _extract_tar_xz(part_path, data_dir, log)
        elif asset.endswith(".xz"):
            written = _extract_xz(part_path, os.path.join(data_dir, asset_target(asset)), log)
        else:
            target = os.path.join(data_dir, asset_target(asset))
            os.replace(part_path, target)
            written = [target]
            log(f"  落盘 {os.path.basename(target)}")
    except (lzma.LZMAError, tarfile.TarError, EOFError) as exc:
        raise IntegrityError(f"{asset} 解压失败：{type(exc).__name__}: {exc}") from None
    if not written:
        raise IntegrityError(f"{asset} 解出 0 个文件")
    if os.path.exists(part_path) and asset.endswith((".xz",)):
        os.remove(part_path)
    return written


def fetch_asset(name: str, spec: dict, manifest: dict, data_dir: str, *,
                forced_id=None, log=print) -> dict:
    """下载并落地一个资产：跨源最多 MAX_ATTEMPTS 次，成功返回结果字典。"""
    if not spec.get("sha256"):
        raise ManifestError(
            f"sources.json 中 {name} 缺少 sha256，拒绝下载未校验的数据。\n"
            "  发布流水线应先算出 sha256 并写入 sources.json；或改用 --from PATH 手动放置。"
        )
    mirrors = manifest["mirrors"]
    if forced_id:
        mirrors = [m for m in mirrors if m["id"] == forced_id]
        if not mirrors:
            raise ManifestError(f"没有 id 为 {forced_id} 的镜像")
    else:
        probes = race_mirrors(mirrors, manifest["build_id"], name)
        chosen = pick_mirror(probes)
        if chosen is not None:
            mirrors = [m for m in mirrors if m["id"] == chosen["id"]] + [
                m for m in mirrors if m["id"] != chosen["id"]
            ]
            log(f"  选用源 {chosen['id']}（{_human_bytes(chosen['throughput'])}/s）")
        else:
            log("  ⚠ 竞速没有可用源，按清单顺序重试")

    part_path = os.path.join(data_dir, name + ".part")
    tried = []
    last_error = None
    for attempt in range(1, MAX_ATTEMPTS + 1):
        mirror = mirrors[(attempt - 1) % len(mirrors)]
        mspec = (mirror.get("assets") or {}).get(name, spec)
        url = build_url(mirror["base"], manifest["build_id"], name)
        tried.append(url)
        log(f"  下载 {url}")
        try:
            _resume_download(url, part_path, mspec.get("size") or 0, log)
            actual = sha256_file(part_path)
            if actual != mspec["sha256"]:
                if os.path.exists(part_path):
                    os.remove(part_path)
                raise IntegrityError(f"sha256 不符（期望 {mspec['sha256']}，实际 {actual}）")
            if mspec.get("chunks"):
                _verify_chunks(part_path, mspec["chunks"])
            written = finalize_asset(name, part_path, data_dir, log)
            return {"asset": name, "status": "downloaded", "mirror": mirror["id"],
                    "url": url, "sha256": actual, "files": written}
        except (FetchError, IntegrityError) as exc:
            last_error = f"{mirror['id']}: {exc}"
            log(f"  ✗ {last_error}（第 {attempt}/{MAX_ATTEMPTS} 次）")
    tried = list(dict.fromkeys(tried))
    raise FetchError(
        "下载失败，已试过的地址：\n  " + "\n  ".join(tried)
        + f"\n  最后错误：{last_error}"
        + "\n  可用 --from PATH 手动放置数据文件。"
    )


def install_from(path: str, manifest: dict, data_dir: str, log=print) -> dict:
    """离线兜底：把本地文件拷进缓存目录。接受压缩资产或成品库。"""
    name = os.path.basename(path)
    spec = manifest["assets"].get(name)
    if spec is not None:
        sha = sha256_file(path)
        if sha != spec["sha256"]:
            raise IntegrityError(f"{name} 的 sha256 不符（期望 {spec['sha256']}，实际 {sha}）")
        staged = os.path.join(data_dir, name)
        _copy_file(path, staged)
        written = finalize_asset(name, staged, data_dir, log)
        return {"asset": name, "status": "from-file", "sha256": sha, "files": written}

    targets = [asset_target(a) for a in manifest["assets"]]
    if name not in targets:
        raise ManifestError(
            f"{path} 既不是清单里的资产（{', '.join(manifest['assets'])}），"
            f"也不是它们落地后的文件名（{', '.join(targets)}）"
        )
    target = os.path.join(data_dir, name)
    _copy_file(path, target)
    log(f"  ⚠ 手动放置的数据未经 sha256 校验：{target}")
    return {"asset": name, "status": "from-file-unverified", "sha256": None, "files": [target]}


# ---------------------------------------------------------------- 入口


def _parse_args(argv):
    import argparse

    ap = argparse.ArgumentParser(
        prog="bootstrap",
        description="二十四史与资治通鉴数据引导：下载并解压检索库到本地缓存",
    )
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="只探测源状态，不下载")
    mode.add_argument("--from", dest="from_path", metavar="PATH", help="手动放置数据文件")
    ap.add_argument("--mirror", metavar="ID", help="只用指定源，跳过竞速")
    ap.add_argument("--all", action="store_true", help="下载清单里的全部资产（默认只下 catalog）")
    ap.add_argument("--asset", action="append", default=[], metavar="NAME",
                    help="额外预取某个资产（可重复，如 book-24.db.xz）")
    ap.add_argument("--json", action="store_true", help="输出 JSON（日志走 stderr）")
    return ap.parse_args(argv)


def _print_probes(probes, out=print) -> None:
    out(f"{'源':<10}{'状态':<8}{'首字节':>10}{'吞吐':>14}  说明")
    for probe in probes:
        status = str(probe.get("status") or "ERR")
        latency = f"{probe['latency_ms']:.0f} ms" if probe.get("latency_ms") else "-"
        speed = _human_bytes(probe["throughput"]) + "/s" if probe.get("throughput") else "-"
        note = probe.get("error") or probe["url"]
        out(f"{probe['id']:<10}{status:<8}{latency:>10}{speed:>14}  {note}")


def run(argv=None) -> int:
    args = _parse_args(argv)
    log_stream = sys.stderr if args.json else sys.stdout

    def log(message: str = "") -> None:
        print(message, file=log_stream, flush=True)

    try:
        manifest, manifest_path = load_manifest()
    except (ManifestError, OSError) as exc:
        print(f"✗ {exc}", file=sys.stderr)
        return EXIT_MANIFEST

    build_id = manifest["build_id"]
    data_dir = cache_data_dir(build_id)
    asset, spec = primary_asset(manifest)
    db_path = os.path.join(data_dir, asset_target(asset))
    payload = {
        "build_id": build_id, "sources": manifest_path, "data_dir": data_dir,
        "db": db_path, "asset": asset, "probes": [], "assets": [],
    }

    if args.check:
        log(f"清单 {manifest_path}（build {build_id}，主资产 {asset}）")
        mirrors = manifest["mirrors"]
        if args.mirror:
            mirrors = [m for m in mirrors if m["id"] == args.mirror]
            if not mirrors:
                print(f"✗ 没有 id 为 {args.mirror} 的镜像", file=sys.stderr)
                return EXIT_MANIFEST
        probes = race_mirrors(mirrors, build_id, asset)
        payload["probes"] = probes
        _print_probes(probes, out=log)
        chosen = pick_mirror(probes)
        payload["mirror"] = chosen["id"] if chosen else None
        if chosen:
            log(f"推荐源：{chosen['id']}（{_human_bytes(chosen['throughput'])}/s）")
            code = EXIT_OK
        else:
            log(f"没有可用源：全部失败或低于 {_human_bytes(MIN_THROUGHPUT)}/s")
            code = EXIT_NETWORK
        if args.json:
            payload["ok"] = code == EXIT_OK
            print(json.dumps(payload, ensure_ascii=False, indent=2))
        return code

    os.makedirs(data_dir, exist_ok=True)
    payload["manifest"] = ensure_manifest(manifest_path, data_dir)

    if args.from_path:
        try:
            payload["assets"].append(install_from(args.from_path, manifest, data_dir, log=log))
        except (ManifestError, IntegrityError, OSError) as exc:
            print(f"✗ {exc}", file=sys.stderr)
            return EXIT_MANIFEST
    else:
        if os.path.exists(db_path):
            log(f"数据已就绪：{db_path}")
            payload["cached"] = True
            if args.json:
                payload["ok"] = True
                print(json.dumps(payload, ensure_ascii=False, indent=2))
            return EXIT_OK
        log(f"数据目录：{data_dir}")
        if args.all:
            wanted = list(manifest["assets"])
        else:
            wanted = [asset] + [a if a.endswith(".xz") else a + ".xz" for a in args.asset]
            wanted = [a for a in dict.fromkeys(wanted) if a in manifest["assets"]]
        try:
            for name in wanted:
                spec_item = manifest["assets"][name]
                if os.path.exists(os.path.join(data_dir, asset_target(name))):
                    log(f"  已存在，跳过 {name}")
                    continue
                payload["assets"].append(
                    fetch_asset(name, spec_item, manifest, data_dir,
                                forced_id=args.mirror, log=log)
                )
        except (ManifestError, FetchError, IntegrityError, OSError) as exc:
            print(f"✗ {exc}", file=sys.stderr)
            return EXIT_MANIFEST if isinstance(exc, (ManifestError, IntegrityError)) else EXIT_NETWORK

    payload["ok"] = True
    payload["db"] = db_path
    if os.path.exists(db_path):
        payload["db_bytes"] = os.path.getsize(db_path)
        log(f"完成：{db_path}（{_human_bytes(payload['db_bytes'])}）")
    else:
        log(f"完成：{data_dir}")
    log(f"检索时若找不到库，加参数 --db \"{db_path}\"")
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    return EXIT_OK


def main(argv=None) -> int:
    return run(argv)


if __name__ == "__main__":
    raise SystemExit(main())
