"""文章資料圖（2026-12-22 主編：要更多圖表數據）：規格錯的不畫、數字不拆行、四種圖都畫得出來。"""
import pytest

from substack_radar import charts

NOTE = "來源：內政部，2026 年第 2 季。"
SPECS = [
    {"type": "bars", "title": "租房會輸，是輸在每個月省下的錢沒投進去", "unit": "萬元", "fmt": "{:,.0f} 萬", "note": NOTE,
     "items": [{"label": "租房", "value": 5271}, {"label": "買房", "value": 2595, "hi": 1}]},
    {"type": "pairs", "title": "波動越大越賺不到", "unit": "%", "names": ["基金", "投資人"], "fmt": "{:.1f}%", "note": NOTE,
     "items": [{"label": "股票", "a": 13.3, "b": 12.8}, {"label": "加密貨幣", "a": 8.5, "b": -5.8}]},
    {"type": "columns", "title": "人聲鼎沸", "note": NOTE, "x": list("abcdef"), "y": [1, 2, 9, 3, 2, 4], "marks": [{"i": 2, "text": "高點"}]},
    {"type": "lines", "title": "負擔", "note": NOTE, "x": list("abcdef"), "series": [{"name": "台北", "y": [6, 7, None, 6, 6, 7], "hi": 1}, {"name": "全國", "y": [3, 4, 4, 4, 4, 4]}]},
]


@pytest.mark.parametrize("spec", SPECS, ids=lambda s: s["type"])
def test_every_kind_renders_wide_enough_for_phones(spec, tmp_path):
    from PIL import Image
    assert charts.check_spec(spec) == []
    w, h = Image.open(charts.render(spec, tmp_path / "c" / "1.png")).size
    assert w == 1456 and 500 < h < 1700


@pytest.mark.parametrize("bad, word", [
    ({**SPECS[0], "note": "自己覺得"}, "來源"), ({**SPECS[0], "title": ""}, "title"), ({**SPECS[0], "items": SPECS[0]["items"][:1]}, "項目"),
    ({**SPECS[0], "items": [{"label": "x"}, {"label": "y", "value": 1}]}, "value"), ({**SPECS[2], "y": [1, 2]}, "資料點"), ({**SPECS[0], "type": "pie"}, "不認識"),
])
def test_bad_specs_are_refused(bad, word, tmp_path):
    assert any(word in b for b in charts.check_spec(bad))
    with pytest.raises(ValueError):
        charts.render(bad, tmp_path / "x.png")


def test_wrapping_keeps_numbers_whole():
    out = charts._wrap("房價每年漲 1% 或 3% 時，買房那條會是 1,931 萬或 3,477 萬。", 12)
    assert "1,931" in out and "3,477" in out and "\n" in out and not any(x.startswith(("，", "。")) for x in out.split("\n"))


def test_labels_are_never_cut_off(tmp_path):
    """2026-12-22 晚上第一篇正式稿：右邊的 8.2% 和 8.5% 被切掉一半。"""
    import matplotlib.pyplot as plt
    spec = {"type": "pairs", "title": "加密貨幣 ETF 年化賺 8.5%，投資人卻倒賠 5.8%", "unit": "年化報酬率（%）", "names": ["基金總報酬", "投資人報酬"], "fmt": "{:.1f}%", "note": NOTE,
            "items": [{"label": "美國基金與 ETF（2015–2024）", "a": 8.2, "b": 7.0}, {"label": "加密貨幣 ETF（2024–2026/6）", "a": 8.5, "b": -5.8}]}
    seen = []
    close = plt.close

    def spy(fig):
        r = fig.canvas.get_renderer()
        seen.extend((t.get_text(), t.get_window_extent(r)) for ax in fig.axes for t in ax.texts)
        close(fig)
    plt.close = spy
    try:
        charts.render(spec, tmp_path / "x.png")
    finally:
        plt.close = close
    assert len(seen) == 6 and all(b.x0 >= 0 and b.x1 <= 1456 for _, b in seen), [(t, b.x0, b.x1) for t, b in seen]
    assert charts.fits(spec) and not charts.fits({**spec, "names": ["基金總報酬" * 9, "投資人"]})


def test_flat_lines_and_overlapping_words_are_refused():
    """2026-12-23 時事文試寫：房貸利率那張是一條平線，線尾還標了兩次數字疊在一起。"""
    flat = {"type": "lines", "title": "利率", "note": NOTE, "x": list("abcd"), "fmt": "{:.3f}%", "series": [{"name": "新承做房貸利率", "y": [2.313, 2.32, 2.312, 2.357], "hi": 1}]}
    assert any("平線" in b for b in charts.check_spec(flat))
    rising = {**flat, "series": [{"name": "新承做房貸利率", "y": [1.35, 1.63, 2.08, 2.357], "hi": 1}], "marks": [{"i": 3, "text": "2.357%"}]}
    assert charts.check_spec(rising) == [] and charts.fits(rising)                          # 線尾的重複標示自動略過
    tower = {"type": "columns", "title": "同高的兩根", "note": NOTE, "x": list("abcd"), "y": [5, 9, 9, 3]}
    wide = [{"i": i, "text": "很長很長的說明一二三四五六七八九十"} for i in (1, 2)]
    assert charts.fits({**tower, "marks": wide[:1]}) and not charts.fits({**tower, "marks": wide})
