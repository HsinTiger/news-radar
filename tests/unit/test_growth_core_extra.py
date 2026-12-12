from __future__ import annotations

import copy
import math

import pytest

from substack_radar.growth import audit, experiments, snapshot


def _post(i, date, opened, column="智取未來", sent=150, **kw):
    d = {
        "id": i,
        "date": date,
        "title": f"title {i}",
        "column": column,
        "sent": sent,
        "opened": opened,
        "likes": 0,
        "comments": 0,
        "restacks": 0,
        "subscribes": 0,
        "unsubscribes": 0,
    }
    d.update(kw)
    return d


# ---------- snapshot edge cases ----------


def test_snapshot_minimal_and_missing_fields():
    snap = snapshot.build({"today": "2026-12-11"})
    assert snap["today"] == "2026-12-11"
    f = snap["facts"]
    assert not any(k.startswith("readers.") for k in f)
    assert not any(k.startswith("growth.") for k in f)
    assert f["posts.mailed_28d"] == 0
    assert f["notes_ours.n_7d"] == 0
    assert "notes_ours.likes_median_28d" not in f
    assert f["market.notes_7d"] == 0
    assert f["market.authors_7d"] == 0
    assert f["schedule.planned"] == 1
    assert f["schedule.mailed"] == 0
    assert f["schedule.missed"] == 1
    assert snap["schedule_missed"] == ["2026-12-10"]
    assert snap["posts_table"] == []
    assert snap["notes_ours_table"] == []
    assert snap["market_top"] == []
    assert snap["urls"] == []
    md = snapshot.to_markdown(snap)
    assert "2026-12-10" in md


def test_snapshot_readers_partial_and_goal_clamping():
    snap = snapshot.build(
        {
            "today": "2026-12-11",
            "readers": {"total": 200, "loyal": 120},
            "loyal_goal": 100,
        }
    )
    f = snap["facts"]
    assert f["readers.total"] == 200
    assert f["readers.loyal"] == 120
    assert f["readers.loyal_goal"] == 100
    assert f["readers.loyal_gap"] == 0
    assert "readers.active" not in f
    assert "readers.week" not in f

    snap2 = snapshot.build(
        {
            "today": "2026-12-11",
            "readers": {"total": 50},
            "loyal_goal": None,
        }
    )
    f2 = snap2["facts"]
    assert f2["readers.total"] == 50
    assert f2["readers.loyal_goal"] == 100
    assert "readers.loyal_gap" not in f2


def test_snapshot_single_post_and_zero_opened_res_is_none():
    # Single settled post -> empty neighbors -> res is None
    snap = snapshot.build(
        {
            "today": "2026-12-11",
            "posts": [{"id": 1, "date": "2026-12-01", "sent": 100, "opened": 20}],
        }
    )
    assert "post.1.res" not in snap["facts"]
    assert snap["posts_table"][0]["res"] is None
    assert snap["posts_table"][0]["column"] == ""
    assert snap["posts_table"][0]["title"] == ""

    # All neighbors have opened == 0 -> exp == 0 -> res is None
    snap2 = snapshot.build(
        {
            "today": "2026-12-11",
            "posts": [
                _post(1, "2026-11-01", 0),
                _post(2, "2026-11-05", 0),
                _post(3, "2026-11-10", 10),
            ],
        }
    )
    assert "post.3.res" not in snap2["facts"]
    assert snap2["facts"]["post.1.res"] == -1.0  # median([0, 10]) = 5 -> 0/5 - 1 = -1.0


def test_snapshot_windows_boundaries_and_limits():
    # 20 posts -> posts_table keeps top 16; last8/prev8 use S[-8:] and S[-16:-8]
    posts = [_post(i, f"2026-10-{i:02d}", 20 + i) for i in range(1, 21)]
    # Boundary dates for 28d (2026-11-14..2026-12-11) and settle (<=2026-12-08)
    posts.append(_post(21, "2026-11-13", 30))  # outside 28d
    posts.append(_post(22, "2026-11-14", 30))  # inside 28d (exact start)
    posts.append(_post(23, "2026-12-08", 30))  # settled (exact cutoff)
    posts.append(_post(24, "2026-12-09", 30))  # unsettled
    snap = snapshot.build({"today": "2026-12-11", "posts": posts})
    assert len(snap["posts_table"]) == 16
    assert snap["facts"]["posts.mailed_28d"] == 3
    by_id = {r["id"]: r for r in snap["posts_table"]}
    assert by_id[23]["settled"] is True
    assert by_id[24]["settled"] is False
    assert "post.23.res" in snap["facts"]
    assert "post.24.res" not in snap["facts"]


def test_snapshot_growth_empty_and_partial():
    snap = snapshot.build({"today": "2026-12-11", "growth": {"7d": {}}})
    assert snap["facts"]["growth.total.7d"] == 0
    assert "growth.total.28d" not in snap["facts"]


def test_snapshot_market_ties_zero_median_and_urls():
    snap = snapshot.build(
        {
            "today": "2026-12-11",
            "notes_ours": [
                {"id": 1, "date": "2026-12-05", "url": "https://a.com/1", "likes": 2},  # exact 7d start
                {"id": 2, "date": "2026-12-04", "url": "not-http", "likes": 4},
                {"id": 3, "date": "2026-12-05", "url": None, "likes": 6},
            ],
            "market_notes": [
                {"id": 20, "author": "Z", "date": "2026-12-05", "url": "https://m.com/20", "likes": 0, "chars": 121, "paras": 3, "body": "x" * 200},
                {"id": 10, "author": "Z", "date": "2026-12-06", "url": "https://m.com/10", "likes": 0, "chars": 250, "paras": 2, "attachments": None},
                {"id": 5, "author": "Z", "date": "2026-11-01", "url": "http://m.com/old", "likes": 0},
            ],
        }
    )
    f = snap["facts"]
    assert f["notes_ours.n_7d"] == 2
    assert [r["id"] for r in snap["market_top"]] == [10, 20]  # same rel (0), same likes (0), id asc
    assert len(snap["market_top"][1]["preview"]) == 160
    assert f["market.rel_median.chars_121_250"] == 0.0
    assert "market.rel_median.chars_other" not in f
    assert snap["urls"] == ["http://m.com/old", "https://a.com/1", "https://m.com/10", "https://m.com/20"]


def test_snapshot_schedule_before_start_and_on_monday():
    snap = snapshot.build({"today": "2026-12-10"})
    assert snap["facts"]["schedule.planned"] == 0
    assert snap["facts"]["schedule.mailed"] == 0
    assert snap["facts"]["schedule.missed"] == 0
    assert snap["schedule_missed"] == []

    # 2026-12-14 is Monday; today is excluded so only 2026-12-10 (Thu) is planned
    snap2 = snapshot.build({"today": "2026-12-14"})
    assert snap2["facts"]["schedule.planned"] == 1
    assert snap2["schedule_missed"] == ["2026-12-10"]


# ---------- audit edge cases ----------


SNAP = {
    "facts": {
        "readers.loyal": 40,
        "readers.total": 1191,
        "posts.opened_median_last8": 29.5,
        "post.11.res": -0.153,
        "market.rel_median.chars_121_250": 1.33,
    },
    "urls": ["https://substack.com/@b/note/c-81"],
}


def _ops(**overrides):
    r = {
        "diagnosis": "鐵粉 40 位，總人數 1,191 位，開信中位數 29.5",
        "facts_used": [
            {"key": "readers.loyal", "value": 40},
            {"key": "readers.total", "value": 1191},
            {"key": "posts.opened_median_last8", "value": 29.5},
        ],
        "proposals": [],
    }
    r.update(overrides)
    return r


def _prop(role="ops", **overrides):
    p = {
        "id": "O1" if role == "ops" else "M1",
        "title": "結尾問具體問題",
        "why": "最近一篇少了 15.3%",
        "change": "文末問一個問題",
        "family": "posts",
        "metric": "comments",
        "rule": {"type": "count_at_least", "count": 2},
        "length": 4,
        "owner": "system",
        "hsin_minutes_per_week": 0,
        "facts_used": [{"key": "post.11.res", "value": -0.153}],
    }
    p.update(overrides)
    return p


def test_audit_never_raises_on_garbage_inputs():
    assert audit.check(None, SNAP, role="ops") == ["[格式] 報告不是 JSON 物件"]
    assert audit.check([], SNAP, role="ops") == ["[格式] 報告不是 JSON 物件"]
    issues = audit.check(
        {"diagnosis": 123, "facts_used": [None, {"key": "a", "value": True}], "proposals": [None, {"id": 1, "rule": "x"}]},
        None,
        role="ops",
        history="bad",
        today=123,
    )
    assert issues and all(i.startswith("[") for i in issues)


def test_audit_rounding_and_number_grounding_edge_cases():
    # Thousands comma, dates in various formats, CJK glued to digits, safe ints, key ints
    r = _ops(
        diagnosis="2026-12-11、12/11、12月11日、12 月 11 號、2026年、12月，近8篇總計1,191人，第4篇開信30",
    )
    assert audit.check(r, SNAP, role="ops") == []

    # Safe int followed by % or ％ is NOT safe!
    r_pct = _ops(diagnosis="成長 5%，鐵粉 40 位")
    assert any("[數字]" in i and "5" in i for i in audit.check(r_pct, SNAP, role="ops"))
    r_pct_fw = _ops(diagnosis="成長 10％，鐵粉 40 位")
    assert any("[數字]" in i and "10" in i for i in audit.check(r_pct_fw, SNAP, role="ops"))

    # Rounding consistency: 30 matches 29.5 (d=0, diff=0.5 <= 0.5); 30.0 does NOT (d=1, diff=0.5 > 0.05)
    r_round_ok = _ops(
        diagnosis="開信 30 人",
        facts_used=[{"key": "posts.opened_median_last8", "value": 30}],
    )
    assert audit.check(r_round_ok, SNAP, role="ops") == []
    r_round_bad = _ops(
        diagnosis="開信 30.0 人",
        facts_used=[{"key": "posts.opened_median_last8", "value": 30.0}],
    )
    assert any("實際是 29.5" in i for i in audit.check(r_round_bad, SNAP, role="ops"))

    # Percentage rounding from negative fractional res (-0.153 -> 15% ok, 16% bad)
    r_p_ok = _ops(proposals=[_prop(why="少了 15%")])
    assert audit.check(r_p_ok, SNAP, role="ops") == []
    r_p_bad = _ops(proposals=[_prop(why="少了 16%")])
    assert any("16" in i for i in audit.check(r_p_bad, SNAP, role="ops"))

    # Numbers in URL inside why are ignored, and URL must exist in snapshot
    r_url = _ops(
        proposals=[
            _prop(
                why="參考 https://substack.com/@b/note/c-81 表現少了 15.3%",
            )
        ]
    )
    assert audit.check(r_url, SNAP, role="ops") == []


def test_audit_red_lines_case_and_boundaries():
    # ONLINE, FBI, line should NOT trigger
    r_ok = _ops(
        proposals=[
            _prop(
                title="ONLINE與FBI分析",
                why="看 line 畫出的趨勢少了 15.3%",
                change="不提禁詞，保持正常",
            )
        ]
    )
    assert audit.check(r_ok, SNAP, role="ops") == []

    # CJK with spaces inside should trigger
    r_cjk = _ops(proposals=[_prop(change="把 AI 關 掉 AI 標示")])
    assert "[紅線] 提到「關掉AI」" in audit.check(r_cjk, SNAP, role="ops")

    # ASCII CS exact case triggers, ASCII CI any case triggers
    r_cs = _ops(proposals=[_prop(change="在LINE群分享並發到FB與IG")])
    issues = audit.check(r_cs, SNAP, role="ops")
    assert "[紅線] 提到「LINE」" in issues
    assert "[紅線] 提到「FB」" in issues
    assert "[紅線] 提到「IG」" in issues

    r_ci = _ops(proposals=[_prop(change="去 tiktok 和 youtube 拍短片")])
    issues_ci = audit.check(r_ci, SNAP, role="ops")
    assert "[紅線] 提到「TikTok」" in issues_ci
    assert "[紅線] 提到「YouTube」" in issues_ci


def test_audit_format_constraints_and_bool_rejection():
    # Bool in facts_used value and hsin_minutes_per_week must fail
    r = _ops(
        facts_used=[{"key": "readers.loyal", "value": True}],
        proposals=[_prop(hsin_minutes_per_week=True, length=True)],
    )
    issues = audit.check(r, SNAP, role="ops")
    assert any(i.startswith("[格式]") for i in issues)

    # Growth length allows 2..8, posts requires 3..8
    r_growth_ok = _ops(
        proposals=[
            _prop(
                family="growth",
                metric="loyal",
                rule={"type": "point_increase", "min_increase": 0.5},
                length=2,
            )
        ]
    )
    assert audit.check(r_growth_ok, SNAP, role="ops") == []

    r_posts_short = _ops(proposals=[_prop(length=2)])
    assert any(i.startswith("[格式]") for i in audit.check(r_posts_short, SNAP, role="ops"))

    # Burden boundary: 20 ok, 21 fails; system minutes don't count
    r_b20 = _ops(
        proposals=[
            _prop(id="O1", owner="hsin", hsin_minutes_per_week=10),
            _prop(id="O2", owner="hsin", hsin_minutes_per_week=10),
        ]
    )
    assert audit.check(r_b20, SNAP, role="ops") == []

    r_sys = _ops(
        proposals=[
            _prop(id="O1", owner="system", hsin_minutes_per_week=15),
            _prop(id="O2", owner="hsin", hsin_minutes_per_week=15),
        ]
    )
    assert audit.check(r_sys, SNAP, role="ops") == []


def test_audit_repeat_window_and_punctuation():
    r = _ops(proposals=[_prop(title="「結尾」問、具體問題！")])
    # Rejected 28 days ago -> flagged
    hist28 = [{"date": "2026-11-13", "title": "結尾問具體問題", "decision": "rejected"}]
    assert any(
        i.startswith("[重複]")
        for i in audit.check(r, SNAP, role="ops", history=hist28, today="2026-12-11")
    )
    # Rejected 29 days ago -> NOT flagged
    hist29 = [{"date": "2026-11-12", "title": "結尾問具體問題", "decision": "rejected"}]
    assert audit.check(r, SNAP, role="ops", history=hist29, today="2026-12-11") == []
    # Accepted -> NOT flagged
    hist_acc = [{"date": "2026-12-01", "title": "結尾問具體問題", "decision": "accepted"}]
    assert audit.check(r, SNAP, role="ops", history=hist_acc, today="2026-12-11") == []
    # Future rejected date -> NOT flagged
    hist_fut = [{"date": "2026-12-12", "title": "結尾問具體問題", "decision": "rejected"}]
    assert audit.check(r, SNAP, role="ops", history=hist_fut, today="2026-12-11") == []


def test_audit_market_examples_non_http_and_dedup():
    r = {
        "insights": [
            {
                "finding": "測試發現",
                "examples": ["substack.com/note/1", "http://"],
                "facts_used": [],
            }
        ],
        "proposals": [
            _prop(role="market", id="M1", change="請系統代發"),
            _prop(role="market", id="M2", change="還是要代發"),
        ],
    }
    issues = audit.check(r, SNAP, role="market")
    assert sum(1 for i in issues if i == "[紅線] 提到「代發」") == 1
    assert sum(1 for i in issues if i.startswith("[連結]")) == 2


# ---------- experiments edge cases ----------


def test_experiments_notes_baseline_and_settle_and_noise():
    # Notes baseline with MAD > 0: [10, 12, 14, 14, 14, 14, 16, 18] -> med=14, mad=1.0
    notes = [
        {"id": i, "date": f"2026-11-{i:02d}", "likes": v, "replies": 0, "restacks": 0}
        for i, v in enumerate([10, 12, 14, 14, 14, 14, 16, 18], start=1)
    ]
    # 3 settled notes (date <= 2026-12-09 for today=2026-12-11, NOTE_SETTLE_DAYS=2) + 1 unsettled on 12-10
    notes.extend(
        [
            {"id": 101, "date": "2026-12-01", "likes": 15, "replies": 1, "restacks": 0},
            {"id": 102, "date": "2026-12-05", "likes": 15, "replies": 0, "restacks": 0},
            {"id": 103, "date": "2026-12-09", "likes": 15, "replies": 2, "restacks": 0},
            {"id": 104, "date": "2026-12-10", "likes": 100, "replies": 5, "restacks": 0},
        ]
    )
    data = {"posts": [], "notes_ours": notes, "readers": None}
    prop = {
        "id": "M1",
        "title": "短 Note",
        "family": "notes",
        "metric": "note_likes",
        "rule": {"type": "vs_baseline", "min_lift_pct": 5},
        "length": 3,
        "owner": "hsin",
    }
    row = experiments.open_experiment([], prop, start="2026-12-01", data=data)
    assert row["baseline"]["median"] == 14
    assert row["baseline"]["mad"] == 1.0
    # noise = 1.4826 * 1.0 / sqrt(3) ~= 0.856 -> 2*noise ~= 1.712 > 14*0.05 = 0.7
    # mean = 15, diff = 1.0 < 1.712 -> inconclusive even though +7.1% > 5%
    res = experiments.settle(row, data, today="2026-12-11")
    assert res["status"] == "inconclusive"
    assert res["value"] == 15.0
    assert res["baseline"] == 14.0
    assert res["lift_pct"] == 7.1

    # Running when today is 2026-12-10 (cutoff 2026-12-08 -> only 2 notes settled)
    res_run = experiments.settle(row, data, today="2026-12-10")
    assert res_run["status"] == "running" and res_run["n"] == 2
    # close does nothing when running, lesson_line raises ValueError
    experiments.close(row, res_run, today="2026-12-10")
    assert row["status"] == "running" and "closed" not in row
    with pytest.raises(ValueError):
        experiments.lesson_line(row, res_run)


def test_experiments_insufficient_baseline_and_growth_missing_readers():
    data = {
        "posts": [
            _post(1, "2026-11-01", 30),
            _post(2, "2026-11-05", 30),
            _post(3, "2026-11-10", 30),
            _post(10, "2026-12-01", 50),
            _post(11, "2026-12-03", 50),
            _post(12, "2026-12-05", 50),
        ],
        "notes_ours": [],
        "readers": None,
    }
    prop = {
        "id": "O1",
        "title": "測試",
        "family": "posts",
        "metric": "opened",
        "rule": {"type": "vs_baseline", "min_lift_pct": 10},
        "length": 3,
        "owner": "system",
    }
    row = experiments.open_experiment([], prop, start="2026-12-01", data=data)
    res = experiments.settle(row, data, today="2026-12-11")
    assert res["status"] == "inconclusive" and "基準不足" in res["detail"]

    gprop = {
        "id": "M2",
        "title": "改簡介",
        "family": "growth",
        "metric": "loyal",
        "rule": {"type": "point_increase", "min_increase": 3},
        "length": 2,
        "owner": "system",
    }
    grow = experiments.open_experiment([], gprop, start="2026-11-20", data=data)
    assert grow["baseline"] == {"value": None}
    gres = experiments.settle(grow, data, today="2026-12-11")
    assert gres["status"] == "inconclusive" and "沒有基準" in gres["detail"]


def test_experiments_next_id_numeric_and_reopen_after_close():
    assert experiments.next_id([]) == "E1"
    assert experiments.next_id([{"id": "E2"}, {"id": "E10"}, {"id": "E9a"}]) == "E11"

    rows = []
    prop = {
        "id": "O1",
        "title": "測試",
        "family": "posts",
        "metric": "comments",
        "rule": {"type": "count_at_least", "count": 2},
        "length": 3,
        "owner": "system",
    }
    data = {
        "posts": [
            _post(10, "2026-12-01", 30, comments=0),
            _post(11, "2026-12-03", 30, comments=0),
            _post(12, "2026-12-05", 30, comments=1),
        ],
        "notes_ours": [],
        "readers": None,
    }
    row = experiments.open_experiment(rows, prop, start="2026-12-01", data=data)
    res = experiments.settle(row, data, today="2026-12-11")
    assert res["status"] == "not_met" and res["value"] == 1 and res["baseline"] is None
    experiments.close(row, res, today="2026-12-11")
    # Can now open another posts experiment
    row2 = experiments.open_experiment(rows, prop, start="2026-12-12", data=data)
    assert row2["id"] == "E2"
