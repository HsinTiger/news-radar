#!/usr/bin/env python3
"""Drain user-submitted Substack sources into drafts (local, token-free).

The Substack manual-submit frontend (GitHub Pages) → substack-submit.yml (cloud)
writes a row into the Release-state DB with feed_name='user_substack'. The Mac's
worker pulls that verified state into the local DB. THIS script
is the final link: it finds those submissions and composes a Substack draft for
each via substack_radar/compose.py (Claude/Gemini CLI — free, high quality).

Already-drafted ids are tracked in data/substack_drafts/.substack_submissions.json
so each submission is composed exactly once.

Usage:
    python scripts/drain_substack.py            # compose all new submissions
    python scripts/drain_substack.py --dry-run  # list candidates, compose nothing
    python scripts/drain_substack.py --mark <id> # mark an id done without composing
    python scripts/drain_substack.py --only-current-control  # current website/API submissions
"""
from __future__ import annotations
import argparse, json, os, re, sqlite3, subprocess, sys, time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from substack_radar.draft_receipts import (
    DEFAULT_RECEIPTS_PATH,
    reconcile_remote_receipts,
)

# NEWS_RADAR_DB 覆寫：讓「立即」快速通道（drain_substack_fast.sh）能指向一份剛從
# canonical Release 拉下來的暫存 DB，完全不碰主 DB，避免和每小時的 compose_hourly.sh 互踩。
DB = Path(os.environ.get("NEWS_RADAR_DB") or (REPO / "data" / "01_harvest" / "news_radar.db"))
DONE_FILE = REPO / "data" / "substack_drafts" / ".substack_submissions.json"
COMPOSE = REPO / "substack_radar" / "compose.py"
ENRICH = REPO / "scripts" / "enrich_youtube_sources.py"
BUNDLE_DIR = REPO / "data" / "source_bundles"
PY = REPO / ".venv" / "bin" / "python"
RECEIPTS_FILE = DEFAULT_RECEIPTS_PATH
REMOTE_DRAFT_EVIDENCE_PENDING = 6
SUBSTACK_PUBLISH_UNPROVEN = 7
REMOTE_PUBLICATION_EVIDENCE_PENDING = 8
# compose 偵測到 Substack 登入失效（401）時回這個碼：整輪停下，下一篇也不必試。
SUBSTACK_AUTH_BLOCKED = 9
NO_MATERIAL = 10   # compose：投稿素材沒抓到內容，已通知主編，不重試
# 同一篇「寫完了但推不上去」的次數上限。每次重試都要重新叫 AI 寫整篇；2026-10-07～09
# 沒有上限，同三篇被重寫了 300 多次、把所有 AI 額度燒光。超過就擱置，等人處理。
ATTEMPTS_FILE = REPO / "data" / "substack_drafts" / ".substack_attempts.json"
# 補勾 FB／Note（2026-12-17）：每筆投稿的每個目的地處理到哪了（本機帳本，避免重做）
FOLLOWUPS_FILE = REPO / "data" / "substack_drafts" / ".submission_followups.json"
DRAFTS_DIR = REPO / "data" / "substack_drafts"
FOLLOWUP_MAX_TRIES = 3
MAX_PUSH_ATTEMPTS = 3


def _substack_auth_blocked() -> bool:
    # 標記比對的是 cookie 指紋，而 drain 自己不載入 .env——沒載入時 cookie 是空字串，
    # 指紋永遠對不上、檢查永遠放行（2026-10-09 上線後實測才發現）。先載入再比。
    try:
        from dotenv import load_dotenv

        load_dotenv(REPO / ".env")
        from substack_radar.compose import substack_auth_blocked
    except Exception as exc:
        print(f"[drain] ⚠️ 無法檢查 Substack 登入狀態：{exc}")
        return False
    return substack_auth_blocked()


def _is_morning(t) -> bool:
    from datetime import time as dtime

    # 03:00 起就不開新的一篇：單篇（轉逐字稿＋寫稿）可能跑 40 分鐘以上，要在 04:00 的排程寫稿前收手
    # （2026-10-19 文章加長，排程寫稿從 06:00 提前到 04:00）。
    return dtime(3, 0) <= t < dtime(7, 50)


def _in_morning_window(now=None) -> bool:
    from datetime import datetime

    return _is_morning((now or datetime.now()).time())


def _substack_login_ok() -> bool:
    """直接用目前的 cookie 試一次 Substack（只讀一筆草稿清單，不花 AI 額度）。

    暫停標記是一個檔案，可能被誤刪（2026-10-09 就被測試刪掉過）；這個檢查不依賴它。
    只有「登入失效」才回 False——網路抖動或 429 照常放行，交給推送失敗次數上限兜底。"""
    import os

    try:
        from dotenv import load_dotenv
        from substack import Api

        load_dotenv(REPO / ".env")
        Api(
            cookies_string=os.environ["SUBSTACK_COOKIES_STRING"],
            publication_url=os.environ["SUBSTACK_PUBLICATION_URL"],
        ).get_drafts(limit=1)
        return True
    except Exception as exc:
        text = str(exc).lower()
        return not ("401" in text or "please sign in" in text or "not logged in" in text)


def _load_attempts() -> dict:
    try:
        return json.loads(ATTEMPTS_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _save_attempts(attempts: dict) -> None:
    ATTEMPTS_FILE.parent.mkdir(parents=True, exist_ok=True)
    ATTEMPTS_FILE.write_text(json.dumps(attempts, ensure_ascii=False, indent=2), encoding="utf-8")

# YouTube 種子偵測：submit 進來的 url 欄位 + 內文裡的 youtube 連結都算。
_YT_RE = re.compile(r"https?://(?:www\.)?(?:youtube\.com/[^\s)\]]+|youtu\.be/[^\s)\]]+)", re.I)


def _load_done() -> set:
    if DONE_FILE.exists():
        try:
            return set(json.loads(DONE_FILE.read_text()).get("done", []))
        except Exception:
            return set()
    return set()


def _save_done(done: set):
    DONE_FILE.parent.mkdir(parents=True, exist_ok=True)
    done |= _load_done()      # 另一條排程這段時間寫完的也要留著，不能用舊名單蓋掉
    DONE_FILE.write_text(json.dumps({"done": sorted(done)}, ensure_ascii=False, indent=2))


# 同一篇投稿只讓一條排程寫（2026-11-14：快速版 00:14 開始寫，每小時版 01:08 又從頭寫一次，
# 多花 255 分鐘，Substack 草稿是第一版、通知信講的卻是第二版）。
# 每小時版不拿本機鎖，所以認領做在這裡，哪一條排程進來都擋得到。
CLAIM_DIR = REPO / "data" / "substack_drafts" / ".claims"
CLAIM_STALE_S = 8 * 3600


def _claim(rid: str) -> bool:
    d = CLAIM_DIR / rid
    CLAIM_DIR.mkdir(parents=True, exist_ok=True)
    for _ in range(2):
        try:
            d.mkdir()
            (d / "pid").write_text(str(os.getpid()))
            return True
        except FileExistsError:
            try:
                os.kill(int((d / "pid").read_text().strip()), 0)   # 還活著嗎
                alive = True
            except (OSError, ValueError):
                alive = False
            try:
                age = time.time() - d.stat().st_mtime
            except OSError:
                continue
            if alive and age < CLAIM_STALE_S:
                return False
            _release(rid)                            # 殘骸：行程死了或超過 8 小時
    return False


def _release(rid: str) -> None:
    d = CLAIM_DIR / rid
    try:
        (d / "pid").unlink(missing_ok=True)
        d.rmdir()
    except OSError:
        pass


def _candidate_tags(raw: str | None) -> list[str]:
    """news_items.tags → 照入庫順序、去重的 list（compose_plan 要靠順序分出哪筆投稿最新）。"""
    try:
        values = json.loads(raw or "[]")
    except (json.JSONDecodeError, TypeError):
        return []
    if not isinstance(values, list):
        return []
    return list(dict.fromkeys(value for value in values if isinstance(value, str)))


def _candidates(
    only_immediate: bool = False,
    only_current_control: bool = False,
) -> list:
    if not DB.exists():
        print(f"[drain] DB not found: {DB}")
        return []
    conn = sqlite3.connect(str(DB))
    try:
        columns = {row[1] for row in conn.execute("PRAGMA table_info(news_items)")}
        if {"substack_drafted_at", "substack_published_at"} <= columns:
            remote_filter = (
                " AND (substack_drafted_at IS NULL "
                "OR (INSTR(COALESCE(tags,''),'\"publish_now\"') > 0 "
                "AND substack_published_at IS NULL)) "
            )
        elif "substack_drafted_at" in columns:
            remote_filter = " AND substack_drafted_at IS NULL "
        else:
            remote_filter = " "
        rows = conn.execute(
            "SELECT id, title, word_count, url, clean_markdown, COALESCE(tags,'') FROM news_items "
            "WHERE feed_name='user_substack' "
            "  AND clean_markdown IS NOT NULL AND LENGTH(TRIM(clean_markdown)) > 0 "
            + remote_filter +
            "ORDER BY fetched_at ASC"
        ).fetchall()
    finally:
        conn.close()
    tagged = [(row, _candidate_tags(row[5])) for row in rows]
    if only_immediate:
        tagged = [(row, tags) for row, tags in tagged if "immediate" in tags]
    if only_current_control:
        tagged = [
            (row, tags)
            for row, tags in tagged
            if any(tag.startswith("control_submission:") for tag in tags)
        ]
    # The loaded five-minute worker serves all current control-plane submissions.
    # Priority remains meaningful: explicit immediate requests go first, while old
    # rows without control_submission lineage are never admitted to this lane.
    tagged.sort(key=lambda item: 0 if "immediate" in item[1] else 1)
    # Include parsed tags so the caller can pass the explicit publish-now mode.
    return [(*row[:5], tags) for row, tags in tagged]


def _yt_seeds(url, body) -> list:
    """這筆 submission 的 YouTube 種子（url 欄位 + 內文連結，去重、去尾標點）。"""
    seeds = []
    for cand in ([url] if url else []) + _YT_RE.findall(body or ""):
        s = (cand or "").strip().rstrip(".,)]。）")
        if _YT_RE.match(s) and s not in seeds:
            seeds.append(s)
    return seeds


def _enrich(rid, title, seeds):
    """跑 enrich_youtube_sources.py 建深度素材包（含無字幕 Whisper + 自動找書面報告）。
    回傳素材包路徑；任何失敗都回 None，讓 compose 照舊用原始素材，不阻斷出稿。"""
    BUNDLE_DIR.mkdir(parents=True, exist_ok=True)
    out = BUNDLE_DIR / f"submit_{rid[:12]}.md"
    print(f"[drain] 🎥 {len(seeds)} 個 YouTube 種子 → 建深度素材包（Whisper+書面報告，可能數分鐘）…")
    try:
        r = subprocess.run(
            [str(PY), str(ENRICH), *seeds, "--topic", title or "", "--whisper", "--out", str(out)],
            cwd=str(REPO), timeout=3600,
        )
    except Exception as e:
        print(f"[drain]   ⚠️ enrich 例外：{e}；用原始素材續寫")
        return None
    if r.returncode == 0 and out.exists():
        print(f"[drain]   ✅ 素材包 {out.name}")
        return out
    print(f"[drain]   ⚠️ enrich 失敗 (rc={r.returncode})；用原始素材續寫")
    return None


def compose_plan(tags) -> dict:
    """2026-12-14 一站式投稿：照 dest: 標籤決定寫什麼、發哪裡。沒有 dest: 標籤＝舊投稿，只寫文章。

    同一份素材投好幾次會併成同一篇，目的地取聯集。2026-12-16 同一支 YouTube 兩秒內投了兩次
    （先只勾草稿、再勾草稿＋FB）：以前結果一律回給編號排最前面的那筆，勾了 FB 的那筆就一直顯示
    「FB 等文章寫好」。2026-12-17 起每筆投稿自己勾的目的地記在 control_dest:<投稿編號>:<目的地>：
    FB 結果回給每一筆勾了 FB 的；Note 只交給最新一筆勾了 Note 的（交給兩筆會出現兩則一樣的 Note
    等主編按貼）。tags 要照入庫順序給（list），才分得出哪筆最新。
    """
    ordered = list(dict.fromkeys(tags))
    dests = {t[5:] for t in ordered if t.startswith("dest:")}
    subs = [t.split(":", 1)[1] for t in ordered if t.startswith("control_submission:")]
    asked: dict[str, set[str]] = {}
    for t in ordered:
        if t.startswith("control_dest:"):
            sid, _, dest = t[len("control_dest:"):].rpartition(":")
            asked.setdefault(sid, set()).add(dest)

    def wanting(dest: str) -> list[str]:
        if dest not in dests:
            return []
        if asked:
            return [s for s in subs if dest in asked.get(s, ())]
        # 12-17 以前入庫的沒有逐筆目的地，分不出是哪筆勾的：FB 全部回報（畫面只在勾了 FB 的那筆顯示），
        # Note 交給最新一筆。
        return subs

    fb_ids, note_ids = wanting("fb"), wanting("note")
    submission_id = (note_ids[-1:] or fb_ids[:1] or subs[-1:] or [""])[0]
    article = not dests or "article" in dests
    flags = ["--require-substack-draft"] if article else ["--no-draft"]
    if article and "publish_now" in ordered:
        flags.append("--publish-now")
    if "fb" in dests:
        flags.append("--fb")
    if "note" in dests:
        flags.append("--want-note")
    if submission_id and dests:
        flags += ["--submission-id", submission_id]
    if fb_ids and fb_ids != [submission_id]:
        # compose 沒拿到這個參數時，FB 結果只回給 --submission-id 那一筆
        flags += ["--fb-submission-ids", ",".join(fb_ids)]
    return {"article": article, "note_only": dests == {"note"}, "flags": flags,
            "submission_id": submission_id, "fb_ids": fb_ids, "subs": subs}


# ---------------------------------------------------------------------------
# 補勾 FB／Note（2026-12-17 主編選「補做」）
# 素材寫成草稿後，同一份素材晚一點再投只會併進同一筆、drain 不會再寫：以前補勾的 FB／Note
# 就安靜地沒做，投稿頁一直顯示「等文章寫好」。這裡用寫好的文章補做——不重寫文章、不碰 Substack；
# Note 一樣只送審，主編按貼才貼。
# - 這次寫稿涵蓋到的投稿，Note 照 compose_plan 只給最新一筆，其他筆就此結案（不補，免得兩則一樣的 Note）。
# - 之後才併進來的投稿，以投稿紀錄（Worker）為準：勾了、紀錄上卻還沒有結果的才補做。
# ---------------------------------------------------------------------------

def _load_followups() -> dict:
    try:
        return json.loads(FOLLOWUPS_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _save_followups(state: dict) -> None:
    FOLLOWUPS_FILE.parent.mkdir(parents=True, exist_ok=True)
    merged = {**_load_followups(), **state}     # 另一條排程這段時間記的也要留著
    FOLLOWUPS_FILE.write_text(json.dumps(merged, ensure_ascii=False, indent=2), encoding="utf-8")


def _settle_composed(plan: dict, *, also_fb: bool = False) -> None:
    """這次寫稿已經處理的投稿：Note 結案（只給最新一筆是刻意的）。FB 平常不在這裡結案，交給投稿紀錄判斷；
    素材沒內容（沒寫成文章）時 FB 也沒得補，一起結案。"""
    now = time.strftime("%Y-%m-%dT%H:%M:%S")
    dests = ("note", "fb") if also_fb else ("note",)
    state = {f"{sid}:{dest}": {"status": "settled", "by": "compose", "at": now}
             for sid in plan.get("subs") or [] for dest in dests}
    if state:
        _save_followups(state)


def _late_pairs(done: set) -> list[tuple[str, str, str]]:
    """已經寫完的素材裡，逐筆勾了 FB／Note、還沒結案的 (素材 id, 投稿編號, 目的地)。"""
    if not DB.exists():
        return []
    conn = sqlite3.connect(str(DB))
    try:
        rows = conn.execute(
            "SELECT id, COALESCE(tags,'') FROM news_items "
            "WHERE feed_name='user_substack' AND tags LIKE '%control_dest:%'"
        ).fetchall()
    finally:
        conn.close()
    state = _load_followups()
    pairs = []
    for rid, raw in rows:
        if rid not in done:
            continue
        for tag in _candidate_tags(raw):
            if not tag.startswith("control_dest:"):
                continue
            sid, _, dest = tag[len("control_dest:"):].rpartition(":")
            if dest in ("fb", "note") and (state.get(f"{sid}:{dest}") or {}).get("status", "retry") == "retry":
                pairs.append((rid, sid, dest))
    return pairs


def _draft_folder(rid: str) -> Path | None:
    """這份素材寫好的文章資料夾（metadata.json 的 source.id）；有好幾版取最新的。"""
    found = None
    for meta_path in sorted(DRAFTS_DIR.glob("20*/*/metadata.json")):
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except Exception:
            continue
        if (meta.get("source") or {}).get("id") == rid:
            found = meta_path.parent
    return found


def _late_fb(rid: str, sid: str, _sub: dict) -> bool:
    """補發 FB。回 True＝結果已回報到投稿紀錄。"""
    from substack_radar.submission_social import report_fb
    folder = _draft_folder(rid)
    if folder is None:
        return report_fb(sid, "failed", detail="找不到這份素材寫好的文章，FB 沒補發")
    from substack_radar.fb_follow import post_for_existing
    try:
        status, url = post_for_existing(folder, [sid])
    except Exception as exc:                                   # noqa: BLE001
        print(f"[drain] ⚠️ 補發 FB 失敗（{rid[:12]}）：{exc}")
        return False
    mapped = {"posted": "posted", "queued": "queued", "skipped": "skipped", "preview": "skipped"}.get(status, "failed")
    return report_fb(sid, mapped, url=url, detail="同一份素材已經寫過，用寫好的文章補發" +
                     ("" if mapped in ("posted", "queued") else f"（{status}）"))


def _late_note(rid: str, sid: str, sub: dict) -> bool:
    """補寫 Note 送審（主編按貼才貼）。回 True＝已送審或已回報寫不出來的原因。"""
    from substack_radar import hsin_brief
    from substack_radar.submission_social import REPORT_FAILED, propose_note
    conn = sqlite3.connect(str(DB))
    try:
        row = conn.execute("SELECT COALESCE(clean_markdown,'') FROM news_items WHERE id=?", (rid,)).fetchone()
    finally:
        conn.close()
    brief, material = hsin_brief.extract(row[0] if row else "")
    view = hsin_brief.split_note(sub.get("note") or "")[1] or brief.get("view") or ""
    folder = _draft_folder(rid)
    article = (folder / "Article_Full.md").read_text(encoding="utf-8") \
        if folder and (folder / "Article_Full.md").exists() else ""
    return propose_note(sid, material, view, article) != REPORT_FAILED


def serve_late_requests(done: set, *, dry_run: bool = False, call=None, fb=None, note=None) -> int:
    """補做已經寫好的素材上，後來才勾的 FB／Note。回補做了幾項。"""
    pairs = _late_pairs(done)
    if not pairs:
        return 0
    if call is None:
        from substack_radar.submission_social import _call as call
    try:
        listed = call("GET", "/api/submissions?limit=50").get("submissions") or []
    except Exception as exc:                                   # noqa: BLE001
        print(f"[drain] ⚠️ 補勾檢查連不上投稿紀錄，下一輪再試：{exc}")
        return 0
    subs = {row.get("id"): row for row in listed}
    handlers = {"fb": fb or _late_fb, "note": note or _late_note}
    state, changed, served = _load_followups(), {}, 0
    now = time.strftime("%Y-%m-%dT%H:%M:%S")
    for rid, sid, dest in pairs:
        key = f"{sid}:{dest}"
        sub = subs.get(sid)
        if sub is None:
            changed[key] = {"status": "gave_up", "reason": "投稿紀錄裡找不到（可能太舊）", "at": now}
            continue
        if sub.get("fb_post" if dest == "fb" else "note_post"):
            changed[key] = {"status": "settled", "by": "worker", "at": now}
            continue
        if dry_run:
            print(f"  · 補做 {dest} → 投稿 {sid[:8]}（素材 {rid[:12]}）")
            continue
        if not _claim(rid):
            continue                                           # 另一條排程正在處理這份素材，下一輪再看
        try:
            print(f"[drain] ↻ 補做 {dest}：投稿 {sid[:8]}（素材 {rid[:12]} 已經寫過）")
            ok = handlers[dest](rid, sid, sub)
        finally:
            _release(rid)
        tries = (state.get(key) or {}).get("tries", 0) + 1
        changed[key] = {"status": "served" if ok else ("gave_up" if tries >= FOLLOWUP_MAX_TRIES else "retry"),
                        "tries": tries, "at": now}
        served += bool(ok)
        _save_followups({key: changed[key]})                   # 每做完一項就記，當掉也不會重做
    if changed and not dry_run:
        _save_followups(changed)                               # 只寫這一輪動到的，不蓋掉別條排程記的
    return served


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--mark", type=str, help="mark this id as done without composing")
    ap.add_argument("--no-enrich", action="store_true",
                    help="跳過 YouTube 深度素材包 enrichment（純用原始 submission 內文）")
    lane = ap.add_mutually_exclusive_group()
    lane.add_argument("--only-immediate", action="store_true",
                      help="只處理被標 immediate 的投稿（相容舊版手動 canary）")
    lane.add_argument(
        "--only-current-control",
        action="store_true",
        help=(
            "只處理帶 control_submission lineage 的目前投稿；priority 先處理，"
            "排除無 lineage 的歷史 backlog"
        ),
    )
    args = ap.parse_args()

    if not args.dry_run and not args.mark and _in_morning_window():
        # 05:40～07:50 留給早上的寫稿（06:00／06:30）與 07:30 自動發文。投稿單篇轉逐字稿就可能
        # 半小時以上，「做完手上這篇再讓位」不夠——2026-10-16 06:30 那篇等鎖 45 分鐘後放棄。
        print("[drain] ⏸️ 早上 05:00～07:50 保留給每日排程，投稿稍後再寫")
        return 0

    if not args.dry_run and not args.mark and _substack_auth_blocked():
        # 一定要在建素材包（Whisper、agy／Gemini 讀字幕）之前就停：只在 compose 裡檢查太晚，
        # 2026-10-09 實測標記生效後，drain 仍先花好幾分鐘做素材包才被 compose 擋下。
        print("[drain] 🛑 Substack 登入失效中，這一輪不處理任何投稿。"
              "更新 cookie：bash scripts/update_substack_cookie.sh")
        return 0

    done = _load_done()

    if args.mark:
        done.add(args.mark)
        _save_done(done)
        print(f"[drain] marked done: {args.mark}")
        return 0

    serve_late_requests(done, dry_run=args.dry_run)

    try:
        receipt_ids, reconciled = reconcile_remote_receipts(
            DB,
            path=RECEIPTS_FILE,
        )
    except Exception as exc:
        print(f"[drain] 🛑 remote-draft receipt reconciliation failed: {exc}")
        return 2
    if reconciled:
        print(f"[drain] reconciled {reconciled} remote-draft receipt(s) into SQLite")
    if receipt_ids:
        print(
            f"[drain] protecting {len(receipt_ids)} source(s) with pending remote receipts"
        )

    rows = _candidates(
        only_immediate=args.only_immediate,
        only_current_control=args.only_current_control,
    )
    attempts = _load_attempts()
    parked = [row[0] for row in rows if attempts.get(row[0], 0) >= MAX_PUSH_ATTEMPTS and row[0] not in done]
    if parked:
        print(f"[drain] ⏸️ {len(parked)} 篇推送已失敗 {MAX_PUSH_ATTEMPTS} 次，先擱置不再重寫："
              + "、".join(rid[:12] for rid in parked)
              + f"（要重試請從 {ATTEMPTS_FILE.name} 移除該 id）")
    pending = [
        row
        for row in rows
        if (row[0] not in done or "publish_now" in row[5])
        and attempts.get(row[0], 0) < MAX_PUSH_ATTEMPTS
        and row[0] not in receipt_ids
    ]
    scope = (
        " (immediate only)"
        if args.only_immediate
        else " (current control only)" if args.only_current_control else ""
    )
    print(f"[drain] {len(rows)} user_substack item(s){scope}, {len(pending)} pending compose")
    if (args.only_immediate or args.only_current_control) and not pending:
        return 0  # 快速通道沒事就安靜結束（每 5 分鐘跑一次，不洗 log）
    if pending and not _substack_login_ok():
        # 在建素材包、叫 AI 之前就停。寫完推不上去的稿子只會一直被重寫。
        print("[drain] 🛑 Substack 登入失效（401），這一輪不處理任何投稿。"
              "更新 cookie：bash scripts/update_substack_cookie.sh")
        return 0
    for rid, title, wc, url, body, tags in pending:
        tag = "  🎥yt" if (not args.no_enrich and _yt_seeds(url, body)) else ""
        print(f"  · {rid[:12]}  {wc:>6}w  {title[:50]}{tag}")

    if args.dry_run:
        print("[drain] dry-run — composed nothing.")
        return 0

    composed = 0
    evidence_pending = 0
    editorial_want = REPO / ".runtime-state-editorial-want"
    for rid, title, wc, url, body, tags in pending:
        if _in_morning_window():
            # 凌晨就開始的一輪也要停：2026-10-17 一輪從 23:04 跑到隔天，差點又擋到 06:00。
            print("[drain] ⏸️ 已到早上保留時段，剩下的投稿稍後再寫")
            break
        if editorial_want.exists():
            # 早上 06:00／06:30 的排程正在等本機鎖（07:30 要發文）。投稿積很多時，一輪
            # 可能寫好幾個小時；做完手上這篇就讓位，剩下的下一輪再寫。
            print("[drain] ⏸️ 編輯排程在等鎖，這一輪先停，剩下的下一輪再寫")
            break
        if rid in _load_done():
            print(f"[drain] ⏭️ {rid[:12]} 另一條排程剛寫完，跳過")
            done.add(rid)
            continue
        if not _claim(rid):
            print(f"[drain] ⏭️ {rid[:12]} 另一條排程正在寫，跳過")
            continue
        try:
            print(f"[drain] composing {rid[:12]} …")
            plan = compose_plan(tags)
            bundle = None
            if not args.no_enrich:
                seeds = _yt_seeds(url, body)
                if seeds:
                    bundle = _enrich(rid, title, seeds)
            if plan["note_only"]:
                # 只要 Note：不寫文章，整理素材後直接請瑞瑞寫一則送主編按貼。
                # 回 0＝處理完（送審，或寫不出來已回報投稿紀錄）；2＝連不上 Worker，下一輪再試。
                from substack_radar.submission_social import note_only
                bundle_text = Path(bundle).read_text(encoding="utf-8") if bundle else ""
                r = subprocess.CompletedProcess(["note_only", rid], note_only(
                    plan["submission_id"], body, bundle_text=bundle_text))
            else:
                cmd = [str(PY), "-u", str(COMPOSE), "morning", "--news-id", rid, *plan["flags"]]
                if bundle:
                    cmd += ["--bundle", str(bundle)]
                r = subprocess.run(cmd, cwd=str(REPO))
        finally:
            _release(rid)
        if r.returncode == SUBSTACK_AUTH_BLOCKED:
            print("[drain] 🛑 Substack 登入失效：整輪停止，不再嘗試其他篇。"
                  "更新 cookie：bash scripts/update_substack_cookie.sh")
            break
        if r.returncode == 5:
            attempts[rid] = attempts.get(rid, 0) + 1
            _save_attempts(attempts)
        if r.returncode in (
            0,
            REMOTE_DRAFT_EVIDENCE_PENDING,
            REMOTE_PUBLICATION_EVIDENCE_PENDING,
        ):
            done.add(rid)
            _save_done(done)          # persist after each success (crash-safe)
            _settle_composed(plan)
            if attempts.pop(rid, None) is not None:
                _save_attempts(attempts)
            if r.returncode == 0:
                composed += 1
            else:
                evidence_pending += 1
                print(
                    f"[drain] ⚠️ remote Substack evidence exists for {rid[:12]}; "
                    "receipt will reconcile canonical state next run"
                )
        elif r.returncode == NO_MATERIAL:
            done.add(rid)
            _save_done(done)
            _settle_composed(plan, also_fb=True)
            print(f"[drain] 🛑 {rid[:12]} 素材沒抓到內容，已通知主編；不重試")
        else:
            print(f"[drain] ⚠️ compose failed for {rid[:12]} (rc={r.returncode}); will retry next run")
    print(
        f"[drain] done. composed {composed}/{len(pending)}; "
        f"evidence_pending={evidence_pending}."
    )
    return 0 if composed == len(pending) else 1


if __name__ == "__main__":
    sys.exit(main())
