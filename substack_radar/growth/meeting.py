"""每週經營會議（2026-12-11 主編要一套數據導向、會自我迭代的經營系統，並請經營鬼才與市場調研行銷鬼才加入團隊）。

每週日 19:00（launchd）跑 run：
  1. collect：抓後台與公開動態的原始數字（只存 data/private/growth/，repo 是公開的）。
  2. snapshot：整理成數字表；結算到期的實驗，結果寫進經驗庫（lessons.md）。
  3. 兩位鬼才（agy 上兩個不同的模型）各交一份 JSON 提案；稽核程式逐條檢查數字、連結、紅線，
     沒過就帶著問題重寫，最多 3 次；還是沒過就整份不採用，不拿沒驗過的數字給主編看。
  4. 寫成 brief（一句話診斷＋最多 3 個提案），寄一封【每週經營會議】給主編。
20:00 Claude 在對話裡問主編要做哪個 → decide：做的開成實驗（同一類一次只跑一個，其他排隊），
到期自動結算 → 經驗庫 → 下週兩位鬼才的提示會帶著「什麼有效、什麼沒效」。這就是自我迭代。
主編 12-11 選「先提案，4 週後再放權」：系統不自己改任何東西，主編按「做」才由 Claude 動手。

用法：
  python -m substack_radar.growth.meeting run [--date YYYY-MM-DD] [--no-market] [--no-mail]
  python -m substack_radar.growth.meeting show [--date YYYY-MM-DD]
  python -m substack_radar.growth.meeting decide --date YYYY-MM-DD --accept O1 [--reject M1,M2] [--note 文字]
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from substack_radar.growth import audit, experiments, snapshot  # noqa: E402

TW = timezone(timedelta(hours=8))
CONFIG = REPO / "substack_radar" / "config" / "growth"
GROWTH = REPO / "data" / "private" / "growth"
TRIES = 3
AGY_TIMEOUT_S = 600
MAX_OPTIONS = 3
PREFER = {"ops": "Gemini Neon (High)", "market": "Gemini Carbon (High)"}   # 兩位用不同模型，看法才不會一樣
ROLE_ZH = {"ops": "經營鬼才", "market": "市場鬼才"}
METRIC_ZH = {"opened": "開信人數", "comments": "留言", "likes": "按讚", "restacks": "轉貼", "subscribes": "新訂閱",
             "note_likes": "Note 讚數", "note_replies": "Note 回覆", "note_restacks": "Note 轉貼",
             "loyal": "固定在讀人數", "week": "近 7 天開信人數", "total": "訂閱總數"}
UNIT = {"posts": "封", "notes": "則", "growth": "週"}

# 主編已經定案的兩個改動，帳本是空的時候補登記，好讓系統量它們的效果（2026-12-11）。
SEED = [
    {"title": "結尾邀讀者回信或留言", "family": "posts", "metric": "comments",
     "rule": {"type": "count_at_least", "count": 2}, "length": 3, "owner": "system",
     "start": "2026-12-14", "status": "running", "proposal_id": "主編 2026-12-11 選定", "implemented": True},
    {"title": "改傍晚 5 點寄信", "family": "posts", "metric": "opened",
     "rule": {"type": "vs_baseline", "min_lift_pct": 10}, "length": 4, "owner": "system",
     "start": "2026-12-24", "status": "queued", "proposal_id": "主編 2026-12-10 選定", "implemented": True},
]


# ---------- 檔案 ----------

def _dir(day: date) -> Path:
    return GROWTH / day.isoformat()


def _exp_path() -> Path:
    return GROWTH / "experiments.json"


def _lessons_path() -> Path:
    return GROWTH / "lessons.md"


def _decisions_path() -> Path:
    return GROWTH / "decisions.json"


def _load(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:                                  # noqa: BLE001
        return default


def _write(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


# ---------- 兩位鬼才 ----------

def _agy_chat(prompt: str, prefer: str) -> tuple[str, str]:
    """先用指定的模型；agy 不能用就照寫手鏈往下，全掛才走閘道開源模型。回（輸出, 模型）。
    週會不走 Gemini 網頁版：兩位鬼才要兩個不同模型，網頁版只有 Neon 一種（2026-12-21）。"""
    from src import gemini_web

    with gemini_web.off():
        return _agy_chat_impl(prompt, prefer)


def _agy_chat_impl(prompt: str, prefer: str) -> tuple[str, str]:
    from src.llm_brain import _agy_model_chain
    from substack_radar.quality_loop import (_run_agy_once, agy_family_dead, agy_is_dead, note_agy_failure,
                                             run_fallback_text)

    for model in [prefer] + [m for m in _agy_model_chain() if m != prefer]:
        if agy_family_dead(model):
            continue
        try:
            return _run_agy_once(prompt, model, AGY_TIMEOUT_S), model
        except Exception as exc:                       # noqa: BLE001
            note_agy_failure(exc, model)
            print(f"[Growth] ⚠️ {model} 不可用：{str(exc)[:100]}", flush=True)
        if agy_is_dead():
            break
    return run_fallback_text(prompt, AGY_TIMEOUT_S)


def parse_json(text: str):
    """從模型輸出撈出第一個 JSON 物件（容忍 ``` 圍欄和前後廢話）。撈不到回 None。"""
    t = text or ""
    i, j = t.find("{"), t.rfind("}")
    if i < 0 or j <= i:
        return None
    try:
        obj = json.loads(t[i:j + 1])
    except Exception:                                  # noqa: BLE001
        return None
    return obj if isinstance(obj, dict) else None


def build_prompt(role: str, snap_md: str, context_md: str) -> str:
    read = lambda name: (CONFIG / name).read_text(encoding="utf-8")   # noqa: E731
    persona = read(f"{role}_genius.md").replace("{channel}", read("channel.md")).replace("{rules}", read("rules.md"))
    return f"{persona}\n\n---\n\n{context_md}\n\n---\n\n{snap_md}\n"


def ask(role: str, prompt: str, snap: dict, *, chat, history: list, today: date, tries: int = TRIES) -> dict:
    """寫 → 稽核 → 帶著問題重寫（RSI 的內圈）。沒過的報告整份不採用。"""
    feedback, report, issues, model, attempts = "", None, ["[格式] 沒有輸出"], "", []
    for k in range(1, tries + 1):
        try:
            text, model = chat(prompt + (f"\n\n---\n\n{feedback}" if feedback else ""), PREFER[role])
        except Exception as exc:                       # noqa: BLE001
            issues = [f"[模型] {str(exc)[:120]}"]
            attempts.append({"try": k, "issues": issues})
            break
        report = parse_json(text)
        issues = (audit.check(report, snap, role=role, history=history, today=today.isoformat())
                  if report is not None else ["[格式] 沒有輸出可以解析的 JSON 物件"])
        attempts.append({"try": k, "model": model, "issues": issues})
        print(f"[Growth] {ROLE_ZH[role]} 第 {k} 次（{model}）：{'過了' if not issues else '；'.join(issues[:4])}",
              flush=True)
        if not issues:
            break
        feedback = audit.feedback(issues)
        if report is not None:
            feedback += "\n\n你上一版的 JSON：\n" + json.dumps(report, ensure_ascii=False)
    return {"role": role, "ok": not issues, "report": report if not issues else None, "last": report,
            "issues": issues, "model": model, "attempts": attempts}


# ---------- 實驗 ----------

def seed(rows: list, raw: dict) -> bool:
    if rows:
        return False
    for s in SEED:
        row = {"id": experiments.next_id(rows), **s, "baseline": None}
        if row["status"] == "running":
            row["baseline"] = experiments.make_baseline(row["family"], row["metric"], raw, start=row["start"])
        rows.append(row)
    return True


def tick(rows: list, raw: dict, today: date) -> list[str]:
    """結算到期的實驗、把排隊的接上。回傳這次結算出來的經驗（一行一個）。"""
    iso, lines = today.isoformat(), []
    for row in experiments.running(rows):
        res = experiments.settle(row, raw, today=iso)
        row["progress"] = res["detail"]
        if res["status"] != "running":
            experiments.close(row, res, today=iso)
            lines.append(experiments.lesson_line(row, res))
    busy = {r["family"] for r in experiments.running(rows)}
    for row in rows:
        if row.get("status") != "queued" or row["family"] in busy:
            continue
        if row.get("start") and row["start"] > iso:          # 排程定好日子的（例 12/24 傍晚寄），到了才開始
            continue
        row["start"] = row.get("start") or iso
        row["status"] = "running"
        row["baseline"] = experiments.make_baseline(row["family"], row["metric"], raw, start=row["start"])
        row["progress"] = experiments.settle(row, raw, today=iso)["detail"]
        busy.add(row["family"])
    return lines


def _exp_line(row: dict) -> str:
    st = row.get("status")
    head = f"{row['id']}〈{row['title']}〉"
    if st == "running":
        return f"{head}進行中（從 {row['start']} 起）：{row.get('progress', '')}"
    if st == "queued":
        return f"{head}排隊中" + (f"，{row['start']} 開始" if row.get("start") else "，前一個同類實驗結束就開始")
    return f"{head}{experiments.VERDICT_ZH.get(st, st)}（{row.get('closed', '')}）"


def context_md(rows: list, lessons: str, history: list, today: date) -> str:
    busy = sorted({r["family"] for r in experiments.running(rows)})
    live = [r for r in rows if r.get("status") in ("running", "queued")]
    cutoff = (today - timedelta(days=28)).isoformat()
    rejected = [h for h in history if h.get("decision") == "rejected" and h.get("date", "") >= cutoff]
    out = ["# 實驗與經驗", "## 進行中／排隊的實驗"]
    out += [f"- {_exp_line(r)}（family={r['family']}，metric={r['metric']}）" for r in live] or ["- 沒有"]
    out.append(f"→ 進行中的 family：{'、'.join(busy) if busy else '沒有'}（這幾類不要再提新實驗）")
    out += ["", "## 經驗庫（過去實驗的結果，提案要參考）", lessons.strip() or "- 還沒有結果"]
    out += ["", "## 最近 4 週主編沒選的提案（不要換個說法再提）"]
    out += [f"- {h['date']}〈{h['title']}〉" for h in rejected] or ["- 沒有"]
    return "\n".join(out)


# ---------- brief ----------

def rule_text(p: dict) -> str:
    r, n = p.get("rule") or {}, p.get("length")
    unit, name = UNIT.get(p.get("family"), ""), METRIC_ZH.get(p.get("metric"), p.get("metric"))
    if r.get("type") == "vs_baseline":
        return f"接下來 {n} {unit}的{name}平均，比實驗前多 {r.get('min_lift_pct', 0):g}% 以上"
    if r.get("type") == "count_at_least":
        return f"接下來 {n} {unit}裡，至少 {r.get('count')} {unit}有{name}"
    if r.get("type") == "point_increase":
        return f"{n} 週後{name}多 {r.get('min_increase', 0):g} 位以上"
    return ""


def north_star(f: dict) -> str:
    parts = []
    if "readers.loyal" in f:
        parts.append(f"固定在讀 {f['readers.loyal']:g}／{f.get('readers.loyal_goal', 100):g}")
    if "readers.week" in f:
        parts.append(f"近 7 天有開信 {f['readers.week']:g} 人")
    if "posts.opened_median_last8" in f:
        s = f"每封開信中位數 {f['posts.opened_median_last8']:g} 人"
        if "posts.opened_change_pct" in f:
            s += f"（比再前 8 封 {f['posts.opened_change_pct']:+g}%）"
        parts.append(s)
    if "growth.total.28d" in f:
        parts.append(f"近 28 天新訂閱 {f['growth.total.28d']:g}")
    if f.get("schedule.missed"):
        parts.append(f"排程漏發 {f['schedule.missed']:g} 天")
    return "｜".join(parts)


def pick_options(ops: dict, market: dict, busy: set) -> list[dict]:
    o = (ops.get("report") or {}).get("proposals") or [] if ops.get("ok") else []
    m = (market.get("report") or {}).get("proposals") or [] if market.get("ok") else []
    order = []
    for i in range(2):
        order += [("ops", o[i])] if i < len(o) else []
        order += [("market", m[i])] if i < len(m) else []
    # 同一類一次只能跑一個實驗，給主編看兩個同類的只是浪費他的注意力：每類只留第一個，另一位也提了就註明
    picked, by_family = [], {}
    for role, p in order:
        if p["family"] in by_family:
            if by_family[p["family"]]["from"] != ROLE_ZH[role]:
                by_family[p["family"]]["also"] = ROLE_ZH[role]
            continue
        if len(picked) >= MAX_OPTIONS:
            continue
        opt = {"key": p["id"], "from": ROLE_ZH[role], "title": p["title"], "why": p["why"], "change": p["change"],
               "owner": p["owner"], "minutes": p.get("hsin_minutes_per_week", 0), "family": p["family"],
               "rule_text": rule_text(p), "queued": p["family"] in busy, "also": None, "proposal": p}
        by_family[p["family"]] = opt
        picked.append(opt)
    return picked


def build_brief(day: date, snap: dict, ops: dict, market: dict, rows: list, settled: list[str]) -> dict:
    busy = {r["family"] for r in experiments.running(rows)}
    options = pick_options(ops, market, busy)
    diagnosis = (ops.get("report") or {}).get("diagnosis") if ops.get("ok") else None
    insights = (market.get("report") or {}).get("insights") or [] if market.get("ok") else []
    md = [f"# 每週經營會議 {day.isoformat()}", "",
          f"**一句話**：{diagnosis or '（經營鬼才這週的報告沒過稽核，不採用）'}", "", north_star(snap["facts"]), "",
          "## 實驗"]
    md += [f"- {_exp_line(r)}" for r in rows if r.get("status") in ("running", "queued")] or ["- 沒有進行中的實驗"]
    md += [f"- 這週結算：{line[2:]}" for line in settled]
    if insights:
        md += ["", "## 市場鬼才看到的"]
        for ins in insights:
            ex = "、".join(ins.get("examples") or [])
            md.append(f"- {ins['finding']}" + (f"（例：{ex}）" if ex else ""))
    md += ["", f"## 這週請你決定（{len(options)} 個）" if options else "## 這週沒有新提案"]
    for n, o in enumerate(options, 1):
        who = "系統（你不用花時間）" if o["owner"] == "system" else f"你，每週約 {o['minutes']} 分鐘"
        md += [f"{n}. 〈{o['title']}〉（{o['from']}）", f"   - 改法：{o['change']}", f"   - 為什麼：{o['why']}",
               f"   - 誰做：{who}", f"   - 怎樣算有效：{o['rule_text']}"]
        if o.get("also"):
            md.append(f"   - {o['also']}也提了同一類的改法（同一類一次只跑一個實驗）")
        if o["queued"]:
            md.append("   - 同一類的實驗還在跑，選了會排在它後面")
    failed = [r for r in (ops, market) if r.get("role") and not r.get("ok") and not r.get("skipped")]
    if failed:
        md += ["", "## 沒過稽核、這週不採用"]
        md += [f"- {ROLE_ZH[r['role']]}：{'；'.join(r.get('issues', [])[:3])}" for r in failed]
    return {"date": day.isoformat(), "diagnosis": diagnosis, "north_star": north_star(snap["facts"]),
            "insights": insights, "options": options, "settled": settled,
            "experiments": [_exp_line(r) for r in rows if r.get("status") in ("running", "queued")],
            "failed": [r["role"] for r in failed], "decisions": None, "markdown": "\n".join(md) + "\n"}


def _mail(brief: dict) -> None:
    from src.notify import _dispatch
    subject = "【每週經營會議】" + (brief.get("diagnosis") or "這週的數字和提案")[:40]
    _dispatch(subject=subject, body_html=None, body_plain=brief["markdown"])


# ---------- 主流程 ----------

def run(day: date | None = None, *, chat=None, collect_fn=None, mail: bool = True, market: bool = True,
        reuse_raw: bool = False) -> dict:
    day = day or datetime.now(TW).date()
    out = _dir(day)
    raw = _load(out / "raw.json", None) if reuse_raw else None      # 重跑提案時沿用當天抓好的數字
    if raw is None:
        if collect_fn is None:
            from substack_radar.growth.collect import collect as collect_fn
        raw = collect_fn(day, market=market)
        _write(out / "raw.json", raw)

    snap = snapshot.build(raw)
    for k, v in (raw.get("extra_facts") or {}).items():
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            snap["facts"][k] = v
    rows = experiments.load(_exp_path())
    seed(rows, raw)
    settled = tick(rows, raw, day)
    experiments.save(_exp_path(), rows)
    if settled:
        lp = _lessons_path()
        head = "" if lp.exists() else "# 經營實驗經驗庫（每週經營會議自動結算）\n\n"
        with lp.open("a", encoding="utf-8") as fh:
            fh.write(head + "\n".join(settled) + "\n")
    snap_md = snapshot.to_markdown(snap)
    _write(out / "snapshot.json", snap)
    (out / "snapshot.md").write_text(snap_md, encoding="utf-8")

    history = _load(_decisions_path(), [])
    lessons = _lessons_path().read_text(encoding="utf-8") if _lessons_path().exists() else ""
    ctx = context_md(rows, lessons, history, day)
    chat = chat or _agy_chat
    ops = ask("ops", build_prompt("ops", snap_md, ctx), snap, chat=chat, history=history, today=day)
    mk = (ask("market", build_prompt("market", snap_md, ctx), snap, chat=chat, history=history, today=day)
          if market else {"role": "market", "ok": False, "skipped": True, "report": None, "issues": []})
    _write(out / "ops.json", ops)
    _write(out / "market.json", mk)

    brief = build_brief(day, snap, ops, mk, rows, settled)
    _write(out / "brief.json", brief)
    (out / "brief.md").write_text(brief["markdown"], encoding="utf-8")
    if mail:
        try:
            _mail(brief)
        except Exception as exc:                       # noqa: BLE001
            print(f"[Growth] ⚠️ 寄信失敗：{exc}", flush=True)
    return brief


def decide(day: date, accept: list[str], reject: list[str] = (), note: str = "") -> dict:
    """主編選了哪些：做的開成實驗（同一類在跑就排隊），沒選的記下來，四週內不准換個說法再提。"""
    out = _dir(day)
    brief = _load(out / "brief.json", None)
    if not brief:
        raise SystemExit(f"找不到 {day} 的 brief")
    raw = _load(out / "raw.json", {})
    rows = experiments.load(_exp_path())
    hist = _load(_decisions_path(), [])
    options = {o["key"]: o for o in brief.get("options") or []}
    for role in ("ops", "market"):                     # 同類被併掉、沒上 brief 的提案，稽核過了一樣可以選
        rep = _load(out / f"{role}.json", {})
        for p in (rep.get("report") or {}).get("proposals") or [] if rep.get("ok") else []:
            options.setdefault(p["id"], {"key": p["id"], "title": p["title"], "proposal": p})
    unknown = [k for k in list(accept) + list(reject) if k not in options]
    if unknown:
        raise SystemExit(f"brief 裡沒有這些提案：{unknown}")
    start = (day + timedelta(days=1)).isoformat()
    for k in accept:
        p = options[k]["proposal"]
        if p["family"] in {r["family"] for r in experiments.running(rows)}:
            row = {"id": experiments.next_id(rows), "proposal_id": p["id"], "title": p["title"], "family": p["family"],
                   "metric": p["metric"], "rule": p["rule"], "length": p["length"], "owner": p["owner"],
                   "start": None, "status": "queued", "baseline": None}
            rows.append(row)
        else:
            row = experiments.open_experiment(rows, p, start=start, data=raw)
        row.update(change=p["change"], decided=day.isoformat(), implemented=p["owner"] != "system")
        hist.append({"date": day.isoformat(), "id": k, "title": p["title"], "decision": "accepted", "exp": row["id"]})
    for k in reject:
        hist.append({"date": day.isoformat(), "id": k, "title": options[k]["title"], "decision": "rejected"})
    brief["decisions"] = {"accepted": list(accept), "rejected": list(reject), "note": note,
                          "at": datetime.now(TW).isoformat(timespec="seconds")}
    experiments.save(_exp_path(), rows)
    _write(_decisions_path(), hist)
    _write(out / "brief.json", brief)
    return brief


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--date")
    r.add_argument("--no-market", action="store_true")
    r.add_argument("--no-mail", action="store_true")
    r.add_argument("--reuse-raw", action="store_true", help="沿用當天已抓好的 raw.json，只重跑提案")
    s = sub.add_parser("show")
    s.add_argument("--date")
    d = sub.add_parser("decide")
    d.add_argument("--date", required=True)
    d.add_argument("--accept", default="")
    d.add_argument("--reject", default="")
    d.add_argument("--note", default="")
    a = ap.parse_args(argv)
    day = date.fromisoformat(a.date) if getattr(a, "date", None) else datetime.now(TW).date()
    if a.cmd == "run":
        brief = run(day, mail=not a.no_mail, market=not a.no_market, reuse_raw=a.reuse_raw)
        print(brief["markdown"])
    elif a.cmd == "show":
        b = _load(_dir(day) / "brief.json", None)
        print(b["markdown"] if b else f"{day} 還沒有 brief")
    else:
        split = lambda s: [x.strip() for x in s.split(",") if x.strip()]   # noqa: E731
        b = decide(day, split(a.accept), split(a.reject), a.note)
        print(json.dumps(b["decisions"], ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
