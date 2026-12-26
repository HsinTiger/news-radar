"""換行落在唸得出來會停的地方（2026-12-26）。

信哥看圖卡：「一個字一個字之間好像是分開的，沒有語義的連貫性」。他喜歡的兩個標題在封面上被切成
「你準備好面／對超級武器／了嗎？」和「AI 把字都潤順了／，你的經驗還值／錢嗎？」。
"""
import re

import pytest

from substack_radar import line_break as lb

TITLES = ["你準備好面對超級武器了嗎？", "AI 把字都潤順了，你的經驗還值錢嗎？", "如果你不是富二代，該不該買房？", "我為什麼不信做更快會加薪？", "你替 AI 買了保險，誰替你扛責任？", "你的公司真的用得完這些算力嗎？",
          "當 AI 開始寫電路，我重新想了一次這行業真正值錢的是什麼", "買了 35 家公司，為什麼多數都失敗？", "我不敢再只看利差就決定買股還是還房貸", "2.312% 的房貸是便宜，可是你睡得著嗎？"]


def em(s: str) -> float:
    """中文一個字寬，英文數字半個多一點，跟實際字型差不多。"""
    return sum(1.0 if ord(c) > 0x2E7F else 0.27 if c == " " else 0.58 for c in s)


def fit(text, w=860, lines=3):
    return lb.best_fit(text, em=em, sizes=range(132, 56, -6), max_w=w, max_h=416, max_lines=lines)


@pytest.mark.parametrize("text, want", [
    ("AI 把字都潤順了，你的經驗還值錢嗎？", ["AI 把字都潤順了，", "你的經驗還值錢嗎？"]),
    ("你準備好面對超級武器了嗎？", ["你準備好", "面對超級武器了嗎？"]),
    ("你替 AI 買了保險，誰替你扛責任？", ["你替 AI 買了保險，", "誰替你扛責任？"]),
    ("當 AI 開始寫電路，我重新想了一次這行業真正值錢的是什麼", ["當 AI 開始寫電路，", "我重新想了一次這行業", "真正值錢的是什麼"]),
    ("我不敢再只看利差就決定買股還是還房貸", ["我不敢再只看利差", "就決定買股還是還房貸"]),
])
def test_real_titles_break_where_you_would_pause(text, want):
    assert fit(text)[1] == want


@pytest.mark.parametrize("broken", [False, True])
def test_no_word_is_cut_and_nothing_is_lost(broken, monkeypatch):
    if broken:                                           # 不是 Mac、或系統斷詞壞掉
        lb.words.cache_clear()
        monkeypatch.setattr(lb, "_mac_words", lambda t: 1 / 0)
    try:
        for text in TITLES:
            for w in (560, 640, 860, 1100):
                got = fit(text, w)
                if got is None:
                    continue
                size, lines = got
                assert re.sub(r"\s", "", "".join(lines)) == re.sub(r"\s", "", text)
                assert all(em(x) * size <= w for x in lines) and len(lines) <= 3
                assert not any(x[0] in "，。！？!?的了嗎呢吧％%" for x in lines), lines
                assert not any(re.search(r"\d$", a) and re.match(r"[%\d年月元億萬家]", b) for a, b in zip(lines, lines[1:])), lines
    finally:
        lb.words.cache_clear()


def test_the_last_line_is_not_a_leftover():
    assert fit("慢速複利還救得了你嗎？", 540)[1] == ["慢速複利", "還救得了你嗎？"]                 # 字小一點，也不要讓「你嗎？」自己一行


def test_loose_characters_are_put_back_together():
    assert lb.pieces("你準備好面對超級武器了嗎？")[-1] == "武器了嗎？"                       # 助詞和標點跟著前面的詞
    joined = "|".join(lb.pieces("我不敢扣款，也還不完房貸，因為不是富二代"))
    assert all(w in joined for w in ("扣款", "不完", "房貸", "富二代"))
    assert "35 家" in "".join(p for p in lb.pieces("買了 35 家公司") if "35" in p)


def test_too_long_is_refused_not_squeezed():
    assert fit("這是一個怎麼排都排不下的標題" * 6) is None and lb.best_fit("", em=em, sizes=[100], max_w=800, max_h=400, max_lines=3) is None


def test_two_slips_of_paper():
    for bad in ("2027 末日／先出事的是維運", "AI 改字零成本／誰敢簽字？", "部長硬扛護航，台廠卻先被查"):
        assert lb.choppy(bad), bad
    for good in TITLES + ["年輕人不要急", "天天用 AI 的人裡面，覺得自己薪水有變多的只有 38%", "不酷的選項，也許才是最適合的", ""]:
        assert not lb.choppy(good), good


def test_the_cover_uses_it(tmp_path, monkeypatch):
    from PIL import Image

    from substack_radar import character_cover, promise_cover
    drawn = []
    real = promise_cover.fit_lines
    monkeypatch.setattr(character_cover, "fit_lines", lambda *a, **k: drawn.append(real(*a, **k)) or drawn[-1])
    monkeypatch.setattr(character_cover, "remember_pick", lambda *a: None)
    out = character_cover.render_character_cover(title="AI 把字都潤順了，你的經驗還值錢嗎？", subtitle="工具把修稿壓到近乎零成本，真正變貴的卻是出了事敢簽字的人。", topic_category="other", character="robot", output_dir=tmp_path)
    assert Image.open(out).size == (character_cover.W, character_cover.H)
    assert drawn[0][1] == ["AI 把字都潤順了，", "你的經驗還值錢嗎？"] and len(drawn[1][1]) == 2 and drawn[1][1][0][-1] in "，。"
