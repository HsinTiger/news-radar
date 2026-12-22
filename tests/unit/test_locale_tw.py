"""台灣用語修正（2026-12-22）：乾淨的繁體一個字都不能動；真的簡體和大陸用語才改。"""
import pytest

from src.locale_tw import fix_mainland_text, to_traditional


@pytest.mark.parametrize("text", [
    # 以前會被改錯，前四種真的發出去過：說明瞭、幹擾、獲準、拉昇
    "這份報告說明了價值與獲利能力的落差。", "關稅干擾與帳面虧損已經過去。", "多家企業獲准購買這款晶片。", "借錢的速度已經急遽拉升。",
    "人自己的核心系統也還待證明，我們與第一線員工致謝。", "大量走不到的死胡同分支。", "先看表外合約。", "普通人願意克制雙手。", "產能的分布與三次公布。",
    "他不是只在談平台，紀律是只買第一。",
    # 「算法」是計算方法；「數字節目」「字節跳動」不是位元組
    "有一個很土的算法：月租乘以 12。", "內政部的算法是 15.2 倍。", "這個數字節目裡沒有給。", "字節跳動推出新產品。", "推薦演算法模型會學你的喜好。", "這部小說的改編程度很高。",
    # 兩岸都用的詞不碰
    "主計總處的數據顯示，實質工資下降，用戶也變少。",
])
def test_clean_traditional_text_is_left_alone(text):
    assert fix_mainland_text(text) == (text, [])


@pytest.mark.parametrize("text, want", [
    ("这是简体，说明了发展。以后再说。", "這是簡體，說明了發展。以後再說。"),                       # 整篇簡體照常全轉
    ("我在〈为什么有人几个月就能打穿〉裡看到，他說明了原因。", "我在〈為什麼有人幾個月就能打穿〉裡看到，他說明了原因。"),   # 只轉引用的那一段
    ("招聘市場在找會編程的人。", "招募市場在找會程式設計的人。"), ("網站宕機十二小時，負載均衡沒有生效。", "網站當機十二小時，負載平衡沒有生效。"),
    ("推薦算法和神經網絡都在猜你喜歡什麼。", "推薦演算法和神經網路都在猜你喜歡什麼。"), ("一個字節是八個位元。", "一個位元組是八個位元。"), ("算法工程師的芯片", "演算法工程師的晶片"),
])
def test_simplified_and_mainland_terms_are_fixed(text, want):
    assert fix_mainland_text(text)[0] == want


def test_the_article_flow_uses_the_same_rules():
    from types import SimpleNamespace

    from substack_radar.composer import autofix_mainland_terms, autofix_traditional
    d = SimpleNamespace(title="這個算法說明了什麼", subtitle="關稅干擾", body_markdown="招聘市場的字節跳動。")
    assert autofix_traditional(d) == [] and len(autofix_mainland_terms(d)) == 1
    assert (d.title, d.subtitle, d.body_markdown) == ("這個算法說明了什麼", "關稅干擾", "招募市場的字節跳動。")


def test_notes_use_the_same_rules():
    from substack_radar import daily_note, noon_notes
    assert daily_note._clean_output("```\n招聘市場的數據說明了什麼。\n```") == "招募市場的數據說明了什麼。"
    assert noon_notes.parse_note("<note>网站宕機了。\n這個算法很土。</note>") == "網站當機了。\n\n這個算法很土。"
