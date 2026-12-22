"""這一週的靈感來源（2026-12-22 主編）：接地氣、趕得上時事、市井小民的聲音；只有標題。"""
import json
import sqlite3
from datetime import date

from substack_radar import week_pulse as wp

DAY = date(2026, 12, 22)


def news_db(tmp_path, rows):
    path = tmp_path / "n.db"
    c = sqlite3.connect(path)
    c.execute("create table news_items(title, feed_name, published_at, url)")
    c.executemany("insert into news_items values(?,?,?,?)", rows)
    c.commit()
    return path


def test_news_keeps_wallet_stories_merges_the_same_event_and_skips_politics(tmp_path):
    rows = [("央行升息半碼 千萬房貸族每年多繳7725元", "ETtoday 即時", "2026-12-17T10:00", "u1"), ("央行宣布升息半碼 千萬房貸族每年多繳錢", "中央社 財經", "2026-12-18T10:00", "u2"),
            ("國民黨拿黨部抵押房產籌薪水", "自由時報 政治", "2026-12-18T10:00", "u3"), ("某藝人新戲開拍", "ETtoday 即時", "2026-12-18T10:00", "u4"),
            ("超商咖啡買二十送二十優惠一次看", "ETtoday 即時", "2026-12-21T10:00", "u5"), ("去年的房貸新聞已經過期很久", "ETtoday 即時", "2026-12-01T10:00", "u6")]
    got = wp.taiwan_news(DAY, db_path=news_db(tmp_path, rows))
    assert [(x["url"], x["outlets"]) for x in got] == [("u2", 2), ("u5", 1)]
    assert wp.taiwan_news(DAY, db_path=tmp_path / "沒有.db") == []


def test_one_hot_story_cannot_take_every_seat(tmp_path):
    titles = ["普發一萬元春節前入帳條件公布", "立法院三讀通過普發現金案細節", "總統府談普發時程與總預算協商", "地方政府加碼普發給縣民的爭議"]
    got = wp.taiwan_news(DAY, db_path=news_db(tmp_path, [(t, "ETtoday 即時", "2026-12-20T10:00", str(i)) for i, t in enumerate(titles)]))
    assert len(got) == 2


def test_street_talk_uses_the_whole_week_and_drops_tables(tmp_path):
    (tmp_path / "2026-12-20.json").write_text(json.dumps({"items": ["PTT房屋板｜[請益] 頭期款要不要跟爸媽借", "PTT股票板｜[情報] 三大法人買賣超", "TechNews｜不是鄉民"]}), encoding="utf-8")
    got = wp.street_talk(DAY, buzz=lambda: ["PTT科技工作板｜[討論] 尾牙辦在外縣市的交通車費用", "Google搜尋趨勢｜2890", "Google搜尋趨勢｜某明星婚外情的最新消息是什麼"], buzz_dir=tmp_path)
    assert [(x["title"], x["date"]) for x in got] == [("尾牙辦在外縣市的交通車費用", "2026-12-22"), ("頭期款要不要跟爸媽借", "2026-12-20")]

    def broken():
        raise OSError("斷線")
    assert [x["title"] for x in wp.street_talk(DAY, buzz=broken, buzz_dir=tmp_path)] == ["頭期款要不要跟爸媽借"]


def test_shows_are_recent_long_and_titles_only():
    def fetch(url):
        if url == "壞掉":
            raise OSError("404")
        return [{"date": "2026-12-21", "seconds": 3600.0, "source": "A", "title": "Rate cuts and rent", "url": "v1"}, {"date": "2026-12-21", "seconds": 50.0, "source": "A", "title": "short", "url": "v2"},
                {"date": "2026-11-01", "seconds": 3600.0, "source": "A", "title": "old", "url": "v3"}]
    got = wp.shows(DAY, sources=["好", "壞掉"], fetch=fetch)
    assert got == [{"title": "Rate cuts and rent", "source": "A", "date": "2026-12-21", "url": "v1"}]


def test_collect_numbers_everything_and_survives_missing_sources(monkeypatch):
    item = {"title": "標題", "source": "來源 站", "date": "2026-12-21", "url": ""}
    monkeypatch.setattr(wp, "taiwan_news", lambda d: [dict(item), dict(item, outlets=3)])
    monkeypatch.setattr(wp, "street_talk", lambda d: [])
    monkeypatch.setattr(wp, "shows", lambda d: [dict(item)])
    p = wp.collect(DAY)
    assert [x["id"] for x in p["N"]] == ["N1", "N2"] and p["V"][0]["id"] == "V1"
    text = wp.as_text(p)
    assert "N2｜12-21｜來源，3 家報｜標題" in text and "（沒有）" in text
