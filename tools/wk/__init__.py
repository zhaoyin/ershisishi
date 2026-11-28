"""ershisishi 核心包。

模块分工：
- classify : 原文/译文判定 + 保留原始字节的分块解析
- db       : schema、连接、meta
- ingest   : 语料 → volume/passage + 卷级 bigram FTS
- entities : 02/03/07 → person/emperor
- indexes  : 01/04/05/06/08 + 政权/缺陷
- search   : 两级检索与证据块
- person   : 定位／人物档案
- story    : 讲史抽签（签号与旧台账兼容）
- cases    : 案件
- tables   : 表卷
- verify   : 引文核验
- audit    : 零丢失审计（字节级重建）
- doctor   : 完整性与性能门槛
"""

__version__ = "1.2.0"
SKILL_NAME = "ershisishi"
DISPLAY_NAME = "二十四史与资治通鉴"
