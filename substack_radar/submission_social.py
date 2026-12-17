"""一站式投稿的社群端（2026-12-14）：Note 由瑞瑞寫好送審、主編在投稿紀錄按「貼」才貼；FB 結果回報。

流程（Mac 端）：
  1. compose 寫完文章（或 drain 的「只要 Note」路線）呼叫 propose_note()：agy 依素材＋主編的想法
     寫一則 Note，程式檢查（字數、段落、沒網址、沒編他的經歷或數字），過了才回報給 Worker。
  2. 主編在投稿頁看到全文，按「貼」或「不貼」。
  3. launchd 每 2 分鐘跑 `python -m substack_radar.submission_social post-approved`：
     取回主編按過「貼」的那一版、一字不改貼出去、回報網址。貼過的記在本機帳本，回報失敗也不會重貼。
私人紀錄只放 data/private/（news_radar 的 repo 是公開的）。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

PRIVATE = REPO / "data" / "private"
PROPOSALS_DIR = PRIVATE / "submission_notes"
POSTED_LEDGER = PRIVATE / "submission_notes_posted.jsonl"
API = os.getenv("SOCIAL_OPS_API_URL") or "https://news-radar-submit.smartmmmoney.workers.dev"
WRITE_TRIES = 3

NOTE_PROMPT = """你替 Hsin 寫一則 Substack Notes（站內短動態，給還沒訂閱的人看），用他的第一人稱，像他自己隨手發的一段話。
背景只是讓你理解他，不要寫進 Note：Hsin 白天上班、自己投資，頻道「主力爸爸我錯了」；讀者是領薪水、想讓生活翻身的人。
這則 Note 是根據他投稿的內容寫的：內容是別人的文章、影片或資料，不是他的經歷。

【他投稿的內容】
{material}

【他自己寫的想法】（沒寫就是「（沒寫）」）
{view}
{article_block}
規則：
1. 他的看法只能用【他自己寫的想法】裡的意思；他沒寫就不要替他表態，只講內容裡最值得想的一個點，並說清楚是誰說的、哪裡看到的。
2. 不得編造他的經歷、事件、對話、心情、人物（家人、同事、公司、讀者）、金額、時間；內容裡的數字可以用，但要照抄。
3. 不算空白 {min_c}–{max_c} 字，分 3–5 段，段落之間空一行，每段 1–3 句。
4. 純文字：不放網址、hashtag、表情符號，不叫人訂閱，不提文章連結。
5. 最後一段問讀者一個看完就想回答的具體問題（不要「你怎麼看」「歡迎留言」）。
6. 自然的台灣繁體中文口語；不要「首先、其次」「總的來說」「值得注意的是」這類 AI 腔，不要冒號標題。
   不要寫「素材」「逐字稿」「AI 同事」「瑞瑞」這些幕後用語。

只輸出 Note 本文，放在 <note> 和 </note> 之間，前後不要加任何說明。"""


def _token() -> str:
    tok = os.environ.get("SOCIAL_OPS_OWNER_TOKEN")
    if not tok:
        from dotenv import load_dotenv
        load_dotenv(REPO / ".env", override=True)
        tok = os.environ.get("SOCIAL_OPS_OWNER_TOKEN", "")
    return tok


def _call(method: str, path: str, body: dict | None = None) -> dict:
    req = urllib.request.Request(
        f"{API.rstrip('/')}{path}", method=method,
        data=json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None,
        headers={"Authorization": f"Bearer {_token()}", "Content-Type": "application/json",
                 "User-Agent": "news-radar-mac"})
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            return json.loads(resp.read().decode("utf-8") or "{}")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:300]
        raise RuntimeError(f"Worker {method} {path} → {exc.code}: {detail}") from exc


def write_note(material: str, view: str, article: str = "", *, chat=None, tries: int = WRITE_TRIES):
    """agy 寫、程式檢查，沒過帶著問題重寫。回 (note, issues, model)。issues 空＝可以送給主編看。"""
    from substack_radar import noon_notes as nn

    article_block = f"\n【他這次也寫成了一篇文章，重點可以參考】\n{article[:5000]}\n" if article else ""
    base = NOTE_PROMPT.format(material=(material or "")[:6000], view=(view or "（沒寫）")[:2000],
                              article_block=article_block, min_c=nn.MIN_CHARS, max_c=nn.MAX_CHARS)
    allowed = "\n".join(x for x in (view, material, article) if x)
    chat = chat or nn._agy_chat
    feedback, note, issues, model = "", "", ["還沒寫"], ""
    for tried in range(1, tries + 1):
        raw, model = chat(base + feedback)
        note = nn.parse_note(raw)
        issues = nn.check(note, allowed, ruirui=False) if note else ["沒有照格式把 Note 放在 <note> 和 </note> 之間"]
        if not issues and "瑞瑞" in note:
            issues = ["這不是每日一題的問答，不要寫瑞瑞"]
        print(f"[SubmissionNote] 第 {tried} 次（{model}）：{'過了' if not issues else '；'.join(issues)}")
        if not issues:
            break
        feedback = ("\n\n【上一版沒過，照這些問題改】\n- " + "\n- ".join(issues)
                    + f"\n上一版：\n{note or '（沒有照格式輸出）'}")
    return note, issues, model


PROPOSED, REJECTED, REPORT_FAILED = "proposed", "rejected", "report_failed"


def propose_note(submission_id: str, material: str, view: str = "", article: str = "", *,
                 chat=None, call=_call) -> str:
    """寫一則 Note 送給主編看。回 proposed／rejected（沒寫好，已回報原因）／report_failed（Worker 連不上，下一輪再試）。
    沒過檢查就回報失敗原因（投稿頁會顯示），絕不自己貼。"""
    if not submission_id:
        print("[SubmissionNote] ⚠️ 沒有投稿編號，Note 無從送審")
        return REJECTED
    try:
        note, issues, model = write_note(material, view, article, chat=chat)
    except Exception as exc:                          # noqa: BLE001
        note, issues, model = "", [f"寫手出錯：{str(exc)[:160]}"], ""
    PROPOSALS_DIR.mkdir(parents=True, exist_ok=True)
    (PROPOSALS_DIR / f"{submission_id}.json").write_text(json.dumps(
        {"submission_id": submission_id, "note": note, "issues": issues, "model": model,
         "at": datetime.now().isoformat(timespec="seconds")}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8")
    try:
        if issues:
            call("POST", f"/api/submissions/{submission_id}/note-proposal",
                 {"error": "Note 沒寫好（" + "；".join(issues)[:300] + "）"})
            return REJECTED
        call("POST", f"/api/submissions/{submission_id}/note-proposal", {"text": note})
        print(f"[SubmissionNote] ✅ Note 已送給主編看（{len(note)} 字）")
        return PROPOSED
    except Exception as exc:                          # noqa: BLE001
        print(f"[SubmissionNote] ❌ 回報 Worker 失敗：{exc}")
        return REPORT_FAILED


def note_only(submission_id: str, body: str, *, bundle_text: str = "", chat=None, call=_call) -> int:
    """只要 Note、不寫文章的投稿：整理素材（截圖、錄音、連結、YouTube 素材包）後直接送審。
    回 0＝送出或已回報寫不出來（都算處理完）；2＝連不上 Worker，下一輪再試。"""
    from substack_radar import audio_submission, link_material, screenshots
    from substack_radar.hsin_brief import extract

    brief, material = extract(body or "")
    material, _ = screenshots.resolve(material)
    material, brief, _ = audio_submission.resolve(material, brief)
    material, _ = link_material.resolve(material)
    if bundle_text:
        material = material.rstrip() + "\n\n" + bundle_text[:20000]
    view = brief.get("view") or ""
    if len(material.strip()) < 80 and len(view) < 40:
        try:
            call("POST", f"/api/submissions/{submission_id}/note-proposal",
                 {"error": "投稿內容太少，寫不出 Note（請多貼一點，或在「我的想法」寫幾句）"})
        except Exception as exc:                      # noqa: BLE001
            print(f"[SubmissionNote] ❌ 回報 Worker 失敗：{exc}")
            return 2
        return 0
    return 2 if propose_note(submission_id, material, view, chat=chat, call=call) == REPORT_FAILED else 0


def _posted() -> dict[str, str]:
    if not POSTED_LEDGER.exists():
        return {}
    rows = [json.loads(line) for line in POSTED_LEDGER.read_text(encoding="utf-8").splitlines() if line.strip()]
    return {r["key"]: r.get("url", "") for r in rows}


def post_approved(*, poster=None, call=_call) -> int:
    """貼出主編按過「貼」的 Note（一字不改），回報網址。回貼出則數。"""
    if poster is None:
        from dotenv import load_dotenv
        load_dotenv(REPO / ".env", override=True)
        from substack_radar.notes_desk import post_note

        def poster(text):
            return post_note(text, "")   # 不附連結：附自己文章的 Notes 表現較差（×0.80）
    notes = call("GET", "/api/notes/approved").get("notes") or []
    posted, done = 0, _posted()
    for item in notes:
        key = f"{item['submission_id']}:{item['proposal_id']}"
        url = done.get(key)
        if not url:
            url = poster(item["text"])
            if url:
                POSTED_LEDGER.parent.mkdir(parents=True, exist_ok=True)
                with POSTED_LEDGER.open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps({"key": key, "url": url, "at": datetime.now().isoformat(timespec="seconds"),
                                         "text": item["text"]}, ensure_ascii=False) + "\n")
                posted += 1
        try:
            if url:
                call("POST", f"/api/submissions/{item['submission_id']}/note-result", {"status": "posted", "url": url})
                print(f"[SubmissionNote] ✅ 已貼出：{url}")
            else:
                call("POST", f"/api/submissions/{item['submission_id']}/note-result",
                     {"status": "failed", "error": "Substack 貼文失敗，按「貼」可以再試一次"})
                print("[SubmissionNote] ❌ Substack 貼文失敗")
        except Exception as exc:                      # noqa: BLE001
            print(f"[SubmissionNote] ⚠️ 回報 Worker 失敗（下一輪會補報，不會重貼）：{exc}")
    return posted


def report_fb(submission_id: str, status: str, *, url: str = "", detail: str = "", call=_call) -> bool:
    """回報 FB 結果到投稿紀錄。回 True＝回報成功（補勾 FB 靠這個決定要不要下一輪再試）。"""
    if not submission_id:
        return False
    try:
        call("POST", f"/api/submissions/{submission_id}/fb-result", {"status": status, "url": url, "detail": detail[:400]})
        return True
    except Exception as exc:                          # noqa: BLE001
        print(f"[SubmissionFB] ⚠️ 回報 Worker 失敗：{exc}")
        return False


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="一站式投稿的 Note／FB 端")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("post-approved", help="貼出主編按過「貼」的 Note")
    args = ap.parse_args(argv)
    if args.cmd == "post-approved":
        post_approved()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
