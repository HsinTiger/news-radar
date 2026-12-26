"""換行落在唸出來會停的地方。封面和粉專圖卡共用。

信哥 2026-12-26 看圖卡：「一個字一個字之間好像是分開的，沒有語義的連貫性」。標題本身他覺得不錯，
是程式把它從詞的中間切斷（「你準備好面／對超級武器／了嗎？」、行首是逗號）。
斷詞用 macOS 內建的（CFStringTokenizer，不用裝套件）；別的系統退回一個字一個詞，靠下面的規則撐著。
"""
from __future__ import annotations

import re
from functools import lru_cache
from itertools import combinations

_CLOSE = "，。！？!?：:；;、,.）)」』】》…%％"
_OPEN = "（(「『【《"
_TAIL = set("的了嗎呢吧啊著過們地得么麼")                                    # 一定黏在前一個詞後面
_HEAD = set("不沒很最更太再還就也都又才在把被讓給跟和與對從到會要能敢該想是這那每只誰有為")     # 後面還有話，別在它後面斷
_BEFORE = ("超級", "真正", "所有", "任何", "這些", "那些", "這個", "那個", "每個", "整個", "一個", "這種", "那種", "嚴格", "最後", "唯一")     # 修飾後面那個詞，別拆開
_CLAUSE = ("卻", "但", "可是", "還", "還是", "才", "就", "也", "都", "為什麼", "怎麼", "誰", "該不該", "會不會", "能不能", "是不是", "到底", "所以", "因為", "如果", "當", "讓", "把", "真的", "其實",
           "只", "不是", "你", "我", "他", "會", "要", "敢", "不敢", "該", "能", "面對", "決定", "再", "被", "跟", "在", "從", "給")
_VERB = set("信做買賣寫看說講聽問等找賺花存用選換靠算租搬領繳付扛怕逼教幫替")        # 單字動詞：後面接受詞，別讓它掛在行尾
_DONE = set("完到起住下出動懂好過來去掉")                                    # 用得「完」、扛不「住」
_UNIT = re.compile(r"^(?:年|月|日|號|億|萬|千|元|塊|倍|歲|次|篇|個|家|人|天|週|小時|分鐘|美元|兆|成)")


def _mac_words(text: str) -> list[str]:
    import ctypes
    import ctypes.util

    cf = ctypes.CDLL(ctypes.util.find_library("CoreFoundation"))

    class Range(ctypes.Structure):
        _fields_ = [("loc", ctypes.c_long), ("len", ctypes.c_long)]

    ptr, long, ulong = ctypes.c_void_p, ctypes.c_long, ctypes.c_ulong
    for name, res, args in (("CFStringCreateWithCharacters", ptr, [ptr, ptr, long]), ("CFLocaleCreate", ptr, [ptr, ptr]), ("CFStringTokenizerCreate", ptr, [ptr, ptr, Range, ulong, ptr]),
                            ("CFStringTokenizerAdvanceToNextToken", ulong, [ptr]), ("CFStringTokenizerGetCurrentTokenRange", Range, [ptr]), ("CFRelease", None, [ptr])):
        fn = getattr(cf, name)
        fn.restype, fn.argtypes = res, args

    def make(s: str):
        raw = s.encode("utf-16-le")
        return cf.CFStringCreateWithCharacters(None, raw, len(raw) // 2)

    raw = text.encode("utf-16-le")
    string, name = make(text), make("zh-Hant")
    locale = cf.CFLocaleCreate(None, name)
    tok = cf.CFStringTokenizerCreate(None, string, Range(0, len(raw) // 2), 4, locale)       # 4＝依詞界切
    out, end = [], 0
    while cf.CFStringTokenizerAdvanceToNextToken(tok):
        r = cf.CFStringTokenizerGetCurrentTokenRange(tok)
        out.append(raw[r.loc * 2:(r.loc + r.len) * 2].decode("utf-16-le"))
        end = r.loc + r.len
    for ref in (tok, locale, name, string):
        cf.CFRelease(ref)
    if end * 2 < len(raw):
        out.append(raw[end * 2:].decode("utf-16-le"))
    return out


@lru_cache(maxsize=512)
def words(text: str) -> tuple[str, ...]:
    """切成詞。接起來一定等於原文；切不出來就中文一個字、英文數字一整串。"""
    try:
        got = _mac_words(text)
        if "".join(got) == text:
            return tuple(got)
    except Exception:                                    # noqa: BLE001 — 斷詞只影響好不好看，不能讓封面畫不出來
        pass
    return tuple(re.findall(r"[A-Za-z0-9][A-Za-z0-9.,\-%]*|.", text, re.S))


def _pairs(ws: tuple[str, ...]) -> list[str]:
    """斷詞有時把「房貸」「扣款」「富二代」切成單字，兩兩黏回去。單字動詞和虛詞不黏（「信做」不是一個詞）。"""
    out: list[str] = []
    open_ = False                                        # 前一個是落單的實詞字，還可以再黏一個
    for w in ws:
        lone = len(w) == 1 and "\u4e00" <= w <= "\u9fff" and w not in _TAIL and w not in _HEAD and w not in _DONE and w not in "你我他她它"
        if lone and open_ and out[-1][-1] not in _VERB:
            out[-1] += w
            open_ = w in "一二三四五六七八九十"               # 富二代
        else:
            out.append(w)
            open_ = lone
    return out


def pieces(text: str) -> list[str]:
    """不能從中間切開的小塊：標點和助詞跟著前面，數字跟著單位，「的」後面的單字跟著「的」。"""
    out: list[str] = []
    for w in _pairs(words(re.sub(r"\s+", " ", (text or "").strip()))):
        prev = out[-1] if out else ""
        lone = len(w) == 1 and "\u4e00" <= w <= "\u9fff" and w not in _HEAD
        if prev and (w == " " or w[0] in _CLOSE or w in _TAIL or prev[-1] in _OPEN or (lone and prev[-1] == "的") or (w[0] in _DONE and prev[-1] in "得不")
                     or (re.search(r"\d ?$", prev) and _UNIT.match(w)) or (re.search(r"[\d.,]$", prev) and re.match(r"[\d.,%]", w))):
            out[-1] += w
        else:
            out.append(w)
    return out


def _cost(lines: list[str], next_words: list[str], widths: list[float]) -> float:
    total, top = 0.0, max(widths)
    for line, nxt in zip(lines, next_words):
        end = line.rstrip()
        if end[-1] in "，。！？!?；;：:、":
            continue
        total += 2.0 if nxt.strip().startswith(_CLAUSE) else 4.0
        if end[-1] in _HEAD:
            total += 6.0
        elif end[-1] in _VERB or end.endswith(_BEFORE):
            total += 4.0
        elif end[-1] == "的":
            total += 2.0                                 # 「吃飯的／人」：後面還有它修飾的東西
    total += sum(((top - w) / top) ** 2 for w in widths[:-1]) * 5 + ((top - widths[-1]) / top) ** 2 * 3
    if len(lines) and len(re.sub(r"[^\u4e00-\u9fffA-Za-z0-9]", "", lines[-1])) <= 2 and len(lines) > 1:
        total += 8.0                                     # 最後一行只剩「了嗎？」
    return total


def layouts(text: str, em, max_lines: int) -> list[tuple[list[str], float, float]]:
    """所有切法：(行, 最寬那行有幾個字寬, 分數)。分數越低唸起來越順。em(字) 回「幾個字寬」。"""
    parts = pieces(text)
    known: dict[str, float] = {}

    def wide(s: str) -> float:
        if s not in known:
            known[s] = em(s)
        return known[s]

    out = []
    for n in range(1, max_lines + 1):
        for cut in combinations(range(1, len(parts)), n - 1):
            edges = (0, *cut, len(parts))
            lines = ["".join(parts[a:b]).strip() for a, b in zip(edges, edges[1:])]
            if all(lines):
                widths = [wide(x) for x in lines]
                out.append((lines, max(widths), _cost(lines, [parts[c] for c in cut], widths)))
    return out


def best_fit(text: str, *, em, sizes, max_w: float, max_h: float, max_lines: int, leading: float = 1.16) -> tuple[int, list[str]] | None:
    """字級和換行一起挑：寧可字小一點，也不要把詞切斷。sizes 由大到小；em(字) 回「幾個字寬」。放不下回 None。"""
    sizes = list(sizes)
    ways = layouts(text, em, max_lines)
    best = None
    for size in sizes:
        room = max_w / size * 0.995                      # 留一點點，字型在不同字級的寬度不是剛好等比例
        fits = [(score, lines) for lines, w, score in ways if w <= room and len(lines) * int(size * leading) <= max_h]
        if not fits:
            continue
        score, lines = min(fits, key=lambda x: x[0])
        score += (1 - size / sizes[0]) ** 2 * 30         # 小一點沒關係，小太多就看不到了
        if best is None or score < best[0]:
            best = (score, size, lines)
    return None if best is None else (best[1], best[2])


# ---------- 唸起來順不順 ----------
# 同一個頻道自己比，135 個中文電子報、5,916 篇（2026-12-26）：兩截短句硬接的標題讚少約 9%（95% 區間少 3%–14%），
# 虛詞最多的四分之一讚多約 12%（多 5%–20%）。信哥嫌的「AI 改字零成本／誰敢簽字？」虛詞占 11%，他喜歡的兩個標題占 33% 和 50%。
_LINKS = ("什麼", "怎麼", "為什麼", "其實", "真的", "也許", "可能", "如果", "因為", "所以", "但是", "可是", "只是", "還是", "沒有", "自己", "我們", "你們", "他們", "不是", "就是", "不會", "不能", "應該", "可以", "已經",
          "開始", "終於", "到底", "原來", "一個", "這個", "那個", "怎樣", "時候", "當", "裡面", "之後", "以後", "以前", "而且", "反而", "只有", "不用", "不要", "覺得", "知道")
_LITTLE = set("的了是在就也都還才又再把被讓給跟和與對從到會能要想該得嗎呢吧啊著過誰哪多少這那不沒有你我他她它卻而只")


def links(text: str) -> float:
    """虛詞（的、了、還、卻、為什麼、你、我…）占中文字的比例。越低越像把關鍵字並排。"""
    han = len(re.findall(r"[\u4e00-\u9fff]", text or ""))
    if not han:
        return 0.0
    left, count = text, 0
    for w in sorted(_LINKS, key=len, reverse=True):
        count += left.count(w) * len(w)
        left = left.replace(w, " ")
    return (count + sum(ch in _LITTLE for ch in left)) / han


def choppy(text: str) -> bool:
    """像兩張便條紙黏在一起：切成兩截以上、每截都短、幾乎沒有連接的字。"""
    parts = [x for x in re.split(r"[，,、。；;\s｜|／/—–：:！!？?]+", text or "") if len(re.findall(r"[\u4e00-\u9fff]", x)) >= 2]
    return len(parts) >= 2 and all(len(re.findall(r"[\u4e00-\u9fff]", x)) <= 9 for x in parts) and links(text) < 0.25
