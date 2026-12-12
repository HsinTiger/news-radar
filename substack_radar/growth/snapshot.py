from __future__ import annotations

from datetime import date, timedelta
import statistics

MIN_SENT = 50
SETTLE_DAYS = 3
SCHEDULE_START = "2026-12-10"
WINDOW = 7

_READER_KEYS = ("total", "active", "loyal", "week")
_LAST8_SUM_METRICS = ("comments", "likes", "restacks", "subscribes", "unsubscribes")


def _num(d: dict, key: str, default: int | float = 0) -> int | float:
    val = d.get(key)
    if val is None or isinstance(val, bool):
        return default
    return val


def _text(d: dict, key: str) -> str:
    val = d.get(key)
    return "" if val is None else str(val)


def _items(d: dict, key: str) -> list:
    val = d.get(key)
    return list(val) if isinstance(val, list) else []


def _parse_date(s: str) -> date | None:
    if not s:
        return None
    try:
        return date.fromisoformat(s)
    except ValueError:
        return None


def _is_plain_number(val: object) -> bool:
    return isinstance(val, (int, float)) and not isinstance(val, bool)


def build(raw: dict) -> dict:
    raw = raw or {}
    today_str = _text(raw, "today")
    today_date = date.fromisoformat(today_str)
    settle_cutoff = today_date - timedelta(days=SETTLE_DAYS)
    win28_start = today_date - timedelta(days=27)
    win7_start = today_date - timedelta(days=6)

    facts: dict[str, int | float] = {}

    # 1. readers
    readers = raw.get("readers")
    if isinstance(readers, dict):
        for k in _READER_KEYS:
            if k in readers and _is_plain_number(readers[k]):
                facts[f"readers.{k}"] = readers[k]
        loyal_goal_raw = raw.get("loyal_goal")
        loyal_goal = (
            loyal_goal_raw if _is_plain_number(loyal_goal_raw) else 100
        )
        facts["readers.loyal_goal"] = loyal_goal
        if "readers.loyal" in facts:
            facts["readers.loyal_gap"] = max(0, loyal_goal - facts["readers.loyal"])

    # Normalize posts
    raw_posts = _items(raw, "posts")
    norm_posts: list[dict] = []
    for p in raw_posts:
        if not isinstance(p, dict):
            continue
        p_date_str = _text(p, "date")
        p_date = _parse_date(p_date_str)
        sent = _num(p, "sent", 0)
        mailed = sent >= MIN_SENT
        settled = p_date is not None and p_date <= settle_cutoff
        norm_posts.append(
            {
                "id": _num(p, "id", 0) if p.get("id") is None else p["id"],
                "date": p_date_str,
                "_date": p_date,
                "column": _text(p, "column"),
                "title": _text(p, "title"),
                "sent": sent,
                "opened": _num(p, "opened", 0),
                "likes": _num(p, "likes", 0),
                "comments": _num(p, "comments", 0),
                "restacks": _num(p, "restacks", 0),
                "subscribes": _num(p, "subscribes", 0),
                "unsubscribes": _num(p, "unsubscribes", 0),
                "mailed": mailed,
                "settled": settled,
                "res": None,
            }
        )

    # S: mailed and settled posts sorted by (date, id) ascending
    settled_mailed = [p for p in norm_posts if p["mailed"] and p["settled"]]
    settled_mailed.sort(key=lambda p: (p["date"], p["id"]))

    # Detrended residuals for S
    n_s = len(settled_mailed)
    for i, post in enumerate(settled_mailed):
        lo = max(0, i - WINDOW)
        hi = min(n_s, i + WINDOW + 1)
        neighbors = [settled_mailed[j]["opened"] for j in range(lo, hi) if j != i]
        if neighbors:
            exp = statistics.median(neighbors)
            if exp > 0:
                post["res"] = round(post["opened"] / exp - 1, 3)

    # 2. 28-day mailed posts
    mailed_28d = [
        p
        for p in norm_posts
        if p["mailed"]
        and p["_date"] is not None
        and win28_start <= p["_date"] <= today_date
    ]
    facts["posts.mailed_28d"] = len(mailed_28d)

    # 3. last8 / prev8
    last8 = settled_mailed[-8:]
    prev8 = settled_mailed[-16:-8]
    med_last8 = statistics.median([p["opened"] for p in last8]) if last8 else None
    med_prev8 = statistics.median([p["opened"] for p in prev8]) if prev8 else None

    if med_last8 is not None:
        facts["posts.opened_median_last8"] = round(med_last8, 1)
    if med_prev8 is not None:
        facts["posts.opened_median_prev8"] = round(med_prev8, 1)
    if med_last8 is not None and med_prev8 is not None and med_prev8 > 0:
        facts["posts.opened_change_pct"] = round(
            (med_last8 / med_prev8 - 1) * 100, 1
        )
    if last8:
        for m in _LAST8_SUM_METRICS:
            facts[f"posts.{m}_total_last8"] = sum(p[m] for p in last8)

    # 4. posts_table (all posts sorted by (date, id) descending, top 16)
    posts_desc = sorted(
        norm_posts, key=lambda p: (p["date"], p["id"]), reverse=True
    )[:16]
    posts_table: list[dict] = []
    for p in posts_desc:
        row = {
            "id": p["id"],
            "date": p["date"],
            "column": p["column"],
            "title": p["title"],
            "sent": p["sent"],
            "opened": p["opened"],
            "likes": p["likes"],
            "comments": p["comments"],
            "restacks": p["restacks"],
            "subscribes": p["subscribes"],
            "mailed": p["mailed"],
            "settled": p["settled"],
            "res": p["res"],
        }
        posts_table.append(row)
        pid = row["id"]
        facts[f"post.{pid}.opened"] = row["opened"]
        facts[f"post.{pid}.likes"] = row["likes"]
        facts[f"post.{pid}.comments"] = row["comments"]
        facts[f"post.{pid}.restacks"] = row["restacks"]
        facts[f"post.{pid}.subscribes"] = row["subscribes"]
        if row["res"] is not None:
            facts[f"post.{pid}.res"] = row["res"]

    # 5. Column stats in 28d mailed posts
    by_col: dict[str, list[int | float]] = {}
    for p in mailed_28d:
        col = p["column"]
        if col:
            by_col.setdefault(col, []).append(p["opened"])
    for col, vals in by_col.items():
        facts[f"column.{col}.n_28d"] = len(vals)
        facts[f"column.{col}.opened_mean_28d"] = round(sum(vals) / len(vals), 1)

    # 6. growth
    growth = raw.get("growth")
    if isinstance(growth, dict):
        for period in ("7d", "28d"):
            bucket = growth.get(period)
            if isinstance(bucket, dict):
                total = 0
                for src, cnt in bucket.items():
                    v = int(cnt) if _is_plain_number(cnt) else 0
                    facts[f"growth.{src}.{period}"] = v
                    total += v
                facts[f"growth.total.{period}"] = total

    # 7. notes_ours
    raw_notes_ours = _items(raw, "notes_ours")
    norm_notes_ours: list[dict] = []
    for n in raw_notes_ours:
        if not isinstance(n, dict):
            continue
        n_date_str = _text(n, "date")
        n_date = _parse_date(n_date_str)
        norm_notes_ours.append(
            {
                "id": _num(n, "id", 0) if n.get("id") is None else n["id"],
                "date": n_date_str,
                "_date": n_date,
                "url": _text(n, "url"),
                "chars": _num(n, "chars", 0),
                "paras": _num(n, "paras", 0),
                "likes": _num(n, "likes", 0),
                "replies": _num(n, "replies", 0),
                "restacks": _num(n, "restacks", 0),
            }
        )

    notes_7d = [
        n
        for n in norm_notes_ours
        if n["_date"] is not None and win7_start <= n["_date"] <= today_date
    ]
    facts["notes_ours.n_7d"] = len(notes_7d)

    notes_28d = [
        n
        for n in norm_notes_ours
        if n["_date"] is not None and win28_start <= n["_date"] <= today_date
    ]
    if notes_28d:
        facts["notes_ours.likes_median_28d"] = round(
            statistics.median([n["likes"] for n in notes_28d]), 1
        )

    notes_ours_desc = sorted(
        norm_notes_ours, key=lambda n: (n["date"], n["id"]), reverse=True
    )[:10]
    notes_ours_table: list[dict] = []
    for n in notes_ours_desc:
        row = {
            "id": n["id"],
            "date": n["date"],
            "url": n["url"],
            "chars": n["chars"],
            "paras": n["paras"],
            "likes": n["likes"],
            "replies": n["replies"],
            "restacks": n["restacks"],
        }
        notes_ours_table.append(row)
        nid = row["id"]
        facts[f"note.{nid}.likes"] = row["likes"]
        facts[f"note.{nid}.replies"] = row["replies"]
        facts[f"note.{nid}.restacks"] = row["restacks"]

    # 8. market_notes
    raw_market = _items(raw, "market_notes")
    norm_market: list[dict] = []
    author_likes: dict[str, list[int | float]] = {}
    for m in raw_market:
        if not isinstance(m, dict):
            continue
        m_date_str = _text(m, "date")
        m_date = _parse_date(m_date_str)
        author = _text(m, "author")
        likes = _num(m, "likes", 0)
        attachments = _items(m, "attachments")
        body = _text(m, "body")
        rec = {
            "id": _num(m, "id", 0) if m.get("id") is None else m["id"],
            "author": author,
            "handle": _text(m, "handle"),
            "url": _text(m, "url"),
            "date": m_date_str,
            "_date": m_date,
            "likes": likes,
            "replies": _num(m, "replies", 0),
            "chars": _num(m, "chars", 0),
            "paras": _num(m, "paras", 0),
            "has_attachment": bool(attachments),
            "preview": body[:160],
        }
        norm_market.append(rec)
        author_likes.setdefault(author, []).append(likes)

    author_median = {
        a: statistics.median(vals) for a, vals in author_likes.items()
    }

    recent_market: list[dict] = []
    for m in norm_market:
        if m["_date"] is not None and win7_start <= m["_date"] <= today_date:
            denom = max(author_median[m["author"]], 1)
            m_rel = m["likes"] / denom
            recent_market.append({**m, "_rel": m_rel})

    facts["market.notes_7d"] = len(recent_market)
    facts["market.authors_7d"] = len({m["author"] for m in recent_market})

    recent_sorted = sorted(
        recent_market, key=lambda m: (-m["_rel"], -m["likes"], m["id"])
    )[:10]
    market_top: list[dict] = []
    for m in recent_sorted:
        rel_r = round(m["_rel"], 2)
        row = {
            "id": m["id"],
            "author": m["author"],
            "handle": m["handle"],
            "url": m["url"],
            "date": m["date"],
            "likes": m["likes"],
            "replies": m["replies"],
            "rel": rel_r,
            "chars": m["chars"],
            "paras": m["paras"],
            "has_attachment": m["has_attachment"],
            "preview": m["preview"],
        }
        market_top.append(row)
        mid = row["id"]
        facts[f"market.note.{mid}.likes"] = row["likes"]
        facts[f"market.note.{mid}.rel"] = rel_r

    groups = {
        "text_only": [m["_rel"] for m in recent_market if not m["has_attachment"]],
        "with_attachment": [m["_rel"] for m in recent_market if m["has_attachment"]],
        "paras_3plus": [m["_rel"] for m in recent_market if m["paras"] >= 3],
        "paras_under3": [m["_rel"] for m in recent_market if m["paras"] < 3],
        "chars_121_250": [
            m["_rel"] for m in recent_market if 121 <= m["chars"] <= 250
        ],
        "chars_other": [
            m["_rel"] for m in recent_market if not (121 <= m["chars"] <= 250)
        ],
    }
    for gname, rels in groups.items():
        if rels:
            facts[f"market.rel_median.{gname}"] = round(
                statistics.median(rels), 2
            )

    # 9. schedule
    sched_start = date.fromisoformat(SCHEDULE_START)
    sched_end = today_date - timedelta(days=1)
    planned: list[str] = []
    cur = sched_start
    while cur <= sched_end:
        if cur.weekday() in (0, 3):  # Monday, Thursday
            planned.append(cur.isoformat())
        cur += timedelta(days=1)

    mailed_dates = {p["date"] for p in norm_posts if p["mailed"] and p["date"]}
    schedule_missed = [d for d in planned if d not in mailed_dates]
    mailed_planned_count = len(planned) - len(schedule_missed)
    facts["schedule.planned"] = len(planned)
    facts["schedule.mailed"] = mailed_planned_count
    facts["schedule.missed"] = len(schedule_missed)

    # 10. urls (notes_ours + all market_notes, http-prefixed, deduped & sorted)
    url_set: set[str] = set()
    for n in norm_notes_ours:
        if n["url"].startswith("http"):
            url_set.add(n["url"])
    for m in norm_market:
        if m["url"].startswith("http"):
            url_set.add(m["url"])
    urls = sorted(url_set)

    return {
        "today": today_str,
        "facts": facts,
        "posts_table": posts_table,
        "notes_ours_table": notes_ours_table,
        "market_top": market_top,
        "schedule_missed": schedule_missed,
        "urls": urls,
    }


def _md_cell(val: object) -> str:
    if val is None:
        return "-"
    return str(val).replace("|", "\\|").replace("\n", " ")


def to_markdown(snap: dict) -> str:
    today = snap.get("today", "")
    facts = snap.get("facts") or {}
    posts_table = snap.get("posts_table") or []
    market_top = snap.get("market_top") or []
    notes_ours_table = snap.get("notes_ours_table") or []
    schedule_missed = snap.get("schedule_missed") or []

    lines: list[str] = [f"# 經營快照 {today}", "", "## 數字表"]
    for k, v in facts.items():
        lines.append(f"- {k} = {v}")

    lines.extend(["", "## 最近的文章"])
    if posts_table:
        lines.append(
            "| id | date | column | title | sent | opened | likes | comments | restacks | subscribes | mailed | settled | res |"
        )
        lines.append(
            "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |"
        )
        for r in posts_table:
            lines.append(
                "| "
                + " | ".join(
                    _md_cell(r.get(col))
                    for col in (
                        "id",
                        "date",
                        "column",
                        "title",
                        "sent",
                        "opened",
                        "likes",
                        "comments",
                        "restacks",
                        "subscribes",
                        "mailed",
                        "settled",
                        "res",
                    )
                )
                + " |"
            )
    else:
        lines.append("（無）")

    lines.extend(["", "## 市場上表現突出的 Notes"])
    if market_top:
        lines.append(
            "| id | author | date | likes | replies | rel | chars | paras | has_attachment | url | preview |"
        )
        lines.append(
            "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |"
        )
        for r in market_top:
            lines.append(
                "| "
                + " | ".join(
                    _md_cell(r.get(col))
                    for col in (
                        "id",
                        "author",
                        "date",
                        "likes",
                        "replies",
                        "rel",
                        "chars",
                        "paras",
                        "has_attachment",
                        "url",
                        "preview",
                    )
                )
                + " |"
            )
    else:
        lines.append("（無）")

    lines.extend(["", "## 我們的 Notes"])
    if notes_ours_table:
        lines.append("| id | date | chars | paras | likes | replies | restacks | url |")
        lines.append("| --- | --- | --- | --- | --- | --- | --- | --- |")
        for r in notes_ours_table:
            lines.append(
                "| "
                + " | ".join(
                    _md_cell(r.get(col))
                    for col in (
                        "id",
                        "date",
                        "chars",
                        "paras",
                        "likes",
                        "replies",
                        "restacks",
                        "url",
                    )
                )
                + " |"
            )
    else:
        lines.append("（無）")

    if schedule_missed:
        lines.extend(["", "## 沒寄的排程日"])
        for d in schedule_missed:
            lines.append(f"- {d}")

    return "\n".join(lines) + "\n"
