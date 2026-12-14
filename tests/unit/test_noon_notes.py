"""每日一題的 Notes（2026-12-10）：只用他說過的話、沒過檢查不貼、一天最多一則、不附連結。測資全是假的。"""
import json
from datetime import date

import pytest

from substack_radar import noon_notes as nn

DAY = date(2030, 1, 2)

NOON = {
    "date": "2030-01-02",
    "question": {
        "text": "你一月寫過，存錢最難的是忍住先犒賞自己。現在還這樣想嗎？",
        "options": ["更確定了", "改觀了", "看情況", "沒想過"],
        "answer": "更確定了", "answer_desc": "先存再花，比較守得住",
        "followup": {"text": "那你現在怎麼做？", "options": ["薪水一進來先轉走", "記帳", "不帶卡", "找人監督"],
                     "answer": "薪水一進來先轉走", "answer_desc": "剩下的才是能花的錢"},
    },
}
LEDGER = {"beliefs": [
    {"id": "B9", "topic": "存錢", "related": ["B8"], "history": [
        {"date": "2030-01-01", "source": "https://example.com/p/x",
         "quote": "存錢最難的不是收入太少，而是每個月都想先犒賞自己。", "stance": "摘要甲不進白名單：公司"},
        {"date": "2030-01-02", "source": "每日一題", "quote": "", "stance": "更確定了（選項原文）"}]},
    {"id": "B8", "topic": "花錢", "history": [
        {"date": "2029-12-01", "source": "親口", "quote": "花錢前我會先等三天", "stance": "摘要乙不進白名單：老闆"}]},
    {"id": "B7", "topic": "無關", "history": [
        {"date": "2029-11-01", "source": "親口", "quote": "我爸爸教我的", "stance": ""}]},
]}
EXPERIENCES = """## E9 存錢
- 現在（2030-01-02 他選的）：薪水一進來先轉走。
- 怎麼用：不得編造金額。

## E8 別的
- 原話（2029-11-01）：家人很重要。
"""

GOOD = ("一月我寫過一句話：存錢最難的不是收入太少，而是每個月都想先犒賞自己。\n\n"
        "瑞瑞拿這句回來問我，現在還這樣想嗎？我的答案是更確定了。先存再花，比較守得住。\n\n"
        "我現在的做法很土：薪水一進來先轉走，剩下的才是能花的錢。這樣就不用每個月跟自己討價還價。\n\n"
        "你的錢，是先存再花，還是先花再存？")


@pytest.fixture
def private(tmp_path, monkeypatch):
    monkeypatch.setattr(nn, "PRIVATE", tmp_path)
    (tmp_path / "noon_2030-01-02.json").write_text(json.dumps(NOON, ensure_ascii=False), encoding="utf-8")
    (tmp_path / "belief_ledger.json").write_text(json.dumps(LEDGER, ensure_ascii=False), encoding="utf-8")
    (tmp_path / "hsin_experiences.md").write_text(EXPERIENCES, encoding="utf-8")
    return tmp_path


def _saved(private):
    return json.loads((private / "noon_2030-01-02.json").read_text(encoding="utf-8"))


def _set_note(private, note):
    data = _saved(private)
    data["note"] = note
    (private / "noon_2030-01-02.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def test_whitelist_holds_only_what_he_said_or_picked(private):
    m = nn.material(DAY, NOON)
    for said in ("更確定了", "先存再花，比較守得住", "薪水一進來先轉走", "存錢最難的不是收入太少", "花錢前我會先等三天",
                 "E9 存錢", "一月"):
        assert said in m
    assert "改觀了" not in m and "記帳" not in m              # 他沒選的選項不算他說的
    assert "我爸爸教我的" not in m and "E8" not in m          # 跟今天無關的條目不進來
    assert "摘要甲" not in m and "摘要乙" not in m            # 有原話的那筆，只收原話、不收我們寫的摘要


def test_a_grounded_note_passes(private):
    assert nn.check(GOOD, nn.material(DAY, NOON)) == []


@pytest.mark.parametrize("note, problem", [
    ("我覺得要存錢。\n\n你呢？\n\n好嗎？", "字數"),
    (GOOD.replace("\n\n", "", 2), "分了 2 段"),
    (GOOD.replace("先花再存？", "先花再存？https://x.com"), "網址"),
    (GOOD.replace("先轉走", "先轉走 3 成"), "數字"),
    (GOOD.replace("我現在的做法", "我老婆說我現在的做法"), "老婆"),
    (GOOD.replace("我現在的做法", "我同事說我現在的做法"), "同事"),
    (GOOD.replace("我現在的做法", "我十年來的做法"), "時間或數量"),
    (GOOD.replace("我的答案是", "我選的選項是"), "幕後"),
    (GOOD.replace("瑞瑞拿這句", "Gemini 拿這句"), "模型名稱"),
    (GOOD.replace("是先存再花，還是先花再存？", "先存再花比較好。"), "最後一段"),
    (GOOD.replace("先存再花，比較守得住。", "值得注意的是，先存再花比較守得住。"), "AI 套話"),
])
def test_check_catches_what_would_put_words_in_his_mouth(private, note, problem):
    issues = nn.check(note, nn.material(DAY, NOON))
    assert any(problem in i for i in issues), issues


def test_quantities_he_said_himself_are_fine(private):
    note = GOOD.replace("討價還價。", "討價還價。花錢前我也會先等三天。")
    assert nn.check(note, nn.material(DAY, NOON)) == []


def test_parse_note_needs_tags_and_tidies_paragraphs():
    assert nn.parse_note("好的\n<note>第一段\n第二段\r\n\n\n第三段</note>\n以上") == "第一段\n\n第二段\n\n第三段"
    assert nn.parse_note("沒有標籤的一段話") == ""


def test_write_feeds_problems_back_and_keeps_only_a_passing_note(private):
    prompts, replies = [], iter(["<note>太短了。</note>", f"<note>{GOOD}</note>"])

    def chat(prompt):
        prompts.append(prompt)
        return next(replies), "fake-model"

    out = nn.write(DAY, chat=chat)
    assert out["ok"] and out["tries"] == 2 and out["by"] == "fake-model"
    assert "上一版沒過" in prompts[1] and "字數" in prompts[1] and "太短了" in prompts[1]
    assert "上一版沒過" not in prompts[0]
    saved = _saved(private)
    assert saved["note"] == out["note"] and nn.check(saved["note"], nn.material(DAY, saved)) == []
    assert "note_rejected" not in saved and "note_posted" not in saved


def test_write_gives_up_after_three_tries_without_touching_note(private):
    out = nn.write(DAY, chat=lambda p: ("我忘了加標籤", "fake-model"))
    assert not out["ok"] and out["tries"] == 3
    saved = _saved(private)
    assert "note" not in saved and saved["note_rejected"] == ""


def test_post_only_a_passing_note_and_only_once_a_day(private):
    _set_note(private, GOOD)
    sent = []
    url = nn.post(DAY, poster=lambda text: sent.append(text) or "https://substack.com/note/c-1")
    assert url == "https://substack.com/note/c-1" and sent == [GOOD]
    rows = [json.loads(x) for x in (private / nn.POSTED_LOG).read_text(encoding="utf-8").splitlines()]
    assert [(r["date"], r["url"]) for r in rows] == [("2030-01-02", url)]
    with pytest.raises(nn.NoteRefused, match="已經貼過"):
        nn.post(DAY, poster=lambda text: sent.append(text) or "https://substack.com/note/c-2")
    assert len(sent) == 1
    with pytest.raises(nn.NoteRefused, match="已經貼過"):
        nn.write(DAY, chat=lambda p: (f"<note>{GOOD}</note>", "fake-model"))


def test_post_refuses_a_note_that_fails_the_check(private):
    _set_note(private, GOOD.replace("我現在的做法", "我老婆說我現在的做法"))
    sent = []
    with pytest.raises(nn.NoteRefused, match="沒過檢查"):
        nn.post(DAY, poster=lambda text: sent.append(text) or "https://substack.com/note/c-1")
    assert sent == [] and "note_posted" not in _saved(private)


def test_post_failure_is_not_recorded_as_posted(private):
    _set_note(private, GOOD)
    with pytest.raises(nn.NoteRefused, match="貼不出去"):
        nn.post(DAY, poster=lambda text: None)
    assert "note_posted" not in _saved(private) and not (private / nn.POSTED_LOG).exists()


def test_default_poster_sends_no_link(private, monkeypatch):
    from substack_radar import notes_desk

    _set_note(private, GOOD)
    calls = []
    monkeypatch.setattr(notes_desk, "post_note", lambda text, link, **kw: calls.append((text, link)) or "https://u")
    assert nn.post(DAY) == "https://u"
    assert calls == [(GOOD, "")]


def test_notes_are_written_as_me_and_my_ai_colleague(private):
    """2026-12-10 主編選定 Notes 寫法：我和 AI 的真實問答；12-14 取名瑞瑞、不用再寫「AI 同事」。"""
    note = GOOD.replace("瑞瑞拿這句回來問我", "有人拿這句回來問我")
    assert any("瑞瑞" in i for i in nn.check(note, nn.material(DAY, NOON)))
    assert nn.check(GOOD, nn.material(DAY, NOON)) == []


def test_ai_colleague_is_called_ruirui(private):
    """2026-12-14 主編：AI 同事以後都要有名字，選了瑞瑞（封面那隻機器人）。"""
    note = GOOD.replace("瑞瑞拿這句", "我的 AI 同事瑞瑞拿這句")
    assert any("不用寫「AI 同事」" in i for i in nn.check(note, nn.material(DAY, NOON)))
    note = GOOD.replace("瑞瑞拿這句", "同事瑞瑞拿這句")          # 不准讓人以為是真人同事
    assert any("同事" in i for i in nn.check(note, nn.material(DAY, NOON)))
    assert "瑞瑞" in nn.PROMPT
