# 可发现性方案（Discovery Playbook）

目标：让搜「史书 / 历史 / 二十四史 / 资治通鉴 / 明史」的人在海内外都能找到并安装
`ershisishi`（显示名「二十四史与资治通鉴」）。

## 1. 命名与别名

| 位置 | 取值 | 说明 |
|---|---|---|
| 技能 ID（DSH / WorkBuddy `name`） | `ershisishi` | 只允许小写连字符；是「二十四史」的拼音，中文用户可读、英文用户可拼 |
| 中文显示名 | **二十四史与资治通鉴** | 最脍炙人口、搜索量最大的两个书名直接入名 |
| 英文显示名 | **Twenty-Four Histories & Zizhi Tongjian** | 海外搜索词 `Twenty-Four Histories`、`Zizhi Tongjian` 命中 |
| 搜索别名（写进 description/触发词） | 史书、历史、中国历史、古代史、正史、二十四史、二十六史、资治通鉴、史记、汉书、后汉书、三国志、晋书、隋书、旧唐书、新唐书、明史、清史稿、本纪、列传、食货志、文言文原文、历史人物、历史资料、讲历史故事、猜皇帝、史实核查 | 平台检索通常匹配名称+简介；把别名密集写进简介是主要手段 |

英文别名：Chinese history, Chinese historiography, official histories, Twenty-Four Histories,
Twenty-Six Histories, Zizhi Tongjian, Shiji, Hanshu, Ming Shi, Qing Shi Gao, classical Chinese source text.

> 不要用「上下五千年」之类的书名做 ID：那是另一本现代通俗读物，与正史语料不符，会误导检索。

## 2. 平台内可发现性

### WorkBuddy 技能市场

- `name`: `ershisishi`；`display_name`: 二十四史与资治通鉴；`display_name_en`: Twenty-Four Histories & Zizhi Tongjian
- `description`（市场卡片摘要）：中文关键词密集 + 英文关键词同句，已写入 `platform/workbuddy/SKILL.md`
- `description_zh` / `description_en`：详情页长文案，覆盖「史书 / 历史 / 正史 / 原文 / 卷次 / 表卷 / 讲史 / 猜皇帝」
- `examples_zh` / `examples_en`：各 3 条「试试这样用」，必须是高频真实问法（已含《明史》胡惟庸案、苏轼字号、讲个历史故事、第一个皇帝是谁）
- 类目：在开放平台下拉里选「知识 / 教育 / 效率」中最贴近「历史资料检索」的一项（枚举以平台为准，不自定义）
- 图标：`platform/workbuddy/assets/icon.svg`（朱底米字「史 / 二十四史」印章）。开放平台若要求 PNG，用
  `rsvg-convert -w 512 icon.svg -o icon.png` 或浏览器截图，≤500 KB
- 审核通过后，市场卡片默认按「综合」排序；在描述里保留触发词可提高搜索命中，安装量来自真实使用

### 搜索词覆盖自查表

| 用户可能搜的词 | 命中位置 |
|---|---|
| 史书 / 历史 / 中国历史 | display_name 不含，但 description_zh/en、README 关键词块、SKILL 触发词 |
| 二十四史 / 二十六史 | display_name、description、examples、README |
| 资治通鉴 | display_name、description、examples |
| 明史 / 清史稿 / 史记 | description 触发词、examples、README 关键词块 |
| 原文 / 文言文 / 卷次 | description、README、SKILL 命令示例 |
| 讲历史故事 / 猜皇帝 | description、examples、SKILL |
| Chinese history / official histories | display_name_en、description_en、README Keywords、GitHub topics |

## 3. 平台外可发现性

### GitHub / Gitee / AtomGit 仓库（数据与源码托管）

- 仓库名：`ershisishi`（或 `ershisishi-wenku`）
- Description（≤120 字）：
  `中国史书全文检索库：二十四史＋新元史＋清史稿＋资治通鉴，27 部 4408 卷，SQLite 秒级检索，引文可回库核验 | Full-text SQLite library of the Twenty-Four Histories and Zizhi Tongjian`
- Topics：`chinese-history`、`twenty-four-histories`、`zizhi-tongjian`、`chinese-classics`、`sqlite`、`full-text-search`、`agent-skill`、`workbuddy`、`dsh-skill`、`history`、`史书`、`二十四史`
- README 顶部保留「搜索关键词 / Keywords」块（已写入本仓库 README）
- Release 命名带关键词：`v1.1.0-histories`；资产文件 `wenku.db.xz` 旁的说明写清「二十四史 / 资治通鉴 全文库」

### 数据包副渠道（可选，面向国内镜像发现）

- PyPI：`ershisishi-wenku-data`（描述含「二十四史 / 资治通鉴 / 中国历史」），国内走清华 TUNA 镜像即可加速
- 对象存储：腾讯 COS / 阿里 OSS 公开读，路径含关键词；配合 GitHub Release 双源
- `workbuddy-market`（社区市集）：同一 zip 可作为插件发布，覆盖不在官方市集的用户

## 4. 站外内容（由你执行，不伪造）

- 知乎 / 公众号 / 小红书 / B 站：用「二十四史原文怎么查」「AI 讲历史为什么不靠谱」这类问题切入，落地页指向技能安装说明
- GitHub README 与技能详情页互相链接；每条内容都带「史书 / 二十四史 / 资治通鉴」长尾词
- V2EX / 少数派 / 掘金：面向开发者的标题用「把 4408 卷正史装进 SQLite」

## 5. 度量与迭代

- 平台侧：技能卡片的搜索曝光、安装量、使用量（WorkBuddy 市场提供使用量/安装量）
- 仓库侧：GitHub stars / release 下载数 / issues 中的搜索词
- 每月复盘一次：把实际搜索词补进 `description` 与 `README` 关键词块；命中率低的别名删掉，避免关键词堆砌被降权

## 6. 发布前检查

```bash
cd .dsh/skills/ershisishi
python3 tools/build_workbuddy_pkg.py --strict     # 名称/描述/体积/根层 SKILL.md 全检
python3 tools/wenku.py audit --corpus corpus      # 数据完整
python3 tools/wenku.py bench                      # 性能门槛
```
