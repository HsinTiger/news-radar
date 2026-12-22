"""WO-14：每日 Note 先吃短影音流水線查證好的數字，沒有才用新聞標題。"""
import json
from datetime import date

from substack_radar import daily_note as dn
from substack_radar import shorts_topic as stp

DAY = date(2026, 12, 22)
META = {"title": "就數論事｜路易莎半年賣 15.7 億", "axis": "觀眾以為路易莎很好賺，數字說它半年營收 15.7 億只賺 670.5 萬，所以你會照喝，還是改喝超商？"}
SRC = "# 查證\n查證日期：2026-12-21\n\n## 放進影片的數字與出處\n\n- 上半年營收 15.71 億元，https://ec.ltn.com.tw/a/1 ，淨利 670.5 萬\n\n## 其他\n不要這段 999"
GOOD = ("很多人以為路易莎滿街分店，老闆一定賺翻。\n\n結果它上半年營收 15.71 億元，最後只留下 670.5 萬，等於忙了半年幾乎沒賺到什麼。\n\n"
        "我以前也覺得生意做大就會賺錢，現在比較想先看留得下來的有多少。分店越開越多，不代表口袋越來越深，這件事放在領薪水的人身上好像也一樣，薪水變高，花費跟著變大，最後留下來的沒有多多少。\n\n"
        "如果咖啡因為這樣要漲價，你會照喝，還是改喝超商？")


def _show(files):
    return lambda path: files.get(path)


def test_latest_reads_facts_and_falls_back_to_yesterday():
    files = {"runs/2026-12-21/meta.json": json.dumps(META, ensure_ascii=False), "runs/2026-12-21/sources_internal.md": SRC}
    t = stp.latest(DAY, show=_show(files))
    assert t["date"] == "2026-12-21" and t["title"] == META["title"] and t["url"] == "https://ec.ltn.com.tw/a/1"
    assert "15.71" in t["facts"] and "999" not in t["facts"]
    assert stp.latest(DAY, used_titles={META["title"]}, show=_show(files)) is None
    assert stp.latest(DAY, show=_show({"runs/2026-12-22/meta.json": "壞掉"})) is None


def _run(tmp_path, chat, shorts, posted):
    return dn.run(DAY, headlines=[{"title": "油價下週漲0.3元", "url": "https://n/1", "source": "中央社"}], experiences_md="", snapshot_facts={},
                  posted_rows=[], chat=chat, poster=lambda t: posted.append(t) or "https://substack.com/note/c-9", live=True,
                  out_dir=tmp_path / "d", posted_path=tmp_path / "p.jsonl", shorts=shorts)


def test_note_uses_shorts_first(tmp_path):
    posted, prompts = [], []
    t = {"title": META["title"], "axis": META["axis"], "facts": SRC, "url": "https://ec.ltn.com.tw/a/1", "date": "2026-12-21"}
    rec = _run(tmp_path, lambda p: prompts.append(p) or GOOD, lambda day, used: t, posted)
    assert rec["status"] == "posted" and posted == [GOOD] and "15.71" in prompts[0]
    row = json.loads((tmp_path / "p.jsonl").read_text(encoding="utf-8").splitlines()[-1])
    assert row["headline"] == META["title"] and row["from"] == "shorts" and row["kind"] == "daily_news"


def test_note_falls_back_to_news(tmp_path):
    posted, prompts = [], []
    _run(tmp_path, lambda p: prompts.append(p) or "短", lambda day, used: {"title": "x", "axis": META["axis"], "facts": SRC, "url": "", "date": "2026-12-21"}, posted)
    assert posted == [] and any("油價下週漲0.3元" in p for p in prompts)
    prompts.clear()
    _run(tmp_path, lambda p: prompts.append(p) or "短", lambda day, used: None, posted)
    assert prompts and all("油價下週漲0.3元" in p for p in prompts)


def test_failed_days_are_skipped_and_both_branches_are_read(monkeypatch, tmp_path):
    files = {"runs/2026-12-22/meta.json": json.dumps({"title": "壞的", "axis": "a"}), "runs/2026-12-21/meta.json": json.dumps({"title": "好的", "axis": "b"}),
             "runs/history.json": json.dumps([{"date": "2026-12-22", "ok": True}, {"date": "2026-12-22", "ok": False}, {"date": "2026-12-21", "ok": True}])}
    assert stp.latest(DAY, show=files.get)["title"] == "好的"
    calls = []

    class R:
        def __init__(self, code, out=""):
            self.returncode, self.stdout = code, out

    def fake(cmd, **k):
        calls.append(cmd)
        return R(0) if "fetch" in cmd else R(0, files["runs/2026-12-21/meta.json"]) if cmd[-1] == "origin/main:runs/2026-12-21/meta.json" else R(128)
    monkeypatch.setattr(stp.subprocess, "run", fake)
    monkeypatch.setattr(stp, "DEFAULT_REPO", tmp_path)
    assert stp._make_git_show(tmp_path)("runs/2026-12-21/meta.json") and sum("fetch" in c for c in calls) == 1
