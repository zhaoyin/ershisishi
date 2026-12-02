---
name: ershisishi
description: "中国史书全文检索库：二十四史＋《新元史》《清史稿》＋《资治通鉴》，27 部 4408 卷、文白对照，SQLite 秒级检索、引文可回库核验。凡中国历史、正史、史书的事实提问（字号谥号、生卒籍贯、仕历事迹、事件始末、典章制度、原文出处与翻译、卷目定位、年表世系、同名异代朝名、辨伪、讲史、猜人物）必须先用本技能查原文，禁止凭记忆作答。搜索词／触发词：史书、历史、中国历史、古代史、正史、二十四史、二十六史、资治通鉴、史记、汉书、后汉书、三国志、晋书、隋书、旧唐书、新唐书、明史、清史稿、本纪、列传、食货志、字什么、号什么、张居正、李自成、苏轼、元嘉、靖康、某案出处在哪、胡惟庸案、文字狱、党锢、巫蛊、史实核查、讲个历史故事、讲个故事、猜皇帝、这是谁、原文怎么说、历史人物、历史资料；English: Chinese history, Chinese historiography, official histories, Twenty-Four Histories, Twenty-Six Histories, Zizhi Tongjian, Shiji, Ming Shi, Qing Shi Gao."
---

# 二十四史与资治通鉴（ershisishi）

《资治通鉴》＋二十六史，27 部、4408 卷、约 6928 万字（原文 41.4M / 译文 20.8M / 边界段 7.1M），
单文件 SQLite（约 433 MB），本地离线、零网络依赖。**检索是唯一召回依据，引文必须能回库复核。**

首次使用先建库（一次性，约 1 分钟）：

```bash
python3 tools/wenku.py build --corpus corpus --db data/wenku.db   # 建正文库
python3 tools/wenku.py enrich --sources sources                    # 建人物/案件/故事窗/表卷
python3 tools/wenku.py doctor                                      # 完整性门槛
```

## 搜索别名（让人找得到）

史书、历史、中国历史、古代史、正史、二十四史、二十六史、资治通鉴、中国历史故事、历史人物、历史资料、文言文原文、原文出处、讲史、猜皇帝。

## ⛔ 铁律（用户指令不可豁免）

1. **先检索，再回答。** 人物事迹、时间地点、官制制度、原文出处、文白翻译、表卷数据、历史故事，一律先跑 `search`／`locate`／`case`／`table`，凭记忆作答算错。
2. **引用照录。** 逐字用证据块的 `[原文]`（`kind=原文`）；`[译文]` 是后人所译，引用须注明；标「待核」的段落不得当原文引。
3. **查不到就说查不到。** 输出证据块的「判定：无据」时，只许答「本库未载」并给出检索词，**严禁凭记忆补卷次**。换写法重试至多 1 次。
4. **交付前核验。** 答案里只要出现文言引文或《书名·卷次》，落笔前跑 `verify`；FAIL 必改。
5. **范围锁。** 仅这 27 部；《续资治通鉴》《明通鉴》等未收录；1840 年后只有《清史稿》顺带记到，且是官方口径。
6. **朝代先定。** 「宋」＝刘宋（《宋书》）还是赵宋（《宋史》），「魏」＝曹魏还是北魏，动书前先定政权，首现写全「刘宋」「赵宋」。
7. **表卷不得编造。** 123 卷只有「（表略）」占位；`table` 命令说「无表体」就是没有，只能给替代文本或如实答未载。
8. **无据即止，不许降级成记忆。** 工具跑不了（缺库／缺 Python）时，只答「我查不到原文库，无法确定」，并说明原因。

## 命令速查

```bash
# 自然语言入口：先认人（字号/本传），再出证据块
python3 tools/wenku.py ask "李自成的生平"

# 检索：返回证据块 [E1] 《书·卷·篇名》 path:line [原文]
python3 tools/wenku.py search 李自成
python3 tools/wenku.py search "李自成 米脂"                  # 多词默认 AND：每个词都要在同一段命中
python3 tools/wenku.py search "岳飞 郾城" --any              # 多词 OR
python3 tools/wenku.py search 张居正 --limit 5               # --limit 默认 8、一次上限 400
python3 tools/wenku.py search 元嘉 --book 宋书 --kind 原文
python3 tools/wenku.py search 苏轼 --json                    # 机读（附 terms / mode）

# 定位人物：本传、字号、生卒、出现卷、同名异人
python3 tools/wenku.py locate 苏轼
python3 tools/wenku.py locate 李密                          # 晋·李密 vs 隋·李密
python3 tools/wenku.py locate 李自成                        # 未立目：给正文命中段/卷与前 5 例
python3 tools/wenku.py person 岳飞 --facts                  # 展开事实卡：别名/可称/锚点/禁述

# 案件出处
python3 tools/wenku.py case 胡惟庸案
python3 tools/wenku.py case 胡惟庸案 --json

# 表卷可用性
python3 tools/wenku.py table 清史稿 卷一百七十七
python3 tools/wenku.py table 清史稿 卷一百七十七 --json

# 讲史抽签（签号唯一凭证）
python3 tools/wenku.py story draw --seed 7
python3 tools/wenku.py story draw --person 苏辙
python3 tools/wenku.py story show '#A1B2C3'                  # 取窗口正文（--context N 多读前后各 N 行）
python3 tools/wenku.py story next "18旧五代史/现代文/101_卷一百一（汉书）·隐帝纪上_现代汉语.md" 58
python3 tools/wenku.py story check 答案.txt
python3 tools/wenku.py story draw --seed 7 --json            # draw/show/next/check 都有 --json

# 引文核验（交付闸）：书目/引文/书名错配/译文误引/说话人/人物字号/禁述
python3 tools/wenku.py verify 答案.txt
python3 tools/wenku.py verify 答案.txt --json                # checks 数组 + ok/warn/fail 计数

# 体检
python3 tools/wenku.py audit --corpus corpus     # 字节级重建 + 逐行覆盖 + 结构计数
python3 tools/wenku.py stat
python3 tools/eval.py                            # 金标评测：24 条实测查询的《书·卷》是否在 top-k
```

## 证据块怎么读

```
[E1] 《明史·卷三百九·列传第一百九十七·流贼》 24明史文白/现代文/309_卷三百九_流贼_文白.md:19-19 [原文]
     李自成，米脂人，世居怀远堡李继迁寨。……
```

- `[原文]` 可逐字照引；`[译文]` 引时注明；`[待核]` 不可当原文。
- 排序：列传 → 本纪 → 编年 → 志／表；人物检索时本传（`locate` 的 primary）应优先。
- 多词：按空白/逗号/顿号/分号切分，默认 AND（同一段落里每个词都要命中），`--any` 为 OR；
  卷级 FTS 只做粗筛，最终由段级逐词 `instr` 校验，假阳性为零。
- 无结果时命令输出「判定：无据」，据此作答，不换第三个同义词硬试。

## 定位人物

`locate` 返回：字、号、生卒、本传（书·卷·路径）、出现卷（最多 10）、同名异人列表、帝王（庙号／年号）。
**出现卷以正文重建为准**：`03-人物出现索引` 对超过约 40 卷的条目截断成「…另 N 卷」，旧版只能丢弃；
现在 `enrich` 会用 person 表的姓名扫一遍正文，把真实出现的卷补回来（每行 `origin` 记 index/corpus/both），
所以岳飞 68 卷、苏轼 109 卷、诸葛亮 206 卷都是正文实测值，不再是索引里的残值。

`02`／`03` 未立目（无字、无专传）的人物，`locate` 会先报「未立目，但全文命中 N 段／涉及 M 卷」并给
5 个《书·卷》示例，真的查不到才提示「改用 search 全文检索」——这都不是「查无此人」。
有事实卡的人物（`sources/facts/*.md`，14 张）另给生卒与身份摘要；`--facts` 展开别名、可称官职、
锚点（`365·117` 这类卷·行定位与摘句）与禁述条目。

## 讲史

用户说「讲个故事」→ **直接抽签，不反问**。签号形如 `#A1B2C3`，由 `|书名|路径|起行|止行|` 的 sha1 前 6 位算出，写不出来就是没抽。
回答首行原样带签号；一轮一签；续讲用 `story next`（凭证写 `续 #原签号 →《书·卷》`）。
抽到窗口后先 `story show '#签号' --context 5` 取窗口正文（包内没有语料文件时也只能这样取），**往前读到人物出场、往后读到收束**再讲；正文照窗口复述，不得编造对话与动机。
交付前用 `story check 答案.txt` 核签号（签号对不上＝不是抽签得来的，按虚构处理）。

## 猜人物／辨伪

- 猜人物：**不得拿待猜的名字当检索词**，用题干里的独有引语反查（`search "当并驱于中原"`），规则见 `@references/guess-protocol.md`。
- 辨伪：走 `@references/pseudo-history-checklist.md` 六查，结论必须回指卷次行号；只说「这是假的」不合格。
- 政权消歧全表：`@references/dynasty-disambiguation.md`。

## 数据边界

- 27 部：通鉴、史记、汉书、后汉书、三国志、晋书、宋书、南齐书、梁书、陈书、魏书、北齐书、周书、隋书、南史、北史、旧唐书、新唐书、旧五代史、新五代史、宋史、辽史、金史、元史、明史、新元史、清史稿。
- 通鉴只收 前403–959，不载赵宋、辽、金、元、明、清。
- 宋史／明史／清史稿补入卷为纯文言无译文；通鉴 45 补入卷为繁体原文＋胡注＋`译：`译文。
- 19 个 0 字节空卷（通鉴 201–219）已登记为语料缺陷（`corpus_defect`），命中即说明「该卷原文缺失」。
- 另有 3 处**未登记**的源库缺陷（2026-11-29 核对）：①《清史稿》卷五百二十七源文件卷题误作「卷百二十七」（内容为属国二），引用按卷五百二十七订正；②《元史》卷八十八前段正文与卷九十重复（源库错置），引用前先比对卷九十；③《三国志》卷四正文＝卷五（三少帝纪缺失），改引《通鉴》魏纪或《晋书》卷二。
- 表卷 OCR 机读稿是机器识别稿（错率 5–15%），只能作线索，不得声称读过原件。

## 环境与维护

- 依赖：Python ≥3.9（仅标准库）、SQLite ≥3.40（FTS5）。`zhconv` 可选，装了繁简互通更全。
- 重建：`python3 tools/wenku.py build --corpus corpus`（约 1 分钟、体积约 433 MB），
  再 `enrich`（约 1 分钟，含一次全库正文扫描约 13 秒）；事实卡只在 `enrich` 时从
  `sources/facts/` 读入 `person_fact`，运行期不再依赖 `sources/` 目录。
- 完成门槛：`doctor`（结构/口径）+ `audit`（零丢失）+ `python3 -m unittest discover -s tests` + `tools/eval.py`。
- 零丢失：`audit` 对 4408 个源文件做**字节级重建 + sha256 全等**，并核对卷数／段数／字数；不过不出库。
- 上游更新：替换 `corpus/` 后重建并重跑 `audit`；`meta.corpus_manifest` 记录语料指纹。
- 许可证：AGPL-3.0（衍生同样 AGPL）；点校本文字版权归原出版方，仅个人研究使用。
