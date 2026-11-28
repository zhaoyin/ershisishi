---
name: "ershisishi"
display_name: "二十四史与资治通鉴"
display_name_en: "Twenty-Four Histories & Zizhi Tongjian"
description: "中国史书全文检索库（二十四史＋新元史＋清史稿＋资治通鉴，27 部 4408 卷）。搜索词：史书、历史、中国历史、古代史、正史、二十四史、二十六史、资治通鉴、史记、汉书、明史、清史稿、原文、文言文、历史人物、历史故事、猜皇帝、史实核查。查原文、定位卷次、核验引文；查不到就说查不到，不凭记忆编造。"
description_zh: "中国史书与历史检索库：二十四史、新元史、清史稿与《资治通鉴》文白对照全文，27 部 4408 卷。适合查中国历史、古代史、正史原文：人物字号、生卒籍贯、仕历事迹、事件始末、典章制度、原文出处、卷目定位、年表表卷、同名异代；也能讲历史故事、猜皇帝、核验史实。只给库里有出处的答案，查不到就说查不到。"
description_en: "Full-text search library of Chinese history and official historiography — the Twenty-Four Histories, New Yuan History, Draft History of Qing and Zizhi Tongjian, 27 works in 4,408 juan. Use it for Chinese history and classical Chinese sources — courtesy names, biographies, events, institutions, chapter locations, chronological tables, quotation verification; also tells history stories and identifies emperors. Answers only from cited passages; says the record is absent when it is absent."
version: "1.2.0"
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

二十六史（二十四史＋《新元史》＋《清史稿》）与《资治通鉴》的本地检索库，共 27 部 4408 卷，带原文、译文、人物字号、案件、表卷索引。数据不随本包分发（平台限 3 MB）：首用只下载 **catalog 目录库（约 3.7 MB）**，问哪本书再按需下载该书的正文库（单本约 0.5–5 MB）。

## 何时触发

- 中国正史 / 编年史的事实性提问：字号谥号、生卒籍贯、仕历事迹、事件始末、典章制度、原文出处、卷次定位。
- 需要引用原文，或核对「某书某卷到底有没有这句话」。
- 表卷、世系、宰辅年表、职官表、功臣表查询；同名异代朝名辨析（刘宋 / 赵宋）。
- 玩法请求：「讲个历史故事」「猜皇帝」「这是谁」。
- 不触发：问技能用法、纯文件操作、与正史无关的闲聊。

## 首次使用：先下载数据

```bash
python3 scripts/bootstrap.py                 # 首用：只下 catalog（约 3.7 MB）
```

- 下载并解压目录库到本地缓存，打印数据目录与 `--db`；正文库在检索时按需自动下载。
- 想一次备齐：`python3 scripts/bootstrap.py --all`；预取单本：`--asset book-24.db.xz`。
- 缓存位置：macOS / Linux 为 `~/.workbuddy/cache/ershisishi/<build_id>/`，Windows 为 `%USERPROFILE%\.workbuddy\cache\ershisishi\<build_id>\`；可用环境变量 `HANQING_CACHE_DIR` 指定目录。
- 幂等：缓存里已有 `wenku.db` 就直接返回，不重复下载。
- 只看源状态、不下载：`python3 scripts/bootstrap.py --check`。
- 下载失败：按提示换源 `--mirror gitee`，或手动放置 `python3 scripts/bootstrap.py --from ~/wenku.db.xz`。
- 换新版本：删除缓存里的 `<build_id>` 目录后重跑。

## 三条主命令

### 1. search：检索原文

```bash
python3 scripts/wenku.py ask "李自成的生平"      # 自然语言：认人 + 证据块
python3 scripts/wenku.py search "胡惟庸"
```

命中结果逐条给出证据块，格式固定为 `[E1] 《书名·卷次·篇名》 相对路径:起-止 [原文]`，下一行缩进照录原文。引用时只用块里的原文，不改写、不转述、不补全。

### 2. locate：定位卷次与人物

```bash
python3 scripts/wenku.py locate "苏轼"
```

给出人物字号、本传所在卷次与出现卷目；按卷号查找时同样用它。卷号必须来自命令输出，不许自己编。

### 3. verify：核验引文

```bash
python3 scripts/wenku.py verify 回答.txt
```

把答复里所有 `《书名·卷次》` 与文言引文送回库里逐条比对。查无此文、书名错配（《宋书》与《宋史》这类）、把译文当原文引，都会判 FAIL；FAIL 必须改，改完再跑，返工至多 3 轮。

三条命令支持的参数以 `python3 scripts/wenku.py <命令> --help` 为准；脚本报找不到库时，补上 bootstrap 打印的 `--db <路径>`。

## 数据边界

- **只收 27 部**：二十四史＋《新元史》＋《清史稿》＋《资治通鉴》。《续资治通鉴》《明通鉴》《纲鉴易知录》《通鉴纪事本末》等未收录，问到就明说未收录，不得用记忆代答。
- **1840 年前**：以 1840 年前的中国正史为主；《清史稿》顺带记到 1912 年，且是官方口径（如把太平天国写作「粤匪」），不是中立史料。中国近现代史、世界史在全库零命中。
- **《资治通鉴》只载前 403–959**，不含赵宋、辽、金、元、明、清；其「宋纪」是刘宋（卷 119–134）。问赵宋却引通鉴内容即错答。
- **表卷三级**：有表体（可引条目）、仅文字（只有卷题或极短文字）、占位（原文即「（表略）」）。命中占位卷必须答「无表体」，不得拿别卷内容充数。
- **OCR 非原文**：表卷另有 OCR 机读辅助稿，可检索、可指路，但有识别误差，**不得当作点校本原文引用**。
- **同名异代先定政权**：宋＝刘宋（《宋书》）或赵宋（《宋史》），汉、唐、周、魏、齐、梁、晋同理；首次出现加限定语。

## 查不到就说查不到

- 索引未命中不等于正史无载：换一种写法再查至多 1 次，仍无就答「正史无此记载 / 本库未收录」。
- 禁止「大概 / 应该 / 我记得」式补全，禁止杜撰卷号、篇名、引文。
- 脚本跑不起来或数据未就绪时，只答「我查不到原文库，无法确定」并说明原因、请用户重跑 bootstrap，不凭记忆作答。
