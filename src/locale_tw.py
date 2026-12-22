"""繁體中文（台灣用法）大陸用語修正 — 單一真相來源。

2026-06-02：原本 `_MAINLAND_TERMS` 只住在 `substack_radar/composer.py`、只作用於
Substack 草稿。meta 三平台（IG/FB/Threads）的貼文與圖卡文字完全沒有這道後處理。
把詞表與修正核心抽到這裡，讓 substack 與 meta 共用同一張表，避免兩套漂移。

設計原則（沿用 substack 既有 Optimization B，2026-05-30）：
  - 只「自動替換」**無歧義**的詞——blind replace 不論語境都正確者。
  - replacement 含「／」(例：互聯網→網際網路／網路) → 不自動換，只在 audit 警告，
    由人/LLM 選正確的那一個。
  - 語境敏感詞 (數據/質量/智能/移動/用戶/文件/視頻邊界…) 一律**不收**，永不誤傷。

2026-06-02 借 `taiwan-traditional-chinese` 詞庫補強，但嚴格 curate：凡在台灣金融／
一般語境會撞詞的一律排除（主板=股市主板、隊列=球隊列、字符=數字符號、溢出=水溢出、
補丁=衣服補丁、評論/社區/設備/通信/文本/字體=台灣本就通用），詳見下方註解。
"""
from __future__ import annotations

import re
from typing import List, Tuple

# (found_term, suggested_replacement, category)
# replacement 含「／」者 = 歧義，只警告不自動換。
MAINLAND_TERMS: List[Tuple[str, str, str]] = [
    # 人名
    ("特朗普",   "川普",            "人名"),
    ("奧巴馬",   "歐巴馬",          "人名"),
    ("默克爾",   "梅克爾",          "人名"),
    ("扎克伯格", "祖克柏",          "人名"),
    ("普京",     "普丁",            "人名"),
    ("澤連斯基", "澤倫斯基",        "人名"),
    ("內塔尼亞胡","納坦雅胡",        "人名"),
    ("默多克",   "梅鐸",            "人名"),
    ("朔爾茨",   "蕭茲",            "人名"),
    ("馬克龍",   "馬克宏",          "人名"),
    # 資訊／網路／軟體（高 priority）
    ("互聯網",   "網際網路／網路",  "資訊"),
    ("視頻",     "影片",            "資訊"),
    ("軟件",     "軟體",            "資訊"),
    ("硬件",     "硬體",            "資訊"),
    ("屏幕",     "螢幕",            "資訊"),
    ("服務器",   "伺服器",          "資訊"),
    ("數據庫",   "資料庫",          "資訊"),
    ("文件夾",   "資料夾",          "資訊"),
    ("程序員",   "工程師",          "資訊"),
    ("算法",     "演算法",          "資訊"),
    ("內存",     "記憶體",          "資訊"),
    ("帶寬",     "頻寬",            "資訊"),
    ("接口",     "介面",            "資訊"),
    ("模塊",     "模組",            "資訊"),
    ("鏈接",     "連結",            "資訊"),
    ("點贊",     "按讚",            "資訊"),
    ("登錄",     "登入",            "資訊"),
    ("賬號",     "帳號",            "資訊"),
    ("賬戶",     "帳戶",            "資訊"),
    ("默認",     "預設",            "資訊"),
    ("缺省",     "預設",            "資訊"),
    ("設置",     "設定",            "資訊"),
    ("兼容",     "相容",            "資訊"),
    ("並發",     "並行",            "資訊"),
    ("性能",     "效能",            "資訊"),
    ("反饋",     "回饋",            "資訊"),
    ("標簽",     "標籤",            "資訊"),
    ("在線",     "線上",            "資訊"),
    ("黑客",     "駭客",            "資訊"),
    # 商業／市場
    ("創始人",   "創辦人",          "商業"),
    ("短信",     "簡訊",            "商業"),
    # 度量
    ("千米",     "公里",            "度量"),
    ("厘米",     "公分",            "度量"),
    ("千克",     "公斤",            "度量"),
    # ---- 2026-06-02 補充（借 taiwan-traditional-chinese 詞庫，嚴格 curate）----
    # 較長的複合詞排在前面，避免子字串先被較短規則吃掉。
    ("字符串",   "字串",            "資訊"),
    ("源代碼",   "原始碼",          "資訊"),
    ("操作系統", "作業系統",        "資訊"),
    ("配置文件", "設定檔",          "資訊"),
    ("解釋器",   "直譯器",          "資訊"),
    ("對話框",   "對話方塊",        "資訊"),
    ("剪貼板",   "剪貼簿",          "資訊"),
    ("快捷鍵",   "快速鍵",          "資訊"),
    ("滾動條",   "捲軸",            "資訊"),
    ("客戶端",   "用戶端",          "資訊"),
    ("分辨率",   "解析度",          "資訊"),
    ("固件",     "韌體",            "資訊"),
    ("鼠標",     "滑鼠",            "資訊"),
    ("光標",     "游標",            "資訊"),
    ("字節",     "位元組",          "資訊"),
    ("哈希",     "雜湊",            "資訊"),
    ("堆棧",     "堆疊",            "資訊"),
    ("遞歸",     "遞迴",            "資訊"),
    ("枚舉",     "列舉",            "資訊"),
    ("插件",     "外掛",            "資訊"),
    ("圖標",     "圖示",            "資訊"),
    ("線程",     "執行緒",          "資訊"),
    # 一般／消費科技
    ("打印機",   "印表機",          "一般"),
    ("打印",     "列印",            "一般"),
    ("智能手機", "智慧型手機",      "一般"),
    ("硅谷",     "矽谷",            "一般"),
    ("充值",     "儲值",            "一般"),
    # ---- 2026-12-22 補充：評估 acchuang/zh-tw-humanizer（MIT）時，拿它的詞表比對我們 73 篇文章，
    #      只收「真的出現過或常見、而且盲改不會錯」的。沒收的和原因見 docs/OPERATIONS.md。----
    ("負載均衡", "負載平衡",        "資訊"),
    ("宕機",     "當機",            "資訊"),
    ("編程",     "程式設計",        "資訊"),
    ("神經網絡", "神經網路",        "資訊"),
    ("網絡效應", "網路效應",        "商業"),
    ("搜索引擎", "搜尋引擎",        "資訊"),
    ("人工智能", "人工智慧",        "資訊"),
    ("雲計算",   "雲端運算",        "資訊"),
    ("芯片",     "晶片",            "資訊"),
    ("招聘",     "招募",            "商業"),
    # 故意排除（語境敏感／會撞台灣用語）：
    #   主板(股市主板)、隊列(球隊列表)、字符(數字符號)、溢出(水溢出)、補丁(衣服補丁)、
    #   變量/常量(改變量/正常量)、評論/社區/設備/通信/文本/字體/渲染(台灣本就通用)、
    #   數據/質量/智能/移動/用戶/文件(一對多，需語境)。
]


# 要看前後文才算大陸用語的詞。2026-12-22 量過：單獨出現的「算法」六次有六次是「計算方法」（「有一個很土的算法：
# 月租乘以 12」），全被改成「演算法」；「這個數字節目裡沒有給」被改成「這個數位元組目」。
_GUARDS = {
    "算法": r"(?<=推薦|排序|加密|搜尋|學習|優化|排程|分類|壓縮|平台)算法|(?<!演)算法(?=工程師|模型|推薦)",
    "字節": r"(?<!數)字節(?!跳動|目)",
    "編程": r"(?<!改)編程(?!度)",
}


def term_pattern(found: str, repl: str) -> "re.Pattern[str]":
    """這個詞在什麼地方才該換。substack 與 meta 共用，不要各寫一份。"""
    if found in _GUARDS:
        return re.compile(_GUARDS[found])
    prefix = repl.split(found)[0] if found in repl else ""          # 算法 ⊂ 演算法：避免演演算法
    return re.compile((f"(?<!{re.escape(prefix)})" if prefix else "") + re.escape(found))


_OPENCC = None


def _cc():
    """Lazy OpenCC s2tw converter (Simplified → Traditional, Taiwan variants).
    Returns False if opencc isn't installed so callers degrade to identity."""
    global _OPENCC
    if _OPENCC is None:
        try:
            import opencc  # type: ignore
            _OPENCC = opencc.OpenCC("s2tw")
        except Exception:  # noqa: BLE001
            _OPENCC = False
    return _OPENCC


def to_traditional(text: str) -> str:
    """Deterministic Simplified→Traditional (Taiwan) — the hard backstop so no
    Simplified Chinese ever ships, regardless of which LLM/provider wrote it
    (fallback models sometimes ignore the '繁體' instruction). OpenCC s2tw is a
    character-level conversion (实→實, 远→遠); curated VOCAB stays with
    MAINLAND_TERMS below. Identity if opencc is unavailable."""
    if not text:
        return text
    cc = _cc()
    if not cc:
        return text
    if not _has_simplified(text, cc):
        return text
    out = cc.convert(text)
    # s2tw 對「已經是繁體」的字也會動手：「不是只在談」→「不是隻在談」（2026-11-20 發現），
    # 「說明了」→「說明瞭」、「干擾」→「幹擾」、「獲准」→「獲準」、「拉升」→「拉昇」（2026-12-22 發現，
    # 有五篇已經帶著這種錯字發出去）。所以沒有簡體字就完全不碰；繁體文章裡夾著簡體（引用的標題），
    # 只轉「真的含有簡體字」的那一小段；整篇簡體的稿子照常全轉。
    if _is_mixed(text, out):
        return "".join(cc.convert(part) if _has_simplified(part, cc) else part for part in _CLAUSE.split(text))
    return out


# 用標點切成小段，標點本身也留著（引用的簡體標題通常自成一段）
_CLAUSE = re.compile(r"([\s，。！？；：、,.!?;:「」『』〈〉《》“”（）()\[\]｜|]+)")


def _has_simplified(part: str, cc) -> bool:
    """有「台灣字集裡沒有、轉了又會變」的字＝這一段是簡體。了、干、准、升這種兩邊都有的字不算。"""
    for ch in part:
        if "\u4e00" <= ch <= "\u9fff" and cc.convert(ch) != ch:
            try:
                ch.encode("big5")
            except UnicodeEncodeError:
                return True
    return False


_KEEP_IN_TRADITIONAL = frozenset("只台")          # 判斷「原文是不是以繁體為主」時不算數的字
_T2S = None


def _is_mixed(text: str, converted: str) -> bool:
    """繁體專用字超過簡體專用字的四分之一＝繁體文章夾著簡體，不是整篇簡體。"""
    global _T2S
    if _T2S is None:
        try:
            import opencc  # type: ignore
            _T2S = opencc.OpenCC("t2s")
        except Exception:  # noqa: BLE001
            _T2S = False
    if not _T2S:
        return False
    simplified_only = sum(1 for a, b in zip(text, converted) if a != b and a not in _KEEP_IN_TRADITIONAL)
    traditional_only = sum(1 for a, b in zip(text, _T2S.convert(text)) if a != b)
    return traditional_only * 4 > simplified_only


def fix_mainland_text(text: str) -> Tuple[str, List[str]]:
    """繁化（簡→繁台灣）+ 大陸→台灣用語修正。回傳 (修正後字串, 修正訊息列表)。

    先用 OpenCC s2tw 把簡體字體強制轉成台灣繁體（最後防線），再跑詞表：跳過
    「／」歧義詞；當 found 是自身 repl 的子字串時 (算法 ⊂ 演算法)，用負向後查避免
    重複替換 (演算法 → 演演算法)。語境敏感詞不在表內，永不誤傷。
    """
    if not text:
        return text, []
    fixes: List[str] = []
    trad = to_traditional(text)
    if trad != text:
        fixes.append("[繁化] 簡體→台灣繁體")
        text = trad
    for found, repl, category in MAINLAND_TERMS:
        if "／" in repl or found not in text:
            continue  # 歧義 — 留給 audit 警告
        text, cnt = term_pattern(found, repl).subn(repl, text)
        if cnt:
            fixes.append(f"[TW:{category}]『{found}』×{cnt}→『{repl}』")
    return text, fixes
