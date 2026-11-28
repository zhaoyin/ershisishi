"""发布工具测试：清单改写、本地校验、上传命令生成（不联网）。"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import pathlib
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("publish", ROOT / "tools" / "publish.py")
publish = importlib.util.module_from_spec(spec)
spec.loader.exec_module(publish)


def make_release(tmp: pathlib.Path, mutate: bool = False) -> tuple[pathlib.Path, dict]:
    assets = tmp / "assets"
    assets.mkdir()
    data = b"hello-ershisishi"
    (assets / "catalog.db.xz").write_bytes(data)
    doc = {
        "build_id": "1.2.0",
        "assets": {"catalog.db.xz": {
            "size": len(data), "sha256": hashlib.sha256(data).hexdigest()}},
        "mirrors": [
            {"id": "github", "base": "https://github.com/{owner}/{repo}/releases/download/{build}/{asset}"},
            {"id": "cos", "base": "https://{bucket}.cos.{region}.myqcloud.com/{build}/{asset}"},
        ],
    }
    if mutate:
        doc["assets"]["catalog.db.xz"]["sha256"] = "0" * 64
    (tmp / "sources.json").write_text(json.dumps(doc), "utf-8")
    return tmp, doc


class TestPublish(unittest.TestCase):
    def test_apply_mirrors(self):
        _, doc = make_release(pathlib.Path(tempfile.mkdtemp()))
        out = publish.apply_mirrors(doc, "uorder", "ershisishi", "bucket-x", "ap-guangzhou")
        bases = [m["base"] for m in out["mirrors"]]
        self.assertIn("https://github.com/uorder/ershisishi/", bases[0])
        self.assertIn("bucket-x.cos.ap-guangzhou", bases[1])
        # 原始 doc 不应被就地修改
        self.assertIn("{owner}", doc["mirrors"][0]["base"])

    def test_verify_local_ok_and_bad(self):
        tmp, doc = make_release(pathlib.Path(tempfile.mkdtemp()))
        self.assertEqual(publish.verify_local(tmp, doc), [])
        tmp2, doc2 = make_release(pathlib.Path(tempfile.mkdtemp()), mutate=True)
        self.assertTrue(publish.verify_local(tmp2, doc2))

    def test_github_cmd(self):
        tmp, doc = make_release(pathlib.Path(tempfile.mkdtemp()))
        cmd = publish.github_cmd(tmp, doc, "1.2.0")
        self.assertIn('gh release create "1.2.0"', cmd)
        self.assertIn("catalog.db.xz", cmd)

    def test_gitee_cmd(self):
        tmp, doc = make_release(pathlib.Path(tempfile.mkdtemp()))
        cmd = publish.gitee_curl(tmp, doc, "1.2.0", "uorder", "ershisishi")
        self.assertIn("gitee.com/api/v5/repos/uorder/ershisishi/releases", cmd)
        self.assertIn("$GITEE_TOKEN", cmd)


if __name__ == "__main__":
    unittest.main()
