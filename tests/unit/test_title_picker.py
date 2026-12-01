"""2026-12-01 WO-7：標題新規格、副標由標題台重寫；選股跳過超大型權值股、事件加分。"""
import json
import sys
from collections import Counter
from pathlib import Path

from substack_radar import headline_desk as hd

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import pick_company_candidate as pk  # noqa: E402

BODY = "我原本以為漲價只是一家公司的事。Infineon 三個月內第二次漲價，整條供電鏈都在動。" * 20


# ---------- 標題 ----------
def test_title_rules():
    assert hd.TITLE_MAX == 18
    assert hd.title_ok("我以為漲價只是一家公司的事")
    assert hd.title_ok("錯過上一波的人更該盯這條線")           # 13 字
    assert not hd.title_ok("一二三四五六七八九十一二三四五六七八九")  # 19 字
    assert hd.title_ok("三個月漲兩次價的人")                      # 中文數字可以，阿拉伯數字不行
    assert not hd.title_ok("漲了 2 次價，誰先受益")
    assert not hd.title_ok("NVDA 換人之後怎麼看")
    assert not hd.title_ok("【深度】功率半導體的劇本")
    assert not hd.title_ok("微軟不只想賣軟體，它開始賣電")
    assert not hd.title_ok("巨頭買的不是公司，而是瓶頸")
    assert not hd.title_ok("漲價：誰先受益")


# ---------- 副標 ----------
def test_subtitle_rules():
    """2026-12-01 主編選「一刀反差句」：15–40 字、不必第一人稱。"""
    ok = "大家以為漲價只是一家公司的事，其實整條供電鏈都在動"
    assert hd.subtitle_ok(ok, BODY, "誰先受益")
    assert hd.subtitle_ok("我原本以為漲價只是單一公司的事，看完才發現整條線都在動", BODY, "誰先受益")  # 第一人稱也可以
    assert not hd.subtitle_ok("漲價很重要", BODY, "誰先受益")                                         # 太短
    assert not hd.subtitle_ok("我原本以為漲價只是單一公司的事，看完供電鏈才發現整條線都在動，你會知道接下來該盯哪裡", BODY, "x")  # 太長
    assert not hd.subtitle_ok("漲價 7 次、影響 9 家公司，比原本想的嚴重很多", BODY, "x")              # 兩個數字
    assert not hd.subtitle_ok("漲價 7 次，這比大家原本想的還要嚴重很多很多", BODY, "x")                # 數字不在正文
    assert not hd.subtitle_ok("大家以為：漲價只是單一公司的事，其實整條線都在動", BODY, "x")           # 冒號


def test_polish_returns_validated_subtitle():
    good_sub = "大家以為漲價只是一家公司的事，其實整條供電鏈都在動"
    reply = {"titles": ["我以為漲價只是一家公司的事"] * 6, "best": 1, "key_points": [], "note": "",
             "subheads": [], "subtitle": good_sub}
    out = hd.polish(title="原標題", subtitle="舊副標", body=BODY, column="賺錢有道",
                    chat=lambda p: json.dumps(reply, ensure_ascii=False), arm="neutral")
    assert out["subtitle"] == good_sub
    reply["subtitle"] = "太短"
    out = hd.polish(title="原標題", subtitle="舊副標", body=BODY, column="賺錢有道",
                    chat=lambda p: json.dumps(reply, ensure_ascii=False), arm="neutral")
    assert out["subtitle"] is None


def test_compose_applies_desk_subtitle():
    src = (Path(__file__).resolve().parents[2] / "substack_radar" / "compose.py").read_text(encoding="utf-8")
    assert 'desk.get("subtitle")' in src


# ---------- 選股 ----------
def test_megacaps_skipped_and_events_boost(tmp_path):
    mc = tmp_path / "mc.txt"
    mc.write_text("# 註解\nAAPL\nNVDA\n", encoding="utf-8")
    megas = pk.load_megacaps(mc)
    assert megas == {"AAPL", "NVDA"}
    undone = [("AAPL", "Apple Inc."), ("NVDA", "Nvidia"), ("IFNNY", "Infineon Technologies"), ("ON", "ON Semiconductor")]
    docs = ["Infineon Technologies raises prices again, second price increase in three months",
            "Apple Inc. launches new phone", "Apple Inc. raises prices", "ON Semiconductor CEO interview"]
    ev = pk.event_hits(undone, docs)
    assert ev["IFNNY"] == 1 and ev["ON"] == 0
    heat = Counter({"AAPL": 50, "NVDA": 40, "IFNNY": 1, "ON": 3})
    tk, _ = pk.choose(undone, heat, Counter(), ev, megas)
    assert tk == "IFNNY"                                   # 權值股被跳過；有事件的贏過熱度略高的
    tk, _ = pk.choose(undone, Counter(), Counter(), Counter(), megas)
    assert tk == "IFNNY"                                   # 都沒熱度：取第一個非權值股


def test_polish_replaces_old_subtitle_with_valid_new_one():
    """2026-12-01 改一刀反差句：新副標合格就換，不再保留舊的「我原本以為……」長句。"""
    old = "我以前以為漲價只是一家公司的事，讀完供電鏈才知道整條線都在動，你會知道該盯哪裡"
    new_sub = "大家以為漲價只是一家公司的事，其實整條供電鏈都在動"
    reply = {"titles": ["漲價只是一家公司的事嗎？"] * 6, "best": 1, "key_points": [], "note": "",
             "subheads": [], "subtitle": new_sub}
    out = hd.polish(title="原標題", subtitle=old, body=BODY, column="賺錢有道",
                    chat=lambda p: json.dumps(reply, ensure_ascii=False))
    assert out["subtitle"] == new_sub
