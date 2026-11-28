"""WorkBuddy 发布包与 bootstrap 纯函数的单元测试。

运行：python3 -m unittest tests.test_workbuddy_pkg -v
"""
from __future__ import annotations

import contextlib
import hashlib
import importlib.util
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

SKILL_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SKILL_ROOT / "tools"))

import build_workbuddy_pkg as pkg  # noqa: E402

BOOTSTRAP_PATH = SKILL_ROOT / "platform" / "workbuddy" / "scripts" / "bootstrap.py"


def load_bootstrap():
    spec = importlib.util.spec_from_file_location("hanqing_bootstrap_under_test", BOOTSTRAP_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


bootstrap = load_bootstrap()


# ---------------------------------------------------------------- 固件


def make_skill_md(*, drop=None, examples=3, body_lines=20, description_zh=None):
    description_zh = description_zh or "《资治通鉴》与二十六史检索库。触发词：正史、二十四史、讲个历史故事、猜皇帝"
    fields = [
        ("name", "ershisishi"),
        ("display_name", "二十四史与资治通鉴"),
        ("display_name_en", "Twenty-Four Histories & Zizhi Tongjian"),
        ("description", "二十六史与《资治通鉴》检索库。触发词：正史、二十四史、资治通鉴、讲个历史故事、猜皇帝"),
        ("description_zh", description_zh),
        ("description_en", "Full-text retrieval for the histories. Triggers include official history"),
        ("version", "1.1.0"),
        ("author", "ershisishi maintainers"),
    ]
    lines = ["---"]
    for key, value in fields:
        if key == drop:
            continue
        lines.append(f'{key}: "{value}"')
    for field in ("examples_zh", "examples_en"):
        if examples <= 0:
            continue
        lines.append(f"{field}:")
        for index in range(examples):
            lines.append(f'  - "示例问题 {index + 1}"')
    lines.append("---")
    lines.append("")
    lines.append("# 二十四史与资治通鉴")
    lines.append("")
    lines.extend(f"正文第 {index + 1} 行" for index in range(body_lines))
    return "\n".join(lines) + "\n"


def make_manifest(sha="a" * 64, size=1024):
    return json.dumps(
        {
            "build_id": "2026-11-30.1",
            "assets": {"catalog.db.xz": {"size": size, "sha256": sha}},
            "mirrors": [
                {"id": "github", "base": "https://example.com/{build}/{asset}"},
                {"id": "gitee", "base": "https://mirror.example.com/{build}/{asset}"},
            ],
        },
        ensure_ascii=False,
    )


class TreeCase(unittest.TestCase):
    """每个用例造一棵临时技能树，互不干扰。"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        base = Path(self._tmp.name)
        self.root = base / "skill"
        self.out = base / "dist"
        self.root.mkdir(parents=True)
        (self.root / "LICENSE").write_text("AGPL-3.0\n", encoding="utf-8")
        (self.root / "tools" / "wk").mkdir(parents=True)
        (self.root / "tools" / "wenku.py").write_text(
            '"""stub CLI"""\n\ndef main():\n    return 0\n', encoding="utf-8")
        (self.root / "tools" / "wk" / "__init__.py").write_text(
            '__version__ = "1.1.0"\n', encoding="utf-8")
        self.pkg_dir = self.root / "platform" / "workbuddy"
        (self.pkg_dir / "scripts").mkdir(parents=True)
        shutil.copyfile(BOOTSTRAP_PATH, self.pkg_dir / "scripts" / "bootstrap.py")
        (self.pkg_dir / "SKILL.md").write_text(make_skill_md(), encoding="utf-8")
        (self.pkg_dir / "sources.json").write_text(make_manifest(), encoding="utf-8")

    def run_build(self, *extra):
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            code = pkg.main(["--root", str(self.root), "--out", str(self.out), *extra])
        return code, stdout.getvalue(), stderr.getvalue()

    @property
    def zip_path(self):
        return self.out / "workbuddy-ershisishi-1.1.0.zip"


# ---------------------------------------------------------------- 打包成功路径


class BuildOkTests(TreeCase):
    def test_pack_succeeds_with_root_skill_md(self):
        code, _, err = self.run_build()
        self.assertEqual(code, 0, err)
        self.assertTrue(self.zip_path.is_file())
        with zipfile.ZipFile(self.zip_path) as archive:
            names = archive.namelist()
            self.assertIn("SKILL.md", names)
            self.assertNotIn("platform/SKILL.md", names)
            for expected in ("scripts/bootstrap.py", "scripts/sources.json",
                             "scripts/wenku.py", "scripts/wk/__init__.py", "LICENSE"):
                self.assertIn(expected, names)
            self.assertFalse([n for n in names if ".DS_Store" in n or "__MACOSX" in n])
        self.assertLessEqual(self.zip_path.stat().st_size, 3 * 1024 * 1024)

    def test_entries_sorted_and_timestamps_fixed(self):
        self.assertEqual(self.run_build()[0], 0)
        with zipfile.ZipFile(self.zip_path) as archive:
            infos = archive.infolist()
        self.assertEqual([i.filename for i in infos], sorted(i.filename for i in infos))
        for info in infos:
            self.assertEqual(info.date_time, (1980, 1, 1, 0, 0, 0))

    def test_same_input_same_bytes(self):
        self.assertEqual(self.run_build()[0], 0)
        first = self.zip_path.read_bytes()
        self.assertEqual(self.run_build()[0], 0)
        self.assertEqual(first, self.zip_path.read_bytes())

    def test_check_mode_writes_nothing(self):
        code, out, _ = self.run_build("--check")
        self.assertEqual(code, 0)
        self.assertIn("未生成 ZIP", out)
        self.assertFalse(self.zip_path.exists())

    def test_junk_file_never_enters_archive(self):
        refs = self.pkg_dir / "references"
        refs.mkdir()
        (refs / "guess-protocol.md").write_text("参考\n", encoding="utf-8")
        (refs / ".DS_Store").write_bytes(b"\x00\x01")
        code, _, err = self.run_build()
        self.assertEqual(code, 0, err)
        with zipfile.ZipFile(self.zip_path) as archive:
            names = archive.namelist()
        self.assertIn("references/guess-protocol.md", names)
        self.assertFalse([n for n in names if ".DS_Store" in n])
        self.assertIn("垃圾文件", err)

    def test_reference_tool_path_rewritten_to_scripts(self):
        """仓库里的 tools/ 入口在包内叫 scripts/：文档随布局改写。"""
        refs = self.root / "references"
        refs.mkdir()
        (refs / "guess-protocol.md").write_text(
            "```bash\npython3 tools/wenku.py search 李自成\n```\n", encoding="utf-8")
        code, _, err = self.run_build()
        self.assertEqual(code, 0, err)
        with zipfile.ZipFile(self.zip_path) as archive:
            text = archive.read("references/guess-protocol.md").decode("utf-8")
        self.assertIn("python3 scripts/wenku.py search 李自成", text)
        self.assertNotIn("tools/", text)

    def test_reference_to_unpackaged_file_rejected(self):
        """审核口径：参考文档提到的文件必须在包里，缺一个就判「内置文件缺失」。"""
        refs = self.root / "references"
        refs.mkdir()
        (refs / "guess-protocol.md").write_text(
            "交付前必跑 `python3 tools/check_guess.py 答案.txt`。\n", encoding="utf-8")
        code, _, err = self.run_build()
        self.assertEqual(code, 1, err)
        self.assertIn("包内不存在的文件", err)
        self.assertIn("scripts/check_guess.py", err)
        self.assertFalse(self.zip_path.exists())

    def test_reference_allowlist_excludes_maintenance(self):
        refs = self.root / "references"
        refs.mkdir()
        (refs / "guess-protocol.md").write_text("猜人物规程\n", encoding="utf-8")
        (refs / "maintenance.md").write_text("旧技能维护日志\n", encoding="utf-8")
        code, out, err = self.run_build()
        self.assertEqual(code, 0, err)
        with zipfile.ZipFile(self.zip_path) as archive:
            names = archive.namelist()
        self.assertIn("references/guess-protocol.md", names)
        self.assertNotIn("references/maintenance.md", names)
        self.assertIn("不进包", out)

    def test_pending_assets_pass_but_strict_fails(self):
        (self.pkg_dir / "sources.json").write_text(make_manifest(sha="", size=0), encoding="utf-8")
        code, _, err = self.run_build()
        self.assertEqual(code, 0)
        self.assertIn("sha256", err)
        self.zip_path.unlink()
        code, _, _ = self.run_build("--strict")
        self.assertEqual(code, 1)
        self.assertFalse(self.zip_path.exists())


# ---------------------------------------------------------------- 校验失败路径


class BuildFailureTests(TreeCase):
    def assert_rejected(self, needle):
        code, out, err = self.run_build()
        self.assertEqual(code, 1, out + err)
        self.assertIn(needle, out + err)
        self.assertFalse(self.zip_path.exists())

    def test_missing_required_field_rejected(self):
        (self.pkg_dir / "SKILL.md").write_text(make_skill_md(drop="author"), encoding="utf-8")
        self.assert_rejected("author")

    def test_too_many_examples_rejected(self):
        (self.pkg_dir / "SKILL.md").write_text(make_skill_md(examples=4), encoding="utf-8")
        self.assert_rejected("最多 3 条")

    def test_colon_space_in_yaml_rejected(self):
        (self.pkg_dir / "SKILL.md").write_text(
            make_skill_md(description_zh="检索库: 带半角冒号空格"), encoding="utf-8")
        self.assert_rejected("半角冒号")

    def test_overlong_body_rejected(self):
        (self.pkg_dir / "SKILL.md").write_text(make_skill_md(body_lines=210), encoding="utf-8")
        self.assert_rejected("200")

    def test_missing_license_rejected(self):
        (self.root / "LICENSE").unlink()
        self.assert_rejected("LICENSE")

    def test_bad_manifest_rejected(self):
        (self.pkg_dir / "sources.json").write_text("{not json", encoding="utf-8")
        self.assert_rejected("sources.json")

    def test_size_limit_enforced(self):
        with mock.patch.object(pkg, "SIZE_LIMIT", 100):
            code, out, err = self.run_build()
        self.assertEqual(code, 1, out + err)
        self.assertIn("上限", out + err)


# ---------------------------------------------------------------- 真实技能树


class RealTreeTests(unittest.TestCase):
    def test_real_skill_md_passes_validation(self):
        report = pkg.build(SKILL_ROOT, SKILL_ROOT / "dist", check_only=True)
        self.assertEqual(report["errors"], [])
        self.assertTrue(report["ok"])
        self.assertEqual(report["entries"][0], "SKILL.md")

    def test_real_skill_md_body_within_limit(self):
        text = (SKILL_ROOT / "platform" / "workbuddy" / "SKILL.md").read_text(encoding="utf-8")
        _, body = pkg.split_frontmatter(text)
        self.assertLessEqual(len(body), pkg.BODY_LINE_LIMIT)

    def test_real_package_ships_only_allowlisted_references(self):
        report = pkg.build(SKILL_ROOT, SKILL_ROOT / "dist", check_only=True)
        shipped = {name for name in report["entries"] if name.startswith("references/")}
        expected = {f"references/{name}" for name in pkg.PACKAGED_REFERENCES}
        self.assertEqual(shipped, expected)
        self.assertNotIn("references/maintenance.md", report["entries"])

    def test_real_references_use_package_layout(self):
        """包内参考文档不得残留仓库布局（tools/），否则审核会按缺文件判失败。"""
        skipped, excluded = [], []
        entries = pkg.collect_entries(SKILL_ROOT, skipped, excluded)
        names = {entry[0] for entry in entries}
        for entry in entries:
            if not entry[0].startswith("references/"):
                continue
            text = pkg._payload(entry).decode("utf-8")
            self.assertNotIn("tools/", text, entry[0])
            for path in pkg.PACKAGE_PATH_RE.findall(text):
                path = path.rstrip(".,;:：，。；、")
                self.assertTrue(path in names or any(n.startswith(path + "/") for n in names),
                                f"{entry[0]} 引用了包内不存在的文件：{path}")


# ---------------------------------------------------------------- bootstrap 纯函数


class ManifestTests(unittest.TestCase):
    def test_parse_valid_manifest(self):
        doc = bootstrap.parse_manifest(make_manifest(sha="B" * 64))
        self.assertEqual(doc["build_id"], "2026-11-30.1")
        self.assertEqual(doc["assets"]["catalog.db.xz"]["sha256"], "b" * 64)
        self.assertEqual([m["id"] for m in doc["mirrors"]], ["github", "gitee"])

    def test_parse_accepts_bytes(self):
        doc = bootstrap.parse_manifest(make_manifest().encode("utf-8"))
        self.assertIn("catalog.db.xz", doc["assets"])

    def test_missing_build_id(self):
        payload = json.loads(make_manifest())
        payload.pop("build_id")
        with self.assertRaises(bootstrap.ManifestError):
            bootstrap.parse_manifest(payload)

    def test_path_escaping_build_id_rejected(self):
        payload = json.loads(make_manifest())
        payload["build_id"] = "../2026"
        with self.assertRaises(bootstrap.ManifestError):
            bootstrap.parse_manifest(payload)

    def test_asset_name_with_separator_rejected(self):
        payload = json.loads(make_manifest())
        payload["assets"]["../catalog.db.xz"] = {"size": 1, "sha256": "a" * 64}
        with self.assertRaises(bootstrap.ManifestError):
            bootstrap.parse_manifest(payload)

    def test_short_sha256_rejected(self):
        payload = json.loads(make_manifest())
        payload["assets"]["catalog.db.xz"]["sha256"] = "abc"
        with self.assertRaises(bootstrap.ManifestError):
            bootstrap.parse_manifest(payload)

    def test_mirror_without_asset_placeholder_rejected(self):
        payload = json.loads(make_manifest())
        payload["mirrors"][0]["base"] = "https://example.com/download"
        with self.assertRaises(bootstrap.ManifestError):
            bootstrap.parse_manifest(payload)

    def test_unknown_placeholder_rejected(self):
        payload = json.loads(make_manifest())
        payload["mirrors"][0]["base"] = "https://example.com/{version}/{asset}"
        with self.assertRaises(bootstrap.ManifestError):
            bootstrap.parse_manifest(payload)

    def test_empty_mirrors_rejected(self):
        payload = json.loads(make_manifest())
        payload["mirrors"] = []
        with self.assertRaises(bootstrap.ManifestError):
            bootstrap.parse_manifest(payload)

    def test_chunk_size_mismatch_rejected(self):
        payload = json.loads(make_manifest(size=2048))
        payload["assets"]["catalog.db.xz"]["chunks"] = [
            {"size": 1024, "sha256": "c" * 64},
            {"size": 512, "sha256": "d" * 64},
        ]
        with self.assertRaises(bootstrap.ManifestError):
            bootstrap.parse_manifest(payload)

    def test_chunks_accepted_when_sum_matches(self):
        payload = json.loads(make_manifest(size=1536))
        payload["assets"]["catalog.db.xz"]["chunks"] = [
            {"size": 1024, "sha256": "c" * 64},
            {"size": 512, "sha256": "d" * 64},
        ]
        doc = bootstrap.parse_manifest(payload)
        self.assertEqual(len(doc["assets"]["catalog.db.xz"]["chunks"]), 2)

    def test_build_url_placeholders(self):
        url = bootstrap.build_url("https://example.com/{build}/{asset}", "2026-11-30.1", "catalog.db.xz")
        self.assertEqual(url, "https://example.com/2026-11-30.1/catalog.db.xz")


class CachePathTests(unittest.TestCase):
    def test_default_path_contains_build_id(self):
        path = bootstrap.cache_data_dir("2026-11-30.1", env={})
        self.assertTrue(path.endswith("/.workbuddy/cache/ershisishi/2026-11-30.1"))

    def test_windows_path_uses_userprofile(self):
        path = bootstrap.cache_data_dir(
            "b1", env={"USERPROFILE": r"C:\Users\demo"}, platform_name="nt")
        expected = os.path.join(r"C:\Users\demo", ".workbuddy", "cache", "ershisishi", "b1")
        self.assertEqual(path, expected)

    def test_env_override_wins(self):
        path = bootstrap.cache_data_dir("b1", env={"HANQING_CACHE_DIR": "/data/wenku"})
        self.assertEqual(path, "/data/wenku")

    def test_asset_target(self):
        self.assertEqual(bootstrap.asset_target("catalog.db.xz"), "catalog.db")
        self.assertEqual(bootstrap.asset_target("books.tar.xz"), "books")
        self.assertEqual(bootstrap.asset_target("catalog.db"), "catalog.db")

    def test_primary_asset_prefers_catalog_db(self):
        doc = bootstrap.parse_manifest(json.dumps({
            "build_id": "b1",
            "assets": {
                "books.tar.xz": {"size": 1, "sha256": ""},
                "catalog.db.xz": {"size": 2, "sha256": ""},
            },
            "mirrors": [{"id": "m", "base": "https://example.com/{asset}"}],
        }))
        name, spec = bootstrap.primary_asset(doc)
        self.assertEqual(name, "catalog.db.xz")
        self.assertEqual(spec["size"], 2)


class PickMirrorTests(unittest.TestCase):
    def test_picks_highest_throughput(self):
        probes = [
            {"id": "slow", "ok": True, "bytes": 262144, "throughput": 80 * 1024, "latency_ms": 10},
            {"id": "fast", "ok": True, "bytes": 262144, "throughput": 4 * 1024 * 1024, "latency_ms": 90},
        ]
        self.assertEqual(bootstrap.pick_mirror(probes)["id"], "fast")

    def test_below_threshold_excluded(self):
        probes = [
            {"id": "dead", "ok": False, "bytes": 0, "throughput": 0, "latency_ms": 500},
            {"id": "crawl", "ok": True, "bytes": 262144, "throughput": 10 * 1024, "latency_ms": 20},
            {"id": "usable", "ok": True, "bytes": 262144, "throughput": 60 * 1024, "latency_ms": 300},
        ]
        self.assertEqual(bootstrap.pick_mirror(probes)["id"], "usable")

    def test_all_unusable_returns_none(self):
        probes = [
            {"id": "a", "ok": True, "bytes": 262144, "throughput": 1024, "latency_ms": 5},
            {"id": "b", "ok": False, "bytes": 0, "throughput": 0, "latency_ms": None},
        ]
        self.assertIsNone(bootstrap.pick_mirror(probes))


class BootstrapCliTests(unittest.TestCase):
    def test_unknown_mirror_id_exits_2_without_network(self):
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            code = bootstrap.main(["--check", "--mirror", "__no_such_mirror__"])
        self.assertEqual(code, bootstrap.EXIT_MANIFEST)
        self.assertIn("__no_such_mirror__", stderr.getvalue())


class Sha256FileTests(unittest.TestCase):
    def test_matches_hashlib(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "blob.bin"
            payload = b"ershisishi" * 1000
            path.write_bytes(payload)
            self.assertEqual(bootstrap.sha256_file(str(path)), hashlib.sha256(payload).hexdigest())

    def test_detects_mutation(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "blob.bin"
            path.write_bytes(b"a" * 10)
            before = bootstrap.sha256_file(str(path))
            path.write_bytes(b"a" * 11)
            self.assertNotEqual(before, bootstrap.sha256_file(str(path)))


if __name__ == "__main__":
    unittest.main()
