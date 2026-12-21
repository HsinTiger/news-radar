from __future__ import annotations

from datetime import date, timedelta
import re
import statistics

MIN_SENT = 50
SETTLE_DAYS = 3
SCHEDULE_START = "2026-12-10"
WINDOW = 7

_READER_KEYS = ("total", "active", "loyal", "week")
_LAST8_SUM_METRICS = ("comments", "likes", "restacks", "subscribes", "unsubscribes")
_TITLE_DIGIT_RE = re.compile(r"[0-9\uff10-\uff19]")
_CJK_RE = re.compile(r"[\u4e00-\u9fff]")
# 別人長文的比較規則（2026-12-21 試跑 12-20 的資料後定的）：
# - 長文的讚要兩天才累積得差不多：當天發的 14 篇 rel 中位數是 0、隔天 0.58、兩天後回到 0.7～1.1，
#   所以最後 2 天發的不算，也不拿來算作者平常的讚數。
# - 窗口拉長成 14 天，補回扣掉的樣本。
# - 平常不到 5 個讚的作者不列：2 個讚就算「比平常好一倍」，是雜訊。
# - 只看標題有中文的文章（同一位作者也會發英文版）。
POST_SETTLE_DAYS = 2
POST_WINDOW_DAYS = 14
MIN_AUTHOR_LIKES = 5
_DOW_NAMES = {
    1: "dow_mon",
    2: "dow_tue",
    3: "dow_wed",
    4: "dow_thu",
    5: "dow_fri",
    6: "dow_sat",
    7: "dow_sun",
}
_WEEKDAY_ZH = {
    1: "週一",
    2: "週二",
    3: "週三",
    4: "週四",
    5: "週五",
    6: "週六",
    7: "週日",
}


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

    # 8b. market_posts
    raw_market_posts = _items(raw, "market_posts")
    norm_market_posts: list[dict] = []
    mp_author_likes: dict[str, list[int | float]] = {}
    for mp in raw_market_posts:
        if not isinstance(mp, dict) or not _CJK_RE.search(_text(mp, "title")):
            continue
        mp_date_str = _text(mp, "date")
        mp_date = _parse_date(mp_date_str)
        mp_author = _text(mp, "author")
        mp_likes = _num(mp, "likes", 0)
        raw_hour = mp.get("hour")
        mp_hour = (
            raw_hour
            if isinstance(raw_hour, int) and not isinstance(raw_hour, bool) and 0 <= raw_hour <= 23
            else None
        )
        raw_chars = mp.get("chars")
        if isinstance(raw_chars, int) and not isinstance(raw_chars, bool):
            mp_chars: int | None = raw_chars
        elif isinstance(raw_chars, float) and not isinstance(raw_chars, bool):
            mp_chars = int(raw_chars)
        else:
            mp_chars = None
        rec = {
            "id": _num(mp, "id", 0) if mp.get("id") is None else mp["id"],
            "author": mp_author,
            "handle": _text(mp, "handle"),
            "url": _text(mp, "url"),
            "date": mp_date_str,
            "_date": mp_date,
            "hour": mp_hour,
            "weekday": mp_date.isoweekday() if mp_date is not None else None,
            "title": _text(mp, "title"),
            "subtitle": _text(mp, "subtitle"),
            "likes": mp_likes,
            "comments": _num(mp, "comments", 0),
            "restacks": _num(mp, "restacks", 0),
            "chars": mp_chars,
            "opening": _text(mp, "opening")[:160],
        }
        norm_market_posts.append(rec)

    mp_settle_end = today_date - timedelta(days=POST_SETTLE_DAYS)
    mp_win_start = mp_settle_end - timedelta(days=POST_WINDOW_DAYS - 1)
    mp_settled = [mp for mp in norm_market_posts if mp["_date"] is not None and mp["_date"] <= mp_settle_end]
    for mp in mp_settled:
        mp_author_likes.setdefault(mp["author"], []).append(mp["likes"])
    mp_author_median = {
        a: statistics.median(vals) for a, vals in mp_author_likes.items()
    }

    recent_market_posts: list[dict] = []
    for mp in mp_settled:
        base = mp_author_median[mp["author"]]
        if mp["_date"] >= mp_win_start and base >= MIN_AUTHOR_LIKES:
            recent_market_posts.append({**mp, "_rel": mp["likes"] / base})

    facts["market.posts_14d"] = len(recent_market_posts)
    facts["market.post_authors_14d"] = len({mp["author"] for mp in recent_market_posts})

    recent_mp_sorted = sorted(
        recent_market_posts, key=lambda mp: (-mp["_rel"], -mp["likes"], mp["id"])
    )[:10]
    market_posts_top: list[dict] = []
    for mp in recent_mp_sorted:
        rel_r = round(mp["_rel"], 2)
        row = {
            "id": mp["id"],
            "author": mp["author"],
            "handle": mp["handle"],
            "url": mp["url"],
            "date": mp["date"],
            "weekday": mp["weekday"],
            "hour": mp["hour"],
            "likes": mp["likes"],
            "comments": mp["comments"],
            "restacks": mp["restacks"],
            "rel": rel_r,
            "chars": mp["chars"],
            "title": mp["title"],
            "subtitle": mp["subtitle"],
            "opening": mp["opening"],
        }
        market_posts_top.append(row)
        mpid = row["id"]
        facts[f"market.post.{mpid}.likes"] = row["likes"]
        facts[f"market.post.{mpid}.comments"] = row["comments"]
        facts[f"market.post.{mpid}.restacks"] = row["restacks"]
        facts[f"market.post.{mpid}.rel"] = rel_r
        if row["chars"] is not None:
            facts[f"market.post.{mpid}.chars"] = row["chars"]

    mp_groups: dict[str, list[float]] = {
        "title_question": [],
        "title_no_question": [],
        "title_number": [],
        "title_no_number": [],
        "title_colon": [],
        "title_no_colon": [],
        "title_short": [],
        "title_long": [],
        "chars_under2000": [],
        "chars_2000_4000": [],
        "chars_over4000": [],
        "dow_mon": [],
        "dow_tue": [],
        "dow_wed": [],
        "dow_thu": [],
        "dow_fri": [],
        "dow_sat": [],
        "dow_sun": [],
        "time_morning": [],
        "time_afternoon": [],
        "time_evening": [],
    }
    for mp in recent_market_posts:
        r_val = mp["_rel"]
        title = mp["title"]
        if "？" in title or "?" in title:
            mp_groups["title_question"].append(r_val)
        else:
            mp_groups["title_no_question"].append(r_val)

        if _TITLE_DIGIT_RE.search(title):
            mp_groups["title_number"].append(r_val)
        else:
            mp_groups["title_no_number"].append(r_val)

        if "：" in title or ":" in title:
            mp_groups["title_colon"].append(r_val)
        else:
            mp_groups["title_no_colon"].append(r_val)

        if len(title.strip()) <= 15:
            mp_groups["title_short"].append(r_val)
        else:
            mp_groups["title_long"].append(r_val)

        chars = mp["chars"]
        if chars is not None:
            if chars < 2000:
                mp_groups["chars_under2000"].append(r_val)
            elif chars <= 4000:
                mp_groups["chars_2000_4000"].append(r_val)
            else:
                mp_groups["chars_over4000"].append(r_val)

        wd = mp["weekday"]
        if wd in _DOW_NAMES:
            mp_groups[_DOW_NAMES[wd]].append(r_val)

        hr = mp["hour"]
        if hr is not None:
            if hr < 12:
                mp_groups["time_morning"].append(r_val)
            elif hr < 18:
                mp_groups["time_afternoon"].append(r_val)
            else:
                mp_groups["time_evening"].append(r_val)

    for gname, rels in mp_groups.items():
        if rels:
            facts[f"market.post_rel_median.{gname}"] = round(
                statistics.median(rels), 2
            )
            facts[f"market.post_n.{gname}"] = len(rels)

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

    # 10. urls (notes_ours + all market_notes + all market_posts, http-prefixed, deduped & sorted)
    url_set: set[str] = set()
    for n in norm_notes_ours:
        if n["url"].startswith("http"):
            url_set.add(n["url"])
    for m in norm_market:
        if m["url"].startswith("http"):
            url_set.add(m["url"])
    for mp in norm_market_posts:
        if mp["url"].startswith("http"):
            url_set.add(mp["url"])
    urls = sorted(url_set)

    return {
        "today": today_str,
        "facts": facts,
        "posts_table": posts_table,
        "notes_ours_table": notes_ours_table,
        "market_top": market_top,
        "market_posts_top": market_posts_top,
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
    market_posts_top = snap.get("market_posts_top") or []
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

    lines.extend(["", "## 市場上表現突出的長文"])
    if market_posts_top:
        span = ""
        t = _parse_date(str(today))
        if t is not None:
            end = t - timedelta(days=POST_SETTLE_DAYS)
            span = f"{(end - timedelta(days=POST_WINDOW_DAYS - 1)).isoformat()}～{end.isoformat()} 發的"
        lines.append(
            f"（{span}中文公開長文；最後 {POST_SETTLE_DAYS} 天發的讚還在累積，不算；"
            f"平常一篇不到 {MIN_AUTHOR_LIKES} 個讚的作者不列）"
        )
        lines.append(
            "| id | author | date | weekday | hour | likes | comments | restacks | rel | chars | title | subtitle | opening | url |"
        )
        lines.append(
            "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |"
        )
        for r in market_posts_top:
            vals = (
                r.get("id"),
                r.get("author"),
                r.get("date"),
                _WEEKDAY_ZH.get(r.get("weekday")),
                r.get("hour"),
                r.get("likes"),
                r.get("comments"),
                r.get("restacks"),
                r.get("rel"),
                r.get("chars"),
                r.get("title"),
                r.get("subtitle"),
                r.get("opening"),
                r.get("url"),
            )
            lines.append("| " + " | ".join(_md_cell(v) for v in vals) + " |")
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
