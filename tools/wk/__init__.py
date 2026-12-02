"""ershisishi 核心包。

模块分工：
- classify : 原文/译文判定 + 保留原始字节的分块解析
- db       : schema、连接、meta
- ingest   : 语料 → volume/passage + 卷级 bigram FTS
- entities : 02/03/07 → person/emperor（＋正文重建人物出现）
- facts    : sources/facts/*.md → person_fact（生卒/别名/锚点/禁述）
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
from pathlib import Path as _Path

__version__ = "1.3.0"
SKILL_NAME = "ershisishi"
DISPLAY_NAME = "二十四史与资治通鉴"


def cli_hint(*args: str) -> str:
    """入口命令提示：按文件实际位置打印（仓库布局与发布包布局自动适配）。"""
    entry = _Path(__file__).resolve().parent.parent / "wenku.py"
    try:
        entry = entry.relative_to(_Path.cwd().resolve())
    except ValueError:
        pass
    return " ".join(("python3", entry.as_posix(), *args))
