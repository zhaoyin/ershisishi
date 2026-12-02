---
name: "ershisishi"
display_name: "二十四史与资治通鉴"
display_name_en: "Twenty-Four Histories & Zizhi Tongjian"
description: "中国史书全文检索库（二十四史＋新元史＋清史稿＋资治通鉴，27 部 4408 卷）。搜索词：史书、历史、中国历史、古代史、正史、二十四史、二十六史、资治通鉴、史记、汉书、明史、清史稿、原文、文言文、历史人物、历史故事、猜皇帝、史实核查。查原文、定位卷次、核验引文；查不到就说查不到，不凭记忆编造。"
description_zh: "中国史书与历史检索库：二十四史、新元史、清史稿与《资治通鉴》文白对照全文，27 部 4408 卷。适合查中国历史、古代史、正史原文：人物字号、生卒籍贯、仕历事迹、事件始末、典章制度、原文出处、卷目定位、年表表卷、同名异代；也能讲历史故事、猜皇帝、核验史实。只给库里有出处的答案，查不到就说查不到。"
description_en: "Full-text search library of Chinese history and official historiography — the Twenty-Four Histories, New Yuan History, Draft History of Qing and Zizhi Tongjian, 27 works in 4,408 juan. Use it for Chinese history and classical Chinese sources — courtesy names, biographies, events, institutions, chapter locations, chronological tables, quotation verification; also tells history stories and identifies emperors. Answers only from cited passages; says the record is absent when it is absent."
version: "1.3.0"
author: "ershisishi maintainers"
examples_zh:
  - "《明史》里胡惟庸案是怎么记载的"
  - "中国历史上第一个皇帝是谁"
  - "讲个历史故事"
examples_en:
  - "What does the Ming Shi record about the Hu Weiyong case"
  - "Who was the first emperor of China"
  - "Tell me a history story"
---

# 二十四史与资治通鉴（ershisishi）

二十六史（二十四史＋《新元史》＋《清史稿》）与《资治通鉴》的本地检索库，共 27 部 4408 卷，带原文、译文、人物字号、案件、表卷索引。数据不随本包分发（平台限 3 MB）：首用只下载 **catalog 目录库（约 3.7 MB）**，问哪本书再按需下载该书的正文库（单本约 0.5–5 MB，全量约 130 MB）。

## 何时触发

- 中国正史 / 编年史的事实性提问：字号谥号、生卒籍贯、仕历事迹、事件始末、典章制度、原文出处、卷次定位。
- 需要引用原文，或核对「某书某卷到底有没有这句话」。
- 表卷、世系、宰辅年表、职官表、功臣表查询；同名异代朝名辨析（刘宋 / 赵宋）。
- 玩法请求：「讲个历史故事」「猜皇帝」「这是谁」；判断一段「历史对话／古人语录」是真是假。
- 不触发：问技能用法、纯文件操作、与正史无关的闲聊。

## 首次使用：先下载数据

```bash
python3 scripts/bootstrap.py                 # 首用：只下 catalog（约 3.7 MB）
```

- 下载并解压目录库到本地缓存，打印数据目录与 `--db`；正文库在检索时按需自动下载。
- **之后不带 `--db` 也能用**：脚本会自动找缓存目录里最新的 `catalog.db`。缓存里有多个数据版本或换了目录时，才需要用 `--db <缓存>/catalog.db` 指定。
- 想一次备齐：`python3 scripts/bootstrap.py --all`；预取单本：`--asset book-25.db.xz`。
- 缓存位置：macOS / Linux 为 `~/.workbuddy/cache/ershisishi/<build_id>/`，Windows 为 `%USERPROFILE%\.workbuddy\cache\ershisishi\<build_id>\`；可用环境变量 `HANQING_CACHE_DIR` 指定目录。
- 幂等：缓存里已有目录库就直接返回，不重复下载。
- 只看源状态、不下载：`python3 scripts/bootstrap.py --check`。
- 下载失败：按提示换源 `--mirror gitee`，或手动放置 `python3 scripts/bootstrap.py --from ~/catalog.db.xz`。
- 换新版本：删除缓存里的 `<build_id>` 目录后重跑。

## 常用命令

### 1. search：检索原文

```bash
python3 scripts/wenku.py ask "安史之乱是怎么回事"  # 自然语言：先认人，认不到人做问句归一
python3 scripts/wenku.py search "胡惟庸"
python3 scripts/wenku.py search "李自成 米脂"                  # 多词默认 AND：同一段里每个词都要命中
python3 scripts/wenku.py search "岳飞 郾城" --any              # 多词 OR
python3 scripts/wenku.py search 元嘉 --book 宋书 --kind 原文
python3 scripts/wenku.py search 苏轼 --json                    # 机读（附 terms / mode）
```

命中结果逐条给出证据块，格式固定为 `[E1] 《书名·卷次·篇名》 相对路径:起-止 [原文]`，下一行缩进照录原文。引用时只用块里的原文，不改写、不转述、不补全；`--excerpt 600` 可一次取更长的同段正文，`--book <书>` 只查指定那一本（缺库会按需下载）。多词按空白／逗号／顿号／分号切分，段级逐词精确校验，假阳性为零；`ask` 认不到人时会把「怎么回事／是什么／生平／介绍一下」这类问句词去掉再按多词检索，仍无结果才退回最长片段重试一次。

### 2. locate：定位卷次与人物

```bash
python3 scripts/wenku.py locate "苏轼"
python3 scripts/wenku.py locate "李自成"        # 未立目：给正文命中段/卷与前 5 个《书·卷》
python3 scripts/wenku.py person 岳飞 --facts    # 展开事实卡：生卒/别名/可称官职/锚点/禁述
```

给出人物字号、生卒（有事实卡时）、本传所在卷次与出现卷目。**出现卷是正文重建口径**（岳飞 68 卷、苏轼 109 卷、诸葛亮 206 卷），不是被截断的索引残值；卷号必须来自命令输出，不许自己编。未立目的人（无字、无专传）会先报「未立目，但全文命中 N 段／涉及 M 卷」并给 5 个《书·卷》示例，真的查不到才提示改用 `search`——**这都不等于查无此人**。

### 3. verify：核验引文

```bash
python3 scripts/wenku.py verify 回答.txt
python3 scripts/wenku.py verify 回答.txt --json   # checks 数组 + ok/warn/fail 计数
```

把答复里所有 `《书名·卷次》` 与文言引文送回库里逐条比对。查无此文、书名错配（《宋书》与《宋史》这类）、把译文当原文引、说话人对不上、触犯人物事实卡的「禁述」条目（如把「尽忠报国」写成「精忠报国」），都会判 FAIL；FAIL 必须改，改完再跑，返工至多 3 轮。

### 4. 其他子命令

`case <案名>` 案件出处（结构化拆条）；`table <书> <卷>` 表卷可用性（有表体／仅文字／占位）；`story` 讲史抽签与取正文（见下节）。`case`／`table`／`verify`／`story`（draw/show/next/check）都支持 `--json`，取签号、路径、行号、核验计数做机读。参数以 `python3 scripts/wenku.py <命令> --help` 为准；`audit`／`stat`／`doctor`／`eval` 是开发者本地的单库版体检命令，发布包里用不到。

## 讲史

1. **抽签**：`python3 scripts/wenku.py story draw`（可加 `--dynasty 刘宋`／`--person 苏轼`／`--seed 7`；「宋」这类歧义朝名会被拒绝并要求二选一）。
2. **取正文**：`python3 scripts/wenku.py story show '#A1B2C3'`（`--context 3` 多读前后各 3 行；签号要加引号，否则 shell 把 `#` 当注释）。包内没有语料文件，**窗口正文只能这样取**，不要凭签号里的路径去猜内容。
3. **续讲**：`story next <路径> <行号>`（路径与行号取 `story show` 输出），凭证写「续 #原签号 →《书·卷》」。
4. **交付**：回答首行原样带签号；`story check 答案.txt` 核签号——无签号或签号对不上，按虚构处理。

## 参考资料（按需读）

| 什么时候读 | 读哪个 |
| --- | --- |
| 用户只说「宋／魏／齐／梁」，要先定是哪个政权 | `references/dynasty-disambiguation.md` |
| 给若干线索让猜人物（「这是谁／哪个皇帝」） | `references/guess-protocol.md` |
| 判断一段「历史对话／古人语录」真假 | `references/pseudo-history-checklist.md` |

## 数据边界

- **只收 27 部**：二十四史＋《新元史》＋《清史稿》＋《资治通鉴》。《续资治通鉴》《明通鉴》《纲鉴易知录》《通鉴纪事本末》等未收录，问到就明说未收录，不得用记忆代答。
- **1840 年前**：以 1840 年前的中国正史为主；《清史稿》顺带记到 1912 年，且是官方口径（如把太平天国写作「粤匪」），不是中立史料。中国近现代史、世界史在全库零命中。
- **《资治通鉴》只载前 403–959**，不含赵宋、辽、金、元、明、清；其「宋纪」是刘宋（卷 119–134）。问赵宋却引通鉴内容即错答。
- **表卷三级**：有表体（可引条目）、仅文字（只有卷题或极短文字）、占位（原文即「（表略）」）。命中占位卷必须答「无表体」，不得拿别卷内容充数。
- **OCR 非原文**：表卷另有 OCR 机读辅助稿，可检索、可指路，但有识别误差，**不得当作点校本原文引用**。
- **已知语料缺陷（命中时要说明）**：《三国志》卷四正文＝卷五（三少帝纪原文缺失，改引《通鉴》魏纪或《晋书》卷二）；《清史稿》卷五百二十七源文件卷题误作「卷百二十七」（内容为属国二，引用按卷五百二十七订正）；《元史》卷八十八前段正文与卷九十重复（源库错置）；《资治通鉴》201–219 共 19 卷为 0 字节空卷。
- **同名异代先定政权**：宋＝刘宋（《宋书》）或赵宋（《宋史》），汉、唐、周、魏、齐、梁、晋同理；首次出现加限定语。

## 查不到就说查不到

- 只有输出「判定：无据」才是库里没有：换一种写法再查至多 1 次，仍无就答「正史无此记载 / 本库未收录」。
- 禁止「大概 / 应该 / 我记得」式补全，禁止杜撰卷号、篇名、引文。
- 输出「数据未就绪：…只下载了 N/27 部…」并返回非零退出码时，这是**工具没读全数据，不是库里没有**：只答「我查不到原文库，无法确定」，说明覆盖不全，请用户 `bootstrap --all`（约 130 MB）或用 `--book <书>` 指定再查。绝不据此答「本库未载」。

## 数据来源与授权

- 正文取自公开整理的电刊／文白对照本；OCR 机读稿是辅助检索材料，有识别误差，只能作线索。
- 点校本（标点、校勘、版式）的文字著作权归原出版方（如中华书局）。本技能只做检索与定位，不替代原作，也不授权把点校本文字用于商业再分发、整本复制或训练语料；商业使用请自行取得授权。
- 代码以 AGPL-3.0 提供（见包内 `LICENSE`），修改后的分发版本同样以 AGPL-3.0 提供。

## 环境

Python ≥3.9（仅标准库）、SQLite ≥3.40（需 FTS5）；`zhconv` 可选，装了繁简互转更全。
