"""FB 跟發線的確定性部分。每一條都對應一個「發出去才發現」會出事的情境。"""

import json
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from substack_radar import fb_follow
from substack_radar.fb_cards import LayoutError, key_amount, point_card, render_pair
from substack_radar.fb_follow import (
    Piece, SourceInfo, deterministic_issues, finalize, split_column,
)

ARTICLE = "毛利率 58% 連 4 季站上高檔，營收 1,200 億。Joe Hudson 說控制會召喚無助感。"


# ---------------- 圖卡：標題＋一句完整的話 ----------------

SAID = "天天用 AI 的人裡面，覺得自己薪水有變多的只有 38%"


def _render(tmp_path, hook="越拚命，為何越失控？", point="控制手段用得越多，最後越容易召喚無助感", figure=""):
    return render_pair(hook=hook, point=point, figure=figure, column="吹牛免稅", mode="podcast",
                       topic_category="other", title="越拚命，為何越失控", out_dir=tmp_path)


def test_two_cards_rendered_at_2_to_1(tmp_path):
    from PIL import Image
    paths = _render(tmp_path)
    assert [p.name for p in paths] == ["fb_card1.png", "fb_card2.png"]
    assert all(Image.open(p).size == (1600, 800) for p in paths)


def test_too_long_is_rejected_not_truncated(tmp_path):
    with pytest.raises(LayoutError):
        _render(tmp_path, hook="這是一個很長的標題" * 5)
    with pytest.raises(LayoutError):
        _render(tmp_path, point="這句話講太多件事了所以很長" * 5)
    with pytest.raises(LayoutError):
        _render(tmp_path, point="太短了")


def test_the_number_stays_in_the_sentence_and_turns_red():
    """2026-12-24 那張卡把「1%」抽出來放大，剩下「法說會都在喊 AI／量化出獲利影響的只有」，唸不通。"""
    def red(img):
        return sum(1 for r, g, b in img.crop((0, 60, 1600, 620)).getdata() if r > 170 and g < 110 and b < 90)
    assert red(point_card(SAID)) > 500 and red(point_card("控制手段用得越多，最後越容易召喚無助感")) == 0


@pytest.mark.parametrize("sentence, figure, want", [
    (SAID, "", "38%"),                                                    # 沒指定就標最後一個
    ("美國大公司有 70% 在講 AI，說得出賺多少的只有 1%", "70%", "70%"),      # 寫手指定的優先
    ("美國大公司有 70% 在講 AI，說得出賺多少的只有 1%", "89%", "1%"),       # 句子裡沒有的不算
    ("大家都在算 2027 年會不會出事", "", ""),                              # 年份不是重點
    ("大家都在算 2027 年會不會出事", "2027", ""),                          # 寫手指定年份也不標（2026-12-26 試跑）
    ("房貸多繳 7,725 元，一個月不到一餐聚餐的錢", "", "7,725 元"),
])
def test_which_number_is_highlighted(sentence, figure, want):
    assert key_amount(sentence, figure) == want


def test_old_line_marks_are_not_printed(tmp_path, monkeypatch):
    from substack_radar import fb_cards
    seen = []
    real = fb_cards._fit
    monkeypatch.setattr(fb_cards, "_fit", lambda d, text, **k: seen.append(text) or real(d, text, **k))
    _render(tmp_path, hook="越拚命，／為何越失控？", point="起跑線早就不一樣，／紀律換到的不是同一個終點")
    assert seen and not any("／" in s for s in seen)


def test_source_line_dropped_rather_than_overflowing(tmp_path):
    # 出處行放不下就不畫，不能因為它跑版
    long_show = "原始節目｜" + "Very Long Podcast Name That Cannot Fit" * 2
    _render(tmp_path)  # baseline
    render_pair(hook="越拚命，為何越失控？", point="控制手段用得越多，最後越容易召喚無助感", figure="", column="吹牛免稅",
                mode="podcast", topic_category="other", title="x", out_dir=tmp_path,
                source_options=(long_show,))


# ---------------- 貼文閘門 ----------------

def test_invented_number_is_flagged():
    issues = deterministic_issues("毛利率其實是 62%，" + "字" * 200, ARTICLE)
    assert any("62" in i for i in issues)


def test_numbers_from_article_pass():
    assert not [i for i in deterministic_issues("毛利率 58% 連 4 季，營收 1,200 億。" + "字" * 200, ARTICLE)
                if "數字" in i]


def test_fabricated_trade_is_flagged():
    issues = deterministic_issues("我去年買了一堆，" + "字" * 200, ARTICLE)
    assert any("交易經歷" in i for i in issues)


def test_markdown_and_url_flagged():
    # hashtag 改由 finalize 自動刪，不再退稿（見 test_writer_hashtags_are_stripped_not_rejected）
    issues = deterministic_issues("**重點** https://x.com " + "字" * 200, ARTICLE)
    assert len(issues) >= 2


def test_must_name_the_original_show():
    src = SourceInfo(kind="youtube", show="My First Million", url="https://youtu.be/x")
    assert any("My First Million" in i for i in deterministic_issues("字" * 260, ARTICLE, src))
    assert not any("原始節目" in i for i in
                   deterministic_issues("My First Million 這集" + "字" * 260, ARTICLE, src))


# ---------------- 連結與專欄 ----------------

def test_only_substack_cta_no_source_link():
    # 信哥 2026-09-20：FB 很擠，不附原始節目連結，只留訂閱 CTA
    src = SourceInfo(kind="youtube", show="All-In", url="https://youtube.com/watch?v=abc")
    text = finalize("內文", "吹牛免稅", "draft", None, src)
    assert "youtube.com" not in text and "hsin73.substack.com" in text and "訂閱" in text
    assert text.rstrip().endswith("#吹牛免稅 #主力爸爸我錯了")


def test_em_dash_replaced_and_tells_detected():
    text = finalize("講完——然後呢", "吹牛免稅", "draft", None)
    assert "——" not in text
    assert fb_follow.ai_tells("故事是這樣的：與其擔心不如") == ["故事是這樣的", "與其"]


def test_rules_ban_ai_openers():
    assert "故事是這樣的" in fb_follow.FB_RULES and "200 到 450 字" in fb_follow.FB_RULES
    # 2026-11-06：FB 是預告不是摘要——要停在懸念、不准用「欸」開頭
    assert "停在轉折前" in fb_follow.FB_RULES and "不要用「欸」開頭" in fb_follow.FB_RULES


def test_fb_post_opening_with_ei_is_sent_back():
    issues = fb_follow.deterministic_issues("欸，" + "內容很多。" * 40, "內容很多。")
    assert any("欸" in i for i in issues)


def test_separator_line_kept_but_inline_dash_replaced():
    out = fb_follow._humanize("哇，他卸任了\n\n———\n\n講完——然後呢")
    assert "\n———\n" in out and "講完，然後呢" in out


def test_published_post_links_to_article():
    text = finalize("內文", "賺錢有道", "published", "https://hsin73.substack.com/p/9ed")
    assert "/p/9ed" in text


def test_a_draft_is_never_called_the_full_version():
    """2026-12-26：12-24 兩則粉專貼文寫「完整版在 Substack」，文章其實還是草稿，讀者點過去找不到。"""
    from substack_radar import fb_cards
    for status, url in (("draft", None), ("draft", "https://hsin73.substack.com/p/x"), ("published", None)):
        text = finalize("內文", "Hsin選觀點", status, url)
        assert "完整版" not in text and "更多文章在 Substack" in text
    assert "完整版" not in fb_cards.CTA


def test_column_suffix_and_legacy_prefix():
    assert split_column("越拚命，為何越失控｜吹牛免稅") == ("吹牛免稅", "越拚命，為何越失控")
    assert split_column("賺錢有道｜台積電還能不能買？") == ("賺錢有道", "台積電還能不能買？")
    assert split_column("沒有專欄的標題") == ("", "沒有專欄的標題")


# ---------------- 挑稿 ----------------

def _mk(tmp_path, day, name, created, **meta):
    d = tmp_path / day / name
    d.mkdir(parents=True)
    (d / "Article_Full.md").write_text("x", encoding="utf-8")
    base = {"title": f"{name}｜吹牛免稅", "mode": "podcast", "created_at": created.isoformat(),
            "source": {"id": name}, "substack_draft_id": "1"}
    base.update(meta)
    (d / "metadata.json").write_text(json.dumps(base, ensure_ascii=False), encoding="utf-8")
    return d


def test_scan_respects_cooldown_dedupe_and_fact_fail(tmp_path, monkeypatch):
    monkeypatch.setattr(fb_follow, "DRAFTS_DIR", tmp_path)
    monkeypatch.setattr(fb_follow, "SINCE", "2026-09-01")
    now = datetime(2026, 9, 20, 12, 0)
    _mk(tmp_path, "2026-09-20", "fresh", now - timedelta(hours=1))                # 冷卻中
    _mk(tmp_path, "2026-09-19", "ok", now - timedelta(hours=20))                  # 可發
    _mk(tmp_path, "2026-09-19", "bad", now - timedelta(hours=20),
        audit_warnings=["[品質迴圈未通過] E1：假出處"])                            # 事實沒過
    _mk(tmp_path, "2026-09-18", "old_v", now - timedelta(hours=40), source={"ticker": "3034"})
    _mk(tmp_path, "2026-09-19", "new_v", now - timedelta(hours=18), source={"ticker": "3034"})
    _mk(tmp_path, "2026-09-02", "stale", now - timedelta(days=18))                 # 太舊
    got = [c.folder.name for c in fb_follow.scan(now=now, ledger={})]
    assert got == ["ok", "new_v"]


def test_already_posted_topic_not_reposted(tmp_path, monkeypatch):
    monkeypatch.setattr(fb_follow, "DRAFTS_DIR", tmp_path)
    monkeypatch.setattr(fb_follow, "SINCE", "2026-09-01")
    now = datetime(2026, 9, 20, 12, 0)
    _mk(tmp_path, "2026-09-19", "rerun", now - timedelta(hours=20), source={"ticker": "2330"})
    ledger = {"2026-09-18/first": {"status": "posted", "key": "company:2330"}}
    assert fb_follow.scan(now=now, ledger=ledger) == []


def test_deleted_draft_is_not_posted():
    class Api:
        def get_draft(self, _):
            raise Exception("APIError(code=404): Draft not found")
    cand = fb_follow.Candidate(folder=Path("x"), meta={}, created_at=datetime.now(),
                               column="吹牛免稅", headline="h", key="k", draft_id="123")
    assert fb_follow.remote_status(cand, api=Api()) == ("deleted", None)


def test_unknown_draft_id_is_not_posted():
    cand = fb_follow.Candidate(folder=Path("x"), meta={}, created_at=datetime.now(),
                               column="吹牛免稅", headline="h", key="k", draft_id=None)
    assert fb_follow.remote_status(cand, api=object())[0] == "unknown"


def test_opinion_about_others_is_not_a_fake_trade():
    assert not any("交易經歷" in i for i in deterministic_issues("我覺得公司買了太多設備，" + "字" * 200, ARTICLE))


def test_cn_numeral_in_article_counts_as_source():
    # 文章寫「十四小時」，貼文寫「14 小時」不是捏造
    assert not any("14" in i for i in deterministic_issues("每天工作 14 小時，" + "字" * 200, "工時長達十四小時"))


def test_source_duration_is_citable():
    src = SourceInfo(kind="youtube", show="My First Million", url="u", duration_s=5166)
    assert src.duration_text == "1 小時 26 分"
    post = "My First Million 這集 1 小時 26 分的訪談，" + "字" * 200
    assert not any("找不到" in i for i in deterministic_issues(post, ARTICLE, src))


def test_writer_outage_does_not_burn_attempts(tmp_path, monkeypatch):
    monkeypatch.setattr(fb_follow, "DRAFTS_DIR", tmp_path)
    monkeypatch.setattr(fb_follow, "LEDGER_PATH", tmp_path / ".fb_posted.json")
    folder = _mk(tmp_path, "2026-09-19", "x", datetime.now() - timedelta(hours=20))
    monkeypatch.setattr(fb_follow, "remote_status", lambda c: ("draft", None))
    def boom(_):
        raise RuntimeError("寫手鏈全部失敗：429")
    monkeypatch.setattr(fb_follow, "compose_post", boom)
    assert fb_follow.run(dry_run=False, only=str(folder)) == 2
    assert not (tmp_path / ".fb_posted.json").exists()


def test_unknown_english_name_is_flagged():
    art = "Joe Hudson 指導過 Sam Altman。"
    issues = deterministic_issues("McKinsey 報告說 Joe Hudson 很強，" + "字" * 200, art)
    assert any("McKinsey" in i for i in issues)
    assert not any("找不到：" in i and "Hudson" in i for i in issues)


def test_names_checked_word_by_word():
    art = "Sam Altman 的 OpenAI"
    assert not any("名字" in i for i in deterministic_issues("Sam Altman OpenAI 這件事，" + "字" * 200, art))


def test_compose_brief_names_column_and_fields():
    brief = fb_follow.compose_brief({"ticker": "3034", "title": "聯詠"}, "company")
    assert "fb_hook" in brief and "賺錢有道" in brief and "谷阿莫" in brief
    assert fb_follow.compose_brief({}, "unknown_mode") == ""


def test_writer_schema_never_rejects_article_over_missing_fb_fields():
    # FB 是附帶產物：模型漏寫 fb_* 不能讓整篇 Substack 作廢
    from substack_radar.composer import SubstackDraft
    d = SubstackDraft.model_validate({
        "title": "越拚命為何越失控", "subtitle": "一個高管教練的反直覺觀察與它的盲點",
        "seo_title": "t", "seo_description": "d", "tags": [], "body_markdown": "內文",
    })
    assert (d.fb_hook, d.fb_point, d.fb_figure, d.fb_post) == ("", "", "", "")


def test_sync_post_skips_when_writer_gave_no_fb_version(tmp_path, monkeypatch):
    from types import SimpleNamespace
    monkeypatch.setattr(fb_follow, "DRAFTS_DIR", tmp_path)
    monkeypatch.setattr(fb_follow, "LEDGER_PATH", tmp_path / "l.json")
    folder = _mk(tmp_path, "2026-09-20", "x", datetime.now())
    empty = SimpleNamespace(fb_hook="", fb_point="", fb_figure="", fb_post="")
    assert fb_follow.post_with_draft(folder, empty) == "skipped"


def test_sync_post_blocked_when_substack_fact_audit_failed(tmp_path, monkeypatch):
    from types import SimpleNamespace
    monkeypatch.setattr(fb_follow, "DRAFTS_DIR", tmp_path)
    monkeypatch.setattr(fb_follow, "LEDGER_PATH", tmp_path / "l.json")
    folder = _mk(tmp_path, "2026-09-20", "x", datetime.now(),
                 audit_warnings=["[品質迴圈未通過] E1：假出處"])
    piece = SimpleNamespace(fb_hook="鉤子", fb_point="重點", fb_figure="", fb_post="內文")
    assert fb_follow.post_with_draft(folder, piece) == "skipped"


def test_own_platform_names_are_not_flagged():
    assert not any("名字" in i for i in deterministic_issues("完整版在 Substack，" + "字" * 200, ARTICLE))


def test_sync_post_accepts_relative_folder(tmp_path, monkeypatch):
    from types import SimpleNamespace
    monkeypatch.setattr(fb_follow, "DRAFTS_DIR", tmp_path)
    monkeypatch.setattr(fb_follow, "LEDGER_PATH", tmp_path / "l.json")
    folder = _mk(tmp_path, "2026-09-20", "x", datetime.now())
    monkeypatch.chdir(tmp_path)
    empty = SimpleNamespace(fb_hook="", fb_point="", fb_figure="", fb_post="")
    assert fb_follow.post_with_draft(Path("2026-09-20/x"), empty) == "skipped"


def test_stale_fb_version_is_rewritten_from_the_audited_article(tmp_path, monkeypatch):
    """稽核砍掉的數字若留在 FB 版，要用最終文章重寫（2026-09-20 波音：472、541）。"""
    from types import SimpleNamespace
    monkeypatch.setattr(fb_follow, "DRAFTS_DIR", tmp_path)
    monkeypatch.setattr(fb_follow, "LEDGER_PATH", tmp_path / "l.json")
    monkeypatch.delenv("FB_FOLLOW_LIVE", raising=False)
    folder = _mk(tmp_path, "2026-09-20", "x", datetime.now())
    (folder / "Article_Full.md").write_text("營收 100 億，毛利率 38%。", encoding="utf-8")
    good = Piece(hook="好鉤子／兩行", point="重點句／第二行", figure="",
                 post="營收 100 億，毛利率 38%。" + "字" * 200)
    monkeypatch.setattr(fb_follow, "_write", lambda _p: (good, "claude CLI"))
    monkeypatch.setattr(fb_follow, "card_issues", lambda *a, **k: [])
    stale = SimpleNamespace(fb_hook="鉤子／兩行", fb_point="重點／兩行", fb_figure="",
                            fb_post="營收 472 億（稽核已刪）" + "字" * 200)
    assert fb_follow.post_with_draft(folder, stale) == "queued"
    assert "100 億" in (folder / "fb_post.txt").read_text()


def test_agy_is_skipped_for_the_rest_of_the_process_once_quota_is_gone(monkeypatch):
    """五個模型共用一份額度：第一次 429 之後每輪再試一遍 ＝ 每輪白等 5 分鐘。"""
    from substack_radar import quality_loop as q

    monkeypatch.setattr(q, "_AGY_DEAD_FAMILIES", set())
    calls = []
    def dead(prompt, model, timeout):
        calls.append(model)
        raise RuntimeError("agy exit=3: RESOURCE_EXHAUSTED (code 429)")
    monkeypatch.setattr(q, "_run_agy_once", dead)
    monkeypatch.setattr(q, "run_claude_cli", lambda p, t: "AUDIT")
    assert q._run_agy("p", "Claude Opus 4.6 (Thinking)", 10) == "AUDIT"
    first_round = len(calls)
    assert q._run_agy("p", "Claude Opus 4.6 (Thinking)", 10) == "AUDIT"
    assert first_round == 2                 # 每一家各試一次就判定（claude、gemini）
    assert len(calls) == first_round        # 第二輪完全沒再碰 agy


def test_one_family_out_of_credits_does_not_skip_the_other(monkeypatch):
    """2026-10-15：agy 的 Gemini credits 不足，Claude Opus 照常可用，不能整條放棄改付費。"""
    from substack_radar import quality_loop as q

    monkeypatch.setattr(q, "_AGY_DEAD_FAMILIES", set())
    def agy(prompt, model, timeout):
        if "Gemini" in model:
            raise RuntimeError("agy exit=3: Your AI credits balance is too low to continue. RESOURCE_EXHAUSTED")
        return f"OK from {model}"
    monkeypatch.setattr(q, "_run_agy_once", agy)
    monkeypatch.setattr(q, "run_claude_cli", lambda p, t: (_ for _ in ()).throw(AssertionError("不該付費")))
    assert q._run_agy("p", "Gemini 3.1 Pro (High)", 10).startswith("OK from Claude")


def test_publish_works_from_inside_a_running_event_loop(monkeypatch):
    """compose 是 async：直接 asyncio.run() 會炸，FB 因此五天沒發（2026-09-23/24）。"""
    import asyncio as aio

    async def fake_publish(cards, text, expected_count=3):
        return {"success": True, "id": "fb123", "cards": len(cards)}
    monkeypatch.setattr("src.publisher.publish_fb_carousel", fake_publish)

    async def caller():
        return fb_follow._publish_cards(["a.png", "b.png"], "內文")
    assert aio.run(caller()) == {"success": True, "id": "fb123", "cards": 2}


def test_publish_also_works_without_a_loop(monkeypatch):
    async def fake_publish(cards, text, expected_count=3):
        return {"success": True, "id": "fb456"}
    monkeypatch.setattr("src.publisher.publish_fb_carousel", fake_publish)
    assert fb_follow._publish_cards(["a.png", "b.png"], "內文")["id"] == "fb456"


def test_writer_hashtags_are_stripped_not_rejected():
    text = finalize("重點在這 #AI #投資", "吹牛免稅", "draft", None)
    assert "#AI" not in text and "重點在這" in text
    assert text.rstrip().endswith("#吹牛免稅 #主力爸爸我錯了")
    assert not any("hashtag" in i for i in deterministic_issues("內容 #標籤 " + "字" * 200, ARTICLE))


# --- 重產新版本不能讓 FB 重複發（2026-10-06） ---------------------------------------

def test_canonical_source_unifies_youtube_and_text_variants():
    c = fb_follow._canonical_source
    assert c("https://www.youtube.com/watch?v=6AgOfiZOWiY") == c("https://youtu.be/6AgOfiZOWiY?t=9") == "yt:6AgOfiZOWiY"
    assert c("https://www.youtube.com/watch?v=6AgOfiZOWiY#news-radar-substack=x") == "yt:6AgOfiZOWiY"
    assert c("manual-text://abc") == c("manual-text://abc#variant-sub-1") == "text:abc"
    assert c("https://ex.com/a/#frag") == "url:https://ex.com/a"


def test_regenerated_version_of_an_already_posted_video_is_not_reposted(tmp_path, monkeypatch):
    from types import SimpleNamespace
    monkeypatch.setattr(fb_follow, "DRAFTS_DIR", tmp_path)
    monkeypatch.setattr(fb_follow, "LEDGER_PATH", tmp_path / "l.json")
    urls = {"orig-news": "https://youtu.be/AAAAAAAAAAA", "variant-news": "https://www.youtube.com/watch?v=AAAAAAAAAAA#news-radar-substack=v"}
    monkeypatch.setattr(fb_follow, "_source_url", lambda sid: urls.get(sid, ""))
    first = _mk(tmp_path, "2026-10-06", "orig", datetime.now(), source={"id": "orig-news"})
    (tmp_path / "l.json").write_text(json.dumps({"2026-10-06/orig": {"status": "posted", "key": "source:orig-news"}}))
    variant = _mk(tmp_path, "2026-10-07", "variant", datetime.now(), source={"id": "variant-news"})
    piece = SimpleNamespace(fb_hook="鉤子／兩行", fb_point="重點／兩行", fb_figure="", fb_post="內文" * 100)
    assert fb_follow.post_with_draft(variant, piece) == "skipped"


def test_retry_of_a_never_posted_failed_submission_still_posts(tmp_path, monkeypatch):
    """失敗重產（之前從沒發過 FB）要照常發。"""
    from types import SimpleNamespace
    monkeypatch.setattr(fb_follow, "DRAFTS_DIR", tmp_path)
    monkeypatch.setattr(fb_follow, "LEDGER_PATH", tmp_path / "l.json")
    monkeypatch.delenv("FB_FOLLOW_LIVE", raising=False)
    monkeypatch.setattr(fb_follow, "_source_url", lambda sid: "https://youtu.be/BBBBBBBBBBB")
    monkeypatch.setattr(fb_follow, "card_issues", lambda *a, **k: [])
    monkeypatch.setattr(fb_follow, "deterministic_issues", lambda *a, **k: [])
    folder = _mk(tmp_path, "2026-10-07", "retry", datetime.now(), source={"id": "retry-news"})
    piece = SimpleNamespace(fb_hook="鉤子／兩行", fb_point="重點／兩行", fb_figure="", fb_post="內文" * 100)
    assert fb_follow.post_with_draft(folder, piece) == "queued"



# --- FB 自己的時段（2026-10-16）：12:30 發當天公開的那篇、20:30 發另一篇；不發主編精選 ---

def _queue(tmp_path, monkeypatch, day, name, title, draft_id):
    from types import SimpleNamespace
    folder = _mk(tmp_path, day, name, datetime.now(), title=title, substack_draft_id=draft_id,
                 source={"id": f"src-{name}"})
    for card in ("fb_card1.png", "fb_card2.png"):
        (folder / card).write_bytes(b"png")
    monkeypatch.setattr(fb_follow, "card_issues", lambda *a, **k: [])
    monkeypatch.setattr(fb_follow, "deterministic_issues", lambda *a, **k: [])
    piece = SimpleNamespace(fb_hook="鉤子／兩行", fb_point="重點／兩行", fb_figure="", fb_post=f"{name} 內文")
    return fb_follow.post_with_draft(folder, piece)


def _slot_env(tmp_path, monkeypatch):
    monkeypatch.setattr(fb_follow, "DRAFTS_DIR", tmp_path)
    monkeypatch.setattr(fb_follow, "LEDGER_PATH", tmp_path / ".fb_posted.json")
    monkeypatch.setattr(fb_follow, "DAILY_PUBLISHED_PATH", tmp_path / ".daily_published.json")
    monkeypatch.setattr(fb_follow, "_source_url", lambda sid: f"https://youtu.be/{sid[-11:]:0>11}")
    monkeypatch.setenv("FB_FOLLOW_LIVE", "1")
    posted = []
    monkeypatch.setattr(fb_follow, "_publish_cards", lambda cards, text: posted.append(text) or {"success": True, "id": f"fb{len(posted)}"})
    return posted


def test_manual_submissions_never_go_to_fb(tmp_path, monkeypatch):
    _slot_env(tmp_path, monkeypatch)
    assert _queue(tmp_path, monkeypatch, "2026-10-16", "m", "我投的題目｜主編精選", "9") == "skipped"


def test_noon_posts_todays_published_article_evening_posts_the_other(tmp_path, monkeypatch):
    from datetime import date
    posted = _slot_env(tmp_path, monkeypatch)
    assert _queue(tmp_path, monkeypatch, "2026-10-16", "a", "第一篇｜吹牛免稅", "1") == "queued"
    assert _queue(tmp_path, monkeypatch, "2026-10-16", "b", "第二篇｜吹牛免稅", "2") == "queued"
    assert posted == []                                          # 寫稿時不發
    (tmp_path / ".daily_published.json").write_text(json.dumps(
        {"2026-10-16": {"folder": "2026-10-16/b", "post_url": "https://hsin73.substack.com/p/b"}}))
    states = {"1": ("draft", None), "2": ("published", "https://hsin73.substack.com/p/b")}
    monkeypatch.setattr(fb_follow, "remote_status", lambda c: states[c.draft_id])
    assert fb_follow.post_scheduled("noon", today=date(2026, 10, 16)) == "posted"
    assert "b 內文" in posted[0] and "/p/b" in posted[0]          # 中午：今天公開的那篇，連到文章
    assert fb_follow.post_scheduled("evening", today=date(2026, 10, 16)) == "posted"
    assert "a 內文" in posted[1] and "hsin73.substack.com" in posted[1]
    assert fb_follow.post_scheduled("evening", today=date(2026, 10, 16)) == "none"


def test_deleted_draft_is_not_posted_at_its_slot(tmp_path, monkeypatch):
    from datetime import date
    posted = _slot_env(tmp_path, monkeypatch)
    _queue(tmp_path, monkeypatch, "2026-10-16", "a", "第一篇｜吹牛免稅", "1")
    monkeypatch.setattr(fb_follow, "remote_status", lambda c: ("deleted", None))
    assert fb_follow.post_scheduled("noon", today=date(2026, 10, 16)) == "skipped"
    assert posted == []


def test_old_queue_expires_instead_of_flooding(tmp_path, monkeypatch):
    from datetime import date
    posted = _slot_env(tmp_path, monkeypatch)
    _queue(tmp_path, monkeypatch, "2026-10-13", "old", "三天前｜吹牛免稅", "1")
    assert fb_follow.post_scheduled("noon", today=date(2026, 10, 16)) == "none"
    assert posted == []
    assert json.loads((tmp_path / ".fb_posted.json").read_text())["2026-10-13/old"]["status"] == "expired"


def test_requested_fb_reports_to_every_submission_that_asked(tmp_path, monkeypatch):
    """2026-12-16 同一支 YouTube 兩秒內投兩次（先只勾草稿、再勾草稿＋FB）併成一篇：以前 FB 結果
    回給編號排前面、沒勾 FB 的那筆，勾了 FB 的那筆一直顯示「FB 等文章寫好」。排進時段的 FB
    到點貼出時，要回給每一筆勾了 FB 的投稿。"""
    from datetime import date
    from types import SimpleNamespace
    from substack_radar import submission_social
    _slot_env(tmp_path, monkeypatch)
    reported = []
    monkeypatch.setattr(submission_social, "report_fb",
                        lambda sid, status, **k: reported.append((sid, status)))
    folder = _mk(tmp_path, "2026-12-16", "dup", datetime.now(), title="泽泽那支影片｜Hsin選觀點",
                 substack_draft_id="7", source={"id": "src-dup"})
    for card in ("fb_card1.png", "fb_card2.png"):
        (folder / card).write_bytes(b"png")
    monkeypatch.setattr(fb_follow, "card_issues", lambda *a, **k: [])
    monkeypatch.setattr(fb_follow, "deterministic_issues", lambda *a, **k: [])
    piece = SimpleNamespace(fb_hook="鉤子／兩行", fb_point="重點／兩行", fb_figure="", fb_post="內文" * 50)
    assert fb_follow.post_with_draft(folder, piece, force=True, submission_ids=["ef7f", "c9d0"]) == "queued"
    monkeypatch.setattr(fb_follow, "remote_status", lambda c: ("draft", None))
    assert fb_follow.post_scheduled("evening", today=date(2026, 12, 16)) == "posted"
    assert reported == [("ef7f", "posted"), ("c9d0", "posted")]


def test_fb_queued_before_the_fix_still_reports_its_single_submission(monkeypatch):
    """12-17 以前排進佇列的只記單一 submission_id：照樣回報，不能因為改格式就斷掉。"""
    from substack_radar import submission_social
    reported = []
    monkeypatch.setattr(submission_social, "report_fb",
                        lambda sid, status, **k: reported.append((sid, status)))
    fb_follow._report_requested({"submission_id": "old-1", "requested": True}, "posted")
    fb_follow._report_requested({"status": "queued"}, "posted")          # 不是投稿勾的：不回報
    assert reported == [("old-1", "posted")]


def test_requested_fb_that_missed_its_slot_is_not_pushed_out_the_next_day(tmp_path, monkeypatch):
    """12-17 那篇 20:48 才排進來、錯過 20:30：隔天就算有別篇在排隊，也要先發主編親自勾的，
    以前隔天只看當天的佇列，它輪不到、再過一天就作廢。排程稿照樣在下一個時段發。"""
    from datetime import date
    from types import SimpleNamespace
    posted = _slot_env(tmp_path, monkeypatch)
    monkeypatch.setattr(fb_follow, "remote_status", lambda c: ("draft", None))
    asked = _mk(tmp_path, "2026-12-17", "asked", datetime.now(), title="算力｜Hsin選觀點",
                substack_draft_id="5", source={"id": "src-asked"})
    for card in ("fb_card1.png", "fb_card2.png"):
        (asked / card).write_bytes(b"png")
    monkeypatch.setattr(fb_follow, "card_issues", lambda *a, **k: [])
    monkeypatch.setattr(fb_follow, "deterministic_issues", lambda *a, **k: [])
    piece = SimpleNamespace(fb_hook="鉤子／兩行", fb_point="重點／兩行", fb_figure="", fb_post="asked 內文")
    assert fb_follow.post_with_draft(asked, piece, force=True, submission_ids=["s1"]) == "queued"
    assert _queue(tmp_path, monkeypatch, "2026-12-18", "sched", "排程稿｜吹牛免稅", "6") == "queued"
    assert fb_follow.post_scheduled("noon", today=date(2026, 12, 18)) == "posted"
    assert "asked 內文" in posted[0]
    assert fb_follow.post_scheduled("evening", today=date(2026, 12, 18)) == "posted"
    assert "sched 內文" in posted[1]


def test_late_fb_request_on_an_already_written_article(tmp_path, monkeypatch):
    """補勾 FB（2026-12-17 主編選「補做」）：當初沒發→用寫好的文章寫一版排進時段；已經排隊→
    只把投稿加進回報名單、不重寫；已經發過→回網址、不重發。"""
    from substack_radar.fb_follow import Piece
    _slot_env(tmp_path, monkeypatch)
    monkeypatch.setattr(fb_follow, "card_issues", lambda *a, **k: [])
    monkeypatch.setattr(fb_follow, "deterministic_issues", lambda *a, **k: [])
    folder = _mk(tmp_path, "2026-12-16", "late", datetime.now(), title="破解人體｜Hsin選觀點",
                 substack_draft_id="8", source={"id": "src-late"})
    (folder / "Article_Full.md").write_text("寫好的文章全文", encoding="utf-8")
    prompts = []
    monkeypatch.setattr(fb_follow, "_write", lambda prompt: prompts.append(prompt) or (
        Piece(hook="鉤子／兩行", point="重點／兩行", figure="", post="補寫的 FB 內文"), "agy"))
    ledger = lambda: json.loads((tmp_path / ".fb_posted.json").read_text())["2026-12-16/late"]

    assert fb_follow.post_for_existing(folder, ["late-1"]) == ("queued", "")
    assert len(prompts) == 1 and "寫好的文章全文" in prompts[0]
    assert ledger()["submission_ids"] == ["late-1"] and ledger()["requested"]

    assert fb_follow.post_for_existing(folder, ["late-2"]) == ("queued", "")
    assert len(prompts) == 1                                    # 已經排隊：不重寫
    assert ledger()["submission_ids"] == ["late-1", "late-2"]

    data = json.loads((tmp_path / ".fb_posted.json").read_text())
    data["2026-12-16/late"].update(status="posted", fb_id="123_456")
    (tmp_path / ".fb_posted.json").write_text(json.dumps(data))
    assert fb_follow.post_for_existing(folder, ["late-3"]) == ("posted", "https://www.facebook.com/123_456")
    assert len(prompts) == 1                                    # 已經發過：不重發
