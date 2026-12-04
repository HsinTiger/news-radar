"""WO-6 extra edge-case tests for composer experience injection and style_gate checks."""
from __future__ import annotations

from substack_radar import composer
from substack_radar.style_gate import load_experiences, style_feedback


def test_hsin_experiences_path_constant_and_all_profiles(monkeypatch, tmp_path):
    assert composer.HSIN_EXPERIENCES_PATH == composer.CONFIG_DIR / "hsin_experiences.md"
    profiles = (
        composer.DAILY_PROFILE,
        composer.WEEKLY_PROFILE,
        composer.PODCAST_PROFILE,
        composer.COMPANY_PROFILE,
        composer.AI_PROFILE,
        composer.HSIN_PROFILE,
    )
    common_text = composer.COMMON_EDITORIAL_PATH.read_text(encoding="utf-8").strip()
    exp_text = composer.HSIN_EXPERIENCES_PATH.read_text(encoding="utf-8").strip()
    for profile in profiles:
        brief = composer.load_editorial_brief(profile)
        assert brief.count("# Hsin 經歷庫") == 1
        assert brief.index(common_text) < brief.index(exp_text) < brief.index(
            profile.brief_path.read_text(encoding="utf-8").strip()
        )

    monkeypatch.setattr(composer, "HSIN_EXPERIENCES_PATH", tmp_path / "missing.md")
    brief_without_exp = composer.load_editorial_brief(composer.DAILY_PROFILE)
    assert "# Hsin 經歷庫" not in brief_without_exp


def test_load_experiences_default_and_non_experience_sections(tmp_path):
    exps = load_experiences()
    assert [e["id"] for e in exps] == ["E1", "E2"]
    assert "逆勢做左側" in exps[0]["title"]
    assert "左側" in exps[0]["keywords"]
    assert "討論策略" in exps[1]["keywords"]

    custom = tmp_path / "exp.md"
    custom.write_text(
        "# 標題\n\n"
        "## E10 測試標題\n"
        "- 關鍵詞：甲｜乙 ｜ 丙\n\n"
        "## Example 忽略這段\n"
        "- 關鍵詞：不該出現\n\n"
        "## 寫作方向\n"
        "- 關鍵詞：也不該出現\n",
        encoding="utf-8",
    )
    parsed = load_experiences(custom)
    assert parsed == [{"id": "E10", "title": "測試標題", "keywords": ["甲", "乙", "丙"]}]


def test_opening_hypothetical_skips_frontmatter_and_checks_first_prose():
    art = (
        "# 主標\n\n"
        "*斜體副標*\n\n"
        "> 專欄自述\n\n"
        "**30 秒看重點**\n\n"
        "- 第一點說明\n"
        "* 第二點說明\n\n"
        "假設你今天打開手機，看到股價跌停。"
    )
    items = [i for i in style_feedback(art) if "假設你" in i["問題"]]
    assert len(items) == 1
    assert items[0]["建議改法"] == "開場改成真實的人或有日期的時刻，假設情境移到正文中段。"

    bold_edge = "# 主標\n\n**假設你**今天沒賣，最後會**後悔**。"
    assert any("假設你" in i["問題"] for i in style_feedback(bold_edge))

    ref_only = "# 主標\n\n昨天下午三點，工程師打開終端機。\n\n---\n\n假設你參考資料。"
    assert not any("假設你" in i["問題"] for i in style_feedback(ref_only))


def test_missing_first_person_respects_cjk_threshold_and_reference_split():
    short = "我們看到市場反應很冷淡。" * 100  # 1100 < 1500 CJK chars
    assert not any("看不到「我」" in i["問題"] for i in style_feedback(short))

    just_under = "公司營收成長，毛利卻一路下滑。" * 115  # 1495 < 1500 CJK chars
    assert not any("看不到「我」" in i["問題"] for i in style_feedback(just_under))

    long_cold = "公司營收成長，毛利卻一路下滑。" * 120  # 1560 >= 1500 CJK chars
    with_ref_i = long_cold + "\n\n---\n\n我覺得這段取材很有用。"
    items = [i for i in style_feedback(with_ref_i) if "看不到「我」" in i["問題"]]
    assert len(items) == 1
    assert items[0]["建議改法"] == "寫出作者原本怎麼想、這次被什麼挑戰、想法改了哪裡。"


def test_invented_experience_markers_quotes_and_missing_bank(tmp_path):
    bank = tmp_path / "bank.md"
    bank.write_text(
        "## E1 逆勢做左側\n"
        "- 關鍵詞：左側｜別人恐懼我貪婪\n",
        encoding="utf-8",
    )
    markers = [
        "我曾經買過一間咖啡店。",
        "我當年每天騎車通勤。",
        "我那時候不懂財務報表。",
        "我那年搬去新竹工作。",
        "我以前常在半夜看盤。",
        "我過去做過硬體研發。",
        "我年輕時喜歡寫程式。",
        "我虧過一整年的薪水。",
        "我也賠了所有積蓄。",
        "我賺掉一套房子的頭期款。",
    ]
    for m in markers:
        items = [i for i in style_feedback(m, experiences_path=bank) if "經歷庫" in i["問題"]]
        assert len(items) == 1, m
        assert items[0]["原句"] == m
        assert items[0]["建議改法"] == "刪掉，或改成不是親身經歷的寫法。"

    quoted = (
        "受訪者說：「我曾經在車庫創業。我當年也虧過很多錢。」\n\n"
        "另一人補充：『我以前做過晶片。』\n\n"
        "書裡寫道：“我年輕時去過柏林。”"
    )
    assert not any("經歷庫" in i["問題"] for i in style_feedback(quoted, experiences_path=bank))

    real_with_quote = "我當年就是信了「別人恐懼我貪婪」，結果一路買下去。"
    assert not any("經歷庫" in i["問題"] for i in style_feedback(real_with_quote, experiences_path=bank))

    # 經歷庫讀不到時（回傳 []），含標記的句子（即使提到左側）也要回報
    missing_bank = tmp_path / "nope.md"
    real = "我曾經想勇敢站在反邊做左側。"
    assert any("經歷庫" in i["問題"] for i in style_feedback(real, experiences_path=missing_bank))

    # 取材區不檢查
    in_refs = "今天開會討論了三個方案。\n\n---\n\n我曾經在 2010 年買過比特幣。"
    assert not any("經歷庫" in i["問題"] for i in style_feedback(in_refs, experiences_path=bank))


def test_private_experiences_are_merged_but_never_in_the_public_repo(tmp_path, monkeypatch):
    """2026-12-04：repo 公開，每日一題的原話只放 data/private；寫手提示與文風檢查都要讀得到。"""
    from substack_radar import style_gate

    priv = tmp_path / "private.md"
    priv.write_text("## E9 私人測試\n- 關鍵詞：剛需｜買房\n", encoding="utf-8")
    monkeypatch.setattr(style_gate, "PRIVATE_EXPERIENCES_PATH", priv)
    assert [e["id"] for e in style_gate.load_experiences()][-1] == "E9"
    monkeypatch.setattr(composer, "HSIN_PRIVATE_EXPERIENCES_PATH", priv)
    assert "E9 私人測試" in composer.load_editorial_brief(composer.HSIN_PROFILE)
    assert composer.HSIN_PRIVATE_EXPERIENCES_PATH != composer.HSIN_EXPERIENCES_PATH
    public = composer.HSIN_EXPERIENCES_PATH.read_text(encoding="utf-8")
    assert "E3 " not in public and "E4 " not in public
