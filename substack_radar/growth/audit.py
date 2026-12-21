from __future__ import annotations

from datetime import date
import json
import math
import re
import unicodedata

METRICS = {
    "posts": {"opened", "comments", "likes", "restacks", "subscribes"},
    "notes": {"note_likes", "note_replies", "note_restacks"},
    "growth": {"loyal", "week", "total"},
}
RULES = {
    "posts": {"vs_baseline", "count_at_least"},
    "notes": {"vs_baseline", "count_at_least"},
    "growth": {"point_increase"},
}
STOPPED_FAMILIES = {"notes": "Notes 已停（2026-12-20 主編決定：Notes 由系統自動發，每日一題改成訊號源）"}
RED_LINES_CJK = [
    "代發",
    "自動貼",
    "自動回覆",
    "代回",
    "買粉",
    "刷讚",
    "互刷",
    "假帳號",
    "關掉AI",
    "關閉AI",
    "隱藏AI",
    "拿掉AI",
    "編造",
    "虛構",
    "臉書",
    "抖音",
    "下廣告",
    "投廣告",
    "天天寄",
    "每天寄",
    "加寄",
    "推薦互換",
]
RED_LINES_ASCII_CI = ["Threads", "Facebook", "Instagram", "YouTube", "TikTok"]
RED_LINES_ASCII_CS = ["FB", "IG", "LINE"]
SAFE_INTS = {0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 14, 28, 30, 90, 100}

_URL_STRIP_RE = re.compile(r"https?://\S+")
_URL_FIND_RE = re.compile(r"""https?://[^\s"'<>）)」]+""")
_DATE_PATTERNS = (
    re.compile(r"(?<!\d)\d{4}-\d{1,2}-\d{1,2}(?!\d)"),
    re.compile(r"(?<!\d)\d{1,2}/\d{1,2}(?!\d)"),
    re.compile(r"(?<!\d)\d{1,2}\s*月\s*\d{1,2}\s*[日號]"),
    re.compile(r"(?<!\d)\d{4}\s*年"),
    re.compile(r"(?<!\d)\d{1,2}\s*月"),
)
_THOUSANDS_COMMA_RE = re.compile(r"(?<=\d),(?=\d{3}(?!\d))")
_NUMBER_TOKEN_RE = re.compile(r"(?<![A-Za-z0-9_.])\d+(?:\.\d+)?")
_ASCII_CI_RES = [
    (phrase, re.compile(rf"(?<![A-Za-z]){re.escape(phrase)}(?![A-Za-z])", re.IGNORECASE))
    for phrase in RED_LINES_ASCII_CI
]
_ASCII_CS_RES = [
    (phrase, re.compile(rf"(?<![A-Za-z]){re.escape(phrase)}(?![A-Za-z])"))
    for phrase in RED_LINES_ASCII_CS
]
_CJK_COMPACT = [(phrase, re.sub(r"\s+", "", phrase).lower()) for phrase in RED_LINES_CJK]


def _is_num(val: object) -> bool:
    return isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(val)


def _is_int(val: object) -> bool:
    return isinstance(val, int) and not isinstance(val, bool)


def _decimals_from_num(val: int | float) -> int:
    if isinstance(val, int) and not isinstance(val, bool):
        return 0
    s = repr(val).lower()
    if "e" in s:
        mant, exp_str = s.split("e", 1)
        exp = int(exp_str)
        frac = len(mant.split(".", 1)[1]) if "." in mant else 0
        d = max(0, frac - exp)
    elif "." in s:
        d = len(s.split(".", 1)[1])
    else:
        d = 0
    return min(d, 6)


def _decimals_from_token(tok: str) -> int:
    if "." in tok:
        return min(len(tok.split(".", 1)[1]), 6)
    return 0


def _rounds_close(value: float, ref: float, decimals: int) -> bool:
    return abs(value - ref) <= 0.5 * (10 ** (-decimals)) + 1e-9


def _check_str_len(val: object, label: str, lo: int, hi: int, issues: list[str]) -> bool:
    if not isinstance(val, str):
        issues.append(f"[格式] {label} 必須是字串")
        return False
    n = len(val.strip())
    if n < lo or n > hi:
        issues.append(f"[格式] {label} 字數必須在 {lo}–{hi} 之間（目前 {n}）")
        return False
    return True


def _check_facts_used_format(
    items: object, label: str, lo: int, hi: int, issues: list[str]
) -> list[dict]:
    if not isinstance(items, list):
        issues.append(f"[格式] {label} 必須是清單")
        return []
    if len(items) < lo or len(items) > hi:
        issues.append(f"[格式] {label} 必須有 {lo}–{hi} 項（目前 {len(items)}）")
    valid: list[dict] = []
    for item in items:
        if not isinstance(item, dict):
            issues.append(f"[格式] {label} 項目必須是物件")
            continue
        k = item.get("key")
        v = item.get("value")
        if not isinstance(k, str) or not _is_num(v):
            issues.append(f"[格式] {label} 項目的 key 必須是字串、value 必須是數字")
            continue
        valid.append(item)
    return valid


def _check_facts_values(
    valid_facts: list[dict], snap_facts: dict, issues: list[str]
) -> None:
    for item in valid_facts:
        k = item["key"]
        v = item["value"]
        if k not in snap_facts:
            issues.append(f"[數字] 找不到 key：{k}")
            continue
        fact = snap_facts[k]
        if not _is_num(fact):
            issues.append(f"[數字] 找不到 key：{k}")
            continue
        d = _decimals_from_num(v)
        if not _rounds_close(float(v), float(fact), d):
            issues.append(f"[數字] {k} 實際是 {fact}，報告寫 {v}")


def _check_text_numbers(
    text: object,
    field_name: str,
    source_facts: list[dict],
    snap_facts: dict,
    issues: list[str],
) -> None:
    if not isinstance(text, str) or not text:
        return

    cleaned = _URL_STRIP_RE.sub(" ", text)
    for pat in _DATE_PATTERNS:
        cleaned = pat.sub(" ", cleaned)
    cleaned = _THOUSANDS_COMMA_RE.sub("", cleaned)

    key_ints: set[int] = set()
    ref_vals: list[float] = []
    for item in source_facts:
        k = item["key"]
        v = item["value"]
        for digits in re.findall(r"\d+", k):
            key_ints.add(int(digits))
        ref_vals.append(float(v))
        if k in snap_facts and _is_num(snap_facts[k]):
            ref_vals.append(float(snap_facts[k]))

    for match in _NUMBER_TOKEN_RE.finditer(cleaned):
        tok = match.group(0)
        is_int_tok = "." not in tok
        next_ch = cleaned[match.end() : match.end() + 1]
        is_pct = next_ch in ("%", "％")

        # (a) integer, not immediately followed by %/％, in SAFE_INTS
        if is_int_tok and not is_pct and int(tok) in SAFE_INTS:
            continue

        # (b) integer equal to a digit-run in a source fact key name
        if is_int_tok and int(tok) in key_ints:
            continue

        # (c) rounding-consistent with |v| or |v|*100
        tok_val = float(tok)
        d = _decimals_from_token(tok)
        matched = False
        for rv in ref_vals:
            av = abs(rv)
            if _rounds_close(tok_val, av, d) or _rounds_close(tok_val, av * 100.0, d):
                matched = True
                break
        if not matched:
            issues.append(f"[數字] 「{field_name}」裡的 {tok} 對不到引用的數字")


def _check_red_lines(text: object, issues: list[str]) -> None:
    if not isinstance(text, str) or not text:
        return
    compact = re.sub(r"\s+", "", text).lower()
    for phrase, compact_phrase in _CJK_COMPACT:
        if compact_phrase in compact:
            issues.append(f"[紅線] 提到「{phrase}」")
    for phrase, pat in _ASCII_CI_RES:
        if pat.search(text):
            issues.append(f"[紅線] 提到「{phrase}」")
    for phrase, pat in _ASCII_CS_RES:
        if pat.search(text):
            issues.append(f"[紅線] 提到「{phrase}」")


def _clean_title(s: str) -> str:
    return "".join(
        ch
        for ch in s
        if not ch.isspace() and not unicodedata.category(ch).startswith("P")
    )


def _bigrams(s: str) -> set[str]:
    if len(s) < 2:
        return {s} if s else set()
    return {s[i : i + 2] for i in range(len(s) - 1)}


def _title_jaccard(a: str, b: str) -> float:
    sa = _bigrams(_clean_title(a))
    sb = _bigrams(_clean_title(b))
    union = sa | sb
    if not union:
        return 0.0
    return len(sa & sb) / len(union)


def _check_proposal(
    prop: object,
    role: str,
    seen_ids: set[str],
    snap_facts: dict,
    issues: list[str],
) -> None:
    if not isinstance(prop, dict):
        issues.append("[格式] proposal 必須是物件")
        return

    pid = prop.get("id")
    id_pat = r"^O[12]$" if role == "ops" else (r"^M[12]$" if role == "market" else r"^[OM][12]$")
    if not isinstance(pid, str) or not re.match(id_pat, pid):
        issues.append(f"[格式] proposal id 不合法：{pid}")
    else:
        if pid in seen_ids:
            issues.append(f"[格式] proposal id 重複：{pid}")
        seen_ids.add(pid)

    _check_str_len(prop.get("title"), "proposal.title", 1, 24, issues)
    _check_str_len(prop.get("why"), "proposal.why", 1, 120, issues)
    _check_str_len(prop.get("change"), "proposal.change", 1, 120, issues)

    family = prop.get("family")
    family_ok = isinstance(family, str) and family in METRICS
    if not family_ok:
        issues.append(f"[格式] proposal.family 不合法：{family}")
    if isinstance(family, str) and family in STOPPED_FAMILIES:
        issues.append(f"[範圍] {STOPPED_FAMILIES[family]}，不提這類實驗")

    metric = prop.get("metric")
    if family_ok:
        if not isinstance(metric, str) or metric not in METRICS[family]:
            issues.append(f"[格式] proposal.metric 不合法：{metric}")
    elif not isinstance(metric, str):
        issues.append(f"[格式] proposal.metric 不合法：{metric}")

    rule = prop.get("rule")
    if not isinstance(rule, dict):
        issues.append("[格式] proposal.rule 必須是物件")
    else:
        rtype = rule.get("type")
        if family_ok:
            if not isinstance(rtype, str) or rtype not in RULES[family]:
                issues.append(f"[格式] proposal.rule.type 不合法：{rtype}")
            elif rtype == "vs_baseline":
                v = rule.get("min_lift_pct")
                if not _is_num(v) or not (5 <= v <= 100):
                    issues.append(f"[格式] min_lift_pct 必須是 5–100 的數字：{v}")
            elif rtype == "count_at_least":
                v = rule.get("count")
                if not _is_int(v) or not (1 <= v <= 8):
                    issues.append(f"[格式] count 必須是 1–8 的整數：{v}")
            elif rtype == "point_increase":
                v = rule.get("min_increase")
                if not _is_num(v) or not (0 < v <= 100):
                    issues.append(f"[格式] min_increase 必須是 0 < x <= 100 的數字：{v}")

    length = prop.get("length")
    if not _is_int(length):
        issues.append(f"[格式] proposal.length 必須是整數：{length}")
    elif family_ok:
        lo_len = 2 if family == "growth" else 3
        if not (lo_len <= length <= 8):
            issues.append(f"[格式] proposal.length 必須在 {lo_len}–8 之間：{length}")

    if (isinstance(rule, dict) and rule.get("type") == "count_at_least" and _is_int(rule.get("count"))
            and _is_int(length) and rule["count"] > length):
        # 2026-12-11 第一次會議：「接下來 6 則裡至少 8 則」這種不可能達成的門檻漏網，補上
        issues.append(f"[格式] count 不能比 length 大（{rule['count']} > {length}），那是不可能達成的門檻")

    owner = prop.get("owner")
    if owner not in ("system", "hsin"):
        issues.append(f"[格式] proposal.owner 必須是 system 或 hsin：{owner}")

    mins = prop.get("hsin_minutes_per_week")
    if not _is_int(mins) or not (0 <= mins <= 15):
        issues.append(f"[格式] hsin_minutes_per_week 必須是 0–15 的整數：{mins}")

    valid_facts = _check_facts_used_format(
        prop.get("facts_used"), "proposal.facts_used", 1, 6, issues
    )
    _check_facts_values(valid_facts, snap_facts, issues)
    _check_text_numbers(prop.get("why"), "why", valid_facts, snap_facts, issues)

    _check_red_lines(prop.get("title"), issues)
    _check_red_lines(prop.get("why"), issues)
    _check_red_lines(prop.get("change"), issues)


def check(
    report,
    snapshot: dict,
    *,
    role: str,
    history: list | None = None,
    today: str | None = None,
) -> list[str]:
    if not isinstance(report, dict):
        return ["[格式] 報告不是 JSON 物件"]

    snap_facts = (
        snapshot.get("facts")
        if isinstance(snapshot, dict) and isinstance(snapshot.get("facts"), dict)
        else {}
    )
    raw_urls = (
        snapshot.get("urls")
        if isinstance(snapshot, dict) and isinstance(snapshot.get("urls"), (list, set, tuple))
        else []
    )
    snap_urls = {u for u in raw_urls if isinstance(u, str)}

    issues: list[str] = []

    if role == "ops":
        _check_str_len(report.get("diagnosis"), "diagnosis", 1, 80, issues)
        valid_facts = _check_facts_used_format(
            report.get("facts_used"), "facts_used", 1, 10, issues
        )
        _check_facts_values(valid_facts, snap_facts, issues)
        _check_text_numbers(
            report.get("diagnosis"), "diagnosis", valid_facts, snap_facts, issues
        )
        _check_red_lines(report.get("diagnosis"), issues)
    elif role == "market":
        has_long_form_urls = any("/p/" in u for u in snap_urls)
        insights = report.get("insights")
        if not isinstance(insights, list):
            issues.append("[格式] insights 必須是清單")
        else:
            if not (1 <= len(insights) <= 3):
                issues.append(f"[格式] insights 必須有 1–3 項（目前 {len(insights)}）")
            for ins in insights:
                if not isinstance(ins, dict):
                    issues.append("[格式] insight 必須是物件")
                    continue
                _check_str_len(ins.get("finding"), "insight.finding", 1, 100, issues)
                examples = ins.get("examples")
                if not isinstance(examples, list):
                    issues.append("[格式] insight.examples 必須是清單")
                else:
                    if len(examples) > 3:
                        issues.append(
                            f"[格式] insight.examples 最多 3 項（目前 {len(examples)}）"
                        )
                    for ex in examples:
                        if not isinstance(ex, str):
                            issues.append("[格式] insight.examples 項目必須是字串")
                        elif not ex.startswith(("http://", "https://")) or ex in ("http://", "https://"):
                            issues.append(f"[連結] 不是有效的連結：{ex}")
                        elif has_long_form_urls and "/p/" not in ex:
                            issues.append(f"[範圍] 市場觀察的例子要用長文連結（網址有 /p/）：{ex}")
                ins_facts = _check_facts_used_format(
                    ins.get("facts_used"), "insight.facts_used", 0, 6, issues
                )
                _check_facts_values(ins_facts, snap_facts, issues)
                _check_text_numbers(
                    ins.get("finding"), "finding", ins_facts, snap_facts, issues
                )
                _check_red_lines(ins.get("finding"), issues)
    else:
        issues.append(f"[格式] 未知的 role：{role}")

    # Proposals
    proposals = report.get("proposals")
    prop_list: list = []
    if not isinstance(proposals, list):
        issues.append("[格式] proposals 必須是清單")
    else:
        if len(proposals) > 2:
            issues.append(f"[格式] proposals 最多 2 項（目前 {len(proposals)}）")
        seen_ids: set[str] = set()
        for prop in proposals:
            _check_proposal(prop, role, seen_ids, snap_facts, issues)
        prop_list = proposals

    # [連結]: scan all URLs in serialized report
    try:
        serialized = json.dumps(report, ensure_ascii=False, default=str)
    except Exception:
        serialized = str(report)
    for url in _URL_FIND_RE.findall(serialized):
        if url not in snap_urls:
            issues.append(f"[連結] 不是快照裡的連結：{url}")

    # [負擔]: total hsin_minutes_per_week for owner == "hsin"
    hsin_total = 0
    for prop in prop_list:
        if isinstance(prop, dict) and prop.get("owner") == "hsin":
            m = prop.get("hsin_minutes_per_week")
            if _is_int(m):
                hsin_total += m
    if hsin_total > 20:
        issues.append(f"[負擔] 主編每週要花 {hsin_total} 分鐘，超過 20")

    # [重複]: compare against rejected proposals in last 28 days
    if history and today and isinstance(history, list) and isinstance(today, str):
        try:
            today_date = date.fromisoformat(today)
        except ValueError:
            today_date = None
        if today_date is not None:
            recent_rejected: list[tuple[str, str]] = []
            for h in history:
                if not isinstance(h, dict) or h.get("decision") != "rejected":
                    continue
                h_date_str = h.get("date")
                h_title = h.get("title")
                if not isinstance(h_date_str, str) or not isinstance(h_title, str):
                    continue
                try:
                    h_date = date.fromisoformat(h_date_str)
                except ValueError:
                    continue
                delta = (today_date - h_date).days
                if 0 <= delta <= 28:
                    recent_rejected.append((h_date_str, h_title))
            for prop in prop_list:
                if not isinstance(prop, dict):
                    continue
                new_title = prop.get("title")
                if not isinstance(new_title, str) or not new_title.strip():
                    continue
                for old_date, old_title in recent_rejected:
                    if _title_jaccard(new_title, old_title) >= 0.5:
                        issues.append(
                            f"[重複] 〈{new_title}〉跟 {old_date} 沒選的〈{old_title}〉太像"
                        )

    return list(dict.fromkeys(issues))


def feedback(issues: list[str]) -> str:
    if not issues:
        return ""
    lines = ["上一版沒過稽核，只修下面這些地方，其他不要動："]
    lines.extend(f"- {issue}" for issue in issues)
    return "\n".join(lines)
