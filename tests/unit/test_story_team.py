"""故事組（2026-12-10 主編：要有陪伴感與思考的摩擦力；找例子不寫死，讓寫手舉一反三、反覆咀嚼）。

守住：引句一字不差在原文、人物在引句附近、數字只能出自引句、一定要寫「不像」；每篇自己想方向；
寫手看到的是「怎麼咀嚼」的做法加上驗證過的卡；任何失敗都不擋稿。測資全是假的。"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from substack_radar import story_team as st

URL = "https://example.org/stouffer"
PAGE = (
    "In The American Soldier (1949), Samuel Stouffer and colleagues reported a puzzle about morale. "
    "Soldiers in the Military Police, where promotions were rare, were more satisfied with promotion chances "
    "than men in the Army Air Forces, where promotions were frequent. "
    "Robert Merton later used the finding to explain relative deprivation and reference groups. "
) * 3

GOOD = {
    "領域": "研究",
    "人物或作品": "Samuel Stouffer",
    "故事": "二戰時 Stouffer 的研究發現，升遷少的憲兵，反而比升遷多的航空兵更滿意自己的升遷機會。",
    "引句": "Soldiers in the Military Police, where promotions were rare, were more satisfied with promotion "
            "chances than men in the Army Air Forces, where promotions were frequent.",
    "像": "身邊的人升得越快，沒升的人越難受。",
    "不像": "軍隊的升遷有明確階級，職場的比較對象模糊得多。",
    "投射": "看到同期同事升官的那一天。",
}


def _directions(*items):
    return json.dumps({"directions": [{"領域": k, "結構": s, "查詢": q} for k, s, q in items]}, ensure_ascii=False)


def test_normalize_kind_maps_aliases_and_rejects_unknown():
    assert st.normalize_kind("research") == "研究實驗"
    assert st.normalize_kind("電影") == "文學電影"
    assert st.normalize_kind("History") == "歷史"
    assert st.normalize_kind("自然") == "自然"
    assert st.normalize_kind("宇宙論") == ""
    assert set(st.KINDS) == {"歷史", "自然", "文學電影", "研究實驗", "運動", "其他產業", "日常"}


def test_verify_accepts_a_grounded_story():
    card, why = st.verify_story(GOOD, PAGE, URL)
    assert why == "" and card is not None
    assert card.kind == "研究實驗" and card.who == "Samuel Stouffer"
    assert card.domain == "example.org" and card.tier in {"A", "B", "C", "D"}
    assert card.unlike and card.projection and card.likeness


@pytest.mark.parametrize("patch, reason", [
    ({"引句": "Soldiers loved every single promotion they ever received in the war."}, "引句不在原文"),
    ({"人物或作品": "Daniel Kahneman"}, "人物不在引句附近"),
    ({"故事": "1949 年 Stouffer 的研究發現，升遷少的憲兵反而比較滿意。"}, "數字不在引句"),   # 1949 在頁面上，不在引句裡
    ({"不像": ""}, "空白"),
    ({"領域": "宇宙論"}, "領域不符"),
])
def test_verify_rejects_what_would_put_fiction_in_front_of_readers(patch, reason):
    card, why = st.verify_story({**GOOD, **patch}, PAGE, URL)
    assert card is None and why == reason


def test_brainstorm_is_per_article_diverse_and_capped():
    raw = _directions(
        ("研究", "看得到別人升遷，會更不滿", "Stouffer American Soldier relative deprivation"),
        ("研究", "比較對象決定幸福感", "reference group theory Merton"),
        ("研究", "第三個研究方向", "hedonic treadmill Brickman 1978"),
        ("紀錄片", "起跑線決定一生？", "Up series documentary Michael Apted"),
        ("自然", "長得慢的樹比較耐", "slow growing trees wood density"),
        ("運動", "早熟的選手", "relative age effect hockey birth month"),
        ("歷史", "", "空結構要丟掉"),
        ("日常", "沒有查詢要丟掉", ""),
        ("其他產業", "重複的查詢", "Stouffer American Soldier relative deprivation"),
    )
    prompts = []
    dirs = st.brainstorm("年輕人為什麼這麼急？", "部門聚餐聊到大繼承時代",
                         chat=lambda p: (prompts.append(p) or raw, "fake"))
    assert "年輕人為什麼這麼急？" in prompts[0]
    assert 1 <= len(dirs) <= st.MAX_DIRECTIONS
    kinds = [d["領域"] for d in dirs]
    assert all(k in st.KINDS for k in kinds)
    assert max(kinds.count(k) for k in set(kinds)) <= 2                 # 跨領域，不讓同一類霸佔
    assert all(d["結構"] and d["查詢"] for d in dirs)
    assert len({d["查詢"] for d in dirs}) == len(dirs)


def _fakes(card_replies):
    calls = {"chat": 0, "search": 0, "fetch": []}
    replies = iter([_directions(("研究", "看得到別人升遷，會更不滿", "Stouffer American Soldier"),
                                ("紀錄片", "起跑線決定一生？", "Up series Apted"))] + card_replies)

    def chat(prompt):
        calls["chat"] += 1
        return next(replies), "fake-model"

    def search(queries, *args, **kwargs):
        calls["search"] += 1
        return [{"url": URL, "title": "Stouffer"}, {"url": "https://example.net/other", "title": "Other"}]

    def fetch(url):
        calls["fetch"].append(url)
        return PAGE

    return calls, chat, search, fetch


def test_run_stories_end_to_end_keeps_only_verified_cards(tmp_path):
    bad = {**GOOD, "引句": "Soldiers loved every single promotion they ever received in the war."}
    calls, chat, search, fetch = _fakes([json.dumps({"stories": [GOOD]}, ensure_ascii=False),
                                         json.dumps({"stories": [bad]}, ensure_ascii=False)])
    rep = st.run_stories("年輕人為什麼這麼急？", "部門聚餐", chat=chat, search=search, fetch=fetch,
                         cache_dir=tmp_path)
    assert rep.met and len(rep.cards) == 1 and rep.cards[0].who == "Samuel Stouffer"
    assert any(r.get("reason") == "引句不在原文" for r in rep.rejected)
    assert len(rep.directions) == 2
    assert calls["chat"] <= 8 and calls["search"] >= 1


def test_same_question_same_week_reuses_the_cache(tmp_path):
    calls, chat, search, fetch = _fakes([json.dumps({"stories": [GOOD]}, ensure_ascii=False),
                                         json.dumps({"stories": []})])
    first = st.run_stories("年輕人為什麼這麼急？", chat=chat, search=search, fetch=fetch, cache_dir=tmp_path)

    def boom(*a, **k):
        raise AssertionError("快取命中時不該再叫模型、搜尋或抓網頁")

    again = st.run_stories("年輕人為什麼這麼急？", chat=boom, search=boom, fetch=boom, cache_dir=tmp_path)
    assert [c.who for c in again.cards] == [c.who for c in first.cards] == ["Samuel Stouffer"]


def test_writer_block_teaches_how_to_chew_and_lists_cards():
    card, _ = st.verify_story(GOOD, PAGE, URL)
    rep = st.StoryReport(question="年輕人為什麼這麼急？", directions=[], cards=[card], rejected=[], met=True)
    md = st.stories_md(rep)
    assert "可以一起咀嚼的故事" in md
    assert "哪裡像、哪裡不像、讀者會在哪裡看見自己" in md
    assert "故事是類比，不是證據" in md and "一篇最多用兩個" in md
    assert "Samuel Stouffer" in md and URL in md and "不像：" in md
    empty = st.StoryReport(question="q", directions=[], cards=[], rejected=[], met=False)
    assert st.stories_md(empty) == ""


def test_research_sources_are_valid_and_cited_sources_follow_the_article():
    from substack_radar.editorial_research import ResearchSource

    card, _ = st.verify_story(GOOD, PAGE, URL)
    rep = st.StoryReport(question="q", directions=[], cards=[card], rejected=[], met=True)
    sources = st.as_research_sources(rep)
    assert len(sources) == 1
    for s in sources:
        ResearchSource.model_validate(s)
    assert st.cited_sources(rep, "二戰時 Stouffer 做過一個研究……") == sources
    assert st.cited_sources(rep, "這篇沒有提到那個研究") == []
    assert st.cited_sources(None, "Stouffer") == []


def test_brief_for_never_blocks_the_article(monkeypatch):
    card, _ = st.verify_story(GOOD, PAGE, URL)
    ok = st.StoryReport(question="q", directions=[], cards=[card], rejected=[], met=True)

    monkeypatch.setenv("SUBSTACK_STORY_TEAM", "0")
    assert st.brief_for("q", runner=lambda *a, **k: pytest.fail("關掉時不該跑")) == ("", None)

    monkeypatch.setenv("SUBSTACK_STORY_TEAM", "1")

    def broken(*a, **k):
        raise RuntimeError("搜尋掛了")

    assert st.brief_for("q", runner=broken) == ("", None)
    md, rep = st.brief_for("q", "ctx", runner=lambda *a, **k: ok)
    assert rep is ok and "可以一起咀嚼的故事" in md


def test_writer_prompt_receives_the_story_brief(monkeypatch):
    from substack_radar import composer

    captured = {}

    class _Result:
        data = None
        raw_error = "fake"
        provider = ""
        model = ""

    async def fake_call_for_json(**kwargs):
        captured["prompt"] = kwargs["prompt"]
        return _Result()

    monkeypatch.setattr(composer, "call_for_json", fake_call_for_json)
    monkeypatch.setattr(composer, "_record_usage", lambda *a, **k: None)
    out = asyncio.run(composer.compose_substack_article(title="標題", content="內容", mode="morning",
                                                        story_brief="【故事卡測試區塊】"))
    assert out is None and "【故事卡測試區塊】" in captured["prompt"]


def test_compose_pipeline_is_wired():
    src = (Path(st.__file__).resolve().parent / "compose.py").read_text(encoding="utf-8")
    assert "story_team.brief_for(" in src
    assert "story_brief=story_brief" in src
    assert "story_team.cited_sources(" in src


# ---- 2026-12-10 稽核後補的四條（真網路試跑才抓到的問題）----

def test_empty_result_is_not_cached_so_a_rerun_can_try_again(tmp_path):
    calls = {"n": 0}

    def chat(prompt):
        calls["n"] += 1
        return '{"directions": []}', "fake"

    st.run_stories("Q?", chat=chat, search=lambda *a, **k: [], fetch=lambda u: PAGE, cache_dir=tmp_path)
    st.run_stories("Q?", chat=chat, search=lambda *a, **k: [], fetch=lambda u: PAGE, cache_dir=tmp_path)
    assert calls["n"] == 2 and not list(tmp_path.iterdir())


def test_default_search_judges_relevance_by_the_queries_not_the_article_question(monkeypatch, tmp_path):
    seen = {}

    def fake_call_search(search, queries, subject):
        seen["subject"] = subject
        return []

    monkeypatch.setattr(st, "_call_search", fake_call_search)
    st.run_stories("現在的年輕人為什麼這麼急？", chat=lambda p: (_directions(("研究", "x", "Stouffer American Soldier")), "m"),
                   fetch=lambda u: PAGE, cache_dir=tmp_path)
    assert seen["subject"] == "Stouffer American Soldier"


def test_each_direction_gets_a_page_before_any_gets_a_second(tmp_path):
    fetched = []
    cands = [{"url": f"https://a{i}.org/x", "query_index": 0} for i in range(3)] + \
            [{"url": f"https://b{i}.org/x", "query_index": 1} for i in range(2)]
    replies = iter([_directions(("研究", "x", "q1"), ("歷史", "y", "q2"))] + ['{"stories": []}'] * 10)
    st.run_stories("Q?", chat=lambda p: (next(replies), "m"), search=lambda *a, **k: cands,
                   fetch=lambda u: (fetched.append(u) or PAGE), cache_dir=tmp_path, max_pages=4)
    assert fetched == ["https://a0.org/x", "https://b0.org/x", "https://a1.org/x", "https://b1.org/x"]


def test_one_card_per_page_and_reputable_sources_first():
    wiki, _ = st.verify_story(GOOD, PAGE, "https://en.wikipedia.org/wiki/The_American_Soldier")
    odd, _ = st.verify_story({**GOOD, "人物或作品": "Robert Merton",
                              "引句": "Robert Merton later used the finding to explain relative deprivation and reference groups."},
                             PAGE, "https://random-tools.example.com/x")
    same_page, _ = st.verify_story({**GOOD, "人物或作品": "The American Soldier",
                                    "引句": "In The American Soldier (1949), Samuel Stouffer and colleagues reported a puzzle about morale."},
                                   PAGE, "https://random-tools.example.com/x")
    picked = st._select_cards([odd, same_page, wiki])
    assert picked[0].domain.endswith("wikipedia.org")
    assert len([c for c in picked if c.url == "https://random-tools.example.com/x"]) == 1
