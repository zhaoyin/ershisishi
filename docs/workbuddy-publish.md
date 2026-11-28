# 二十四史与资治通鉴 WorkBuddy 发布说明

本文是 `ershisishi` 在 WorkBuddy 开放平台上架的唯一操作口径：产物怎么来、怎么传、审核多久、版本怎么递增，以及许可证与文字版权边界。

## 1. 产物与复现

当前构建产物（2026-11-28 22:38 实测；体积随 `tools/` 下模块增减而变，重跑命令即可复现当次字节）：

| 项 | 值 |
| --- | --- |
| ZIP 路径 | `.dsh/skills/ershisishi/dist/workbuddy-ershisishi-1.2.0.zip` |
| ZIP 体积 | 140,218 B（约 137 KB，上限 3 MB） |
| 解压体积 | 334,035 B（约 326 KB） |
| 条目数 | 23（根 `SKILL.md`、`LICENSE`、`scripts/`、`references/`） |
| sha256 | `99af62c020f1704d2c8a726424f785f7caad2f71834c9825e5a369cd213c3631` |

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
references/*.md          # 朝代消歧、辨伪清单、讲史协议等参考
```

`catalog.db` 与按书分库**不进包**：平台限 3 MB，数据由 `bootstrap.py` 首次使用时下载。

## 2. 平台硬规则对照

| 规则 | 本包的做法 |
| --- | --- |
| ZIP ≤3 MB | 实测 137 KB；打包前校验解压体积与 ZIP 体积两道闸，超限退出码 1 |
| 根目录直接放 `SKILL.md` | 条目名就叫 `SKILL.md`，不带目录前缀 |
| 一级目录只允许 `scripts/ references/ templates/ assets/` | 只出现前两个；根上另有 `SKILL.md` 与 `LICENSE` 两个文件 |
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
   python3 tools/build_workbuddy_pkg.py --strict     # 退出码 0 且无 ⚠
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
- 已有 `catalog.db` 时直接返回，不重复下载。
- 单资产跨源最多重试 3 次；仍失败会打印试过的 URL，并提示用 `--from` 手动放置。
- `sources.json` 里 `sha256` 为空时 `bootstrap.py` **拒绝下载**：宁可报错，也不把未校验的数据写进缓存。
- 库文件落在缓存目录，而 `scripts/wenku.py` 默认找包内 `<包>/data/wenku.db`，所以首次使用按 bootstrap 打印的 `--db <缓存>/catalog.db` 传参（`SKILL.md` 已写明这条兜底）。

## 6. 许可证与文字版权

- **代码许可**：本技能沿用上游 **AGPL-3.0**，`LICENSE` 全文随包分发；任何修改后的分发版本同样以 AGPL-3.0 提供，并保留出处与修改说明。
- **数据来源声明**：正文取自公开整理的电刊／文白对照本，OCR 机读稿为辅助检索材料，存在识别误差，仅供参考。
- **点校本文字版权归原出版方**：中华书局等出版机构的点校本（标点、校勘记、版式）文字著作权归原出版方所有。本库只做检索与定位，不替代原作，也不授权第三方把点校本文字用于商业再分发、整本复制或训练语料。发布页与技能简介必须写明这一点；用户引用时按原书出处标注，商业使用需自行取得原出版方授权。
- **史观边界**：《清史稿》等为官方口径（如把太平天国写作「粤匪」），命中不等于中立史料；技能只提供史实支点，不代答评价与因果。

## 7. 发布前检查清单

- [x] `tools/wenku.py` 已有 `search` / `locate` / `verify`（打包时仍会检查这三个词，缺失即告警，`--strict` 阻断）。
- [ ] `sources.json` 的 `size`、`sha256` 填成真实值，`mirrors.base` 换成真实 Release 地址（现在仍是占位地址，`--strict` 会因此失败）。
- [ ] `catalog.db` 已构建（`data/` 目前为空）并压缩为 `catalog.db.xz`，两个镜像都能下载，`--check` 至少一个源可用。
- [ ] 首次使用路径打通：让 `scripts/wenku.py` 默认读取 `~/.workbuddy/cache/ershisishi/<build_id>/catalog.db`（当前需显式 `--db`）。
- [ ] 技能图标、详情页长文案在平台后台补齐（本仓库不存图）。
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
