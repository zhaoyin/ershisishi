"""SQLite schema 与连接管理（schema v1）。

单库设计：正文存在 `passage.raw`（未改写），检索用 `passage.norm` 与卷级 `vol_fts`，
引文核验用 `norm` 精确比对；`heading` 保存标题/【译文】标记行，供零丢失重建。
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

SCHEMA_VERSION = 1

DDL = """
PRAGMA user_version = 1;

CREATE TABLE IF NOT EXISTS meta(
  key   TEXT PRIMARY KEY,
  value TEXT
);

CREATE TABLE IF NOT EXISTS book(
  id        INTEGER PRIMARY KEY,
  code      TEXT UNIQUE NOT NULL,     -- 目录名去前导数字，如 24明史文白
  title     TEXT NOT NULL,            -- 书名，如 明史
  folder    TEXT NOT NULL,            -- corpus 下目录名
  dynasty   TEXT,
  era_from  INTEGER,
  era_to    INTEGER
);

CREATE TABLE IF NOT EXISTS volume(
  id          INTEGER PRIMARY KEY,
  book_id     INTEGER NOT NULL REFERENCES book(id),
  juan        TEXT,                   -- 卷三百九 / 卷十上 / 001
  juan_label  TEXT,                   -- 卷题行原文
  category    TEXT,                   -- 本纪/列传/志/表/世家/载记/编年/其他
  title       TEXT,
  path        TEXT UNIQUE NOT NULL,   -- corpus 内 POSIX 相对路径
  line_count  INTEGER NOT NULL,
  sha256      TEXT NOT NULL,
  canonical   INTEGER NOT NULL DEFAULT 1,  -- 0 = _译/_en 重复件
  variant_of  INTEGER REFERENCES volume(id)
);
CREATE INDEX IF NOT EXISTS volume_book ON volume(book_id, juan);

CREATE TABLE IF NOT EXISTS passage(
  id         INTEGER PRIMARY KEY,
  volume_id  INTEGER NOT NULL REFERENCES volume(id),
  seq        INTEGER NOT NULL,
  line_start INTEGER NOT NULL,
  line_end   INTEGER NOT NULL,
  kind       TEXT NOT NULL,           -- 原文/译文/待核
  confidence REAL NOT NULL,
  raw        TEXT NOT NULL,           -- 逐字原文（含行内换行）
  char_len   INTEGER NOT NULL         -- 归一化后的字数
);
CREATE INDEX IF NOT EXISTS passage_vol ON passage(volume_id, seq);
CREATE INDEX IF NOT EXISTS passage_kind ON passage(kind);

CREATE TABLE IF NOT EXISTS heading(
  id        INTEGER PRIMARY KEY,
  volume_id INTEGER NOT NULL REFERENCES volume(id),
  line      INTEGER NOT NULL,
  raw       TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS heading_vol ON heading(volume_id, line);

-- 卷级 bigram 倒排：contentless + detail=none（实测 0.8 B/字，2 字词可原生命中）
CREATE VIRTUAL TABLE IF NOT EXISTS vol_fts USING fts5(
  bigram, content='', tokenize='unicode61', detail=none
);

-- 根目录索引文档（01-08 等）：旧工具 --source index 可检索，新库保留同等能力
CREATE TABLE IF NOT EXISTS reference_doc(
  id    INTEGER PRIMARY KEY,
  name  TEXT,
  path  TEXT,
  kind  TEXT,        -- index/guide
  text  TEXT
);

-- 表卷 OCR 机读稿：可检索、不可当原文引
CREATE TABLE IF NOT EXISTS ocr_passage(
  id         INTEGER PRIMARY KEY,
  ocr_no     TEXT,
  book_code  TEXT,
  file       TEXT,
  line       INTEGER,
  raw        TEXT
);
CREATE INDEX IF NOT EXISTS ocr_no ON ocr_passage(ocr_no);

CREATE TABLE IF NOT EXISTS person(
  id            INTEGER PRIMARY KEY,
  name          TEXT NOT NULL,
  courtesy      TEXT,
  hao           TEXT,
  born          INTEGER,
  died          INTEGER,
  note          TEXT,
  is_extra      INTEGER NOT NULL DEFAULT 0,
  book_code     TEXT,
  juan          TEXT,
  duplicate_of  TEXT,                  -- 同名异人：同名的别条姓名
  source        TEXT
);
CREATE INDEX IF NOT EXISTS person_name ON person(name);

CREATE TABLE IF NOT EXISTS person_mention(
  person_id  INTEGER NOT NULL REFERENCES person(id),
  volume_id  INTEGER NOT NULL REFERENCES volume(id),
  line       INTEGER,
  is_primary INTEGER NOT NULL DEFAULT 0,
  origin     TEXT,                   -- index=03 索引／corpus=正文重建／both=两者都有
  PRIMARY KEY(person_id, volume_id)
);
CREATE INDEX IF NOT EXISTS mention_vol ON person_mention(volume_id, is_primary);

CREATE TABLE IF NOT EXISTS person_alias(
  person_id INTEGER NOT NULL REFERENCES person(id),
  alias     TEXT NOT NULL,
  kind      TEXT,
  PRIMARY KEY(person_id, alias)
);
CREATE INDEX IF NOT EXISTS alias_text ON person_alias(alias);

-- 事实卡（sources/facts/*.md 解析产物）：运行时只读这张表，不依赖 sources/ 目录。
-- born/died 用整数年，公元前为负数；born=0 表示「正史不载生年」（无下界），不是公元 0 年。
CREATE TABLE IF NOT EXISTS person_fact(
  name      TEXT PRIMARY KEY,
  born      INTEGER,
  died      INTEGER,
  identity  TEXT,
  aliases   TEXT,                    -- JSON 数组
  titles    TEXT,                    -- JSON 数组（title_ok）
  anchors   TEXT,                    -- JSON 数组 [{ref, text}]
  banned    TEXT,                    -- JSON 数组 [{re, reason}]
  source    TEXT                     -- 事实卡文件名（岳飞.md）
);

CREATE TABLE IF NOT EXISTS emperor(
  person_id     INTEGER PRIMARY KEY REFERENCES person(id),
  temple        TEXT,
  era_names     TEXT,
  personal_name TEXT,
  volume_id     INTEGER REFERENCES volume(id),
  path          TEXT
);

CREATE TABLE IF NOT EXISTS case_rec(
  id       INTEGER PRIMARY KEY,
  name     TEXT NOT NULL,
  era      TEXT,
  category TEXT,
  persons  TEXT,
  keywords TEXT,
  note     TEXT
);
CREATE INDEX IF NOT EXISTS case_name ON case_rec(name);

CREATE TABLE IF NOT EXISTS case_citation(
  id         INTEGER PRIMARY KEY,
  case_id    INTEGER NOT NULL REFERENCES case_rec(id),
  book_code  TEXT,
  juan       TEXT,
  path       TEXT,
  line       INTEGER,
  quote      TEXT,
  quote_kind TEXT      -- 原文/译文
);

CREATE TABLE IF NOT EXISTS story_window(
  id             INTEGER PRIMARY KEY,
  volume_id      INTEGER NOT NULL REFERENCES volume(id),
  line_start     INTEGER NOT NULL,
  line_end       INTEGER NOT NULL,
  score          INTEGER NOT NULL,
  first_sentence TEXT,
  ticket         TEXT,
  book_code      TEXT
);
CREATE INDEX IF NOT EXISTS story_book ON story_window(book_code);

CREATE TABLE IF NOT EXISTS juan_title(
  id        INTEGER PRIMARY KEY,
  book_code TEXT,
  juan      TEXT,
  category  TEXT,
  title     TEXT,
  note      TEXT
);

CREATE TABLE IF NOT EXISTS table_volume(
  id         INTEGER PRIMARY KEY,
  book_code  TEXT,
  juan       TEXT,
  title      TEXT,
  status     TEXT,      -- 有表体/仅文字/占位/极短
  note       TEXT,
  path       TEXT,
  ocr_no     TEXT,
  pdf_volume TEXT
);

CREATE TABLE IF NOT EXISTS ocr_volume(
  no          TEXT PRIMARY KEY,
  book_code   TEXT,
  juan_range  TEXT,
  status      TEXT,
  pdf_volume  TEXT
);

CREATE TABLE IF NOT EXISTS dynasty_rule(
  name     TEXT PRIMARY KEY,
  regime   TEXT,
  years    TEXT,
  books    TEXT,
  anchors  TEXT
);

CREATE TABLE IF NOT EXISTS event_alias(
  term      TEXT PRIMARY KEY,
  canonical TEXT
);

CREATE TABLE IF NOT EXISTS corpus_defect(
  id        INTEGER PRIMARY KEY,
  book_code TEXT,
  juan      TEXT,
  kind      TEXT,
  note      TEXT
);
"""


def open_db(path: str | Path, readonly: bool = False) -> sqlite3.Connection:
    p = Path(path)
    if readonly:
        conn = sqlite3.connect(f"file:{p}?mode=ro", uri=True)
    else:
        conn = sqlite3.connect(p)
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()
    if not readonly:
        cur.execute("PRAGMA journal_mode=WAL")
        cur.execute("PRAGMA synchronous=NORMAL")
    cur.execute("PRAGMA cache_size=-32768")
    cur.execute("PRAGMA temp_store=MEMORY")
    return conn


def create_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(DDL)
    conn.commit()


def ensure_extensions(conn: sqlite3.Connection) -> None:
    """给 1.2.x 建的老库补新表/新列（新库由 DDL 建好，这里什么都不做）。

    只有 enrich 会写库：老库补不上 `person_mention.origin` 会让 INSERT 直接失败，
    所以补列放在写库前，而不是靠 build 重建。
    """
    cols = {r[1] for r in conn.execute("PRAGMA table_info(person_mention)")}
    if cols and "origin" not in cols:
        conn.execute("ALTER TABLE person_mention ADD COLUMN origin TEXT")
    conn.execute(
        """CREATE TABLE IF NOT EXISTS person_fact(
             name TEXT PRIMARY KEY, born INTEGER, died INTEGER, identity TEXT,
             aliases TEXT, titles TEXT, anchors TEXT, banned TEXT, source TEXT)"""
    )
    conn.commit()


def get_meta(conn: sqlite3.Connection, key: str, default: str | None = None) -> str | None:
    row = conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
    return row["value"] if row else default


def set_meta(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute(
        "INSERT INTO meta(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (key, str(value)),
    )
