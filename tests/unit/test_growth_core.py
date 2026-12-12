"""WO-10 驗收：每週經營會議的三個純計算模組（snapshot / audit / experiments）。這個檔是驗收標準，不准改。"""
import copy

import pytest

from substack_radar.growth import audit, experiments, snapshot

OPENED = [30, 32, 28, 40, 26, 34, 30, 29, 31, 27]
DATES = ["2026-11-01", "2026-11-04", "2026-11-07", "2026-11-10", "2026-11-13",
         "2026-11-16", "2026-11-19", "2026-11-22", "2026-11-25", "2026-11-28"]


def _post(i, date, opened, column, sent=150, **kw):
    d = {"id": i, "date": date, "title": f"t{i}", "column": column, "sent": sent, "opened": opened,
         "likes": 0, "comments": 0, "restacks": 0, "subscribes": 0, "unsubscribes": 0}
    d.update(kw)
    return d


def raw_fixture():
    posts = [_post(i + 1, DATES[i], OPENED[i], "吹牛免稅" if i % 2 == 0 else "智取未來",
                   comments=1 if i == 9 else 0) for i in range(10)]
    posts.append(_post(50, "2026-11-15", 0, "賺錢有道", sent=0))        # 只上網站，沒寄信
    posts.append(_post(60, "2026-12-10", 26, "智取未來", sent=156))     # 才兩天，還在累積
    posts.reverse()
    return {
        "today": "2026-12-11",
        "posts": posts,
        "readers": {"total": 156, "active": 61, "loyal": 40, "week": 37},
        "loyal_goal": 100,
        "growth": {"7d": {"substack": 1, "notes": 0}, "28d": {"substack": 3, "notes": 2, "direct": 1}},
        "notes_ours": [
            {"id": 1, "date": "2026-12-10", "url": "https://substack.com/note/c-1", "chars": 200, "paras": 4,
             "likes": 3, "replies": 1, "restacks": 0},
            {"id": 2, "date": "2026-12-04", "url": "https://substack.com/note/c-2", "chars": 150, "paras": 3,
             "likes": 1, "replies": 0, "restacks": 0},
            {"id": 3, "date": "2026-11-01", "url": "https://substack.com/note/c-3", "chars": 100, "paras": 2,
             "likes": 5, "replies": 0, "restacks": 0},
        ],
        "market_notes": [
            {"id": 71, "author": "A", "handle": "a", "date": "2026-12-10", "url": "https://substack.com/@a/note/c-71",
             "likes": 10, "replies": 0, "chars": 300, "paras": 5, "attachments": ["image"], "body": "A 的近況"},
            {"id": 72, "author": "A", "handle": "a", "date": "2026-12-01", "url": "https://substack.com/@a/note/c-72",
             "likes": 20, "replies": 0, "chars": 300, "paras": 5, "attachments": [], "body": "舊"},
            {"id": 73, "author": "A", "handle": "a", "date": "2026-11-20", "url": "https://substack.com/@a/note/c-73",
             "likes": 30, "replies": 0, "chars": 300, "paras": 5, "attachments": [], "body": "更舊"},
            {"id": 81, "author": "B", "handle": "b", "date": "2026-12-09", "url": "https://substack.com/@b/note/c-81",
             "likes": 4, "replies": 1, "chars": 180, "paras": 2, "attachments": [], "body": "B 一"},
            {"id": 82, "author": "B", "handle": "b", "date": "2026-12-08", "url": "https://substack.com/@b/note/c-82",
             "likes": 2, "replies": 0, "chars": 90, "paras": 3, "attachments": [], "body": "B 二"},
        ],
    }


# ---------- snapshot ----------

def test_snapshot_reader_and_post_facts():
    f = snapshot.build(raw_fixture())["facts"]
    assert f["readers.loyal"] == 40 and f["readers.loyal_goal"] == 100 and f["readers.loyal_gap"] == 60
    assert f["posts.mailed_28d"] == 6
    assert f["posts.opened_median_last8"] == 29.5
    assert f["posts.opened_median_prev8"] == 31
    assert f["posts.opened_change_pct"] == -4.8
    assert f["posts.comments_total_last8"] == 1
    assert f["column.吹牛免稅.n_28d"] == 2 and f["column.吹牛免稅.opened_mean_28d"] == 30.5
    assert f["column.智取未來.n_28d"] == 4 and f["column.智取未來.opened_mean_28d"] == 29.0


def test_snapshot_detrended_residuals_skip_unsettled_and_web_only():
    snap = snapshot.build(raw_fixture())
    f = snap["facts"]
    assert f["post.1.res"] == 0.0
    assert f["post.4.res"] == 0.333
    assert f["post.10.res"] == -0.1
    assert "post.60.res" not in f and f["post.60.opened"] == 26
    assert "post.50.res" not in f
    table = snap["posts_table"]
    assert [r["id"] for r in table[:3]] == [60, 10, 9]
    assert table[0]["mailed"] is True and table[0]["settled"] is False and table[0]["res"] is None
    assert next(r for r in table if r["id"] == 50)["mailed"] is False


def test_snapshot_growth_notes_and_market():
    snap = snapshot.build(raw_fixture())
    f = snap["facts"]
    assert f["growth.total.7d"] == 1 and f["growth.total.28d"] == 6 and f["growth.direct.28d"] == 1
    assert f["notes_ours.n_7d"] == 1 and f["notes_ours.likes_median_28d"] == 2.0
    assert f["note.1.likes"] == 3
    assert f["market.notes_7d"] == 3 and f["market.authors_7d"] == 2
    assert [r["id"] for r in snap["market_top"]] == [81, 82, 71]
    assert f["market.note.81.rel"] == 1.33 and f["market.note.71.rel"] == 0.5
    assert f["market.rel_median.text_only"] == 1.0
    assert f["market.rel_median.with_attachment"] == 0.5
    assert f["market.rel_median.paras_3plus"] == 0.58
    assert f["market.rel_median.chars_121_250"] == 1.33
    assert len(snap["urls"]) == 8 and snap["urls"] == sorted(snap["urls"])


def test_snapshot_facts_are_plain_numbers():
    for k, v in snapshot.build(raw_fixture())["facts"].items():
        assert isinstance(v, (int, float)) and not isinstance(v, bool), k


def test_snapshot_schedule_counts_missed_mondays_and_thursdays():
    raw = raw_fixture()
    raw["today"] = "2026-12-22"
    raw["posts"] = [_post(91, "2026-12-10", 30, "智取未來"), _post(92, "2026-12-17", 30, "智取未來")]
    snap = snapshot.build(raw)
    assert snap["facts"]["schedule.planned"] == 4
    assert snap["facts"]["schedule.mailed"] == 2
    assert snap["facts"]["schedule.missed"] == 2
    assert snap["schedule_missed"] == ["2026-12-14", "2026-12-21"]


def test_snapshot_markdown_lists_every_fact():
    snap = snapshot.build(raw_fixture())
    md = snapshot.to_markdown(snap)
    assert md.startswith("# 經營快照 2026-12-11")
    for k in snap["facts"]:
        assert f"- {k} = " in md
    assert "https://substack.com/@b/note/c-81" in md


# ---------- audit ----------

SNAP = {"facts": {"readers.loyal": 40, "readers.loyal_goal": 100, "readers.loyal_gap": 60,
                  "posts.opened_median_last8": 29.5, "post.11.res": -0.153, "market.note.81.rel": 1.33,
                  "market.rel_median.chars_121_250": 1.33, "posts.mailed_28d": 6},
        "urls": ["https://substack.com/@b/note/c-81"]}


def good_ops():
    return {
        "diagnosis": "鐵粉 40 位，離目標 100 還差 60；每封開信中位數 29.5 人",
        "facts_used": [{"key": "readers.loyal", "value": 40}, {"key": "readers.loyal_goal", "value": 100},
                       {"key": "readers.loyal_gap", "value": 60}, {"key": "posts.opened_median_last8", "value": 29.5}],
        "proposals": [{
            "id": "O1", "title": "結尾問一個具體問題", "why": "最近一篇比趨勢少了 15.3%，留言幾乎是 0",
            "change": "每篇結尾問一個只有這篇問得出來的問題，請讀者回信", "family": "posts", "metric": "comments",
            "rule": {"type": "count_at_least", "count": 2}, "length": 4, "owner": "system",
            "hsin_minutes_per_week": 0, "facts_used": [{"key": "post.11.res", "value": -0.153}]}],
    }


def good_market():
    return {
        "insights": [{"finding": "121–250 字的 Note 表現是作者平常的 1.33 倍",
                      "examples": ["https://substack.com/@b/note/c-81"],
                      "facts_used": [{"key": "market.rel_median.chars_121_250", "value": 1.33}]}],
        "proposals": [{
            "id": "M1", "title": "每週兩則短 Note", "why": "短而分段的 Note 表現比較好，是作者平常的 1.33 倍",
            "change": "每週貼兩則 121–250 字、分三段以上的 Note", "family": "notes", "metric": "note_likes",
            "rule": {"type": "vs_baseline", "min_lift_pct": 20}, "length": 4, "owner": "hsin",
            "hsin_minutes_per_week": 4, "facts_used": [{"key": "market.note.81.rel", "value": 1.33}]}],
    }


def test_good_reports_pass():
    assert audit.check(good_ops(), SNAP, role="ops") == []
    assert audit.check(good_market(), SNAP, role="market") == []


def test_wrong_or_unknown_fact_is_flagged():
    r = good_ops()
    r["facts_used"][0]["value"] = 41
    assert any(i.startswith("[數字]") and "readers.loyal" in i for i in audit.check(r, SNAP, role="ops"))
    r = good_ops()
    r["facts_used"].append({"key": "readers.fans", "value": 3})
    assert "[數字] 找不到 key：readers.fans" in audit.check(r, SNAP, role="ops")


def test_number_without_source_is_flagged():
    r = good_ops()
    r["diagnosis"] = "開信率只有 45%，鐵粉 40 位"
    issues = audit.check(r, SNAP, role="ops")
    assert any(i.startswith("[數字]") and "45" in i for i in issues)


def test_link_not_in_snapshot_is_flagged():
    r = good_market()
    r["insights"][0]["examples"] = ["https://substack.com/@x/note/c-999"]
    assert any(i.startswith("[連結]") for i in audit.check(r, SNAP, role="market"))


def test_red_lines():
    r = good_ops()
    r["proposals"][0]["change"] = "請系統代發 Note"
    assert "[紅線] 提到「代發」" in audit.check(r, SNAP, role="ops")
    r = good_ops()
    r["proposals"][0]["why"] = "去 Threads 經營"
    assert "[紅線] 提到「Threads」" in audit.check(r, SNAP, role="ops")


def test_too_many_proposals_and_burden():
    r = good_ops()
    p = r["proposals"][0]
    r["proposals"] = [dict(p, id="O1"), dict(p, id="O2"), dict(p, id="O1")]
    assert any(i.startswith("[格式]") for i in audit.check(r, SNAP, role="ops"))
    r = good_ops()
    r["proposals"] = [dict(p, id="O1", owner="hsin", hsin_minutes_per_week=15),
                      dict(p, id="O2", owner="hsin", hsin_minutes_per_week=10)]
    assert "[負擔] 主編每週要花 25 分鐘，超過 20" in audit.check(r, SNAP, role="ops")


def test_repeat_of_recently_rejected_title():
    hist = [{"date": "2026-12-01", "title": "結尾問一個具體問題", "decision": "rejected"}]
    issues = audit.check(good_ops(), SNAP, role="ops", history=hist, today="2026-12-11")
    assert any(i.startswith("[重複]") for i in issues)


def test_feedback_text():
    assert audit.feedback([]) == ""
    fb = audit.feedback(["[數字] x"])
    assert fb.startswith("上一版沒過稽核") and "- [數字] x" in fb


# ---------- experiments ----------

def exp_data(values, field="opened", dates=("2026-12-01", "2026-12-03", "2026-12-05", "2026-12-07")):
    posts = [_post(100 + i, f"2026-11-0{i + 1}", 30, "智取未來") for i in range(8)]
    posts.append(_post(99, "2026-11-09", 0, "賺錢有道", sent=0))
    for i, (d, v) in enumerate(zip(dates, values)):
        posts.append(_post(200 + i, d, v if field == "opened" else 30, "智取未來",
                           **({field: v} if field != "opened" else {})))
    return {"posts": posts, "notes_ours": [], "readers": {"total": 156, "active": 61, "loyal": 40, "week": 37}}


PROP = {"id": "O1", "title": "傍晚寄", "family": "posts", "metric": "opened",
        "rule": {"type": "vs_baseline", "min_lift_pct": 10}, "length": 4, "owner": "system"}


def test_open_captures_baseline_and_settles_kept():
    rows = []
    data = exp_data([34, 34, 34, 34])
    row = experiments.open_experiment(rows, PROP, start="2026-12-01", data=data)
    assert row["id"] == "E1" and rows == [row]
    assert row["baseline"]["values"] == [30] * 8 and row["baseline"]["median"] == 30 and row["baseline"]["mad"] == 0
    res = experiments.settle(row, data, today="2026-12-11")
    assert res["status"] == "kept" and res["value"] == 34.0 and res["baseline"] == 30.0 and res["lift_pct"] == 13.3


@pytest.mark.parametrize("vals,status", [([31] * 4, "inconclusive"), ([25] * 4, "reverted")])
def test_settle_inconclusive_and_reverted(vals, status):
    data = exp_data(vals)
    row = experiments.open_experiment([], PROP, start="2026-12-01", data=data)
    assert experiments.settle(row, data, today="2026-12-11")["status"] == status


def test_running_until_enough_settled_posts():
    data = exp_data([34, 34, 34, 34], dates=("2026-12-01", "2026-12-03", "2026-12-05", "2026-12-10"))
    row = experiments.open_experiment([], PROP, start="2026-12-01", data=data)
    res = experiments.settle(row, data, today="2026-12-11")
    assert res["status"] == "running" and res["n"] == 3 and res["detail"] == "已累積 3/4"


def test_count_at_least():
    prop = dict(PROP, metric="comments", rule={"type": "count_at_least", "count": 2}, title="結尾邀回信")
    data = exp_data([0, 1, 0, 2], field="comments")
    row = experiments.open_experiment([], prop, start="2026-12-01", data=data)
    res = experiments.settle(row, data, today="2026-12-11")
    assert res["status"] == "met" and res["value"] == 2


def test_one_running_experiment_per_family():
    rows = []
    experiments.open_experiment(rows, PROP, start="2026-12-01", data=exp_data([30] * 4))
    with pytest.raises(ValueError):
        experiments.open_experiment(rows, dict(PROP, id="O2"), start="2026-12-02", data=exp_data([30] * 4))
    note_prop = dict(PROP, id="M1", family="notes", metric="note_likes")
    experiments.open_experiment(rows, note_prop, start="2026-12-02", data=exp_data([30] * 4))
    assert [r["id"] for r in experiments.running(rows)] == ["E1", "E2"]
    assert [r["id"] for r in experiments.running(rows, "notes")] == ["E2"]


def test_growth_point_increase():
    prop = {"id": "M2", "title": "首頁改版", "family": "growth", "metric": "loyal",
            "rule": {"type": "point_increase", "min_increase": 3}, "length": 2, "owner": "system"}
    start_data = exp_data([30] * 4)
    row = experiments.open_experiment([], prop, start="2026-11-20", data=start_data)
    assert row["baseline"] == {"value": 40}
    later = copy.deepcopy(start_data)
    later["readers"]["loyal"] = 45
    res = experiments.settle(row, later, today="2026-12-11")
    assert res["status"] == "met" and res["value"] == 45 and res["baseline"] == 40
    assert experiments.settle(dict(row, length=4), later, today="2026-12-11")["status"] == "running"


def test_close_and_lesson_line():
    data = exp_data([34, 34, 34, 34])
    row = experiments.open_experiment([], PROP, start="2026-12-01", data=data)
    res = experiments.settle(row, data, today="2026-12-11")
    experiments.close(row, res, today="2026-12-11")
    assert row["status"] == "kept" and row["closed"] == "2026-12-11" and row["result"] == res
    line = experiments.lesson_line(row, res)
    assert line.startswith("- 2026-12-01 E1〈傍晚寄〉opened → 有效，留下：")


def test_save_load_and_next_id(tmp_path):
    p = tmp_path / "nested" / "experiments.json"
    assert experiments.load(p) == []
    rows = [{"id": "E1"}, {"id": "E3"}, {"id": "bad"}]
    experiments.save(p, rows)
    assert experiments.load(p) == rows
    assert experiments.next_id(rows) == "E4"
