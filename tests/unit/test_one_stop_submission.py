"""一站式投稿（2026-12-14）：目的地一路帶到 Mac、Note 送審按貼才貼、錄音與連結變素材、FB 勾了才發。"""
import base64
import json
import sys

import pytest

from scripts import drain_substack, submit_substack
from scripts.submission_dispatch import build_dispatch
from substack_radar import audio_submission, link_material, noon_notes, submission_social


def _sub(mode, platforms):
    return {"id": "sub-12345678", "target": "substack", "source_type": "text", "content": "body",
            "note": "", "platforms": platforms, "mode": mode}


# ---------- 雲端派送 ----------

@pytest.mark.parametrize("mode,platforms,dest,immediate", [
    ("social_only", ["substack_note", "facebook"], "fb,note", "true"),
    ("social_only", ["substack_note"], "note", "true"),
    ("draft_priority", ["substack_note"], "article,note", "true"),
    ("publish_now", ["facebook"], "article,fb", "true"),
    ("draft_priority", [], "article", "true"),       # 舊投稿：只寫文章
    ("draft", [], "article", "false"),
])
def test_dispatch_carries_destinations(mode, platforms, dest, immediate):
    inputs = build_dispatch(_sub(mode, platforms)).inputs
    assert inputs["destinations"] == dest and inputs["immediate"] == immediate


def test_workflow_passes_destinations_through_env_not_inline_shell():
    wf = (submit_substack.REPO / ".github" / "workflows" / "substack-submit.yml").read_text(encoding="utf-8") \
        if hasattr(submit_substack, "REPO") else open(".github/workflows/substack-submit.yml", encoding="utf-8").read()
    assert "SUBMISSION_DESTINATIONS: ${{ inputs.destinations }}" in wf
    assert '--destinations "$SUBMISSION_DESTINATIONS"' in wf


# ---------- 雲端入庫 ----------

def test_destinations_become_tags(monkeypatch, tmp_path):
    monkeypatch.setattr(submit_substack.dbmod, "DB_PATH", tmp_path / "news_radar.db")
    submit_substack.dbmod.init_db()
    monkeypatch.setattr(submit_substack, "_DEST_TAGS", ["dest:fb", "dest:note"])
    result = submit_substack.process_text("一站式投稿的測試素材，" * 10, "", immediate=True,
                                          submission_id="sub-12345678")
    assert result["status"] == "created"
    conn = submit_substack.dbmod.get_conn()
    try:
        tags = set(json.loads(conn.execute("SELECT tags FROM news_items").fetchone()[0]))
    finally:
        conn.close()
    assert {"dest:fb", "dest:note", "control_submission:sub-12345678", "immediate"} <= tags


def test_unknown_destination_is_rejected(monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["submit_substack.py", "--text", "x", "--destinations", "article,ig"])
    assert submit_substack.main() == 1
    assert "unknown destinations" in capsys.readouterr().out


# ---------- Mac 端怎麼寫 ----------

def test_compose_plan_follows_destination_tags():
    legacy = drain_substack.compose_plan({"publish_now", "control_submission:abc12345"})
    assert legacy["flags"] == ["--require-substack-draft", "--publish-now"] and not legacy["note_only"]
    both = drain_substack.compose_plan({"dest:article", "dest:fb", "dest:note", "control_submission:abc12345"})
    assert both["flags"] == ["--require-substack-draft", "--fb", "--want-note", "--submission-id", "abc12345"]
    fb_only = drain_substack.compose_plan({"dest:fb", "publish_now", "control_submission:abc12345"})
    assert fb_only["flags"][:2] == ["--no-draft", "--fb"] and "--publish-now" not in fb_only["flags"]
    note_only = drain_substack.compose_plan({"dest:note", "control_submission:abc12345"})
    assert note_only["note_only"] and note_only["submission_id"] == "abc12345"


def _flag(plan, name):
    flags = plan["flags"]
    return flags[flags.index(name) + 1] if name in flags else None


def test_same_material_twice_reports_fb_to_the_submission_that_asked(monkeypatch, tmp_path):
    """2026-12-16 實際發生：同一支 YouTube 兩秒內投兩次，先只勾草稿、再勾草稿＋FB，併成同一篇。
    以前 FB 結果回給編號排前面的那筆（只勾草稿），勾了 FB 的那筆一直顯示「FB 等文章寫好」。
    走真的入庫（第二次併進同一筆）→ Mac 端排程，FB 要回給第二筆。"""
    monkeypatch.setattr(submit_substack.dbmod, "DB_PATH", tmp_path / "news_radar.db")
    submit_substack.dbmod.init_db()
    text = "同一份素材投了兩次的測試，" * 10
    # 編號刻意讓「只勾草稿」那筆排序在前（12-16 就是這樣錯的）
    monkeypatch.setattr(submit_substack, "_DEST_TAGS", ["dest:article"])
    assert submit_substack.process_text(text, "", immediate=True, submission_id="aaa-draft-only")["status"] == "created"
    monkeypatch.setattr(submit_substack, "_DEST_TAGS", ["dest:article", "dest:fb"])
    assert submit_substack.process_text(text, "", immediate=True, submission_id="zzz-with-fb")["status"] == "already_exists"
    conn = submit_substack.dbmod.get_conn()
    try:
        raw = conn.execute("SELECT tags FROM news_items").fetchone()[0]
    finally:
        conn.close()
    plan = drain_substack.compose_plan(drain_substack._candidate_tags(raw))
    assert plan["article"] and "--fb" in plan["flags"] and "--publish-now" not in plan["flags"]
    assert plan["fb_ids"] == ["zzz-with-fb"]
    assert _flag(plan, "--submission-id") == "zzz-with-fb"
    assert _flag(plan, "--fb-submission-ids") is None          # 只有一筆要 FB，就是 --submission-id 那筆


def test_note_goes_only_to_the_latest_submission_that_asked():
    """兩筆都勾 Note 併成一篇：只交給最新那筆，不然會出現兩則一樣的 Note 等你按貼。"""
    tags = ["control_submission:b-old", "control_dest:b-old:note", "dest:note",
            "control_submission:a-new", "control_dest:a-new:note"]
    plan = drain_substack.compose_plan(tags)
    assert plan["note_only"] and plan["submission_id"] == "a-new"


def test_fb_from_one_submission_note_from_another():
    """先投草稿＋FB，再投草稿＋Note：FB 結果回第一筆，Note 交給第二筆。"""
    tags = ["control_submission:first", "control_dest:first:article", "control_dest:first:fb",
            "dest:article", "dest:fb",
            "control_submission:second", "control_dest:second:article", "control_dest:second:note", "dest:note"]
    plan = drain_substack.compose_plan(tags)
    assert plan["fb_ids"] == ["first"]
    assert _flag(plan, "--submission-id") == "second"
    assert _flag(plan, "--fb-submission-ids") == "first"
    assert "--want-note" in plan["flags"] and "--fb" in plan["flags"]


def test_draft_only_submission_never_gets_fb_or_note_flags():
    """只勾草稿：只建草稿，不寄信、不發 FB、不寫 Note。"""
    plan = drain_substack.compose_plan(["control_submission:only", "control_dest:only:article", "dest:article"])
    assert plan["flags"] == ["--require-substack-draft", "--submission-id", "only"]


# ---------- Note：瑞瑞寫、程式把關、主編按貼才貼 ----------

MATERIAL = "作者說存錢最難的不是收入，而是每個月都想先犒賞自己。他的做法是薪水一進來先轉走，剩下的才是能花的錢。"
GOOD_NOTE = ("我今天讀到一篇談存錢的文章，作者說存錢最難的不是收入，而是每個月都想先犒賞自己。\n\n"
             "這句話讓我停下來想了一下。很多人以為只要收入變多就能存下錢，可是錢變多以後花得也更兇。\n\n"
             "作者的做法很簡單：薪水一進來先轉走，剩下的才是能花的錢，不用每個月跟自己討價還價。\n\n"
             "你的薪水一進帳，第一件事是做什麼？")


def test_submission_note_does_not_need_ruirui():
    assert noon_notes.check(GOOD_NOTE, MATERIAL) != []                 # 每日一題的規矩：要有瑞瑞
    assert noon_notes.check(GOOD_NOTE, MATERIAL, ruirui=False) == []


def test_write_note_rewrites_until_it_passes():
    replies = iter(["<note>太短了</note>", f"<note>{GOOD_NOTE}</note>"])
    prompts = []

    def chat(prompt):
        prompts.append(prompt)
        return next(replies), "fake-model"
    note, issues, model = submission_social.write_note(MATERIAL, "", chat=chat)
    assert issues == [] and note == GOOD_NOTE and len(prompts) == 2
    assert "上一版沒過" in prompts[1]


def _recorder():
    calls = []

    def call(method, path, body=None):
        calls.append((method, path, body))
        return {"ok": True}
    return calls, call


def test_propose_sends_full_text_and_never_posts(monkeypatch, tmp_path):
    monkeypatch.setattr(submission_social, "PROPOSALS_DIR", tmp_path)
    calls, call = _recorder()
    result = submission_social.propose_note("sub-12345678", MATERIAL, chat=lambda p: (f"<note>{GOOD_NOTE}</note>", "m"),
                                            call=call)
    assert result == submission_social.PROPOSED
    assert calls == [("POST", "/api/submissions/sub-12345678/note-proposal", {"text": GOOD_NOTE})]


def test_propose_reports_reason_when_note_fails_checks(monkeypatch, tmp_path):
    monkeypatch.setattr(submission_social, "PROPOSALS_DIR", tmp_path)
    calls, call = _recorder()
    result = submission_social.propose_note("sub-12345678", MATERIAL, chat=lambda p: ("<note>短</note>", "m"),
                                            call=call)
    assert result == submission_social.REJECTED and "error" in calls[0][2]


def test_note_only_with_too_little_material_reports_and_finishes(monkeypatch, tmp_path):
    monkeypatch.setattr(submission_social, "PROPOSALS_DIR", tmp_path)
    calls, call = _recorder()
    assert submission_social.note_only("sub-12345678", "短", call=call) == 0
    assert "太少" in calls[0][2]["error"]


def test_post_approved_posts_once_and_reports(monkeypatch, tmp_path):
    monkeypatch.setattr(submission_social, "POSTED_LEDGER", tmp_path / "posted.jsonl")
    posted = []

    def call(method, path, body=None):
        if method == "GET":
            return {"notes": [{"submission_id": "sub-12345678", "proposal_id": 7, "text": GOOD_NOTE}]}
        posted.append((path, body))
        return {"ok": True}

    def poster(text):
        posted.append(("poster", text))
        return "https://substack.com/note/c-1"
    assert submission_social.post_approved(poster=poster, call=call) == 1
    assert ("poster", GOOD_NOTE) in posted
    assert ("/api/submissions/sub-12345678/note-result", {"status": "posted", "url": "https://substack.com/note/c-1"}) in posted
    # 回報失敗、下一輪又看到同一則：照帳本補報，不重貼
    posted.clear()
    assert submission_social.post_approved(poster=poster, call=call) == 0
    assert not any(p[0] == "poster" for p in posted)


# ---------- 錄音、連結變素材 ----------

def _chunks(data: bytes, mime="audio/mp4"):
    return [{"idx": 100, "mime": mime, "data_b64": base64.b64encode(data).decode()}]


def test_audio_as_my_view_goes_into_the_brief():
    body = "[[AUDIO:sub-12345678:1:view]]\n\n補充文字"
    out, brief, n = audio_submission.resolve(body, {"angle": "a"}, fetch=lambda _id: _chunks(b"x"),
                                             transcribe=lambda _p: "我覺得年輕人不要急")
    assert "AUDIO" not in out and "補充文字" in out and brief["view"] == "我覺得年輕人不要急" and n > 0


def test_audio_as_material_becomes_a_block():
    out, brief, n = audio_submission.resolve("[[AUDIO:sub-12345678:2:material]]\n", {},
                                             fetch=lambda _id: _chunks(b"y") * 2, transcribe=lambda _p: "錄音內容")
    assert "# 錄音素材" in out and "錄音內容" in out and "view" not in brief


def test_audio_failure_leaves_no_marker():
    def boom(_id):
        raise RuntimeError("offline")
    out, _, n = audio_submission.resolve("[[AUDIO:sub-12345678:1:view]]\n文字", {}, fetch=boom)
    assert out == "文字" and n == 0
    assert audio_submission.resolve("沒有錄音", {}) == ("沒有錄音", {}, -1)


def test_links_in_text_are_fetched_but_not_youtube():
    body = "看這兩篇 https://example.com/a 和 https://youtu.be/xyz ，還有 https://example.com/short"
    fetched = []

    def fetch(url):
        fetched.append(url)
        return "內文" * 200 if url.endswith("/a") else "太短"
    out, n = link_material.resolve(body, fetch=fetch)
    assert n == 1 and "# 連結素材：https://example.com/a" in out
    assert fetched == ["https://example.com/a", "https://example.com/short"]


# ---------- compose 收新參數 ----------

def test_compose_accepts_one_stop_flags(monkeypatch):
    from substack_radar import compose
    monkeypatch.setattr(sys, "argv", ["compose.py", "morning", "--news-id", "x", "--no-draft", "--fb",
                                      "--want-note", "--submission-id", "sub-12345678"])
    args = compose.parse_args()
    assert args.fb and args.want_note and args.submission_id == "sub-12345678" and args.no_draft
    monkeypatch.setattr(sys, "argv", ["compose.py", "morning", "--news-id", "x", "--fb",
                                      "--submission-id", "b", "--fb-submission-ids", "a,b"])
    assert compose.parse_args().fb_submission_ids == "a,b"


# ---------- 2026-12-14 主編：錄音、截圖直接交給 Gemini，原檔備份到私人 repo ----------

from substack_radar import media_reader, screenshots


@pytest.fixture
def media_repo(tmp_path, monkeypatch):
    monkeypatch.setattr(media_reader, "MEDIA_REPO", tmp_path / "media")
    return tmp_path / "media"


def test_gemini_reads_audio_and_keeps_original_and_transcript(media_repo):
    asked = []

    def ask(parts, prompt):
        asked.append((parts, prompt))
        return "我覺得年輕人不要急", "fake-gemini"
    text = media_reader.read_audio("sub-12345678", b"voice-bytes", "audio/mp4", ask=ask, push=False)
    d = media_reader.folder("sub-12345678")
    assert text == "我覺得年輕人不要急" and asked[0][0] == [(b"voice-bytes", "audio/mp4")]
    assert (d / "audio.m4a").read_bytes() == b"voice-bytes"
    assert (d / "audio_transcript.md").read_text(encoding="utf-8").strip() == text
    assert json.loads((d / "meta.json").read_text(encoding="utf-8"))["audio"]["read_by"] == "fake-gemini"
    # 第二次（同一份投稿重寫）走快取，不再叫 Gemini
    assert media_reader.read_audio("sub-12345678", b"voice-bytes", "audio/mp4", ask=lambda *a: 1 / 0, push=False) == text


def test_gemini_failure_falls_back_to_local(media_repo):
    def boom(parts, prompt):
        raise RuntimeError("quota")
    text = media_reader.read_audio("sub-87654321", b"v", "audio/webm", ask=boom, local=lambda p: "本機轉的字",
                                   push=False)
    assert text == "本機轉的字"
    shots = media_reader.read_images("sub-87654321", [(b"img", "image/png")], ask=boom,
                                     local=lambda paths: "辨識出的字", push=False)
    assert shots == "辨識出的字" and (media_reader.folder("sub-87654321") / "shot1.png").exists()


def test_screenshots_go_to_gemini_by_default_and_skip_audio_rows():
    seen = []

    def read(sid, images):
        seen.append((sid, images))
        return "圖上的字（圖說：營收長條圖）"
    rows = [{"idx": 0, "mime": "image/jpeg", "data_b64": "aGk="}, {"idx": 100, "mime": "audio/mp4", "data_b64": "aGk="}]
    out, n = screenshots.resolve("[[SCREENSHOTS:abcd1234-ef:1]]\n\n補充", fetch=lambda sid: rows, read=read)
    assert seen == [("abcd1234-ef", [(b"hi", "image/jpeg")])] and "圖說" in out and n > 0


def test_audio_goes_to_gemini_by_default():
    out, brief, n = audio_submission.resolve("[[AUDIO:sub-12345678:1:view]]\n", {},
                                             fetch=lambda _id: _chunks(b"x"),
                                             read=lambda sid, data, mime: "直接聽出來的想法")
    assert brief["view"] == "直接聽出來的想法" and n > 0


def test_backup_refuses_to_push_a_non_private_repo(media_repo, monkeypatch):
    (media_repo / ".git").mkdir(parents=True)
    monkeypatch.setattr(media_reader, "_private_checked", None)
    calls = []

    class Done:
        def __init__(self, rc=0, out=""):
            self.returncode, self.stdout, self.stderr = rc, out, ""

    def run(cmd, **kw):
        calls.append(cmd)
        if cmd[:3] == ["gh", "repo", "view"]:
            return Done(0, "PUBLIC\n")
        if "diff" in cmd:
            return Done(1)
        return Done(0)
    assert media_reader.backup(run=run) is False
    assert not any("push" in c for c in calls)


# ---------- 補勾 FB／Note（2026-12-17 主編選「補做」）----------

@pytest.fixture
def late_env(monkeypatch, tmp_path):
    db = tmp_path / "news_radar.db"
    monkeypatch.setattr(submit_substack.dbmod, "DB_PATH", db)
    submit_substack.dbmod.init_db()
    monkeypatch.setattr(drain_substack, "DB", db)
    monkeypatch.setattr(drain_substack, "FOLLOWUPS_FILE", tmp_path / "followups.json")
    monkeypatch.setattr(drain_substack, "CLAIM_DIR", tmp_path / "claims")

    def submit(sid, dests):
        monkeypatch.setattr(submit_substack, "_DEST_TAGS", [f"dest:{d}" for d in dests])
        return submit_substack.process_text("同一份素材晚一點再投的測試，" * 10, "", immediate=True, submission_id=sid)

    def tags():
        conn = submit_substack.dbmod.get_conn()
        try:
            rid, raw = conn.execute("SELECT id, tags FROM news_items").fetchone()
        finally:
            conn.close()
        return rid, drain_substack._candidate_tags(raw)
    return submit, tags


def _handled():
    done = []
    return done, (lambda rid, sid, sub: done.append((sid, rid)) or True)


def _no_call(*_a, **_k):
    raise AssertionError("沒有待補的，不該去讀投稿紀錄（D1 讀取額度是全帳號共用）")


def test_late_resubmission_gets_its_fb_and_note_from_the_written_article(late_env):
    """文章寫好之後，同一份素材再投、補勾 FB＋Note：以前 drain 直接略過，投稿頁一直「等文章寫好」。
    現在用寫好的文章補做，而且只做一次。"""
    submit, tags = late_env
    submit("sub-first-01", ["article", "note"])
    rid, first_tags = tags()
    drain_substack._settle_composed(drain_substack.compose_plan(first_tags))   # 第一次寫稿完成
    done = {rid}
    assert submit("sub-late-001", ["article", "fb", "note"])["status"] == "already_exists"
    fb_done, fb = _handled()
    note_done, note = _handled()
    listed = {"submissions": [{"id": "sub-first-01", "fb_post": None, "note_post": {"state": "proposed"}},
                              {"id": "sub-late-001", "fb_post": None, "note_post": None}]}
    assert drain_substack.serve_late_requests(done, call=lambda *a: listed, fb=fb, note=note) == 2
    assert fb_done == [("sub-late-001", rid)] and note_done == [("sub-late-001", rid)]
    # 下一輪：都做過了，不再讀投稿紀錄、不重做
    assert drain_substack.serve_late_requests(done, call=_no_call, fb=fb, note=note) == 0
    assert len(fb_done) == 1 and len(note_done) == 1


def test_two_note_requests_in_one_compose_do_not_get_a_second_note(late_env):
    """同一次寫稿裡兩筆都勾 Note：照規則只給最新一筆，舊的那筆不能事後被「補」一則。"""
    submit, tags = late_env
    submit("sub-older-01", ["article", "note"])
    submit("sub-newer-01", ["article", "note"])
    rid, all_tags = tags()
    drain_substack._settle_composed(drain_substack.compose_plan(all_tags))
    fb_done, fb = _handled()
    note_done, note = _handled()
    assert drain_substack.serve_late_requests({rid}, call=_no_call, fb=fb, note=note) == 0
    assert note_done == [] and fb_done == []


def test_fb_already_reported_by_compose_is_not_redone(late_env):
    """正常寫稿時 FB 已經回報（排進時段）：投稿紀錄有結果就結案，不補第二次。"""
    submit, tags = late_env
    submit("sub-only-001", ["article", "fb"])
    rid, t = tags()
    drain_substack._settle_composed(drain_substack.compose_plan(t))
    fb_done, fb = _handled()
    listed = {"submissions": [{"id": "sub-only-001", "fb_post": {"state": "queued"}, "note_post": None}]}
    assert drain_substack.serve_late_requests({rid}, call=lambda *a: listed, fb=fb) == 0
    assert fb_done == []
    assert drain_substack.serve_late_requests({rid}, call=_no_call, fb=fb) == 0   # 已結案，不再讀


def test_items_still_being_written_are_left_to_compose(late_env):
    """還沒寫完（不在 done）的素材不補做：那是 compose 的事，補做只管已經寫好的。"""
    submit, _tags = late_env
    submit("sub-fresh-01", ["article", "fb", "note"])
    assert drain_substack.serve_late_requests(set(), call=_no_call) == 0


def test_dry_run_only_lists_what_it_would_do(late_env, capsys):
    submit, tags = late_env
    submit("sub-first-01", ["article"])
    rid, t = tags()
    drain_substack._settle_composed(drain_substack.compose_plan(t))
    submit("sub-late-001", ["article", "fb"])
    fb_done, fb = _handled()
    listed = {"submissions": [{"id": "sub-late-001", "fb_post": None, "note_post": None}]}
    assert drain_substack.serve_late_requests({rid}, dry_run=True, call=lambda *a: listed, fb=fb) == 0
    assert fb_done == [] and "補做 fb" in capsys.readouterr().out
