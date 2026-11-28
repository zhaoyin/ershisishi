# 二十四史与资治通鉴（ershisishi）

> **搜索关键词 / Keywords**：史书、历史、中国历史、古代史、正史、二十四史、二十六史、资治通鉴、史记、汉书、后汉书、三国志、晋书、隋书、旧唐书、新唐书、明史、清史稿、本纪、列传、食货志、文言文原文、历史人物、历史资料、讲历史故事、猜皇帝、史实核查；Chinese history, Chinese historiography, official histories, Twenty-Four Histories, Twenty-Six Histories, Zizhi Tongjian, Shiji, Ming Shi, Qing Shi Gao, SQLite.

《资治通鉴》＋二十六史（二十四史＋新元史＋清史稿）全文检索库：27 部、4,408 卷、约 6,928 万字，601,050 段，
装进**一个 433 MB 的 SQLite 文件**，本地离线、零第三方依赖、引文可回库复核。

## 快速开始

```bash
# 1. 建库（约 1 分钟）
python3 tools/wenku.py build --corpus corpus --db data/wenku.db

# 2. 建结构化索引（人物/案件/故事窗/表卷）
python3 tools/wenku.py enrich --sources sources

# 3. 体检
python3 tools/wenku.py doctor
python3 tools/wenku.py audit --corpus corpus
```

## 常用命令

| 场景 | 命令 |
|---|---|
| 查原文 | `python3 tools/wenku.py search 李自成` |
| 限书／限原文 | `python3 tools/wenku.py search 元嘉 --book 宋书 --kind 原文` |
| 人物定位 | `python3 tools/wenku.py locate 苏轼` |
| 案件出处 | `python3 tools/wenku.py case 胡惟庸案` |
| 表卷可用性 | `python3 tools/wenku.py table 清史稿 卷一百七十七` |
| 讲史抽签 | `python3 tools/wenku.py story draw --seed 7` |
| 取窗口正文 | `python3 tools/wenku.py story show '#A1B2C3' --context 5` |
| 续讲 | `python3 tools/wenku.py story next "18旧五代史/现代文/101_卷一百一（汉书）·隐帝纪上_现代汉语.md" 58` |
| 引文核验 | `python3 tools/wenku.py verify 答案.txt` |
| 零丢失审计 | `python3 tools/wenku.py audit --corpus corpus` |
| 性能门槛 | `python3 tools/bench.py` |

## 设计要点

- **两级检索**：卷级「重叠二元字 + FTS5 contentless」粗筛（实测 0.8 B/字），再在候选卷的段落里
  `instr` 精确匹配。2 字词可原生命中，3+ 字由 bigram AND 后回段校验，假阳性为零。
- **零丢失**：`passage.raw` 保留逐字原文，`audit` 按原结构重建全部 4,408 个文件并与源文件
  **sha256 全等**；逐行覆盖缺口 0。任何解析 bug 都会让 `audit` 失败。
- **可引用性分级**：`passage.kind` 为 原文／译文／待核（实测 59.7% / 30.0% / 10.3%），
  引文核验会把「译文误引」「书名错配（宋书↔宋史）」「说话人错配」逐条 FAIL 掉。
- **签号兼容**：故事窗签号仍是 `sha1(书名|路径|起行|止行)[:6]`，旧 `_draw_log.md`／`story_log.md`
  台账可原样沿用。
- **路径统一**：库内一律 POSIX 相对路径，不再有 Windows 反斜杠解析问题。

## 目录

```
corpus/                 语料（27 部，4,408 个 md，244 MB）
sources/indexes/         旧技能 8 份文本索引（入库 + 检索对照）
sources/meta/            别名/补录/黑名单/案件表
data/wenku.db            构建产物（约 433 MB）
tools/wenku.py           CLI
tools/wk/                核心包（classify/ingest/search/person/story/cases/tables/verify/audit）
tools/bench.py           性能基准
tests/                   unittest（含零丢失审计、检索、核验、人物、案件、WorkBuddy 打包）
references/              政权消歧、猜谜规程、辨伪清单（进发布包）；维护手册为旧技能归档，不进包
platform/workbuddy/      WorkBuddy 开放平台发布包（薄包 + 多源下载器）
```

## 语料边界

- 只收 27 部；《续资治通鉴》《明通鉴》等未收录。
- 通鉴只收 前403–959，不载赵宋、辽、金、元、明、清。
- 宋史／明史／清史稿补入卷为纯文言无译文；通鉴 45 补入卷为繁体原文＋胡注＋`译：`译文。
- 19 个 0 字节空卷（通鉴 201–219）登记在 `corpus_defect`，命中时会明确告知「该卷原文缺失」。
- 表卷 123 卷只有「（表略）」占位，OCR 机读稿是机器识别结果（错率 5–15%），只能作线索。

## 许可

- 本技能代码与衍生数据：AGPL-3.0（沿用上游 skill-The-Twenty-Four-Histories-history）。
- 点校本文字版权归原出版方，本库仅作个人研究检索使用，不提供原文再分发之外的用途。
