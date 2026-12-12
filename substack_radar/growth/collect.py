"""每週經營會議的資料蒐集：從 Substack 後台和公開動態抓原始數字，交給 snapshot.build 整理。

- 後台：每篇文章的寄信成效、訂閱者活躍度（只加總人數，不保留也不印任何個資）、新訂閱與流量來源。
- 公開動態：我們自己貼的 Notes（讚、回覆、轉貼）、notes_watchlist 裡中文作者最近的 Notes。
- 抓不到的部分留空、印警告，不讓整個會議掛掉。結果只存 data/private/（news_radar 的 repo 是公開的）。
"""
from __future__ import annotations

import json
import os
import random
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

PRIVATE = REPO / "data" / "private"
WATCHLIST = PRIVATE / "notes_watchlist.json"
OUR_UID = 294611729                      # 「主力爸爸我錯了」的 Substack 個人頁
TW = timezone(timedelta(hours=8))
UA = {"User-Agent": "Mozilla/5.0"}
POST_DAYS = 120                          # 文章只帶近 120 天，夠算基準和趨勢
KANA = re.compile(r"[぀-ヿ]")


def _warn(msg: str) -> None:
    print(f"[Growth] ⚠️ {msg}", flush=True)


def _get_json(url: str, tries: int = 4) -> dict:
    for i in range(tries):
        try:
            return json.load(urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=25))
        except urllib.error.HTTPError as exc:
            if exc.code == 429:                      # Substack 429 很淺，退一下再試
                time.sleep(10 * (i + 1) + random.random() * 4)
                continue
            raise
        except Exception:                            # noqa: BLE001
            time.sleep(2 * (i + 1))
    raise RuntimeError(f"抓不到 {url[:80]}")


def _tw_date(iso: str) -> str:
    return datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone(TW).date().isoformat()


def note_row(c: dict) -> dict:
    """一則 Note 的公開數字。段落＝非空白行數；字數不算換行。"""
    body = c.get("body") or ""
    return {"id": c.get("id"), "date": _tw_date(c["date"]),
            "chars": len(body.replace("\n", "")), "paras": len([p for p in body.split("\n") if p.strip()]),
            "likes": c.get("reaction_count") or 0, "replies": c.get("children_count") or 0,
            "restacks": c.get("restacks") or 0,
            "attachments": [a.get("type") for a in (c.get("attachments") or []) if isinstance(a, dict)],
            "body": body}


def _is_reply(c: dict) -> bool:
    return bool(c.get("ancestor_path") or c.get("parent_comment_id"))


def our_notes(since: date, *, today: date | None = None, max_pages: int = 6, get=_get_json,
              pause: float = 1.2) -> tuple[list[dict], int]:
    """我們貼的 Notes（不含回覆別人的）＋近 7 天回覆別人的則數。翻到比 since 舊就停。"""
    rows: dict[int, dict] = {}
    replies_7d, cursor = 0, None
    week_ago = ((today or date.today()) - timedelta(days=6)).isoformat()
    for _ in range(max_pages):
        url = f"https://substack.com/api/v1/reader/feed/profile/{OUR_UID}"
        if cursor:
            url += "?cursor=" + urllib.parse.quote(cursor)
        d = get(url)
        dates = []
        for it in d.get("items") or []:
            c = it.get("comment")
            if not c or c.get("user_id") != OUR_UID or not c.get("date"):
                continue
            day = _tw_date(c["date"])
            dates.append(day)
            if _is_reply(c):
                replies_7d += 1 if day >= week_ago else 0
                continue
            r = note_row(c)
            r["url"] = f"https://substack.com/note/c-{c['id']}"
            r.pop("body", None)
            rows[r["id"]] = r
        cursor = d.get("nextCursor")
        if not cursor or (dates and min(dates) < since.isoformat()):
            break
        time.sleep(pause)
    return sorted(rows.values(), key=lambda r: (r["date"], r["id"])), replies_7d


def market_notes(watchlist: Path = WATCHLIST, *, get=_get_json, pause: float = 1.4) -> list[dict]:
    """watchlist 每位作者個人動態的第一頁：只收作者自己發的 Note（不含回覆、不含日文）。"""
    try:
        w = json.loads(watchlist.read_text(encoding="utf-8"))
    except Exception as exc:                          # noqa: BLE001
        _warn(f"讀不到作者名單：{exc}")
        return []
    authors = w.get("authors", []) if isinstance(w, dict) else w
    rows: dict[int, dict] = {}
    for a in authors:
        uid = a.get("uid")
        try:
            d = get(f"https://substack.com/api/v1/reader/feed/profile/{uid}")
        except Exception as exc:                      # noqa: BLE001
            _warn(f"{a.get('name')} 的動態抓不到：{str(exc)[:60]}")
            continue
        for it in d.get("items") or []:
            c = it.get("comment")
            if not c or c.get("user_id") != uid or _is_reply(c) or not c.get("date"):
                continue
            if len(KANA.findall(c.get("body") or "")) >= 5:
                continue
            r = note_row(c)
            handle = c.get("handle") or a.get("sub") or ""
            r.update(author=a.get("name") or handle, handle=handle,
                     url=f"https://substack.com/@{handle}/note/c-{c['id']}", body=r["body"][:400])
            rows[r["id"]] = r
        time.sleep(pause)
    return list(rows.values())


def _api():
    from dotenv import load_dotenv
    from substack import Api
    load_dotenv(REPO / ".env", override=True)
    base = os.environ["SUBSTACK_PUBLICATION_URL"].rstrip("/")
    return Api(cookies_string=os.environ["SUBSTACK_COOKIES_STRING"], publication_url=base), base


def posts(api, base: str, today: date) -> list[dict]:
    from scripts.substack_stats_report import column_of, fetch_posts, local_meta
    meta, rows = local_meta(), []
    since = (today - timedelta(days=POST_DAYS)).isoformat()
    for p in fetch_posts(api, base):
        day = _tw_date(p["post_date"])
        if day < since:
            continue
        s = p.get("stats") or {}
        src = meta.get(str(p.get("id"))) or {}
        rows.append({"id": p.get("id"), "date": day, "title": p.get("title") or "",
                     "column": column_of(src.get("_title") or p.get("title") or ""),
                     "sent": s.get("sent") or 0, "opened": s.get("opened") or 0, "likes": s.get("likes") or 0,
                     "comments": p.get("comment_count") or 0, "restacks": s.get("restacks") or 0,
                     "subscribes": s.get("subscribes") or 0, "unsubscribes": s.get("unsubscribes") or 0})
    return rows


def growth(api, base: str, today: date) -> tuple[dict, dict]:
    """（新訂閱, 瀏覽）各分 7 天、28 天，依來源。"""
    subs: dict[str, dict] = {}
    traffic: dict[str, dict] = {}
    for label, days in (("7d", 7), ("28d", 28)):
        frm = (today - timedelta(days=days - 1)).isoformat()
        r = api._session.get(f"{base}/api/v1/publication/stats/growth/sources?from_date={frm}"
                             f"&to_date={today.isoformat()}", timeout=30).json()
        subs[label], traffic[label] = {}, {}
        for s in r.get("sourceMetrics") or []:
            name = s.get("sourceName") or s.get("source") or "其他"
            m = {x.get("name"): x.get("total") or 0 for x in s.get("metrics") or []}
            subs[label][name] = int(m.get("Subscribers") or 0)
            traffic[label][name] = int(m.get("Traffic") or 0)
    return subs, traffic


def collect(today: date | None = None, *, market: bool = True) -> dict:
    """抓這一週的原始數字。每一塊各自 try，抓不到就留空。"""
    from scripts.substack_stats_report import LOYAL_GOAL, reader_core

    today = today or datetime.now(TW).date()
    raw: dict = {"today": today.isoformat(), "posts": [], "readers": None, "loyal_goal": LOYAL_GOAL,
                 "notes_ours": [], "market_notes": [], "extra_facts": {}}
    try:
        api, base = _api()
    except Exception as exc:                          # noqa: BLE001
        _warn(f"登不進 Substack 後台：{exc}")
        api = base = None
    if api:
        try:
            raw["posts"] = posts(api, base, today)
        except Exception as exc:                      # noqa: BLE001
            _warn(f"文章成效抓不到：{str(exc)[:100]}")
        emailed = sum(1 for p in raw["posts"] if (p.get("sent") or 0) >= 50
                      and p["date"] >= (today - timedelta(days=29)).isoformat())
        raw["readers"] = reader_core(api, base, emailed)
        try:
            raw["growth"], traffic = growth(api, base, today)
            for label, by_src in traffic.items():
                for src, n in by_src.items():
                    raw["extra_facts"][f"traffic.{src}.{label}"] = n
                raw["extra_facts"][f"traffic.total.{label}"] = sum(by_src.values())
        except Exception as exc:                      # noqa: BLE001
            _warn(f"成長來源抓不到：{str(exc)[:100]}")
    try:
        raw["notes_ours"], replies_7d = our_notes(today - timedelta(days=35), today=today)
        raw["extra_facts"]["notes_ours.replies_sent_7d"] = replies_7d
    except Exception as exc:                          # noqa: BLE001
        _warn(f"我們的 Notes 抓不到：{str(exc)[:100]}")
    if market:
        raw["market_notes"] = market_notes()
    return raw
