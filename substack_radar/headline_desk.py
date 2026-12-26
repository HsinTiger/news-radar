"""標題台與 30 秒重點（2026-11-06，信哥要求以總編輯角度提升首次點閱率與每日黏著度）。

稽核迴圈結束、正文定稿之後才跑：
1. 標題：模型依定稿正文寫 5 個候選，自評一個最好的；程式再擋掉超過 15 字、有冒號、
   切斷英文單字的候選。全部不過就保留寫手原本的標題。
2. 30 秒看重點：三條，給只滑手機的讀者也有收穫；每條裡的數字必須在正文出現過，
   沒對上的那條丟掉，剩不到兩條就不放。（2026-12-10 起預設不放，見 compose.with_key_points）
3. 抓大放小（2026-12-19）：一節一行的「這篇怎麼想的」路線圖，和沒粗體那幾節各挑一句原文；
   把關和插入在 reading_layer。

模型掛了一律保留原樣，不能因為包裝環節失敗就掉稿。
"""
from __future__ import annotations

import json
import os
import re

TITLE_MAX = 20

# 標題寫法（2026-12-01 主編排序 C > B > A，配重照偏好）
STYLE_WEIGHTS = {"question": 0.5, "me": 0.3, "you": 0.2}
STYLE_LABEL = {"question": "直球問題", "me": "我做了一件事", "you": "如果你是"}
STYLE_OF_INDEX = ("question", "question", "question", "me", "me", "you")


def has_person(title: str) -> bool:
    """有「你」或「我」（「我們」不算）。2026-12-02 主編定案：直球問題一定要有。"""
    return bool(re.search(r"你|我(?!們)", title or ""))


def pick_style(seed: str) -> str:
    import hashlib
    import random

    rng = random.Random(int(hashlib.sha256(seed.encode()).hexdigest()[:12], 16))
    return rng.choices(list(STYLE_WEIGHTS), weights=list(STYLE_WEIGHTS.values()))[0]

_PROMPT = """你是一份中文電子報的資深總編輯，替下面這篇已定稿的文章做兩件事。
讀者是台灣的知識工作者、工程師、投資人。這份電子報是 Hsin 一個人的思考紀錄，標題要讀得出一個人在說話。

專欄：{column}
寫手原本的標題：{title}
副標：{subtitle}

【一】寫 6 個標題候選，依序三種寫法（2026-12-01 主編定案；中文 Substack 284 個頻道、5,702 篇的數據：
標題有「我」或「你」的讚數約多 13%，單純用問句沒有加分，放數字的約少一成）。
標題就是你傳訊息給朋友、說你寫了一篇什麼的那一句，越像平常講話越好。主編喜歡的是「你準備好面對超級武器了嗎？」「AI 把字都潤順了，你的經驗還值錢嗎？」這種；
不喜歡「AI 改字零成本，誰敢簽字？」這種，前後像兩張便條紙黏在一起，唸起來是斷的。
- 第 1–3 個「直球問題」：一句話問出這篇真正在回答的大問題，短、直接，**一定要有「你」或「我」**，問到一個人身上。
  例：「你花得少，就是過得差嗎？」「你的公司會輸給 AI 嗎？」「我還該相信綠燈嗎？」
  「你」「我」要在句子裡有作用（誰的錢、誰的工作、誰的決定），不要硬塞在句首。
- 第 4–5 個「我做了一件事」：第一人稱講一個具體的動作或改變，讓人好奇為什麼。
  例：「我把抖音、小紅書全卸載了」「我不再被消費降級的新聞嚇到了」「我不敢再看綠燈就簽字了」
  只能寫文章裡作者真的寫到的想法轉變或打算；文章沒寫過的親身動作（「我把刷卡都換算成工時」）不准編。
- 第 6 個「如果你是……」：點名讀者的處境，再問一個跟他切身相關的決定。
  例：「如果你不是富二代，該不該買房？」「如果你包月用 AI 助理，該擔心什麼？」
共同規則：
- 6–18 個字，一口氣讀完的一句話；要用逗號，後半句就要很自然地接上前半句。不要「拆完……才懂」「看完我才發現」這種交代過程的寫法。
- 最多一個比喻，最好沒有。不要「你以為……，其實……」「大家都在……，卻……」這種每篇都能套的對比。
- 可以有點刺：「會輸嗎」「該怕嗎」「你的命運」「代價」這類字可以用，但文章一定要撐得住，不誇大事實。
- 不放數字、股票代號、英文縮寫、【】。不用套路句型：「X 不只想賣 Y，它開始……」「買的不是 A，而是 B」「不是 X，是 Y」。
- 用常見的字，不用抽象詞（悖論、範式、本質、維度、賦能、敘事、機制……）：用字越簡單，點的人越多。
- 不要冒號、不要「｜」、不要節目名、不要問「你知道嗎」這類空問句；英文詞一律完整，不要截斷。
- 不要「震驚」「必看」「竟然」「99% 的人」這類標題黨字眼。
- 標題要講這篇的主線（寫手原本的標題在講的那件事），不能拿文中一個支線案例或細節當標題。
{recent}每種寫法裡把你認為點閱率最高的放在那一組第一個；best 填全部 6 個裡你最看好的序號（1–6）。

【二】寫「30 秒看重點」三條，每條 ≤40 字：
- 只滑到這裡就離開的讀者，也能帶走這篇最重要的三件事。
- 寫結論本身（誰、做了什麼、代表什麼），不寫「本文將…」，也不寫「尚未核實」「只是他的說法」這種查證紀錄。數字必須跟文章完全一致。

【三】寫一則 Substack Notes（站內動態，給還沒訂閱的人看），120–220 字：
- 像作者本人隨手發的一段話，不是廣告：先丟出文章裡最讓人意外的一個事實或一個問題，
  再用一兩句說為什麼值得想，最後一句留懸念。不要「歡迎訂閱」「點擊閱讀」，不要 hashtag、不要網址。
- 有判斷就說「我目前傾向……」，不要「我的判斷是：」這種標籤；也不要用「什麼條件下我會改這個判斷？」這類固定反問收尾。
- 只能用文章裡有的事實與數字。

【四】重寫小標。這篇目前的小標依序是：
{subheads}
把它們抄下來連著讀，要像一條路：每個小標是讀者讀到這裡會問的下一個問題，或那一節要一起看的事，
問句、直述句都可以，不必在小標就下結論（2026-12-21 主編：文章要順，不要像報告）。像報告章節的（「某某這條線」「綜合起來看」「最強反方」「我的判斷」
「查不到的部分」「接下來盯哪些訊號」）就改掉。
- 數量與順序不變（第 n 個對第 n 段），每個 8–20 個字，不要冒號。
- 不要每個都用「X，Y」同一種句型；不要用「那」「所以」開頭硬接上一個，也不要太口語（「扯得上嗎」）。
- 只能用該段已有的事實，不新增數字。原本就清楚的保留原樣。
- 文章沒有小標就回空陣列。

【五】重寫副標：一刀反差句，15–40 個字、一句話。
- 像榜首那篇的副標「市場在賣你安全感，你付出的卻是 30 年的選擇權。」：前半講大家以為的，後半一刀戳破，讀者讀完會想點開。
- 可以用「卻」「其實」「不是……而是……」做反差；不用寫「我原本以為……才發現……」的心路。
- 最多一個數字，而且要是文章裡有的；不重複標題的話；不放節目名、來賓名；不要冒號和「｜」。

【六】寫「這篇怎麼想的」路線圖（2026-12-19 主編：讓讀者抓大放小，先掃骨架，想深入再讀那一節）。
這篇有 {route_n} 個小標，就寫 {route_n} 行，第 n 行對應第 n 節。連起來讀，要看得出作者的想法怎麼走：
從開場那個問題或說法出發，被什麼推了一下、轉到哪裡，最後停在作者現在傾向哪邊，或還卡在哪裡。
- 每行 8–30 個字、一句話，寫那一節想到哪裡；不要照抄小標，也不要寫成重點整理、建議或結論清單。
- 最後一行不替讀者下結論，用作者自己的傾向或還沒想通的地方收。
- 只用那一節有的事實，數字要跟正文完全一致；不要冒號，不要箭頭、編號（程式會加），不要網址。
- 小標少於 3 個或多於 6 個，route 回空陣列。

【七】補粗體：每一節都要有一句粗體，讓只掃小標和粗體的讀者也跟得上。{bold_gaps}

只輸出 JSON：{{"titles": ["", "", "", "", "", ""], "best": 1, "key_points": ["", "", ""], "note": "", "subheads": [], "subtitle": "", "route": [], "bold": {{}}}}

【文章】
{body}"""


_TITLE_TICKER = re.compile(r"(?<![A-Za-z])[A-Z]{3,5}(?![A-Za-z])")
_TITLE_CLICHES = (
    re.compile(r"不只.{0,8}[，,].{0,4}(?:它)?開始"),
    re.compile(r"買的不是.{0,12}而是"),
    re.compile(r"不是.{1,14}[，,].{0,5}是"),
    re.compile(r"以為.{2,16}[，,].{0,3}其實"),
    re.compile(r"大家都在.{2,14}[，,].{0,3}卻"),
)


def title_ok(title: str) -> bool:
    t = (title or "").strip()
    n = len(re.sub(r"\s", "", t))
    if not (1 <= n <= TITLE_MAX):
        return False
    if re.search(r"[0-9]", t):
        return False
    if _TITLE_TICKER.search(t):
        return False
    if re.search(r"[：:｜|【】]", t):
        return False
    from substack_radar.line_break import choppy
    return not choppy(t) and not any(p.search(t) for p in _TITLE_CLICHES)


SUB_MIN, SUB_MAX = 15, 40   # 2026-12-01 主編選「一刀反差句」：短、不必第一人稱


def subtitle_ok(subtitle: str, body: str, title: str) -> bool:
    s = (subtitle or "").strip()
    n = len(re.sub(r"\s", "", s))
    if not (SUB_MIN <= n <= SUB_MAX):
        return False
    nums = re.findall(r"\d+(?:\.\d+)?", re.sub(r"(?<=\d),(?=\d{3})", "", s))
    if len(nums) > 1 or not (set(nums) <= _numbers(body)):
        return False
    if re.search(r"[：:｜|]", s) or re.search(r"https?://|www\.", s, re.I):
        return False
    t_clean = (title or "").strip()
    if t_clean and (t_clean in s or re.sub(r"\s+", "", t_clean) in re.sub(r"\s+", "", s)):
        return False
    return True


def _to_traditional(text: str) -> str:
    """閘道模型有時吐簡體（2026-11-06 試跑：「营收」「亿」）。用 s2tw 只換字形，
    不用 s2twp——那個會改詞（項目→專案，2026-10 吃過虧）。"""
    try:
        import opencc
        text = text or ""
        # 只有真的是簡體才轉：對繁體跑 s2tw 會把「只買」改成「隻買」、「簽」改成「籤」
        # （2026-11-11 那篇的 30 秒重點就這樣被改壞）。判斷方式：繁轉簡後幾乎沒變＝本來就是簡體。
        simplified = opencc.OpenCC("t2s").convert(text)
        changed = sum(a != b for a, b in zip(text, simplified))
        if changed > max(1, len(text) * 0.03):
            return text
        return opencc.OpenCC("s2tw").convert(text)
    except Exception:
        return text or ""


def pangu(text: str) -> str:
    """簡轉繁，中英文之間加空格（「AI代理」→「AI 代理」），跟正文寫法一致。"""
    text = _to_traditional(text)
    text = re.sub(r"([\u4e00-\u9fff])([A-Za-z0-9%$])", r"\1 \2", text or "")
    return re.sub(r"([A-Za-z0-9%])([\u4e00-\u9fff])", r"\1 \2", text)


def _numbers(text: str) -> set:
    # 千分位逗號不算差異：「2650 億」和正文的「2,650 億」是同一個數字
    return set(re.findall(r"\d+(?:\.\d+)?", re.sub(r"(?<=\d),(?=\d{3})", "", text or "")))


def grounded_points(points: list, body: str) -> list:
    body_nums = _numbers(body)
    out = []
    for p in points or []:
        p = re.sub(r"^\s*(?:[-•・*]|\d{1,2}[.、)])\s+", "", str(p)).strip()
        if not p or len(p) > 60:
            continue
        if not _numbers(p) <= body_nums:
            print(f"[HeadlineDesk] ⏭️ 重點裡的數字正文沒有，丟掉：{p[:40]}")
            continue
        from substack_radar.style_gate import _HEDGE, _PROCESS_LEAK
        if _HEDGE.search(p) or _PROCESS_LEAK.search(p):
            # 「影片視為轉折點，但尚未獨立核實」：只看重點的讀者帶走的是一句查證紀錄（2026-11-19）
            print(f"[HeadlineDesk] ⏭️ 重點寫成查證紀錄，丟掉：{p[:40]}")
            continue
        out.append(pangu(p))
    return out[:3]


_SUBHEAD = re.compile(r"^(#{2,3})[ \t]+(.+?)[ \t]*$", re.M)
# 2026-11-20：加上框架模板留下的章節名（「最強反方怎麼說」「研究包查不到的部分」「接下來盯哪三個訊號」）
_REPORT_WORDS = re.compile(r"這條線|綜合(?:起來|來看)|其他線索|小結|總結|最強反方|我的判斷|願意認錯|查不到|"
                           r"研究包|接下來(?:要)?盯|觀測指標|可能錯在哪")


def _terms(text: str) -> set:
    t = re.sub(r"\s", "", (text or "").lower())
    latin = set(re.findall(r"[a-z][a-z0-9]{1,}", t))
    cjk = {t[i:i + 2] for i in range(len(t) - 1) if re.fullmatch(r"[\u4e00-\u9fff]{2}", t[i:i + 2])}
    return latin | cjk


def on_topic(candidate: str, anchor: str) -> bool:
    """新標題至少要跟寫手的標題或副標共用一個詞（2026-11-17：一篇講 AI 自己改工具的文章，
    標題被換成文中支線案例「迪士尼撤回 10 億美元投資」）。寫手沒給標題時不擋。"""
    a = _terms(anchor)
    return not a or bool(_terms(candidate) & a)


def subhead_ok(text: str, body: str) -> bool:
    t = (text or "").strip()
    n = len(re.sub(r"\s", "", t))
    return (5 <= n <= 24 and not re.search(r"[：:｜|#\n]", t) and not _REPORT_WORDS.search(t)
            and not re.match(r"(?:那|所以)", t)        # 「那設局說到底多薄」：硬接上一個小標
            and _numbers(t) <= _numbers(body))


def apply_subheads(body: str, new_heads: list) -> tuple[str, int]:
    """把模型改寫的小標換進正文。數量對不上就整批不換；單一個不合格就保留那一個原樣。
    原本就合格的小標也不換（2026-11-20 試跑：「他說中國在表演，卻把中國當頭號對手」被改成
    「他前後的說法並不一致」，把主編剛改掉的誤讀又寫回去，還跟內文矛盾）。只換有毛病的：報告章節名、冒號、
    「那／所以」開頭、太長太短。回 (新正文, 換掉幾個)。只動 ## / ### 那一行，段落內容一個字都不碰。"""
    heads = _SUBHEAD.findall(body or "")
    if not heads or not isinstance(new_heads, list) or len(new_heads) != len(heads):
        return body, 0
    it = iter(new_heads)
    changed = 0

    def repl(m):
        nonlocal changed
        new = pangu(str(next(it) or "").strip().lstrip("#").strip())
        if new and new != m.group(2) and not subhead_ok(m.group(2), body) and subhead_ok(new, body):
            changed += 1
            return f"{m.group(1)} {new}"
        return m.group(0)

    return _SUBHEAD.sub(repl, body), changed


def polish(*, title: str, subtitle: str, body: str, column: str, chat=None, arm: str | None = None, recent=()) -> dict:
    """回 {"title": 新標題或 None, "subtitle": 新副標或 None, "key_points": [..], "title_arm": .., "title_style": ..}。chat(prompt)->str 可注入測試。

    標題實驗（2026-11-20，主編：張力要多少交給實驗數據決定）：每篇由 reader_signals.title_arm 抽「有張力／中性」
    其中一組，從那組的候選裡挑；那組沒有合格的才用另一組。title_style 記實際用上的那一組，每週報表拿去比讀者數。

    recent：最近用過的標題，提醒寫手別再用同一個句型（12 月有四篇都是「你的 X 扛得住 Y 嗎」）。"""
    if chat is None:
        # 包裝是寫作的活，跟寫稿同一個順序（Haiku 優先）。原本固定用閘道稽核模型，
        # 2026-11-16 實測一次要 617 秒；Haiku 不到一分鐘。
        from substack_radar.quality_loop import run_writer_text

        def chat(prompt):
            return run_writer_text(prompt, 600)[0]
    try:
        from src.llm_brain import _extract_json_blob

        heads = [h for _, h in _SUBHEAD.findall(body or "")]
        listed = "\n".join(f"{i}. {h}" for i, h in enumerate(heads, 1)) or "（沒有小標）"
        used = [str(r).split("｜")[0] for r in recent if r][-10:]
        prompt = _PROMPT.format(column=column or "—", title=title, subtitle=subtitle or "",
                                recent=f"- 最近用過的，句型別重複：{'、'.join(f'「{u}」' for u in used)}\n" if used else "",
                                subheads=listed, route_n=len(heads), bold_gaps=_bold_gap_request(body),
                                body=(body or "")[:14000])
        if os.getenv("SUBSTACK_ROUTE_MAP", "1") != "1":
            prompt = _drop_reading_layer(prompt)
        raw = chat(prompt)
        data = json.loads(_extract_json_blob(raw) or "{}")
    except Exception as exc:
        print(f"[HeadlineDesk] ⚠️ 標題台失敗，保留原標題、不放重點：{str(exc)[:100]}")
        return {"title": None, "key_points": [], "note": "", "body": body, "subheads_changed": 0,
                "title_arm": None, "title_style": None, "subtitle": None}

    titles = [pangu(str(t).strip()) for t in data.get("titles") or [] if str(t).strip()]
    try:
        best = int(data.get("best") or 1)
    except (TypeError, ValueError):
        best = 1
    from substack_radar.reader_signals import is_clickbait, title_complexity, title_style

    # 2026-12-01 主編定案：直球問題 > 我做了一件事 > 如果你是……，照偏好配重抽一種寫法；
    # 同一篇重跑抽到同一種。那種沒有合格的，就照偏好順序找下一種。
    style = arm if arm in STYLE_WEIGHTS else pick_style(f"{column}|{title}")
    def style_of(t):
        i = titles.index(t)
        return STYLE_OF_INDEX[i] if i < len(STYLE_OF_INDEX) else "question"
    best_t = titles[best - 1] if 1 <= best <= len(titles) else None
    anchor = f"{title} {subtitle}"
    usable = [t for t in titles if title_ok(t) and on_topic(t, anchor) and not is_clickbait(t)]
    chosen = None
    for st in [style] + [k for k in STYLE_WEIGHTS if k != style]:
        group = [t for t in usable if style_of(t) == st and (st != "question" or has_person(t))]
        if best_t in group:                       # 總編輯最看好的排前面；再挑用字最簡單的（穩定排序）
            group.remove(best_t)
            group.insert(0, best_t)
        group.sort(key=title_complexity)
        if group:
            chosen = group[0]
            break
    if chosen is None and usable:                 # 三種寫法都沒有合格的：寧可用沒有人稱的問句，也不退回舊標題
        chosen = min(usable, key=title_complexity)
        print("[HeadlineDesk] ⚠️ 沒有帶「你／我」的合格候選，這篇用沒有人稱的標題")
    for t in titles:
        mark = "✅" if t == chosen else ("❌" if t not in usable else "  ")
        print(f"[HeadlineDesk] 候選{mark}［{STYLE_LABEL[style_of(t)]}］{t}")
    print(f"[HeadlineDesk] 標題寫法：這篇抽到「{STYLE_LABEL[style]}」"
          + ("" if not chosen or style_of(chosen) == style else f"，但那組沒有合格的，改用「{STYLE_LABEL[style_of(chosen)]}」"))
    raw_sub = pangu(_to_traditional(str(data.get("subtitle") or "").strip())).strip()
    # 原副標已經合格就不換（2026-12-01：合格的「我擔心……」被換成更生硬的「我在意……因此拆解……」）
    # 2026-12-01 改成一刀反差句：新副標合格就換（舊的多半是「我原本以為……」長句）
    new_sub = raw_sub if raw_sub and subtitle_ok(raw_sub, body, chosen or title) else None
    if new_sub:
        print(f"[HeadlineDesk] 副標更換：{new_sub}")
    else:
        print("[HeadlineDesk] 副標未更換（未提供或不合格）")
    points = grounded_points(data.get("key_points") or [], body)
    if len(points) < 2:
        points = []
    note = pangu(str(data.get("note") or "").strip())
    if not (60 <= len(note) <= 400) or not _numbers(note) <= _numbers(body) or re.search(r"https?://|#\S", note):
        if note:
            print("[HeadlineDesk] ⏭️ Notes 草稿不合格（長度、數字或含網址），這篇不附")
        note = ""
    new_body, n_heads = apply_subheads(body, data.get("subheads") or [])
    if n_heads:
        for (_, a), (_, b) in zip(_SUBHEAD.findall(body), _SUBHEAD.findall(new_body)):
            if a != b:
                print(f"[HeadlineDesk] 小標：{a} → {b}")
    # 路線圖和補粗體由 reading_layer 在正文上把關、插入（compose 裡），這裡只把模型給的原樣交出去
    return {"title": chosen, "key_points": points, "note": note, "body": new_body, "subheads_changed": n_heads,
            "title_arm": (style_of(chosen) if chosen else style), "title_style": title_style(chosen) if chosen else None,
            "subtitle": new_sub, "route": data.get("route") or [], "bold": data.get("bold") or {}}


def _drop_reading_layer(prompt: str) -> str:
    """路線圖＋粗體關掉時（.env SUBSTACK_ROUTE_MAP=0），不再叫模型寫路線圖、挑粗體句：省字，也不會放進文章。"""
    a, b = prompt.find("【六】"), prompt.find("只輸出 JSON")
    if a < 0 or b < a:
        return prompt
    return prompt[:a] + "【六】【七】這篇不放路線圖、不補粗體：route 回空陣列，bold 回空物件。\n\n" + prompt[b:]


def _bold_gap_request(body: str) -> str:
    """告訴模型哪幾節還沒有粗體句（2026-12-19：12 月 27 篇只有 12 篇每節都有）。"""
    from substack_radar.reading_layer import bold_gaps

    gaps = bold_gaps(body)
    if not gaps:
        return "這篇每一節都已經有粗體句，bold 回空物件。"
    return ("下面這幾節還沒有粗體句：" + "、".join(f"第 {i} 節" for i in gaps) +
            "。每一節從那一節的正文挑一句最關鍵的話，一字不改照抄（含標點、不含連結），最好 60 個字以內；"
            "整句太長就挑那句裡最關鍵的半句（從逗號切開）。填進 bold，key 是節次，例如 {\"2\": \"那一句原文。\"}。")


def key_points_block(points: list) -> str:
    if not points:
        return ""
    return "**30 秒看重點**\n\n" + "\n".join(f"- {p}" for p in points) + "\n\n"
