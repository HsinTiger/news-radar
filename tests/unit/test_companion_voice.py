"""2026-12-10 主編：「我們的文章一直有一種很想要急著下結論，很想要急著把 takeaway 給讀者的那種感覺。但不要……
我們的文章應該是要有陪伴感，要有思考的過程，要有那個摩擦力在裡面。」

守住三件事：每個專欄都讀得到新的寫作原則、舊的「交一把尺／先給結論句」不會回來、開頭不再放 30 秒重點。"""
from __future__ import annotations

from pathlib import Path

from substack_radar import compose, composer
from substack_radar.style_gate import style_feedback

CONFIG = Path(composer.__file__).resolve().parent / "config"


def _system(mode, monkeypatch, column=None):
    if column:
        monkeypatch.setenv("SUBSTACK_COLUMN", column)
    else:
        monkeypatch.delenv("SUBSTACK_COLUMN", raising=False)
    profile = composer.resolve_editorial_profile(mode, override="weekly" if column == "hsin" else None)
    return composer._build_system_instruction(profile)


def test_every_column_reads_the_companionship_rules(monkeypatch):
    for mode, column in (("podcast", None), ("podcast", "ai"), ("company", None), ("morning", "hsin")):
        system = _system(mode, monkeypatch, column)
        assert "陪伴感與思考的摩擦力" in system, (mode, column)
        for habit in ("往返", "找證據、找故事", "認同與投射", "不急著下結論", "故事和例子必須真實"):
            assert habit in system, (mode, column, habit)
        assert "結尾不收成重點" in system or "停在" in system, (mode, column)


def test_no_column_still_asks_for_a_ruler_or_a_takeaway():
    for path in CONFIG.glob("editorial_*.md"):
        text = path.read_text(encoding="utf-8")
        assert "一把尺" not in text, path.name
        assert "值得帶走的判斷" not in text, path.name


def test_writer_prompt_lets_stories_come_before_conclusions(monkeypatch):
    from tests.unit.test_substack_research_writer_contract import _brief, _sources

    monkeypatch.delenv("SUBSTACK_COLUMN", raising=False)
    profile = composer.resolve_editorial_profile("podcast")
    prompt = composer._build_user_prompt(raw_title="x", raw_content="y", mode="podcast", topic_category="ai_model",
                                         editorial_note="", profile=profile,
                                         research_brief=_brief(), research_sources=_sources())
    assert "先給結論句" not in prompt and "你的大方向判斷是什麼" not in prompt
    assert "先讓讀者看到一個故事、場景或證據" in prompt
    assert "一個讓讀者看見的故事或例子" in prompt              # 故事段落不會被資訊價值閘門刪掉
    assert "不帶數字、不引台詞，不拿來當證據" in prompt         # 素材外的故事只能當類比


def test_quick_points_box_is_off_unless_switched_on(monkeypatch):
    points = ["第一點", "第二點", "第三點"]
    monkeypatch.delenv("SUBSTACK_KEY_POINTS", raising=False)
    assert compose.with_key_points("HEADER\n\n", points) == "HEADER\n\n"
    monkeypatch.setenv("SUBSTACK_KEY_POINTS", "1")
    assert "30 秒看重點" in compose.with_key_points("HEADER\n\n", points)
    assert compose.with_key_points("HEADER\n\n", []) == "HEADER\n\n"


def test_takeaway_phrases_are_flagged_and_subhead_advice_no_longer_demands_conclusions():
    body = "# 主標\n\n昨天下午三點，我打開終端機。\n\n一句話總結，這件事就是成本。\n"
    assert any("一句話總結" in str(i) for i in style_feedback(body))
    labels = "# 主標\n\n昨天下午三點，我打開終端機。\n\n## 成本\n\n他說很貴。\n\n## 風險\n\n他說很險。\n"
    advice = [i["建議改法"] for i in style_feedback(labels) if "小標像標籤" in i["問題"]]
    assert advice and "結論" not in advice[0].replace("不必在小標就下結論", "")


def test_chosen_positioning_and_styles_reach_the_right_columns(monkeypatch):
    """2026-12-10 主編在對話框選定：主攻錢與人生選擇、主打陪伴讀者；週日書信體、週一四故事型非虛構。"""
    hsin = _system("morning", monkeypatch, "hsin")
    podcast = _system("podcast", monkeypatch)
    ai = _system("podcast", monkeypatch, "ai")
    for system in (hsin, podcast, ai):
        assert "陪伴讀者" in system and "領薪水、想翻身的人" in system
    assert "收信人是「領薪水、想翻身的你」" in hsin
    assert "來賓、他講到的人，或故事組找到的人" in podcast
    assert "跟著一個人或一個團隊走" in ai


def test_ai_column_ties_back_to_the_salaried_reader(monkeypatch):
    """主編 2026-12-10 選：週四智取未來照寫 AI，但每篇扣回領薪水的你。"""
    ai = _system("podcast", monkeypatch, "ai")
    assert "扣回領薪水的你" in ai and "這會怎麼改變領薪水的你" in ai


def test_every_article_ends_by_inviting_the_reader_to_reply(monkeypatch):
    """2026-12-11 主編選：每篇結尾都邀讀者回信或留言（近半年讚、留言幾乎都是 0）。問題要這篇才問得出來。"""
    for mode, column in (("podcast", None), ("podcast", "ai"), ("company", None), ("morning", "hsin")):
        system = _system(mode, monkeypatch, column)
        assert "每篇結尾都邀讀者回應" in system and "大約三篇一次" not in system, (mode, column)
    from tests.unit.test_substack_research_writer_contract import _brief, _sources

    monkeypatch.delenv("SUBSTACK_COLUMN", raising=False)
    profile = composer.resolve_editorial_profile("podcast")
    prompt = composer._build_user_prompt(raw_title="x", raw_content="y", mode="podcast", topic_category="ai_model",
                                         editorial_note="", profile=profile,
                                         research_brief=_brief(), research_sources=_sources())
    assert "請他直接回信或留言" in prompt and "不要固定用回信問題" not in prompt


def test_style_check_flags_a_full_article_that_ends_without_asking():
    story = "那天晚上我在部門聚餐聽到一句話，回家想了很久。" * 50     # 超過 1,000 字才算完整文章
    flat = "# 主標\n\n" + story + "\n\n我現在還在想這件事，也許明年會有答案。\n"
    asks = "# 主標\n\n" + story + "\n\n你第一份工作做了幾年才覺得自己不急了？直接回這封信跟我說。\n"
    assert any("結尾沒有邀讀者回應" in i["問題"] for i in style_feedback(flat))
    assert not any("結尾沒有邀讀者回應" in i["問題"] for i in style_feedback(asks))
    assert not any("結尾沒有邀讀者回應" in i["問題"] for i in style_feedback("他用一把尺量了桌子。"))   # 短片段不檢查
