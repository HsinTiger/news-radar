"""每天 07:30 自動發布一篇（2026-10-15）。守住：發哪一欄、拿乾淨 AI 痕跡、絕不重寄信。"""

import json
from datetime import date, datetime

import pytest

from substack_radar import daily_publish as dp


def test_weekdays_publish_podcast_weekends_publish_company():
    mon, fri, sat, sun = date(2026, 10, 12), date(2026, 10, 16), date(2026, 10, 17), date(2026, 10, 18)
    assert dp.plan_for(mon)[0] == (mon, dp.PODCAST)
    assert dp.plan_for(fri)[0] == (fri, dp.PODCAST)
    assert dp.plan_for(sat) == [(sat, dp.COMPANY), (sat, dp.PODCAST)]    # 公司分析沒寫成就發當天的 Podcast
    assert dp.plan_for(sun)[0] == (sun, dp.COMPANY)
    assert dp.plan_for(mon)[1] == (date(2026, 10, 11), dp.PODCAST)       # 平日備胎：前一天沒發的


def test_strip_ai_traces_removes_only_the_provenance_box():
    body = {"type": "doc", "content": [
        {"type": "captionedImage"},
        {"type": "blockquote", "content": [{"type": "paragraph", "content": [
            {"type": "text", "text": "🧠 產文路線：CCR · 模型 claude-opus-5｜稽核 Gemini"}]}]},
        {"type": "paragraph", "content": [{"type": "text", "text": "正文第一段。"}]},
        {"type": "blockquote", "content": [{"type": "paragraph", "content": [
            {"type": "text", "text": "「把複雜世界寫成人話」"}]}]},
    ]}
    clean, removed = dp.strip_ai_traces(body)
    assert removed == 1
    assert [n["type"] for n in clean["content"]] == ["captionedImage", "paragraph", "blockquote"]
    assert not dp._has_ai_trace(clean)


def _draft(tmp_path, day, name, title, draft_id="111", warnings=()):
    folder = tmp_path / day / name
    folder.mkdir(parents=True)
    (folder / "metadata.json").write_text(json.dumps({
        "title": title, "substack_draft_id": draft_id, "created_at": f"{day}T06:20:00",
        "audit_warnings": list(warnings), "subtitle": "副標"}, ensure_ascii=False), encoding="utf-8")
    return folder


def test_candidates_filter_column_fact_failures_and_already_published(tmp_path, monkeypatch):
    monkeypatch.setattr(dp, "DRAFTS_DIR", tmp_path)
    _draft(tmp_path, "2026-10-16", "a", "好文｜吹牛免稅", "1")
    _draft(tmp_path, "2026-10-16", "b", "手動投稿｜主編精選", "2")                    # 主編精選永遠不自動發
    _draft(tmp_path, "2026-10-16", "c", "數字有問題｜吹牛免稅", "3",
           warnings=["[品質迴圈未通過] E3：數字找不到"])
    _draft(tmp_path, "2026-10-16", "d", "沒推上 Substack｜吹牛免稅", "")
    _draft(tmp_path, "2026-10-16", "e", "昨天已發｜吹牛免稅", "5")
    ledger = {"2026-10-15": {"folder": "2026-10-16/e", "post_url": "https://x/p/e"}}
    got = [c.folder.name for c in dp.candidates(date(2026, 10, 16), dp.PODCAST, ledger)]
    assert got == ["a"]


def test_no_draft_message_names_the_real_reason(tmp_path, monkeypatch):
    """2026-12-11：12/7、12/8 斷網沒寫出稿，通知卻寫「沒有通過審稿」。"""
    monkeypatch.setattr(dp, "DRAFTS_DIR", tmp_path)
    day = date(2026, 12, 14)
    assert "沒有寫出稿子" in dp.why_nothing(day, dp.PODCAST) and "不是審稿沒過" in dp.why_nothing(day, dp.PODCAST)
    _draft(tmp_path, "2026-12-14", "a", "別欄｜智取未來", "1")                       # 別的專欄不算
    assert "沒有寫出稿子" in dp.why_nothing(day, dp.PODCAST)
    _draft(tmp_path, "2026-12-14", "b", "數字有問題｜吹牛免稅", "2", warnings=["[品質迴圈未通過] E3"])
    assert "沒通過審稿" in dp.why_nothing(day, dp.PODCAST)
    _draft(tmp_path, "2026-12-14", "c", "沒推上去｜吹牛免稅", "")
    assert "不能自動發" in dp.why_nothing(day, dp.PODCAST)


def test_deleted_draft_counts_as_veto():
    class Api:
        def get_draft(self, _):
            raise Exception("APIError(code=404): Draft not found")
    cand = dp.Candidate(dp.DRAFTS_DIR / "x" / "y", {}, dp.PODCAST, "h", "9", "")
    assert dp.still_on_substack(Api(), cand) is False


def test_rule_fallback_prefers_fewest_warnings_then_newest(monkeypatch):
    import src.llm_brain as brain

    async def broken(**_k):
        raise RuntimeError("all backends down")
    monkeypatch.setattr(brain, "call_for_json", broken)
    a = dp.Candidate(dp.DRAFTS_DIR / "d" / "a", {}, dp.PODCAST, "a", "1", "2026-10-16T06:10", ["w1", "w2"])
    b = dp.Candidate(dp.DRAFTS_DIR / "d" / "b", {}, dp.PODCAST, "b", "2", "2026-10-16T06:20", ["w1"])
    c = dp.Candidate(dp.DRAFTS_DIR / "d" / "c", {}, dp.PODCAST, "c", "3", "2026-10-16T06:40", ["w1"])
    chosen, reason = dp.pick([a, b, c])
    assert chosen is c and "規則" in reason


class FakeApi:
    def __init__(self):
        self.calls = []
        self.body = {"type": "doc", "content": [
            {"type": "blockquote", "content": [{"type": "text", "text": "🧠 產文路線：模型 x"}]},
            {"type": "paragraph", "content": [{"type": "text", "text": "正文"}]}]}

    def get_draft(self, _id):
        return {"draft_body": json.dumps(self.body), "is_published": False}

    def put_draft(self, _id, draft_body):
        self.calls.append("put")
        self.body = json.loads(draft_body)

    def prepublish_draft(self, _id):
        self.calls.append("prepublish")

    def publish_draft(self, _id, send=True, share_automatically=False):
        self.calls.append(("publish", send))

    def get_published_posts(self, **_k):
        return {"posts": [{"id": 7, "slug": "today", "canonical_url": "https://hsin73.substack.com/p/today"}]}


def test_publish_strips_traces_sends_email_and_records(tmp_path, monkeypatch):
    monkeypatch.setattr(dp, "LEDGER_PATH", tmp_path / ".daily_published.json")
    monkeypatch.setattr(dp, "DRAFTS_DIR", tmp_path)
    api, ledger = FakeApi(), {}
    cand = dp.Candidate(tmp_path / "2026-10-16" / "a", {"title": "t"}, dp.PODCAST, "t", "7", "")
    url = dp.publish(api, cand, ledger, "2026-10-16", "test")
    assert url == "https://hsin73.substack.com/p/today"
    assert api.calls == ["put", "prepublish", ("publish", True)]   # 先拿掉痕跡、寄信發布
    assert not dp._has_ai_trace(api.body)
    saved = json.loads((tmp_path / ".daily_published.json").read_text())
    assert saved["2026-10-16"]["post_url"] == url


def test_a_previous_attempt_is_never_resent(tmp_path, monkeypatch):
    """發布請求送出後沒收到回應：之後任何重跑都只查，不再寄一次信。"""
    monkeypatch.setattr(dp, "LEDGER_PATH", tmp_path / ".daily_published.json")
    api = FakeApi()
    ledger = {"2026-10-16": {"draft_id": "7", "publish_attempted_at": "2026-10-16T07:30:05"}}
    cand = dp.Candidate(tmp_path / "x", {}, dp.PODCAST, "t", "7", "")
    assert dp.publish(api, cand, ledger, "2026-10-16", "test") == "https://hsin73.substack.com/p/today"
    assert ("publish", True) not in api.calls and "prepublish" not in api.calls


def test_traces_that_survive_the_edit_block_publishing(tmp_path, monkeypatch):
    monkeypatch.setattr(dp, "LEDGER_PATH", tmp_path / ".daily_published.json")
    api = FakeApi()
    api.put_draft = lambda _id, draft_body: None          # Substack 沒吃進修改
    cand = dp.Candidate(tmp_path / "x", {}, dp.PODCAST, "t", "7", "")
    with pytest.raises(RuntimeError):
        dp.publish(api, cand, {}, "2026-10-16", "test")
    assert "prepublish" not in api.calls


# ---------- 2026-12-04：一週只寄 3 封；12-09 主編選 A：週一、週四＋週日主打 ----------
def test_only_monday_and_thursday_routine_posts_go_out(monkeypatch):
    monkeypatch.delenv("SUBSTACK_EMAIL_DAYS", raising=False)
    week = [date(2026, 12, 7 + i) for i in range(7)]                       # 週一～週日
    assert [dp.should_email(d) for d in week] == [True, False, False, True, False, False, False]
    monkeypatch.setenv("SUBSTACK_EMAIL_DAYS", "all")
    assert all(dp.should_email(d) for d in week)                           # 一個設定就能改回天天寄


def test_non_publish_day_does_nothing_and_never_touches_substack(tmp_path, monkeypatch):
    """不寄信的日子不發文（只上網站的文章每篇只有 1 次瀏覽），也不該連 Substack、不該寄失敗通知。"""
    monkeypatch.setattr(dp, "REPO", tmp_path)                              # 沒有 .env，不讀真設定
    monkeypatch.setenv("SUBSTACK_EMAIL_DAYS", "0,3")
    monkeypatch.setattr(dp, "notify", lambda *a, **k: (_ for _ in ()).throw(AssertionError("不該通知")))
    import substack
    monkeypatch.setattr(substack, "Api", lambda *a, **k: (_ for _ in ()).throw(AssertionError("不該連 Substack")))
    for d in (date(2026, 12, 8), date(2026, 12, 9), date(2026, 12, 11), date(2026, 12, 12), date(2026, 12, 13)):
        assert dp.run(d) == 0


class _SendApi(FakeApi):
    """只記錄 send，其他沿用 FakeApi。"""
    def publish_draft(self, _id, send=True, share_automatically=False):
        self.calls.append(("publish", str(_id), send))

    def get_draft(self, _id):
        return {"is_published": False, "draft_body": json.dumps({"type": "doc", "content": []})}

    def get_published_posts(self, **_k):
        return {"posts": [{"id": i, "canonical_url": f"https://x/p/{i}"} for i in (1, 77)]}


def test_publish_can_skip_email_and_records_it(tmp_path, monkeypatch):
    monkeypatch.setattr(dp, "DRAFTS_DIR", tmp_path)
    monkeypatch.setattr(dp, "LEDGER_PATH", tmp_path / "l.json")
    api, ledger = _SendApi(), {}
    cand = dp.Candidate(tmp_path / "d" / "a", {"title": "t"}, dp.PODCAST, "t", "1", "")
    assert dp.publish(api, cand, ledger, "2026-12-05", "r", email=False) == "https://x/p/1"
    assert ("publish", "1", False) in api.calls and ledger["2026-12-05"]["emailed"] is False


def test_flagship_needs_editor_approval_and_is_never_resent(tmp_path, monkeypatch):
    monkeypatch.setattr(dp, "DRAFTS_DIR", tmp_path)
    monkeypatch.setattr(dp, "LEDGER_PATH", tmp_path / "l.json")
    monkeypatch.setattr(dp, "FLAGSHIP_PATH", tmp_path / "f.json")
    monkeypatch.setattr(dp, "notify", lambda *a: None)
    sun = date(2026, 12, 6)
    api = _SendApi()
    assert dp.publish_flagship(sun, api=api) is None and api.calls == []   # 沒有檔案
    entry = {"draft_id": "77", "folder": "2026-12-05/x", "title": "我改變了對買房的看法", "approved": False}
    (tmp_path / "f.json").write_text(json.dumps({sun.isoformat(): entry}), encoding="utf-8")
    assert dp.publish_flagship(sun, api=api) is None and api.calls == []   # 還沒點頭
    (tmp_path / "f.json").write_text(json.dumps({sun.isoformat(): {**entry, "approved": True}}), encoding="utf-8")
    assert dp.publish_flagship(sun, api=api) == "https://x/p/77"
    assert [c for c in api.calls if c[0] == "publish"] == [("publish", "77", True)]
    assert dp.publish_flagship(sun, api=api) == "https://x/p/77"           # 再跑一次只回報，不重寄
    assert len([c for c in api.calls if c[0] == "publish"]) == 1


THU, EVENING, MORNING = date(2026, 12, 31), datetime(2026, 12, 31, 17, 0), datetime(2026, 12, 31, 7, 30)


def _replacement(tmp_path, monkeypatch, **entry):
    monkeypatch.setattr(dp, "DRAFTS_DIR", tmp_path)
    monkeypatch.setattr(dp, "LEDGER_PATH", tmp_path / "l.json")
    monkeypatch.setattr(dp, "FLAGSHIP_PATH", tmp_path / "f.json")
    monkeypatch.setattr(dp, "notify", lambda *a: None)
    monkeypatch.setattr(dp, "refresh_reader_data", lambda: None)
    notes = []
    monkeypatch.setattr(dp, "publish_note", lambda cand, url: notes.append(url))
    e = {"draft_id": "77", "folder": "2026-12-31/j", "title": "t｜Hsin選觀點", "approved": True, "replaces_regular": True, **entry}
    (tmp_path / "f.json").write_text(json.dumps({THU.isoformat(): e}), encoding="utf-8")
    return notes


def test_replacement_waits_for_the_evening_then_sends_once(tmp_path, monkeypatch):
    notes, api = _replacement(tmp_path, monkeypatch), _SendApi()
    assert dp.publish_replacement(THU, api=api, now=MORNING) is True and api.calls == []     # 早上那輪：讓位但不發
    assert dp.publish_replacement(THU, api=api, now=EVENING) is True
    assert [c for c in api.calls if c[0] == "publish"] == [("publish", "77", True)] and notes == ["https://x/p/77"]
    assert dp.publish_replacement(THU, api=api, now=EVENING) is True                          # 重跑不重寄、不重貼 Note
    assert len([c for c in api.calls if c[0] == "publish"]) == 1 and len(notes) == 1


def test_replacement_falls_back_when_draft_is_gone(tmp_path, monkeypatch):
    _replacement(tmp_path, monkeypatch)
    monkeypatch.setattr(dp, "still_on_substack", lambda api, cand: False)                     # 主編把草稿刪了＝不要發
    api = _SendApi()
    assert dp.publish_replacement(THU, api=api, now=EVENING) is False and api.calls == []


def test_replacement_never_leads_to_two_mails(tmp_path, monkeypatch):
    _replacement(tmp_path, monkeypatch)

    def broken(api, cand, ledger, key, reason, *, email=True):
        ledger[key] = {"draft_id": "77", "publish_attempted_at": "2026-12-31T17:00:00"}
        dp._save_ledger(ledger)
        raise RuntimeError("timeout")
    monkeypatch.setattr(dp, "publish", broken)
    assert dp.publish_replacement(THU, api=_SendApi(), now=EVENING) is True                   # 送出過但出錯：例行文章也不發
    (tmp_path / "l.json").write_text(json.dumps({THU.isoformat(): {"publish_attempted_at": "x"}}), encoding="utf-8")
    api = _SendApi()
    assert dp.publish_replacement(THU, api=api, now=EVENING) is True and api.calls == []      # 例行文章送過：觀點文不再發


def test_replacement_ignores_ordinary_and_unapproved_entries(tmp_path, monkeypatch):
    _replacement(tmp_path, monkeypatch, replaces_regular=False)
    assert dp.publish_replacement(THU, api=_SendApi(), now=EVENING) is False
    _replacement(tmp_path, monkeypatch, approved=False)
    assert dp.publish_replacement(THU, api=_SendApi(), now=EVENING) is False


def test_main_does_not_send_flagship_after_regular_when_replacement_failed(tmp_path, monkeypatch):
    _replacement(tmp_path, monkeypatch)
    sent = []
    monkeypatch.setattr(dp, "publish_replacement", lambda day, dry_run=False: False)
    monkeypatch.setattr(dp, "run", lambda day, dry_run=False: sent.append("regular") or 0)
    monkeypatch.setattr(dp, "publish_flagship", lambda day, dry_run=False: sent.append("flagship"))
    assert dp.main(["--date", THU.isoformat()]) == 0 and sent == ["regular"]


def test_auto_notes_can_be_switched_off(monkeypatch, capsys):
    monkeypatch.setenv("SUBSTACK_NOTES_AUTOPOST", "off")
    dp.publish_note(dp.Candidate(dp.DRAFTS_DIR / "nope", {}, dp.PODCAST, "h", "1", ""), "https://x")   # 不貼、不寄信、不叫模型
    assert "已停用" in capsys.readouterr().out


def test_routine_posts_move_to_the_evening_slot_from_dec_22():
    """主編 2026-12-10 選：12/22 起改 17:00 寄（一天仍只有一個寄出時段）。"""
    from datetime import date as _d
    assert dp.send_arm(_d(2026, 12, 21)) == "morning"
    assert dp.send_arm(_d(2026, 12, 22)) == "evening"
    assert dp.send_arm(_d(2027, 1, 8)) == "evening"


def test_retold_articles_can_be_retired(monkeypatch, capsys):
    """2026-12-22 主編：不再把節目改寫成文章；沒有自己審題的稿就不發，也不碰 Substack。"""
    told = []
    monkeypatch.setattr(dp, "notify", lambda *a: told.append(a))
    monkeypatch.setattr(dp, "slot_now", lambda now=None: "evening")
    monkeypatch.setattr(dp, "_load_ledger", lambda: pytest.fail("不該走到例行文章"))
    import dotenv
    monkeypatch.setattr(dotenv, "load_dotenv", lambda *a, **k: None)
    monkeypatch.setenv("ESSAYS_ONLY", "1")
    assert dp.regular_articles_on() is False and dp.run(THU) == 0
    assert "已停用" in capsys.readouterr().out and len(told) == 1
    monkeypatch.setenv("ESSAYS_ONLY", "0")
    assert dp.regular_articles_on() is True
