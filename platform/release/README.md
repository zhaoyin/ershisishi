# 分库发布说明

## 为什么分库

单库 433 MB：WorkBuddy 首用要下 117 MB（xz），国内网络下体验偏重。
分库后首用只下 **catalog.db.xz（约 3.7 MB）**，问哪本书就下哪本（单本 xz 约 0.5–4.7 MB），
索引、人物、案件、故事窗、表卷全在 catalog 里，不用等正文。

## 产物结构

```
dist/release/
├── data/                    # 分库原始文件
│   ├── catalog.db           # 书/卷元数据 + 人物/案件/故事窗/表卷 + book_fts 路由索引
│   └── book-<id>.db         # 27 本正文库（book/volume/passage/heading/vol_fts）
├── assets/                  # 发布用压缩资产
│   ├── catalog.db.xz
│   └── book-<id>.db.xz
├── sources.json             # bootstrap 清单（size/sha256/镜像占位符）
├── manifest.json            # 纯资产清单
└── release-notes.md
```

运行时（`wk/library.py`）：`catalog.db` 同目录找 `book-<id>.db`；缺失且允许自动下载时，
按同目录 `sources.json` 下载 `book-<id>.db.xz`、校验 sha256、解压到同目录。

## 本地一键发布

```bash
cd .dsh/skills/ershisishi
python3 tools/release.py --db data/wenku.db --out dist/release --build-id 1.1.0
# 产出 assets/ 与 sources.json；检查 release-notes.md 的资产表
python3 tools/release.py --print-upload          # 打印 gh / gitee / coscmd 上传命令
```

发布前把 `sources.json` 的占位符换成真实值：

- `{owner}/{repo}`：GitHub / Gitee 仓库
- `{bucket}.cos.{region}`：腾讯 COS 桶与地域
- `{build}`：Release tag（与 `build_id` 一致，如 `1.1.0`）

## CI（GitHub Actions）

模板：`platform/release/github-workflows-release.yml`，复制到仓库 `.github/workflows/release.yml`。
推 `v*` 标签即触发：拉语料 → 构建单库 → enrich → doctor/audit → 分库 → xz → 校验 sha256 →
把 `dist/release/sources.json` 拷进 `platform/workbuddy/` 并构建包 → `tools/release_check.py`
核对「资产 ↔ 发布清单 ↔ 包内清单 ↔ zip」四件套。
**CI 只验证，不写 Release**：发布由维护者把同一套 `assets/`、`sources.json`、zip 同时上传到
GitHub 与 Gitee，并在两端下载核对 sha256。这样两端字节完全一致，`bootstrap` 不会因源不同而
校验失败；CI 也不再可能用另一套构建覆盖人工上传的资产。CI 安装 `zhconv==1.4.3`，与本地构建口径一致。
若仓库只放技能目录，改 `env.SKILL_DIR` 为实际路径。

## 国内访问策略

| 渠道 | 用途 | 限制 |
|---|---|---|
| GitHub Release | 海外主源 + 开源合规 | 单文件 2 GB，分库资产均 < 50 MB |
| Gitee Release | 国内备用 | 单附件 ≤100 MB；分库资产全部合规 |
| 腾讯 COS / 阿里 OSS | 国内主源（推荐） | 需账号；建议公开读 + CDN |
| jsDelivr | 小文件 CDN | 单文件 ≤20 MB，仅仓库文件，个别书库超过，需跳过或切片 |

`bootstrap.py` 会并发探测各源吞吐选最快；单本下载失败自动换源，失败时提示 `--from` 本地放置。

## 验收

```bash
python3 tools/wenku.py --db dist/release/data/catalog.db search 李自成   # 自动路由到明史并下载/打开
python3 tools/wenku.py --db dist/release/data/catalog.db locate 苏轼
python3 tools/wenku.py --db dist/release/data/catalog.db verify 答案.txt
```


## 一键清单与上传

```bash
python3 tools/publish.py --verify-local
python3 tools/publish.py --owner <owner> --repo ershisishi --tag 1.2.0 --install-manifest
python3 tools/publish.py --owner <owner> --repo ershisishi --tag 1.2.0 --github --gitee --cos
python3 tools/publish.py --owner <owner> --repo ershisishi --tag 1.2.0 --execute --github
```
