"""故事組（2026-12-10 主編：要有陪伴感與思考的摩擦力）。

不寫死故事清單，每篇從這篇的問題出發，跨領域（歷史、自然、文學電影、研究實驗、運動、
其他產業、日常）找結構相似的真實故事，經程式核對原文後再交給寫手一起咀嚼。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from collections import Counter
from dataclasses import asdict, dataclass
from datetime import date
from pathlib import Path
from typing import Any, Callable

from substack_radar import source_tier
from substack_radar.fact_audit import _norm, coverage, loads_lenient
from substack_radar.research_teams import (
    _call_search,
    _default_chat,
    _default_fetch,
    _domain_of,
    _find_quote_spans,
    _numbers_in_quote,
    _speaker_near_quote,
)

REPO = Path(__file__).resolve().parents[1]
CACHE_DIR = REPO / "data" / "team_cache" / "stories"
KINDS = ("歷史", "自然", "文學電影", "研究實驗", "運動", "其他產業", "日常")
MAX_DIRECTIONS = 6
MAX_CARDS_FOR_WRITER = 3
MAX_D_TIER_CARDS = 1
NEAR_CHARS = 400          # 人物或作品必須出現在引句前後 400 字以內
MAX_PAGES_PER_DOMAIN = 2

_MAX_PAGE_CHARS = 12000
_MIN_PAGE_CHARS = 300
_TIER_RANK = {"A": 0, "B": 1, "C": 2, "D": 3}
# 同一等級裡，讀者查得到、比較可信的地方排前面（2026-12-10 實測：卡片出自不知名的工具站）
_REPUTABLE = ("wikipedia.org", ".edu", "nature.com", "science.org", "britannica.com", "gutenberg.org", "jstor.org",
              "nih.gov", "apa.org", "hbr.org", "theguardian.com", "bbc.", "npr.org", "nytimes.com", "economist.com",
              "newyorker.com", "theatlantic.com", "smithsonianmag.com", "scientificamerican.com")


def _source_rank(card) -> tuple[int, int]:
    host = (card.domain or "").lower()
    return (_TIER_RANK.get(card.tier, 4), 0 if any(r in host for r in _REPUTABLE) else 1)

_KIND_ALIASES: dict[str, str] = {
    "歷史": "歷史",
    "history": "歷史",
    "歷史事件": "歷史",
    "自然": "自然",
    "nature": "自然",
    "自然現象": "自然",
    "生物": "自然",
    "文學電影": "文學電影",
    "literature": "文學電影",
    "film": "文學電影",
    "movie": "文學電影",
    "book": "文學電影",
    "documentary": "文學電影",
    "電影": "文學電影",
    "書": "文學電影",
    "紀錄片": "文學電影",
    "小說": "文學電影",
    "研究實驗": "研究實驗",
    "research": "研究實驗",
    "study": "研究實驗",
    "experiment": "研究實驗",
    "研究": "研究實驗",
    "實驗": "研究實驗",
    "運動": "運動",
    "sport": "運動",
    "sports": "運動",
    "體育": "運動",
    "其他產業": "其他產業",
    "industry": "其他產業",
    "business": "其他產業",
    "產業": "其他產業",
    "商業": "其他產業",
    "日常": "日常",
    "daily": "日常",
    "everyday": "日常",
    "生活": "日常",
}

BRAINSTORM_PROMPT = """你是一位很會說故事的作家的研究助理。這篇文章要陪讀者想的問題是：
「{question}」
（背景：{context}）

請舉一反三：想 4–6 個「結構相似」的真實故事方向，讓作者可以拿來跟讀者一起咀嚼。
方向要跨領域：歷史事件、自然現象、書或電影或紀錄片、心理學或社會科學研究、運動、別的產業、日常生活；同一個領域最多兩個。
每個方向寫：
- 領域：只能是 歷史／自然／文學電影／研究實驗／運動／其他產業／日常
- 結構：這個故事跟本文問題相似的「結構」是什麼（一句話）
- 查詢：拿去搜尋引擎找得到可靠出處的一句查詢（英文或中文，寫出人名、作品名或研究名）
只寫你相信真實存在、查得到的故事；不確定就不要寫。
只輸出 JSON：{{"directions": [{{"領域": "", "結構": "", "查詢": ""}}]}}"""

CARD_PROMPT = """你是研究助理（故事組）。只讀下面這頁原文，找出能陪讀者想「{question}」的真實故事，最多 2 個。
我們在找的結構：
{directions}

規則：
- 「引句」必須從原文一字不差複製（1～3 句，最多 500 字元），而且要能證明故事的關鍵事實。
- 「人物或作品」照原文拼寫，必須出現在引句前後附近。
- 「故事」用 2～3 句繁體中文說清楚誰、在什麼處境、做了什麼、結果如何；不能超出原文；故事裡的每個阿拉伯數字都必須在引句裡找得到。
- 「像」：這個故事跟本文問題哪裡像（一句）。
- 「不像」：哪裡不像、拿來類比要小心的地方（一句）。這是思考的摩擦力，一定要寫。
- 「投射」：讀者會在故事裡的哪個時刻看見自己（一句）。
- 「領域」只能是：歷史／自然／文學電影／研究實驗／運動／其他產業／日常。
- 這頁沒有合適的真實故事就回 {{"stories": []}}，不要硬湊或捏造。
只輸出 JSON：{{"stories": [{{"領域": "", "人物或作品": "", "故事": "", "引句": "", "像": "", "不像": "", "投射": ""}}]}}

=== 網頁原文（{url}）===
{chunk}"""


@dataclass
class StoryCard:
    kind: str
    who: str
    story: str
    quote: str
    likeness: str
    unlike: str
    projection: str
    url: str
    domain: str
    tier: str


@dataclass
class StoryReport:
    question: str
    directions: list   # [{"領域","結構","查詢"}]
    cards: list        # list[StoryCard]
    rejected: list     # [{"url":..., "reason":...}]
    met: bool          # 至少一張卡


def normalize_kind(raw: Any) -> str:
    """將領域名稱正規化為 KINDS 之一，認不得回空字串。"""
    s = str(raw or "").strip()
    if not s:
        return ""
    return _KIND_ALIASES.get(s.lower(), _KIND_ALIASES.get(s, ""))


def _parse_json_dict(raw: Any) -> dict:
    from src.llm_brain import _extract_json_blob

    text = str(raw or "").strip()
    if not text:
        return {}
    blob = _extract_json_blob(text)
    if blob:
        try:
            data = json.loads(blob, strict=False)
            if isinstance(data, dict):
                return data
        except ValueError:
            pass
    data = loads_lenient(text)
    return data if isinstance(data, dict) else {}


def _who_near_quote(who: str, page_text: str, spans: list[tuple[int, int]]) -> bool:
    if not spans:
        return False
    if NEAR_CHARS == 400:
        return _speaker_near_quote(who, page_text, spans)
    for start, end in spans:
        window = page_text[max(0, start - NEAR_CHARS) : min(len(page_text), end + NEAR_CHARS)]
        if _speaker_near_quote(who, window, [(0, len(window))]):
            return True
    return False


def brainstorm(question: str, context: str = "", *, chat: Callable | None = None) -> list[dict]:
    """從問題出發，請模型舉一反三提出跨領域故事方向。"""
    chat_fn = chat or _default_chat
    prompt = BRAINSTORM_PROMPT.format(question=question, context=context)
    resp = chat_fn(prompt)
    raw_out = resp[0] if isinstance(resp, tuple) else resp
    data = _parse_json_dict(raw_out)
    items = data.get("directions")
    if not isinstance(items, list):
        return []

    out: list[dict] = []
    seen_queries: set[str] = set()
    kind_counts: Counter[str] = Counter()

    for item in items:
        if len(out) >= MAX_DIRECTIONS:
            break
        if not isinstance(item, dict):
            continue
        kind = normalize_kind(item.get("領域"))
        structure = str(item.get("結構") or "").strip()
        query = str(item.get("查詢") or "").strip()
        if not kind or not structure or not query:
            continue
        q_key = re.sub(r"\s+", " ", query).lower()
        if q_key in seen_queries:
            continue
        if kind_counts[kind] >= 2:
            continue
        seen_queries.add(q_key)
        kind_counts[kind] += 1
        out.append({"領域": kind, "結構": structure, "查詢": query})

    return out


def verify_story(raw: dict, page_text: str, url: str) -> tuple[StoryCard | None, str]:
    """程式驗證單張故事卡，依序檢查五項規則。"""
    if not isinstance(raw, dict):
        return None, "空白"

    raw_kind = str(raw.get("領域") or "").strip()
    who = str(raw.get("人物或作品") or "").strip()
    story = str(raw.get("故事") or "").strip()
    quote = str(raw.get("引句") or "").strip()
    likeness = str(raw.get("像") or "").strip()
    unlike = str(raw.get("不像") or "").strip()
    projection = str(raw.get("投射") or "").strip()

    if not all((raw_kind, who, story, quote, likeness, unlike, projection)):
        return None, "空白"

    kind = normalize_kind(raw_kind)
    if not kind:
        return None, "領域不符"

    page = str(page_text or "")
    if len(_norm(quote)) < 10 or coverage(quote, _norm(page)) < 0.9:
        return None, "引句不在原文"

    spans = _find_quote_spans(quote, page)
    if not _who_near_quote(who, page, spans):
        return None, "人物不在引句附近"

    if not _numbers_in_quote([story, likeness, unlike, projection], quote):
        return None, "數字不在引句"

    return (
        StoryCard(
            kind=kind,
            who=who,
            story=story,
            quote=quote[:500],
            likeness=likeness,
            unlike=unlike,
            projection=projection,
            url=url,
            domain=_domain_of(url),
            tier=source_tier.tier(url),
        ),
        "",
    )


def _iso_week(today: date | None = None) -> str:
    iso_year, iso_week, _ = (today or date.today()).isocalendar()
    return f"{iso_year}-W{iso_week:02d}"


def _cache_path(cache_dir: Path | str | None, question: str, today: date | None = None) -> Path | None:
    if cache_dir is None:
        return None
    digest = hashlib.sha1(str(question or "").encode("utf-8")).hexdigest()[:10]
    return Path(cache_dir) / f"{_iso_week(today)}_{digest}.json"


def _load_cache(path: Path | None) -> StoryReport | None:
    if path is None or not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        cards = [StoryCard(**c) for c in data.get("cards", [])]
        return StoryReport(
            question=str(data.get("question") or ""),
            directions=list(data.get("directions") or []),
            cards=cards,
            rejected=list(data.get("rejected") or []),
            met=bool(data.get("met")),
        )
    except Exception:  # noqa: BLE001
        return None


def _save_cache(path: Path | None, report: StoryReport) -> None:
    if path is None:
        return
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "question": report.question,
            "directions": report.directions,
            "cards": [asdict(c) for c in report.cards],
            "rejected": report.rejected,
            "met": report.met,
        }
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass


def _select_cards(cards: list[StoryCard]) -> list[StoryCard]:
    best_by_who: dict[str, StoryCard] = {}
    for card in cards:
        key = card.who.strip().lower()
        prev = best_by_who.get(key)
        if prev is None or _source_rank(card) < _source_rank(prev):
            best_by_who[key] = card

    ordered = sorted(best_by_who.values(), key=_source_rank)
    selected: list[StoryCard] = []
    used_urls: set[str] = set()
    d_count = 0
    for card in ordered:
        if len(selected) >= MAX_CARDS_FOR_WRITER:
            break
        if card.url in used_urls:        # 同一頁最多一張，故事才會多樣
            continue
        if card.tier == "D":
            if d_count >= MAX_D_TIER_CARDS:
                continue
            d_count += 1
        selected.append(card)
        used_urls.add(card.url)
    return selected


def run_stories(
    question: str,
    context: str = "",
    *,
    chat: Callable | None = None,
    search: Callable | None = None,
    fetch: Callable | None = None,
    cache_dir: Path | str | None = CACHE_DIR,
    max_pages: int = 6,
    max_chats: int = 8,
    today: date | None = None,
) -> StoryReport:
    """執行故事組：快取 → 發想方向 → 搜尋 → 抓頁交卡 → 程式驗證 → 選卡存快取。"""
    cpath = _cache_path(cache_dir, question, today=today)
    cached = _load_cache(cpath)
    if cached is not None:
        return cached

    chat_fn = chat or _default_chat
    fetch_fn = fetch or _default_fetch
    rejected: list[dict] = []

    if max_chats <= 0:
        return StoryReport(question=question, directions=[], cards=[], rejected=rejected, met=False)

    directions = brainstorm(question, context, chat=chat_fn)
    chat_calls = 1

    if not directions:
        return StoryReport(question=question, directions=[], cards=[], rejected=rejected, met=False)

    queries = [d["查詢"] for d in directions]
    try:
        if search is None:
            # 相關性要拿「查詢裡的人名、作品名」來比，不能拿本文的問題：故事來自別的領域，
            # 用「年輕人為什麼這麼急」去過濾 Stouffer 的英文頁面會全部被丟掉（2026-12-10 稽核抓到）。
            candidates = _call_search(None, queries, " ".join(queries))
        else:
            candidates = list(search(queries, question) or [])
    except Exception as exc:  # noqa: BLE001
        rejected.append({"url": "", "reason": f"搜尋失敗：{exc}"})
        candidates = []

    # 每個方向輪流先拿一頁（搜尋結果照分數排，前幾頁常擠在一兩個方向；2026-12-10 實測 6 個方向只驗到 1 張）
    by_query: dict[Any, list] = {}
    for cand in candidates:
        key = cand.get("query_index") if isinstance(cand, dict) else None
        by_query.setdefault(key, []).append(cand)
    if len(by_query) > 1:
        lanes = list(by_query.values())
        candidates = [lane[i] for i in range(max(len(x) for x in lanes)) for lane in lanes if i < len(lane)]

    directions_text = "\n".join(f"- 【{d['領域']}】{d['結構']}" for d in directions)
    seen_urls: set[str] = set()
    pages_per_domain: Counter[str] = Counter()
    pages_fetched = 0
    verified: list[StoryCard] = []

    for cand in candidates:
        if pages_fetched >= max_pages or chat_calls >= max_chats:
            break
        if not isinstance(cand, dict):
            continue
        url = str(cand.get("url") or "").strip()
        if not url or url in seen_urls:
            continue
        domain = _domain_of(url)
        if pages_per_domain[domain] >= MAX_PAGES_PER_DOMAIN:
            continue

        seen_urls.add(url)
        pages_per_domain[domain] += 1
        pages_fetched += 1

        try:
            page_text = (fetch_fn(url) or "").strip()
        except Exception as exc:  # noqa: BLE001
            rejected.append({"url": url, "reason": f"抓頁失敗：{exc}"})
            continue
        if len(page_text) < _MIN_PAGE_CHARS:
            continue

        chunk = page_text[:_MAX_PAGE_CHARS]
        prompt = CARD_PROMPT.format(
            question=question,
            directions=directions_text,
            url=url,
            chunk=chunk,
        )
        chat_calls += 1
        try:
            resp = chat_fn(prompt)
            raw_out = resp[0] if isinstance(resp, tuple) else resp
        except Exception as exc:  # noqa: BLE001
            rejected.append({"url": url, "reason": f"模型失敗：{exc}"})
            continue

        data = _parse_json_dict(raw_out)
        stories = data.get("stories")
        if not isinstance(stories, list):
            continue

        for raw_card in stories:
            card, reason = verify_story(raw_card, chunk, url)
            if card is None:
                rejected.append({"url": url, "reason": reason})
            else:
                verified.append(card)

    selected = _select_cards(verified)
    report = StoryReport(
        question=question,
        directions=directions,
        cards=selected,
        rejected=rejected,
        met=len(selected) >= 1,
    )
    if report.met:      # 沒找到就不存：模型或搜尋一時掛掉，下次重跑還能再找（2026-12-10 稽核）
        _save_cache(cpath, report)
    return report


def stories_md(report: StoryReport | None) -> str:
    """產出給寫手看的故事卡與咀嚼方法區塊。"""
    if report is None or not report.cards:
        return ""
    lines = [
        "===== 可以一起咀嚼的故事（故事組找的，程式核對過原文；不一定要用）=====",
        "怎麼用（2026-12-10 主編：要有陪伴感和思考的摩擦力）：",
        "- 挑一個最能陪讀者想的故事，先把故事說好（誰、在什麼處境、做了什麼），再一起咀嚼：它跟我們的問題哪裡像、哪裡不像、讀者會在哪裡看見自己。",
        "- 故事是類比，不是證據：只寫卡片裡有的事，不加數字、不加台詞；第一次提到時點名出處。",
        "- 沒有合適的就不用，不要硬塞；一篇最多用兩個。",
    ]
    for idx, c in enumerate(report.cards[:MAX_CARDS_FOR_WRITER], start=1):
        lines.append(
            f"{idx}. 【{c.kind}】{c.who}：{c.story}｜像：{c.likeness}｜不像：{c.unlike}"
            f"｜讀者會看見自己：{c.projection}｜“{c.quote}”｜{c.url}（{c.tier} 級）"
        )
    return "\n".join(lines)


def _card_to_source(card: StoryCard) -> dict | None:
    from substack_radar.editorial_research import MAX_EXCERPT_CHARS, MIN_EXCERPT_CHARS, ResearchSource

    excerpt = f"{card.story}\n{card.quote}"
    if len(re.sub(r"\s+", " ", excerpt).strip()) < MIN_EXCERPT_CHARS:
        excerpt = f"{excerpt}\n像：{card.likeness}｜不像：{card.unlike}｜投射：{card.projection}"
    if len(re.sub(r"\s+", " ", excerpt).strip()) < MIN_EXCERPT_CHARS:
        return None
    excerpt = excerpt[:MAX_EXCERPT_CHARS]
    item = {
        "title": f"{card.who}（{card.domain}）"[:240],
        "url": card.url,
        "publisher": card.domain,
        "excerpt": excerpt,
        "evidence_role": "analysis",
    }
    try:
        ResearchSource.model_validate(item)
    except Exception:  # noqa: BLE001
        return None
    return item


def as_research_sources(report: StoryReport | None) -> list[dict]:
    """將故事卡轉成可通過 ResearchSource 驗證的取材字典列表（同網址只留一筆）。"""
    if report is None or not report.cards:
        return []
    out: list[dict] = []
    seen_urls: set[str] = set()
    for card in report.cards:
        if card.url in seen_urls:
            continue
        src = _card_to_source(card)
        if src is None:
            continue
        seen_urls.add(card.url)
        out.append(src)
    return out


def _is_who_mentioned(who: str, body_lower: str) -> bool:
    w = (who or "").strip().lower()
    if not w:
        return False
    if w in body_lower:
        return True
    parts = w.split()
    if len(parts) >= 2 and parts[-1] and parts[-1] in body_lower:
        return True
    return False


def cited_sources(report: StoryReport | None, body: str) -> list[dict]:
    """只回人物或作品的全名或姓氏出現在正文裡的故事來源。"""
    if report is None or not report.cards or not body:
        return []
    body_lower = str(body).lower()
    mentioned_urls: set[str] = set()
    for card in report.cards:
        if _is_who_mentioned(card.who, body_lower):
            mentioned_urls.add(card.url)
    if not mentioned_urls:
        return []
    return [src for src in as_research_sources(report) if src["url"] in mentioned_urls]


def brief_for(
    question: str,
    context: str = "",
    *,
    runner: Callable | None = None,
) -> tuple[str, StoryReport | None]:
    """寫稿流程入口：關掉時或任何失敗都回 ('', None)，絕不擋稿。"""
    if os.getenv("SUBSTACK_STORY_TEAM", "1").strip() == "0":
        return "", None
    fn = runner or run_stories
    try:
        report = fn(question, context)
        if report and report.cards:
            names = "、".join(c.who for c in report.cards)
            print(f"[StoryTeam] 找到 {len(report.cards)} 個故事：{names}")
            return stories_md(report), report
        return "", report
    except Exception as exc:  # noqa: BLE001
        print(f"[StoryTeam] ⚠️ 故事組略過：{exc}")
        return "", None
