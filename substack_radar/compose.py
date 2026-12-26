"""
News Radar · Substack Compose CLI
=================================

Daily / Weekly 寫稿 driver。排程預設每天中午兩篇 Podcast Weekly 延伸文，
週日一篇 Weekly 公司分析；morning/evening 仍保留給手動取材與相容舊入口。

每次跑出 1 篇草稿 + 封面圖 + 精簡 metadata report，
同時寫到 **兩個位置**讓 Hsin 從家裡／公司都看得到：

    Path A (本地 repo)：~/news_radar/data/substack_drafts/<date>/<mode>_<slug>/
    Path B (OneDrive)：~/Library/CloudStorage/OneDrive-RealtekSemiconductorCorp/
                       文件/antigravity_workspace/substack/autogen/<date>/<mode>_<slug>/

每個資料夾長這樣：

    Article_Substack.md   # 貼到 Substack 的純淨版（標題＋副標＋本文）
    Article_Full.md       # 完整 review 版（profile、audit warnings、原料來源）
    cover.png             # 1456×816 Substack hero
    metadata.json         # 機讀格式

可選步驟（環境變數開關，**opt-in 模式**）：
    SUBSTACK_AUTO_DRAFT=1 — 啟用透過 python-substack 自動建立 Substack 草稿。
                           預設關閉（=0 或未設）走純 OneDrive paste 流程。
    SUBSTACK_COOKIES_STRING — 從 Chrome DevTools 抓的 cookie header 字串
                              （登入 Substack 後 → F12 → Network → 任一 request
                                → Headers → Request Headers → Cookie 整段複製）。
                              通常 2-4 週過期，失效時 CLI 會明確報錯，重抓即可。
    SUBSTACK_PUBLICATION_URL — 你的 Substack URL，例如 https://hsin73.substack.com
LLM backend 架構：
    SUBSTACK_COMPOSER_BACKEND=codex_cli,claude_cli
        - 預設依序嘗試；可用逗號清單顯式覆寫
        - 實際成功的 provider/model 會寫入 generated_by，不預先假定是哪一個模型
        - Podcast/公司文先消化主來源，再建立 5–10 源外部證據包
        - 最終寫手的 WebSearch / WebFetch 關閉，只使用上述已驗證材料

    封面由 deterministic cover renderer 產生；writer 不輸出圖片 prompt。
    角色素材不可用時會退回純文字海報，不影響正文草稿。

注意：python-substack 是社群非官方 wrapper，Substack 沒有公開 Write API。
若哪天失效或你想退出，OneDrive autogen/ 的 Article_Substack.md 永遠是手動 paste 後備。

用法：
    python substack_radar/compose.py morning            # 自動依環境變數決定要不要 push draft
    python substack_radar/compose.py morning --no-draft # 只寫檔，不 push draft
    python substack_radar/compose.py evening
    python substack_radar/compose.py morning --news-id <hash>  # 指定特定新聞
    python substack_radar/compose.py evening --topic "為什麼 AI 訓練成本指數下降而商業價值卻指數上升"
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import shutil
import sqlite3
import sys
import time
import unicodedata
from datetime import datetime, date, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple
from urllib.parse import parse_qsl, urlencode, urlparse, urlsplit, urlunsplit
from urllib.request import Request, urlopen

# Make src/ importable when running as a script
_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

# Load .env from repo root so GEMINI_API_KEY / SUBSTACK_* are visible.
# Why this is here (not in src/llm_brain): the rest of the codebase loads
# .env at the run_pipeline.py entry. Our CLI is a separate entry point,
# so we own loading .env here. dotenv is optional — if missing, fall back
# to whatever the shell already exported.
try:
    from dotenv import load_dotenv  # type: ignore

    load_dotenv(_REPO_ROOT / ".env")
except Exception:
    pass

from substack_radar.audience import (  # noqa: E402
    DEFAULT_SUBSTACK_AUDIENCE,
    validate_substack_audience,
)
from substack_radar.composer import (  # noqa: E402
    SubstackDraft,
    assert_reader_ready_markdown,
    audit_substack_draft,
    autofix_cjk_spacing,
    autofix_dashes,
    autofix_fillers,
    autofix_nominalisation,
    autofix_heading_colons,
    autofix_mainland_terms,
    autofix_traditional,
    compose_substack_article,
    plan_editorial_research,
    resolve_editorial_profile,
    strip_generated_footer,
    strip_production_instructions,
    word_range_for,
)
from substack_radar.editorial_research import (  # noqa: E402
    InsufficientResearchError,
    build_research_bundle,
)
from substack_radar.draft_receipts import (  # noqa: E402
    clear_remote_receipt,
    get_remote_receipt,
    store_publication_receipt,
    store_publish_intent,
    store_remote_receipt,
)


# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------

LOCAL_BASE = _REPO_ROOT / "data" / "substack_drafts"

# OneDrive mount on Hsin's Mac. If running on a machine without this path
# (e.g. CI / sandbox), the OneDrive write is skipped with a warning.
ONEDRIVE_BASE = Path(
    "/Users/hsin/Library/CloudStorage/OneDrive-RealtekSemiconductorCorp/"
    "文件/antigravity_workspace/substack/autogen"
)

EVENING_TOPICS_PATH = Path(__file__).resolve().parent / "config" / "substack_evening_topics.yaml"

# 科技/商業題材加重，只影響 Daily source pool 的挑文偏好。
_TECH_TOPICS = {"us_stocks", "tw_stocks", "ai_model", "ai_agent", "ai_application",
                "tech_product_launch", "supply_chain", "earnings"}
_TECH_BOOST = 1.2

# company mode（每週日 09:00 公司營運分析）
COMPANY_NEXT_PATH = _REPO_ROOT / "data" / "substack_drafts" / ".company_next"
AI_SOURCES_PATH = _REPO_ROOT / "substack_radar" / "config" / "substack_ai_sources.yaml"
COMPANY_WATCHLIST_PATH = _REPO_ROOT / "substack_radar" / "config" / "company_watchlist.yaml"
# Tracks news_items already used as a Substack source — SHARED by morning+evening
# so the two daily slots never pick the same item. Legacy .evening_used.json is
# still merged on load for backward-compat.
SUBSTACK_USED_PATH = _REPO_ROOT / "data" / "substack_drafts" / ".substack_used.json"
EVENING_USED_PATH = _REPO_ROOT / "data" / "substack_drafts" / ".evening_used.json"

# NEWS_RADAR_DB 覆寫：讓 Substack「立即」快速通道把 --news-id 指向一份從 canonical Release
# 拉下來的暫存 DB（drain_substack_fast.sh），完全不碰主 DB。預設仍是本機主 DB。
NEWS_DB_PATH = Path(os.environ.get("NEWS_RADAR_DB") or (_REPO_ROOT / "data" / "01_harvest" / "news_radar.db"))


# ---------------------------------------------------------------------------
# Slug helpers — Chinese-safe
# ---------------------------------------------------------------------------

def _slug_from_title(title: str, max_len: int = 40) -> str:
    """Filesystem-safe slug. Strips emoji + control chars, keeps CJK."""
    cleaned = unicodedata.normalize("NFKC", title)
    cleaned = re.sub(r"[\\/:*?\"<>|\n\r\t]", "", cleaned)
    cleaned = re.sub(r"\s+", "_", cleaned).strip("_")
    return cleaned[:max_len] or f"draft_{datetime.now():%H%M%S}"


# ---------------------------------------------------------------------------
# Source selection
# ---------------------------------------------------------------------------

def _db_written_ids() -> set:
    """DB 單一真相（2026-06-20）：news_items.substack_written_at 非 NULL = 已被任何 mode
    寫成 substack 文。欄位不存在（首次）→ 回空 set。"""
    if not NEWS_DB_PATH.exists():
        return set()
    try:
        conn = sqlite3.connect(str(NEWS_DB_PATH))
        try:
            rows = conn.execute(
                "SELECT id FROM news_items WHERE substack_written_at IS NOT NULL"
            ).fetchall()
            return {r[0] for r in rows}
        finally:
            conn.close()
    except Exception:
        return set()  # 欄尚未建立


def _load_used() -> set:
    """Shared 'already used as a Substack source' set，所有 mode 共用 → 不重複撰寫同一來源。
    來源：legacy JSON（.substack_used / .evening_used）+ DB 欄 substack_written_at（單一真相）。"""
    used: set = set()
    for path in (SUBSTACK_USED_PATH, EVENING_USED_PATH):
        if path.exists():
            try:
                used |= set(json.loads(path.read_text(encoding="utf-8")).get("used", []))
            except Exception:
                pass
    used |= _db_written_ids()   # DB 欄併入 → company/podcast/morning/evening 全自動去重
    return used


def _lock_path() -> Path:
    """Path to a simple filesystem lock for _mark_used concurrency."""
    return SUBSTACK_USED_PATH.with_suffix(".used.lock")


def _acquire_lock(lock: Path, timeout_s: int = 30) -> bool:
    """Try to atomically create the lock file. Returns True if acquired."""
    import os, time
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        try:
            fd = os.open(str(lock), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.close(fd)
            return True
        except FileExistsError:
            try:
                pid = int(lock.read_text().strip())
                # Stale lock: process that held it is gone
                os.kill(pid, 0)
            except (OSError, ValueError):
                lock.unlink(missing_ok=True)
                continue  # retry
        time.sleep(0.1)
    return False


def _release_lock(lock: Path) -> None:
    lock.unlink(missing_ok=True)


def _mark_used(news_id: str, limit: int = 300) -> None:
    """Reserve a source in the local selection history.

    This is deliberately not remote-draft evidence.  Selection may happen
    before composition, so writing ``substack_written_at`` here created false
    completion claims when the LLM or Substack API failed later.
    """
    lock = _lock_path()
    if not _acquire_lock(lock):
        print(f"[_mark_used] ⚠️ 無法取得檔案鎖（30s timeout），跳過標記 {news_id}")
        return
    try:
        used = list(_load_used())
        if news_id in used:
            return
        used.append(news_id)
        used = used[-limit:]
        SUBSTACK_USED_PATH.parent.mkdir(parents=True, exist_ok=True)
        SUBSTACK_USED_PATH.write_text(
            json.dumps({"used": used}, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    finally:
        _release_lock(lock)


def _record_substack_evidence(
    news_id: str,
    draft_id: Optional[int | str] = None,
    publication: Optional[Dict[str, str]] = None,
) -> bool:
    """Persist local-written and remote-draft evidence as distinct facts."""
    from datetime import datetime, timezone

    now = datetime.now(timezone.utc).isoformat()
    try:
        conn = sqlite3.connect(str(NEWS_DB_PATH))
        try:
            for column in (
                "substack_written_at TEXT",
                "substack_draft_id TEXT",
                "substack_drafted_at TEXT",
                "substack_post_id TEXT",
                "substack_post_url TEXT",
                "substack_published_at TEXT",
            ):
                try:
                    conn.execute(f"ALTER TABLE news_items ADD COLUMN {column}")
                except sqlite3.OperationalError:
                    pass
            cursor = conn.execute(
                """
                UPDATE news_items
                   SET substack_written_at=COALESCE(substack_written_at,?)
                 WHERE id=?
                """,
                (now, news_id),
            )
            if cursor.rowcount != 1:
                raise LookupError(f"source row not found: {news_id}")
            if draft_id is not None:
                conn.execute(
                    """
                    UPDATE news_items
                       SET substack_draft_id=?,
                           substack_drafted_at=COALESCE(substack_drafted_at,?)
                     WHERE id=?
                    """,
                    (str(draft_id), now, news_id),
                )
            if publication:
                post_id = str(publication.get("post_id") or "").strip()
                public_url = str(publication.get("public_url") or "").strip()
                if not post_id or not public_url.startswith("https://"):
                    raise ValueError("publication evidence requires post id and HTTPS URL")
                conn.execute(
                    """
                    UPDATE news_items
                       SET substack_post_id=?,
                           substack_post_url=?,
                           substack_published_at=COALESCE(substack_published_at,?)
                     WHERE id=?
                    """,
                    (post_id, public_url, now, news_id),
                )
            conn.commit()
            return True
        finally:
            conn.close()
    except Exception as exc:
        print(f"[_record_substack_evidence] ⚠️ DB evidence write failed: {exc}")
        return False


def _existing_substack_evidence(news_id: Optional[str]) -> Dict[str, Optional[str]]:
    if not news_id or not NEWS_DB_PATH.exists():
        return {"draft_id": None, "post_id": None, "public_url": None}
    try:
        conn = sqlite3.connect(str(NEWS_DB_PATH))
        conn.row_factory = sqlite3.Row
        try:
            columns = {row[1] for row in conn.execute("PRAGMA table_info(news_items)")}
            names = {
                "draft_id": "substack_draft_id",
                "post_id": "substack_post_id",
                "public_url": "substack_post_url",
            }
            select = [
                f"{column} AS {alias}" if column in columns else f"NULL AS {alias}"
                for alias, column in names.items()
            ]
            row = conn.execute(
                f"SELECT {','.join(select)} FROM news_items WHERE id=?",
                (news_id,),
            ).fetchone()
            return dict(row) if row else {key: None for key in names}
        finally:
            conn.close()
    except Exception:
        return {"draft_id": None, "post_id": None, "public_url": None}


def _signal_density(text: str) -> float:
    """Zero-token signal: digits / % / $ per 100 chars (capped)."""
    if not text:
        return 0.0
    hits = sum(1 for c in text if c.isdigit() or c in "%$€£¥")
    return min(hits / max(len(text) / 100.0, 1.0), 10.0)


# Feeds whose items are especially valued as Substack source material.
_INSPIRATION_FEEDS = {
    "Good News Network", "Positive News", "Hacker News Front Page",
    "Ars Technica", "The Verge", "MIT Technology Review",
    "SEC Press Releases", "Federal Reserve Press", "Motley Fool",
}


def _score_pool_item(row, now) -> float:
    """Deterministic, zero-token score for ONE news_items row — the single scoring
    rule shared by BOTH morning and evening (2026-05-30). row columns:
    (id, title, clean_markdown, topic_category, source_type, feed_name,
     word_count, published_at)."""
    from datetime import datetime
    _id, _title, body, _topic, stype, feed, wc, pub = row
    score = 0.0
    if stype == "video":            # YouTube transcript
        score += 1.5
    if feed in _INSPIRATION_FEEDS:  # curated inspiration / first-hand feeds
        score += 1.0
    try:                            # freshness decay (~3-day scale)
        pub_dt = datetime.fromisoformat(pub.replace("Z", "+00:00"))
        hours = max((now - pub_dt).total_seconds() / 3600.0, 0.0)
        score += pow(2.718, -hours / 72.0)
    except Exception:
        pass
    score += _signal_density(body or "") * 0.15   # concrete-number density
    wc = wc or len(body or "")
    if 500 <= wc <= 4000:                          # word-count sweet spot
        score += 0.5
    if (_topic or "") in _TECH_TOPICS:             # 美/台科技商業加重（2026-06-20）
        score += _TECH_BOOST
    return score


def _last_used_feed_name(conn) -> Optional[str]:
    """Look up the feed_name of the most recently used news item, to
    enable source-diversity checks in _pick_top_from_pool."""
    used = _load_used()
    if not used:
        return None
    # "most recently used" = last appended = last element in iteration order
    last_id = list(used)[-1]
    try:
        row = conn.execute(
            "SELECT feed_name FROM news_items WHERE id = ?", (last_id,)
        ).fetchone()
        return row[0] if row else None
    except Exception:
        return None


def _pick_top_from_pool(window_days: int, label: str) -> Optional[Tuple[str, str, str, str]]:
    """Score the recent harvested pool deterministically and return the top UNUSED
    item as (id, title, clean_markdown, topic_category), marking it used.

    2026-05-30: this is the SINGLE selection path for both Substack slots. Substack
    selection is now fully decoupled from the news_radar LLM scorer — it no longer
    reads `weighted_score`; every source is scored by `_score_pool_item` (script,
    zero token). morning takes the top unused item; evening (run later, sharing the
    used-set) takes the next.

    2026-06-18 (Hsin feedback): add source-diversity penalty. If the last-used item
    had the same feed_name as a candidate, penalize it by 2.0 so consecutive slots
    (morning → evening) don't both pick Motley Fool S&P ETF comparisons."""
    if not NEWS_DB_PATH.exists():
        print(f"[{label}] ⚠️ News DB not found at {NEWS_DB_PATH}")
        return None
    used = _load_used()
    conn = sqlite3.connect(str(NEWS_DB_PATH))
    try:
        rows = conn.execute(
            f"""
            SELECT id, title, clean_markdown, topic_category, source_type,
                   feed_name, word_count, published_at
            FROM news_items
            WHERE published_at >= datetime('now', '-{int(window_days)} days')
              AND status NOT IN ('dropped', 'filtered')
              AND COALESCE(feed_name,'') NOT IN ('user_submission','user_substack')
              AND clean_markdown IS NOT NULL AND LENGTH(clean_markdown) > 300
            ORDER BY published_at DESC
            LIMIT 300
            """
        ).fetchall()
        last_feed = _last_used_feed_name(conn)
    except Exception as exc:
        print(f"[{label}] ⚠️ query failed: {exc}")
        return None
    finally:
        conn.close()

    from datetime import datetime, timezone
    now = datetime.now(timezone.utc)
    if last_feed:
        print(f"[{label}] last-used feed = {last_feed!r}  (penalising -2.0 if same)")

    best, best_score = None, -1.0
    for r in rows:
        if r[0] in used:
            continue
        s = _score_pool_item(r, now)
        # Source-diversity penalty: if the last-used item was from the same feed,
        # subtract 2.0 so the next slot naturally picks something different.
        if last_feed and r[5] == last_feed:
            s -= 2.0
        if s > best_score:
            best_score, best = s, r
    if best is None:
        return None
    nid, title, body, topic, *_ = best
    _mark_used(nid)
    print(f"[{label}] ✅ id={nid[:10]} score={best_score:.2f} feed={best[5] if len(best) > 5 else '?'} title={title[:48]!r}")
    return (nid, title, body or "", topic or "other")


def _is_user_submission(news_id: str) -> bool:
    """這筆素材是不是主編從投稿頁送進來的（tags 帶 user_submission_substack）。"""
    try:
        conn = sqlite3.connect(str(NEWS_DB_PATH))
        try:
            row = conn.execute("SELECT COALESCE(tags,'') FROM news_items WHERE id=?", (news_id,)).fetchone()
        finally:
            conn.close()
        return bool(row) and "user_submission_substack" in row[0]
    except Exception:
        return False


def pick_morning_news(news_id: Optional[str] = None) -> Optional[Tuple[str, str, str, str]]:
    """Type-A morning source. 2026-05-30: now uses the SAME deterministic scorer as
    evening (`_pick_top_from_pool`) — no more dependency on the news_radar LLM
    `weighted_score`. Window = **3 days** (早報偏時效新聞). `--news-id` still pins a
    specific row (no used-marking)."""
    if news_id:
        if not NEWS_DB_PATH.exists():
            print(f"[ERROR] News DB not found at {NEWS_DB_PATH}")
            return None
        conn = sqlite3.connect(str(NEWS_DB_PATH))
        try:
            row = conn.execute(
                "SELECT id, title, clean_markdown, topic_category "
                "FROM news_items WHERE id = ?",
                (news_id,),
            ).fetchone()
            return tuple(row) if row else None  # type: ignore[return-value]
        finally:
            conn.close()
    return _pick_top_from_pool(window_days=3, label="MorningPick")


def pick_evening_inspiration() -> Optional[Tuple[str, str, str, str]]:
    """Type-B evening source. Same deterministic scorer as morning, but a wider
    window = **7 days** (晚報不綁時效、可挖更深的選題). The shared used-set means it
    won't repeat morning's pick (morning runs first)."""
    return _pick_top_from_pool(window_days=7, label="EveningPick")


def flush_stale_podcast_candidates(window_days: int = 7) -> int:
    """Quarantine and remove stale Podcast-only candidates from active state.

    Historical Substack evidence and sources referenced by social drafts remain
    in ``news_items``. Only unused, unreferenced rows outside the active window
    move into a recoverable JSON payload table in the same canonical database.
    """
    if not NEWS_DB_PATH.exists():
        return 0
    conn = sqlite3.connect(str(NEWS_DB_PATH))
    conn.row_factory = sqlite3.Row
    try:
        news_columns = {
            row[1] for row in conn.execute("PRAGMA table_info(news_items)")
        }
        evidence_columns = (
            "substack_written_at",
            "substack_draft_id",
            "substack_drafted_at",
            "substack_post_id",
            "substack_post_url",
            "substack_published_at",
        )
        conditions = [
            "feed_name = 'YouTube Podcast'",
            "published_at < datetime('now', ?)",
        ]
        conditions.extend(
            f"{column} IS NULL"
            for column in evidence_columns
            if column in news_columns
        )
        tables = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }
        if "drafts" in tables:
            draft_columns = {
                row[1] for row in conn.execute("PRAGMA table_info(drafts)")
            }
            if "news_id" in draft_columns:
                conditions.append(
                    "NOT EXISTS (SELECT 1 FROM drafts d WHERE d.news_id = news_items.id)"
                )

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS substack_podcast_quarantine(
              source_id TEXT PRIMARY KEY,
              quarantined_at TEXT NOT NULL,
              reason TEXT NOT NULL,
              source_payload TEXT NOT NULL
            )
            """
        )
        rows = conn.execute(
            "SELECT * FROM news_items WHERE " + " AND ".join(conditions),
            (f"-{int(window_days)} days",),
        ).fetchall()
        if not rows:
            conn.commit()
            return 0

        quarantined_at = datetime.now(timezone.utc).isoformat()
        for row in rows:
            payload = json.dumps(dict(row), ensure_ascii=False, sort_keys=True)
            conn.execute(
                """
                INSERT OR REPLACE INTO substack_podcast_quarantine(
                  source_id,quarantined_at,reason,source_payload
                ) VALUES(?,?,?,?)
                """,
                (
                    row["id"],
                    quarantined_at,
                    f"outside_{int(window_days)}_day_window",
                    payload,
                ),
            )
        conn.executemany(
            "DELETE FROM news_items WHERE id = ?",
            [(row["id"],) for row in rows],
        )
        conn.commit()
        print(
            f"[PodcastFlush] quarantined {len(rows)} unused source(s) "
            f"outside {int(window_days)} days"
        )
        return len(rows)
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


# AI 專欄挑題偏好（信哥 2026-10-18）：導入實戰／FDE、工程與系統設計、晶片硬體、治理社會。
AI_TOPIC_BOOST = re.compile(
    r"forward.deployed|\bFDE\b|deploy|production|enterprise|adoption|in the wild|lessons|"
    r"infrastructure|inference|latency|eval|system design|architecture|agent|"
    r"chip|silicon|semiconductor|hardware|GPU|data ?center|"
    r"government|public sector|policy|regulat|safety|ethic|jobs|workforce",
    re.I,
)


RECENT_SHOWS_PATH = _REPO_ROOT / "data" / ".recent_podcast_shows.json"


def _show_key(title: str) -> str:
    """節目名：「Joe Rogan Experience #2577 - Gregory Forth」→「joe rogan experience」。"""
    head = re.split(r"\s*(?:#\d|\||｜| - | — |: |EP\.?\s*\d|Ep\.?\s*\d|\bE\d+\b)", str(title or ""), maxsplit=1)[0]
    return head.strip().lower()[:40]


def _recent_shows(days: int = 3) -> set:
    try:
        data = json.loads(RECENT_SHOWS_PATH.read_text(encoding="utf-8"))
    except Exception:
        return set()
    cutoff = (date.today() - timedelta(days=days)).isoformat()
    return {k for k, d in data.items() if d >= cutoff}


def _remember_show(title: str) -> None:
    try:
        data = json.loads(RECENT_SHOWS_PATH.read_text(encoding="utf-8"))
    except Exception:
        data = {}
    data[_show_key(title)] = date.today().isoformat()
    try:
        RECENT_SHOWS_PATH.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    except Exception as exc:
        print(f"[PodcastPick] ⚠️ 記不下節目名：{exc}")


_EDITOR_PICK_PROMPT = """你是一份中文電子報的總編輯。讀者是台灣的知識工作者、工程師、投資人：
他們訂閱是為了「讀完能做更好的判斷」——投資、職涯、工作方法、科技與商業趨勢。
{column_rule}

{buzz}{calibration}{recent}
下面是候選的節目（標題＋開頭逐字稿）。每一集評三件事：
1. tw_question：台灣上班族看到這個題目，心裡會冒出的那一句問題（關於他的錢、工作、生活，或台灣的產業）。
   要寫得出一句自然的問句才算；只能硬套的（例如美國地方選舉、別國的教育政策）留空字串。
   不要寫成「該不該買、賣、調節某檔股票」的投資建議問句，改問機制或影響
   （例如「輝達換人，台積電的訂單會不會受影響？」）。
2. tw_score（0–10）：台灣讀者有沒有感——跟上面「台灣這兩天在討論的事」，或台灣人的錢、工作、生活有沒有直接關係。
3. score（0–10）：讀者讀完一篇根據它寫的文章，能不能帶走一個跟自己工作、錢或判斷有關的東西？
   這份電子報的角度是「它實際上怎麼運作？錢最後流到誰手上？」——能用這個角度講出別人沒講的東西才給高分。
   純娛樂、名人八卦、宣傳新書新片、跟讀者生活無關的冷知識，給 3 分以下。
4. share_to／share_score（0–10）：讀完會想轉給誰？寫一種具體的人（例如「正在考慮買房的同事」），寫不出來留空。
   會被轉出去的內容通常是：拿去就能用、讓人驚訝或擔心、轉的人會顯得有見識。

{items}

只輸出 JSON：{{"scores": [{{"n": 1, "tw_question": "", "tw_score": 0, "score": 0, "share_to": "", "share_score": 0, "reader_takeaway": "一句話：讀者能帶走什麼"}}]}}"""

# 「台灣讀者有沒有感」關卡（2026-11-20 主編同意）：tw_question 寫得出來、tw_score 與 score 都到這個分數才算通過。
TW_GATE_MIN = 5.0
# 最近一次選題的評分，按 news id 存。run() 拿它把「台灣讀者的問題」交給調研與寫手，也寫進 metadata 供每週報表對照。
LAST_PICK_META: dict = {}


def _buzz_block() -> str:
    try:
        from substack_radar.reader_signals import taiwan_buzz
        items = taiwan_buzz()
    except Exception as exc:
        print(f"[EditorPick] ⚠️ 台灣熱度抓不到，這次只看題目本身：{str(exc)[:80]}")
        items = []
    if not items:
        return ""
    return ("【台灣這兩天在討論什麼】（Google 搜尋趨勢、PTT、台灣媒體標題）\n"
            + "\n".join(f"- {x}" for x in items[:50]) + "\n\n")


def _recent_block(days: int = 7) -> str:
    """最近一週已經發過的標題（2026-11-20 試跑：黃仁勳辭職這週已經寫了兩篇、讀者數都偏低，
    選題關卡又挑了第三集黃仁勳）。給評審看，同一件事除非有全新角度就不要再寫。"""
    try:
        ledger = json.loads((_REPO_ROOT / "data" / "substack_drafts" / ".daily_published.json").read_text(encoding="utf-8"))
    except Exception:
        return ""
    since = (date.today() - timedelta(days=days)).isoformat()
    titles = []
    for k, v in sorted(ledger.items()):
        if k[:10] < since or not v.get("post_url"):
            continue
        # 附上取材節目的原標題：發布標題常常看不出是同一件事（11/19〈能做不代表該做〉就是「人人都能做軟體」那集）
        try:
            meta = json.loads((_REPO_ROOT / "data" / "substack_drafts" / str(v.get("folder") or "") / "metadata.json")
                              .read_text(encoding="utf-8"))
            src = str((meta.get("source") or {}).get("title") or "")
        except Exception:
            src = ""
        titles.append(str(v.get("title") or "") + (f"（取材：{src[:70]}）" if src else ""))
    if not titles:
        return ""
    return ("【最近一週已經寫過】\n" + "\n".join(f"- {t}" for t in titles) + "\n"
            "跟上面同一件事（同一個人物或同一個事件）的節目，除非能帶出全新的問題，score 給 4 分以下。\n\n")


def _reader_question_mandate(question: str) -> str:
    return ("台灣讀者的問題（選題時寫下的）：「" + question + "」。開場從這個問題起手；正文至少一處把機制連回"
            "台灣讀者的處境（他的工作、錢，或台灣的產業與生活）。台灣的事實只能用素材與研究資料裡有的，"
            "沒有就用「假設你是……」的情境說明，不要自己補數字或事件；連不自然就不要硬套。"
            "不給個股買賣建議：問題如果牽涉持股，回答的是機制與影響，不是該不該買賣。")


def _editor_pick(rows: list, *, ai: bool = False):
    """前幾名候選交給模型評三件事：台灣讀者會問什麼、有沒有感、讀完能帶走什麼。
    先過「台灣讀者有沒有感」這關（2026-11-20），再從通過的裡面挑兩項平均最高的。
    沒有一集過關時退回只看「能帶走什麼」（至少 6 分）；模型掛了或都不夠就回 None，讓呼叫端照原本的分數挑
    （選題把關不能害整天沒稿）。評分的依據：台灣熱度（reader_signals.taiwan_buzz）與我們讀者的
    真實成績（reader_signals.calibration_block）——只靠模型的感覺挑題，準度接近丟銅板。"""
    LAST_PICK_META.clear()
    if len(rows) < 2 or os.getenv("SUBSTACK_EDITOR_PICK", "1") != "1":
        return None
    items = "\n\n".join(f"[{i}] {r[1]}\n" + re.sub(r"\s+", " ", (r[2] or "")[:1200])
                        for i, r in enumerate(rows, 1))
    column_rule = ("這是 AI 專欄：談怎麼把 AI 用進工作。評分看「不寫程式的知識工作者也用得上嗎」："
                   "導入經驗、工作方法、組織怎麼調整給高分；純基礎建設（Kubernetes、推論排程、編譯器）、"
                   "純哲學、純新聞、跑分給 4 分以下（2026-11-13 信哥：題目太技術，讀者跟不上）。"
                   if ai else "這是思想專欄：一場對談帶出值得想的觀點，但觀點要能連回讀者的工作、錢或判斷。")
    try:
        from substack_radar.reader_signals import calibration_block
        calibration = calibration_block()
    except Exception:
        calibration = ""
    try:
        from src.llm_brain import _extract_json_blob
        from substack_radar.quality_loop import _oss_chat
        raw = _oss_chat("audit", _EDITOR_PICK_PROMPT.format(
            column_rule=column_rule, buzz=_buzz_block(), calibration=(calibration + "\n\n") if calibration else "",
            recent=_recent_block(), items=items), 900)
        parsed = {}
        for x in json.loads(_extract_json_blob(raw) or "{}").get("scores", []):
            parsed[int(x["n"])] = {"score": float(x.get("score") or 0), "tw_score": float(x.get("tw_score") or 0),
                                   "tw_question": str(x.get("tw_question") or "").strip(),
                                   "share_to": str(x.get("share_to") or "").strip(),
                                   "share_score": float(x.get("share_score") or 0) if str(x.get("share_to") or "").strip() else 0.0,
                                   "why": str(x.get("reader_takeaway") or "")}
    except Exception as exc:
        print(f"[EditorPick] ⚠️ 選題評分失敗，照原排序：{str(exc)[:100]}")
        return None
    parsed = {n: p for n, p in parsed.items() if 1 <= n <= len(rows)}
    if not parsed:
        return None
    LAST_PICK_META["by_id"] = {rows[n - 1][0]: p for n, p in parsed.items()}
    for i, r in enumerate(rows, 1):
        p = parsed.get(i) or {}
        print(f"[EditorPick] 台灣{p.get('tw_score')}／帶走{p.get('score')}／轉傳{p.get('share_score')} {str(r[1])[:40]}｜"
              f"{(p.get('tw_question') or '（台灣讀者不會問）')[:36]}")
    passed = {n: p for n, p in parsed.items()
              if p["tw_question"] and p["tw_score"] >= TW_GATE_MIN and p["score"] >= TW_GATE_MIN}
    if passed:
        # 過關的裡面看三項平均：台灣有感、能帶走、會被轉傳（Berger & Milkman 2012：讓人激動或有用的內容才會被轉傳）
        n, p = max(passed.items(), key=lambda kv: (kv[1]["score"] + kv[1]["tw_score"] + kv[1]["share_score"]) / 3)
        LAST_PICK_META["gate"] = "passed"
        print(f"[EditorPick] ✅ 選 [{n}] 台灣{p['tw_score']}／帶走{p['score']}／轉傳{p['share_score']}："
              f"{p['tw_question'][:40]}｜會轉給：{p['share_to'][:20]}")
        return rows[n - 1]
    LAST_PICK_META["gate"] = "none_passed"
    n, p = max(parsed.items(), key=lambda kv: kv[1]["score"])
    if p["score"] < 6:
        print("[EditorPick] ⚠️ 沒有一集過台灣關卡、也沒有一集到 6 分，照原排序")
        return None
    print(f"[EditorPick] ⚠️ 沒有一集過台灣關卡，退回只看「能帶走什麼」：[{n}] {p['score']}分")
    return rows[n - 1]


def pick_podcast_interview(window_days: int = 7, feed_name: str = "YouTube Podcast",
                           prefer: Optional["re.Pattern"] = None) -> Optional[Tuple[str, str, str, str]]:
    """Podcast source for the daily noon batch. Draws ONLY from the dedicated podcast
    pool (feed_name='YouTube Podcast'), preferring the longest fresh, unused
    interview — length is the best proxy for a substantive Q&A episode (vs. a clip).
    The seven-day window stays fresh while two daily slots provide enough
    throughput. Shares the used-set so the batch cannot select one episode twice."""
    if not NEWS_DB_PATH.exists():
        print(f"[PodcastPick] ⚠️ News DB not found at {NEWS_DB_PATH}")
        return None
    try:
        flush_stale_podcast_candidates(window_days=window_days)
    except Exception as exc:
        print(f"[PodcastFlush] failed closed: {exc}")
        return None
    used = _load_used()
    conn = sqlite3.connect(str(NEWS_DB_PATH))
    try:
        rows = conn.execute(
            f"""
            SELECT id, title, clean_markdown, topic_category, word_count, published_at
            FROM news_items
            WHERE feed_name = ?
              AND source_type = 'video'
              AND published_at >= datetime('now', '-{int(window_days)} days')
              AND status NOT IN ('dropped', 'filtered')
              AND clean_markdown IS NOT NULL AND LENGTH(clean_markdown) > 3000
            ORDER BY published_at DESC
            LIMIT 200
            """,
            (feed_name,),
        ).fetchall()
    except Exception as exc:
        print(f"[PodcastPick] ⚠️ query failed: {exc}")
        return None
    finally:
        conn.close()

    from datetime import datetime, timezone
    now = datetime.now(timezone.utc)
    best, best_score = None, -9.0
    scored: list = []
    recent_shows = _recent_shows()
    for r in rows:
        nid, title, body, topic, wc, pub = r
        if nid in used:
            continue
        # 長度只當「是不是完整訪談」的門檻，不再越長越好（2026-11-06：Joe Rogan 3 小時一集，
        # 幾乎每次都贏，吹牛免稅變成 Rogan 摘要）。題材好不好交給下面的選題把關。
        score = min((wc or len(body or "")) / 40000.0, 1.0)
        if _show_key(title) in recent_shows:
            score -= 1.5                                      # 同一個節目 3 天內不重複
        if prefer is not None:                                # AI 專欄：偏好的題材加分
            if prefer.search(title or ""):
                score += 1.0
            score += min(len(prefer.findall((body or "")[:20000])) / 40.0, 0.5)
        try:                                                  # mild freshness nudge (~7-day scale)
            pub_dt = datetime.fromisoformat(pub.replace("Z", "+00:00"))
            hours = max((now - pub_dt).total_seconds() / 3600.0, 0.0)
            score += pow(2.718, -hours / 168.0)
        except Exception:
            pass
        scored.append((score, r))
        if score > best_score:
            best_score, best = score, r
    if best is None:
        print("[PodcastPick] ⚠️ no unused podcast interview in pool "
              f"(last {window_days}d). Has the noon harvest run?")
        return None
    scored.sort(key=lambda x: -x[0])
    best = _editor_pick([r for _, r in scored[:10]], ai=prefer is not None) or best
    nid, title, body, topic, *_ = best
    _remember_show(title)
    _mark_used(nid)
    print(f"[PodcastPick] ✅ id={nid[:10]} score={best_score:.2f} "
          f"len={len(body or '')} title={title[:48]!r}")
    return (nid, title, body or "", topic or "other")


def pick_evening_topic(override_topic: Optional[str] = None) -> Tuple[str, str, str]:
    """Return (title, content_seed, topic_category) for type-B evening slot.

    File format (`config/substack_evening_topics.yaml`):

        topics:
          - title: "為什麼 AI 訓練成本指數下降而商業價值卻指數上升"
            seed: |
              論文出處：...
              核心觀察：...
              想挑戰的常識：...
            topic_category: ai_model

    Cycles through topics in order, marking used ones (cursor file).
    Fallback: if topic file missing, returns a placeholder asking user to add topics.
    """
    if override_topic:
        return (
            override_topic,
            (
                f"使用者指定的選題：{override_topic}\n"
                "先說清楚它回應哪個現實問題，再用具體證據拆機制、處理反方，"
                "最後提出一個讀者能真正回信回答的問題。"
            ),
            "other",
        )

    if not EVENING_TOPICS_PATH.exists():
        return (
            "TODO: 補充 evening 選題池",
            (
                f"請於 {EVENING_TOPICS_PATH} 補上 evening 選題（書／Podcast／概念）。"
                f"目前先用一個泛用的『高 agency 工作者該如何分配注意力』作為占位主題。"
            ),
            "other",
        )

    # 簡易 YAML 解析（避免引入 pyyaml 額外依賴；topic 結構固定）
    text = EVENING_TOPICS_PATH.read_text(encoding="utf-8")
    topics = _parse_yaml_topics(text)
    if not topics:
        return (
            "TODO: 補充 evening 選題池",
            "evening_topics.yaml 為空，請補充。",
            "other",
        )

    # Round-robin via cursor file
    cursor_path = EVENING_TOPICS_PATH.with_suffix(".cursor")
    cursor = 0
    if cursor_path.exists():
        try:
            cursor = int(cursor_path.read_text().strip())
        except ValueError:
            cursor = 0
    pick = topics[cursor % len(topics)]
    cursor_path.write_text(str((cursor + 1) % len(topics)))
    return (
        pick.get("title", ""),
        pick.get("seed", ""),
        pick.get("topic_category", "other"),
    )


def _parse_yaml_topics(text: str) -> List[Dict[str, str]]:
    """Minimal YAML topic-list parser (avoid pyyaml dep).

    Supports format:

        topics:
          - title: "..."
            seed: |
              line1
              line2
            topic_category: ai_model
    """
    topics: List[Dict[str, str]] = []
    current: Optional[Dict[str, str]] = None
    seed_lines: Optional[List[str]] = None
    seed_indent: Optional[int] = None

    for raw in text.splitlines():
        # Blank lines: inside a seed block they become empty seed lines;
        # outside they are skipped.
        if not raw.strip():
            if seed_lines is not None:
                seed_lines.append("")
            continue
        # Full-line comments only outside seed blocks; comments inside a
        # multi-line string are content, not metadata.
        if seed_lines is None and raw.lstrip().startswith("#"):
            continue
        if raw.strip() == "topics:":
            continue
        stripped = raw.lstrip()
        indent = len(raw) - len(stripped)

        # If we're collecting a seed block and this line is INDENTED deeper
        # than the `seed: |` declaration → it's part of the seed body.
        if seed_lines is not None and seed_indent is not None and indent > seed_indent:
            # Preserve relative indentation by stripping only the base
            # indent (seed_indent + 2 spaces for the YAML block-scalar
            # convention; if line has less, just lstrip).
            content = raw[seed_indent + 2 :] if len(raw) > seed_indent + 2 else stripped
            seed_lines.append(content)
            continue

        # Otherwise: indentation dropped → finalize seed block.
        if seed_lines is not None and seed_indent is not None and indent <= seed_indent:
            if current is not None:
                current["seed"] = "\n".join(seed_lines).rstrip()
            seed_lines = None
            seed_indent = None

        if stripped.startswith("- "):
            if current:
                topics.append(current)
            current = {}
            stripped = stripped[2:]
        if ":" in stripped and current is not None:
            key, _, val = stripped.partition(":")
            key = key.strip()
            val = val.strip()
            if val == "|":
                seed_lines = []
                seed_indent = indent
                continue
            current[key] = val.strip("\"'")
    if seed_lines is not None and current is not None:
        current["seed"] = "\n".join(seed_lines).rstrip()
    if current:
        topics.append(current)
    return topics


def _upload_local_images(body_md: str, api) -> str:
    """把 Markdown 裡的本機圖檔先上傳到 Substack，換成網址（2026-10-17）。

    python-substack 的 from_markdown 不會上傳絕對路徑的圖：它把開頭的「/」吃掉、
    原樣塞進草稿，讀者看到的是破圖。上傳失敗就整張圖連同圖說拿掉，不留破圖。"""
    pattern = re.compile(r"!\[([^\]]*)\]\((?:<(/[^>]+\.(?:png|jpe?g|gif|webp))>|(/[^)\s]+\.(?:png|jpe?g|gif|webp)))\)"
                         r"\n*(\*[^*\n]+\*\n*)?", re.I)

    def _swap(m: re.Match) -> str:
        path = Path(m.group(2) or m.group(3))
        try:
            url = (api.get_image(str(path)) or {}).get("url") if path.exists() else None
        except Exception as exc:
            print(f"[Substack] ⚠️ 圖片上傳失敗（{path.name}）：{exc}")
            url = None
        if not url:
            return ""
        return f"![{m.group(1)}]({url})\n\n{m.group(4) or ''}"

    return pattern.sub(_swap, body_md)


def company_series_part(today: date | None = None, next_text: str | None = None) -> int:
    """週末兩篇系列：1＝週六上篇（商業模式地圖）、2＝週日下篇（財務與評價）、0＝單篇。
    下篇由選股程式在 .company_next 寫 part=2；週六一律是上篇。"""
    today = today or date.today()
    if next_text is None:
        try:
            next_text = COMPANY_NEXT_PATH.read_text(encoding="utf-8")
        except OSError:
            next_text = ""
    if "part=2" in next_text:
        return 2
    return 1 if today.weekday() == 5 else 0


def company_series_brief(part: int, today: date | None = None) -> str:
    """附在公司財報事實後面的系列說明。下篇會帶上篇的標題、副標、開場與網址。"""
    if part == 1:
        return (
            "\n\n## 本篇定位：週末旗艦的上篇（光環）\n"
            "- 先定一個貫穿上下篇的核心矛盾，開場拋出來。\n"
            "- 寫這門生意怎麼賺錢：用一筆真實交易把錢怎麼流走一圈、誰有議價力；再挑 2～3 個轉折點寫成場景，"
            "說明它怎麼走到今天、為什麼贏。\n"
            "- 依賴、風險、獲利品質、估值與五級評價留給明天的下篇（另一面）；本篇只用到說明生意所需的數字。\n"
            "- 標題是一句自然的話、公司名寫進句子裡，不用冒號；不用自己寫（上），系統會在標題結尾加。"
            "結尾最後一句預告明天下篇要回答的問題。\n"
        )
    if part != 2:
        return ""
    today = today or date.today()
    yesterday = (today - timedelta(days=1)).isoformat()
    prev = {}
    for meta in sorted((_REPO_ROOT / "data" / "substack_drafts" / yesterday).glob("company_*/metadata.json")):
        try:
            m = json.loads(meta.read_text(encoding="utf-8"))
        except Exception:
            continue
        if any(str(w).startswith("[品質迴圈未通過]") for w in m.get("audit_warnings") or []):
            continue
        lead = ""
        art = meta.parent / "Article_Substack.md"
        if art.exists():
            body = [ln for ln in art.read_text(encoding="utf-8").split("\n\n")
                    if ln.strip() and not ln.startswith(("#", ">", "*", "!"))]
            lead = "".join(body[:2])[:500]
        prev = {"title": m.get("title"), "subtitle": m.get("subtitle"), "lead": lead, "folder": meta.parent.name,
                "focus": (m.get("source") or {}).get("series_next_focus")}
    url = ""
    try:
        ledger = json.loads((_REPO_ROOT / "data" / "substack_drafts" / ".daily_published.json").read_text(encoding="utf-8"))
        entry = ledger.get(yesterday) or {}
        if prev and entry.get("folder", "").endswith(prev.get("folder", "\0")):
            url = entry.get("post_url") or ""
    except Exception:
        pass
    recap = ""
    if prev:
        recap = (f"- 上篇〈{prev.get('title')}〉{('（' + url + '）') if url else ''}："
                 f"{prev.get('subtitle') or ''}\n- 上篇開場：{prev.get('lead')}\n")
    focus = (prev.get("focus") if prev else None) or (
        "上篇已經講完光環（錢怎麼流、轉折點），不要重講；這篇寫另一面：它依賴誰（大客戶、供應商、地區、通路）、"
        "公司自己承認的風險、獲利品質（一次性項目先查清楚）、資本報酬、五級評價、估值隱含的預期、跟台灣的關係，"
        "最後回答上篇開場的核心矛盾。")
    return (
        "\n\n## 本篇定位：週末旗艦的下篇（另一面）\n"
        + recap +
        f"- 開頭 2–3 句接住上篇的結論，讓沒讀過上篇的人也跟得上。{focus}\n"
        "- 標題是一句自然的話、公司名寫進句子裡，不用冒號；不用自己寫（下），系統會在標題結尾加。"
        "上篇有網址就在開頭附上連結讓讀者回看。\n"
    )


def _resolve_company_ticker(args) -> str:
    """company mode ticker：--ticker > .company_next（信哥從候選挑的）> watchlist top（永不卡稿）。"""
    if getattr(args, "ticker", None):
        return args.ticker.strip()
    if COMPANY_NEXT_PATH.exists():
        for line in COMPANY_NEXT_PATH.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#"):
                return line.split()[0]
    try:
        import yaml
        wl = yaml.safe_load(COMPANY_WATCHLIST_PATH.read_text(encoding="utf-8")) or {}
        for t in (wl.get("watchlist") or []):
            return str(t["ticker"] if isinstance(t, dict) else t)
    except Exception:
        pass
    return ""


# ---------------------------------------------------------------------------
# Cover rendering — reuse cover_renderer with new "substack" spec
# ---------------------------------------------------------------------------

def substack_section_id_for(title: str) -> int | None:
    """依標題結尾的專欄名，找出 Substack 分區 id（2026-10-17）。

    分區讓讀者只訂想看的專欄，而不是嫌信太多就整個退訂（後台數據：發文越密，開信率越低）。
    分區要在 Substack 後台手動建立，id 寫在 .env 的 SUBSTACK_SECTION_IDS（JSON，例如
    {"吹牛免稅": 123, "賺錢有道": 456, "主編精選": 789}）。沒設就照舊不分區。"""
    raw = os.getenv("SUBSTACK_SECTION_IDS", "").strip()
    if not raw:
        return None
    try:
        mapping = json.loads(raw)
    except ValueError:
        print("[Substack] ⚠️ SUBSTACK_SECTION_IDS 不是合法 JSON，略過分區")
        return None
    t = str(title or "")
    for column, sid in mapping.items():
        if t.endswith(f"｜{column}") or t.startswith(f"{column}｜"):
            try:
                return int(sid)
            except (TypeError, ValueError):
                return None
    return None


def company_research_queries(mode: str, company: str) -> list[str]:
    """公司拆解固定要查的面向（信哥 2026-10-17：不只看股價跟財報，也看上下游、
    市場、生產關係，檢視商業模式的優點與缺點）。研究簡報自己想的問句常漏掉這幾塊，
    所以用確定性的英文關鍵字補上——英文財經來源比中文多一個量級。"""
    if mode != "company" or not str(company or "").strip():
        return []
    name = str(company).strip()
    return [
        f"{name} 10-K annual report segment revenue operating income",
        f"{name} suppliers supply chain key customers",
        f"{name} competitors market share industry",
        f"{name} manufacturing plants production capacity outsourcing",
        f"{name} business model competitive advantage weaknesses risks",
        # 一手資料（2026-10-17 對標曼報：他們引用的幾乎都是年報頁碼、10-K、法說逐字稿、監管文件）
        f"{name} earnings call transcript",
        f"site:sec.gov {name} 10-K",
    ]


# Footer is deterministic and intentionally outside the writer prompt.
BRAND_TAGLINE = "「把複雜世界寫成人話，保留真正值得你判斷的部分。」"
# 交付節奏文案。與封面圖共用同一份（promise_cover.SLOGAN），改動須兩處同步。
PUBLIC_CADENCE = "替你濾掉雜訊 · 每週一、四各一封"   # 2026-12-14 主編：照現在的發文表（週一吹牛免稅、週四智取未來）

# 專欄識別前綴（2026-08-12 owner）：讀者在列表頁／email 標題列一眼分辨這是哪一路。
# 刻意在 SubstackDraft 驗證「≤15 字」之後才貼上——prefix 是欄目標籤，不該吃掉
# 標題本身的鉤子預算。模型完全不知道 prefix 存在，也就不會為了湊字數犧牲 hook。
# 兩個專欄的分界是「來源」不是「題材」：一邊是我們自己去拆一家公司的帳，
# 一邊是我們聽人講完之後想到的事。所以 podcast 那篇就算在談財報也不衝突。
# 先前試過依題材切換（ai_* → 科技前沿，其餘 → 主題分享），但那是照題材命名，
# 於是出現「科技前沿｜八角籠裡的生死算計」這種 MMA 減重掛科技標籤的錯配。
# 沿著來源這條軸命名之後，一個名字對 AI、格鬥、美股一律成立，切換邏輯就多餘了。
COLUMN_PREFIX = {
    "company": "賺錢有道",   # 每週公司拆解／財報
    "podcast": "吹牛免稅",   # 每日 podcast 思想延伸
    "ai": "智取未來",       # 週二、四 AI 專欄（2026-10-18）：podcast 模式＋--column ai
    # 儀表板手動投稿走 morning／evening 兩個 slot，先前不在這張表裡，於是這條路
    # 產出的草稿一律沒有欄目標籤（2026-08-16 從草稿匣比對發現）。它們不屬於前兩
    # 個定期專欄，但仍是 owner 親自挑的題目，自成一欄。
    "morning": "Hsin選觀點",     # 2026-10-18 原「主編精選」改名
    "evening": "Hsin選觀點",
}
COLUMN_PREFIX_SEP = "｜"

# 歷史標籤也要能剝除，否則改名後重跑會疊成「吹牛免稅｜主題分享｜…」。
_RETIRED_PREFIXES = ("商業分析", "主題分享", "科技前沿", "主編精選")
_ALL_PREFIXES = tuple(COLUMN_PREFIX.values()) + _RETIRED_PREFIXES


def _tag_key(name: str) -> str:
    """Fold a tag to its comparison key: case, spaces and separators don't count."""
    return re.sub(r"[\s_\-–—·]+", "", str(name)).casefold()


def normalise_tags(
    proposed: Iterable[str],
    existing: Iterable[str] = (),
    limit: int = 5,
) -> list[str]:
    """Clean model-proposed tags and fold them onto the publication's vocabulary.

    The publication already carries 263 tags containing splits like
    ``AI Agent`` / ``aiagent`` — the cost of letting free text through. Any
    proposal that matches an existing tag once case and separators are ignored
    reuses that tag's exact spelling, so the taxonomy converges instead of
    branching. Genuinely new topics still pass through as-is.
    """
    canonical: dict[str, str] = {}
    for name in existing:
        key = _tag_key(name)
        if key:
            canonical.setdefault(key, str(name))

    out: list[str] = []
    seen: set[str] = set()
    for raw in proposed or ():
        tag = str(raw).strip().lstrip("#").strip(" 、,;")
        key = _tag_key(tag)
        # 一個字的 tag 對導覽沒有意義，過長的通常是模型把整句標題塞進來。
        if not key or len(tag) > 20 or key in seen:
            continue
        seen.add(key)
        out.append(canonical.get(key, tag))
        if len(out) >= limit:
            break
    return out


def strip_column_label(title: str) -> str:
    """把任一已知專欄名從標題頭或尾剝掉。前後綴兩種寫法都認得，
    因為 2026-08-19 之前的稿子是前綴、之後是後綴。"""
    text = (title or "").strip()
    for known in _ALL_PREFIXES:
        head = f"{known}{COLUMN_PREFIX_SEP}"
        if text.startswith(head):
            return text[len(head):].strip()
        tail = f"{COLUMN_PREFIX_SEP}{known}"
        if text.endswith(tail):
            return text[: -len(tail)].strip()
    return text


SERIES_MARK = {1: "（上）", 2: "（下）"}


def decolon_title(title: str, aliases=()) -> str:
    """標題不准用冒號（信哥 2026-10-17：很 AI 感）。寫手偶爾還是會寫，最後一道由程式改掉：
    冒號前是公司名 →「嬌生：本業穩得像塊石頭」改成「嬌生的本業穩得像塊石頭」；
    其他情況把冒號換成逗號。"""
    t = (title or "").strip()
    m = re.match(r"^(.{1,8}?)\s*[：:]\s*(.+)$", t)
    if not m:
        return t
    head, tail = m.group(1).strip(), m.group(2).strip()
    if any(a and a.lower() == head.lower() for a in aliases) and not tail.startswith(("的", "為什麼", "怎麼", "如何")):
        return f"{head}的{tail}"
    return f"{head}，{tail}"


def with_series_mark(title: str, series_part) -> str:
    """週末系列在主標題結尾標「（上）」「（下）」（信哥 2026-10-17）。由程式加，不靠模型記得；
    Idempotent：模型自己已經寫了上下篇標記就不重複加。"""
    mark = SERIES_MARK.get(series_part)
    t = (title or "").strip()
    if not mark:
        return t
    t = re.sub(r"[（(](上|下)(篇)?[）)]\s*$", "", t).strip()
    return f"{t}{mark}"


def apply_column_prefix(title: str, mode: str, topic_category: str = "") -> str:
    """把專欄名接在標題**後面**。Idempotent，重跑不會疊。

    2026-08-19 從前綴改成後綴。Substack 沒有獨立的 email 主旨欄位，主旨就是
    文章標題——前綴等於每一封信的開頭 5 個字都一樣，手機收件匣只顯示前 30–40
    字元，真正有差異的部分被推到右邊截掉。owner 五篇實測：帶前綴平均開信率
    13.7%（12%／20%／9%），不帶前綴 19.5%（20%／19%）；樣本小，但機制明確，
    而且標題是最貴的版位，專欄識別已經由封面 kicker 與 tag 承擔了。
    """
    label = COLUMN_PREFIX.get(mode)
    if not label:
        return title
    return f"{strip_column_label(title)}{COLUMN_PREFIX_SEP}{label}"


def substack_display_title(title: str) -> str:
    """讀者在 Substack／信箱看到的標題：不帶專欄名（2026-12-01 信哥：全靠分區，標題都拿掉）。

    中文 Substack 283 個頻道的調研：帶「｜」分類標的標題平均少一成讚。專欄名只留在本機
    metadata（分區、選稿、報表都靠它認專欄）和正文第一行的專欄說明。"""
    return strip_column_label(title)


def split_column_prefix(title: str) -> Tuple[str, str]:
    """把「專欄名｜標題」拆回兩截，給封面用。

    專欄名留在主標會吃掉一整行——2026-08 的封面就被切成「吹牛免稅｜當／
    AI 爭奪戰跨過／電網與邊界」。封面本來就有 kicker 這個分類欄位（見
    COVER_SYSTEM D3），專欄名放那裡，主標只留標題本身。
    找不到已知前綴就回 ("", 原標題)，手貼的標題不會被亂拆。"""
    text = (title or "").strip()
    for known in _ALL_PREFIXES:
        tail = f"{COLUMN_PREFIX_SEP}{known}"
        if text.endswith(tail):
            return known, text[: -len(tail)].strip()
        head = f"{known}{COLUMN_PREFIX_SEP}"      # 2026-08-19 之前的前綴寫法
        if text.startswith(head):
            return known, text[len(head):].strip()
    return "", text


def _crypto_fact_values(fin_data) -> dict:
    """幣圈的絕對數值。營收序列那套不適用，改用市值／價格／供給。"""
    out: dict[str, float] = {}
    for key, label in (("market_cap", "市值"), ("price", "價格"),
                       ("total_crypto_mcap", "全市場市值"),
                       ("volume_24h", "24 小時成交額")):
        v = fin_data.get(key)
        if isinstance(v, (int, float)) and v:
            out[label] = float(v)
    oc = fin_data.get("onchain") or {}
    for key, label in (("FlowInExUSD", "交易所流入"), ("FlowOutExUSD", "交易所流出"),
                       ("IssTotUSD", "單日新發行價值")):
        v = oc.get(key)
        if isinstance(v, (int, float)) and v:
            out[label] = float(v)
    return out


def _company_fact_values(fin_data) -> dict:
    """把 fetch_financials 的年度序列攤成「標籤 → 絕對數值」，給數字對帳用。

    yfinance 的 *_b 欄位單位是十億，事實表已經換算成億給模型看，但對帳要用
    絕對值才不會又繞回同一個換算坑。非 company 模式回空 dict＝不做數字對帳。
    """
    if not isinstance(fin_data, dict):
        return {}
    out: dict[str, float] = {}
    years = fin_data.get("years") or []
    for key, label in (("revenue_b", "營收"), ("op_income_b", "營業利益"),
                       ("net_income_b", "淨利")):
        series = fin_data.get(key) or []
        for i, value in enumerate(series):
            if not isinstance(value, (int, float)):
                continue
            year = years[i] if i < len(years) else f"第{i + 1}期"
            out[f"{year} {label}"] = float(value) * 1e9
    # 季度也要進對帳與證據定位。2026-08-19 的 Coinbase 稿寫「Q2 營收 12.2 億」
    # 是對的（1.22B），但事實表當時只有年度資料，E3 判定無法定位，稽核就把
    # 正確的數字刪掉了——閘門因為事實表不完整而砍掉真資訊。
    quarters = fin_data.get("quarters") or []
    for key, label in (("q_revenue_b", "營收"), ("q_gross_profit_b", "毛利"),
                       ("q_op_income_b", "營業利益"), ("q_net_income_b", "淨利")):
        for i, value in enumerate(fin_data.get(key) or []):
            if not isinstance(value, (int, float)) or not value:
                continue
            label_q = quarters[i] if i < len(quarters) else f"第{i + 1}季前"
            out[f"{label_q} {label}"] = float(value) * 1e9
    cap = fin_data.get("market_cap_b")
    if isinstance(cap, (int, float)):
        out["市值"] = float(cap) * 1e9
    return out


def build_footer_block() -> str:
    """Reader-facing footer. Owner-approved wording — keep it to these two lines.

    刻意極簡：品牌承諾一行、交付節奏一行。2026-12-14 拿掉「💬 有想法？留言區聊聊」：
    每篇結尾已經自己邀讀者回信或留言（具體問題），頁尾再放一句制式邀請只是重複。
    先前版本試過加交付表格與差異化論述，owner 判斷過長；讀者在文末要的是
    「這是什麼、多久一篇、怎麼找你」，不是再讀一段行銷文案。

    PUBLIC_CADENCE 與封面圖 SLOGAN（promise_cover.SLOGAN）共用同一份字串，
    由 test_public_cadence_copy_matches_two_daily_podcast_extensions 守著
    兩邊一致。要改交付節奏請兩處一起改。
    """
    return (
        "\n\n---\n\n"
        f"> **{BRAND_TAGLINE}**\n\n"
        f"{PUBLIC_CADENCE}\n"
    )


def move_glossary_after_opening(body: str) -> str:
    """把「專有名詞註解」移到開場之後、分析開始之前。

    位置經過兩次修正才定下來：

    模型原本把它插在第一次用到術語的地方，於是它卡在論證中段，把
    「市場在定價什麼」和「承重假設失效」切成兩半。
    第一次改成搬到文末——但那等於沒人會看到，讀者在中段遇到不懂的詞
    不會滾到底部再滾回來，他會直接跳過那句。

    正確位置是開場之後、分析之前：讀者先知道為什麼該在乎，拿到詞彙，
    再一路讀完分析不必停下來查。這也是 sentence-clarity ⑤ 的要求——
    先給理解所需的資訊，再給依賴它的判斷。把註解放在依賴它的段落之後，
    正是那條規則禁止的順序。

    區塊內的空行必須原樣保留，否則 markdown 區塊結構會毀掉、整段變成
    標題字級（實際發生過）。
    """
    lines = body.split("\n")
    heads = [i for i, l in enumerate(lines) if l.lstrip().startswith("#")]
    start = next((i for i in heads if "專有名詞" in lines[i]), None)
    if start is None:
        return body

    level = len(lines[start].lstrip()) - len(lines[start].lstrip().lstrip("#"))
    end = len(lines)
    for i in range(start + 1, len(lines)):
        stripped = lines[i].lstrip()
        if stripped.startswith("#"):
            if len(stripped) - len(stripped.lstrip("#")) <= level:
                end = i
                break
    block = lines[start:end]
    while block and not block[-1].strip():
        block.pop()
    rest = lines[:start] + lines[end:]

    # 插入點：正文第二個小節之前（第一節是開場／反差，讀者需要先讀到它
    # 才有動機看詞彙表）。只有一個小節時就放在它之後。
    body_heads = [
        i for i, l in enumerate(rest)
        if l.lstrip().startswith("#") and not l.lstrip().startswith("# ")
        and "本文取材" not in l
    ]
    insert = body_heads[1] if len(body_heads) >= 2 else len(rest)
    return "\n".join(rest[:insert] + block + ["", ""] + rest[insert:])


def append_footer_block(*, article_md_path: Path) -> None:
    """Append the reader-facing brand promise and subscription CTA."""
    block = build_footer_block()
    existing = article_md_path.read_text(encoding="utf-8")
    cleaned = strip_production_instructions(existing.rstrip() + block)
    assert_reader_ready_markdown(cleaned)
    article_md_path.write_text(cleaned + "\n", encoding="utf-8")
    print("[Footer] ✅ reader-facing tagline + subscribe CTA appended")


def with_key_points(header_md: str, key_points) -> str:
    """開頭的「30 秒看重點」預設不放（2026-12-10 主編：「不要急著把 takeaway 給讀者」；標題台照常跑）。
    要放回來：.env 設 SUBSTACK_KEY_POINTS=1。"""
    if key_points and os.getenv("SUBSTACK_KEY_POINTS", "0") == "1":
        from substack_radar.headline_desk import key_points_block
        return header_md + key_points_block(key_points)
    return header_md


def render_substack_cover(
    *,
    title: str,
    subtitle: str,
    topic_category: str,
    output_dir: Path,
    source_image_path: Optional[Path] = None,
    character: Optional[str] = None,
    expression: Optional[str] = None,
    mode: Optional[str] = None,
    tags: Optional[Iterable[str]] = None,
) -> Optional[Path]:
    """Render the 1456×816 Substack hero cover. Returns saved PNG path or None.

    Cover System (2026-06-21) cascade when ``source_image_path`` is None:
      route 3 → ``character_cover`` composites the locked IP character (瑞瑞/達達)
                onto a cream canvas + overlays the title — used when a character
                asset exists in config/cover_ip/assets_storybook/.
      route 2 → ``promise_cover`` typographic poster (cream + ink + one accent) —
                the fallback when no character asset is available yet.
    Pass ``source_image_path`` only for the legacy blurred-photo cover.
    """
    column, hero_title = split_column_prefix(title)
    if source_image_path is None:
        # Route 4（2026-12-26）：每篇一個跟文章有關的場面，角色和畫風固定。畫不成就往下用原本的角色封面。
        from substack_radar import cover_scene

        article = Path(output_dir) / "Article_Substack.md"
        if cover_scene.on() and article.exists():
            drawn = cover_scene.make(hero_title, cover_scene.plain_body(article.read_text(encoding="utf-8")), Path(output_dir))
            if drawn is not None:
                return drawn
        # Route 3: character cover (returns None if no asset → fall through).
        try:
            from substack_radar.character_cover import render_character_cover

            p = render_character_cover(
                title=hero_title,
                subtitle=subtitle,
                topic_category=topic_category or "other",
                character=character,
                output_dir=output_dir,
                expression=expression,
                mode=mode,
                kicker=column or None,
                gaze_seed=title,
                tags=tags,
            )
            if p is not None:
                print(f"[Cover] ✅ character cover ({character or 'auto'}) → {p.name}")
                return p
            print("[Cover] ℹ️ no character asset yet → promise_cover poster fallback.")
        except Exception as exc:
            print(f"[Cover] ⚠️ character_cover failed ({exc}); using promise_cover.")
        # Route 2: typographic poster fallback.
        try:
            from substack_radar.promise_cover import render_promise_cover

            return render_promise_cover(
                title=hero_title,
                subtitle=subtitle,
                topic_category=topic_category or "other",
                output_dir=output_dir,
                kicker=column or None,
            )
        except Exception as exc:
            print(f"[Cover] ⚠️ promise_cover failed ({exc}); falling back to legacy cover.")

    try:
        from PIL import Image
        from src.cover_renderer import CoverInput, render_cover
    except Exception as exc:
        print(f"[Cover] ⚠️ Cannot import cover_renderer: {exc}")
        return None

    # If no source image, synthesize a flat fallback (cover_pipeline does this for
    # social posts; we replicate the simplest variant here to avoid coupling).
    img_path = source_image_path
    if img_path is None or not img_path.exists():
        # Synthesize a neutral 1456×816 base (deep navy with noise).
        synth = output_dir / "_synth_bg.png"
        synth.parent.mkdir(parents=True, exist_ok=True)
        try:
            import random

            random.seed(42)
            base = Image.new("RGB", (1456, 816), (12, 16, 30))
            px = base.load()
            for y in range(0, 816, 4):
                for x in range(0, 1456, 4):
                    n = random.randint(-6, 6)
                    px[x, y] = (12 + n, 16 + n, 30 + n)
            base.save(synth, "PNG")
            img_path = synth
        except Exception as exc:
            print(f"[Cover] ⚠️ Fallback synth failed: {exc}")
            return None

    inp = CoverInput(
        image_path=img_path,
        title=title,
        subtitle=subtitle,
        topic_category=topic_category or "other",
        brand_name="主力爸爸我錯了 · Substack",
        date_str=date.today().isoformat(),
    )
    try:
        out = render_cover(inp, "substack", output_dir=output_dir)  # type: ignore[arg-type]
        # Rename to canonical cover.png; remove intermediates so the
        # final folder only contains user-facing artifacts.
        canonical = output_dir / "cover.png"
        if out != canonical:
            shutil.copyfile(out, canonical)
            try:
                out.unlink()
            except OSError:
                pass
        # Clean the synth background if it was created by us.
        synth = output_dir / "_synth_bg.png"
        if synth.exists():
            try:
                synth.unlink()
            except OSError:
                pass
        return canonical
    except Exception as exc:
        print(f"[Cover] ⚠️ render_cover failed: {exc}")
        return None


# ---------------------------------------------------------------------------
# Substack draft push via python-substack (Phase 1 semi-automation)
# ---------------------------------------------------------------------------
# Why this instead of email-to-draft: Substack has no email-to-draft feature
# nor a public Write API. The community-maintained ma2za/python-substack
# library (v0.1.18, 2026-03-07) reverse-engineers Substack's internal post
# endpoints using cookie auth. Risk: unofficial, cookies expire 2-4 weeks,
# Substack could break/detect it. We treat this as opt-in (SUBSTACK_AUTO_DRAFT=1).
# The OneDrive paste path is the always-available fallback.

# Substack 登入失效的暫停標記（2026-10-09）。cookie 過期後每次推草稿都 401，排程卻把它
# 當成「這篇還沒完成」每 5 分鐘從頭重寫——三天重寫 300 多次、把 agy／Claude／Gemini
# 額度全部燒光，一週沒有任何草稿、FB 也跟著停。現在第一次 401 就記標記並通知一次；
# 之後每一輪都在叫 AI「之前」檢查，cookie 沒換就直接跳過。換了 cookie（指紋不同）
# 或推送成功就自動解除。更新 cookie：scripts/update_substack_cookie.sh
SUBSTACK_AUTH_MARKER = _REPO_ROOT / "data" / "substack_drafts" / ".substack_auth_failed"
EXIT_SUBSTACK_AUTH_BLOCKED = 9
EXIT_NO_MATERIAL = 10   # 主編投稿但素材沒抓到：已通知，drain 不要重試（重試只會重寄通知）
# 延伸調研找不到 5 個可用來源（2026-11-21）：還沒動筆就停，排程可以換一家公司再試。原本跟「草稿已建好、
# 紀錄待對帳」共用 6，排程分不出來，不敢重試——11/14 寶僑就這樣整天沒有賺錢有道。
EXIT_RESEARCH_SHORT = 11
# 文件組交回的 SEC 一手文件（ResearchSource 格式），排在研究包最前面。
_FILINGS_SOURCES: list = []


def _cookie_fingerprint() -> str:
    import hashlib

    return hashlib.sha256((os.getenv("SUBSTACK_COOKIES_STRING") or "").encode()).hexdigest()[:16]


def substack_auth_blocked() -> bool:
    try:
        data = json.loads(SUBSTACK_AUTH_MARKER.read_text(encoding="utf-8"))
    except Exception:
        return False
    return data.get("cookie") == _cookie_fingerprint()


def _is_auth_error(exc: Exception) -> bool:
    text = str(exc).lower()
    return "401" in text or "please sign in" in text or "not logged in" in text


def _mark_substack_auth_failed(exc: Exception) -> None:
    first = not substack_auth_blocked()
    try:
        SUBSTACK_AUTH_MARKER.parent.mkdir(parents=True, exist_ok=True)
        SUBSTACK_AUTH_MARKER.write_text(json.dumps({
            "cookie": _cookie_fingerprint(),
            "at": datetime.now().isoformat(timespec="seconds"),
            "error": str(exc)[:200],
        }, ensure_ascii=False), encoding="utf-8")
    except Exception as write_exc:
        print(f"[Substack] ⚠️ 無法寫入登入失效標記：{write_exc}")
    if first:
        print("[Substack] 🛑 Substack 登入失效，暫停所有寫稿直到更新 cookie"
              "（bash scripts/update_substack_cookie.sh）")
        try:
            from src.notify import notify_substack_failure
            notify_substack_failure(
                mode="auth",
                error_msg="Substack 登入過期（401），已暫停寫稿以免空燒 AI 額度。"
                          "請在 Chrome 複製 cookie 後執行 scripts/update_substack_cookie.sh",
            )
        except Exception as notify_exc:
            print(f"[notify] ❌ {notify_exc}")


def _clear_substack_auth_marker() -> None:
    try:
        SUBSTACK_AUTH_MARKER.unlink(missing_ok=True)
    except Exception:
        pass


def _record_draft_id(out_dir: Path, draft_id) -> None:
    """把 Substack draft id 寫回 metadata.json。

    賺錢有道沒有 news_items 那一列可掛 receipt，本機資料夾原本對不回遠端草稿；
    FB 跟發（substack_radar/fb_follow.py）要靠這個 id 判斷草稿還在不在、發佈了沒。
    寫不進去只影響 FB 跟發改用標題比對，不能讓草稿推送失敗。"""
    meta_path = out_dir / "metadata.json"
    try:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        meta["substack_draft_id"] = str(draft_id)
        meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception as exc:
        print(f"[Substack] ⚠️ draft id 沒寫回 metadata.json（{exc}）")


def push_to_substack_draft(
    *,
    article_md_path: Path,
    title: str,
    subtitle: str,
    seo_title: Optional[str] = None,
    seo_description: Optional[str] = None,
    tags: Optional[Iterable[str]] = None,
    cover_path: Optional[Path] = None,
    source_id: Optional[str] = None,
    audience: str = DEFAULT_SUBSTACK_AUDIENCE,
) -> Optional[int]:
    """Create a Substack draft and return its id; never publishes it.

    Skipped (returns ``None``) when:
      - SUBSTACK_AUTO_DRAFT is not "1"
      - python-substack not installed
      - Required env vars not set
      - Any API/auth failure (logged, doesn't raise)

    Required env vars (when SUBSTACK_AUTO_DRAFT=1):
      - SUBSTACK_COOKIES_STRING : full cookie header string copied from Chrome
                                  DevTools after logging in to substack.com.
                                  See README setup for the click-by-click guide.
      - SUBSTACK_PUBLICATION_URL : e.g. https://hsin73.substack.com

    Delivery defaults to ``everyone``. Paid or other restricted delivery must
    be supplied as an explicit function argument; ambient environment values
    are deliberately ignored.
    """
    if os.getenv("SUBSTACK_AUTO_DRAFT") != "1":
        print(
            "[Substack] ℹ️ SUBSTACK_AUTO_DRAFT != '1'; skipping draft push. "
            "Open Article_Substack.md and paste manually."
        )
        return None

    cookies = os.getenv("SUBSTACK_COOKIES_STRING")
    pub_url = os.getenv("SUBSTACK_PUBLICATION_URL")
    if not (cookies and pub_url):
        print(
            "[Substack] ⚠️ SUBSTACK_AUTO_DRAFT=1 but SUBSTACK_COOKIES_STRING or "
            "SUBSTACK_PUBLICATION_URL missing; skipping. Article on disk."
        )
        return None

    try:
        from substack import Api  # type: ignore
        from substack.post import Post  # type: ignore
    except ImportError as exc:
        print(
            f"[Substack] ⚠️ python-substack not installed ({exc}); "
            "run `pip install python-substack`. Skipping draft push."
        )
        return None

    audience = validate_substack_audience(audience)
    body_md = article_md_path.read_text(encoding="utf-8")

    # Article_Substack.md starts with "# <title>\n\n*<subtitle>*\n\n<body>".
    # python-substack's Post object takes title/subtitle as separate fields,
    # so we strip them out of the markdown before from_markdown() ingests it.
    # Without this, the draft would have the title duplicated as an H1 at the top.
    body_md = _strip_title_subtitle_lines(body_md, title=title, subtitle=subtitle)
    body_md = strip_production_instructions(body_md)
    assert_reader_ready_markdown(body_md)

    try:
        api = Api(cookies_string=cookies, publication_url=pub_url)
        user_id = api.get_user_id()
        post = Post(
            title=substack_display_title(title),
            subtitle=subtitle,
            user_id=user_id,
            audience=audience,
        )
        # 封面必須在 from_markdown 之前加入。post.add() 是**附加到尾端**，
        # 不是插入索引 0——先前的註解寫「Insert cover at index 0」但程式碼
        # 在正文之後才 add，於是封面一路沉到文章最底下（2026-08-09 owner 回報）。
        # 這種註解與行為不符的情況比沒有註解更危險，所以改成順序即語意：
        # 先放封面，再放正文，封面自然就是第一個區塊。
        #
        # 上傳失敗不阻斷草稿建立——封面是加分項，不該讓整篇稿子推不上去。
        if cover_path and cover_path.exists():
            try:
                image = api.get_image(str(cover_path))
                post.add({"type": "captionedImage", "src": image.get("url")})
            except Exception as exc:
                print(f"[Substack] ⚠️ Cover upload failed (continuing without): {exc}")

        body_md = _upload_local_images(body_md, api)
        post.from_markdown(body_md, api=api)

        # python-substack 的 Post.get_draft() 不含 SEO 欄位，但 Substack 草稿本身有。
        # 直接補進 payload：留空的話搜尋引擎只會看到那個 15 字的鉤子標題。
        payload = post.get_draft()
        section_id = substack_section_id_for(title)
        if section_id:
            payload["draft_section_id"] = section_id
        if seo_title:
            payload["search_engine_title"] = seo_title
        if seo_description:
            payload["search_engine_description"] = seo_description

        draft = api.post_draft(payload)
        draft_id = draft.get("id") if isinstance(draft, dict) else None
        if draft_id is None:
            print("[Substack] ❌ post_draft returned no draft id; remote creation is unproven")
            return None
        if section_id:
            # 建立草稿時帶的 draft_section_id 會被 Substack 忽略（2026-10-17 實測），
            # 要建好後再 PUT 一次才會掛上分區。失敗不擋草稿。
            # Substack 的 429 很淺（剛建完草稿馬上再打一次就可能撞到），隔幾秒重試。
            for wait_s in (3, 15, 45):
                time.sleep(wait_s)
                try:
                    api.put_draft(draft_id, draft_section_id=section_id)
                    print(f"[Substack] 🗂️ 已歸入分區 {section_id}")
                    break
                except Exception as exc:
                    last_exc = exc
            else:
                print(f"[Substack] ⚠️ 分區設定失敗（草稿照常保留）：{last_exc}")
        if source_id:
            try:
                store_remote_receipt(source_id, draft_id)
            except Exception as exc:
                print(
                    "[Substack] 🛑 remote draft exists but durable receipt write failed: "
                    f"source={source_id} draft_id={draft_id} error={exc}"
                )
        # Tag 只能在草稿存在之後掛上，而且掛失敗不該讓一篇寫好的稿子算失敗——
        # 它是站內導覽與 SEO/AEO 的加分項，不是草稿成立的條件。
        # 專欄名固定當第一個 tag。原本 263 個 tag 幾乎都只用過一次，站內沒有
        # 一條「同一個專欄的文章在這裡」的路；讀者與搜尋引擎都只看到碎片。
        # 釘住專欄名後，賺錢有道／吹牛免稅／主編精選各自有一頁夠厚的彙整頁。
        column, _ = split_column_prefix(title)
        tags = ([column] + list(tags or [])) if column else tags
        applied: list[str] = []
        if tags:
            try:
                existing = api.get_publication_post_tags()
                if isinstance(existing, dict):
                    existing = existing.get("post_tags") or existing.get("tags") or []
                by_name = {
                    t["name"]: t["id"]
                    for t in existing
                    if isinstance(t, dict) and t.get("name") and t.get("id")
                }
                applied = normalise_tags(tags, list(by_name))
                # 不要用 api.add_tags_to_post：它每掛一個 tag 就重抓一次全站 tag
                # 清單（這裡有 260+ 個），5 個 tag = 11 個請求，實測補標時 3 篇
                # 就吃到 429。清單上面已經抓過了，直接用 id 掛，一個 tag 一個請求。
                # Substack 的速率限制很容易踩到（429 回的還是 HTML，.json()
                # 會直接炸開）。踩到就退避重試，不要整篇的 tag 一起放棄。
                def _post_with_backoff(url, json_body=None, tries=4):
                    delay = 5.0
                    for attempt in range(tries):
                        r = api._session.post(url, json=json_body) if json_body else api._session.post(url)
                        if r.status_code != 429:
                            return r
                        if attempt < tries - 1:
                            print(f"[Substack] ⏳ 429，等 {delay:.0f}s 再試 tag")
                            time.sleep(delay)
                            delay *= 2
                    return r

                for name in applied:
                    tag_id = by_name.get(name)
                    if tag_id is None:
                        created = _post_with_backoff(
                            f"{api.publication_url}/publication/post-tag", {"name": name}
                        )
                        if created.status_code >= 400:
                            # 建 tag 失敗有兩個常見原因：別的行程剛好建過同名的
                            # （清單是上面一次抓的，會過期），或是短暫被擋。
                            # 兩者都靠「重抓清單再試一次」解決；2026-08-16 的
                            # 「公共衛生」HTTP 400 就是這種，事後重建即成功。
                            refreshed = api.get_publication_post_tags() or []
                            by_name.update({
                                t["name"]: t["id"] for t in refreshed
                                if isinstance(t, dict) and t.get("name") and t.get("id")
                            })
                            tag_id = by_name.get(name)
                            if tag_id is None:
                                created = _post_with_backoff(
                                    f"{api.publication_url}/publication/post-tag",
                                    {"name": name},
                                )
                                if created.status_code >= 400:
                                    print(f"[Substack] ⚠️ tag「{name}」建不起來：HTTP {created.status_code}")
                                    continue
                                tag_id = by_name[name] = created.json()["id"]
                        else:
                            tag_id = by_name[name] = created.json()["id"]
                    r = _post_with_backoff(
                        f"{api.publication_url}/post/{draft_id}/tag/{tag_id}"
                    )
                    # 「Tag already set」是 400，但那代表已經掛好了，不是錯。
                    if r.status_code >= 400 and "already set" not in r.text:
                        print(f"[Substack] ⚠️ tag「{name}」掛不上：HTTP {r.status_code} {r.text[:120]}")
            except Exception as exc:
                print(f"[Substack] ⚠️ Tag apply failed (draft kept): {type(exc).__name__}: {exc}")
                applied = []
        _record_draft_id(article_md_path.parent, draft_id)
        _clear_substack_auth_marker()
        print(
            f"[Substack] ✅ Draft created. id={draft_id!s} "
            f"audience={audience} cover={'yes' if cover_path else 'no'} "
            f"tags={'/'.join(applied) if applied else 'none'}"
        )
        # Return draft_id (int) on success, None on failure, so caller can
        # build the public URL for notify email.
        return draft_id
    except Exception as exc:
        if _is_auth_error(exc):
            _mark_substack_auth_failed(exc)
        print(
            f"[Substack] ❌ Draft push failed: {type(exc).__name__}: {exc}\n"
            f"    Common causes:\n"
            f"    - Cookie expired (re-copy from Chrome DevTools)\n"
            f"    - SUBSTACK_PUBLICATION_URL wrong (must be your-name.substack.com)\n"
            f"    - python-substack version mismatch with Substack backend\n"
            f"    Article still saved on disk; paste manually from OneDrive."
        )
        return None


def _iter_dicts(value: Any):
    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from _iter_dicts(child)
    elif isinstance(value, list):
        for child in value:
            yield from _iter_dicts(child)


def _published_identity(
    payload: Any,
    *,
    draft_id: int | str,
    publication_url: str,
) -> Optional[Dict[str, str]]:
    expected = str(draft_id)
    for row in _iter_dicts(payload):
        raw_id = row.get("id") or row.get("post_id") or row.get("draft_id")
        if raw_id is not None and str(raw_id) != expected:
            continue
        public_url = next(
            (
                str(row.get(key) or "").strip()
                for key in ("canonical_url", "public_url", "post_url", "url")
                if str(row.get(key) or "").startswith("https://")
            ),
            "",
        )
        slug = str(row.get("slug") or "").strip().strip("/")
        if not public_url and slug:
            public_url = f"{publication_url.rstrip('/')}/p/{slug}"
        if public_url and (
            raw_id is not None
            or slug
            or "/p/" in urlparse(public_url).path
        ):
            return {"post_id": str(raw_id or expected), "public_url": public_url}
    return None


def _public_url_is_live(public_url: str) -> bool:
    parsed = urlparse(public_url)
    if parsed.scheme != "https" or not parsed.netloc or "/publish/" in parsed.path:
        return False
    try:
        request = Request(
            public_url,
            headers={"User-Agent": "news-radar-publication-readback/1.0"},
        )
        with urlopen(request, timeout=30) as response:  # no Substack cookies
            status = int(getattr(response, "status", 0) or response.getcode())
            final_url = str(response.geturl())
        return 200 <= status < 400 and "/publish/" not in urlparse(final_url).path
    except Exception as exc:
        print(f"[Substack] ⚠️ public URL readback failed: {type(exc).__name__}: {exc}")
        return False


def publish_substack_draft(
    draft_id: int | str,
    *,
    source_id: str,
) -> Optional[Dict[str, str]]:
    """Publish one existing draft and return only publicly read-back evidence.

    A durable intent is written immediately before ``publish_draft``.  If the
    process then crashes or the response is ambiguous, later runs query the
    published-post endpoint but never blindly resend the newsletter request.
    """
    cookies = os.getenv("SUBSTACK_COOKIES_STRING")
    publication_url = os.getenv("SUBSTACK_PUBLICATION_URL")
    if not cookies or not publication_url:
        print("[Substack] ❌ publish-now requires cookies and publication URL")
        return None
    try:
        from substack import Api  # type: ignore
    except ImportError as exc:
        print(f"[Substack] ❌ python-substack not installed: {exc}")
        return None

    try:
        api = Api(cookies_string=cookies, publication_url=publication_url)
        receipt = get_remote_receipt(source_id) or {}
        if receipt.get("draft_id") and receipt["draft_id"] != str(draft_id):
            raise ValueError("publish receipt points to a different Substack draft")

        existing = _published_identity(
            receipt,
            draft_id=draft_id,
            publication_url=publication_url,
        )
        if existing and _public_url_is_live(existing["public_url"]):
            return existing

        # A draft may already have been published manually or by a previous
        # process that crashed before saving its intent.  Read back first so we
        # never resend an already-delivered newsletter.
        try:
            already_published = api.get_published_posts(
                offset=0,
                limit=25,
                order_by="post_date",
                order_direction="desc",
            )
            existing = _published_identity(
                already_published,
                draft_id=draft_id,
                publication_url=publication_url,
            )
        except Exception:
            existing = None
        if existing and _public_url_is_live(existing["public_url"]):
            store_publication_receipt(
                source_id,
                draft_id,
                existing["post_id"],
                existing["public_url"],
            )
            return existing

        payload: Any = None
        if receipt.get("publish_attempted_at"):
            print("[Substack] previous publish result ambiguous; readback only, no resend")
        else:
            api.prepublish_draft(draft_id)
            store_publish_intent(source_id, draft_id)
            send = os.getenv("SUBSTACK_PUBLISH_SEND", "1") != "0"
            payload = api.publish_draft(
                draft_id,
                send=send,
                share_automatically=False,
            )

        identity = _published_identity(
            payload,
            draft_id=draft_id,
            publication_url=publication_url,
        )
        if not identity:
            published = api.get_published_posts(
                offset=0,
                limit=25,
                order_by="post_date",
                order_direction="desc",
            )
            identity = _published_identity(
                published,
                draft_id=draft_id,
                publication_url=publication_url,
            )
        if not identity or not _public_url_is_live(identity["public_url"]):
            print(
                f"[Substack] ⚠️ draft {draft_id} exists but public publication "
                "readback is not proven"
            )
            return None
        store_publication_receipt(
            source_id,
            draft_id,
            identity["post_id"],
            identity["public_url"],
        )
        print(
            f"[Substack] ✅ Published. post_id={identity['post_id']} "
            f"url={identity['public_url']}"
        )
        return identity
    except Exception as exc:
        print(f"[Substack] ⚠️ publish-now failed or is ambiguous: {type(exc).__name__}: {exc}")
        return None


def _strip_title_subtitle_lines(md: str, *, title: str, subtitle: str) -> str:
    """Strip the `# title` and `*subtitle*` lines we wrote in
    write_article_substack_md so python-substack's from_markdown doesn't
    duplicate them as body content."""
    lines = md.splitlines()
    out: List[str] = []
    skipped_title = False
    skipped_subtitle = False
    for line in lines:
        s = line.strip()
        if not skipped_title and s == f"# {title}":
            skipped_title = True
            continue
        if not skipped_subtitle and s == f"*{subtitle}*":
            skipped_subtitle = True
            continue
        # Skip the blank lines right after the metadata pair
        if (skipped_title or skipped_subtitle) and not out and s == "":
            continue
        out.append(line)
    return "\n".join(out).lstrip()


# ---------------------------------------------------------------------------
# File writers
# ---------------------------------------------------------------------------

def write_article_substack_md(out_dir: Path, draft: SubstackDraft, sources_block: str = "",
                              column_header: str = "") -> Path:
    """Write the reader-ready version that goes straight into Substack.

    Public source links and the actual provider/model remain reader-facing.
    Image-search prompts and authoring instructions stay out of this file.
    """
    path = out_dir / "Article_Substack.md"
    body = strip_generated_footer(strip_production_instructions(draft.body_markdown))
    # 產文路線（哪個模型寫、誰稽核）不進文章：信哥 2026-11-07——不管哪個專欄，正文都不該出現，
    # 手動發布的 Hsin選觀點會原封不動帶出去。改寫在通知信的 metadata（metadata.json 也有）。
    md = (
        f"# {draft.title}\n\n"
        f"*{draft.subtitle}*\n\n"
        f"{column_header}"
        f"{body}\n\n"
        f"{sources_block}"
    )
    md = strip_production_instructions(md)
    assert_reader_ready_markdown(md)
    path.write_text(md, encoding="utf-8")
    return path


def write_article_full_md(
    out_dir: Path,
    draft: SubstackDraft,
    *,
    mode: str,
    editorial_profile: str,
    source: Dict[str, Any],
    audit_warnings: List[str],
) -> Path:
    """The FULL metadata version. For Hsin's review."""
    path = out_dir / "Article_Full.md"
    warning_block = (
        "\n".join(f"- ⚠️ {w}" for w in audit_warnings)
        if audit_warnings
        else "- ✅ 沒有命中黑名單"
    )
    md = f"""# {draft.title}

**Subtitle:** {draft.subtitle}

**🧠 產文路線 / Generated by:** `{getattr(draft, "generated_by", None) or "unknown"}`

**Mode:** `{mode}`  |  **Editorial profile:** `{editorial_profile}`

---

## 原料來源 (Source)

```
title: {source.get("title")}
topic_category: {source.get("topic_category")}
id: {source.get("id", "n/a")}
```

## Audit warnings (自我體檢)

{warning_block}

---

## 本文

{strip_production_instructions(draft.body_markdown)}
"""
    path.write_text(md, encoding="utf-8")
    return path


def write_metadata(
    out_dir: Path,
    draft: SubstackDraft,
    mode: str,
    editorial_profile: str,
    source: Dict[str, Any],
    audit_warnings: List[str],
) -> None:
    metadata = {
        "title": draft.title,
        "subtitle": draft.subtitle,
        "mode": mode,
        "editorial_profile": editorial_profile,
        "editorial_kind": source.get("editorial_kind", editorial_profile),
        "generated_by": getattr(draft, "generated_by", None),
        # tag 現在同時決定 Substack 分類與封面選角，本機紀錄要留得下來，
        # 之後重出封面或回頭稽核才對得上當初的判斷。
        "tags": list(getattr(draft, "tags", None) or []),
        "source": source,
        "audit_warnings": audit_warnings,
        "created_at": datetime.now().isoformat(timespec="seconds"),
    }
    (out_dir / "metadata.json").write_text(
        json.dumps(metadata, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def mirror_to_onedrive(local_dir: Path, mirror_dir: Path) -> bool:
    """Copy entire draft folder to OneDrive autogen path. Skip if OneDrive
    not mounted (CI / sandbox)."""
    if not ONEDRIVE_BASE.exists() and not mirror_dir.parent.parent.exists():
        print(f"[OneDrive] ℹ️ Base not mounted at {ONEDRIVE_BASE}; skipping mirror.")
        return False
    try:
        mirror_dir.mkdir(parents=True, exist_ok=True)
        for child in local_dir.iterdir():
            target = mirror_dir / child.name
            if child.is_dir():
                shutil.copytree(child, target, dirs_exist_ok=True)
            else:
                shutil.copy2(child, target)
        print(f"[OneDrive] ✅ Mirrored to {mirror_dir}")
        return True
    except Exception as exc:
        print(f"[OneDrive] ❌ Mirror failed: {exc}")
        return False


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def _load_bundle_curated(path: str) -> str:
    """深度素材包精華：取『完整逐字稿素材』標題之前的全部內容（重點參考資料＋各源關鍵
    數據與要角＋對應書面深度報告）。逐字稿全文常達數萬字、不塞進 prompt；高訊號的含數據句／
    要角／書面報告才是寫手對焦要的。讀不到就回空字串，讓 compose 照舊用原始素材。"""
    try:
        p = Path(path)
        if not p.exists():
            return ""
        text = p.read_text(encoding="utf-8")
        marker = "## 完整逐字稿素材"
        return (text.split(marker, 1)[0].strip() if marker in text else text.strip())
    except Exception:
        return ""


SUBMISSION_MIN_CHARS = 1200      # 連結類投稿：要有真正抓到的內文
SUBMISSION_MIN_CHARS_SHORT = 250  # 截圖、主編直接貼的文字：字本來就少，內容就是素材本身
SUBMISSION_MIN_OWN_VIEW = 200     # 「我的想法」寫夠多，素材少也照寫


def submission_material_gate(material: str, own_view: str, *, source_url: str = "", shot_chars: int = -1):
    """主編投稿的素材夠不夠寫。夠就回 None；不夠回要通知主編的一句話。

    2026-11-12：三支 YouTube 都沒逐字稿，寫手只看得到一句投稿說明，寫出「逐字稿沒送到我停筆」還過了稽核，
    所以連結類要 1,200 字。2026-12-14：主編直接貼了 1,097 字的文字也被這關擋掉，還收到「影片沒字幕、網頁擋爬蟲」
    這種不相干的理由——直接貼的文字不會有「沒抓到」的問題，門檻跟截圖一樣用 250 字。
    """
    pasted = str(source_url or "").startswith("manual-text://")
    need = SUBMISSION_MIN_CHARS_SHORT if (pasted or shot_chars >= 0) else SUBMISSION_MIN_CHARS
    if len(material or "") >= need or len(own_view or "") >= SUBMISSION_MIN_OWN_VIEW:
        return None
    if pasted:
        return (f"貼的文字太短（只有 {len(material or '')} 字），這篇沒有寫。"
                "請多貼一點，或在「我的想法」多寫幾句。")
    return (f"投稿素材沒抓到內容（只有 {len(material or '')} 字），這篇沒有寫。"
            "多半是影片沒有字幕、也轉錄失敗，或網頁擋爬蟲。請改貼文字，或在「我的想法」多寫一點。")


def _load_bundle_transcript(path: str, limit: int = 60000) -> str:
    """素材包裡「完整逐字稿素材」那一段。Hsin選觀點要靠它寫：2026-11-13 硅谷101 那支
    抓到 31,411 字字幕，卻因為只疊精華（1,108 字的連結與人名）被判成「沒抓到內容」。
    抓取失敗的佔位字（以「(」開頭）不算逐字稿。"""
    try:
        text = Path(path).read_text(encoding="utf-8")
    except Exception:
        return ""
    marker = "## 完整逐字稿素材"
    if marker not in text:
        return ""
    body = text.split(marker, 1)[1].strip()
    real = re.sub(r"^#{2,4} .*$|^\s*[(（][^\n]{0,200}$", "", body, flags=re.M).strip()
    if len(real) < 500:
        return ""
    return body[:limit]


# 2026-08-09：延伸研究區塊原本原封不動印出搜尋結果，實測一篇亞當·斯密的文章
# 十個「來源」裡混進兩個 NSFW subreddit 聚合站、一個俄文影片下載站、
# 兩個工具首頁（bolt.new、elicit.com）與一篇無關的 n8n 教學——只有一個真的相關。
# 這些會跟著文章發給訂閱者，所以把關必須在寫入前做，不能靠人工事後刪。
_SOURCE_DENY_SUBSTRINGS = (
    "nsfw", "porn", "xxx", "adult", "onlyfans", "escort",
    "reddtastic", "snapwc", "bang.com",
    "cloudfront.net", "鸡巴", "雞巴", "网红", "成人", "色情", "av女優", "约炮", "約炮",
)
# 工具首頁與內容農場：搜尋引擎常把它們當結果回傳，但它們不是可引用的來源。
_SOURCE_DENY_HOSTS = (
    "bolt.new", "elicit.com", "redditinc.com", "reddit.com",
    "pixnet.net", "blogspot.com", "medium.com/@",
)


def _citable_source(url: str, title: str) -> bool:
    """延伸研究只收得住的來源。寧可少列，不可列錯。

    三道關：① 明確的成人／垃圾站黑名單；② 工具首頁與內容農場；
    ③ 裸網域首頁（沒有路徑）——那是入口，不是可查證的具體資料。
    """
    lowered = f"{url} {title}".lower()
    if any(bad in lowered for bad in _SOURCE_DENY_SUBSTRINGS):
        return False
    try:
        from urllib.parse import urlparse
        parsed = urlparse(url)
    except Exception:
        return False
    host = (parsed.hostname or "").lower()
    if any(bad in host or bad in url.lower() for bad in _SOURCE_DENY_HOSTS):
        return False
    # 裸首頁（/ 或空路徑）不算來源：讀者點過去看不到本文引用的那份資料。
    if parsed.path.strip("/") == "":
        return False
    return True


# 專欄自述（與 fb_follow.COLUMN_DESC 同一套文案，test 守著兩邊一致）。
COLUMN_INTRO = {
    "智取未來": "把 AI 真的用進工作的方法、導入與工程實戰",
    "賺錢有道": "一個週末拆解一家公司的商業模式，看它靠什麼賺、被誰卡住、弱點在哪",
    "吹牛免稅": "替你挑出 3 小時頂尖對談裡最值得想的 5 分鐘，查證過、附上延伸觀點",
    "Hsin選觀點": "主編有感而發的題材，最有個人立場的一篇",
}


def _link_text(text, limit: int) -> str:
    return re.sub(r"\s+", " ", str(text or "")).replace("[", "（").replace("]", "）").strip()[:limit]


# 「誰分享的」追蹤碼：拿掉不影響連結，留著等於公開分享的人
_SHARE_CODE = re.compile(r"utm_\w+|fbclid|gclid|igsh(?:id)?|mc_eid")
_YOUTUBE_HOSTS = {"youtu.be", "youtube.com", "www.youtube.com", "m.youtube.com"}


def _reader_url(url) -> str:
    """印給讀者看的網址；不是網頁就回空字串（投稿沒貼網址時，入庫用 manual-text:// 假網址佔位）。"""
    url = str(url or "").strip()
    if not re.fullmatch(r"https?://\S+", url, re.I):
        return ""
    try:
        parts = urlsplit(url)
        host = (parts.hostname or "").lower()
    except ValueError:
        return ""
    pairs = parse_qsl(parts.query, keep_blank_values=True)
    kept = [(k, v) for k, v in pairs if not _SHARE_CODE.fullmatch(k)
            and not (host in _YOUTUBE_HOSTS and k in {"si", "feature", "pp"})]
    return url if len(kept) == len(pairs) else urlunsplit(parts._replace(query=urlencode(kept)))


def _main_source(title, url, reports=None) -> tuple[str, str]:
    """文章的「本篇根據／主來源」：（標題, 網址），沒有就回兩個空字串。

    主編投稿可以只錄音、貼文字或給截圖。那種投稿的標題是素材第一行，可能是錄音的檔案編號，
    也可能是他寫給我們的話，網址也是假的——2026-12-23 發布前才發現這兩樣都印在文章開頭和文末。
    主編同意的規則：有附影片（或網頁）就列它，什麼連結都沒有就不印這行。"""
    if _reader_url(url):
        return str(title or ""), _reader_url(url)
    if url:
        for r in reports or []:
            if r.get("own") and _reader_url(r.get("url")):
                return re.sub(r"^🎥\s*", "", str(r.get("title") or "")), _reader_url(r["url"])
    return "", ""


def _with_attached(reports: list, attached: list) -> list:
    """把主編附的連結併進來源清單：素材包已經有的不重複（那邊的標題較準），他附的排在自動查到的前面。"""
    from substack_radar.fb_follow import _canonical_source
    own = [r for r in reports if r.get("own")]
    have = {_canonical_source(str(r.get("url") or "")) for r in own}
    own += [r for r in attached if _canonical_source(r["url"]) not in have]
    return own + [r for r in reports if not r.get("own")]


def _column_header(title: str, *, source_title=None, source_url=None, series_part=None) -> str:
    """文章最上方一行：專欄是什麼＋這篇根據什麼（2026-10-17，對標曼報 Pro 每篇開頭的
    專欄說明與「重點參考資料」）。讀者第一眼就知道這篇替他濾了什麼、可信度從哪來；
    完整來源清單仍放文末，不把開頭塞滿。"""
    column = next((c for c in COLUMN_INTRO if str(title or "").endswith(f"｜{c}")), None)
    if not column:
        return ""
    label = {1: f"{column}｜週末拆解上篇", 2: f"{column}｜週末拆解下篇"}.get(series_part, column)
    line = f"> **{label}**｜{COLUMN_INTRO[column]}。" if label == column else f"> **{label}**　{COLUMN_INTRO[column]}。"
    source_url = _reader_url(source_url)
    if source_url and source_title:
        # 標題裡的換行、方括號會把連結弄壞（2026-11-11 投稿說明被當標題、含換行就跑版）
        line += f"本篇根據：[{_link_text(source_title, 60)}]({source_url})"
    out = line + "\n\n"
    if series_part == 2:
        prev_title, prev_url = _series_prev_post()
        if prev_url:
            # 寫手常忘了附上篇連結（2026-10-18 嬌生下篇），由程式固定加在第一行下面
            out += f"**👈 還沒看上篇？**[{strip_column_label(prev_title)}]({prev_url})\n\n"
    return out


def _series_prev_post(today: date | None = None) -> tuple[str, str]:
    """昨天發布的那篇（週末系列上篇）的標題與網址；沒有就回空字串。"""
    yesterday = ((today or date.today()) - timedelta(days=1)).isoformat()
    try:
        entry = json.loads((_REPO_ROOT / "data" / "substack_drafts" / ".daily_published.json")
                           .read_text(encoding="utf-8")).get(yesterday) or {}
    except Exception:
        return "", ""
    return str(entry.get("title") or ""), str(entry.get("post_url") or "")


# 2026-11-06：黑名單又漏了——〈弗洛勒斯島哈比人〉寄出時延伸研究 9 條全是無關結果，
# 含一個掛在 cloudfront 的色情站、搬家公司、BuzzFeed。黑名單永遠追不上新垃圾站，
# 改成「跟文章有關才列」：來源標題裡至少要有一個關鍵詞真的出現在文章裡。
_STOP_TOKENS = {
    "the", "and", "for", "with", "that", "this", "from", "what", "your", "about", "news",
    "today", "learned", "blog", "article", "video", "comments", "official",
    "我們", "你的", "什麼", "怎麼", "如何", "一個", "這個", "可以", "哪些", "方向",
}


def _key_tokens(text: str) -> set:
    """英文取 ≥5 字母的詞（含數字的專有名詞 ≥3），中文取兩字詞片段。"""
    import re as _re
    low = str(text or "").lower()
    words = {w for w in _re.findall(r"[a-z][a-z0-9\-]{4,}|[a-z0-9]*\d[a-z0-9]*[a-z][a-z0-9]*", low)}
    # 短的專有名詞（Musk、Elon、AMD、TSMC）：標題裡大寫開頭 ≥4 字母，或全大寫 ≥3 字母
    words |= {w.lower() for w in _re.findall(r"\b(?:[A-Z][a-z]{3,}|[A-Z]{3,})\b", str(text or ""))}
    cjk = set()
    for run in _re.findall(r"[\u4e00-\u9fff]{2,}", low):
        cjk.update(run[i:i + 2] for i in range(len(run) - 1))
    return {t for t in words | cjk if t not in _STOP_TOKENS}


def _echo_tokens(source_title: str) -> set:
    """主來源標題的詞（簡繁兩種寫法）。延伸研究是拿主來源標題去搜的，結果標題裡跟它重複的詞
    一定也在文章裡，不代表相關——2026-11-14「大阪通天閣・新世界商店街」就是靠「新世界」混進來。"""
    if not source_title:
        return set()
    toks = _key_tokens(source_title)
    try:
        import opencc
        toks |= _key_tokens(opencc.OpenCC("s2tw").convert(source_title))
        toks |= _key_tokens(opencc.OpenCC("t2s").convert(source_title))
    except Exception:
        pass
    return toks


def _relevant_source(title: str, url: str, article: str, source_title: str = "") -> bool:
    if not article:
        return True
    if any("\u0400" <= ch <= "\u04ff" for ch in title):   # 讀者看不懂的俄文／烏克蘭文站
        return False
    probe = _key_tokens(title) or _key_tokens(url.rsplit("/", 1)[-1].replace("-", " "))
    probe -= _echo_tokens(source_title)
    art = str(article)
    for intro in COLUMN_INTRO.values():   # 專欄自述（「頂尖對談」）不算文章內容
        art = art.replace(intro, "")
    art = art.lower()
    hits = [t for t in probe if t in art]
    en = [t for t in hits if t.isascii()]
    zh = len(hits) - len(en)
    # 英文：一個 ≥5 字母的詞或兩個詞；中文兩字片段容易撞到（「頂尖對決」撞「頂尖對談」），要 3 個
    return bool(any(len(t) >= 5 for t in en) or len(en) >= 2 or zh >= 3 or (en and zh >= 2))


def _sources_block(*, source_title=None, source_url=None, reports=None, article: str = "") -> str:
    """Reader-facing source ledger, placed after the article to reduce front-load."""
    from substack_radar.fb_follow import _canonical_source
    reports = reports or []
    source_url = _reader_url(source_url)
    # 已經列成主來源的那支影片，延伸研究不再列一次
    rep_links, seen = [], {_canonical_source(source_url)} if source_url else set()
    for r in reports:
        u = _reader_url(r.get("url"))
        if not u or _canonical_source(u) in seen:
            continue
        if not _citable_source(u, r.get("title") or ""):
            continue
        # own 是主編投稿附的影片或網頁（素材包的一手源），一定相關
        if not r.get("own") and not _relevant_source(r.get("title") or "", u, article, source_title or ""):
            print(f"[Sources] ⏭️ 跟文章無關，不列：{(r.get('title') or u)[:50]}")
            continue
        seen.add(_canonical_source(u))
        rep_links.append(f"[{(r.get('title') or u)[:80]}]({u})")
    if not source_url and not rep_links:
        return ""
    block = ["---", "", "### 📚 本文取材", "", "公開來源，可點擊查證。"]
    if source_url:
        block.append(f"- **主來源**：[{_link_text(source_title or '原始來源', 80)}]({source_url})")
    if rep_links:
        block.extend(("", f"**延伸研究**（{len(rep_links)} 源）"))
        block.extend(f"{index}. {link}" for index, link in enumerate(rep_links, 1))
    return "\n".join(block) + "\n\n"


async def run(args: argparse.Namespace) -> int:
    """Outer wrapper catches any unexpected failure and routes to notify.

    Normal flow returns 0 on success, non-zero exit codes on specific
    failure modes (LLM, source-pick, etc.). Each documented failure
    point notifies before returning.
    """
    try:
        return await _run_inner(args)
    except Exception as exc:
        import traceback as _tb
        tb_short = "\n".join(_tb.format_exc().splitlines()[-30:])
        try:
            from src.notify import notify_substack_failure
            notify_substack_failure(
                mode=args.mode,
                error_msg=f"{type(exc).__name__}: {exc}",
                traceback_short=tb_short,
                extra_context={"unexpected_exception": True},
            )
        except Exception as notify_exc:
            print(f"[notify] ❌ failure-path notify itself failed: {notify_exc}")
        raise


# ---------------------------------------------------------------------------
# Inline Image Generation (2026-06-01 Hsin directive)
# ---------------------------------------------------------------------------

async def _run_inner(args: argparse.Namespace) -> int:
    today = date.today().isoformat()
    if getattr(args, "column", None) == "ai":
        os.environ["SUBSTACK_COLUMN"] = "ai"     # composer 據此換 AI 寫作框架
    else:
        os.environ.pop("SUBSTACK_COLUMN", None)
    # 寫稿紀錄用：這一輪所有模型呼叫都記在同一個 run 底下（logs/writing/，2026-10-18）
    from src import run_log as _run_log
    _article_timer = _run_log.Timer()
    os.environ["NEWS_RADAR_RUN"] = (f"{datetime.now():%Y-%m-%d %H:%M} {args.mode}"
                                    f"{'/ai' if getattr(args, 'column', None) == 'ai' else ''}")
    source_fin_data = None   # company 模式的財報事實，最後畫趨勢圖用
    mode: str = args.mode

    if not args.no_draft and substack_auth_blocked():
        print("[Substack] 🛑 Substack 登入失效中（cookie 尚未更新），這一輪不寫稿，"
              "避免寫完推不上去又空燒 AI 額度。更新：bash scripts/update_substack_cookie.sh")
        return EXIT_SUBSTACK_AUTH_BLOCKED

    remote_required = bool(
        getattr(args, "require_substack_draft", False)
        or getattr(args, "publish_now", False)
    )
    if remote_required:
        missing = []
        if args.no_draft:
            missing.append("--no-draft conflicts with --require-substack-draft")
        if os.getenv("SUBSTACK_AUTO_DRAFT") != "1":
            missing.append("SUBSTACK_AUTO_DRAFT=1")
        if not os.getenv("SUBSTACK_COOKIES_STRING"):
            missing.append("SUBSTACK_COOKIES_STRING")
        if not os.getenv("SUBSTACK_PUBLICATION_URL"):
            missing.append("SUBSTACK_PUBLICATION_URL")
        if missing:
            print(
                "[Substack] ❌ remote Substack write is required but preflight failed: "
                + ", ".join(missing)
            )
            return 5

    # Import notify lazily so missing src/notify.py (unlikely) doesn't break the
    # pipeline. Wrap every notify call in try/except inside the helper itself.
    try:
        from src.notify import notify_substack_failure, notify_substack_success
    except Exception:
        notify_substack_failure = lambda **kw: None  # type: ignore[assignment]
        notify_substack_success = lambda **kw: None  # type: ignore[assignment]

    # 0) Optional token-free inspiration harvest (--harvest). launchd jobs pass it
    # so each slot writes from freshly-harvested material instead of paid web
    # research. Never fatal — a stale pool is better than no draft.
    if getattr(args, "harvest", False):
        try:
            if mode == "podcast":
                # podcast slot harvests its OWN pool (long-form interview channels)
                # into feed_name='YouTube Podcast'; no RSS / general-YT needed here.
                # AI 專欄（--column ai）收自己的來源池 'YouTube AI'，兩個專欄不搶同一集。
                from substack_radar.youtube_transcripts import (
                    harvest_youtube_transcripts,
                    PODCAST_SOURCES_PATH,
                )

                _is_ai = getattr(args, "column", None) == "ai"
                await asyncio.to_thread(
                    harvest_youtube_transcripts,
                    sources_path=AI_SOURCES_PATH if _is_ai else PODCAST_SOURCES_PATH,
                    feed_name="YouTube AI" if _is_ai else "YouTube Podcast",
                    tags=["youtube", "video", "podcast"] + (["ai"] if _is_ai else []),
                    min_chars=3000,        # an interview, not a clip
                    global_budget_s=510,   # 2026-09-19：來源 34→40，按比例放寬（新來源排在最後，最先被截掉）
                )
            else:
                from substack_radar.harvest_inspiration import _run as _harvest_run
                import argparse as _ap

                await _harvest_run(_ap.Namespace(no_youtube=args.no_youtube, dry_run=False))
        except Exception as exc:
            print(f"[Harvest] ⚠️ pre-compose harvest failed (continuing): {exc}")

    # 1) Pick source
    # --source-file works for BOTH morning & evening (2026-05-30): write from a
    # first-hand document (e.g. an earnings-call transcript) regardless of slot.
    # This is the recommended path for "巨人之聲"-style first-hand深度文.
    if args.source_file:
        sf = Path(args.source_file).expanduser().resolve()
        if not sf.exists():
            print(f"[ERROR] --source-file not found: {sf}")
            return 4
        raw_content = sf.read_text(encoding="utf-8")
        # Title resolution: --topic > first markdown H1 > filename stem.
        if args.topic:
            raw_title = args.topic
        else:
            first_h1 = next(
                (ln[2:].strip() for ln in raw_content.splitlines() if ln.startswith("# ")),
                None,
            )
            raw_title = first_h1 or sf.stem.replace("_", " ").replace("-", " ")
        topic_category = args.topic_category or "other"
        source = {
            "title": raw_title,
            "topic_category": topic_category,
            "source_file": str(sf),
            "source_bytes": sf.stat().st_size,
        }
        print(f"[Source] --source-file {sf.name} ({sf.stat().st_size} bytes) [mode={mode}]")
    elif mode == "morning":
        # morning: top item from the deterministic pool scorer (same as evening),
        # or --news-id to pin a specific row.
        pick = pick_morning_news(news_id=args.news_id)
        if pick is None:
            print("[ERROR] No suitable morning source in the harvested pool (last 3 days).")
            notify_substack_failure(
                mode=mode,
                error_msg="No suitable morning source in harvested pool (last 3 days)",
                extra_context={
                    "likely_cause": "inspiration pool empty — harvester hasn't run, or all recent items already used",
                    "fix_hint": ".venv/bin/python tools/substack_harvest_inspiration.py  (or run compose with --harvest)",
                },
            )
            return 2
        news_id, raw_title, raw_content, topic_category = pick
        # 主編親自投稿（Hsin選觀點，2026-11-13）：投稿說明只給寫手看，從素材裡拿掉；
        # 換成 Hsin 的寫作框架（素材當引子、原創延伸，不是翻譯或摘要）。
        from substack_radar.hsin_brief import extract as _extract_brief, writer_mandate as _mandate
        _brief, raw_content = _extract_brief(raw_content)
        from substack_radar.screenshots import resolve as _resolve_shots
        raw_content, _shot_chars = _resolve_shots(raw_content)      # 截圖投稿：圖 → 文字
        from substack_radar.audio_submission import resolve as _resolve_audio
        raw_content, _brief, _audio_chars = _resolve_audio(raw_content, _brief)   # 錄音投稿：聲音 → 文字
        if _is_user_submission(news_id):
            os.environ["SUBSTACK_COLUMN"] = "hsin"
            args.editorial_note = "\n".join(x for x in ((args.editorial_note or "").strip(), _mandate(_brief)) if x)
            print(f"[Hsin] 主編投稿：角度={(_brief.get('angle') or '（未填）')[:40]!r} "
                  f"想法={len(_brief.get('view') or '')} 字")
        source = {
            "id": news_id,
            "title": raw_title,
            "topic_category": topic_category,
        }
    elif mode == "podcast":
        # podcast: longest fresh, unused interview from the dedicated pool.
        # --column ai：從 AI 來源池挑，偏好導入實戰／工程／晶片／治理題材。
        _is_ai = getattr(args, "column", None) == "ai"
        pick = (pick_podcast_interview(feed_name="YouTube AI", prefer=AI_TOPIC_BOOST)
                if _is_ai else pick_podcast_interview())
        if pick is None:
            print("[ERROR] No suitable podcast interview in the harvested pool (last 7 days).")
            notify_substack_failure(
                mode=mode,
                error_msg="No suitable podcast interview in pool (last 7 days)",
                extra_context={
                    "likely_cause": "podcast pool empty — noon harvest hasn't run, all episodes used, or none had subtitles",
                    "fix_hint": ".venv/bin/python -m substack_radar.youtube_transcripts (podcast sources)",
                },
            )
            return 2
        news_id, raw_title, raw_content, topic_category = pick
        source = {
            "id": news_id,
            "title": raw_title,
            "topic_category": topic_category,
            "via": "ai_pool" if _is_ai else "podcast_pool",
            **({"column": "ai"} if _is_ai else {}),
        }
        # 選題時寫下的「台灣讀者的問題」（2026-11-20）：交給調研（多查一條台灣的樣子）與寫手（從這個問題起手），
        # 也記進 metadata，每週報表才能對照「過關的題目是不是真的比較多人看」。
        _pm = (LAST_PICK_META.get("by_id") or {}).get(news_id) or {}
        source["tw_gate"] = LAST_PICK_META.get("gate", "skipped")
        if _pm.get("tw_question"):
            source["reader_question"] = _pm["tw_question"]
            source["tw_score"] = _pm.get("tw_score")
            args.editorial_note = "\n".join(
                x for x in ((args.editorial_note or "").strip(), _reader_question_mandate(_pm["tw_question"])) if x)
            print(f"[EditorPick] 台灣讀者的問題：{_pm['tw_question']}")
    elif mode == "company":
        # 每週公司營運分析（週日 09:00）。第一階段只讀 yfinance
        # 財報事實；消化後再依證據缺口搜 5–10 個延伸來源。
        ticker = _resolve_company_ticker(args)
        if not ticker:
            print("[ERROR] company mode 需要 ticker（--ticker / .company_next / watchlist）。")
            return 2
        # 幣圈走同一個 company 模式（賺錢有道），只是事實表換一份：BTC/ETH 沒有
        # 營收毛利 EPS，硬跑 yfinance 財報會拿到一份幾乎空白的表，然後寫手就會
        # 自己「補」——那正是四道閘門在防的事。crypto_facts 同介面，其餘全沿用。
        _crypto = ticker.upper().replace("-USD", "").strip()
        if _crypto in ("BTC", "ETH"):
            from substack_radar.crypto_facts import fetch_crypto
            print(f"[Company] {_crypto} → 抓市場與鏈上事實（CoinMetrics／CoinGecko）…")
            fin_data, fin_md = fetch_crypto(_crypto)
        else:
            from substack_radar.company_financials import fetch_financials
            print(f"[Company] {ticker} → 先抓 yfinance 財報事實…")
            fin_data, fin_md = fetch_financials(ticker)
        raw_title = fin_data.get("name") or fin_data.get("symbol") or ticker
        source_fin_data = fin_data          # 畫財報趨勢圖用（2026-10-17）
        if fin_data.get("symbol") in ("BTC", "ETH"):
            topic_category = "crypto"
        else:
            topic_category = "tw_stocks" if ".TW" in ticker.upper() else "us_stocks"
        series_part = company_series_part()
        raw_content = fin_md + company_series_brief(series_part)
        if series_part:
            print(f"[Company] 週末系列{'上' if series_part == 1 else '下'}篇")
        source = {
            "id": None,
            "title": raw_title,
            "topic_category": topic_category,
            "via": f"company:{ticker}",
            "ticker": ticker,
            "series_part": series_part,
        }
        # 台灣讀者的切入點（2026-11-20 主編：主題不變，從台灣讀者切入）。公司文沒有選題評審，
        # 問題用固定句型；調研會多查一條這家公司跟台灣的關係，寫手照這個方向開場。幣圈不套。
        if topic_category != "crypto":
            from substack_radar.company_financials import _TITLE_ALIASES
            _zh = next((a for a in _TITLE_ALIASES.get(ticker.upper().split(".")[0], ())
                        if re.search(r"[\u4e00-\u9fff]", a)), "")
            _subject = _zh or re.sub(r",?\s*(Inc\.?|Corporation|Corp\.?|Company \(The\)|Company|Ltd\.?)$", "",
                                     (raw_title or ticker).strip()) or ticker
            source["reader_question"] = f"台灣讀者為什麼要在意{_subject}？"
            args.editorial_note = "\n".join(x for x in ((args.editorial_note or "").strip(), (
                "開場前先回答：台灣讀者為什麼要在意這家公司？例如台灣供應鏈有沒有它的訂單、台灣人用不用得到它的產品、"
                "台股有沒有同類公司可以對照。研究資料裡有台灣的事實就從這裡起手；沒有就用讀者處境的假設情境，"
                "不要自己補數字或事件，連不自然就不要硬套。")) if x)
        # 文件組（2026-11-21 週末旗艦）：美國公司直接讀 SEC 一手文件，交回程式驗證過的證據卡；
        # 年度數字同時當隱藏抽查的標準答案。依申報文件快取，週日下篇直接重用。
        if topic_category == "us_stocks" and os.getenv("SUBSTACK_FILINGS_DESK", "1") == "1":
            try:
                from substack_radar import filings_desk
                _pack = filings_desk.build_pack(ticker, source.get("reader_question") or "")
                if _pack:
                    raw_content += filings_desk.pack_md(_pack)
                    source["sec_truth"] = _pack.truth
                    source["filings"] = _pack.filings
                    source["filings_cards"] = len(_pack.cards)
                    _FILINGS_SOURCES[:] = filings_desk.as_research_sources(_pack)
            except Exception as exc:
                print(f"[Filings] ⚠️ 文件組失敗，照舊只用網路調研：{type(exc).__name__}: {str(exc)[:120]}")
        # 台股文件組（2026-11-21）：證交所／櫃買中心公開資料，零 token；truth 帶台幣供隱藏抽查。
        if topic_category == "tw_stocks" and os.getenv("SUBSTACK_FILINGS_DESK", "1") == "1":
            try:
                from substack_radar import tw_filings
                _twp = tw_filings.build_pack(ticker)
                if _twp:
                    raw_content += tw_filings.pack_md(_twp)
                    source["sec_truth"] = _twp.truth
                    source["filings"] = _twp.filings
                    _FILINGS_SOURCES[:] = tw_filings.as_research_sources(_twp)
            except Exception as exc:
                print(f"[TWFilings] ⚠️ 台股文件組失敗，照舊只用網路調研：{type(exc).__name__}: {str(exc)[:120]}")
        # 調研小組（2026-11-21）：聲音組／反方組／時間線組，程式驗證過的卡才給寫手；依週次快取，週日下篇重用。
        if topic_category != "crypto" and os.getenv("SUBSTACK_RESEARCH_TEAMS", "1") == "1":
            try:
                from substack_radar import research_teams
                _subj = re.sub(r",?\s*(Inc\.?|Corporation|Corp\.?|Company|Ltd\.?|Holdings)$", "",
                               (raw_title or ticker).strip()) or ticker
                _teams = research_teams.run_teams(_subj)
                raw_content += "\n\n" + research_teams.teams_md(_teams)
                source["teams"] = {k: {"met": r.met, "cards": len(r.cards)} for k, r in _teams.items()}
                _FILINGS_SOURCES.extend(research_teams.as_research_sources(_teams)[:4])   # 研究包上限 10，留位置給網路調研
                print("[Teams] " + "、".join(f"{k} {len(r.cards)} 張{'✓' if r.met else '（不足）'}" for k, r in _teams.items()))
            except Exception as exc:
                print(f"[Teams] ⚠️ 調研小組失敗，照舊：{type(exc).__name__}: {str(exc)[:120]}")
        # 週末旗艦寫稿用 agy 上最強的 Gemini（信哥 2026-11-21：Gemini 系優先，依任務適配）。
        # AGY_MODEL 每次組模型鏈時讀環境，會排到鏈首；不可用時照常往下備援。
        _flagship = os.getenv("SUBSTACK_FLAGSHIP_AGY_MODEL", "Gemini Neon (XHigh)").strip()
        if _flagship:
            os.environ["AGY_MODEL"] = _flagship
            print(f"[Company] 週末旗艦：寫手改用 agy {_flagship}")
    else:
        # Evening (no --source-file): harvested inspiration pool (token-free,
        # ranked) → yaml round-robin fallback. --topic override always wins.
        insp = pick_evening_inspiration() if not args.topic else None
        if insp is not None:
            news_id, raw_title, raw_content, topic_category = insp
            if args.topic_category:
                topic_category = args.topic_category
            source = {
                "id": news_id,
                "title": raw_title,
                "topic_category": topic_category,
                "via": "inspiration_pool",
            }
        else:
            raw_title, raw_content, topic_category = pick_evening_topic(args.topic)
            if args.topic_category:
                topic_category = args.topic_category  # explicit override wins
            source = {
                "title": raw_title,
                "topic_category": topic_category,
            }
    print(f"[Source] mode={mode} title={raw_title!r} topic={topic_category}")
    primary_content = raw_content or ""

    # 來源區塊用：主來源網址 + 引用到的書面報告（給 Article_Substack.md 最上面那塊）。
    used_reports: list = []
    source_url = None
    if mode == "company":
        # 公開、可點擊的主來源。實際取值仍由 yfinance client 完成。
        ticker_for_url = source.get("ticker") or ""
        source_url = f"https://finance.yahoo.com/quote/{ticker_for_url}/financials/"
    _sid = source.get("id")
    if _sid:
        try:
            import sqlite3 as _sq
            _cx = _sq.connect(str(NEWS_DB_PATH))
            _row = _cx.execute("SELECT url FROM news_items WHERE id=?", (_sid,)).fetchone()
            _cx.close()
            source_url = _row[0] if _row and _row[0] else None
        except Exception:
            source_url = None

    # 1b) 深度素材包：有 --bundle 就把其精華疊進素材並自動升到 Weekly profile。
    if getattr(args, "bundle", None):
        bundle_extra = _load_bundle_curated(args.bundle)
        if bundle_extra:
            if mode not in {"podcast", "company"}:
                raw_content = (raw_content or "") + (
                    "\n\n===== 深度素材包（多源綜合用）=====\n"
                    + bundle_extra
                )
                print(f"[Bundle] 疊入深度素材包 {Path(args.bundle).name}（+{len(bundle_extra):,} 字元）")
                if os.getenv("SUBSTACK_COLUMN") == "hsin":
                    _tx = _load_bundle_transcript(args.bundle)
                    if _tx:
                        # 有逐字稿了，「無字幕」的佔位說明拿掉，免得稽核看到兩種說法
                        raw_content = re.sub(r"[（(]無字幕[^）)]*[）)]", "", raw_content)
                        raw_content += "\n\n===== 影片逐字稿（素材，不是要你轉述）=====\n" + _tx
                        print(f"[Bundle] 疊入逐字稿（+{len(_tx):,} 字元）")
            else:
                print(
                    f"[Bundle] {Path(args.bundle).name} 僅當延伸來源種子；"
                    "階段一仍只消化當次主來源"
                )
            # 來源引用：素材包的影音一手源 + 書面深度報告都納入來源區塊
            try:
                import json as _json
                _bj = Path(args.bundle).with_suffix(".json")
                if _bj.exists():
                    _bd = _json.loads(_bj.read_text(encoding="utf-8"))
                    for _s in _bd.get("sources", []):
                        if _s.get("url"):
                            used_reports.append({"title": "🎥 " + (_s.get("title") or ""),
                                                 "url": _s["url"], "quality": True, "own": True})
                    used_reports += _bd.get("reports", [])
            except Exception:
                pass
        else:
            print(f"[Bundle] ⚠️ 找不到或讀不到素材包：{args.bundle}")

    # 1b-2) 主編投稿但素材沒抓到（2026-11-12：三支 YouTube 都沒逐字稿，寫手只看得到一句投稿說明，
    # 其中一篇寫成「7,307 字逐字稿沒送到我停筆」還過了稽核）。沒有素材就不寫，通知主編。
    if os.getenv("SUBSTACK_COLUMN") == "hsin":
        if str(source_url or "").startswith("manual-text://"):
            from substack_radar.link_material import attached as _attached, resolve as _resolve_links
            raw_content, _ = _resolve_links(raw_content)
            used_reports = _with_attached(used_reports, _attached(primary_content, raw_content))
        _material = re.sub(r"（無字幕[^）]*）|## 種子來源\n\S+|^#.*$", "", raw_content or "", flags=re.M).strip()
        msg = submission_material_gate(
            _material, (locals().get("_brief") or {}).get("view") or "",
            source_url=source_url or "", shot_chars=locals().get("_shot_chars", -1))
        if msg:
            print(f"[Hsin] 🛑 {msg}")
            notify_substack_failure(mode="Hsin選觀點", error_msg=msg,
                                    extra_context={"來源": raw_title, "網址": source_url or ""})
            return EXIT_NO_MATERIAL

    # 1c) Deep modes are deliberately two-pass.  First digest only the primary
    # source; then use its evidence gaps to collect 5–10 readable external sources.
    profile = resolve_editorial_profile(
        mode,
        override=getattr(args, "editorial_profile", "auto"),
        has_deep_bundle=bool(getattr(args, "bundle", None)),
    )
    word_floor, word_cap = word_range_for(profile)
    source["editorial_kind"] = profile.article_kind
    print(
        f"[Compose] editorial_profile={profile.name}/{profile.article_kind} "
        f"words={word_floor}-{word_cap}"
    )
    research_brief = None
    research_sources = []
    social_reach = None
    if mode in {"podcast", "company"}:
        if getattr(args, "no_reports", False):
            error_msg = "深度題型要求 5–10 個延伸來源；--no-reports 不再允許產生假深度稿"
            print(f"[EditorialResearch] ❌ {error_msg}")
            notify_substack_failure(mode=mode, error_msg=error_msg)
            return 6
        print("[EditorialResearch] stage 1/2 消化主來源與定義查證問題…")
        research_brief = await plan_editorial_research(
            title=raw_title,
            content=primary_content,
            mode=mode,  # type: ignore[arg-type]
            topic_category=topic_category,
            editorial_profile=profile.name,
            has_deep_bundle=bool(getattr(args, "bundle", None)),
            editor_brief=(f"台灣讀者會問：「{source['reader_question']}」" if source.get("reader_question") else ""),
        )
        if research_brief is None:
            notify_substack_failure(
                mode=mode,
                error_msg="主來源消化失敗；未進入延伸調研",
                extra_context={"source_title": raw_title},
            )
            return 6
        print("[EditorialResearch] stage 2/2 搜尋並讀取 5–10 個延伸證據源…")
        try:
            research_bundle = await asyncio.to_thread(
                build_research_bundle,
                [*research_brief.research_queries, *company_research_queries(mode, raw_title)],
                primary_url=source_url,
                seed_sources=used_reports,
                subject=raw_title,
                # 公司稿的主來源標題就是公司名 → 用名字判斷相關性（podcast 標題不行）
                subject_is_name=(mode == "company"),
            )
            research_sources = research_bundle.evidence_sources
            social_reach = research_bundle.social_reach
            if mode == "company" and _FILINGS_SOURCES:
                from substack_radar.editorial_research import ResearchSource as _RS, validate_research_sources
                research_sources = validate_research_sources(
                    [_RS.model_validate(s) for s in _FILINGS_SOURCES] + list(research_sources))
                print(f"[Filings] 研究包最前面放了 {len(_FILINGS_SOURCES)} 份 SEC 一手文件")
        except InsufficientResearchError as exc:
            print(f"[EditorialResearch] ❌ {exc}")
            notify_substack_failure(
                mode=mode,
                error_msg=f"延伸調研未達 5 個可用來源：{exc}",
                extra_context={
                    "source_title": raw_title,
                    "research_queries": research_brief.research_queries,
                },
            )
            return EXIT_RESEARCH_SHORT
        used_reports = [source_item.model_dump() for source_item in research_sources]
    elif os.getenv("SUBSTACK_COLUMN") == "hsin" and os.getenv("SUBSTACK_HSIN_RESEARCH", "1") == "1":
        # Hsin選觀點的延伸調研（2026-11-16）。跟上面不同的是：失敗不擋稿——主編投了稿就要有草稿，
        # 查不到足夠資料時退回原本的寫法（只用主編給的素材），並在紀錄裡說清楚。
        try:
            print("[EditorialResearch] Hsin選觀點 1/2：依主編的角度定出要查的問題…")
            research_brief = await plan_editorial_research(
                title=raw_title, content=raw_content or "", mode="hsin", topic_category=topic_category,
                editorial_profile=profile.name, has_deep_bundle=bool(getattr(args, "bundle", None)),
                editor_brief=str(getattr(args, "editorial_note", "") or ""),
            )
            if research_brief is None:
                raise InsufficientResearchError("調研規劃沒有產出")
            print("[EditorialResearch] Hsin選觀點 2/2：搜尋並讀取延伸資料…")
            for _q in research_brief.research_queries:
                print(f"[EditorialResearch]   查：{_q[:70]}")
            research_bundle = await asyncio.to_thread(
                build_research_bundle,
                list(research_brief.research_queries),
                primary_url=source_url,
                seed_sources=[],                      # 素材包自動搜到的連結品質不穩（大阪通天閣那種），不當種子
                subject=research_brief.core_question,
            )
            research_sources = research_bundle.evidence_sources
            social_reach = research_bundle.social_reach
            _own = [r for r in used_reports if r.get("own")]   # 主編投的影片、網頁本身
            used_reports = _own + [source_item.model_dump() for source_item in research_sources]
            print(f"[EditorialResearch] ✅ Hsin選觀點拿到 {len(research_sources)} 份延伸資料")
        except Exception as exc:
            print(f"[EditorialResearch] ⚠️ Hsin選觀點這次沒有延伸資料（{type(exc).__name__}: {str(exc)[:120]}）；"
                  "照舊只用主編給的素材寫")
            research_brief, research_sources, social_reach = None, [], None
        source["research_brief"] = research_brief.model_dump(
            exclude={"generated_by"}
        )
        # excerpt 原本被排除（純粹為了縮小 metadata）。但抓回來的全文摘錄就是
        # 「哪篇文章的哪一段」那份證據本身——沒有它，事後無法查證稿子裡的數字
        # 到底出自哪個來源，證據稽核也就無從做起（2026-08-18 owner 要求）。
        source["research_sources"] = [item.model_dump() for item in research_sources]
        source["research_source_count"] = len(research_sources)
        source["social_reach"] = social_reach.model_dump() if social_reach else None
        print(
            f"[EditorialResearch] ✅ form={research_brief.article_form} "
            f"sources={len(research_sources)} "
            f"social={social_reach.health if social_reach else {}}"
        )

    # FB 粉專版跟 Substack 同一次寫（2026-09-20，省掉另一輪 agy）。
    try:
        from substack_radar.fb_follow import compose_brief
        fb_brief = compose_brief(source, mode)
    except Exception as exc:
        print(f"[FBFollow] ⚠️ FB 區塊略過：{exc}")
        fb_brief = ""

    # 故事組（2026-12-10 主編：陪伴感與思考的摩擦力；每篇自己舉一反三找真實故事）
    story_brief, _stories = "", None
    try:
        from substack_radar import story_team
        _story_q = (getattr(research_brief, "core_question", "") if research_brief else "") \
            or source.get("reader_question") or raw_title
        story_brief, _stories = await asyncio.to_thread(lambda: story_team.brief_for(_story_q, raw_title))
        if _stories is not None:
            source["story_team"] = {"question": _story_q, "cards": len(_stories.cards),
                                    "who": [c.who for c in _stories.cards]}
    except Exception as exc:
        print(f"[StoryTeam] ⚠️ 故事組略過：{exc}")
        story_brief, _stories = "", None

    # 2) Final writer. Deep modes receive the digest/evidence pack, not the full
    # transcript again; Daily modes retain the direct single-pass path.
    draft = await compose_substack_article(
        title=raw_title,
        content=raw_content or "",
        mode=mode,  # type: ignore[arg-type]
        topic_category=topic_category,
        editorial_note=args.editorial_note or "",
        editorial_profile=profile.name,
        has_deep_bundle=bool(getattr(args, "bundle", None)),
        research_brief=research_brief,
        research_sources=research_sources,
        social_reach=social_reach,
        fb_brief=fb_brief,
        story_brief=story_brief,
    )
    if draft is None:
        print("[ERROR] LLM total failure. Aborting.")
        notify_substack_failure(
            mode=mode,
            error_msg="LLM 寫稿失敗（設定的寫手後端皆未成功）",
            extra_context={
                "backends": os.getenv(
                    "SUBSTACK_COMPOSER_BACKEND",
                    "codex_cli,claude_cli",
                ),
                "fix_hint": "check the first configured backend's auth and CLI availability",
                "source_title": raw_title,
            },
        )
        return 3
    _aliases = ()
    if mode == "company" and source.get("ticker"):
        from substack_radar.company_financials import title_aliases
        _aliases = title_aliases(source.get("ticker"), source.get("title") or "")
    draft.title = apply_column_prefix(
        with_series_mark(decolon_title(draft.title, _aliases), source.get("series_part") if mode == "company" else None),
        "ai" if source.get("column") == "ai" else mode, topic_category)
    # 專欄 tag 在這裡就併進 draft.tags，不要等到推送時才加：metadata.json 是從
    # draft.tags 寫的，晚加會讓本機紀錄跟 Substack 上實際掛的 tag 對不起來
    # （2026-08-16 三欄驗收就是這樣抓到的）。push 端仍會再併一次當保險，
    # normalise_tags 會去重，重複無害。
    _column, _ = split_column_prefix(draft.title)
    if _column:
        draft.tags = [_column] + [t for t in (getattr(draft, "tags", None) or []) if t != _column]
    print(f"[Compose] ✅ title={draft.title!r}")

    # 2b) Deterministic mainland-term auto-fix (Optimization B, 2026-05-30).
    # Reader-ready is a data boundary, not a request to the model.  Strip any
    # stale authoring blocks before language polish, audit, file writes, or API.
    original_body = draft.body_markdown
    draft.body_markdown = strip_generated_footer(
        strip_production_instructions(original_body)
    )
    assert_reader_ready_markdown(draft.body_markdown)
    if draft.body_markdown != original_body.strip():
        print("[ReaderReady] removed legacy authoring instructions from body")

    # The 大陸→台灣 lookup table does not ship in the writer prompt; the
    # unambiguous half is enforced here at zero token cost, before audit + writes.
    fixes = autofix_traditional(draft)  # 簡→繁台灣 (OpenCC s2tw) — 最後防線，先跑
    fixes += autofix_mainland_terms(draft)
    fixes += autofix_heading_colons(draft)   # 主題：註解 → 擇一
    fixes += autofix_nominalisation(draft)   # 進行評估 → 評估
    fixes += autofix_dashes(draft)  # 破折號 ×N → 逗號（跳過 deterministic blockquotes）
    fixes += autofix_fillers(draft)  # 正文「其實」只留第一次，其餘自動刪除
    fixes += autofix_cjk_spacing(draft)  # 盤古之白：中英數間補空格 (skip code/quote/URL)
    if fixes:
        print(f"[AutoFix] 🔧 {len(fixes)} 處自動修正：")
        for f in fixes:
            print(f"  - {f}")

    # 3) Audit (remaining ambiguous terms + blacklist still surface as warnings)
    # 公司分析要檢查標題有沒有點名主體；非 company 模式傳空、規則自動退回 15 字。
    _aliases: tuple = ()
    if mode == "company":
        from substack_radar.company_financials import title_aliases
        _fd_now = locals().get("fin_data") or {}
        _aliases = title_aliases(str(locals().get("ticker") or ""),
                                 str(_fd_now.get("name") or ""))
    warnings = audit_substack_draft(draft, profile=profile, subject_aliases=_aliases)
    # 第一稿的文風觀察記進退稿帳本：不退稿，但 lessons 會在下一篇提醒寫手（2026-11-16）
    try:
        for _w in warnings:
            if str(_w).startswith(("[對仗濫用]", "[比較無基準]", "[段落過長]", "[填充詞濫用]",
                                   "[修辭黑名單]", "[收尾 AI 味]", "[破折號濫用]", "[名詞化]")):
                _run_log.log_rejection(round_no=1, source="文風", kind=str(_w)[:60])
    except Exception:
        pass
    if warnings:
        print(f"[Audit] ⚠️ {len(warnings)} warning(s):")
        for w in warnings:
            print(f"  - {w}")
    else:
        print("[Audit] ✅ Clean")

    # 4) Output paths
    slug = _slug_from_title(draft.title)
    folder_name = f"{mode}_{slug}"
    local_dir = LOCAL_BASE / today / folder_name
    local_dir.mkdir(parents=True, exist_ok=True)
    mirror_dir = ONEDRIVE_BASE / today / folder_name

    # 5) Write files
    # 註解區塊搬到開場之後、分析之前（見 move_glossary_after_opening）。模型會把它插在第一次用到
    # 術語的位置，那會把論證切斷（見 move_glossary_to_end）。
    draft.body_markdown = move_glossary_after_opening(draft.body_markdown)

    # 4b) 品質迴圈：確定性閘門 → 稽核 session → 重驗（見 quality_loop）。
    # 放在寫檔之前，所以本機檔案、OneDrive 鏡像與 Substack 草稿拿到的是同一份
    # 修訂後全文。整段以 SUBSTACK_QUALITY_LOOP=0 關閉；任何失敗都保留原文不擋稿。
    if os.getenv("SUBSTACK_QUALITY_LOOP", "1") == "1":
        try:
            from substack_radar.quality_loop import (
                auditor_for, open_domain_audit, run_quality_loop,
            )

            _fd = locals().get("fin_data")
            fact_values = (_crypto_fact_values(_fd)
                           if isinstance(_fd, dict) and _fd.get("symbol") in ("BTC", "ETH")
                           else _company_fact_values(_fd))
            fact_block = locals().get("fin_md") or raw_content or ""
            auditor = auditor_for(getattr(draft, "generated_by", None))
            if os.getenv("SUBSTACK_REVIEW_MODE", "ledger") != "legacy":
                from substack_radar.fact_audit import default_models as _fact_auditors
                print(f"[QualityLoop] 對帳模型 = {'＋'.join(_fact_auditors())}（寫手 = "
                      f"{getattr(draft, 'generated_by', None) or 'unknown'}）")
            else:
                print(f"[QualityLoop] 稽核模型 = {auditor}（寫手 = "
                      f"{getattr(draft, 'generated_by', None) or 'unknown'}）")
            _eval_kwargs = dict(
                fact_values=fact_values,
                has_management_guidance=False,
                # 證據法則要對照抓回來的全文摘錄，才知道數字出自哪一段
                sources=[item.model_dump() for item in (research_sources or [])],
                fact_block=fact_block,
                base_currency=(_fd or {}).get("currency") or "TWD",
            )
            if os.getenv("SUBSTACK_REVIEW_LOOP", "1") == "1":
                # 信哥 2026-10-18：審稿模型逐條給意見 → 退回寫手重寫，最多退稿 3 次；
                # 專業查證也在同一個迴圈裡，改完一定再驗、再退，不會「查證改完沒人修」。
                from substack_radar.quality_loop import run_review_loop

                body, report, _rewrites = run_review_loop(
                    draft.body_markdown, fact_block=fact_block, auditor=auditor, eval_kwargs=_eval_kwargs,
                    word_range=(word_floor, word_cap), writer=str(getattr(draft, "generated_by", "") or ""),
                    source_title=str(raw_title or ""))
                _patches = getattr(report, "patches", 0)
                domain_changed = _rewrites > 0 or _patches > 0
                remaining = list(report.remaining)
                if getattr(report, "auditors", None):
                    # 標實際對帳的模型（原本一律印 agy 的名字，就算它根本沒額度、是別人審的）
                    auditor = "＋".join(report.auditors)
                elif os.getenv("SUBSTACK_REVIEW_MODE", "ledger") != "legacy":
                    auditor = "只有程式檢查（查核模型沒回應）"
                for _u in getattr(report, "unresolved", []) or []:
                    warnings.append(f"[跟素材不符，還沒修] {_u}")
            else:
                body, report = run_quality_loop(draft.body_markdown, model=auditor, **_eval_kwargs)
                body, domain_changed = open_domain_audit(body, fact_block, model=auditor)
                remaining = list(report.remaining)
                if domain_changed:
                    # 領域稽核是最後一個動文字的環節；它改完要再跑一次確定性閘門。
                    from substack_radar.quality_loop import evaluate as _evaluate

                    remaining = _evaluate(body, **_eval_kwargs)
                    print(f"[QualityLoop] 領域稽核後複驗：{len(remaining)} 項違規")
            draft.body_markdown = body
            for _f in autofix_fillers(draft):
                print(f"[AutoFix] 🔧 審稿後清理：{_f}")
            for v in remaining:
                warnings.append(f"[品質迴圈未通過] {v.kind}：{v.detail}")
            if remaining:
                # 信哥 2026-10-19：只寫一輪；退稿重寫 3 次還是不過就留在草稿匣、寄信請他確認，不重寫也不硬發。
                notify_substack_failure(
                    mode=mode,
                    error_msg=(f"「{draft.title}」審稿退稿 {locals().get('_rewrites', '?')} 次後仍有 "
                               f"{len(remaining)} 項沒過，今天不會自動發出，請到 Substack 草稿匣確認"),
                    extra_context={
                        "沒過的項目": [f"{v.kind}：{v.detail}"[:160] for v in remaining[:5]],
                        "接下來": "這篇留在草稿匣；你看過覺得可以，可以手動發布，或改天再說",
                    },
                )
            # 產文路線要同時記寫手與稽核。稿子經過第二個模型改寫之後，
            # 只標寫手就不再是真話——讀者看到的句子有一部分是稽核模型寫的。
            writer = (getattr(draft, "generated_by", None) or "unknown").strip()
            draft.generated_by = (
                f"{writer}｜稽核 {auditor} · 審稿 {report.rounds} 次"
                + ("／整篇重寫 %d 次" % locals().get("_rewrites", 0) if locals().get("_rewrites", 0)
                   else ("／小修 %d 句" % locals().get("_patches", 0) if locals().get("_patches", 0)
                         else ("／有修訂" if domain_changed else "／一次通過"))) +
                f"{'' if report.passed else '（仍有未解違規）'}"
            )
        except Exception as exc:
            print(f"[QualityLoop] ⚠️ 迴圈本身失敗（{type(exc).__name__}: {exc}）；"
                  "保留原文繼續，不因為稽核工具壞掉就掉一篇稿")

    # 標題台＋30 秒看重點（2026-11-06）：正文定稿後才做，標題跟重點都依最終版本。
    # 週末系列的標題由程式標（上）（下），不換。
    key_points: list = []
    if os.getenv("SUBSTACK_HEADLINE_DESK", "1") == "1":
        from substack_radar.headline_desk import polish
        _col, _head = split_column_prefix(draft.title)
        desk = polish(title=_head, subtitle=getattr(draft, "subtitle", "") or "",
                      body=draft.body_markdown, column=_col)
        if desk["title"] and not source.get("series_part") and desk["title"] != _head:
            print(f"[HeadlineDesk] 標題：{_head} → {desk['title']}")
            draft.title = apply_column_prefix(desk["title"], "ai" if source.get("column") == "ai" else mode,
                                              topic_category)
        if desk.get("subtitle"):
            _old_sub = getattr(draft, "subtitle", "") or ""
            print(f"[HeadlineDesk] 副標：{_old_sub} → {desk['subtitle']}")
            draft.subtitle = desk["subtitle"]
        key_points = desk["key_points"]
        # 標題實驗的分組記進 metadata（2026-11-20）。實際上線的標題才算數：系列文、標題台沒換標題時，
        # 用最後那個標題自己判斷屬於哪一組。
        from substack_radar.reader_signals import title_style as _title_style
        source["title_arm"] = desk.get("title_arm")
        source["title_style"] = _title_style(split_column_prefix(draft.title)[1])
        if desk.get("subheads_changed") and os.getenv("SUBSTACK_SUBHEAD_DESK", "1") == "1":
            draft.body_markdown = desk["body"]      # 只換小標那幾行，內文不動
        # 抓大放小（2026-12-19 主編選「路線圖＋粗體」）：沒粗體的那節從原文挑一句加粗，
        # 開場後放「這篇怎麼想的」路線圖。不合格就不放，正文其他字一個都不動。
        if os.getenv("SUBSTACK_ROUTE_MAP", "1") == "1":
            from substack_radar.reading_layer import apply_reading_layer
            draft.body_markdown, _layer = apply_reading_layer(draft.body_markdown, desk)
        if desk.get("note"):
            # Substack Notes 草稿（2026-11-13）：站內是唯一有帶進訂閱的來源，每篇備一則讓主編貼
            (local_dir / "substack_note.txt").write_text(desk["note"] + "\n", encoding="utf-8")
    try:
        from substack_radar import story_team
        used_reports = list(used_reports) + story_team.cited_sources(_stories, draft.body_markdown)
    except Exception as exc:
        print(f"[StoryTeam] ⚠️ 取材沒加上故事來源：{exc}")
    main_title, main_url = _main_source(source.get("title"), source_url, used_reports)
    sources_md = _sources_block(source_title=main_title, source_url=main_url, reports=used_reports,
                                article=draft.body_markdown)
    header_md = _column_header(draft.title, source_title=main_title, source_url=main_url,
                               series_part=source.get("series_part"))
    header_md = with_key_points(header_md, key_points)
    article_md = write_article_substack_md(local_dir, draft, sources_block=sources_md, column_header=header_md)
    # 公司稿附一張財報趨勢圖（2026-10-17，對標曼報 Pro：每篇都有附來源的圖）。畫不出來就照常發。
    _fin = source_fin_data
    if mode == "company" and isinstance(_fin, dict):
        try:
            from substack_radar.company_chart import insert_chart, render_financial_chart
            label = re.split(r"[：:｜]", draft.title, 1)[0].strip() or str(source.get("title") or "")
            chart = render_financial_chart(_fin, local_dir / "chart_financials.png", label)
            if chart:
                article_md.write_text(insert_chart(article_md.read_text(encoding="utf-8"), *chart), encoding="utf-8")
                print(f"[Chart] ✅ 財報趨勢圖已插入：{chart[1][:40]}")
        except Exception as exc:
            print(f"[Chart] ⚠️ 趨勢圖略過（{type(exc).__name__}: {exc}）")
    # 體檢重算（2026-11-16）：原本的警告是對「第一稿」算的，之後審稿改了內文、標題台換了標題，
    # 信裡卻還掛著舊警告——45 篇有 45 篇帶警告，等於沒有警告。這裡對定稿重算一次。
    try:
        _carried = [w for w in warnings if str(w).startswith(("[品質迴圈未通過]", "[跟素材不符"))]
        warnings = _carried + audit_substack_draft(draft, profile=profile, subject_aliases=_aliases)
        from substack_radar.style_gate import refusal_signals
        _refusal = refusal_signals(draft.body_markdown)
        if _refusal:
            # 標成「品質迴圈未通過」：每日發文、FB 跟發都不會挑它
            warnings.append(f"[品質迴圈未通過] 寫手沒拿到能寫的素材，寫成了說明信（{'、'.join(_refusal[:3])}）"
                            "——不要發，查素材為什麼沒送到。")
            print(f"[Audit] 🛑 這篇是說明信，不是文章：{'、'.join(_refusal[:3])}")
        if os.getenv("SUBSTACK_PROBES", "1") == "1":
            # 隱藏抽查（2026-11-21）：寫手不知道會查哪裡；沒過的交給發稿前的糾錯台。
            # 引用抽查每個專欄都跑；年度數字比對只有公司稿（有 SEC 標準答案）才跑。
            from substack_radar.probes import citation_probe, truth_probe
            _probe = truth_probe(draft.body_markdown, source.get("sec_truth") or {})
            _probe += citation_probe(draft.body_markdown)
            warnings += _probe
            print(f"[Probe] 隱藏抽查：{len(_probe)} 處要糾錯" if _probe else "[Probe] 隱藏抽查通過")
    except Exception as exc:
        print(f"[Audit] ⚠️ 定稿體檢重算失敗，沿用第一稿的結果：{exc}")
    write_article_full_md(
        local_dir,
        draft,
        mode=mode,
        editorial_profile=profile.name,
        source=source,
        audit_warnings=warnings,
    )
    write_metadata(local_dir, draft, mode, profile.name, source, warnings)

    # 5a) Deterministic brand footer + Subscribe placeholder.
    append_footer_block(article_md_path=article_md)

    # 5b) Deterministic Substack cover.  The renderer selects its own character
    # and layout from topic/mode; the writer spends no tokens on image prompts.
    cover_path = render_substack_cover(
        title=draft.title,
        subtitle=draft.subtitle,
        topic_category=topic_category or "other",
        output_dir=local_dir,
        source_image_path=None, # Fallback to synth noise
        character=None,
        mode=mode,  # → pick_expression maps 發文類別 → 角色表情
        # topic_category 實測長期是 "other"，選角等於只剩標題可看；模型產的
        # tag（例如 SaaS／aiagent／Canva）才是真的有題材訊號的那一份。
        tags=getattr(draft, "tags", None),
    )
    
    print(f"[Files] wrote {local_dir}")

    # 6) Mirror to OneDrive
    mirror_to_onedrive(local_dir, mirror_dir)

    # 7) Optional Substack draft push, followed by explicit publish-now.
    source_id = source.get("id")
    existing_evidence = _existing_substack_evidence(source_id)
    draft_id: Optional[int | str] = existing_evidence.get("draft_id")
    # 2026-12-01：重寫時若沿用舊草稿，新正文只寫在本機、永遠推不上去（4 篇 Hsin選觀點重寫就這樣白跑）。
    # --fresh-draft 指定「這是重寫」：舊草稿留著不動，推一篇新的；已經發布過的不准，免得同題重複上架。
    if draft_id and getattr(args, "fresh_draft", False):
        if existing_evidence.get("public_url") or existing_evidence.get("post_id"):
            raise SystemExit(f"[Substack] ❌ 這則已發布（{existing_evidence.get('public_url')}），--fresh-draft 不重推")
        print(f"[Substack] 重寫：舊草稿 id={draft_id} 留著不動，推一篇新的")
        draft_id = None
    elif draft_id:
        print(f"[Substack] reusing canonical remote draft id={draft_id}（正文沒有更新；重寫請加 --fresh-draft）")
    if not args.no_draft:
        if draft_id is None:
            draft_id = push_to_substack_draft(
                article_md_path=article_md,
                title=draft.title,
                subtitle=draft.subtitle,
                seo_title=getattr(draft, "seo_title", None),
                seo_description=getattr(draft, "seo_description", None),
                tags=getattr(draft, "tags", None),
                cover_path=cover_path,
                source_id=source_id,
            )
    publication: Optional[Dict[str, str]] = None
    if getattr(args, "publish_now", False) and draft_id is not None and source_id:
        publication = publish_substack_draft(draft_id, source_id=source_id)

    # 7b) FB 粉專同步發文。只在這次真的建了 Substack 草稿時才發（重用舊草稿＝重跑，
    # 不重發）；任何例外都吞掉——FB 是附帶產物，不能讓 Substack 這一輪失敗。
    want_fb = bool(getattr(args, "fb", False))
    submission_id = getattr(args, "submission_id", "") or ""
    new_draft = draft_id is not None and not existing_evidence.get("draft_id") and not args.no_draft \
        and not getattr(args, "fresh_draft", False)   # 重寫不重發 FB
    if new_draft or (want_fb and args.no_draft):
        fb_status = "failed"
        # 同一份素材投好幾次會併成一篇：FB 結果回給每一筆勾了 FB 的投稿（2026-12-17）
        fb_ids = [s for s in (getattr(args, "fb_submission_ids", "") or submission_id).split(",") if s]
        try:
            from substack_radar.fb_follow import post_with_draft
            fb_status = post_with_draft(local_dir, draft, force=want_fb, submission_ids=fb_ids)
        except Exception as exc:
            print(f"[FBFollow] ⚠️ FB 同步發文失敗（Substack 不受影響）：{exc}")
        if want_fb:
            from substack_radar.submission_social import report_fb
            for fb_id in fb_ids:
                report_fb(fb_id, {"posted": "posted", "queued": "queued", "skipped": "skipped",
                                  "preview": "skipped"}.get(fb_status, "failed"), detail=str(fb_status))
    if getattr(args, "want_note", False) and submission_id:
        try:
            from substack_radar.submission_social import propose_note
            _article_path = Path(local_dir) / "Article_Full.md"
            propose_note(submission_id, raw_content, (locals().get("_brief") or {}).get("view") or "",
                         _article_path.read_text(encoding="utf-8") if _article_path.exists() else "")
        except Exception as exc:
            print(f"[SubmissionNote] ⚠️ Note 沒送出（文章不受影響）：{exc}")
    evidence_recorded = True
    if source_id:
        _mark_used(source_id)
        evidence_recorded = _record_substack_evidence(
            source_id,
            draft_id=draft_id,
            publication=publication,
        )
        receipt_complete = not getattr(args, "publish_now", False) or publication is not None
        if draft_id is not None and evidence_recorded and receipt_complete:
            try:
                clear_remote_receipt(source_id, draft_id)
            except Exception as exc:
                print(f"[Substack] ⚠️ receipt cleanup deferred: {exc}")
    if getattr(args, "require_substack_draft", False) and draft_id is None:
        print("[Substack] ❌ local article exists but remote draft creation is unproven")
        if substack_auth_blocked():
            return EXIT_SUBSTACK_AUTH_BLOCKED
        return 5
    if (
        getattr(args, "publish_now", False)
        and publication is not None
        and not evidence_recorded
    ):
        print(
            "[Substack] ⚠️ public post exists but canonical evidence is pending "
            "receipt reconciliation"
        )
        return 8
    if (
        getattr(args, "require_substack_draft", False)
        and draft_id is not None
        and not evidence_recorded
    ):
        print(
            "[Substack] ⚠️ remote draft exists but canonical evidence is pending "
            "receipt reconciliation; do not call post_draft again"
        )
        return 6
    if getattr(args, "publish_now", False) and publication is None:
        print(
            "[Substack] ⚠️ remote draft is preserved, but public publication "
            "is unproven; status must remain partial"
        )
        return 7

    # 8) Notify Hsin via configured channel (Gmail / macOS / both).
    # Read the final reader-ready article (public footer already appended).
    try:
        final_body_md = article_md.read_text(encoding="utf-8")
    except Exception:
        final_body_md = draft.body_markdown
    pub_url = os.getenv("SUBSTACK_PUBLICATION_URL", "https://hsin73.substack.com")
    draft_url = (
        publication["public_url"]
        if publication
        else f"{pub_url}/publish/post/{draft_id}" if draft_id else None
    )
    from substack_radar.composer import _count_chinese_chars
    notify_substack_success(
        mode=mode,
        draft_title=draft.title,
        draft_subtitle=draft.subtitle,
        draft_url=draft_url,
        body_markdown=final_body_md,
        metadata={
            "chinese_chars": _count_chinese_chars(draft.body_markdown),
            "word_floor": word_floor,
            "word_cap": word_cap,
            "editorial_profile": profile.name,
            "generated_by": getattr(draft, "generated_by", None),
            "substack_note": ((local_dir / "substack_note.txt").read_text(encoding="utf-8").strip()
                              if (local_dir / "substack_note.txt").exists() else ""),
        },
        audit_warnings=warnings,
        onedrive_path=str(mirror_dir),
    )

    try:
        _col = next((c for c in COLUMN_INTRO if str(draft.title).endswith(f"｜{c}")), "")
        _gen = str(getattr(draft, "generated_by", "") or "")
        _run_log.log_article(
            column=_col, title=draft.title, minutes=round(_article_timer.seconds / 60, 1),
            writer=_gen.split("｜稽核")[0], auditor=(_gen.split("｜稽核")[1].split("·")[0].strip() if "｜稽核" in _gen else ""),
            review_rounds=(locals().get("report").rounds if locals().get("report") is not None else ""),
            rewrites=locals().get("_rewrites", ""),
            patches=locals().get("_patches", ""),
            passed="N" if any(str(w).startswith("[品質迴圈未通過]") for w in warnings) else "Y",
            draft_id=draft_id or "",
            remaining_issues=sum(1 for w in warnings if str(w).startswith("[品質迴圈未通過]")),
        )
    except Exception as exc:
        print(f"[RunLog] ⚠️ 寫稿紀錄失敗（不影響草稿）：{exc}")
    print(f"\n✨ Draft ready:")
    print(f"    Local:    {local_dir}")
    print(f"    OneDrive: {mirror_dir}")
    print(f"    Open Article_Substack.md → paste into Substack editor.")
    return 0


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description="Generate one Daily or Weekly Substack draft."
    )
    p.add_argument("mode", choices=["morning", "evening", "podcast", "company"], help="Which slot to compose")
    p.add_argument("--column", choices=["ai"], default=None,
                   help="(podcast) 寫成週二、四的 AI 專欄：用 AI 來源池、AI 寫作框架與專欄名")
    p.add_argument("--news-id", default=None, help="(morning) override: specific news_items.id")
    p.add_argument("--ticker", default=None, help="(company) 股票代號，如 NVDA / 2330.TW；不給則讀 .company_next 或 watchlist top")
    p.add_argument(
        "--bundle",
        default=None,
        help=(
            "(any mode) 深度素材包 markdown 路徑（scripts/enrich_youtube_sources.py 產出）。"
            "其精華（重點參考資料＋各源關鍵數據與要角）會疊進素材並自動選用 Weekly profile。"
            "drain_substack.py 偵測到 YouTube 種子時會自動帶入。"
        ),
    )
    p.add_argument(
        "--no-reports",
        action="store_true",
        help=(
            "(diagnostic only) disable external research. Podcast/company now fail closed "
            "instead of producing a deep draft without 5–10 readable sources."
        ),
    )
    p.add_argument("--topic", default=None, help="(evening) override: free-text topic / 文章主題")
    p.add_argument(
        "--source-file",
        default=None,
        help=(
            "(evening) path to markdown/text file used as raw material. "
            "Equivalent to morning's news_items.clean_markdown — LLM 看 file 內容當素材。"
            "Title 取自 --topic > file 第一行 H1 > 檔名。需要 --topic 比較保險。"
        ),
    )
    p.add_argument(
        "--topic-category",
        default=None,
        help="(evening) override topic_category (e.g. ai_application / policy_geopolitics). 預設 'other'.",
    )
    p.add_argument("--editorial-note", default="", help="Editor's mandate to the writer")
    p.add_argument(
        "--editorial-profile",
        choices=["auto", "daily", "weekly"],
        default="auto",
        help="Writing depth. auto maps morning/evening to daily and podcast/company/deep bundles to weekly.",
    )
    p.add_argument(
        "--no-draft",
        action="store_true",
        help="Skip python-substack draft push (still writes files to disk + OneDrive)",
    )
    p.add_argument(
        "--fresh-draft",
        action="store_true",
        help="重寫用：這則新聞已有未發布的草稿時，舊的留著，另推一篇新草稿（已發布的會拒絕）。",
    )
    p.add_argument(
        "--require-substack-draft",
        action="store_true",
        help=(
            "Fail unless Substack returns a remote draft id. Used by governed "
            "control-plane submissions; never publishes the draft."
        ),
    )
    p.add_argument(
        "--publish-now",
        action="store_true",
        help=(
            "After all reader-ready, cover, and audit gates, publish the same "
            "remote draft and require public URL readback."
        ),
    )
    p.add_argument(
        "--harvest",
        action="store_true",
        help="Run token-free inspiration harvest (RSS + YouTube) before composing. launchd uses this.",
    )
    # 2026-12-14 一站式投稿
    p.add_argument("--fb", action="store_true",
                   help="投稿勾了 FB：寫完排進 FB 時段（投稿文章平常不發 FB）；配 --no-draft＝只發 FB")
    p.add_argument("--want-note", action="store_true",
                   help="投稿勾了 Note：寫完請瑞瑞寫一則 Note，送主編在投稿頁按「貼」才貼")
    p.add_argument("--submission-id", default="", help="控制台投稿編號（回報 Note／FB 狀態用）")
    p.add_argument("--fb-submission-ids", default="",
                   help="勾了 FB 的投稿編號，逗號分隔（同一份素材投好幾次時用；空的＝只回給 --submission-id）")
    p.add_argument(
        "--no-youtube",
        action="store_true",
        help="With --harvest: skip the YouTube transcript step (RSS only).",
    )
    return p.parse_args()


if __name__ == "__main__":
    args = parse_args()
    sys.exit(asyncio.run(run(args)))
