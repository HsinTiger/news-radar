"""2026-11-30 WO-6：經歷庫進提示詞；開場不准「假設你」；要看得到「我」；不准虛構個人經歷。"""
from substack_radar import composer
from substack_radar.style_gate import load_experiences, style_feedback

BANK = """# 經歷庫
## E1 逆勢做左側，虧過大錢
- 原話：我虧大錢是因為想勇敢站在反邊。
- 關鍵詞：左側｜反邊｜別人恐懼我貪婪
## E2 把 AI 當同事
- 原話：我把 AI 當同事。
- 關鍵詞：同事｜討論策略
"""

PAD = "我覺得這件事值得慢慢想。後來我改變了看法。"


def _problems(txt, **kw):
    return [i["問題"] for i in style_feedback(txt, **kw)]


def test_experience_bank_reaches_the_writer_prompt():
    for profile in (composer.PODCAST_PROFILE, composer.COMPANY_PROFILE):
        brief = composer.load_editorial_brief(profile)
        assert "Hsin 經歷庫" in brief and "逆勢做左側" in brief


def test_load_experiences_parses_keywords(tmp_path):
    p = tmp_path / "bank.md"
    p.write_text(BANK, encoding="utf-8")
    exps = load_experiences(p)
    assert [e["id"] for e in exps] == ["E1", "E2"]
    assert "左側" in exps[0]["keywords"] and "討論策略" in exps[1]["keywords"]
    assert load_experiences(tmp_path / "missing.md") == []


def test_opening_with_hypothetical_you_is_flagged():
    bad = "# 標題\n\n*副標*\n\n> 專欄自述\n\n假設你手上有台積電，股價一天跌了一成。" + PAD
    assert any("假設你" in p for p in _problems(bad))
    ok = "# 標題\n\n2023 年 11 月 17 日，董事會開除了他。" + PAD + "\n\n假設你手上有台積電，會怎麼想？"
    assert not any("假設你" in p for p in _problems(ok))


def test_article_without_any_first_person_is_flagged():
    unit = "公司營收成長，毛利卻一路下滑。市場反應冷淡，董事會決定換人。"
    cold = unit * 60                                           # 正式文章長度才檢查
    assert any("看不到「我」" in p for p in _problems(cold))
    assert not any("看不到「我」" in p for p in _problems(unit))   # 短片段不檢查
    warm = cold + "我原本以為毛利會跟著漲，後來我發現不是。"
    assert not any("看不到「我」" in p for p in _problems(warm))
    only_we = "我們看到公司營收成長，也看到毛利下滑。" * 100
    assert any("看不到「我」" in p for p in _problems(only_we))


def test_invented_personal_experience_is_flagged(tmp_path):
    p = tmp_path / "bank.md"
    p.write_text(BANK, encoding="utf-8")
    fake = "我曾經在 2015 年把房子抵押去買特斯拉，最後賺了三倍。" + PAD
    assert any("經歷庫" in x for x in _problems(fake, experiences_path=p))
    real = "我曾經想勇敢站在反邊做左側，結果虧了大錢。" + PAD
    assert not any("經歷庫" in x for x in _problems(real, experiences_path=p))
