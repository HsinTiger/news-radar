"""每篇一張有劇情的封面（2026-12-26）：想畫面 → 畫 → 檢查；做不成就回 None，文章照發。"""
import io
import json

import pytest
from PIL import Image

from substack_radar import compose, cover_scene as cs, fb_cards

RUN = "瑞瑞在跑步機上跑得滿頭大汗，掛在前面的薪水袋永遠差一步。"
WARDROBE = "達達整個人被塞滿的衣櫃門夾住，手還抱著一件舊毛衣不肯放。"
SPLIT = "瑞瑞一腳踩在小房子的屋頂上，一腳踩在會結果子的樹枝上，兩邊慢慢漂開。"


def png(w=1344, h=756, color=(250, 246, 235)):
    b = io.BytesIO()
    Image.new("RGB", (w, h), color).save(b, "PNG")
    return b.getvalue()


def reply(*scenes, best=1):
    return "好的：\n" + json.dumps({"scenes": list(scenes), "best": best}, ensure_ascii=False)


def make(tmp_path, **kw):
    kw = {"ask": lambda p: reply(RUN, WARDROBE), "draw": lambda p: png(), "read": lambda d: "", "see": lambda d: {}, "recent_path": tmp_path / "recent.json", **kw}
    return cs.make("做更快為什麼沒加薪", "內文", tmp_path / "out", **kw)


def test_the_best_scene_goes_first_and_ones_that_need_words_are_dropped():
    got = cs.think("標題", "內文", ask=lambda p: reply(RUN, "瑞瑞抱著一顆寫著房貸的大保麗龍球，走不動。", "達達抱著一箱 TSMC 股票往前跑，快跌倒了。", "一個上班族在加班，累到趴在桌上睡著了。", WARDROBE, best=5))
    assert got == [WARDROBE, RUN]
    assert cs.think("t", "b", ask=lambda p: "我想不出來") == [] and cs.think("t", "b", ask=lambda p: '{"scenes": [}') == []


def test_a_good_picture_is_saved_and_remembered(tmp_path):
    asked, drawn = [], []
    out = make(tmp_path, ask=lambda p: asked.append(p) or reply(SPLIT), draw=lambda p: drawn.append(p) or png())
    assert out == tmp_path / "out" / "cover.png" and Image.open(out).size == (1344, 756)
    assert (tmp_path / "out" / "cover_scene.txt").read_text(encoding="utf-8").strip() == SPLIT and SPLIT in drawn[0] and "不要出現任何文字" in drawn[0]
    make(tmp_path, ask=lambda p: asked.append(p) or reply(RUN))
    assert "最近用過的畫面" not in asked[0] and SPLIT in asked[1] and json.loads((tmp_path / "recent.json").read_text(encoding="utf-8")) == [SPLIT, RUN]


@pytest.mark.parametrize("first", [
    dict(draw=[png(400, 225), png()]), dict(draw=[b"not a picture", png()]), dict(draw=[png(1000, 1000), png()]),
    dict(read=["月薪三萬八", ""]), dict(see=[{"broken": True, "what": "三隻手"}, {}]), dict(see=[{"robot": False, "owl": True}, {"robot": False, "owl": True}]),      # 第一個畫面是瑞瑞，第二個是達達
])
def test_a_bad_picture_moves_on_to_the_next_scene(tmp_path, first):
    (name, answers), = first.items()
    out = make(tmp_path, **{name: lambda _x: answers.pop(0) if len(answers) > 1 else answers[0]})
    assert out and (tmp_path / "out" / "cover_scene.txt").read_text(encoding="utf-8").strip() == WARDROBE


def test_scribbles_on_paper_are_not_words(tmp_path):
    assert make(tmp_path, read=lambda d: "4风")                                   # 試畫時真的把紙上的線條認成這樣


def test_nothing_usable_means_the_old_cover_not_a_missing_article(tmp_path):
    def broken(_p):
        raise RuntimeError("網頁版暫停中")
    for kw in (dict(ask=broken), dict(ask=lambda p: ""), dict(draw=broken), dict(read=lambda d: "圖上都是字啊")):
        assert make(tmp_path, **kw) is None
    assert not (tmp_path / "out" / "cover.png").exists() and not (tmp_path / "recent.json").exists()


def test_the_drawing_is_told_who_is_who():
    alone, both = cs.draw_prompt(WARDROBE), cs.draw_prompt("瑞瑞拉著達達的翅膀，兩個都不肯放手。")
    assert "小機器人叫瑞瑞" in alone and "貓頭鷹叫達達" in alone and "這張只有達達" in alone and "這張只有" not in both


def test_the_two_take_turns():
    assert "這篇先想達達" in cs.scene_prompt("t", "b", [WARDROBE, RUN]) and "這篇先想瑞瑞" in cs.scene_prompt("t", "b", [RUN, WARDROBE])
    assert "這篇先想" not in cs.scene_prompt("t", "b") + cs.scene_prompt("t", "b", ["瑞瑞拉著達達的翅膀，兩個人都不肯放手。"])


def test_only_the_body_is_shown_to_the_model():
    md = "# 標題｜Hsin選觀點\n\n*副標*\n\n開頭。\n\n![圖](/x/1.png)\n\n## 小標\n\n內文。\n\n---\n\n### 📚 本文取材\n\n1. [來源](https://x)"
    assert cs.plain_body(md) == "*副標*\n\n開頭。\n\n## 小標\n\n內文。"


def test_covers_try_the_scene_first_and_fall_back(tmp_path, monkeypatch):
    (tmp_path / "Article_Substack.md").write_text("# t\n\n內文。\n\n---\n\n來源", encoding="utf-8")
    seen = []
    args = dict(title="做更快為什麼沒加薪｜Hsin選觀點", subtitle="s", topic_category="other", output_dir=tmp_path, mode="morning")
    assert not cs.on()                                                              # 測試時不可以真的去畫
    monkeypatch.setattr(cs, "on", lambda: True)
    monkeypatch.setattr(cs, "make", lambda title, body, out: seen.append((title, body)) or out / "cover.png")
    assert compose.render_substack_cover(**args) == tmp_path / "cover.png" and seen == [("做更快為什麼沒加薪", "內文。")]
    monkeypatch.setattr(cs, "make", lambda *a: None)
    from substack_radar import character_cover
    monkeypatch.setattr(character_cover, "remember_pick", lambda *a: None)
    assert Image.open(compose.render_substack_cover(**args)).size == (character_cover.W, character_cover.H)


def test_the_fan_page_reuses_the_drawing_and_puts_the_title_on_card_two(tmp_path, monkeypatch):
    texts = []
    real = fb_cards._fit
    monkeypatch.setattr(fb_cards, "_fit", lambda d, text, **k: texts.append(text) or real(d, text, **k))
    args = dict(hook="我為什麼不信做更快會加薪？", point="天天用 AI 的人裡面，覺得自己薪水有變多的只有 38%", figure="", column="Hsin選觀點", mode="morning", topic_category="other", title="t", out_dir=tmp_path)
    fb_cards.render_pair(**args)
    assert texts == [args["hook"], args["point"]]                                    # 沒有畫：標題在第一張
    (tmp_path / "cover.png").write_bytes(png(color=(10, 120, 60)))                  # 有封面但不是整張畫（舊的角色封面）：照樣放標題
    assert Image.open(fb_cards.render_pair(**args)[0]).getpixel((800, 400)) != (10, 120, 60)
    texts.clear()
    (tmp_path / "cover_scene.txt").write_text(RUN, encoding="utf-8")
    one, two = fb_cards.render_pair(**args)
    assert Image.open(one).size == (1600, 800) and Image.open(one).getpixel((800, 400)) == (10, 120, 60) and texts == [args["hook"], args["point"]]
    assert Image.open(two).size == (1600, 800)
