"""自己審題的文章發粉專（2026-12-22）：作者自己的觀點、不提節目；發文當天 20:30，文章上線了才貼。"""
import json
from datetime import date

import pytest

from substack_radar import essay_desk, fb_follow as fb

MON, TUE = date(2026, 12, 28), date(2026, 12, 29)
REL = "2026-12-26/essay_半碼"
POST = ("這幾天群組都在傳升息半碼的圖。\n\n我第一個念頭也是，是不是該先把閒錢拿去還房貸。\n\n查完數字才發現，千萬房貸一年多繳 7725 元，換算下來一個月不到一餐聚餐的錢。\n\n"
        "真正讓我停下來的是另一件事：停掉定期定額的人，後來有多少真的買回來？這題我在文章裡算給自己看，答案沒有很好看。\n\n你如果也在猶豫，先別急著動那筆扣款。")
PIECE = fb.Piece(hook="升息半碼／該先還房貸？", point="多繳的錢不多，／停扣的代價比較大", figure="", post=POST)
OK = lambda prompt, writer: ('{"pass": true, "issues": []}', "x")        # noqa: E731


@pytest.fixture
def desk(tmp_path, monkeypatch):
    d = tmp_path / REL
    d.mkdir(parents=True)
    (d / "metadata.json").write_text(json.dumps({"title": "半碼該不該理｜Hsin選觀點", "subtitle": "s", "mode": "judgment", "substack_draft_id": "9", "source": {"source_type": "essay"}}), encoding="utf-8")
    (d / "Article_Substack.md").write_text("# t\n\n千萬房貸一年多繳 7725 元。\n\n![圖](/x.png)\n\n---\n\n1. [某節目](https://x) 999\n", encoding="utf-8")
    monkeypatch.setattr(fb, "DRAFTS_DIR", tmp_path)
    monkeypatch.setattr(fb, "LEDGER_PATH", tmp_path / ".fb_posted.json")
    monkeypatch.setattr(fb, "DAILY_PUBLISHED_PATH", tmp_path / ".daily_published.json")
    monkeypatch.setattr(fb, "card_issues", lambda *a, **k: [])
    monkeypatch.setattr(fb, "_notify_fb", lambda *a: None)
    import dotenv
    monkeypatch.setattr(dotenv, "load_dotenv", lambda *a, **k: None)
    monkeypatch.setenv("FB_FOLLOW_LIVE", "1")
    return d


def test_the_rules_are_about_his_own_view_not_retelling():
    assert "不是整理別人的節目" in fb.ESSAY_RULES and "谷阿莫" not in fb.ESSAY_RULES and "要自然提到節目名" not in fb.ESSAY_RULES
    assert "轉折套路" in fb.ESSAY_RULES and "HOOK" in fb.ESSAY_RULES and "{" not in fb.ESSAY_RULES


def test_queued_once_for_the_evening_it_goes_live(desk):
    prompts = []
    write = lambda p: (prompts.append(p) or PIECE, "m")                   # noqa: E731
    assert fb.queue_essay(desk, MON, write=write, audit=OK) == "queued"
    assert "7725" in prompts[0] and "999" not in prompts[0] and "沒有原始節目" in prompts[0]                     # 參考來源不進貼文
    e = fb._load_ledger()[REL]
    assert (e["post_on"], e["slot"], e["status"]) == ("2026-12-28", "evening", "queued")
    assert fb.queue_essay(desk, MON, write=lambda p: pytest.fail("不該重寫"), audit=OK) == "queued"


@pytest.mark.parametrize("post, word", [(POST.replace("7725", "8888"), "8888"), (POST + "這集節目很好看。", "節目")])
def test_bad_versions_are_sent_back_then_held(desk, post, word):
    prompts = []
    bad = fb.Piece(PIECE.hook, PIECE.point, "", post)
    assert fb.queue_essay(desk, MON, write=lambda p: (prompts.append(p) or bad, "m"), audit=OK) == "held"
    assert len(prompts) == 3 and word in prompts[1] and not (desk / "fb_piece.json").exists()
    assert fb.queue_essay(desk, MON, write=lambda p: (PIECE, "m"), audit=OK) == "queued"                         # 下午那輪再試一次
    assert fb.queue_essay(desk, MON, write=lambda p: (PIECE, "m"), audit=OK) == "queued"


def test_audit_problems_hold_the_post(desk):
    no = lambda p, w: ('{"pass": false, "issues": ["編造經歷"]}', "x")       # noqa: E731
    assert fb.queue_essay(desk, MON, write=lambda p: (PIECE, "m"), audit=no) == "held"


def test_posted_in_the_evening_with_a_link_and_only_after_it_is_live(desk, monkeypatch):
    fb.queue_essay(desk, MON, write=lambda p: (PIECE, "m"), audit=OK)
    sent, state = [], {"s": ("draft", None)}
    monkeypatch.setattr(fb, "remote_status", lambda c, api=None: state["s"])
    monkeypatch.setattr(fb, "_publish_cards", lambda cards, text: sent.append(text) or {"success": True, "id": "1"})
    assert fb.post_scheduled("noon", MON) == "none" and fb.post_scheduled("evening", MON) == "none" and sent == []       # 還沒上線不貼
    state["s"] = ("published", "https://hsin73.substack.com/p/x")
    assert fb.post_scheduled("noon", MON) == "none" and fb.post_scheduled("evening", MON) == "posted"
    assert "https://hsin73.substack.com/p/x" in sent[0] and fb.post_scheduled("evening", MON) == "none" and len(sent) == 1


def test_a_vetoed_article_never_reaches_facebook(desk, monkeypatch):
    fb.queue_essay(desk, MON, write=lambda p: (PIECE, "m"), audit=OK)
    monkeypatch.setattr(fb, "remote_status", lambda c, api=None: ("deleted", None))
    monkeypatch.setattr(fb, "_publish_cards", lambda *a: pytest.fail("不該發"))
    assert fb.post_scheduled("evening", MON) == "skipped"


def test_missed_evening_is_retried_once_then_expires(desk, monkeypatch):
    fb.queue_essay(desk, MON, write=lambda p: (PIECE, "m"), audit=OK)
    monkeypatch.setattr(fb, "remote_status", lambda c, api=None: ("published", "https://u"))
    monkeypatch.setattr(fb, "_publish_cards", lambda cards, text: {"success": True, "id": "1"})
    assert fb.post_scheduled("noon", TUE) == "none" and fb._load_ledger()[REL]["status"] == "queued"
    assert fb.post_scheduled("evening", date(2026, 12, 30)) == "none" and fb._load_ledger()[REL]["status"] == "expired"


def test_the_desk_only_queues_its_own_articles(tmp_path):
    f = tmp_path / "f.json"
    calls = []
    queue = lambda folder, day: calls.append((folder.name, day)) or "queued"      # noqa: E731
    f.write_text(json.dumps({"2026-12-28": {"approved": True, "by": "essay_desk", "folder": REL}, "2026-12-31": {"approved": True, "folder": "主編自己的"}}), encoding="utf-8")
    assert essay_desk._facebook(MON, queue=queue, flagship_path=f) == "queued" and calls == [("essay_半碼", MON)]
    assert essay_desk._facebook(date(2026, 12, 31), queue=queue, flagship_path=f) == "none" and essay_desk._facebook(TUE, queue=queue, flagship_path=f) == "none"

    def broken(folder, day):
        raise OSError("斷線")
    assert essay_desk._facebook(MON, queue=broken, flagship_path=f) == "failed"
