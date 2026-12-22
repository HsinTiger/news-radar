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
