"""索引类结构化资产 → juan_title / dynasty_rule / corpus_defect。

三件事：
1. **05-卷名总表** 的「全部卷目」段（`书名｜卷次｜类型｜篇名｜路径`）→ `juan_title`；
   「主题速查」段只有 4 列（无路径，路径见下方同名条目），不是独立卷目，跳过。
2. **00-目录索引** 书目总表的「朝代（政权）」列 → 回填 `book.dynasty`（去掉 `**`/反引号，
   只留可检索的文本；原文仍是权威，这里只做归一）。
3. 政权消歧表（同名异代）→ `dynasty_rule`；已知语料缺陷 → `corpus_defect`。

口径：
- `book_code` 一律写 `book.title`（书名，如 `明史`）——索引文本本身就写《明史》，
  `book.code`（目录名 `明史文白`）留给路径/文件层，两者不要混用。
- 索引里的路径是 Windows 写法（`24明史文白\\现代文\\...`），DB 的 `volume.path` 是相对
  `corpus/` 的 POSIX 路径；统一 `to_posix()` 后反查 `volume.id`，查不到就跳过该条并计数。
  跳过数写进 `meta`（`indexes.juan_title_skipped` 等），不静默吞掉。
- `sources` 允许传 skill 根、`sources/` 或 `sources/indexes/` 三种写法（与 entities 一致）。

`dynasty_rule` 的主键是 `name`，而「宋」有两个政权，故拆成 `宋·刘宋`／`宋·赵宋` 两行；
单义朝名照录（`汉`、`唐`…）。反查按前缀：`WHERE name LIKE '宋%'` 得两个候选。
"""
from __future__ import annotations

import re
import sqlite3
from pathlib import Path

INDEX_DIR = "indexes"

# 表卷四种状态（06 索引）
TABLE_STATUSES = ("有表体", "仅文字", "占位", "极短")

# SKILL.md「朝代／政权消歧（同名异代）」表 + 00-目录索引「同字异代速查」的 元／唐五代 两行。
# 字段：name(主键) / regime / years / books(本库书，目录名) / anchors(一审锚点)
DYNASTY_RULES: list[tuple[str, str, str, str, str]] = [
    ("宋·刘宋", "刘宋", "420–479",
     "06宋书文白、14南史文白、通鉴宋纪119–134", "元嘉、刘裕、对手北魏（都建康·国姓刘）"),
    ("宋·赵宋", "赵宋", "960–1279",
     "20宋史文白、22金史文白", "靖康、庆历、元丰、赵匡胤（国姓赵）"),
    ("汉", "西汉／东汉／蜀汉／后汉（五代）／南汉·北汉",
     "西汉 前202–8／东汉 25–220／蜀汉 220–280／后汉 947–950",
     "02汉书文白、03后汉书文白、04三国志文白、18旧五代史、19新五代史",
     "建武→东汉；乾祐→后汉·北汉；13隋书·10魏书·16旧唐书中的「后汉」＝东汉"),
    ("唐", "李唐／后唐／南唐", "李唐 618–907／后唐 923–936／南唐 937–975",
     "16旧唐书文白、17新唐书文白、18旧五代史、19新五代史",
     "同光→后唐；通鉴卷291–294「唐主」多指南唐；朱全忠跨唐·五代须按年切段"),
    ("周", "东周／北周／后周", "东周 前770–前256／北周 557–581／后周 951–960",
     "01史记文白、12周书文白、18旧五代史、19新五代史、00资治通鉴",
     "宇文→北周；郭威·柴荣→后周；通鉴周纪＝东周"),
    ("魏", "曹魏／北魏（＋东魏·西魏）", "曹魏 220–266／北魏 386–534",
     "04三国志文白、10魏书文白、15北史文白",
     "对手蜀吴→曹魏；对手南朝宋齐梁陈＋柔然→北魏"),
    ("齐", "南齐／北齐", "南齐 479–502／北齐 550–577",
     "07南齐书文白、11北齐书文白、15北史文白",
     "萧〔道成·赜〕→南齐（都建康）；高〔欢·洋〕→北齐（都邺）"),
    ("梁", "萧梁／后梁（五代）", "萧梁 502–557／后梁 907–923",
     "08梁书文白、18旧五代史、19新五代史",
     "萧衍·侯景→萧梁；朱温·朱全忠→后梁；通鉴梁纪＝萧梁、后梁纪＝五代"),
    ("晋", "西晋／东晋／后晋", "西晋 265–316／东晋 317–420／后晋 936–947",
     "05晋书文白、18旧五代史、19新五代史、00资治通鉴",
     "司马→西晋·东晋（永嘉南渡居间）；石敬瑭→后晋"),
    ("金", "金朝／后金＝清", "金 1115–1234／后金 1616–",
     "22金史文白、26清史稿文白",
     "完颜→金；努尔哈赤（清史稿作「努尔哈齐」）→后金／清"),
    ("元", "元（含北元）／同代两书", "1206–1368",
     "23元史、25新元史文白",
     "孛儿只斤；23元史与25新元史同代两书，同人异载须并录原文、注差异"),
    ("唐／五代", "同代两书并录", "618–960",
     "16旧唐书文白、17新唐书文白、18旧五代史、19新五代史",
     "16/17 与 18/19 各为同代两书；记载有出入须并录、注明差异，不自行取舍"),
]

_BOLD = re.compile(r"\*\*|`")
_SPACE = re.compile(r"\s+")
_INCLUDE = re.compile(r"（含：(.+)）\s*$")


# ---------------------------------------------------------------- 路径／索引定位
def index_file(sources: Path, name: str) -> Path:
    """定位索引文件：`sources` 可传 skill 根、`sources/` 或 `sources/indexes/`。"""
    src = Path(sources)
    tried = [src / name, src / INDEX_DIR / name, src / "sources" / INDEX_DIR / name]
    for p in tried:
        if p.is_file():
            return p
    raise FileNotFoundError("找不到索引文件 %s（试过：%s）" % (name, "、".join(str(p) for p in tried)))


def to_posix(raw: str) -> str:
    """索引路径 → volume.path：反斜杠换正斜杠、去 `./` 与 `data/` 前缀。"""
    p = (raw or "").strip().replace("\\", "/")
    while p.startswith("./"):
        p = p[2:]
    if p.startswith("data/"):
        p = p[len("data/"):]
    return p


def to_windows(posix: str) -> str:
    """volume.path → 索引里的 Windows 写法（签号复算与旧台账对照要用）。"""
    return to_posix(posix).replace("/", "\\")


def volume_index(conn: sqlite3.Connection) -> dict[str, dict]:
    """`volume.path` → 卷信息（含 book 的 code/title/folder）。"""
    sql = """SELECT v.id, v.path, v.juan, v.juan_label, v.book_id,
                    b.code, b.title, b.folder
               FROM volume v JOIN book b ON b.id = v.book_id"""
    return {
        r["path"]: {
            "vid": r["id"], "juan": r["juan"], "juan_label": r["juan_label"],
            "book_id": r["book_id"], "code": r["code"], "title": r["title"],
            "folder": r["folder"], "path": r["path"],
        }
        for r in conn.execute(sql)
    }


def clean(text: str) -> str:
    """去掉 markdown 强调/反引号并压缩空白（书目总表的朝代列带 `**`）。"""
    return _SPACE.sub(" ", _BOLD.sub("", text or "")).strip()


def book_rows(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return list(conn.execute("SELECT id, code, title, folder, dynasty FROM book ORDER BY id"))


def resolve_book(conn: sqlite3.Connection, name: str) -> sqlite3.Row | None:
    """按书名／目录名／目录（含前导数字）任一写法查书；唯一命中才返回。"""
    key = (name or "").strip()
    if not key:
        return None
    rows = book_rows(conn)
    for col in ("title", "code", "folder"):
        hit = [r for r in rows if (r[col] or "") == key]
        if len(hit) == 1:
            return hit[0]
    hit = [r for r in rows if key in (r["folder"] or "") or key in (r["title"] or "")]
    return hit[0] if len(hit) == 1 else None


# ---------------------------------------------------------------- 各段解析
def _rows(path: Path, ncols: int) -> list[list[str]]:
    """按全角竖线切列；只要列数正好 ncols 的数据行（标题/引用/说明行天然被挡掉）。"""
    out: list[list[str]] = []
    for line in path.read_text("utf-8", errors="replace").splitlines():
        if not line.strip() or line.startswith("#") or line.startswith(">"):
            continue
        cells = [c.strip() for c in line.split("｜")]
        if len(cells) == ncols:
            out.append(cells)
    return out


def book_dynasties(path: Path) -> dict[str, str]:
    """00-目录索引 书目总表 → {目录名: 朝代（政权）}（已去 markdown 标记）。"""
    out: dict[str, str] = {}
    for line in path.read_text("utf-8", errors="replace").splitlines():
        if not line.startswith("|"):
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) < 7 or not cells[0].isdigit():
            continue
        folder = cells[3].strip("`").strip()
        dynasty = clean(cells[2])
        if folder and dynasty:
            out[folder] = dynasty
    return out


def backfill_dynasty(conn: sqlite3.Connection, table: dict[str, str]) -> int:
    """把书目总表的「朝代（政权）」写回 `book.dynasty`（去 markdown，便于 LIKE 检索）。"""
    n = 0
    for folder, dynasty in table.items():
        cur = conn.execute("UPDATE book SET dynasty=? WHERE folder=?", (dynasty, folder))
        n += cur.rowcount if cur.rowcount > 0 else 0
    return n


def load_juan(conn: sqlite3.Connection, path: Path, vols: dict[str, dict]) -> tuple[int, int]:
    """05「全部卷目」→ juan_title。返回（入库行数, 跳过行数）。"""
    rows: list[tuple[str, str | None, str | None, str, str | None]] = []
    skipped = 0
    seen: set[tuple[str, str | None, str]] = set()
    for folder, juan, category, title, raw_path in _rows(path, 5):
        vol = vols.get(to_posix(raw_path))
        if vol is None:
            skipped += 1          # 路径在 volume 里没有对应卷
            continue
        key = (vol["vid"], juan, title)
        if key in seen:
            skipped += 1
            continue
        seen.add(key)
        m = _INCLUDE.search(title)
        rows.append((vol["title"], juan, category, title, m.group(1) if m else None))
    conn.execute("DELETE FROM juan_title")
    conn.executemany(
        "INSERT INTO juan_title(book_code,juan,category,title,note) VALUES(?,?,?,?,?)", rows
    )
    return len(rows), skipped


def load_dynasty(conn: sqlite3.Connection) -> int:
    conn.execute("DELETE FROM dynasty_rule")
    conn.executemany(
        "INSERT OR REPLACE INTO dynasty_rule(name,regime,years,books,anchors) VALUES(?,?,?,?,?)",
        DYNASTY_RULES,
    )
    return len(DYNASTY_RULES)


def table_status_stats(conn: sqlite3.Connection, path: Path, vols: dict[str, dict]) -> dict[str, dict[str, int]]:
    """按书汇总表卷状态：{书名: {状态: 卷数}}。

    `table_volume` 已载入就用它；否则直接读 06 索引——enrich 里 indexes 先于 tables 跑，
    不能让 corpus_defect 依赖载入顺序（两种来源数出来的是同一份 06）。
    """
    out: dict[str, dict[str, int]] = {}
    rows = list(conn.execute(
        "SELECT book_code,status,count(*) n FROM table_volume GROUP BY book_code,status"
    ))
    if rows:
        for r in rows:
            out.setdefault(r["book_code"], {})[r["status"]] = r["n"]
        return out
    for folder, _juan, _title, status, _note, raw_path in _rows(path, 6):
        if status not in TABLE_STATUSES:
            continue
        vol = vols.get(to_posix(raw_path))
        if vol is None:
            continue
        bucket = out.setdefault(vol["title"], {})
        bucket[status] = bucket.get(status, 0) + 1
    return out


def load_defects(conn: sqlite3.Connection, idx_dir: Path, vols: dict[str, dict]) -> tuple[int, int]:
    """corpus_defect：已知坏卷 + 表卷占位/极短（按书汇总）。返回（本模块行数, 表卷不可用书数）。

    0 字节空卷由 `ingest.build` 登记（kind=`空文件`，通鉴卷 201–219 共 19 条），本模块不重复写、
    也不删别人的行——只重灌自己拥有的两种 kind（`正文错位`／`表卷不可用`），重复跑不累加。
    """
    rows: list[tuple[str, str | None, str, str]] = [
        ("三国志", "卷四", "正文错位",
         "卷四正文被卷五内容顶替（源库错误）：引用与定位须避开卷四，改引卷五或他本"),
    ]
    try:
        stats = table_status_stats(conn, index_file(idx_dir, "06-表卷与原件索引.md"), vols)
    except FileNotFoundError:
        stats = {}            # 06 索引缺失时只登记上面两类，缺陷表不因此整体失败
    for title, bucket in sorted(stats.items()):
        bad = {k: v for k, v in bucket.items() if k in ("占位", "极短")}
        if not bad:
            continue
        detail = "／".join("%s %d 卷" % (k, v) for k, v in sorted(bad.items()))
        rows.append((title, None, "表卷不可用",
                     "表卷正文仅「（表略）」或残缺：%s；表体须查 06 机读稿或点校本原件，"
                     "无表体不得编造条目" % detail))
    conn.execute("DELETE FROM corpus_defect WHERE kind <> '空文件'")
    conn.executemany(
        "INSERT INTO corpus_defect(book_code,juan,kind,note) VALUES(?,?,?,?)", rows
    )
    return len(rows), len(rows) - 1


# ---------------------------------------------------------------- 入口
def load(conn: sqlite3.Connection, sources: Path) -> dict[str, int]:
    """灌 juan_title／dynasty_rule／corpus_defect，并回填 book.dynasty。"""
    from . import db

    catalog = index_file(sources, "00-目录索引.md")
    idx = catalog.parent
    vols = volume_index(conn)
    filled = backfill_dynasty(conn, book_dynasties(catalog))
    n_juan, juan_skipped = load_juan(conn, index_file(idx, "05-卷名总表.md"), vols)
    n_dyn = load_dynasty(conn)
    n_def, n_bad_books = load_defects(conn, idx, vols)

    db.set_meta(conn, "indexes.juan_title", str(n_juan))
    db.set_meta(conn, "indexes.juan_title_skipped", str(juan_skipped))
    db.set_meta(conn, "indexes.dynasty_rule", str(n_dyn))
    db.set_meta(conn, "indexes.corpus_defect", str(n_def))
    db.set_meta(conn, "indexes.table_bad_books", str(n_bad_books))
    db.set_meta(conn, "indexes.book_dynasty_filled", str(filled))
    conn.commit()          # meta 与数据同一事务提交：留下未提交事务会锁住其它连接
    return {"juan_title": n_juan, "dynasty_rule": n_dyn, "corpus_defect": n_def}
