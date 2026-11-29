# 二十四史与资治通鉴 WorkBuddy 发布说明

本文是 `ershisishi` 在 WorkBuddy 开放平台上架的唯一操作口径：产物怎么来、怎么传、审核多久、版本怎么递增，以及许可证与文字版权边界。

## 1. 产物与复现

当前构建产物（2026-11-29 00:2x 实测；体积随 `tools/` 下模块增减而变，重跑命令即可复现当次字节）：

| 项 | 值 |
| --- | --- |
| ZIP 路径 | `.dsh/skills/ershisishi/dist/workbuddy-ershisishi-1.2.2.zip` |
| ZIP 体积 | 115,741 B（约 113 KB，上限 3 MB） |
| 解压体积 | 293,186 B（约 286 KB） |
| 条目数 | 25（根 `SKILL.md`、`LICENSE`、`scripts/`、`references/` 3 篇、`assets/`） |
| sha256 | `5d8c961a875819faba33cb6bfff6dcdd0a0af969c88b1b4ebd003258fb88c887` |

> 版本史：`1.2.0`（152,823 B）提交审核后被判「资产包缺少必需资源 2 项」而退回，原因与修复见第 8 节；
> `1.2.1` 是修复版：参考文档由 4 篇减为 3 篇、打包新增引用路径闸门（第 8 节），并按新用户路径修掉 8 处运行期缺陷（第 9 节）。
> `1.2.2` 修发布清单：GitHub 的 `catalog.db.xz` 实际是 3,663,096 B / `72916c9d…`，而包内顶层清单还记着 CI 版（3,657,124 B / `02c92002…`），按上游平台会校验失败；已把清单对齐实际资产（第 10 节）。

复现：

```bash
cd .dsh/skills/ershisishi
python3 tools/build_workbuddy_pkg.py          # 校验 + 生成 ZIP
python3 tools/build_workbuddy_pkg.py --check  # 只校验，不写文件
python3 tools/build_workbuddy_pkg.py --strict # 把「sha256 未填」等警告当失败，发布流水线用这个
python3 -m unittest tests.test_workbuddy_pkg -v
```

打包用 `zipfile` 写入，条目按名字排序、时间戳固定为 `1980-01-01 00:00:00`，同一棵树重复构建字节相同（本文 sha256 即由该命令复现）。手工重打包时必须用 `zip -X -r`，否则会带上 `__MACOSX` 与扩展属性。

包内布局：

```
SKILL.md                 # 必须在 ZIP 根目录
LICENSE                  # AGPL-3.0 全文
scripts/bootstrap.py     # 首次使用下载数据
scripts/sources.json     # 数据清单（build_id、资产、镜像）
scripts/wenku.py         # 三条主命令 search / locate / verify
scripts/wk/*.py          # 检索、入库、分类、审计模块
references/*.md          # 朝代消歧、猜谜规程、辨伪清单（白名单：PACKAGED_REFERENCES）
assets/icon.svg          # 图标
```

`references/maintenance.md`（旧技能工具链的维护编年）**不进包**：它记录的脚本在新库已不存在，属于仓库史料。
参考文档打包时会做一次 `tools/` → `scripts/` 的目录名改写（仓库布局 → 包内布局），改完再逐条校验引用路径存在。

`catalog.db` 与按书分库**不进包**：平台限 3 MB，数据由 `bootstrap.py` 首次使用时下载。

## 2. 平台硬规则对照

| 规则 | 本包的做法 |
| --- | --- |
| ZIP ≤3 MB | 实测 108 KB（1.2.1）；打包前校验解压体积与 ZIP 体积两道闸，超限退出码 1 |
| 根目录直接放 `SKILL.md` | 条目名就叫 `SKILL.md`，不带目录前缀 |
| 一级目录只允许 `scripts/ references/ templates/ assets/` | 只出现 `scripts/`、`references/`、`assets/` 三个；根上另有 `SKILL.md` 与 `LICENSE` 两个文件 |
| 不得含 `__MACOSX`、`.DS_Store` | 收集阶段按名字跳过，写盘后再断言一次 |
| 8 个必填字段 | `name`、`display_name`、`display_name_en`、`description`、`description_zh`、`description_en`、`version`、`author`，缺一个即失败 |
| `examples_zh`／`examples_en` ≤3 条 | 各 3 条 |
| YAML 长值双引号、值内无「半角冒号+空格」 | 长值全部双引号包裹，值内一律用全角冒号；打包前逐行扫描 |

`scripts/sources.json` 在打包时会用包内的 `bootstrap.parse_manifest` 再校验一遍，保证上传的清单就是运行时能接受的清单。

## 3. 上架步骤

1. **创建技能**：登录 WorkBuddy 开放平台，进入「创建技能」，填中文名「二十四史与资治通鉴」、英文名 `Twenty-Four Histories & Zizhi Tongjian`、技能标识 `ershisishi`，简介里放触发词（正史、二十四史、资治通鉴、讲个历史故事、猜皇帝）。
2. **发布数据资产**（首次或数据版本更新时）：
   ```bash
   # 在构建机产出 catalog.db 后
   xz -9 -T0 -c data/catalog.db > catalog.db.xz
   shasum -a 256 catalog.db.xz
   stat -f%z catalog.db.xz      # Linux 用 stat -c%s
   ```
   把 `size` 与 `sha256` 填进 `platform/workbuddy/sources.json`，`build_id` 用日期加序号（如 `2026-11-30.1`），再把 `catalog.db.xz` 上传到 GitHub Release 与 Gitee Release，标签名等于 `build_id`，两个 `mirrors.base` 指向真实下载地址。
3. **自检清单**（全部通过再上传）：
   ```bash
   python3 tools/build_workbuddy_pkg.py --strict     # 退出码 0 且无 ⚠；含「参考文档引用路径必须存在」闸门
   python3 platform/workbuddy/scripts/bootstrap.py --check   # 至少一个源可用
   python3 -m unittest tests.test_workbuddy_pkg -v
   ```
4. **上传 ZIP**：在技能详情页上传 `dist/workbuddy-ershisishi-<version>.zip`，确认平台解析出的根 `SKILL.md`、简介、示例无误。
5. **提交审核**：审核周期约 **7 个工作日**。审核反馈集中在元数据（简介触发词、示例是否与能力一致）与数据合规（来源与许可证）两处，按反馈改完重新提交即可，不必重建技能。
6. **发布后验证**：用平台侧「试用」跑一次 `python3 scripts/bootstrap.py`，确认首发环境能下载、能 `search`，再对外公告。

## 4. 版本与数据版本

- **技能版本**：改 `platform/workbuddy/SKILL.md` 的 `version`（语义化 `1.0.1`、`1.1.0`），重新打包，产物文件名自动带版本。**已上架的版本不可覆盖**，任何内容改动都要递增版本后重新上传。
- **数据版本**：改 `bootstrap.py` 读取的 `build_id`，客户端缓存目录按 `build_id` 分目录，新版本落新目录，旧缓存不会被误用；用户删掉旧目录即可回收空间。
- 版本递增与数据递增互不绑定：只改文档就只升技能版本，只换库就只升 `build_id`。

## 5. 客户端首次使用行为

```bash
python3 scripts/bootstrap.py            # 竞速探测 → Range 续传 → sha256 校验 → 解压（幂等）
python3 scripts/bootstrap.py --check    # 只看源状态，不下载
python3 scripts/bootstrap.py --mirror gitee
python3 scripts/bootstrap.py --from ~/catalog.db.xz   # 离线兜底
python3 scripts/bootstrap.py --json
```

- 缓存目录：macOS / Linux `~/.workbuddy/cache/ershisishi/<build_id>/`，Windows `%USERPROFILE%\.workbuddy\cache\ershisishi\<build_id>\`，`HANQING_CACHE_DIR` 可整体覆盖。
- 已有目录库时直接返回，不重复下载；**缓存已就绪也会把清单复制进数据目录**（分库按需下载要靠它）。
- 单资产跨源最多重试 3 次；仍失败会打印试过的 URL，并提示用 `--from` 手动放置。
- `sources.json` 里 `sha256` 为空时 `bootstrap.py` **拒绝下载**：宁可报错，也不把未校验的数据写进缓存。
- **库定位**：`scripts/wenku.py` 不带 `--db` 时依次找 显式路径 → 包内 `data/wenku.db` → 缓存里最新的 `catalog.db`／`wenku.db`。所以 bootstrap 之后直接 `search` 就能用，`--db` 只在缓存有多份数据或换了目录时需要。

## 6. 许可证与文字版权

- **代码许可**：本技能沿用上游 **AGPL-3.0**，`LICENSE` 全文随包分发；任何修改后的分发版本同样以 AGPL-3.0 提供，并保留出处与修改说明。
- **数据来源声明**：正文取自公开整理的电刊／文白对照本，OCR 机读稿为辅助检索材料，存在识别误差，仅供参考。
- **点校本文字版权归原出版方**：中华书局等出版机构的点校本（标点、校勘记、版式）文字著作权归原出版方所有。本库只做检索与定位，不替代原作，也不授权第三方把点校本文字用于商业再分发、整本复制或训练语料。发布页与技能简介必须写明这一点；用户引用时按原书出处标注，商业使用需自行取得原出版方授权。
- **史观边界**：《清史稿》等为官方口径（如把太平天国写作「粤匪」），命中不等于中立史料；技能只提供史实支点，不代答评价与因果。

## 7. 发布前检查清单

- [x] `tools/wenku.py` 已有 `search` / `locate` / `verify`（打包时仍会检查这三个词，缺失即告警，`--strict` 阻断）。
- [x] `sources.json` 的 `size`、`sha256`、`mirrors.base` 都是真实值（`tools/publish.py --verify-local` PASS；`bootstrap --check` 实测 gitee 602 KB/s、github 超时）。
- [x] `catalog.db` 已构建并切分发行：`dist/release/assets/` 28 个资产（catalog 3.7 MB + 27 本），GitHub/Gitee Release `v1.2.0` 均已上传。
- [x] 首次使用路径打通：`scripts/wenku.py` 不带 `--db` 时自动读缓存里最新的 `catalog.db`；`bootstrap` 在缓存已就绪时也补写 `sources.json`（否则按需下载缺书必失败）。
- [ ] 技能图标、详情页长文案在平台后台补齐（包内 `assets/icon.svg` 只是图标文件）。
- [ ] 审核通过后记录上线版本号与 `build_id`，写回本文件「产物与复现」表格。


## 最终构建（集成冻结后）

- ZIP：`dist/workbuddy-ershisishi-1.2.0.zip`，**151,063 B（148 KB）**，sha256 `3ac40352b2cea3181f187dd996fff0cb8962521ee8431cabbb0e93068c93f9d8`
- 数据资产：`dist/wenku.db.xz`，**117,361,144 B（117 MB，433 MB 库的 xz）**，sha256 `dc87c79bb53ea2ce29ebb6552a3971fe068c0e0044389d6f752f0fc78b59a43a`；`sources.json` 的 size/sha256 已按真实资产填写，`build_workbuddy_pkg.py --strict` 已转绿
- 发布前仍需：① 把 `mirrors.base` 换成真实 Release 地址；② 上传 `dist/wenku.db.xz` 到 GitHub Release（海外）与 Gitee（国内，单附件 ≤100 MB 需切两片或改用对象存储）；③ 在开放平台「创建技能」上传 zip、提交审核（约 7 个工作日）。


## 分库版（v1.2.0）

- 资产：`dist/release/assets/`，28 个（catalog.db.xz 3.7 MB + 27 本 book-*.db.xz，单本 0.5–4.7 MB，合计 129.7 MB）
- 首用：`bootstrap.py` 只下 catalog（3.7 MB）；检索时 `wk/library.py` 按 `book_fts` 路由，缺哪本自动下哪本并校验 sha256
- 一次性备齐：`bootstrap.py --all`；预取单本：`bootstrap.py --asset book-24.db.xz`
- 清单：`dist/release/sources.json`（含 28 个资产的 size/sha256 与 github/gitee/cos 三种镜像模板）


## 一键落地清单与上传（v1.2.0 新增）

```bash
cd .dsh/skills/ershisishi
# 1) 列出本地资产校验（sha256/size 与 sources.json 对齐）
python3 tools/publish.py --verify-local
# 2) 把真实 owner/repo/桶名写进清单（并安装回技能包）
python3 tools/publish.py --owner <GitHub用户> --repo ershisishi --tag 1.2.0 --install-manifest
# 3) 先看命令（默认 dry-run），确认后执行
python3 tools/publish.py --owner <GitHub用户> --repo ershisishi --tag 1.2.0 --github --gitee --cos
python3 tools/publish.py --owner <GitHub用户> --repo ershisishi --tag 1.2.0 --execute --github
#    Gitee 走 GITEE_TOKEN（仓库写权限）；COS 用 coscmd/rclone（脚本只给命令，不代管凭证）
```

## 仓库与 CI（已就绪）

技能目录已初始化为 git 仓库（commit `2672cd5`，`.gitignore` 排除 `corpus/ data/ dist/ backups/ sources/ocr/`）：

```bash
cd .dsh/skills/ershisishi
git remote add origin git@github.com:<你>/ershisishi.git
git push -u origin main
git tag v1.2.0 && git push origin v1.2.0     # 触发 .github/workflows/release.yml
```

CI 会：拉上游语料（`tools/fetch_corpus.py`）→ 构建单库 → enrich → doctor/audit →
分库 + xz（`tools/release.py`）→ 校验 sha256 → 发 GitHub Release。
本地没有语料时可先 `python3 tools/fetch_corpus.py --force`（从上游拉 244 MB，校验 27 部/4408 文件）。


## 真实发布结果（2026-11-28）

- 仓库：https://github.com/zhaoyin/ershisishi （公开，10 个 topics）
- CI：`release-ershisishi` 运行成功，Release **v1.2.0** 共 **29 个资产**（28 个 xz + sources.json）
- 真实验收（`tools/accept_remote.py --base https://github.com/zhaoyin/ershisishi/releases/download/v1.2.0`）：
  catalog 3.7 MB sha256 通过、首问自动下载 2 本书并命中《明史·卷三百九》、二问命中《宋史·卷三百三十八》、
  locate/引文正负样本/抽签确定性全部 PASS；**GitHub 国内下载速度 100–400 KB/s，首问 1–3 分钟**，详见 `docs/performance-cn.md`。
- 包内 `sources.json` 已与 CI 产出的真实清单对齐（`dist/workbuddy-ershisishi-1.2.0.zip` 重新打包，`--strict` 通过）。


## Gitee 镜像与双源清单（2026-11-28 完成）

- Gitee 仓库：https://gitee.com/uorder/ershisishi（公开）
- Gitee Release：v1.2.0，28 个 xz + sources.json（本地构建版本）
- GitHub Release：v1.2.0，28 个 xz + sources.json（CI 构建版本）
- 包内 `sources.json` 用**分源校验**：顶层 assets 对应 GitHub（CI 资产），`mirrors[gitee].assets` 对应 Gitee（本地资产）；
  `bootstrap.py` / `wk/library.py` 按源取对应的 size/sha256 校验，两套资产不会互相误判。
- 实测（Gitee）：首次 bootstrap 6.3 s 自动选 Gitee；首问 5.7 s、二问 6.2 s；`accept_remote` 10/10 PASS。
- 包：`dist/workbuddy-ershisishi-1.2.0.zip`，152,823 B，sha256 `d77bf9e2…`，`--strict` 通过。


## 8. 审核退回（1.2.0）与 1.2.1 的修复

**审核结论**（2026-11-29 00:05）：资产包缺少必需资源 2 项——文件 `tools/rag.py`（`references/dynasty-disambiguation.md` 引用）、
文件 `tools/check_guess.py`（`references/guess-protocol.md` 引用）；评级「内置文件缺失」。

**根因**：`references/` 下的四篇文档是旧技能 `ershisishi-wenbai` 时期写的，命令仍按旧工具链写（`rag.py`／`check_guess.py`／
`pick_story.py`／`selftest.py`／`factcheck.py`、`02/03/06` 文本索引、Windows 绝对路径）。新库（SQLite 版）只有
`scripts/wenku.py` 一条入口，且平台不允许 `tools/` 一级目录 —— 文档指向的文件在包里根本不可能存在。审核按「文档提到的文件必须随包」
逐条比对，于是判缺件。这不是漏打包，而是**文档没随架构迁移**。

**修复**：

1. 三篇参考文档按现役 CLI 重写（`search`／`locate`／`verify`／`case`／`table`／`story`），删掉全部已不存在脚本与文本索引的引用；
   文档里的实测数字（`元嘉` 按书计数、同名文件 89 组／187 个、高欢本传）都用新库重算后写回。
2. `references/maintenance.md` 标注为旧技能归档，**不进包**（打包白名单 `PACKAGED_REFERENCES`）。
3. 打包新增两道闸（`tools/build_workbuddy_pkg.py`）：
   - **布局改写**：`references/*.md` 里的 `tools/` 统一改写为包内 `scripts/`；
   - **引用校验**：改写后逐条比对 `scripts/ references/ assets/` 路径是否真的在包里，缺一个就退出码 1 并打印「引用了包内不存在的文件」。
4. 包内代码的提示语改为按实际位置打印入口（`wk.cli_hint`），包里显示 `python3 scripts/wenku.py …`，仓库里显示 `tools/wenku.py …`。

**验收**（全部实跑）：

```bash
python3 tools/build_workbuddy_pkg.py --strict        # rc=0；25 条目；115,557 B；sha256 4f5c02e8…
python3 -m unittest tests.test_workbuddy_pkg -v      # 43 tests OK（含「缺件即拒」「布局改写」「白名单」三组新用例）
unzip -q dist/workbuddy-ershisishi-1.2.1.zip -d /tmp/wb_audit
grep -rn "tools[/\\]" /tmp/wb_audit | wc -l          # 0
cd /tmp/wb_audit && HANQING_CACHE_DIR=/tmp/nocache python3 scripts/wenku.py search 元嘉   # 提示「先准备数据：python3 scripts/wenku.py bootstrap」
cd /tmp/wb_audit && python3 scripts/wenku.py search 元嘉 --limit 2 --db <仓库>/data/wenku.db   # 命中《宋书·卷二十六》
```

重新提交时版本为 **1.2.1**（已上架版本不可覆盖，内容改动必须递增版本）。


## 9. 运行期审核（第二轮，2026-11-29）

第一轮只修了「文档引用的文件不在包里」。同样的思路往下一层走：把发布包当**新用户**跑一遍
（解包 → 空缓存 → bootstrap → 提问 → 讲史 → 核验），又抓出 8 处「不报错、但结论会错」的问题。

| # | 症状 | 根因 | 处理 |
| --- | --- | --- | --- |
| 1 | bootstrap 之后不带 `--db` 仍报「数据库不存在」，且提示 `build --corpus corpus`（用户根本没有 corpus） | `resolve_db` 只认缓存里的 `wenku.db`，不认实际下载的 `catalog.db`；错误提示写死开发者命令 | 缓存同时搜 `catalog.db`／`wenku.db` 取最新；提示按布局分岔（仓库 build／发布包 bootstrap） |
| 2 | 只下了 1/27 部、或某本书缺库时，检索打印「判定：无据」并 rc=0 | 分库 `search` 把"没读到"当成"没有" | 新增 `DataNotReady`：缺书／覆盖不全时明确报「数据未就绪…无法判定「无据」」并 rc=1；路由没命中先回退搜已下载的书 |
| 3 | 缺书时 `verify` 抛 `sqlite3.OperationalError: no such table: passage` | 分库 verify 回落到只有元数据的 catalog 去查引文 | catalog 只核书目；引文核不了给 WARN（缺书、或答案没写《书名》） |
| 4 | 包内讲史不可用：`story draw` 只给 `path:line`，窗口正文读不到（包内没有 corpus） | 缺「按签号取正文」的能力 | 新增 `story show '#签号' [--context N]`；`draw` 输出直接附取正文命令 |
| 5 | `--no-repeat` 从不生效 | 新 CLI 只读台账、没人写 | `record_draw()` 抽到即按旧格式追加（仓库写旧台账目录，包内写缓存目录；`HANQING_DRAW_LOG` 可覆盖） |
| 6 | 缓存已就绪时第二次 bootstrap 不写 `sources.json`，之后按需下载缺书必失败 | 早退分支在复制清单之前 | `ensure_manifest()` 提前到创建数据目录之后，两条分支都覆盖 |
| 7 | 分库下 `search --book 宋书` 仍按路由挑书，可能去下错的书 | `Library` 没把 `--book` 当硬约束 | `book_id_for()` 解析书代码／书名／目录名，指定后只查那一本 |
| 8 | 包内 `SKILL.md` 不引用 `references/`，没写讲史／数据授权／依赖；`audit/stat/doctor` 被写成通用命令（分库不可用） | 首轮只改文档内容，没补包内入口 | 新增「参考资料」「讲史」「数据来源与授权」「环境」四节；体检命令注明只支持单库版。正文 88 → 116 行（上限 200） |

**已知限制（有意留白，写在这里而不是藏着）**：`catalog.book_fts` 是**紧凑路由**（卷题＋每卷前 400 字＋人名＋案件关键词＋故事窗首句，约 2 MB），
不是全量正文倒排（全量约 38 MB）。未下载的书里的罕见深层词可能路由不到——所以覆盖不全时一律不判「无据」，
提示用户 `bootstrap --all`（约 130 MB）或 `--book <书>` 定向。等 catalog 体积不再是问题时再把 `book_fts` 换成全量，这条限制即可去掉。

验收（全部实跑）：

```bash
python3 tools/build_workbuddy_pkg.py --strict --check   # rc=0；25 条目；115,557 B；sha256 4f5c02e8…
python3 -m unittest discover -s tests                   # 179 tests OK（新增 11 项分库运行时用例）
# 解包 → 只放 catalog + 明史 的缓存
python3 scripts/wenku.py search 李自成                  # 不带 --db，命中《明史·卷三百九》
python3 scripts/wenku.py story draw --book 24明史文白   # 抽签并记账
python3 scripts/wenku.py story show '#E4BC05'           # 取窗口正文（[原文] + [译文]）
python3 scripts/wenku.py search 元嘉 --book 宋书        # 缺书：数据未就绪（rc=1），不再说「无据」
python3 scripts/wenku.py verify 答案.txt                # 缺书：WARN，不 traceback
grep -rn "tools[/\\]" . | wc -l                        # 0
```


## 10. 数据核对（2026-11-29）

按「语料 → 单库 → 分库 → 发布资产 → 包内清单」逐层对数，明细见 `docs/data-audit.md`。

**一层一层的结论**：语料 4408/4408 文件字节全等（`audit` PASS，27 书 4408 卷 601,050 段）；27 个分库逐本卷数/段数与单库一致；Gitee 28/28 资产尺寸与 sha 全对；**GitHub 28/28 存在，但 `catalog.db.xz` 与包内清单不符**——实际资产 3,663,096 B / `72916c9d…`（本地构建，11-28 15:47 覆盖上传），清单顶层还记着 CI 版 3,657,124 B / `02c92002…`。

影响：`bootstrap` 从 GitHub 取 catalog 会因 sha256 校验失败转投 Gitee（还能用，但跨源、海外用户可能卡住）。修复：1.2.2 把清单顶层 `catalog.db.xz` 对齐实际资产（`size` 3,663,096、`sha256` `72916c9d…`），其余 27 本书的 GitHub 资产与清单一致，未动。

**Release 附件同步（2026-11-29）**：GitHub 与 Gitee 的 `v1.2.0` Release 里各自附带的 `sources.json` 已替换为对齐版——GitHub 原先是 CI 清单（catalog 3,657,124 B / `02c92002…`），Gitee 原先是 build_id 1.1.0 的旧清单；现在两端附件都指向 catalog 3,663,096 B / `72916c9d…`、build_id `v1.2.0`（Gitee 旧附件已删除，避免同名两份）。

**源库内容缺陷 4 处**（不是打包遗漏，已在 `SKILL.md`「数据边界」写明）：清史稿卷 527 卷题误作「卷百二十七」；元史卷 88 前段与卷 90 重复；三国志卷四＝卷五（已登记）；通鉴 201–219 空卷（已登记）。前两处要彻底修，需要重建语料/单库/分库并重发 28 个资产（建议作为下一个数据版本 `v1.2.1` 单独做）。
