"""WO-14 判斷台：週一、週四從主編投過的稿挑一篇，以他的判斷當主線重寫（2026-12-22 主編：全自動）。"""
import json
import plistlib
from datetime import date
from pathlib import Path

import pytest

from substack_radar import judgment_desk as jd

DAY = date(2026, 12, 28)          # 週一
LEDGER = {"beliefs": [
    {"id": "B1", "topic": "驗收", "question": "工作卡在哪？", "history": [
        {"date": "2026-04-17", "quote": "瓶頸轉移到驗收", "stance": "瓶頸在驗收"},
        {"date": "2026-12-16", "stance": "改觀了：瓶頸早就移到定義需求"}]},
    {"id": "B2", "topic": "把控", "question": "敢直接交出去嗎？", "history": [{"date": "2026-12-04", "quote": "要有確定性的把控", "stance": "要把控"}]}]}
EXP = "# 庫\n## E5 工作不是唯一的支點\n- 現在：工作以外最撐得住的是家人。\n- 關鍵詞：職涯｜家人\n- 怎麼用：可以寫「最撐得住我的是家人」。\n"
P1 = "四月的時候，我以為工作會卡在驗收，東西寫得快，守住最後一關就好。到了十二月我改觀了，我現在覺得卡住的地方早就移到定義需求。"
P2 = "我後來會先問自己一件事，題目有沒有對齊。如果方向一開始就歪了，做得越快，白工也越多，加班吞下去的還是我們這些領薪水的人。"
BODY = "\n\n".join([P1, P2] * 9 + ["這個念頭我到現在還沒想通。如果連整理需求都能交給工具，我們靠什麼談加薪？"])


def bars(title, a, b, after, note="來源：來源片"):
    return {"type": "bars", "title": title, "unit": "條", "fmt": "{:.0f}", "note": note, "after": after,
            "items": [{"label": "人數", "value": a}, {"label": "路徑", "value": b, "hi": 1}]}


def draft(root, day, name, **meta):
    d = root / day / name
    d.mkdir(parents=True)
    m = {"title": name + "｜Hsin選觀點", "subtitle": "副標", "mode": "morning", "audit_warnings": [], "created_at": day + "T10:00:00"}
    m.update(meta)
    (d / "metadata.json").write_text(json.dumps(m, ensure_ascii=False), encoding="utf-8")
    (d / "Article_Substack.md").write_text(
        f"# {name}\n\n> 本篇根據：[來源片](https://youtu.be/abc123XYZ_-?si=1)\n\n內文說 10 個人有 45 條溝通路徑，97 人裡有 83 人用過。\n\n### 📚 本文取材\n- 不要這段", encoding="utf-8")
    return f"{day}/{name}"


def judgments():
    return jd.load_judgments(LEDGER, EXP)


def test_load_judgments_and_availability():
    js = judgments()
    assert [j["id"] for j in js] == ["B1", "B2", "E5"]
    assert "定義需求" in js[0]["latest"] and "瓶頸轉移到驗收" in js[0]["text"] and js[2]["kind"] == "experience"
    av = jd.available(js, [{"date": "2026-12-01", "main": "B1", "support": "B2", "folder": "x"}], DAY)
    assert av["main"] == ["B2", "E5"] and av["support"] == ["E5"]


def test_load_pool_filters_and_reads_source(tmp_path):
    ok = draft(tmp_path, "2026-12-13", "想加薪")
    draft(tmp_path, "2026-12-14", "podcast稿", title="podcast稿｜吹牛免稅")
    used = draft(tmp_path, "2026-12-15", "用過的")
    pub = draft(tmp_path, "2026-12-16", "發過的")
    draft(tmp_path, "2026-12-17", "主打", mode="flagship")
    draft(tmp_path, "2026-10-01", "太舊")
    pool = jd.load_pool(DAY, drafts_dir=tmp_path, published={pub}, used=[{"folder": used, "date": "2026-12-21", "main": "B2"}],
                        views={"abc123XYZ_-": "把管顧的能力放進職場"})
    assert [p["folder"] for p in pool] == [ok]
    p = pool[0]
    assert p["title"] == "想加薪" and p["view"] == "把管顧的能力放進職場" and p["source_title"] == "來源片"
    assert "45 條" in p["article"] and "不要這段" not in p["article"]


def _pool():
    return [{"folder": "2026-12-13/a", "date": "2026-12-13", "title": "想加薪", "subtitle": "", "source_title": "來源片",
             "source_url": "https://youtu.be/abc123XYZ_-", "view": "一句話", "article": "10 個人有 45 條溝通路徑。"}]


def check(title="工作卡住的地方變了", subtitle="我以前以為守住驗收就好", body=BODY, allowed="10 45", jt="家人"):
    return jd.check(title, subtitle, body, allowed=allowed, judgment_text=jt)


def test_check_accepts_good_piece():
    assert check() == []


@pytest.mark.parametrize("kw, needle", [
    ({"body": BODY[:300]}, "字數"),
    ({"body": BODY.replace("我", "他")}, "我太少"),
    ({"body": BODY.replace("四月的時候", "97% 的人", 1)}, "數字 97"),
    ({"body": BODY + "\n\n我記得 " + "、".join(map(str, range(1, 14))), "allowed": " ".join(map(str, range(1, 14)))}, "數字太多"),
    ({"body": "## 小標\n\n" + BODY}, "格式"),
    ({"body": "想像你今天要談加薪。\n\n" + BODY}, "假想讀者"),
    ({"body": P1 * 4 + "\n\n" + BODY[:900]}, "段落太長"),
    ({"body": "公司都在談導入。\n\n大家也都在學。\n\n" + BODY}, "開頭"),
    ({"body": BODY + "\n\n這不是能力問題，而是題目問題。這也不是態度，而是方向。"}, "句型"),
    ({"title": "加薪：你該先問什麼"}, "標題"),
    ({"body": BODY + "\n\n上個月我被主管叫去談。"}, "沒有依據"),
    ({"body": BODY + "\n\n我的老婆也這樣說。"}, "沒有依據"),
])
def test_check_rejects(kw, needle):
    issues = check(**kw)
    assert any(needle in i for i in issues), issues


def test_audit_keeps_only_verbatim_sentences():
    out = jd.audit(BODY, "判斷", chat=lambda p: json.dumps(["這個念頭我到現在還沒想通", "文章裡沒有的句子"], ensure_ascii=False))
    assert out == ["這個念頭我到現在還沒想通"]
    assert jd.audit(BODY, "判斷", chat=lambda p: "壞掉") == ["稽核沒有回應"]


def test_chart_specs_keep_only_verifiable_charts():
    item, piece = {**_pool()[0], "article": "10 個人有 45 條溝通路徑，出自來源片。加密貨幣是 -5.8%。"}, {"title": "t", "subtitle": "s", "body": BODY + "\n\n10 個人就有 45 條路徑。"}
    bad = [bars("自己算的", 10, 55, 1), bars("沒有出處", 10, 45, 1, note="來源：某某智庫"), bars("位置錯", 10, 45, 99), {"type": "pie"}, "x"]
    got = jd.chart_specs(piece, item, chat=lambda p: "好的\n```json\n" + json.dumps([*bad, bars("第一張", 10, 45, 3), bars("負數", 5.8, 45, 3)], ensure_ascii=False) + "\n```")
    assert [c["title"] for c in got] == ["第一張", "負數"] and [c["after"] for c in got] == [3, 4]
    calls = []
    got = jd.chart_specs(piece, item, chat=lambda p: calls.append(p) or json.dumps([bars("自己算的", 10, 55, 1)], ensure_ascii=False))
    assert got == [] and len(calls) == 3 and "55" in calls[1] and "圖表規格" in calls[0] and "[1]" in calls[0]


def test_challenge_only_reports_unanswered_objections():
    item = _pool()[0]
    assert jd.challenge(BODY, item, chat=lambda p: '{"weakest": "沒解釋為什麼", "answered": false}') == "沒解釋為什麼"
    for raw in ('{"weakest": "x", "answered": true}', "[]", "壞掉"):
        assert jd.challenge(BODY, item, chat=lambda p, raw=raw: raw) is None


def test_two_charts_of_the_same_numbers_count_as_one():
    """2026-12-22 樣稿：兩張圖都是 94／55／38，只是第二張多一欄全球。"""
    item = {**_pool()[0], "article": "來源片：台灣 94%、55%、38%，全球 92%、58%、52%；另一份調查 64.9%、66.9%。"}
    trio = {"type": "bars", "title": "第一張", "unit": "%", "note": "來源：來源片", "after": 1, "items": [{"label": x, "value": v} for x, v in zip("甲乙丙", (94, 55, 38))]}
    twin = {"type": "pairs", "title": "同一組數字", "unit": "%", "note": "來源：來源片", "after": 2, "names": ["台灣", "全球"],
            "items": [{"label": x, "a": a, "b": b} for x, a, b in zip("甲乙丙", (94, 55, 38), (92, 58, 52))]}
    asked = []

    def chat(p):
        asked.append(p)
        return json.dumps([trio, twin] if len(asked) == 1 else [trio, bars("另一份調查", 64.9, 66.9, 3)], ensure_ascii=False)
    text = BODY + "\n\n每天用的人裡，38% 覺得薪水有提升。64.9% 的人沒調薪。"
    got = jd.chart_specs({"title": "t", "subtitle": "s", "body": text}, item, chat=chat)
    assert [c["title"] for c in got] == ["第一張", "另一份調查"] and len([p for p in asked if "圖表規格" in p]) == 2 and "換另一組數據" in asked[1]


def test_charts_must_belong_to_the_text_and_never_draw_a_made_up_zero():
    item = {**_pool()[0], "article": "來源片：96% 的高層、77% 的員工、0 個例外；31%、25%、16%。"}
    zero = {"type": "pairs", "title": "拿 0 當空格", "unit": "%", "note": "來源：來源片", "after": 1, "names": ["高層", "員工"], "items": [{"label": "預期", "a": 96, "b": 0}, {"label": "感受", "a": 0, "b": 77}]}
    asked = []
    got = jd.chart_specs({"title": "t", "subtitle": "s", "body": BODY + "\n\n77% 的員工覺得工作變多。"}, item,
                         chat=lambda p: asked.append(p) or json.dumps([zero, bars("跟內文無關", 31, 25, 2), bars("高層和員工", 96, 77, 3)], ensure_ascii=False))
    assert [c["title"] for c in got] == ["高層和員工"] and "不可以拿 0 當空格" in asked[1] and "跟正文無關" in asked[1]


def test_accepted_charts_survive_to_the_next_round():
    item = {**_pool()[0], "article": "來源片：96%、77%、31%、25%。"}
    asked, text = [], BODY + "\n\n77% 的員工覺得工作變多，31% 擔心隱私。"
    answers = [[bars("高層和員工", 96, 77, 1), bars("沒有出處", 31, 25, 2, note="來源：某某智庫")], [bars("擔心什麼", 31, 25, 2)], {"1": "ok", "2": "ok"}]
    got = jd.chart_specs({"title": "t", "subtitle": "s", "body": text}, item, chat=lambda p: asked.append(p) or json.dumps(answers[len(asked) - 1], ensure_ascii=False))
    assert [c["title"] for c in got] == ["高層和員工", "擔心什麼"] and "已經收下的圖" in asked[1] and "高層和員工" in asked[1]


def test_a_chart_title_must_match_its_numbers():
    pair = {"type": "pairs", "title": "台灣都輸全球", "note": "來源：PwC 台灣", "after": 1, "names": ["台灣", "全球"], "items": [{"label": "甲", "a": 94, "b": 92}, {"label": "乙", "a": 38, "b": 52}]}
    say = lambda o: (lambda p: json.dumps(o, ensure_ascii=False))        # noqa: E731
    assert jd._honest_titles([pair], chat=say({"1": "台灣只有薪水那項輸給全球"}))[0]["title"] == "台灣只有薪水那項輸給全球"
    assert jd._honest_titles([pair], chat=say({"1": "台灣只輸一項，圖裡也沒其他國家"}))[0]["title"] == "PwC 台灣的調查結果"              # 檢查員的評語不可以變成標題
    assert jd._honest_titles([pair], chat=say({"1": "台灣輸了 14 個百分點"}))[0]["title"] == "PwC 台灣的調查結果"                  # 自己算的數字不收
    assert jd._honest_titles([pair], chat=say({"1": "ok"})) == [pair] and jd._honest_titles([pair], chat=lambda p: "壞掉") == [pair]
