"""每日時事 Note（WO-13）：每天中午從新聞庫挑一則有數字、讀者碰得到的時事，
配上主編經歷庫（data/private/hsin_experiences.md）裡相關的判斷，
交給模型寫一則 Substack Note，程式把關後自動貼出。

DAILY_NOTE_LIVE=1 才真的貼；其他情況只存檔（dry run）。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
PRIVATE = REPO / "data" / "private"

LIVE_ENV = "DAILY_NOTE_LIVE"
MIN_CHARS, MAX_CHARS = 121, 250      # 去掉所有空白後的字數
MIN_PARAS, MAX_PARAS = 3, 6          # 用換行切、去掉空行後的段數
RECENT_DAYS = 14
MIN_SCORE = 5   # 2026-12-22：至少要有跟荷包有關的數字，或對上經歷庫／專欄關鍵詞，不然當天不發
# 新聞庫沒有「中央社 財經」（2026-12-22 查），補上有在更新、會出現錢和物價的台
EXTRA_FEEDS = ("ETtoday 即時", "金管會 新聞稿", "行政院 消費警訊")
_AD_RE = re.compile(r"廣編|廣告|業配|贊助|置入|特企|PR稿")
COLUMN_WORDS = {
    "吹牛免稅": [
        "台股", "房貸", "利率", "ETF", "升息", "降息",
        "股價", "殖利率", "配息", "債券", "通膨", "央行", "匯率", "理財", "投資",
    ],
    "智取未來": [
        "AI", "職場", "裁員", "算力", "晶片", "自動化",
        "模型", "生產力", "轉職", "薪資", "科技",
    ],
}

_ZH_RE = re.compile(r"[\u4e00-\u9fff]")
_DIGIT_RE = re.compile(r"[0-9０-９]")
_FULLWIDTH_TRANS = str.maketrans("０１２３４５６７８９，．", "0123456789,.")
_NUM_RE = re.compile(r"\d+(?:[.,]\d+)*")
_URL_OR_TAG_RE = re.compile(r"http|www\.|[#＃@＠]", re.IGNORECASE)
_AI_COLLEAGUE_RE = re.compile(r"AI\s*同事", re.IGNORECASE)
_DATE_DIR_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
# 2026-12-22 試跑挑到「2 份提案」：跟荷包有關的數字（金額、百分比、點數、倍數）才加分
_MONEY_NUM_RE = re.compile(r"\d+(?:[.,]\d+)*\s*(?:美元|台幣|元|萬|億|兆|%|％|點|倍|成)")


def load_experiences(md_text: str) -> list[dict]:
    """解析經歷庫：每個「## E<數字> <標題>」一段。"""
    if not md_text:
        return []
    normalized = md_text.replace("\r\n", "\n").replace("\r", "\n")
    sections = re.split(r"(?m)^(?=## )", normalized)
    results: list[dict] = []
    for sec in sections:
        body = sec.strip()
        if not body:
            continue
        lines = body.split("\n")
        head = re.match(r"^##\s+(E\d+)(?:\s+(.*))?$", lines[0].strip())
        if not head:
            continue
        exp_id = head.group(1)
        title = (head.group(2) or "").strip()
        keywords: list[str] = []
        usage = ""
        for line in lines[1:]:
            kw_m = re.match(r"^\s*-\s*關鍵詞[：:]\s*(.*)$", line)
            if kw_m:
                keywords = [k.strip() for k in re.split(r"[｜|]", kw_m.group(1)) if k.strip()]
                continue
            use_m = re.match(r"^\s*-\s*怎麼用[：:]\s*(.*)$", line)
            if use_m:
                usage = use_m.group(1).strip()
        results.append({
            "id": exp_id,
            "title": title,
            "keywords": keywords,
            "usage": usage,
            "body": body,
        })
    return results


def prefer_words_from_snapshot(facts: dict) -> list[str]:
    """從 snapshot facts 找平均開信最高且在 COLUMN_WORDS 裡的欄，回傳該欄的關鍵詞清單。"""
    if not facts:
        return []
    best_col: str | None = None
    best_val: float | None = None
    for col in COLUMN_WORDS:
        val = facts.get(f"column.{col}.opened_mean_28d")
        if isinstance(val, bool) or not isinstance(val, (int, float)):
            continue
        if best_val is None or val > best_val:
            best_val = float(val)
            best_col = col
    return COLUMN_WORDS[best_col] if best_col is not None else []


def _match_experience(text: str, experiences) -> tuple[dict | None, int]:
    """用與 pick_topic 相同的關鍵詞比對，找出最相符的一條經歷。"""
    text_low = (text or "").lower()
    best_exp: dict | None = None
    best_exp_hits = 0
    for exp in experiences or ():
        kws = exp.get("keywords") or ()
        hits = sum(1 for kw in kws if kw and kw.lower() in text_low)
        if hits > best_exp_hits:
            best_exp_hits = hits
            best_exp = exp
    return best_exp, best_exp_hits


def pick_topic(
    headlines,
    experiences,
    *,
    used_titles=frozenset(),
    prefer_words=(),
) -> dict | None:
    """從新聞標題挑選最適合的一則時事與對應經歷。"""
    used = set(used_titles or ())
    pref = [w for w in (prefer_words or ()) if w]
    exps = list(experiences or ())

    best: dict | None = None
    best_score = -1

    for h in headlines or ():
        title = (h.get("title") or "") if isinstance(h, dict) else ""
        if not title or title in used:
            continue
        if not _ZH_RE.search(title) or not _DIGIT_RE.search(title):
            continue
        if _AD_RE.search(title):        # 2026-12-22 試跑挑到【廣編】：業配廣告一律不寫
            continue

        title_low = title.lower()
        best_exp, best_exp_hits = _match_experience(title, exps)

        pref_hits = sum(1 for w in pref if w.lower() in title_low)
        money = 3 if _MONEY_NUM_RE.search(title.translate(_FULLWIDTH_TRANS)) else 0
        score = 2 + money + 3 * best_exp_hits + pref_hits
        if score < MIN_SCORE:
            continue
        if score > best_score:
            best_score = score
            best = {"headline": h, "experience": best_exp, "score": score}

    return best


def allowed_text(topic: dict) -> str:
    """標題 + 來源 + 經歷整段 body + facts（有才加）。"""
    h = (topic or {}).get("headline") or {}
    parts = [h.get("title") or "", h.get("source") or ""]
    exp = (topic or {}).get("experience")
    if exp and exp.get("body"):
        parts.append(exp["body"])
    facts = (topic or {}).get("facts")
    if facts:
        parts.append(str(facts))
    return "\n".join(p for p in parts if p)


def build_prompt(topic: dict) -> str:
    """組出給模型的每日時事 Note 寫作提示。"""
    h = (topic or {}).get("headline") or {}
    title = h.get("title") or ""
    source = h.get("source") or ""
    exp = (topic or {}).get("experience")
    facts = (topic or {}).get("facts") or ""

    if exp and exp.get("body"):
        exp_block = f"【作者經歷庫條目】（只能照「怎麼用」允許的寫法帶出作者的判斷）\n{exp['body']}"
        mid_rule = (
            "中間段落：只能照上面經歷庫條目裡「怎麼用」允許的寫法帶出作者的判斷；"
            "不得編造作者的經歷、金額、持股、時間、對話。"
        )
    else:
        exp_block = "【作者經歷庫條目】無"
        mid_rule = "中間段落：不要寫作者做過什麼，只談這個數字讓人卡住的抉擇。"

    if facts:
        facts_block = f"【查證素材】\n{facts}\n\n"
        lead_rule = (
            "2. 第一段講大家以為怎樣，第二段用一到兩個數字說其實怎樣（只能用素材裡的數字和寫法），"
            "中間可以帶作者的判斷，最後一段問讀者會站哪一邊；不寫「影片」「短片」。\n"
        )
    else:
        facts_block = ""
        lead_rule = (
            "2. 第一段：用這則新聞裡的數字講時事哪裡反常。數字只能用新聞標題（與上面經歷素材）裡原本就有的，"
            "不准自己算、不准補。只能根據標題寫，不要補標題沒有的事實（原因、人名、公司說法、後續發展）。\n"
        )

    return (
        "請用第一人稱「我」（作者本人）寫一則 Substack Note（站內短動態）。\n\n"
        f"【今日時事】\n"
        f"標題：{title}\n"
        f"來源：{source}\n\n"
        f"{facts_block}"
        f"{exp_block}\n\n"
        "【寫作規則】\n"
        f"1. 繁體中文、台灣用語，第一人稱「我」，分 3～5 段（段落間空一行），"
        f"總字數 {MIN_CHARS}～{MAX_CHARS} 字（不含空白），純文字。\n"
        f"{lead_rule}"
        f"3. {mid_rule}\n"
        "4. 最後一段：問讀者會站哪一邊（一定要有問號），不說教、不給標準答案。\n"
        "5. 不放網址（http / www.）、hashtag（#）、@；不提瑞瑞、AI 同事；不要叫人訂閱。\n"
        "6. 只輸出 Note 本文，前後不要加任何說明、標題、引號或程式碼圍欄。"
    )


def _extract_numbers(text: str) -> list[str]:
    norm = (text or "").translate(_FULLWIDTH_TRANS)
    return [m.replace(",", "") for m in _NUM_RE.findall(norm)]


def check_note(note: str, allowed: str) -> list[str]:
    """檢查產出的 Note；回傳問題清單（空清單代表通過）。"""
    text = (note or "").strip()
    issues: list[str] = []

    char_count = len(re.sub(r"\s+", "", text))
    if not (MIN_CHARS <= char_count <= MAX_CHARS):
        issues.append(f"字數 {char_count}，要在 {MIN_CHARS}–{MAX_CHARS} 字之間（不含空白）")

    paras = [p.strip() for p in text.splitlines() if p.strip()]
    if not (MIN_PARAS <= len(paras) <= MAX_PARAS):
        issues.append(f"段數為 {len(paras)} 段，要在 {MIN_PARAS}–{MAX_PARAS} 段之間")

    if _URL_OR_TAG_RE.search(text):
        issues.append("不能包含網址或標籤（http、www.、#、@）")

    matched_ai = False
    for forbidden in ("瑞瑞", "AI 同事", "AI同事"):
        if forbidden in text:
            issues.append(f"不能提到「{forbidden}」")
            if "同事" in forbidden:
                matched_ai = True
    if not matched_ai and _AI_COLLEAGUE_RE.search(text):
        issues.append("不能提到「AI 同事」")

    if not paras or not re.search(r"[？?]", paras[-1]):
        issues.append("最後一段要問讀者問題（需要問號）")

    allowed_nums = set(_extract_numbers(allowed or ""))
    seen: set[str] = set()
    for num in _extract_numbers(text):
        if num not in allowed_nums and num not in seen:
            seen.add(num)
            issues.append(f"數字 {num} 不在素材裡")

    return issues


def _is_wrapped_by(text: str, open_ch: str, close_ch: str) -> bool:
    if len(text) < 2 or text[0] != open_ch or text[-1] != close_ch:
        return False
    if open_ch == close_ch:
        return True
    depth = 0
    for i, ch in enumerate(text):
        if ch == open_ch:
            depth += 1
        elif ch == close_ch:
            depth -= 1
            if depth == 0 and i < len(text) - 1:
                return False
    return depth == 0


def _clean_output(raw: str) -> str:
    text = (raw or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    while True:
        prev = text
        if text.startswith("```"):
            text = re.sub(r"^```[^\n]*\n?", "", text)
            text = re.sub(r"\s*```$", "", text)
            text = text.strip()
        for open_ch, close_ch in (("「", "」"), ("『", "』"), ('"', '"'), ("“", "”")):
            if _is_wrapped_by(text, open_ch, close_ch):
                text = text[1:-1].strip()
        if text == prev:
            break
    from src.locale_tw import fix_mainland_text
    return fix_mainland_text(text)[0]            # 簡體字、大陸用語由程式換掉，不用退稿


def write(topic: dict, *, chat, tries: int = 3) -> dict:
    """呼叫 chat(prompt) 最多 tries 次，直到通過 check_note。"""
    base_prompt = build_prompt(topic)
    allowed = allowed_text(topic)
    prompt = base_prompt
    text = ""
    issues: list[str] = ["未嘗試"]

    for attempt in range(1, max(tries, 0) + 1):
        try:
            raw = chat(prompt)
            text = _clean_output(str(raw) if raw is not None else "")
            issues = check_note(text, allowed)
        except Exception as exc:
            text = ""
            issues = [f"呼叫模型失敗：{exc}"]

        if not issues:
            return {"ok": True, "text": text, "tries": attempt}

        feedback = "\n".join(f"- {issue}" for issue in issues)
        prompt = f"{base_prompt}\n\n【上一版未通過檢查，請修正以下問題】\n{feedback}"

    return {"ok": False, "text": text, "issues": issues, "tries": tries}


def _row_date_iso(row: dict) -> str:
    d = row.get("date")
    if isinstance(d, datetime):
        return d.date().isoformat()
    if isinstance(d, date):
        return d.isoformat()
    return d if isinstance(d, str) else ""


def already_posted(day: date, rows) -> bool:
    """rows 裡有任何一列 date == day.isoformat()。"""
    iso = day.isoformat()
    return any(isinstance(r, dict) and _row_date_iso(r) == iso for r in (rows or ()))


def recent_headlines(hours: int = 24, limit: int = 400, *, db_path=None) -> list[dict]:
    """從新聞庫撈最近 hours 小時、NEWS_FEEDS 裡的新聞標題（不做文章關鍵詞過濾）。"""
    from substack_radar.compose import NEWS_DB_PATH
    from substack_radar.notes_desk import NEWS_FEEDS

    try:
        conn = sqlite3.connect(str(db_path or NEWS_DB_PATH))
        try:
            feeds = tuple(NEWS_FEEDS) + EXTRA_FEEDS
            marks = ",".join("?" * len(feeds))
            rows = conn.execute(
                f"SELECT title, url, feed_name FROM news_items "
                f"WHERE feed_name IN ({marks}) "
                f"AND published_at >= datetime('now', '-{int(hours)} hours') "
                f"AND source_type != 'video' "
                f"ORDER BY published_at DESC LIMIT ?",
                (*feeds, int(limit)),
            ).fetchall()
        finally:
            conn.close()
    except Exception as exc:
        print(f"[DailyNote] ⚠️ 讀不到最近新聞：{str(exc)[:80]}")
        return []
    return [{"title": t or "", "url": u or "", "source": f or ""} for t, u, f in rows]


def _load_default_experiences_md() -> str:
    p = PRIVATE / "hsin_experiences.md"
    return p.read_text(encoding="utf-8") if p.exists() else ""


def _load_latest_snapshot_facts() -> dict:
    growth_dir = PRIVATE / "growth"
    if not growth_dir.exists():
        return {}
    candidates = sorted(
        (d for d in growth_dir.iterdir() if d.is_dir() and _DATE_DIR_RE.match(d.name)),
        key=lambda d: d.name,
        reverse=True,
    )
    for d in candidates:
        snap_path = d / "snapshot.json"
        if not snap_path.exists():
            continue
        try:
            data = json.loads(snap_path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("facts"), dict):
                return data["facts"]
        except Exception:
            continue
    return {}


def _load_posted_rows(path: Path) -> list[dict]:
    if not path.exists():
        return []
    rows: list[dict] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
            if isinstance(obj, dict):
                rows.append(obj)
        except json.JSONDecodeError:
            continue
    return rows


def _save_record(out_dir: Path, iso: str, rec: dict) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / f"{iso}.json").write_text(
        json.dumps(rec, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def run(
    day: date,
    *,
    headlines=None,
    experiences_md=None,
    snapshot_facts=None,
    posted_rows=None,
    chat=None,
    poster=None,
    live=None,
    out_dir=None,
    posted_path=None,
    shorts=None,
) -> dict:
    """每日時事 Note 主流程：先吃短影音查證好的題目，沒有或寫不過才走新聞標題。"""
    iso = day.isoformat()
    posted_file = Path(posted_path) if posted_path is not None else (PRIVATE / "notes_posted.jsonl")
    save_dir = Path(out_dir) if out_dir is not None else (PRIVATE / "daily_notes")

    rows = _load_posted_rows(posted_file) if posted_rows is None else list(posted_rows)
    if already_posted(day, rows):
        return {"date": iso, "status": "skipped", "reason": "already_posted"}

    cutoff = (day - timedelta(days=RECENT_DAYS)).isoformat()
    used_titles = {
        r["headline"]
        for r in rows
        if isinstance(r, dict)
        and r.get("kind") == "daily_news"
        and r.get("headline")
        and _row_date_iso(r) >= cutoff
    }

    if experiences_md is None:
        experiences_md = _load_default_experiences_md()
    exps = load_experiences(experiences_md)

    if shorts is None:
        from substack_radar import research_pack, shorts_topic

        # 短影音查證好的題目 → 每週深度研究的備用題庫（2026-12-22）→ 都沒有才用新聞標題
        shorts_fn = lambda d, u: shorts_topic.latest(d, used_titles=u) or research_pack.bank_topic(d, used_titles=u)
    else:
        shorts_fn = shorts

    def _get_chat():
        nonlocal chat
        if chat is None:
            from substack_radar import noon_notes

            chat = lambda p: noon_notes._agy_chat(p)[0]
        return chat

    topic = None
    written = None
    source_from = "news"

    short_item = shorts_fn(day, used_titles)
    if short_item:
        short_title = short_item.get("title") or ""
        short_axis = short_item.get("axis") or ""
        short_url = short_item.get("url") or ""
        short_facts = short_item.get("facts") or ""
        short_exp, _ = _match_experience(f"{short_title}\n{short_axis}", exps)
        short_topic = {
            "headline": {"title": short_axis, "url": short_url, "source": "就數論事"},
            "experience": short_exp,
            "score": 0,
            "facts": short_facts,
            "short_title": short_title,
        }
        short_written = write(short_topic, chat=_get_chat())
        if short_written["ok"]:
            topic = short_topic
            written = short_written
            source_from = "shorts"

    if written is None:
        if headlines is None:
            headlines = recent_headlines()
        if snapshot_facts is None:
            snapshot_facts = _load_latest_snapshot_facts()
        prefer_words = prefer_words_from_snapshot(snapshot_facts)
        topic = pick_topic(headlines, exps, used_titles=used_titles, prefer_words=prefer_words)
        if topic is None:
            rec = {"date": iso, "status": "no_topic", "topic": None, "text": "", "issues": []}
            _save_record(save_dir, iso, rec)
            return rec
        written = write(topic, chat=_get_chat())
        source_from = "news"

    headline = topic["headline"]
    logged_headline = topic["short_title"] if source_from == "shorts" else headline.get("title", "")

    if not written["ok"]:
        rec = {
            "date": iso,
            "status": "failed",
            "from": source_from,
            "headline": logged_headline,
            "topic": topic,
            "text": written.get("text", ""),
            "issues": written.get("issues", []),
            "tries": written.get("tries", 0),
        }
        _save_record(save_dir, iso, rec)
        return rec

    text = written["text"]
    is_live = (os.environ.get(LIVE_ENV) == "1") if live is None else bool(live)
    if not is_live:
        rec = {
            "date": iso,
            "status": "dry_run",
            "from": source_from,
            "headline": logged_headline,
            "topic": topic,
            "text": text,
            "issues": [],
            "tries": written.get("tries", 0),
        }
        _save_record(save_dir, iso, rec)
        return rec

    if poster is None:
        from substack_radar import notes_desk

        poster = lambda t: notes_desk.post_note(t, "")

    url = poster(text)
    if url:
        stamp = datetime.now().isoformat(timespec="seconds")
        exp = topic.get("experience")
        log_row = {
            "date": iso,
            "url": url,
            "posted_at": stamp,
            "text": text,
            "kind": "daily_news",
            "headline": logged_headline,
            "headline_url": headline.get("url", ""),
            "experience": exp["id"] if exp else None,
            "from": source_from,
        }
        posted_file.parent.mkdir(parents=True, exist_ok=True)
        with posted_file.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(log_row, ensure_ascii=False) + "\n")
        rec = {
            "date": iso,
            "status": "posted",
            "from": source_from,
            "headline": logged_headline,
            "topic": topic,
            "text": text,
            "issues": [],
            "tries": written.get("tries", 0),
            "url": url,
        }
    else:
        rec = {
            "date": iso,
            "status": "post_failed",
            "from": source_from,
            "headline": logged_headline,
            "topic": topic,
            "text": text,
            "issues": [],
            "tries": written.get("tries", 0),
        }

    _save_record(save_dir, iso, rec)
    return rec


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="每日時事 Note：自動挑題、寫作、把關、貼出")
    ap.add_argument("--date", default=date.today().isoformat(), help="日期 YYYY-MM-DD（預設今天）")
    ap.add_argument("--dry-run", action="store_true", help="只存檔不貼出")
    args = ap.parse_args(argv)

    try:
        from dotenv import load_dotenv

        load_dotenv(REPO / ".env", override=True)
    except ImportError:
        pass

    day = date.fromisoformat(args.date)
    rec = run(day, live=False if args.dry_run else None)
    print(f"[DailyNote] {rec['date']} status={rec['status']}")
    if rec.get("url"):
        print(f"URL: {rec['url']}")
    if rec.get("text"):
        print("\n" + rec["text"])
    if rec.get("issues"):
        print("\nIssues: " + "；".join(rec["issues"]))
    return 0 if rec["status"] in {"posted", "dry_run", "skipped", "no_topic"} else 1


if __name__ == "__main__":
    sys.exit(main())
