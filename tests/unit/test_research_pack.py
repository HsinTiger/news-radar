"""研究包：Deep Research 找數據，程式回原網頁對帳，對不到的不准用（2026-12-22）。"""
import json
from datetime import date

import pytest

from substack_radar import research_pack as rp

DAY = date(2026, 12, 22)
PAGE = "<p>央行公布，2026年10月五大銀行新承做房貸利率為 2.312%，金額 36,307.33 億元。</p><td>2016年</td><td>1.73</td>"


def row(item="2026 年 10 月房貸利率", value="2.312%", quote="五大銀行新承做房貸利率為2.312%", url="https://a/1"):
    return {"item": item, "value": value, "source": "央行", "url": url, "quote": quote}


def table(rows):
    tr = "".join(f"<tr><td>{r['item']}</td><td>{r['value']}</td><td>{r['source']} {r['url']}</td><td>「{r['quote']}」</td></tr>" for r in rows)
    return f"<table><tr><th>項目</th><th>數值</th><th>來源</th><th>原文</th></tr>{tr}</table>"


@pytest.mark.parametrize("r, want", [
    (row(), "quote"),
    (row(value="2.512%"), "missing"),                                                   # 數值改錯
    (row(value="2.512%", quote="五大銀行新承做房貸利率為2.512%"), "missing"),              # 連原句一起編
    (row(item="2016 年", value="1.73", quote="2016年, 36,307.33, 1.73"), "numbers"),       # 表格：數字都在、句子不同
    (row(item="2021 年房貸利率"), "year?"),                                              # 年份標錯：網頁上沒有 2021
])
def test_verify_only_trusts_the_original_page(r, want):
    assert rp.verify([r], fetch=lambda u: PAGE)[0]["check"] == want


def test_unreachable_pages_are_not_trusted_and_roc_years_count():
    assert rp.verify([row()], fetch=lambda u: None)[0]["check"] == "unreachable"
    assert rp.verify([row(item="2026 年 10 月")], fetch=lambda u: "115年10月 房貸利率為2.312% 五大銀行新承做")[0]["check"] in ("quote", "numbers")
    assert rp.good([{**row(), "check": "unreachable"}, {**row(), "check": "year?"}]) == []


def test_parse_rows_needs_url_quote_and_number():
    rows = rp.parse_rows(table([row(), row(value="沒有數字"), {**row(), "url": ""}]))
    assert len(rows) == 1 and rows[0]["url"] == "https://a/1" and rows[0]["quote"].startswith("五大銀行")


def _many(n):
    return [row(item=f"第 {i} 筆") for i in range(n)]


def test_build_saves_reuses_and_refuses_thin_packs(tmp_path):
    calls = []
    kw = dict(day=DAY, fetch=lambda u: PAGE, packs_dir=tmp_path)
    pack = rp.build("題目", "p", research=lambda p: calls.append(p) or {"html": table(_many(6)), "text": "報告", "seconds": 400}, **kw)
    assert pack["verified"] == 6 and "https://a/1" in rp.as_material(pack["rows"])
    assert rp.build("題目", "p", research=lambda p: 1 / 0, **kw)["verified"] == 6 and len(calls) == 1        # 同一天同一題不重跑
    assert rp.build("太少", "p", research=lambda p: {"html": table(_many(5)), "text": "", "seconds": 1}, **kw) is None

    def boom(p):
        raise RuntimeError("網頁版不行")
    assert rp.build("壞掉", "p", research=boom, **kw) is None


def test_live_research_is_impossible_inside_tests(tmp_path, monkeypatch):
    from src import gemini_web
    monkeypatch.setattr(gemini_web, "research", lambda p: pytest.fail("測試不可以真的開深度研究"))
    assert rp.build("x", "p", day=DAY, packs_dir=tmp_path) is None


def test_bank_topic_feeds_the_daily_note(tmp_path):
    rows = [{**row(item="大家以為A，數字說B"), "check": "quote"}, {**row(item="大家以為C，數字說D"), "check": "numbers"}, {**row(item="大家以為E，數字說F"), "check": "missing"}]
    (tmp_path / "2026-12-20_bank_weekly.json").write_text(json.dumps({"rows": rows}, ensure_ascii=False), encoding="utf-8")
    t = rp.bank_topic(DAY, packs_dir=tmp_path)
    assert t["title"] == "大家以為A，數字說B" and "2.312%" in t["facts"]
    assert rp.bank_topic(DAY, used_titles={"大家以為A，數字說B"}, packs_dir=tmp_path)["title"] == "大家以為C，數字說D"
    assert rp.bank_topic(DAY, used_titles={"大家以為A，數字說B", "大家以為C，數字說D"}, packs_dir=tmp_path) is None
    assert rp.bank_topic(date(2027, 1, 5), packs_dir=tmp_path) is None


def test_unfinished_research_is_collected_next_time(tmp_path):
    from src.gemini_web import GeminiWebUnavailable
    calls = []

    def slow(p, resume=""):
        calls.append(resume)
        if len(calls) == 1:
            raise GeminiWebUnavailable("還沒好", "pending", "/app/abc12345")
        return {"html": table(_many(6)), "text": "", "seconds": 9}
    kw = dict(day=DAY, fetch=lambda u: PAGE, packs_dir=tmp_path, research=slow)
    assert rp.build("慢題目", "p", **kw) == {"pending": True, "rows": []} and len(list(tmp_path.glob("*.pending"))) == 1
    assert rp.build("慢題目", "p", **kw)["verified"] == 6                      # 第二輪回同一個對話收報告
    assert calls == ["", "/app/abc12345"] and not list(tmp_path.glob("*.pending"))


@pytest.mark.parametrize("raw, name", [
    ("經理人月刊引述 1111 與 104 ( )", "1111 與 104"), ("Content Platform 引述 PwC 台灣 (  )", "PwC 台灣"), ("Keinsaas 轉引 St. Louis Fed (  )", "St. Louis Fed"),
    ("行政院主計總處新聞稿 (  )；中央廣播電臺 (  )", "行政院主計總處新聞稿"), ("PwC 台灣", "PwC 台灣"),
])
def test_readers_see_who_counted_not_where_we_read_it(raw, name):
    assert rp.origin(raw) == name


def test_misread_keeps_only_real_sentences_with_numbers():
    rows = [{"item": "i", "value": "84%", "source": "s", "url": "u", "quote": "84% 輔助日常工作", "check": "quote"}]
    body = "台灣有 84% 的人每天用。我覺得很多。"
    say = lambda o: (lambda p: json.dumps(o, ensure_ascii=False))        # noqa: E731
    hit, why = {"sentence": "台灣有 84% 的人每天用。", "fix": "是輔助日常工作"}, {"reader_thinks": "八成的人天天在用"}
    assert rp.misread(body, rows, chat=say({"wrong": [{**hit, **why}, {"sentence": "我覺得很多。", "fix": "x", **why}], "clash": [{"sentence": "沒出現過 50%", "fix": "x", **why}]})) == [hit]
    assert rp.misread(body, rows, chat=say({"wrong": [], "clash": [{**hit, **why}]})) == [hit]
    assert rp.misread(body, rows, chat=say({"wrong": [hit], "clash": []})) == []                       # 說不出會誤導成什麼：不退稿
    assert rp.misread(body, rows, chat=lambda p: "壞掉") is None and rp.misread(body, rows, chat=say([])) is None


@pytest.mark.parametrize("source, item, name", [
    ("品傳媒（", "2026年10月、台灣、五大銀行新承做購屋貸款利率（年息，新聞轉引央行）", "央行"), ("工商時報（", "住宅貸款逾放比〔新聞轉引金管會統計；專項口徑〕", "金管會"),
    ("Morningstar（", "ETF 年化投資人報酬（ Mind the Gap 2026年版）", "Morningstar"), ("中央社（", "家庭儲蓄率〔口徑同上〕", "中央社"),
    ("法律科技網站（引用全國法規資料庫）", "信用卡循環利率上限", "全國法規資料庫"), ("鉅亨網轉引央行附表）", "房貸利率", "央行附表"), ("內政部《住宅資訊統計彙報》", "x", "內政部《住宅資訊統計彙報》"),
])
def test_origin_reads_the_item_and_never_leaves_half_a_bracket(source, item, name):
    assert rp.origin(source, item) == name


@pytest.mark.parametrize("raw, want", [
    ("內政部 115 年第 1 季的統計", "內政部 2026 年第 1 季的統計"), ("民國113年", "2024年"), ("108–114年的中位數", "2019–2025年的中位數"), ("過去 100 年", "過去 100 年"), ("2115 年", "2115 年"), ("漲了 1.115 年", "漲了 1.115 年"),
])
def test_calendar_years_are_never_mixed(raw, want):
    assert rp.western_years(raw) == want


def test_ditto_rows_get_the_real_source():
    row = lambda src, v: f"<tr><td>項目</td><td>{v}</td><td>{src} https://s/{v}</td><td>「原文 {v}」</td></tr>"       # noqa: E731
    got = rp.parse_rows("<table>" + row("行政院主計總處（", 1) + row("同上（", 2) + row("同上", 3) + row("央行", 4) + "</table>")
    assert [r["source"] for r in got] == ["行政院主計總處", "行政院主計總處", "行政院主計總處", "央行"]


def test_the_writer_never_sees_where_we_found_it():
    r = {"item": "2026年10月、五大銀行新承做購屋貸款利率（年息，新聞轉引央行）〔口徑差異：不含續約〕", "value": "2.312%", "source": "房地王新聞（", "url": "u", "quote": "q", "check": "quote"}
    line = rp._line(r)
    assert "房地王" not in line and "轉引" not in line and "口徑差異：不含續約" in line and "｜央行｜" in line
