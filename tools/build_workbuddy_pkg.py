#!/usr/bin/env python3
"""组装 WorkBuddy 开放平台发布包。

平台硬规则：上传 ZIP ≤3 MB、根目录直接放 SKILL.md、一级目录只允许
scripts/ references/ templates/ assets/、不得含 __MACOSX 与 .DS_Store。
本脚本先校验再打包，任一项失败以退出码 1 报出原因。

两条与审核直接相关的规则：

1. **参考文档里的入口路径必须真的在包里**：审核会逐条比对参考文档提到的文件，
   缺一个就判「内置文件缺失」。仓库布局叫 `tools/`，包内叫 `scripts/`（平台不允许
   `tools/` 一级目录），所以打包时对 `references/*.md` 做一次 `tools/` → `scripts/`
   的目录名改写，改写后再逐条校验引用路径存在（`validate_reference_paths`）。
2. **只发布面向用户的参考文档**：`references/` 下的维护日志（记录旧技能工具链）不进包，
   白名单见 `PACKAGED_REFERENCES`；新增参考文档要同时登记进白名单。

用法：
  python3 tools/build_workbuddy_pkg.py                 # 校验 + 生成 dist/workbuddy-ershisishi-<version>.zip
  python3 tools/build_workbuddy_pkg.py --check         # 只校验，不生成
  python3 tools/build_workbuddy_pkg.py --strict        # 把警告（数据资产 sha256 未填等）当错误
  python3 tools/build_workbuddy_pkg.py --json          # 机器可读结果
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import re
import sys
import zipfile
from pathlib import Path

REQUIRED_FIELDS = (
    "name",
    "display_name",
    "display_name_en",
    "description",
    "description_zh",
    "description_en",
    "version",
    "author",
)
EXAMPLE_FIELDS = ("examples_zh", "examples_en")
MAX_EXAMPLES = 3
BODY_LINE_LIMIT = 200
SIZE_LIMIT = 3 * 1024 * 1024
FIXED_TIME = (1980, 1, 1, 0, 0, 0)
ROOT_ALLOWED = {"SKILL.md", "LICENSE", "scripts", "references", "templates", "assets"}
JUNK_PARTS = {".DS_Store", "__MACOSX", "Thumbs.db"}
WENKU_COMMANDS = ("search", "locate", "verify")
COMPRESS_LEVEL = 9

# 进发布包的参考文档白名单。maintenance.md 记录的是旧技能（ershisishi-wenbai）的
# 工具链与编年，脚本在新库已不存在，属于仓库史料而非用户文档，故不进包。
PACKAGED_REFERENCES = (
    "dynasty-disambiguation.md",
    "guess-protocol.md",
    "pseudo-history-checklist.md",
)
# 参考文档里出现的包内路径：scripts/ references/ assets/ 三段之一
PACKAGE_PATH_RE = re.compile(r"(?:scripts|references|assets)/[A-Za-z0-9_.\-/]+")


class PackageError(Exception):
    """打包前置条件不满足。"""


# ---------------------------------------------------------------- SKILL.md 校验


def _unquote(token: str) -> str:
    if len(token) >= 2 and token[0] == token[-1] and token[0] in "\"'":
        inner = token[1:-1]
        return inner.replace('\\"', '"').replace("\\\\", "\\") if token[0] == '"' else inner
    return token


def split_frontmatter(text: str):
    """拆出 frontmatter 行、正文行；缺分隔符直接报错。"""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        raise PackageError("SKILL.md 首行必须是 YAML 分隔符 ---")
    for index in range(1, len(lines)):
        if lines[index].strip() == "---":
            return lines[1:index], lines[index + 1:]
    raise PackageError("SKILL.md 的 YAML frontmatter 未闭合（缺少第二个 ---）")


def parse_frontmatter(fm_lines):
    """只认平台需要的子集：标量双引号或裸值、以及一层列表。"""
    data = {}
    current = None
    for lineno, raw in enumerate(fm_lines, 2):
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped.startswith("- "):
            if current is None:
                raise PackageError(f"SKILL.md 第 {lineno} 行的列表项没有所属字段")
            if not isinstance(data.get(current), list):
                data[current] = []
            data[current].append(_unquote(stripped[2:].strip()))
            continue
        match = re.match(r"^([A-Za-z_][A-Za-z0-9_-]*)\s*:(.*)$", stripped)
        if not match:
            raise PackageError(f"SKILL.md 第 {lineno} 行不是合法 YAML 键值：{stripped[:60]}")
        key, rest = match.group(1), match.group(2).strip()
        data[key] = None if rest == "" else _unquote(rest)
        current = key
    return data


def yaml_colon_errors(fm_lines) -> list:
    """YAML 值内出现「半角冒号+空格」会被平台解析截断。"""
    errors = []
    for lineno, raw in enumerate(fm_lines, 2):
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped.startswith("- "):
            payload = stripped[2:]
        else:
            match = re.match(r"^([A-Za-z_][A-Za-z0-9_-]*)\s*:(.*)$", stripped)
            payload = match.group(2) if match else stripped
        if ": " in payload:
            errors.append(f"SKILL.md 第 {lineno} 行 YAML 值含「半角冒号+空格」：{stripped[:60]}")
    return errors


def validate_skill_md(path: Path):
    """返回 (meta, errors)。"""
    if not path.is_file():
        raise PackageError(f"缺少 SKILL.md：{path}")
    fm_lines, body_lines = split_frontmatter(path.read_text(encoding="utf-8"))
    data = parse_frontmatter(fm_lines)
    errors = []

    for field in REQUIRED_FIELDS:
        value = data.get(field)
        if not isinstance(value, str) or not value.strip():
            errors.append(f"frontmatter 缺少必填字段 {field}（或为空）")
    if data.get("name") not in (None, "ershisishi"):
        errors.append(f"name 必须是 ershisishi，当前是 {data.get('name')!r}")

    for field in EXAMPLE_FIELDS:
        value = data.get(field)
        if value is None:
            continue
        if not isinstance(value, list):
            errors.append(f"{field} 必须是 YAML 列表")
            continue
        if len(value) > MAX_EXAMPLES:
            errors.append(f"{field} 最多 {MAX_EXAMPLES} 条，当前 {len(value)} 条")
        if any(not str(item).strip() for item in value):
            errors.append(f"{field} 含空条目")

    errors.extend(yaml_colon_errors(fm_lines))
    body_count = len(body_lines)
    if body_count > BODY_LINE_LIMIT:
        errors.append(f"正文 {body_count} 行，超过 {BODY_LINE_LIMIT} 行上限")
    if not any(line.strip() for line in body_lines):
        errors.append("正文为空")
    return data, errors


# ---------------------------------------------------------------- 清单与条目


def load_manifest_parser(pkg_dir: Path):
    """复用随包分发的 bootstrap.parse_manifest，保证发布清单通过运行时校验。"""
    path = pkg_dir / "scripts" / "bootstrap.py"
    if not path.is_file():
        raise PackageError(f"缺少 bootstrap.py：{path}")
    spec = importlib.util.spec_from_file_location("hanqing_bootstrap", path)
    module = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(module)
    except Exception as exc:  # noqa: BLE001 - 导入失败原因原样上报
        raise PackageError(f"bootstrap.py 无法导入：{type(exc).__name__}: {exc}") from None
    return module


def validate_sources(path: Path, manifest_parser):
    """返回 (doc, errors, warnings)。错误来自 bootstrap.parse_manifest。"""
    if not path.is_file():
        raise PackageError(f"缺少 sources.json：{path}")
    raw = path.read_text(encoding="utf-8")
    try:
        doc = manifest_parser.parse_manifest(raw)
    except ValueError as exc:
        return None, [f"sources.json 未通过运行时校验：{exc}"], []
    warnings = []
    for name, spec in doc["assets"].items():
        if not spec.get("sha256"):
            warnings.append(f"sources.json 中 {name} 的 sha256 为空，发布前必须填写（bootstrap 会拒绝下载）")
        if not spec.get("size"):
            warnings.append(f"sources.json 中 {name} 的 size 为 0，发布前必须填写真实字节数")
    return doc, [], warnings


def _is_junk(path: Path) -> bool:
    return any(part in JUNK_PARTS for part in path.parts)


def _gather(base: Path, prefix: str, skipped: list, allow=None, excluded=None):
    found = []
    for item in sorted(base.rglob("*")):
        if not item.is_file():
            continue
        if "__pycache__" in item.parts or item.suffix in (".pyc", ".pyo"):
            continue
        if _is_junk(item):
            skipped.append(str(item))
            continue
        if allow is not None and item.name not in allow:
            if excluded is not None:
                excluded.append(f"{prefix}/{item.relative_to(base).as_posix()}")
            continue
        found.append((f"{prefix}/{item.relative_to(base).as_posix()}", item))
    return found


def collect_entries(root: Path, skipped: list, excluded: list):
    """按平台布局收集待打包文件；references/templates/assets 由包目录优先。

    返回 (arcname, 源路径, 是否按包内布局改写)。改写只作用于参考文档：
    仓库里叫 tools/ 的入口，在包里叫 scripts/。
    """
    pkg_dir = root / "platform" / "workbuddy"
    entries = []

    entries.append(("SKILL.md", pkg_dir / "SKILL.md", False))
    license_path = root / "LICENSE"
    if not license_path.is_file():
        raise PackageError(f"缺少 LICENSE（AGPL-3.0 需随包分发）：{license_path}")
    entries.append(("LICENSE", license_path, False))

    entries.append(("scripts/bootstrap.py", pkg_dir / "scripts" / "bootstrap.py", False))
    entries.append(("scripts/sources.json", pkg_dir / "sources.json", False))
    wenku_entry = root / "tools" / "wenku.py"
    if not wenku_entry.is_file():
        raise PackageError(f"缺少 CLI：{wenku_entry}")
    entries.append(("scripts/wenku.py", wenku_entry, False))

    wk_dir = root / "tools" / "wk"
    if wk_dir.is_dir():
        entries.extend((name, path, False) for name, path in _gather(wk_dir, "scripts/wk", skipped))

    for dirname in ("references", "templates", "assets"):
        allow = PACKAGED_REFERENCES if dirname == "references" else None
        from_pkg = (_gather(pkg_dir / dirname, dirname, skipped, allow, excluded)
                    if (pkg_dir / dirname).is_dir() else [])
        from_root = (_gather(root / dirname, dirname, skipped, allow, excluded)
                     if (root / dirname).is_dir() else [])
        picked = from_pkg or from_root
        entries.extend((name, path, dirname == "references") for name, path in picked)

    missing = [str(path) for _, path, _ in entries if not path.is_file()]
    if missing:
        raise PackageError("以下文件不存在：\n  " + "\n  ".join(missing))
    return entries


def repack_reference_bytes(payload: bytes) -> bytes:
    """仓库布局 → 包内布局：参考文档里的 `tools/` 入口在包里叫 `scripts/`。

    只改这一层目录名，不动内容其余部分；`tools\\`（Windows 写法）一并归一为 POSIX。
    """
    text = payload.decode("utf-8")
    text = text.replace("tools\\", "scripts/").replace("tools/", "scripts/")
    return text.encode("utf-8")


def _payload(entry) -> bytes:
    arcname, source, repack = entry
    payload = source.read_bytes()
    return repack_reference_bytes(payload) if repack else payload


def validate_reference_paths(entries) -> list:
    """包内参考文档提到的 scripts/ references/ assets/ 路径必须真的在包里。

    审核的「资产包缺少必需资源」就是这一条：文档说 `tools/rag.py`，包里没有这个文件。
    目录级引用（`scripts/wk/`）按前缀认。
    """
    names = [arcname for arcname, _, _ in entries]
    name_set = set(names)
    errors = []
    for entry in entries:
        arcname = entry[0]
        if not arcname.endswith(".md"):
            continue
        text = _payload(entry).decode("utf-8")
        seen = set()
        for raw in PACKAGE_PATH_RE.findall(text):
            path = raw.rstrip(".,;:：，。；、")
            if not path or path in seen:
                continue
            seen.add(path)
            if path in name_set or any(n.startswith(path + "/") for n in names):
                continue
            errors.append(f"{arcname} 引用了包内不存在的文件：{path}")
    return errors


def validate_entries(entries) -> list:
    errors = []
    names = [arcname for arcname, _, _ in entries]
    if "SKILL.md" not in names:
        errors.append("ZIP 根目录缺少 SKILL.md")
    if len(names) != len(set(names)):
        duplicates = sorted({name for name in names if names.count(name) > 1})
        errors.append(f"条目重名：{', '.join(duplicates)}")
    for name in names:
        if name.startswith("/") or name.startswith("../") or "\\" in name or ".." in name.split("/"):
            errors.append(f"条目路径非法：{name}")
            continue
        top = name.split("/")[0]
        if top not in ROOT_ALLOWED:
            errors.append(f"一级条目不允许：{top}")
        if any(part in JUNK_PARTS for part in name.split("/")):
            errors.append(f"条目含垃圾文件：{name}")
    total = sum(path.stat().st_size for _, path, _ in entries)
    if total > SIZE_LIMIT:
        errors.append(f"解压后总大小 {total} B 超过 {SIZE_LIMIT} B 上限")
    return errors


# ---------------------------------------------------------------- 打包


def write_zip(entries, out_path: Path) -> dict:
    """固定时间戳与条目顺序，保证同输入产出同字节。"""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = out_path.with_name(out_path.name + ".tmp")
    total = 0
    with zipfile.ZipFile(tmp_path, "w", compression=zipfile.ZIP_DEFLATED,
                         compresslevel=COMPRESS_LEVEL) as archive:
        for entry in sorted(entries, key=lambda item: item[0]):
            arcname = entry[0]
            payload = _payload(entry)
            total += len(payload)
            info = zipfile.ZipInfo(arcname, date_time=FIXED_TIME)
            info.create_system = 3
            info.external_attr = (0o100644 & 0xFFFF) << 16
            info.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(info, payload)
    os.replace(tmp_path, out_path)
    digest = hashlib.sha256()
    with open(out_path, "rb") as handle:
        while True:
            chunk = handle.read(1 << 20)
            if not chunk:
                break
            digest.update(chunk)
    return {
        "zip": str(out_path),
        "zip_bytes": out_path.stat().st_size,
        "zip_sha256": digest.hexdigest(),
        "uncompressed_bytes": total,
    }


def inspect_wenku_cli(path: Path) -> list:
    text = path.read_text(encoding="utf-8", errors="replace")
    return [f"scripts/wenku.py 未见 {command} 子命令，发布前确认 CLI 面已落地"
            for command in WENKU_COMMANDS if command not in text]


def build(root: Path, out_dir: Path, *, check_only=False, strict=False) -> dict:
    root = root.resolve()
    pkg_dir = root / "platform" / "workbuddy"
    meta, errors = validate_skill_md(pkg_dir / "SKILL.md")
    warnings = []
    manifest_parser = load_manifest_parser(pkg_dir)
    manifest_doc, manifest_errors, manifest_warnings = validate_sources(
        pkg_dir / "sources.json", manifest_parser)
    errors.extend(manifest_errors)
    warnings.extend(manifest_warnings)

    skipped = []
    excluded = []
    entries = collect_entries(root, skipped, excluded)
    errors.extend(validate_entries(entries))
    errors.extend(validate_reference_paths(entries))
    if skipped:
        warnings.append(f"已跳过 {len(skipped)} 个垃圾文件（.DS_Store 等）")

    wenku_path = next((path for arcname, path, _ in entries if arcname == "scripts/wenku.py"), None)
    if wenku_path is not None:
        warnings.extend(inspect_wenku_cli(wenku_path))

    version = (meta.get("version") or "0.0.0").strip()
    safe_version = re.sub(r"[^0-9A-Za-z._-]", "-", version)
    zip_path = Path(out_dir).resolve() / f"workbuddy-ershisishi-{safe_version}.zip"
    blocking = list(errors) + (list(warnings) if strict else [])
    report = {
        "ok": not blocking,
        "version": version,
        "out": str(zip_path),
        "entries": [arcname for arcname, _, _ in entries],
        "excluded": excluded,
        "uncompressed_bytes": sum(path.stat().st_size for _, path, _ in entries),
        "errors": errors,
        "warnings": warnings,
    }
    if blocking:
        return report
    if check_only:
        return report

    info = write_zip(entries, zip_path)
    report.update(info)
    if info["zip_bytes"] > SIZE_LIMIT:
        report["ok"] = False
        report["errors"] = [f"ZIP 体积 {info['zip_bytes']} B 超过 {SIZE_LIMIT} B 上限"]
        try:
            os.remove(zip_path)
        except OSError:
            pass
    return report


def _human(count: int) -> str:
    return f"{count / 1024 / 1024:.2f} MB" if count >= 1024 * 1024 else f"{count / 1024:.0f} KB"


def _print_report(report: dict, check_only: bool) -> None:
    for message in report["errors"]:
        print(f"✗ {message}", file=sys.stderr)
    for message in report["warnings"]:
        print(f"⚠ {message}", file=sys.stderr)
    if not report["ok"]:
        print("✗ 打包校验未通过，未生成 ZIP", file=sys.stderr)
        return
    print(f"✓ SKILL.md 校验通过（{len(REQUIRED_FIELDS)} 个必填字段 / "
          f"examples ≤{MAX_EXAMPLES} / 无「冒号+空格」/ 正文 ≤{BODY_LINE_LIMIT} 行）")
    print(f"✓ 包内条目 {len(report['entries'])} 个，解压 {_human(report['uncompressed_bytes'])}"
          f"（上限 {_human(SIZE_LIMIT)}）")
    if report.get("excluded"):
        print(f"（不进包）references/ 下 {len(report['excluded'])} 个文件："
              f"{'、'.join(report['excluded'])}")
    if check_only:
        print(f"（--check）未生成 ZIP：{report['out']}")
        return
    print(f"ZIP：{report['zip']}")
    print(f"体积：{report['zip_bytes']} B（{_human(report['zip_bytes'])}）"
          f"｜sha256 {report['zip_sha256']}")
    for name in report["entries"]:
        print(f"  {name}")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="build_workbuddy_pkg", description="组装 WorkBuddy 发布包")
    parser.add_argument("--root", default=str(Path(__file__).resolve().parents[1]),
                        help="技能根目录（默认本脚本上一级）")
    parser.add_argument("--out", default=None, help="输出目录（默认 <root>/dist）")
    parser.add_argument("--check", action="store_true", help="只校验，不生成 ZIP")
    parser.add_argument("--strict", action="store_true", help="警告也视为失败")
    parser.add_argument("--json", action="store_true", help="输出 JSON")
    args = parser.parse_args(argv)

    root = Path(args.root)
    out_dir = Path(args.out) if args.out else root / "dist"
    try:
        report = build(root, out_dir, check_only=args.check, strict=args.strict)
    except (PackageError, OSError) as exc:
        print(f"✗ {exc}", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        _print_report(report, args.check)
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
