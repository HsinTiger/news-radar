"""抓大放小（2026-12-19 主編選「路線圖＋粗體」）。

主編看了一段談 AI 時代怎麼讀長文的回答（先掃各段標題抓架構、跳去看結論、有興趣再回頭讀細節），
希望讀者讀我們的文章也能這樣：先掃骨架，想深入再讀那一節，像 BFS。
12-10 定的「不給 takeaway」照舊：路線圖畫的是想法怎麼走，不是重點整理；結尾也照舊不收成重點。

標題台（模型）在正文定稿後交兩樣東西，這裡只做程式把關和插入，不呼叫模型：
- route：一節一行的路線圖。任何一行不合格就整張不放，寧可沒有，也不放錯的。
- bold：沒有粗體句的那幾節，各挑一句原文。程式只負責包上 ** **，一個字都不改。
"""
from __future__ import annotations

import re

ROUTE_TITLE = "這篇怎麼想的"
ROUTE_MIN_SECTIONS, ROUTE_MAX_SECTIONS = 3, 6
LINE_MIN, LINE_MAX = 6, 34          # 路線圖每行字數（不含空白）
BOLD_MIN, BOLD_MAX = 8, 100         # 補粗體的句子字數（不含空白）；請模型挑 60 字內，這裡留餘裕
BOLD_SPAN_MIN = 6                   # 粗體至少幾個字才算「粗體句」（**AI** 不算）

_SUBHEAD = re.compile(r"^(#{2,3})[ \t]+(.+?)[ \t]*$", re.M)   # 跟 headline_desk._SUBHEAD 一樣
_BOLD = re.compile(r"\*\*(.+?)\*\*", re.S)
# 行首的箭頭、項目符號、編號（「3.5 倍」這種小數不算編號）
_LINE_PREFIX = re.compile(r"^(?:→|->|=>|⇒|➜|➔|-|•|・|\*|\d{1,2}[.、)](?!\d)|\(\d{1,2}\))\s*")
# 冒號換成逗號（主編不喜歡冒號格式）；「12:30」這種數字中間的不換
_COLON = re.compile(r"(?<!\d)\s*[：:]\s*|\s*[：:]\s*(?!\d)")
_ZERO = {"bold_added": 0, "route_lines": 0}


def _chars(text: str) -> int:
    return len(re.sub(r"\s", "", text or ""))


def _spans(body: str) -> list[tuple[int, int, str]]:
    """每一節的 (內文起點, 內文終點, 小標)；內文不含小標那一行。"""
    heads = list(_SUBHEAD.finditer(body or ""))
    return [(m.end(), heads[i + 1].start() if i + 1 < len(heads) else len(body), m.group(2))
            for i, m in enumerate(heads)]


def sections(body: str) -> list[tuple[str, str]]:
    """(小標, 該節內文)；第一個小標之前的開場不算一節。"""
    return [(head, body[a:b]) for a, b, head in _spans(body)]


def bold_gaps(body: str) -> list[int]:
    """沒有粗體句的節次（從 1 開始）。"""
    return [i for i, (_, text) in enumerate(sections(body), 1)
            if not any(_chars(x) >= BOLD_SPAN_MIN for x in _BOLD.findall(text))]


def _section_no(key) -> int | None:
    try:
        return int(key)
    except (TypeError, ValueError):
        return None


def apply_bold(body: str, picks) -> tuple[str, int]:
    """沒粗體的那節，把模型挑的原句包成 **原句**。找不到、不只一處、在引用或圖片行裡，都跳過。"""
    if not isinstance(picks, dict) or not body:
        return body, 0
    gaps = set(bold_gaps(body))
    spans = _spans(body)
    todo: dict[int, tuple[int, str]] = {}          # 節次 → (正文位置, 句子)；一節只補一句
    for key, value in picks.items():
        no = _section_no(key)
        if no is None or no not in gaps or no in todo:
            continue
        s = str(value or "").strip()
        if len(s) > 4 and s.startswith("**") and s.endswith("**"):
            s = s[2:-2].strip()
        s = s.rstrip("，、；：,;:")                # 挑半句時，粗體停在逗號前
        if not (BOLD_MIN <= _chars(s) <= BOLD_MAX) or s.startswith(">"):
            continue
        if any(x in s for x in ("**", "](", "http", "\n", "#")):
            continue
        a, b, _ = spans[no - 1]
        seg = body[a:b]
        if seg.count(s) != 1:
            continue
        pos = seg.index(s)
        line_end = seg.find("\n", pos)
        line = seg[seg.rfind("\n", 0, pos) + 1:line_end if line_end >= 0 else len(seg)].lstrip()
        if line.startswith((">", "!")):
            continue
        todo[no] = (a + pos, s)
    for pos, s in sorted(todo.values(), reverse=True):   # 從後面換回來，前面的位置才不會跑掉
        body = body[:pos] + f"**{s}**" + body[pos + len(s):]
    return body, len(todo)


def clean_route(lines, body: str) -> list[str]:
    """整理路線圖；任何一行不合格就整張作廢（回 []）。"""
    from substack_radar.headline_desk import _numbers, pangu
    from substack_radar.style_gate import _HEDGE, _PROCESS_LEAK, STOCK_PHRASES

    if not isinstance(lines, list):
        return []
    n = len(sections(body))
    if not (ROUTE_MIN_SECTIONS <= n <= ROUTE_MAX_SECTIONS) or len(lines) != n:
        return []
    body_nums = _numbers(body)
    out = []
    for raw in lines:
        s = str(raw if raw is not None else "").strip()
        while True:
            stripped = _LINE_PREFIX.sub("", s, count=1)
            if stripped == s:
                break
            s = stripped
        s = _COLON.sub("，", s)
        s = re.sub(r"\s+", " ", s)
        s = re.sub(r"[。，]+$", "", pangu(s).strip())
        if not (LINE_MIN <= _chars(s) <= LINE_MAX):
            return []
        if any(x in s for x in ("http", "www.", "#", "**", "[")):
            return []
        if not _numbers(s) <= body_nums:            # 數字一定要是正文裡有的
            return []
        if _HEDGE.search(s) or _PROCESS_LEAK.search(s) or any(p in s for p in STOCK_PHRASES):
            return []
        out.append(s)
    return out if len(set(out)) == len(out) else []


def route_block(lines: list[str]) -> str:
    """Substack 會把連續的引用行排成一個框，每行各自一段。"""
    if not lines:
        return ""
    return "\n".join([f"> **{ROUTE_TITLE}**", f"> {lines[0]}"] + [f"> → {x}" for x in lines[1:]])


def insert_route(body: str, lines: list[str]) -> str:
    """放在開場之後、第一個小標之前。沒有開場、已經放過，就不放。"""
    if not lines or not body or ROUTE_TITLE in body:
        return body
    first = _SUBHEAD.search(body)
    if not first:
        return body
    opening = body[:first.start()]
    if not any(x.strip() and not x.lstrip().startswith(("#", ">", "![")) for x in opening.split("\n")):
        return body
    return opening.rstrip("\n") + "\n\n" + route_block(lines) + "\n\n" + body[first.start():]


def apply_reading_layer(body: str, desk) -> tuple[str, dict]:
    """先補粗體，再放路線圖。出任何錯都回原本的正文，不能因為包裝環節掉稿。"""
    try:
        desk = desk if isinstance(desk, dict) else {}
        bolded, n_bold = apply_bold(body, desk.get("bold"))
        lines = clean_route(desk.get("route"), bolded)
        new = insert_route(bolded, lines)
        n_route = len(lines) if new != bolded else 0
        if desk.get("route") and not lines:
            print("[ReadingLayer] ⏭️ 路線圖不合格，這篇不放")
        print(f"[ReadingLayer] 補粗體 {n_bold} 節；路線圖 {n_route} 行")
        return new, {"bold_added": n_bold, "route_lines": n_route}
    except Exception as exc:
        print(f"[ReadingLayer] ⚠️ 抓大放小失敗，正文照舊：{str(exc)[:100]}")
        return body, dict(_ZERO)
