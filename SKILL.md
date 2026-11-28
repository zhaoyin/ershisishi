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
python3 tools/wenku.py search 张居正 --limit 5               # 一次一个检索词；--limit 默认 8、一次上限 400
python3 tools/wenku.py search 元嘉 --book 宋书 --kind 原文
python3 tools/wenku.py search 苏轼 --json                    # 机读

# 定位人物：本传、字号、出现卷、同名异人
python3 tools/wenku.py locate 苏轼
python3 tools/wenku.py locate 李密                          # 晋·李密 vs 隋·李密

# 案件出处
python3 tools/wenku.py case 胡惟庸案

# 表卷可用性
python3 tools/wenku.py table 清史稿 卷一百七十七

# 讲史抽签（签号唯一凭证）
python3 tools/wenku.py story draw --seed 7
python3 tools/wenku.py story draw --person 苏辙
python3 tools/wenku.py story show '#A1B2C3'                  # 取窗口正文（--context N 多读前后各 N 行）
python3 tools/wenku.py story next "18旧五代史/现代文/101_卷一百一（汉书）·隐帝纪上_现代汉语.md" 58
python3 tools/wenku.py story check 答案.txt

# 引文核验（交付闸）
python3 tools/wenku.py verify 答案.txt

# 体检
python3 tools/wenku.py audit --corpus corpus     # 字节级重建 + 逐行覆盖 + 结构计数
python3 tools/wenku.py stat
```

## 证据块怎么读

```
[E1] 《明史·卷三百九·列传第一百九十七·流贼》 24明史文白/现代文/309_卷三百九_流贼_文白.md:19-19 [原文]
     李自成，米脂人，世居怀远堡李继迁寨。……
```

- `[原文]` 可逐字照引；`[译文]` 引时注明；`[待核]` 不可当原文。
- 排序：列传 → 本纪 → 编年 → 志／表；人物检索时本传（`locate` 的 primary）应优先。
- 无结果时命令输出「判定：无据」，据此作答，不换第三个同义词硬试。

## 定位人物

`locate` 返回：字、号、本传（书·卷·路径）、出现卷（最多 10）、同名异人列表、帝王（庙号／年号）。
`02`／`03` 未立目（无字、无专传）的人物，命令会提示「改用 search 全文检索」——这不是「查无此人」。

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
- 表卷 OCR 机读稿是机器识别稿（错率 5–15%），只能作线索，不得声称读过原件。

## 环境与维护

- 依赖：Python ≥3.9（仅标准库）、SQLite ≥3.40（FTS5）。`zhconv` 可选，装了繁简互通更全。
- 重建：`python3 tools/wenku.py build --corpus corpus`；建库约 1 分钟、体积约 433 MB。
- 零丢失：`audit` 对 4408 个源文件做**字节级重建 + sha256 全等**，并核对卷数／段数／字数；不过不出库。
- 上游更新：替换 `corpus/` 后重建并重跑 `audit`；`meta.corpus_manifest` 记录语料指纹。
- 许可证：AGPL-3.0（衍生同样 AGPL）；点校本文字版权归原出版方，仅个人研究使用。
