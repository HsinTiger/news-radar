"""從短影音流水線的 origin/pipeline-daily 分支讀取最近三天內查證好的題目與數字（WO-14）。

只讀 `git fetch` 與 `git show`，絕不 checkout 或改動 `~/short-video-channel-plan`。
"""
from __future__ import annotations

import json
import re
import subprocess
from datetime import date, timedelta
from pathlib import Path

DEFAULT_REPO = Path.home() / "short-video-channel-plan"
BRANCHES = ("origin/pipeline-daily", "origin/main")   # 分支合併後 runs/ 會搬到 main，兩邊都讀才不會不聲不響斷掉
MAX_FACTS_CHARS = 3000

_SECTION_HEAD_RE = re.compile(r"(?m)^##\s+放進影片的數字與出處\s*$")
_NEXT_H2_RE = re.compile(r"(?m)^##\s+")
_URL_RE = re.compile(r"https?://[^\s<>\"'\]\)，。、；！？）】]+")


def _extract_facts(md_text: str) -> str:
    if not md_text:
        return ""
    norm = md_text.replace("\r\n", "\n").replace("\r", "\n")
    m = _SECTION_HEAD_RE.search(norm)
    if m:
        rest = norm[m.start():]
        nxt = _NEXT_H2_RE.search(rest, m.end() - m.start())
        section = rest[: nxt.start()] if nxt else rest
        return section.strip()[:MAX_FACTS_CHARS]
    return norm.strip()[:MAX_FACTS_CHARS]


def _extract_first_url(text: str) -> str:
    m = _URL_RE.search(text or "")
    return m.group(0).rstrip(".,;") if m else ""


def _failed_days(raw: str | None) -> set[str]:
    """流水線自己記的成敗：那天最後一筆 ok 是 false 的（查證或製作沒過），題目不拿來用。"""
    try:
        rows = json.loads(raw or "[]")
        last = {str(r.get("date")): r.get("ok") for r in rows if isinstance(r, dict)}
    except (json.JSONDecodeError, TypeError, ValueError):
        return set()
    return {d for d, ok in last.items() if ok is False}


def _make_git_show(repo: Path = DEFAULT_REPO):
    fetched = False

    def _show(path: str) -> str | None:
        nonlocal fetched
        if not repo.exists():
            return None
        if not fetched:
            fetched = True
            try:
                subprocess.run(["git", "-C", str(repo), "fetch", "-q", "origin"],
                               capture_output=True, text=True, timeout=60, check=False)
            except Exception:
                pass
        for ref in BRANCHES:
            try:
                proc = subprocess.run(["git", "-C", str(repo), "show", f"{ref}:{path}"],
                                      capture_output=True, text=True, timeout=15, check=False)
            except Exception:
                continue
            if proc.returncode == 0:
                return proc.stdout
        return None

    return _show


def latest(day: date, *, used_titles=frozenset(), show=None) -> dict | None:
    """依序查看 day、day-1、day-2 的短影音查證題目，回傳第一個可用且未用過的。"""
    if isinstance(day, str):
        day = date.fromisoformat(day[:10])
    used = set(used_titles or ())
    reader = show if show is not None else _make_git_show()

    failed = _failed_days(reader("runs/history.json"))
    for offset in (0, 1, 2):
        iso = (day - timedelta(days=offset)).isoformat()
        if iso in failed:
            continue
        meta_raw = reader(f"runs/{iso}/meta.json")
        if not meta_raw:
            continue
        try:
            meta = json.loads(meta_raw)
        except (json.JSONDecodeError, TypeError, ValueError):
            continue
        if not isinstance(meta, dict):
            continue

        axis = str(meta.get("axis") or "").strip()
        title = meta.get("title")
        if not axis or not isinstance(title, str) or not title.strip() or title in used:
            continue

        src_raw = reader(f"runs/{iso}/sources_internal.md") or ""
        facts = _extract_facts(src_raw)
        url = _extract_first_url(facts)
        return {
            "title": title,
            "axis": axis,
            "facts": facts,
            "url": url,
            "date": iso,
        }

    return None
