"""市場鬼才改看長文（2026-12-21 主編選「改看長文」）。

- collect.market_posts：同一批中文作者最近的長文（只收公開的 newsletter），窗口內的再抓全文算字數、留開場。
- snapshot：每篇跟那位作者平常的讚數比（rel），再按標題寫法、篇幅、星期、時段分組比。
- audit：Notes 已停（2026-12-20），不准提 Notes 類實驗；有長文可舉例時，市場觀察要舉長文。
"""
from __future__ import annotations

import json
from datetime import date

from substack_radar.growth import audit, collect, snapshot

TODAY = date(2026, 12, 20)          # 週日；正式窗口 12-05～12-18（最後 2 天的讚還在累積，不算）


# ---------- collect.market_posts ----------

def _api_post(pid, post_date, *, title="標題", subtitle="副標", likes=10, comments=1, restacks=0, wordcount=1000,
              type_="newsletter", audience="everyone", url=None, tbt=""):
    return {"id": pid, "type": type_, "audience": audience, "post_date": post_date, "title": title,
            "subtitle": subtitle, "reaction_count": likes, "comment_count": comments, "restacks": restacks,
            "wordcount": wordcount, "truncated_body_text": tbt,
            "canonical_url": url or f"https://a.substack.com/p/p{pid}"}


def _watchlist(tmp_path, authors):
    p = tmp_path / "watchlist.json"
    p.write_text(json.dumps({"authors": authors}, ensure_ascii=False), encoding="utf-8")
    return p


def make_get(profile: dict, bodies: dict, calls: list):
    def get(url):
        calls.append(url)
        if "/api/v1/profile/posts?profile_user_id=" in url:
            uid = int(url.split("profile_user_id=")[1].split("&")[0])
            if uid not in profile:
                raise RuntimeError("boom")
            return {"posts": profile[uid]}
        if "/api/v1/posts/by-id/" in url:
            pid = int(url.rstrip("/").rsplit("/", 1)[1])
            if pid not in bodies:
                raise RuntimeError("no body")
            return {"post": {"id": pid, "body_html": bodies[pid]}}
        raise AssertionError(f"不該打這個網址：{url}")
    return get


AUTHORS = [{"uid": 1, "name": "甲", "sub": "a"}, {"uid": 1, "name": "甲", "sub": "a2"},
           {"uid": 2, "name": "乙", "sub": "b"}, {"uid": 3, "name": "丙", "sub": "c"}]
PROFILE = {
    1: [_api_post(101, "2026-12-18T03:42:10.009Z", title="NVIDIA 10-Q 透露什麼？", likes=30),
        _api_post(102, "2026-12-19T16:30:00Z", likes=5),               # 台灣時間 12-20 00:30
        _api_post(103, "2026-12-10T01:00:00Z", likes=8),               # 窗口外
        _api_post(104, "2026-12-18T05:00:00Z", type_="podcast"),
        _api_post(105, "2026-12-18T05:00:00Z", audience="only_paid"),
        _api_post(106, "2026-12-18T05:00:00Z", title="ちょっとしたことです", subtitle="あいうえお"),
        {"id": 107, "type": "newsletter", "audience": "everyone"}],     # 沒有日期
    2: [_api_post(101, "2026-12-18T03:42:10.009Z", likes=99),          # 同一篇出現兩次：留第一次
        _api_post(201, "2026-12-17T10:00:00Z", likes=4, url="https://b.example.com/p/x")],
}
BODIES = {101: "<p>第一段<b>重點</b></p><p>Second para 二</p>", 102: "<p>" + "字" * 2500 + "</p>"}


def _run(tmp_path, **kw):
    calls: list = []
    kw = {"days": 7, "settle_days": 0, **kw}          # 機制測試用 12-14～12-20 的窗口；正式預設另外測
    rows = collect.market_posts(_watchlist(tmp_path, AUTHORS), today=TODAY, get=make_get(PROFILE, BODIES, calls),
                                pause=0, **kw)
    return rows, calls


def test_market_posts_keeps_public_newsletters_only(tmp_path):
    rows, _ = _run(tmp_path)
    assert [r["id"] for r in rows] == [103, 201, 101, 102]          # 照 (date, id) 排
    r = {x["id"]: x for x in rows}
    assert r[101]["author"] == "甲" and r[101]["handle"] == "a" and r[101]["likes"] == 30


def test_market_posts_fields_and_taiwan_time(tmp_path):
    rows, _ = _run(tmp_path)
    r = {x["id"]: x for x in rows}
    a = r[101]
    assert a["url"] == "https://a.substack.com/p/p101"
    assert a["date"] == "2026-12-18" and a["hour"] == 11
    assert a["title"] == "NVIDIA 10-Q 透露什麼？" and a["subtitle"] == "副標"
    assert (a["comments"], a["restacks"], a["wordcount"]) == (1, 0, 1000)
    assert r[102]["date"] == "2026-12-20" and r[102]["hour"] == 0
    assert r[201]["url"] == "https://b.example.com/p/x" and r[201]["author"] == "乙"


def test_market_posts_bodies_only_inside_window(tmp_path):
    rows, calls = _run(tmp_path)
    r = {x["id"]: x for x in rows}
    assert r[101]["chars"] == 6 and r[101]["opening"] == "第一段 重點 Second para 二"
    assert r[102]["chars"] == 2500 and r[102]["opening"] == "字" * 160
    assert r[103]["chars"] is None and r[103]["opening"] == ""      # 窗口外：不抓全文
    assert r[201]["chars"] is None and r[201]["opening"] == ""      # 全文抓不到：留空，不編
    body_ids = sorted(int(u.rstrip("/").rsplit("/", 1)[1]) for u in calls if "/posts/by-id/" in u)
    assert body_ids == [101, 102, 201]
    profile_calls = [u for u in calls if "/profile/posts" in u]
    assert len(profile_calls) == 3                                  # 同一個 uid 只抓一次；丙抓不到不會整個掛掉


def test_market_posts_caps_body_requests_newest_first(tmp_path):
    rows, calls = _run(tmp_path, max_bodies=2)
    body_ids = sorted(int(u.rstrip("/").rsplit("/", 1)[1]) for u in calls if "/posts/by-id/" in u)
    assert body_ids == [101, 102]
    assert {x["id"]: x for x in rows}[201]["chars"] is None


def test_market_posts_default_window_skips_fresh_posts(tmp_path):
    calls: list = []
    collect.market_posts(_watchlist(tmp_path, AUTHORS), today=TODAY, get=make_get(PROFILE, BODIES, calls), pause=0)
    body_ids = sorted(int(u.rstrip("/").rsplit("/", 1)[1]) for u in calls if "/posts/by-id/" in u)
    assert body_ids == [101, 103, 201]                              # 12-20 發的 102 還在累積讚，不抓


def test_market_posts_bad_watchlist_returns_empty(tmp_path):
    assert collect.market_posts(tmp_path / "nope.json", today=TODAY, get=make_get({}, {}, []), pause=0) == []


def test_collect_wires_market_posts(monkeypatch):
    monkeypatch.setattr(collect, "_api", lambda: (_ for _ in ()).throw(RuntimeError("no login")))
    monkeypatch.setattr(collect, "our_notes", lambda *a, **k: ([], 0))
    monkeypatch.setattr(collect, "market_notes", lambda *a, **k: [])
    seen = []
    monkeypatch.setattr(collect, "market_posts", lambda *a, **k: seen.append(k.get("today")) or [{"id": 1}])
    assert collect.collect(TODAY, market=True)["market_posts"] == [{"id": 1}]
    assert seen == [TODAY]
    assert collect.collect(TODAY, market=False)["market_posts"] == []
    assert len(seen) == 1

    def boom(*a, **k):
        raise RuntimeError("API 改了")
    monkeypatch.setattr(collect, "market_posts", boom)
    assert collect.collect(TODAY, market=True)["market_posts"] == []


# ---------- snapshot ----------

def _row(pid, author, d, likes, *, title="我錯了", chars=None, hour=9, url=None, opening="開場"):
    return {"id": pid, "uid": {"A": 1, "B": 2, "C": 3, "D": 4}.get(author, 9), "author": author,
            "handle": author.lower(), "url": url if url is not None else f"https://{author.lower()}.substack.com/p/p{pid}",
            "date": d, "hour": hour, "title": title, "subtitle": "副", "likes": likes, "comments": 1, "restacks": 0,
            "wordcount": 100, "chars": chars, "opening": opening}


def raw_posts():
    """today 12-20 → 只算 12-05～12-18 發的。
    A 平常 20 讚（12-20 那篇 400 讚還在累積，不算進平常）；B 平常 8 讚；C 平常 2.5 讚（太小，不列）；
    D 的英文版不算，中文版平常 10 讚。"""
    return {"today": "2026-12-20", "posts": [], "readers": None, "loyal_goal": 100, "notes_ours": [],
            "market_notes": [],
            "market_posts": [
                _row(1, "A", "2026-12-01", 10),
                _row(2, "A", "2026-12-05", 20, title="我錯了", hour=12),
                _row(3, "A", "2026-12-17", 30, title="2026 年三個變化：利率、AI、房市", chars=3000, hour=8),
                _row(4, "A", "2026-12-20", 400, title="今天發的", chars=1000, hour=7),
                _row(5, "B", "2026-12-02", 8),
                _row(6, "B", "2026-12-10", 12, title="為什麼 AI 融資卡關？", chars=1500, hour=20),
                _row(7, "B", "2026-12-18", 4, title="三件事", chars=2000, hour=9, opening="開" * 300),
                _row(8, "C", "2026-12-08", 3, title="小帳號一"),
                _row(9, "C", "2026-12-12", 2, title="小帳號二"),
                _row(10, "D", "2026-12-15", 50, title="Taiwan a Card in Trump's Hand?", chars=0, hour=17),
                _row(11, "D", "2026-12-15", 10, title="台灣是一張牌？", chars=4500, hour=17),
            ]}


def test_snapshot_market_posts_rel_and_top():
    snap = snapshot.build(raw_posts())
    f = snap["facts"]
    assert f["market.posts_14d"] == 5 and f["market.post_authors_14d"] == 3
    assert [r["id"] for r in snap["market_posts_top"]] == [3, 6, 2, 11, 7]
    assert f["market.post.3.rel"] == 1.5 and f["market.post.6.rel"] == 1.5
    assert f["market.post.2.rel"] == 1.0 and f["market.post.11.rel"] == 1.0 and f["market.post.7.rel"] == 0.5
    assert f["market.post.3.likes"] == 30 and f["market.post.3.comments"] == 1 and f["market.post.3.restacks"] == 0
    assert f["market.post.3.chars"] == 3000 and "market.post.2.chars" not in f
    for pid in (1, 4, 5, 8, 9, 10):                                   # 窗口外、還在累積、小帳號、英文版
        assert f"market.post.{pid}.rel" not in f
    top = snap["market_posts_top"][0]
    for k in ("id", "author", "handle", "url", "date", "weekday", "hour", "likes", "comments", "restacks", "rel",
              "chars", "title", "subtitle", "opening"):
        assert k in top
    assert top["weekday"] == 4 and top["hour"] == 8
    assert len(snap["market_posts_top"][4]["opening"]) == 160


def test_snapshot_market_posts_groups():
    f = snapshot.build(raw_posts())["facts"]
    want = {
        "title_question": (1.25, 2), "title_no_question": (1.0, 3),
        "title_number": (1.5, 1), "title_no_number": (1.0, 4),
        "title_colon": (1.5, 1), "title_no_colon": (1.0, 4),
        "title_short": (1.0, 4), "title_long": (1.5, 1),
        "chars_under2000": (1.5, 1), "chars_2000_4000": (1.0, 2), "chars_over4000": (1.0, 1),
        "dow_tue": (1.0, 1), "dow_thu": (1.5, 2), "dow_fri": (0.5, 1), "dow_sat": (1.0, 1),
        "time_morning": (1.0, 2), "time_afternoon": (1.0, 2), "time_evening": (1.5, 1),
    }
    for g, (med, n) in want.items():
        assert f[f"market.post_rel_median.{g}"] == med, g
        assert f[f"market.post_n.{g}"] == n, g
    for g in ("dow_mon", "dow_wed", "dow_sun"):
        assert f"market.post_rel_median.{g}" not in f and f"market.post_n.{g}" not in f


def test_snapshot_market_post_urls_join_the_link_list():
    raw = raw_posts()
    raw["market_posts"].append(_row(12, "A", "2026-12-15", 1, url=""))
    snap = snapshot.build(raw)
    for pid, a in ((1, "a"), (3, "a"), (4, "a"), (6, "b"), (8, "c"), (11, "d")):
        assert f"https://{a}.substack.com/p/p{pid}" in snap["urls"]
    assert "https://d.substack.com/p/p10" not in snap["urls"]          # 英文版不進清單
    assert "" not in snap["urls"] and snap["urls"] == sorted(set(snap["urls"]))


def test_snapshot_without_market_posts():
    raw = raw_posts()
    del raw["market_posts"]
    snap = snapshot.build(raw)
    assert snap["facts"]["market.posts_14d"] == 0 and snap["facts"]["market.post_authors_14d"] == 0
    assert snap["market_posts_top"] == []
    assert not any(k.startswith("market.post_rel_median.") for k in snap["facts"])


def test_markdown_has_long_form_table():
    snap = snapshot.build(raw_posts())
    md = snapshot.to_markdown(snap)
    assert "## 市場上表現突出的長文" in md
    sec = md.split("## 市場上表現突出的長文", 1)[1]
    assert "2026-12-05～2026-12-18" in sec
    assert "為什麼 AI 融資卡關？" in sec and "https://b.substack.com/p/p6" in sec and "週四" in sec
    for k in snap["facts"]:
        assert f"- {k} = " in md
    empty = snapshot.to_markdown(snapshot.build({"today": "2026-12-20", "posts": [], "readers": None}))
    assert "## 市場上表現突出的長文\n（無）" in empty


# ---------- audit ----------

SNAP = {"facts": {"readers.loyal": 40, "readers.loyal_goal": 100, "readers.loyal_gap": 60,
                  "market.post.4.rel": 1.6, "market.posts_14d": 4},
        "urls": ["https://a.substack.com/p/p4", "https://substack.com/@b/note/c-81"]}


def _prop(pid, family="posts", metric="comments"):
    rule = {"type": "point_increase", "min_increase": 3} if family == "growth" else {"type": "count_at_least",
                                                                                     "count": 2}
    return {"id": pid, "title": "標題改成問句", "why": "問句標題這週表現是平常的 1.6 倍", "change": "週一、週四的標題改成問句",
            "family": family, "metric": metric, "rule": rule, "length": 4, "owner": "system",
            "hsin_minutes_per_week": 0, "facts_used": [{"key": "market.post.4.rel", "value": 1.6}]}


def _market(example, family="posts", metric="comments"):
    return {"insights": [{"finding": "問句標題這週表現是平常的 1.6 倍", "examples": [example],
                          "facts_used": [{"key": "market.post.4.rel", "value": 1.6}]}],
            "proposals": [_prop("M1", family, metric)]}


def _ops(family="posts", metric="comments"):
    return {"diagnosis": "固定在讀 40 位，離 100 位還差 60 位",
            "facts_used": [{"key": "readers.loyal", "value": 40}, {"key": "readers.loyal_goal", "value": 100},
                           {"key": "readers.loyal_gap", "value": 60}],
            "proposals": [_prop("O1", family, metric)]}


def test_long_form_reports_pass():
    assert audit.check(_market("https://a.substack.com/p/p4"), SNAP, role="market") == []
    assert audit.check(_ops(), SNAP, role="ops") == []


def test_notes_family_is_stopped_for_both_roles():
    assert "notes" in audit.STOPPED_FAMILIES
    for role, rep in (("ops", _ops("notes", "note_likes")),
                      ("market", _market("https://a.substack.com/p/p4", "notes", "note_likes"))):
        issues = audit.check(rep, SNAP, role=role)
        assert any(i.startswith("[範圍]") and "Notes 已停" in i for i in issues), (role, issues)


def test_market_examples_must_be_long_form_when_available():
    issues = audit.check(_market("https://substack.com/@b/note/c-81"), SNAP, role="market")
    assert any(i.startswith("[範圍]") and "長文" in i for i in issues)
    no_posts = {"facts": SNAP["facts"], "urls": ["https://substack.com/@b/note/c-81"]}
    assert audit.check(_market("https://substack.com/@b/note/c-81"), no_posts, role="market") == []
