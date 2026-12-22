"""每天中午一題 → agy 寫一則 Notes → 主編看過全文、按「貼」才貼（2026-12-10 主編：「每天我們都挑一則問題意識給我選，
你用 agy 撰寫 note 貼出去」）。

12-04 起是每天中午給主編一則草稿、由他自己改自己貼；12-10 改成寫和貼都交給系統，但守住兩件事：
1. 內容只從他親口說過的話和他選的答案長出來（data/private/ 的當天紀錄、觀點帳本、經歷庫），
   程式把關：字數、段落、沒網址；數字、時間、人物、經歷用語只要他沒說過就退回重寫。
2. 一天最多一則，而且一定是主編看過全文、按了「貼」之後才跑 post。

用法（私人資料都在 data/private/，這支程式本身不含任何私人內容）：
  python -m substack_radar.noon_notes write --date 2026-12-10   # agy 寫、程式把關，不過就帶著問題重寫，最多 3 次
  python -m substack_radar.noon_notes show  --date 2026-12-10   # 印出要貼的全文和檢查結果
  python -m substack_radar.noon_notes post  --date 2026-12-10   # 主編按「貼」之後才跑
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import date, datetime
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
PRIVATE = REPO / "data" / "private"
POSTED_LOG = "notes_posted.jsonl"

MIN_CHARS, MAX_CHARS = 120, 250   # 不算空白和換行
MIN_PARAS, MAX_PARAS = 3, 6
WRITE_TRIES = 3
AI_NAME = "瑞瑞"                   # 2026-12-14 主編定：AI 同事叫瑞瑞（封面那隻愛問問題的單眼雷達機器人），Note 裡不用再寫「AI 同事」
AGY_TIMEOUT_S = 300

# 他說過的話裡沒有這些字，Note 就不准出現：寫了多半是在替他編人物、經歷、時間或金額（「AI 同事」例外）
RISKY_WORDS = ("老婆", "太太", "老公", "女兒", "兒子", "小孩", "孩子", "爸爸", "媽媽", "爸媽", "父親", "母親",
               "家人", "家裡", "同事", "老闆", "主管", "公司", "客戶", "朋友", "讀者", "留言",
               "曾經", "那年", "那天", "那次", "去年", "前年", "上週", "上個月", "昨天", "前幾天", "小時候",
               "賺了", "賠了", "虧了", "套牢", "畢業", "萬元", "萬塊", "塊錢", "美元", "台幣", "%", "％")
# 幕後用語：讀者不該看到
BACKSTAGE_WORDS = ("選項", "說明：", "素材", "逐字稿", "帳本", "經歷庫", "題庫", "每日一題")
# 中文數字＋單位（「一」不算，免得「一次」「有一天」這種日常說法被擋）
_ZH_QTY = re.compile(r"[二三四五六七八九十兩百千萬幾]+(?:個月|年|月|週|周|天|次|萬|千|百|元|塊|倍|檔|張|歲|篇|成)")
_EMOJI = re.compile("[\U0001F300-\U0001FAFF☀-➿️]")
_MONTHS = ("一月", "二月", "三月", "四月", "五月", "六月", "七月", "八月", "九月", "十月", "十一月", "十二月")

PROMPT = """你替 Hsin 寫一則 Substack Notes（站內短動態，給還沒訂閱的人看），用他的第一人稱，像他自己隨手發的一段話。
背景只是讓你理解他，不要寫進 Note：Hsin 白天上班、自己投資，頻道「主力爸爸我錯了」記錄一個人的想法怎麼轉彎；
讀者是領薪水、想讓生活翻身的人。

{material}

【最近貼過的 Notes】（不要重複這些的開頭和句型）
{recent}

規則：
1. 只能用上面他說過的話和他選的答案。不得編造經歷、事件、對話、心情、人物（家人、同事、公司、讀者）、金額、數字、時間。
2. 不算空白 {min_c}–{max_c} 字，分 {min_p}–5 段，段落之間空一行，每段 1–3 句。
3. 第一句直接丟出今天題目裡的兩難或反直覺的立場（2026-12-11 每週經營會議 E3，主編選定）：只能用題目和他的答案裡
   已經有的意思，不加新內容。接著寫成「我和瑞瑞」的對話（2026-12-10 主編選定；12-14 主編取名瑞瑞）：照實寫出瑞瑞問我的問題和我的回答，可以精簡成口語，
   但不能改意思、不能加我沒說的話；有追問就照順序寫下一來一往。最後一段才是我的一句感想，加上問讀者一個看完就想回答的
   具體問題（不要「你怎麼看」「歡迎留言」）。
4. 純文字：不放網址、hashtag、表情符號，不叫人訂閱，不提文章連結。
5. 自然的台灣繁體中文口語；不要「首先、其次」「總的來說」「值得注意的是」這類 AI 腔，不要冒號標題。
6. 一定要寫到瑞瑞，直接叫名字，不用寫「AI 同事」（2026-12-14 主編）；也不要寫「同事」，不要寫任何模型或工具名稱，也不要寫「選項」「帳本」這類幕後用語。

只輸出 Note 本文，放在 <note> 和 </note> 之間，前後不要加任何說明。"""


class NoteRefused(Exception):
    """不貼：沒過檢查、已經貼過或貼不出去。"""


def _zh_month(iso: str) -> str:
    try:
        return _MONTHS[int(iso[5:7]) - 1]
    except (ValueError, IndexError):
        return ""


def _path(day: date) -> Path:
    return PRIVATE / f"noon_{day.isoformat()}.json"


def load_day(day: date) -> dict:
    return json.loads(_path(day).read_text(encoding="utf-8"))


def save_day(day: date, data: dict) -> None:
    _path(day).write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def material(day: date, data: dict) -> str:
    """交給 agy 的「他說過的話」，也是檢查用的白名單：今天的題目、他選的答案（沒選的選項不算）、
    他親口補充的話，加上帳本和經歷庫裡今天記過的條目（含 related 指到的看法）。"""
    iso = day.isoformat()
    q = data.get("question") or {}
    lines = [f"【今天的問題意識】{q.get('text', '')}", "【他今天的回答】（他從選項裡選的；括號是那個選項附的一句說明）"]
    if q.get("answer"):
        lines.append(f"- {q['answer']}" + (f"（{q['answer_desc']}）" if q.get("answer_desc") else ""))
    fu = q.get("followup") or {}
    if fu.get("answer"):
        lines.append(f"- 追問「{fu.get('text', '')}」→ {fu['answer']}"
                     + (f"（{fu['answer_desc']}）" if fu.get("answer_desc") else ""))
    for words in data.get("hsin_words") or []:
        lines.append(f"- 他親口補充：「{words}」")

    ledger_path = PRIVATE / "belief_ledger.json"
    beliefs = json.loads(ledger_path.read_text(encoding="utf-8")).get("beliefs", []) if ledger_path.exists() else []
    today = [b for b in beliefs if any(h.get("date") == iso for h in b.get("history", []))]
    related = {r for b in today for r in b.get("related", [])}
    picked = today + [b for b in beliefs if b.get("id") in related and b not in today]
    said = []
    for b in picked:
        for h in b.get("history", []):
            when = f"{h.get('date', '')}（{_zh_month(h.get('date', ''))}）"
            if h.get("quote"):
                src = "文章" if str(h.get("source", "")).startswith("http") else "親口說"
                said.append(f"- {when}{src}：「{h['quote']}」")
            elif h.get("stance") and h.get("date") != iso and not str(h.get("source", "")).startswith("http"):
                said.append(f"- {when}他選的：{h['stance']}")
    if said:
        lines.append("【他以前說過的話】（引號內是原話，可以引用或改成白話；不可以加油添醋）")
        lines += said

    exp_path = PRIVATE / "hsin_experiences.md"
    if exp_path.exists():
        sections = re.split(r"(?m)^(?=## )", exp_path.read_text(encoding="utf-8"))
        hits = [s.strip() for s in sections if iso in s]
        if hits:
            lines.append("【他的經歷和界線】（只能寫到這裡的程度；「怎麼用」那行是規則）")
            lines += hits
    return "\n".join(lines)


def check(note: str, allowed: str, *, ruirui: bool = True) -> list[str]:
    """回傳沒過的地方（空清單＝可以給主編看）。只擋程式抓得到的；有沒有編造，還要人再看一次。"""
    from substack_radar.headline_desk import _numbers
    from substack_radar.lessons import BANNED_WORDS
    from substack_radar.notes_desk import _NOTE_FORMULA
    from substack_radar.style_gate import _STOCK_PATTERNS, STOCK_PHRASES

    text = (note or "").strip()
    allowed = allowed or ""
    if not text:
        return ["是空的"]
    issues = []
    n = len(re.sub(r"\s", "", text))
    if not MIN_CHARS <= n <= MAX_CHARS:
        issues.append(f"字數 {n}，要 {MIN_CHARS}–{MAX_CHARS} 字（不算空白）")
    paras = [p for p in re.split(r"\n+", text) if p.strip()]
    if not MIN_PARAS <= len(paras) <= MAX_PARAS:
        issues.append(f"分了 {len(paras)} 段，要 {MIN_PARAS}–{MAX_PARAS} 段（段落之間空一行）")
    if re.search(r"https?://|www\.|#\S|@\w", text):
        issues.append("不能有網址、hashtag 或 @")
    if _EMOJI.search(text):
        issues.append("不要表情符號")
    if "我" not in text:
        issues.append("要用第一人稱「我」")
    # ruirui=False：一站式投稿的 Note 不是每日一題的問答，不必出現瑞瑞
    if ruirui and AI_NAME not in text:
        issues.append(f"要寫成「我和{AI_NAME}」的對話（2026-12-10 主編選定的寫法，12-14 取名{AI_NAME}）")
    if re.search(r"AI\s*同事", text):
        issues.append(f"不用寫「AI 同事」，直接叫{AI_NAME}（2026-12-14 主編）")
    if paras and not re.search(r"[？?]", paras[-1]):
        issues.append("最後一段要問讀者一個具體的問題")
    extra = sorted(_numbers(text) - _numbers(allowed))
    if extra:
        issues.append(f"這些數字他沒說過：{'、'.join(extra)}")
    plain, plain_allowed = re.sub(r"AI\s*同事", "", text), re.sub(r"AI\s*同事", "", allowed)
    risky = [w for w in RISKY_WORDS if w in plain and w not in plain_allowed]
    if risky:
        issues.append(f"這些字他沒說過，可能在編經歷或人物：{'、'.join(risky)}")
    qty = sorted(q for q in set(_ZH_QTY.findall(text)) if q not in allowed)
    if qty:
        issues.append(f"這些時間或數量他沒說過：{'、'.join(qty)}")
    leak = [w for w in BACKSTAGE_WORDS + tuple(BANNED_WORDS) if w in text]
    if leak:
        issues.append(f"幕後用語或模型名稱不能出現：{'、'.join(leak)}")
    stock = [p for p in STOCK_PHRASES if p in text] + [label for pat, label in _STOCK_PATTERNS if pat.search(text)]
    formula = _NOTE_FORMULA.search(text)
    if formula:
        stock.append(formula.group(0))
    if stock:
        issues.append(f"AI 套話：{'、'.join(stock)}")
    return issues


def parse_note(raw: str) -> str:
    """只收 <note>…</note> 裡的字；統一換行、段落之間空一行、中英之間補空白，簡體字和大陸用語換掉。"""
    from src.locale_tw import fix_mainland_text
    from substack_radar.headline_desk import pangu

    m = re.search(r"<note>(.*?)</note>", raw or "", re.S)
    if not m:
        return ""
    paras = [p.strip() for p in re.split(r"\n+", m.group(1).replace("\r\n", "\n")) if p.strip()]
    return fix_mainland_text("\n\n".join(pangu(p) for p in paras))[0]


def _posted_rows() -> list[dict]:
    p = PRIVATE / POSTED_LOG
    if not p.exists():
        return []
    return [json.loads(line) for line in p.read_text(encoding="utf-8").splitlines() if line.strip()]


def _agy_chat(prompt: str) -> tuple[str, str]:
    """寫手鏈跟 FB 跟發一樣：agy 上最新的 Gemini 排第一；agy 全掛才走閘道開源模型、最後 Haiku。回（輸出, 模型）。"""
    from src.llm_brain import _agy_model_chain
    from substack_radar.quality_loop import (_run_agy_once, agy_family_dead, agy_is_dead, note_agy_failure,
                                             run_fallback_text)

    for model in _agy_model_chain():
        if agy_family_dead(model):
            continue
        try:
            return _run_agy_once(prompt, model, AGY_TIMEOUT_S), model
        except Exception as exc:
            note_agy_failure(exc, model)
            print(f"[NoonNotes] ⚠️ {model} 不可用：{str(exc)[:100]}")
        if agy_is_dead():
            break
    return run_fallback_text(prompt, AGY_TIMEOUT_S)


def write(day: date, *, chat=None, tries: int = WRITE_TRIES) -> dict:
    """agy 寫、程式檢查，沒過就把問題和上一版交回去重寫。過了存進 note；都沒過存進 note_rejected，note 不動。"""
    data = load_day(day)
    if data.get("note_posted"):
        raise NoteRefused(f"{day} 已經貼過了：{data['note_posted'].get('url')}")
    allowed = material(day, data)
    recent = [r.get("text", "") for r in _posted_rows()[-3:]]
    base = PROMPT.format(material=allowed, recent="\n---\n".join(recent) or "（還沒有）",
                         min_c=MIN_CHARS, max_c=MAX_CHARS, min_p=MIN_PARAS)
    chat = chat or _agy_chat
    feedback, note, issues, model, tried = "", "", ["還沒寫"], "", 0
    for tried in range(1, tries + 1):
        raw, model = chat(base + feedback)
        note = parse_note(raw)
        issues = check(note, allowed) if note else ["沒有照格式把 Note 放在 <note> 和 </note> 之間"]
        print(f"[NoonNotes] 第 {tried} 次（{model}）：{'過了' if not issues else '；'.join(issues)}")
        if not issues:
            break
        feedback = ("\n\n【上一版沒過，照這些問題改】\n- " + "\n- ".join(issues)
                    + f"\n上一版：\n{note or '（沒有照格式輸出）'}")
    meta = {"by": model, "tries": tried, "issues": issues, "written_at": datetime.now().isoformat(timespec="seconds")}
    if issues:
        data["note_rejected"] = note
    else:
        data["note"] = note
        data.pop("note_rejected", None)
    data["note_meta"] = meta
    save_day(day, data)
    return {"ok": not issues, "note": note, **meta}


def post(day: date, *, poster=None) -> str:
    """主編按「貼」之後才呼叫。貼之前再檢查一次；同一天已經貼過就不再貼。"""
    data = load_day(day)
    iso = day.isoformat()
    done = (data.get("note_posted") or {}).get("url") or next(
        (r.get("url") for r in _posted_rows() if r.get("date") == iso), None)
    if done:
        raise NoteRefused(f"{iso} 已經貼過一則了：{done}（一天只貼一則）")
    note = (data.get("note") or "").strip()
    issues = check(note, material(day, data))
    if issues:
        raise NoteRefused("沒過檢查，不貼：" + "；".join(issues))
    if poster is None:
        from substack_radar.notes_desk import post_note

        def poster(text):
            return post_note(text, "")   # 不附連結：附自己的文章那組 Notes 表現較差（×0.80）
    url = poster(note)
    if not url:
        raise NoteRefused("貼不出去（看上面的錯誤訊息）")
    stamp = datetime.now().isoformat(timespec="seconds")
    data["note_posted"] = {"url": url, "posted_at": stamp}
    save_day(day, data)
    with (PRIVATE / POSTED_LOG).open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"date": iso, "url": url, "posted_at": stamp, "text": note}, ensure_ascii=False) + "\n")
    return url


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="每日一題的 Notes：agy 寫、主編按「貼」才貼")
    ap.add_argument("action", choices=("write", "show", "post"))
    ap.add_argument("--date", default=date.today().isoformat())
    args = ap.parse_args(argv)
    day = date.fromisoformat(args.date)
    try:
        if args.action == "write":
            out = write(day)
            print(out["note"] if out["ok"] else f"❌ 寫了 {out['tries']} 次都沒過：{'；'.join(out['issues'])}")
            return 0 if out["ok"] else 2
        if args.action == "show":
            data = load_day(day)
            note = data.get("note") or ""
            print(note or "（還沒有過關的 Note）")
            issues = check(note, material(day, data)) if note else ["還沒有"]
            print("\n檢查：" + ("過了" if not issues else "；".join(issues)))
            if data.get("note_posted"):
                print(f"已貼出：{data['note_posted']['url']}")
            return 0 if not issues else 2
        from dotenv import load_dotenv

        load_dotenv(REPO / ".env", override=True)
        print(f"✅ 已貼出：{post(day)}")
        return 0
    except NoteRefused as exc:
        print(f"⛔ {exc}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
