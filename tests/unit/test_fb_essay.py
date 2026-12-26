"""自己審題的文章發粉專（2026-12-22）：作者自己的觀點、不提節目；發文當天 20:30，文章上線了才貼。"""
import json
from datetime import date
from pathlib import Path

import pytest

from substack_radar import essay_desk, fb_follow as fb

MON, TUE = date(2026, 12, 28), date(2026, 12, 29)
REL = "2026-12-26/essay_半碼"
POST = ("這幾天群組都在傳升息半碼的圖。\n\n我第一個念頭也是，是不是該先把閒錢拿去還房貸。\n\n查完數字才發現，千萬房貸一年多繳 7725 元，換算下來一個月不到一餐聚餐的錢。\n\n"
        "真正讓我停下來的是另一件事：停掉定期定額的人，後來有多少真的買回來？這題我在文章裡算給自己看，答案沒有很好看。\n\n你如果也在猶豫，先別急著動那筆扣款。")
PIECE = fb.Piece(hook="升息半碼該先還房貸嗎？", point="多繳的錢其實不多，停扣之後的代價才比較大", figure="", post=POST)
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


# ---------- 排版永遠不能讓貼文不發（信哥 2026-12-23：FB 似乎一直過不了檢查） ----------

ARTICLE = "拉姆齊 28 歲破產，隔年收入只剩 6,000 美元。調查說 89% 不是靠遺產致富。千萬房貸一年多繳 7725 元。"
CHOPPY = dict(hook="慢速複利／還救得了你？", point="起跑線從頭不同／終點最後不同", figure="89%", post=POST)       # 兩張便條紙黏在一起
SAID = "百萬富翁裡有 89% 不是靠遺產，可是大家的起跑線早就不一樣"


@pytest.fixture
def folder(tmp_path):
    (tmp_path / "cover.png").write_bytes(b"x")
    return tmp_path


def _cand(folder):
    from datetime import datetime
    return fb.Candidate(folder=folder, meta={"mode": "morning", "source": {}}, created_at=datetime.now(), column="Hsin選觀點", headline="慢速複利還救得了你嗎？", key="k", draft_id="1")


def test_the_sentence_is_tidied_before_it_is_drawn(folder):
    piece = fb.Piece(hook="", point="百萬富翁裡有89%不是靠遺產，可是大家的起跑線早就不一樣。", figure="89%", post=POST)
    fb.settle_cards(piece, ARTICLE, _cand(folder), folder, ask=lambda p: pytest.fail("不必問"))
    assert piece.point == "百萬富翁裡有 89% 不是靠遺產，可是大家的起跑線早就不一樣" and piece.figure == "89%"


def test_the_card_shows_the_final_title_not_a_slogan(folder):
    """2026-12-26 信哥：文章標題有人味，圖卡上另外寫的「AI 改字零成本／誰敢簽字？」就很 AI。"""
    piece = fb.Piece(hook="寫手自己寫的／標語", point=SAID, figure="", post=POST)
    assert fb.settle_cards(piece, ARTICLE, _cand(folder), folder, ask=lambda p: pytest.fail("不必問")) == ["fb_card1.png", "fb_card2.png"]
    assert piece.hook == "慢速複利還救得了你嗎？" and piece.figure == "89%" and (folder / "fb_card2.png").exists()


def test_two_slips_of_paper_are_sent_back_for_a_real_sentence(folder):
    asked = []
    options = ["存錢很難／翻身更難", "百萬富翁裡有 77% 不是靠遺產，可是大家的起跑線早就不一樣", SAID, "備用的一句，也是可以用的完整句子"]
    piece = fb.Piece(**CHOPPY)
    got = fb.settle_cards(piece, ARTICLE, _cand(folder), folder, ask=lambda p: asked.append(p) or json.dumps(options, ensure_ascii=False))
    assert got == ["fb_card1.png", "fb_card2.png"] and piece.point == SAID and piece.figure == "89%"           # 斷的、數字編的都跳過
    assert len(asked) == 1 and "便條紙" in asked[0] and "慢速複利還救得了你嗎？" in asked[0] and piece.post == POST


def test_a_card_does_not_open_like_a_press_release(folder):
    found = lambda said: fb.card_issues(fb.Piece(hook="標題", point=said, figure="", post=POST), ARTICLE + " 2026 年第二季的調查。", _cand(folder), folder)      # noqa: E731
    assert any("新聞稿" in i for i in found("2026 年第二季的調查說，百萬富翁裡有 89% 不是靠遺產")) and not found(SAID)


def test_cover_image_is_the_last_resort_and_the_post_still_goes_out(folder):
    def broken(p):
        raise OSError("模型都掛了")
    for ask in (broken, lambda p: "壞掉", lambda p: json.dumps(["數字不在文章裡，有 77% 的人都這樣說過", {"point": "格式不對"}], ensure_ascii=False)):
        assert fb.settle_cards(fb.Piece(**CHOPPY), ARTICLE, _cand(folder), folder, ask=ask) == ["cover.png"]


def test_sentences_with_unknown_numbers_are_cut_as_a_last_resort():
    bad = POST.replace("我第一個念頭也是", "35 歲以下淨值 135720 美元。我第一個念頭也是")
    out = fb.rescue_post(bad, ARTICLE)
    assert "135720" not in out and "我第一個念頭也是" in out and "7725" in out and "\n\n" in out
    assert fb.rescue_post("只有 135720 一句。", ARTICLE) == "只有 135720 一句。"                                      # 拿掉就太短：不硬來


def _submission(tmp_path, monkeypatch):
    d = tmp_path / "2026-12-22" / "morning_複利"
    d.mkdir(parents=True)
    (d / "metadata.json").write_text(json.dumps({"title": "慢速複利還救得了你嗎？｜Hsin選觀點", "subtitle": "s", "mode": "morning", "substack_draft_id": "9", "source": {"id": "a"}, "audit_warnings": []}), encoding="utf-8")
    (d / "Article_Full.md").write_text(ARTICLE, encoding="utf-8")
    (d / "cover.png").write_bytes(b"x")
    monkeypatch.setattr(fb, "DRAFTS_DIR", tmp_path)
    monkeypatch.setattr(fb, "LEDGER_PATH", tmp_path / ".fb_posted.json")
    monkeypatch.setattr(fb, "DAILY_PUBLISHED_PATH", tmp_path / ".daily.json")
    monkeypatch.setattr(fb, "source_info", lambda c: fb.SourceInfo())
    mail = []
    monkeypatch.setattr(fb, "_notify_fb", mail.append)
    import dotenv
    monkeypatch.setattr(dotenv, "load_dotenv", lambda *a, **k: None)
    monkeypatch.setenv("FB_FOLLOW_LIVE", "1")
    return d, mail


def test_a_submission_survives_a_bad_first_version_and_long_card_words(tmp_path, monkeypatch):
    from types import SimpleNamespace
    d, mail = _submission(tmp_path, monkeypatch)
    versions = [fb.Piece(**{**CHOPPY, "post": POST.replace("7725", "32820")}), fb.Piece(**CHOPPY)]
    monkeypatch.setattr(fb, "_write", lambda p: (versions.pop(0), "m"))
    monkeypatch.setattr(fb, "_ask", lambda p: "壞掉")
    first = SimpleNamespace(fb_hook=CHOPPY["hook"], fb_point=CHOPPY["point"], fb_figure="89%", fb_post=POST.replace("7725", "135720"))
    assert fb.post_with_draft(d, first, force=True, submission_ids=["s1"]) == "queued" and mail == [] and versions == []      # 改了兩次才過；圖卡用封面
    assert json.loads((d / "fb_piece.json").read_text(encoding="utf-8"))["cards"] == ["cover.png"]
    sent = []
    monkeypatch.setattr(fb, "remote_status", lambda c, api=None: ("draft", None))
    monkeypatch.setattr(fb, "_report_requested", lambda *a, **k: None)
    monkeypatch.setattr(fb, "_publish_cards", lambda cards, text: sent.append(cards) or {"success": True, "id": "1"})
    assert fb.post_scheduled("noon", date(2026, 12, 23)) == "posted" and [Path(c).name for c in sent[0]] == ["cover.png"]


def test_temporary_facebook_errors_wait_for_the_next_slot_once(tmp_path, monkeypatch):
    from types import SimpleNamespace
    d, mail = _submission(tmp_path, monkeypatch)
    ok = SimpleNamespace(fb_hook="慢慢來還來得及嗎？", fb_point="大家的起跑線不一樣，最後到的地方也不會一樣", fb_figure="", fb_post=POST)
    assert fb.post_with_draft(d, ok, force=True, submission_ids=["s1"]) == "queued"
    monkeypatch.setattr(fb, "remote_status", lambda c, api=None: ("draft", None))
    monkeypatch.setattr(fb, "_report_requested", lambda *a, **k: None)
    monkeypatch.setattr(fb, "_publish_cards", lambda cards, text: {"success": False, "error": {"error": {"message": "x", "is_transient": True}}})
    day = date(2026, 12, 23)
    assert fb.post_scheduled("noon", day) == "retry" and mail == []
    assert fb.post_scheduled("evening", day) == "failed" and len(mail) == 1                                          # 第二次還是不行才通知
