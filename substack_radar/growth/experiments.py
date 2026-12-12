from __future__ import annotations

from datetime import date, timedelta
import json
import math
import os
from pathlib import Path
import re
import statistics
import tempfile

VERDICT_ZH = {
    "kept": "有效，留下",
    "reverted": "變差，改回",
    "inconclusive": "看不出來",
    "met": "達標",
    "not_met": "沒達標",
}
NOTE_FIELD = {
    "note_likes": "likes",
    "note_replies": "replies",
    "note_restacks": "restacks",
}
MIN_SENT = 50
POST_SETTLE_DAYS = 3
NOTE_SETTLE_DAYS = 2
BASELINE_N = 8

_EXP_ID_RE = re.compile(r"^E(\d+)$")


def _num(d: dict, key: str, default: int | float = 0) -> int | float:
    val = d.get(key)
    if val is None or isinstance(val, bool):
        return default
    return val


def _parse_date(s: object) -> date | None:
    if not isinstance(s, str) or not s:
        return None
    try:
        return date.fromisoformat(s)
    except ValueError:
        return None


def load(path: str | Path) -> list[dict]:
    p = Path(path)
    if not p.exists():
        return []
    with p.open("r", encoding="utf-8") as f:
        return json.load(f)


def save(path: str | Path, rows: list[dict]) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp_path: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=p.parent,
            prefix=".tmp_",
            suffix=".json",
            delete=False,
        ) as f:
            tmp_path = f.name
            json.dump(rows, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, p)
        tmp_path = None
    finally:
        if tmp_path is not None and os.path.exists(tmp_path):
            os.unlink(tmp_path)


def next_id(rows: list[dict]) -> str:
    max_n = 0
    for r in rows:
        if not isinstance(r, dict):
            continue
        rid = r.get("id")
        if isinstance(rid, str):
            m = _EXP_ID_RE.match(rid)
            if m:
                max_n = max(max_n, int(m.group(1)))
    return f"E{max_n + 1}"


def running(rows: list[dict], family: str | None = None) -> list[dict]:
    return [
        r
        for r in rows
        if isinstance(r, dict)
        and r.get("status") == "running"
        and (family is None or r.get("family") == family)
    ]


def _series_baseline(values: list[int | float]) -> dict:
    if values:
        med = statistics.median(values)
        mad = statistics.median([abs(x - med) for x in values])
    else:
        med = None
        mad = None
    return {"values": values, "n": len(values), "median": med, "mad": mad}


def make_baseline(family: str, metric: str, data: dict, *, start: str) -> dict:
    data = data or {}
    start_date = date.fromisoformat(start)

    if family == "posts":
        posts = data.get("posts") or []
        eligible = []
        for p in posts:
            if not isinstance(p, dict):
                continue
            p_date = _parse_date(p.get("date"))
            if p_date is None or p_date >= start_date:
                continue
            if _num(p, "sent", 0) < MIN_SENT:
                continue
            eligible.append(p)
        eligible.sort(
            key=lambda p: (p["date"], 0 if p.get("id") is None else p["id"])
        )
        recent = eligible[-BASELINE_N:]
        values = [_num(p, metric, 0) for p in recent]
        return _series_baseline(values)

    if family == "notes":
        field = NOTE_FIELD.get(metric, metric)
        notes = data.get("notes_ours") or []
        eligible = []
        for n in notes:
            if not isinstance(n, dict):
                continue
            n_date = _parse_date(n.get("date"))
            if n_date is None or n_date >= start_date:
                continue
            eligible.append(n)
        eligible.sort(
            key=lambda n: (n["date"], 0 if n.get("id") is None else n["id"])
        )
        recent = eligible[-BASELINE_N:]
        values = [_num(n, field, 0) for n in recent]
        return _series_baseline(values)

    if family == "growth":
        readers = data.get("readers")
        val = readers.get(metric) if isinstance(readers, dict) else None
        return {"value": val}

    return {}


def open_experiment(
    rows: list[dict], proposal: dict, *, start: str, data: dict
) -> dict:
    family = proposal["family"]
    if running(rows, family=family):
        raise ValueError("同一類只能同時跑一個實驗")
    metric = proposal["metric"]
    rule = proposal["rule"]
    row = {
        "id": next_id(rows),
        "proposal_id": proposal.get("id"),
        "title": proposal.get("title", ""),
        "family": family,
        "metric": metric,
        "rule": dict(rule) if isinstance(rule, dict) else rule,
        "length": proposal["length"],
        "owner": proposal.get("owner", ""),
        "start": start,
        "status": "running",
        "baseline": make_baseline(family, metric, data, start=start),
    }
    rows.append(row)
    return row


def settle(row: dict, data: dict, *, today: str) -> dict:
    data = data or {}
    today_date = date.fromisoformat(today)
    start_date = date.fromisoformat(row["start"])
    family = row["family"]
    metric = row["metric"]
    rule = row["rule"]
    rule_type = rule["type"]
    length = row["length"]
    base_info = row.get("baseline") or {}

    if family == "growth":
        weeks = (today_date - start_date).days // 7
        if weeks < length:
            return {
                "status": "running",
                "n": weeks,
                "value": None,
                "baseline": None,
                "lift_pct": None,
                "detail": f"已過 {weeks}/{length} 週",
            }
        base_val = base_info.get("value")
        readers = data.get("readers")
        cur_val = readers.get(metric) if isinstance(readers, dict) else None
        if base_val is None or cur_val is None:
            return {
                "status": "inconclusive",
                "n": weeks,
                "value": cur_val,
                "baseline": base_val,
                "lift_pct": None,
                "detail": "沒有基準或目前數據，無法判定",
            }
        inc = cur_val - base_val
        min_inc = rule["min_increase"]
        status = "met" if inc >= min_inc else "not_met"
        return {
            "status": status,
            "n": weeks,
            "value": cur_val,
            "baseline": base_val,
            "lift_pct": None,
            "detail": f"目前 {cur_val}，基準 {base_val}（變化 {inc:+g}，門檻 +{min_inc:g}）",
        }

    # posts or notes
    if family == "posts":
        cutoff = today_date - timedelta(days=POST_SETTLE_DAYS)
        posts = data.get("posts") or []
        eligible = []
        for p in posts:
            if not isinstance(p, dict):
                continue
            p_date = _parse_date(p.get("date"))
            if p_date is None or not (start_date <= p_date <= cutoff):
                continue
            if _num(p, "sent", 0) < MIN_SENT:
                continue
            eligible.append(p)
        eligible.sort(
            key=lambda p: (p["date"], 0 if p.get("id") is None else p["id"])
        )
        chosen = eligible[:length]
        vals = [_num(p, metric, 0) for p in chosen]
    else:
        cutoff = today_date - timedelta(days=NOTE_SETTLE_DAYS)
        field = NOTE_FIELD.get(metric, metric)
        notes = data.get("notes_ours") or []
        eligible = []
        for n in notes:
            if not isinstance(n, dict):
                continue
            n_date = _parse_date(n.get("date"))
            if n_date is None or not (start_date <= n_date <= cutoff):
                continue
            eligible.append(n)
        eligible.sort(
            key=lambda n: (n["date"], 0 if n.get("id") is None else n["id"])
        )
        chosen = eligible[:length]
        vals = [_num(n, field, 0) for n in chosen]

    n = len(vals)
    if n < length:
        return {
            "status": "running",
            "n": n,
            "value": None,
            "baseline": None,
            "lift_pct": None,
            "detail": f"已累積 {n}/{length}",
        }

    if rule_type == "vs_baseline":
        base_n = base_info.get("n") or 0
        base_med = base_info.get("median")
        mean_v = sum(vals) / length
        if base_n < 4 or base_med is None:
            return {
                "status": "inconclusive",
                "n": n,
                "value": round(mean_v, 1),
                "baseline": None if base_med is None else round(base_med, 1),
                "lift_pct": None,
                "detail": f"基準不足（僅 {base_n} 筆）",
            }
        base_mad = base_info.get("mad") or 0
        noise = 1.4826 * base_mad / math.sqrt(length)
        need = max(2 * noise, base_med * rule["min_lift_pct"] / 100)
        diff = mean_v - base_med
        if diff > 0 and diff >= need:
            status = "kept"
        elif diff < 0 and -diff >= need:
            status = "reverted"
        else:
            status = "inconclusive"
        value = round(mean_v, 1)
        baseline = round(base_med, 1)
        lift_pct = round((mean_v / base_med - 1) * 100, 1) if base_med > 0 else None
        if lift_pct is not None:
            detail = f"{n} 筆平均 {value}，實驗前中位數 {baseline:g}（{lift_pct:+.1f}%）"
        else:
            detail = f"{n} 筆平均 {value}，實驗前中位數 {baseline:g}"
        return {
            "status": status,
            "n": n,
            "value": value,
            "baseline": baseline,
            "lift_pct": lift_pct,
            "detail": detail,
        }

    if rule_type == "count_at_least":
        k = sum(1 for v in vals if v > 0)
        target = rule["count"]
        status = "met" if k >= target else "not_met"
        base_vals = base_info.get("values")
        base_k = sum(1 for v in base_vals if v > 0) if base_vals else None
        return {
            "status": status,
            "n": n,
            "value": k,
            "baseline": base_k,
            "lift_pct": None,
            "detail": f"{n} 筆中有 {k} 筆大於 0（門檻 {target} 筆）",
        }

    return {
        "status": "inconclusive",
        "n": n,
        "value": None,
        "baseline": None,
        "lift_pct": None,
        "detail": f"未知規則：{rule_type}",
    }


def close(row: dict, result: dict, *, today: str) -> None:
    status = result.get("status")
    if status != "running":
        row["status"] = status
        row["result"] = result
        row["closed"] = today


def lesson_line(row: dict, result: dict) -> str:
    status = result.get("status")
    if status == "running" or status not in VERDICT_ZH:
        raise ValueError(f"實驗尚未結算：{status}")
    return (
        f"- {row['start']} {row['id']}〈{row['title']}〉{row['metric']} → "
        f"{VERDICT_ZH[status]}：{result['detail']}"
    )
