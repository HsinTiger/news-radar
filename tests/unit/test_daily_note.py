"""WO-13 每日時事 Note 驗收（2026-12-22 主編：Note 全自動、數據導向，交給 Gemini 網頁版／agy）。"""
import json
import plistlib
from datetime import date
from pathlib import Path

import pytest

from substack_radar import daily_note as dn

EXP_MD = """# 經歷庫
## E6 停損看資產
- 現在（2026-12-08 他選的）：看資產。長線看邏輯，短線還是要看價格。
- 關鍵詞：停損｜價格停損｜邏輯｜長線｜短線｜加密貨幣｜波動
- 適合的題目：停損、加密貨幣。
- 怎麼用：可以寫「波動大的資產，我一定設價格停損；長線看邏輯，短線看價格」。

## E10 升息半碼，閒錢照買 ETF
- 他選的（2026-12-21）：照買 ETF；選項說明：房貸利率才 2% 多，長期投資的報酬比較高。
- 關鍵詞：升息｜房貸｜提前還款｜ETF｜閒錢｜利率
- 怎麼用：可以寫「房貸利率才 2% 多，閒錢我還是照買 ETF」。
"""

HEADLINES = [
    {"title": "蘋果發表新手機", "url": "https://x/1", "source": "The Verge"},
    {"title": "央行升息半碼 千萬房貸每月多繳643元", "url": "https://x/2", "source": "中央社 財經"},
    {"title": "比特幣單日重挫8% 加密貨幣波動擴大", "url": "https://x/3", "source": "中央社 財經"},
]

GOOD = ("央行升息半碼，新聞說千萬房貸每月多繳643元。\n\n"
        "很多人第一個反應是趕快還房貸。我的想法剛好相反：房貸利率才 2% 多，閒錢我還是照買 ETF。\n\n"
        "利率往上走，壓力是真的，但長期投資的報酬，我覺得還是比提前還款高。這是我自己的選擇，不一定適合每個人。\n\n"
        "換成是你，手上有閒錢，你會先還房貸，還是照樣投資？")


def _topic():
    return dn.pick_topic(HEADLINES, dn.load_experiences(EXP_MD))


@pytest.fixture(autouse=True)
def _no_shorts(monkeypatch):
    """這份測試只測新聞那條路；短影音來源在 test_shorts_topic.py（2026-12-22）。"""
    from substack_radar import shorts_topic
    monkeypatch.setattr(shorts_topic, "latest", lambda *a, **k: None)


class FakeChat:
    def __init__(self, outs):
        self.outs, self.prompts = list(outs), []

    def __call__(self, prompt):
        self.prompts.append(prompt)
        out = self.outs.pop(0)
        if isinstance(out, Exception):
            raise out
        return out


def test_load_experiences_parses_keywords_and_usage():
    exps = dn.load_experiences(EXP_MD)
    assert [e["id"] for e in exps] == ["E6", "E10"]
    assert "房貸" in exps[1]["keywords"] and "ETF" in exps[1]["keywords"]
    assert "照買 ETF" in exps[1]["usage"]
    assert "2026-12-21" in exps[1]["body"]


def test_pick_topic_prefers_number_and_experience_match():
    t = _topic()
    assert t["headline"]["url"] == "https://x/2"
    assert t["experience"]["id"] == "E10"


def test_pick_topic_needs_a_number_and_skips_recent():
    exps = dn.load_experiences(EXP_MD)
    assert dn.pick_topic([HEADLINES[0]], exps) is None
    t = dn.pick_topic(HEADLINES, exps, used_titles={HEADLINES[1]["title"]})
    assert t["headline"]["url"] == "https://x/3" and t["experience"]["id"] == "E6"


def test_prefer_words_from_snapshot_uses_best_column():
    facts = {"column.智取未來.opened_mean_28d": 29.5, "column.吹牛免稅.opened_mean_28d": 32.3}
    assert dn.prefer_words_from_snapshot(facts) == dn.COLUMN_WORDS["吹牛免稅"]
    assert dn.prefer_words_from_snapshot({}) == []
    for w in ("台股", "房貸", "利率", "ETF"):
        assert w in dn.COLUMN_WORDS["吹牛免稅"]


def test_prefer_words_break_ties_between_number_headlines():
    hs = [{"title": "某公司營收成長5%", "url": "a", "source": "s"},
          {"title": "台股大跌500點", "url": "b", "source": "s"}]
    t = dn.pick_topic(hs, [], prefer_words=["台股"])
    assert t["headline"]["url"] == "b" and t["experience"] is None


def test_check_note_accepts_good_note():
    assert dn.check_note(GOOD, dn.allowed_text(_topic())) == []


@pytest.mark.parametrize("bad, needle", [
    (GOOD.replace("643", "700"), "數字 700"),
    (GOOD + "\n\nhttps://hsin73.substack.com", "網址或標籤"),
    (GOOD.replace("換成是你", "瑞瑞問我，換成是你"), "瑞瑞"),
    ("太短了。\n\n真的。\n\n你呢？", "字數"),
    (GOOD.replace("\n\n", ""), "段"),
    (GOOD.replace("照樣投資？", "照樣投資。"), "最後一段要問讀者"),
])
def test_check_note_rejects(bad, needle):
    issues = dn.check_note(bad, dn.allowed_text(_topic()))
    assert issues and any(needle in i for i in issues), issues


def test_build_prompt_carries_material_and_rules():
    p = dn.build_prompt(_topic())
    assert HEADLINES[1]["title"] in p and "閒錢我還是照買 ETF" in p
    assert "121" in p and "250" in p


def test_write_retries_with_issues_then_succeeds():
    chat = FakeChat([RuntimeError("web down"), GOOD.replace("643", "999"), "```\n" + GOOD + "\n```"])
    w = dn.write(_topic(), chat=chat, tries=3)
    assert w["ok"] and w["text"] == GOOD and w["tries"] == 3
    assert "999" in chat.prompts[2]


def test_write_gives_up():
    w = dn.write(_topic(), chat=FakeChat(["短"] * 3), tries=3)
    assert not w["ok"] and w["issues"]


def _run(tmp_path, **kw):
    args = dict(headlines=HEADLINES, experiences_md=EXP_MD, snapshot_facts={}, posted_rows=[],
                out_dir=tmp_path / "daily", posted_path=tmp_path / "posted.jsonl")
    args.update(kw)
    return dn.run(date(2026, 12, 22), **args)


def test_run_dry_run_does_not_post(tmp_path, monkeypatch):
    monkeypatch.delenv("DAILY_NOTE_LIVE", raising=False)
    posted = []
    rec = _run(tmp_path, chat=FakeChat([GOOD]), poster=lambda t: posted.append(t) or "u")
    assert rec["status"] == "dry_run" and posted == []
    saved = json.loads((tmp_path / "daily" / "2026-12-22.json").read_text(encoding="utf-8"))
    assert saved["text"] == GOOD and saved["status"] == "dry_run"
    assert not (tmp_path / "posted.jsonl").exists()


def test_run_live_posts_once_and_logs(tmp_path, monkeypatch):
    monkeypatch.setenv("DAILY_NOTE_LIVE", "1")
    posted = []
    rec = _run(tmp_path, chat=FakeChat([GOOD]), poster=lambda t: posted.append(t) or "https://substack.com/note/c-1")
    assert rec["status"] == "posted" and posted == [GOOD]
    row = json.loads((tmp_path / "posted.jsonl").read_text(encoding="utf-8").strip().splitlines()[-1])
    assert row["date"] == "2026-12-22" and row["kind"] == "daily_news" and row["experience"] == "E10"
    assert row["url"] == "https://substack.com/note/c-1" and row["headline"] == HEADLINES[1]["title"]


def test_run_skips_when_already_posted_today(tmp_path):
    rec = _run(tmp_path, posted_rows=[{"date": "2026-12-22", "url": "u"}], chat=FakeChat([]),
               poster=lambda t: 1 / 0, live=True)
    assert rec["status"] == "skipped"


def test_run_failed_write_never_posts(tmp_path):
    rec = _run(tmp_path, chat=FakeChat(["短"] * 3), poster=lambda t: 1 / 0, live=True)
    assert rec["status"] == "failed"


def test_run_post_failure_is_recorded(tmp_path):
    rec = _run(tmp_path, chat=FakeChat([GOOD]), poster=lambda t: None, live=True)
    assert rec["status"] == "post_failed"
    assert not (tmp_path / "posted.jsonl").exists()


def test_run_avoids_headlines_used_recently(tmp_path):
    rows = [{"date": "2026-12-15", "kind": "daily_news", "headline": HEADLINES[1]["title"]}]
    rec = _run(tmp_path, posted_rows=rows, chat=FakeChat(["短"] * 3), poster=lambda t: 1 / 0, live=True)
    assert rec["topic"]["headline"]["url"] == "https://x/3"


def test_launchd_plist_runs_daily_1230():
    root = Path(__file__).resolve().parents[2]
    d = plistlib.loads((root / "scripts" / "com.hsin.news-radar.daily-note.plist").read_bytes())
    assert d["Label"] == "com.hsin.news-radar.daily-note"
    cal = d["StartCalendarInterval"]
    cal = cal if isinstance(cal, dict) else cal[0]
    assert cal["Hour"] == 12 and cal["Minute"] == 30
    assert d["ProgramArguments"][-1].endswith("scripts/news_radar_daily_note.sh")
    assert "substack_radar.daily_note" in (root / "scripts" / "news_radar_daily_note.sh").read_text()


def test_money_numbers_beat_plain_counts():
    hs = [{"title": "輝達面臨2份股東提案", "url": "a", "source": "s"},
          {"title": "記憶體價格季漲15%", "url": "b", "source": "s"}]
    assert dn.pick_topic(hs, [])["headline"]["url"] == "b"


def test_low_value_headline_is_not_worth_a_note():
    assert dn.pick_topic([{"title": "輝達面臨2份股東提案", "url": "a", "source": "s"}], []) is None


def test_advertorial_headlines_are_skipped():
    hs = [{"title": "【廣編】某銀行定存年利率3%", "url": "ad", "source": "ETtoday 即時"},
          {"title": "油價下週漲0.3元", "url": "ok", "source": "s"}]
    assert dn.pick_topic(hs, [])["headline"]["url"] == "ok"
