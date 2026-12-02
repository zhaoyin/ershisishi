"""引文核验：把答案里的书名、引文、说话人与人物断言逐条对库。

分六个维度，每个维度各出一条 check（便于上层按 category 过滤／计数）：

- 书目    ：答案所称《书·卷》能否在库中定位（书／卷／卷题）；卷次不符也记在这一类
- 引文    ：引文能否在库中检到（`classify.norm` 精确子串，支持 `…` 截断）
- 书名错配：引文实际命中的书与答案所注不一致（宋书↔宋史、明史↔宋史 一类）
- 译文误引：命中的是 `kind='译文'` 段落，答案却按原文引（无「译文」标注）
- 说话人  ：`某人曰：「…」` 的名字是否出现在引语所在句／同卷邻近段落
- 人物    ：`某某，字某某` 是否与 person 表一致（未收录只 WARN，提示先 locate）
- 禁述    ：答案里出现了某人物（其人名或 ≥3 字别名），且命中该人物 `person_fact.banned`
            的正则 → FAIL。若命中所处句含「诬/冤/所谓/并非/纯属…」等否定或翻案词，
            降级为 WARN（「岳飞被诬谋反」是正确表述，不能判错）。只在人名确实出现时
            检查，避免无关条文误报；没有事实卡/没有该表时该维度不产生任何 check。

判定约定（不明显、容易误读的地方）：

- 引文归一化后不足 4 字不核；`…` 只核第一个省略号之前的部分，且允许答案用「…」省中段。
- 「最近的《书·卷》」按答案里的字符距离取，同距离取前面那个——中文答案习惯「《书》：「引文」」。
- 说话人以**引语所在句**为权威判据：句中无此人即 FAIL。只有句中找不到对话框架（曰／谓／云…）
  时，才退回同卷 ±4 段扫描，且只 WARN——答案用庙号／尊号（「崇祯」对「帝」）时容易误报。
- 人物断言在 person 表为空时一律 WARN 而非 FAIL：库没建完不等于答案错。
- 答案里既无引文又无书名时直接返回空列表——没有可核的对象，人物断言也一并跳过。
"""
from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass

from . import classify, facts as facts_mod, search

MIN_QUOTE = 4          # 引文归一后最少字数
NEAR_WINDOW = 4        # 说话人退化扫描的段距（±4 段）
SPEECH_TAIL = 40       # 取引语前多少字判对话框架

_QUOTE_PAIRS = {"「": "」", "『": "』", "“": "”", '"': '"'}
_BOOK_RE = re.compile(r"《([^《》]*)》")
_CURTESY_RE = re.compile(r"([\u4e00-\u9fff]{2,4})[，,]\s*字([\u4e00-\u9fff]{1,3})")
_SPEECH_ADVERB = "叹怒笑泣顾谓告语又乃遂因遽急默私而进起立徐厉再亦复俱皆大"
_SPEECH_RE = re.compile(
    rf"([\u4e00-\u9fff]{{2,4}})\s*(?:[{_SPEECH_ADVERB}])?\s*曰\s*[：:]?\s*$"
)
_SPEECH_SUFFIX = set(_SPEECH_ADVERB)   # 正则会把「进」「叹」吃进名字，事后逐个剥掉
_SPEECH_END = tuple("曰谓云言问")
_TRAIL_TRIM = " \t\"'“”「『」』：:，,、；;"
_ANNOT = ("译文", "譯文", "白话", "白話", "翻译", "翻譯")
_DIGITS = {"〇": 0, "零": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4,
           "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
_UNITS = {"十": 10, "百": 100, "千": 1000}


@dataclass
class _Span:
    start: int
    end: int
    inner: str


@dataclass
class _Citation:
    inner: str
    name: str
    juan: str | None
    label: str | None
    start: int
    end: int


def _check(category: str, status: str, quote: str, detail: str, *, book=None,
           juan=None, path=None, line=None) -> dict:
    return {
        "category": category,
        "status": status,
        "quote": quote,
        "detail": detail,
        "book": book,
        "juan": juan,
        "path": path,
        "line": line,
    }


def verify_text(conn: sqlite3.Connection, text: str) -> list[dict]:
    """逐条核验一段答案：每条返回 category/status/quote/detail + 命中位置。"""
    if not text or not text.strip():
        return []
    quotes = _quote_spans(text)
    citations = _book_spans(text)

    checks: list[dict] = []
    if quotes or citations:
        # 契约：无引文无书名就没有可核的引注（人物断言也只跟引注一起核）；
        # 禁述是内容检查，不依赖引注，所以放在这个分支外面。
        seen: set[str] = set()
        for c in citations:
            if c.inner in seen:   # 同一处《书·卷》在答案里重复出现只报一次
                continue
            seen.add(c.inner)
            checks.append(_check_bibliography(conn, c.inner))
        for span in quotes:
            checks.extend(_check_quote(conn, text, span, citations))
        for m in _CURTESY_RE.finditer(text):
            checks.append(_check_person(conn, m.group(1), m.group(2)))
    checks.extend(banned_checks(conn, text))
    return checks


def banned_checks(conn: sqlite3.Connection, text: str) -> list[dict]:
    """禁述检查：人物事实卡里 `banned` 正则命中答案即 FAIL（附 reason 与出处行号）。

    `facts.banned_hits` 自带「没有 person_fact 表就返回空」的降级，这里不重复兜底。
    """
    out: list[dict] = []
    for h in facts_mod.banned_hits(conn, text):
        refuted = bool(h.get("refuted"))
        detail = f"禁述：{h.get('name') or '—'}｜{h.get('reason') or '命中禁述正则'}"
        if refuted:
            detail += f"｜语境含否定/翻案词，降级 WARN：{h.get('context') or ''}"
        out.append(_check("禁述", "WARN" if refuted else "FAIL",
                          h.get("quote") or "", detail))
    return out


def summarize(checks: list[dict]) -> tuple[int, int, int]:
    """(ok, warn, fail) 计数，与 check 列表逐条一致。"""
    ok = sum(1 for c in checks if c.get("status") == "OK")
    warn = sum(1 for c in checks if c.get("status") == "WARN")
    fail = sum(1 for c in checks if c.get("status") == "FAIL")
    return ok, warn, fail


# ---------------------------------------------------------------- 抽取

def _quote_spans(text: str) -> list[_Span]:
    """成对引号内的文本；ASCII `"` 按开／闭交替配对，未闭合的丢弃。"""
    spans: list[_Span] = []
    stack: list[tuple[str, int]] = []
    for i, ch in enumerate(text):
        closer = _QUOTE_PAIRS.get(ch)
        if closer is not None:
            if ch == closer:  # ASCII 双引号自己就是开／闭
                if stack and stack[-1][0] == closer:
                    _, start = stack.pop()
                    spans.append(_Span(start, i, text[start + 1:i]))
                else:
                    stack.append((closer, i))
            else:
                stack.append((closer, i))
        elif stack and stack[-1][0] == ch:
            _, start = stack.pop()
            spans.append(_Span(start, i, text[start + 1:i]))
    spans.sort(key=lambda s: s.start)
    return spans


def _book_spans(text: str) -> list[_Citation]:
    out: list[_Citation] = []
    for m in _BOOK_RE.finditer(text):
        inner = m.group(1)
        name, juan, label = _split_citation(inner)
        out.append(_Citation(inner, name, juan, label, m.start(), m.end()))
    return out


def _split_citation(inner: str) -> tuple[str, str | None, str | None]:
    """《明史·卷三百九·列传第一百九十七·流贼》→ (明史, 卷三百九, 列传第一百九十七)。"""
    parts = [p.strip() for p in re.split(r"[·・•‧]", inner) if p.strip()]
    if not parts:
        return inner.strip(), None, None
    name = parts[0]
    juan: str | None = None
    label: str | None = None
    for p in parts[1:]:
        if juan is None and re.match(r"^(卷|第?[0-9〇零一二三四五六七八九十百千])", p):
            juan = p
            continue
        if juan is not None and label is None:
            label = p
    return name, juan, label


def _quote_head(inner: str) -> str:
    """去掉嵌套引号与 markdown 星号，取第一个 `…` 之前的部分用于核验。"""
    def clean(s: str) -> str:
        for ch in "「」『』“”\"'*":
            s = s.replace(ch, "")
        return s.strip()

    head = clean(inner.split("…")[0])
    if len(classify.norm(head)) < MIN_QUOTE:
        # 引文以省略号开头（「…某某」）时退到第一个非空片段
        segs = [clean(p) for p in inner.split("…")]
        head = next((s for s in segs if len(classify.norm(s)) >= MIN_QUOTE), head)
    return head


# ---------------------------------------------------------------- 书目

def _juan_key(s: str | None) -> tuple[int | None, str, str]:
    t = classify.norm(s or "")
    suffix = ""
    if t and t[-1] in "上下中":
        suffix, t = t[-1], t[:-1]
    t = re.sub(r"^第", "", t)
    t = re.sub(r"^卷", "", t)
    return _cn_num(t), suffix, t


def _cn_num(s: str) -> int | None:
    """中文数字 → int（三百九=309、三百十=310、一百零九=109）；解析不了返回 None。"""
    if not s:
        return None
    if s.isdigit():
        return int(s)
    total, cur = 0, 0
    for ch in s:
        if ch in _DIGITS:
            cur = _DIGITS[ch]
        elif ch in _UNITS:
            total += (cur or 1) * _UNITS[ch]
            cur = 0
        else:
            return None
    return total + cur


def _juan_eq(a: tuple[int | None, str, str], b: tuple[int | None, str, str]) -> bool:
    if a[0] is not None and b[0] is not None:
        if a[0] != b[0]:
            return False
        return not (a[1] and b[1] and a[1] != b[1])
    return bool(a[2]) and a[2] == b[2]


def _find_book(conn: sqlite3.Connection, name: str):
    name = (name or "").strip()
    if not name:
        return None
    for cand in search.variants(name):
        row = conn.execute(
            "SELECT id,code,title,folder FROM book WHERE title=? OR code=? OR folder=? LIMIT 1",
            (cand, cand, cand),
        ).fetchone()
        if row is not None:
            return row
    n = classify.norm(name)
    if len(n) < 2:
        return None
    best = None
    for row in conn.execute("SELECT id,code,title,folder FROM book"):
        for field in ("title", "code", "folder"):
            c = classify.norm(row[field] or "")
            if c and (n in c or c in n):
                best = best or row
                break
    return best


def _find_volume(conn: sqlite3.Connection, book_id: int, juan: str):
    key = _juan_key(juan)
    for row in conn.execute(
        "SELECT id,juan,juan_label,title,path FROM volume WHERE book_id=? AND canonical=1",
        (book_id,),
    ):
        if _juan_eq(_juan_key(row["juan"]), key):
            return row
    return None


def _label_ok(vol, label: str) -> bool:
    """卷题是否与库中该卷对得上。hay 里带上 path：明史卷三百九的「流贼」只出现在文件名里。"""
    hay = classify.norm(" ".join(
        str(x) for x in (vol["juan_label"], vol["title"], vol["path"], vol["juan"]) if x
    ))
    want = classify.norm(label)
    if not want:
        return True
    if want in hay:
        return True
    return classify.norm(label.rstrip("传纪志表书记")) in hay   # 流贼传 → 流贼


def _check_bibliography(conn: sqlite3.Connection, inner: str) -> dict:
    name, juan, label = _split_citation(inner)
    book = _find_book(conn, name)
    if book is None:
        return _check("书目", "FAIL", inner, f"本库未收录《{name}》", book=name, juan=juan)
    vol = _find_volume(conn, book["id"], juan) if juan else None
    if juan and vol is None:
        return _check("书目", "FAIL", inner, f"《{book['title']}》无{juan}（卷次不存在）",
                      book=book["title"], juan=juan)
    if vol is not None and label and not _label_ok(vol, label):
        return _check("书目", "WARN", inner,
                      f"卷题不符：库中作「{vol['juan_label'] or vol['juan']}」",
                      book=book["title"], juan=vol["juan"], path=vol["path"])
    juan_out = vol["juan"] if vol is not None else juan
    detail = f"书目可定位：《{book['title']}》" + (f"·{juan_out}" if juan_out else "")
    return _check("书目", "OK", inner, detail, book=book["title"], juan=juan_out,
                  path=vol["path"] if vol is not None else None)


# ---------------------------------------------------------------- 引文

def _nearest_citation(text: str, span: _Span, citations: list[_Citation]) -> _Citation | None:
    best: _Citation | None = None
    best_key: tuple[int, int] | None = None
    for c in citations:
        if c.start >= span.start and c.end <= span.end:
            d, side = 0, 0          # 《…》就在引文里，优先当它自己的出处
        elif c.end <= span.start:
            d, side = span.start - c.end, 0
        else:
            d, side = abs(c.start - span.end), 1
        key = (d, side)
        if best_key is None or key < best_key:
            best, best_key = c, key
    return best


def _same_book(name: str, hit) -> bool:
    n = classify.norm(name)
    if len(n) < 2:
        return False
    for field in ("title", "code", "path"):   # path 首段即 corpus 目录名（含书名）
        c = classify.norm(hit[field] or "")
        if c and (n == c or n in c or c in n):
            return True
    return False


def _best_hit(hits, cited: _Citation | None):
    def key(h):
        score = 0
        if cited is not None:
            if _same_book(cited.name, h):
                score += 4
            if cited.juan and h["juan"] and _juan_eq(_juan_key(cited.juan), _juan_key(h["juan"])):
                score += 2
        if h["kind"] == "原文":
            score += 1
        return (-score, h["line_start"])

    return sorted(hits, key=key)[0]


def _annotated(text: str, pos: int) -> bool:
    """引语是否带「译文」标注——带标注的不算把译文当原文引。

    窗口取引语所在行，外加前 60 字（常见写法是上一行「以下为《史记·卷一》译文：」）。
    """
    a = text.rfind("\n", 0, pos) + 1
    b = text.find("\n", pos)
    tail = text[a:] if b < 0 else text[a:b]
    window = text[max(0, pos - 60):pos] + tail
    return any(k in window for k in _ANNOT)


def _check_quote(conn: sqlite3.Connection, text: str, span: _Span,
                 citations: list[_Citation]) -> list[dict]:
    head = _quote_head(span.inner)
    if len(classify.norm(head)) < MIN_QUOTE:
        return []
    quoted = span.inner.strip()
    cited = _nearest_citation(text, span, citations)
    hits = search.search_exact(conn, head)
    if not hits:
        return [_check("引文", "FAIL", quoted,
                       "查无此文：库中未检到该引文（按去标点空白比对）",
                       book=cited.name if cited else None,
                       juan=cited.juan if cited else None)]

    hit = _best_hit(hits, cited)
    pos = f"{hit['path']}:{hit['line_start']}"
    checks = [_check("引文", "OK", quoted,
                     f"命中 {len(hits)} 段：{hit['title']}·{hit['juan'] or ''}（{pos}）",
                     book=hit["title"], juan=hit["juan"], path=hit["path"],
                     line=hit["line_start"])]
    if cited is not None:
        if not _same_book(cited.name, hit):
            checks.append(_check("书名错配", "FAIL", quoted,
                                 f"答案注《{cited.name}》，实际见《{hit['title']}》",
                                 book=hit["title"], juan=hit["juan"], path=hit["path"],
                                 line=hit["line_start"]))
        elif cited.juan and not _juan_eq(_juan_key(cited.juan), _juan_key(hit["juan"])):
            checks.append(_check("书目", "FAIL", quoted,
                                 f"卷次不符：答案称{cited.juan}，实际在{hit['juan']}",
                                 book=hit["title"], juan=hit["juan"], path=hit["path"],
                                 line=hit["line_start"]))
    if hit["kind"] == "译文" and not _annotated(text, span.start):
        checks.append(_check("译文误引", "FAIL", quoted,
                             "命中段落属「译文」，答案按原文引（无译文标注）",
                             book=hit["title"], juan=hit["juan"], path=hit["path"],
                             line=hit["line_start"]))
    speaker = _check_speaker(conn, text, span, hit)
    if speaker is not None:
        checks.append(speaker)
    return checks


# ---------------------------------------------------------------- 说话人

def _name_in(name: str, s: str) -> bool:
    if not name or not s:
        return False
    if name in s:
        return True
    return len(name) >= 3 and name[1:] in s  # 省姓：李自成 → 自成


def _speaker_name(text: str, quote_start: int) -> str | None:
    head = text[max(0, quote_start - 12):quote_start]
    m = _SPEECH_RE.search(head)
    if m is None:
        return None
    name = m.group(1)
    # 正则可能把「进」「叹」这类状语／动词吃进名字，逐个剥掉（两字名保护）
    while len(name) > 2 and name[-1] in _SPEECH_SUFFIX:
        name = name[:-1]
    return name


def _find_in_raw(raw: str, inner: str) -> int:
    head = _quote_head(inner)
    for probe in (head[:14], head[:8], head[-8:]):
        probe = probe.strip()
        if len(probe) >= 2:
            i = raw.find(probe)
            if i >= 0:
                return i
    return -1


def _check_speaker(conn: sqlite3.Connection, text: str, span: _Span, hit) -> dict | None:
    name = _speaker_name(text, span.start)
    if not name:
        return None
    quoted = span.inner.strip()
    base = {"book": hit["title"], "juan": hit["juan"], "path": hit["path"],
            "line": hit["line_start"]}

    pos = _find_in_raw(hit["raw"], span.inner)
    if pos >= 0:
        pre = hit["raw"][max(0, pos - SPEECH_TAIL):pos].rstrip(_TRAIL_TRIM)
        if pre and pre.endswith(_SPEECH_END):
            cut = max(pre.rfind(x) for x in "。！？；")
            sentence = pre[cut + 1:] if cut >= 0 else pre
            if _name_in(name, sentence):
                return _check("说话人", "OK", quoted,
                              f"引语所在句见「{name}」", **base)
            return _check("说话人", "FAIL", quoted,
                          f"引语前接「{sentence}」，未见「{name}」", **base)

    row = conn.execute("SELECT volume_id,seq FROM passage WHERE id=?", (hit["id"],)).fetchone()
    if row is not None:
        near = conn.execute(
            "SELECT raw FROM passage WHERE volume_id=? AND seq BETWEEN ? AND ?",
            (row["volume_id"], row["seq"] - NEAR_WINDOW, row["seq"] + NEAR_WINDOW),
        ).fetchall()
        if any(_name_in(name, r["raw"]) for r in near):
            return _check("说话人", "WARN", quoted,
                          f"「{name}」仅见于同卷邻近段落，未见于引语所在句，需复核", **base)
    return _check("说话人", "FAIL", quoted,
                  f"同卷前后 {NEAR_WINDOW} 段内未见「{name}」", **base)


# ---------------------------------------------------------------- 人物

def _check_person(conn: sqlite3.Connection, name: str, zi: str) -> dict:
    row = conn.execute(
        "SELECT name,courtesy,hao,book_code,juan FROM person WHERE name=? LIMIT 1", (name,)
    ).fetchone()
    if row is None:
        row = conn.execute(
            "SELECT p.name,p.courtesy,p.hao,p.book_code,p.juan FROM person p"
            " JOIN person_alias a ON a.person_id=p.id WHERE a.alias=? LIMIT 1",
            (name,),
        ).fetchone()
    quoted = f"{name}，字{zi}"
    if row is None:
        return _check("人物", "WARN", quoted,
                      f"person 表未收录「{name}」，建议先 locate 再定字号")
    courtesy = classify.norm(row["courtesy"] or "")
    zi_n = classify.norm(zi)
    hao = classify.norm(row["hao"] or "")
    base = {"book": row["book_code"], "juan": row["juan"]}
    if not courtesy:
        return _check("人物", "WARN", quoted, f"「{name}」无字号记录，需人工核对", **base)
    if zi_n and (zi_n in courtesy or courtesy in zi_n):
        return _check("人物", "OK", quoted, f"与库中「字{courtesy}」一致", **base)
    if hao and zi_n and zi_n in hao:
        return _check("人物", "FAIL", quoted,
                      f"「{zi}」是号（库中号 {hao}），字为「{courtesy}」", **base)
    return _check("人物", "FAIL", quoted, f"字不符：库中字「{courtesy}」，答案为「{zi}」", **base)
