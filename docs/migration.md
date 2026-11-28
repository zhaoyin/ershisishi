# 从 ershisishi-wenbai 迁移到 ershisishi

旧技能 `.dsh/skills/ershisishi-wenbai/` 已在 2026-11-28 新版验收通过后删除；
备份：`backups/ershisishi-wenbai-2026-11-28.tar.gz`（98 MB，sha256 `985b4f2c…`）。
新技能在 `.dsh/skills/ershisishi/`，语料、OCR 机读稿、事实卡与两本抽签台账都已迁入。

## 命令对照

| 旧写法 | 新写法 | 说明 |
|---|---|---|
| `python3 tools/rag.py 张居正` | `python3 tools/wenku.py search 张居正` | 证据块格式不变（`[E1] 《书·卷》 path:line [原文]`） |
| `python3 tools/rag.py 苏轼 --fast` | `python3 tools/wenku.py search 苏轼` | 已无“先扫索引”开销 |
| `python3 tools/rag.py locate 李自成` | `python3 tools/wenku.py locate 李自成`（或 `search`） | 02/03 未立目者会提示改用 search |
| `python3 tools/rag.py verify 答案.txt` | `python3 tools/wenku.py verify 答案.txt` | 新增「译文误引／书名错配／说话人」分条判定 |
| `python3 tools/pick_story.py` | `python3 tools/wenku.py story draw` | 签号算法与台账格式不变 |
| `python3 tools/pick_story.py --next <路径> <行>` | `python3 tools/wenku.py story next <路径> <行>` | 路径用 POSIX（`/`）写法 |
| `python3 tools/factcheck.py 稿.txt --person X` | 暂未迁移（v1.1 计划） | 事实卡仍在旧技能 `tools/facts/` |
| 08 案件索引（文本） | `python3 tools/wenku.py case 胡惟庸案` | 结构化案例表 + 引用拆条 |
| 06 表卷索引（文本） | `python3 tools/wenku.py table 清史稿 卷一百七十七` | 状态四级 + 禁止编造提示 |
| `python3 tools/selftest.py` | `python3 tools/wenku.py audit --corpus corpus` + `python3 tools/bench.py` | 字节级重建 + 性能门槛 |

## 行为差异（有意为之）

1. **路径**：新库内部一律 POSIX；`_译`／`_en` 重复件只保留一份查询入口（`canonical=1`，共 4,391 卷），
   但 4,408 个源文件全部入库并通过字节级重建校验。
2. **待核段**：`passage.kind=待核` 占 10.3%，是词频判据的边界段；引用时不得当原文，`verify` 会提示。
3. **空卷**：通鉴 201–219 共 19 个 0 字节文件登记在 `corpus_defect`；命中时会说明「该卷原文缺失」。
4. **索引文件检索**：旧技能 `--source index` 能搜 02/03 等索引文本；新库把 8 份索引存进
   `reference_doc` 保留同等能力，但**索引内容不是原文**，不能当引文。

## 老台账

`tools/_draw_log.md`、`tools/story_log.md` 的格式与签号算法未变，可直接复制到新技能
`tools/` 下继续用；`story draw --no-repeat` 会读两本账。

## 回滚

旧技能已删除，回滚靠备份：

```bash
cd /Users/xcoder/Histories
tar xzf backups/ershisishi-wenbai-2026-11-28.tar.gz -C .dsh/skills
# 恢复后旧技能目录 .dsh/skills/ershisishi-wenbai 即可继续用 rag.py
```

新技能本身是「语料 + 构建脚本 + SQLite」，删除 `data/wenku.db` 重跑 `build` 即可重建。
旧技能独有的两份签号对照测试在旧目录不存在时会 skip（157 个测试中 4 个 skip）。
