"""每週經營會議的流程：鬼才寫 → 稽核 → 重寫、沒過不採用、實驗登記與排隊、主編決定。不連網、不叫模型。"""
import copy
import json
from datetime import date

import pytest

from substack_radar.growth import experiments, meeting

DAY = date(2026, 12, 13)


def _post(i, d, opened, sent=150, **kw):
    p = {"id": i, "date": d, "title": f"t{i}", "column": "智取未來", "sent": sent, "opened": opened,
         "likes": 0, "comments": 0, "restacks": 0, "subscribes": 0, "unsubscribes": 0}
    p.update(kw)
    return p



@pytest.fixture(autouse=True)
def _notes_policy_off(monkeypatch):
    """這個檔案測會議流程（併同類、排隊、decide），夾具沿用 Notes 類提案。
    「Notes 已停、不准提 Notes 類實驗」的政策另外在 test_growth_market_posts.py 測（2026-12-21）。"""
    monkeypatch.setattr(meeting.audit, "STOPPED_FAMILIES", {}, raising=False)

def raw_fixture():
    posts = [_post(i + 1, f"2026-11-{1 + 3 * i:02d}", 30 + (i % 3)) for i in range(10)]
    posts.append(_post(60, "2026-12-10", 28))
    return {
        "today": DAY.isoformat(), "posts": posts, "loyal_goal": 100,
        "readers": {"total": 156, "active": 61, "loyal": 40, "week": 37},
        "growth": {"7d": {"Substack": 0}, "28d": {"Substack": 0}},
        "notes_ours": [{"id": 409726913, "date": "2026-12-11", "url": "https://substack.com/note/c-409726913",
                        "chars": 200, "paras": 4, "likes": 2, "replies": 0, "restacks": 0}],
        "market_notes": [
            {"id": 1, "author": "A", "handle": "a", "date": "2026-12-10", "url": "https://substack.com/@a/note/c-1",
             "likes": 9, "replies": 1, "chars": 180, "paras": 3, "attachments": [], "body": "一"},
            {"id": 2, "author": "A", "handle": "a", "date": "2026-12-11", "url": "https://substack.com/@a/note/c-2",
             "likes": 3, "replies": 0, "chars": 400, "paras": 1, "attachments": ["image"], "body": "二"},
        ],
        "extra_facts": {"traffic.total.28d": 100, "notes_ours.replies_sent_7d": 0},
    }


GOOD_OPS = {
    "diagnosis": "固定在讀 40 位，離 100 位還差 60 位",
    "facts_used": [{"key": "readers.loyal", "value": 40}, {"key": "readers.loyal_goal", "value": 100},
                   {"key": "readers.loyal_gap", "value": 60}],
    "proposals": [{"id": "O1", "title": "文末連一篇相關舊文", "why": "固定在讀 40 位，新讀者要多讀幾篇才會留下",
                   "change": "每篇文末自動附一篇同主題的舊文連結", "family": "growth", "metric": "loyal",
                   "rule": {"type": "point_increase", "min_increase": 3}, "length": 4, "owner": "system",
                   "hsin_minutes_per_week": 0, "facts_used": [{"key": "readers.loyal", "value": 40}]}],
}
GOOD_MARKET = {
    "insights": [{"finding": "這週只有 2 則可比較，樣本少，僅供參考", "examples": ["https://substack.com/@a/note/c-1"],
                  "facts_used": [{"key": "market.notes_7d", "value": 2}]}],
    "proposals": [{"id": "M1", "title": "每日 Note 固定分三段", "why": "樣本少，僅供參考", "change": "每日 Note 固定寫成三段",
                   "family": "notes", "metric": "note_likes", "rule": {"type": "vs_baseline", "min_lift_pct": 20},
                   "length": 4, "owner": "system", "hsin_minutes_per_week": 0,
                   "facts_used": [{"key": "market.notes_7d", "value": 2}]}],
}


def make_chat(script):
    calls = []

    def chat(prompt, prefer):
        role = "ops" if prefer == meeting.PREFER["ops"] else "market"
        calls.append((role, prompt))
        seq = script[role]
        n = sum(1 for r, _ in calls if r == role) - 1
        return "```json\n" + json.dumps(seq[min(n, len(seq) - 1)], ensure_ascii=False) + "\n```", prefer

    chat.calls = calls
    return chat


@pytest.fixture
def growth_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(meeting, "GROWTH", tmp_path)
    return tmp_path


def _run(chat, raw=None):
    raw = raw or raw_fixture()
    return meeting.run(DAY, chat=chat, collect_fn=lambda day, market=True: copy.deepcopy(raw), mail=False)


def test_rewrites_until_audit_passes_then_writes_brief(growth_dir):
    bad = copy.deepcopy(GOOD_OPS)
    bad["diagnosis"] = "固定在讀 45 位，離 100 位還差 60 位"          # 45 是編的
    chat = make_chat({"ops": [bad, GOOD_OPS], "market": [GOOD_MARKET]})
    brief = _run(chat)
    ops = json.loads((growth_dir / "2026-12-13" / "ops.json").read_text(encoding="utf-8"))
    assert ops["ok"] and len(ops["attempts"]) == 2
    second_ops_prompt = [p for r, p in chat.calls if r == "ops"][1]
    assert "上一版沒過稽核" in second_ops_prompt and "45" in second_ops_prompt
    assert brief["diagnosis"] == GOOD_OPS["diagnosis"]
    assert [o["key"] for o in brief["options"]] == ["O1", "M1"]
    assert (growth_dir / "2026-12-13" / "brief.md").exists()
    assert "固定在讀 40／100" in brief["markdown"]


def test_report_that_never_passes_is_not_shown(growth_dir):
    bad = copy.deepcopy(GOOD_OPS)
    bad["proposals"][0]["change"] = "請系統代發 Note"
    brief = _run(make_chat({"ops": [bad], "market": [GOOD_MARKET]}))
    assert brief["diagnosis"] is None and brief["failed"] == ["ops"]
    assert [o["key"] for o in brief["options"]] == ["M1"]
    assert "沒過稽核" in brief["markdown"] and "代發 Note" not in brief["markdown"].split("## 沒過稽核")[0]


def test_known_changes_are_seeded_as_experiments(growth_dir):
    _run(make_chat({"ops": [GOOD_OPS], "market": [GOOD_MARKET]}))
    rows = experiments.load(growth_dir / "experiments.json")
    assert [(r["id"], r["status"], r["start"]) for r in rows] == [("E1", "running", "2026-12-14"),
                                                                ("E2", "queued", "2026-12-24")]
    assert rows[0]["baseline"]["n"] == 8


def test_prompt_carries_experiments_lessons_and_rejections(growth_dir):
    (growth_dir / "lessons.md").write_text("- 2026-11-01 E0〈舊實驗〉opened → 看不出來：x\n", encoding="utf-8")
    (growth_dir / "decisions.json").write_text(json.dumps(
        [{"date": "2026-12-06", "id": "O2", "title": "改週日也寄", "decision": "rejected"}], ensure_ascii=False),
        encoding="utf-8")
    chat = make_chat({"ops": [GOOD_OPS], "market": [GOOD_MARKET]})
    _run(chat)
    prompt = chat.calls[0][1]
    assert "E1〈結尾邀讀者回信或留言〉" in prompt and "進行中的 family：posts" in prompt
    assert "E0〈舊實驗〉" in prompt and "〈改週日也寄〉" in prompt
    assert "readers.loyal = 40" in prompt and "經營鬼才" in prompt


def test_decide_opens_or_queues_and_records_rejections(growth_dir):
    ops = copy.deepcopy(GOOD_OPS)
    ops["proposals"].append({**GOOD_OPS["proposals"][0], "id": "O2", "title": "開頭先講讀者的抉擇", "family": "posts",
                             "metric": "comments", "rule": {"type": "count_at_least", "count": 2}})
    _run(make_chat({"ops": [ops], "market": [GOOD_MARKET]}))
    meeting.decide(DAY, ["O1", "O2"], ["M1"], note="測試")
    rows = {r["proposal_id"]: r for r in experiments.load(growth_dir / "experiments.json")}
    assert rows["O1"]["status"] == "running" and rows["O1"]["start"] == "2026-12-14"
    assert rows["O1"]["implemented"] is False                       # 系統要改的，Claude 動手後才算
    assert rows["O2"]["status"] == "queued"                          # posts 類 E1 還在跑
    hist = json.loads((growth_dir / "decisions.json").read_text(encoding="utf-8"))
    assert {(h["id"], h["decision"]) for h in hist} == {("O1", "accepted"), ("O2", "accepted"), ("M1", "rejected")}
    with pytest.raises(SystemExit):
        meeting.decide(DAY, ["X9"])


def test_tick_settles_and_promotes_queued():
    raw = raw_fixture()
    raw["posts"].append(_post(70, "2026-12-14", 31, comments=1))
    rows = []
    meeting.seed(rows, raw)
    rows[0]["length"] = 1                                          # 讓 E1 只等 1 封就結算
    rows[0]["rule"] = {"type": "count_at_least", "count": 1}
    lines = meeting.tick(rows, raw, date(2026, 12, 24))
    assert rows[0]["status"] == "met" and len(lines) == 1 and "E1〈結尾邀讀者回信或留言〉" in lines[0]
    assert rows[1]["status"] == "running" and rows[1]["baseline"]["n"] == 8


def test_parse_json_and_rule_text():
    assert meeting.parse_json('廢話 ```json\n{"a": 1}\n``` 結尾') == {"a": 1}
    assert meeting.parse_json("沒有 JSON") is None
    assert meeting.rule_text({"family": "posts", "metric": "comments", "length": 4,
                              "rule": {"type": "count_at_least", "count": 2}}) == "接下來 4 封裡，至少 2 封有留言"
    assert meeting.rule_text({"family": "growth", "metric": "loyal", "length": 4,
                              "rule": {"type": "point_increase", "min_increase": 3}}) == "4 週後固定在讀人數多 3 位以上"


def test_count_cannot_exceed_length():
    from substack_radar.growth import audit, snapshot
    snap = snapshot.build(raw_fixture())
    bad = copy.deepcopy(GOOD_MARKET)
    bad["proposals"][0]["rule"] = {"type": "count_at_least", "count": 8}
    bad["proposals"][0]["length"] = 6
    assert any("count 不能比 length 大" in i for i in audit.check(bad, snap, role="market"))


def test_one_option_per_family_notes_agreement(growth_dir):
    ops = copy.deepcopy(GOOD_OPS)
    ops["proposals"][0].update(family="notes", metric="note_likes",
                               rule={"type": "vs_baseline", "min_lift_pct": 20}, title="Note 換開場")
    brief = _run(make_chat({"ops": [ops], "market": [GOOD_MARKET]}))
    assert [o["key"] for o in brief["options"]] == ["O1"]
    assert brief["options"][0]["also"] == "市場鬼才" and "市場鬼才也提了同一類" in brief["markdown"]


def test_reuse_raw_skips_collect(growth_dir):
    _run(make_chat({"ops": [GOOD_OPS], "market": [GOOD_MARKET]}))

    def boom(day, market=True):
        raise AssertionError("不該再抓一次")

    brief = meeting.run(DAY, chat=make_chat({"ops": [GOOD_OPS], "market": [GOOD_MARKET]}), collect_fn=boom,
                        mail=False, reuse_raw=True)
    assert brief["diagnosis"] == GOOD_OPS["diagnosis"]


def test_decide_can_pick_a_merged_proposal(growth_dir):
    ops = copy.deepcopy(GOOD_OPS)
    ops["proposals"][0].update(family="notes", metric="note_likes",
                               rule={"type": "vs_baseline", "min_lift_pct": 20}, title="Note 換開場")
    _run(make_chat({"ops": [ops], "market": [GOOD_MARKET]}))     # M1 跟 O1 同類，被併掉沒上 brief
    meeting.decide(DAY, ["M1"], ["O1"])
    rows = {r["proposal_id"]: r for r in experiments.load(growth_dir / "experiments.json")}
    assert rows["M1"]["status"] == "running"
