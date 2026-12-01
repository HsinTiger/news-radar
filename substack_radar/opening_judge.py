"""開場判讀：模型只讀前三段，判斷「有沒有一個真實的人或時刻」「讀不讀得出作者的想法在轉彎」。

任一題答否，就只重寫開場一次；判讀或重寫失敗一律放行，絕不擋稿、絕不丟例外。
"""
from __future__ import annotations

import json
import os
import re

_HEADING_SPLIT = re.compile(r"^#{2,4}\s", flags=re.M)
_ITALIC_SUBTITLE = re.compile(r"\*(?!\*)(?!\s)[^*]+\*")
_HR_LINE = re.compile(r"-{3,}")
_OPENING_BLOCK = re.compile(r"<<<OPENING>>>\s*(.+?)\s*<<<END>>>", re.S)

JUDGE_PROMPT = """你是電子報的總編輯。下面是一篇文章的開場（前三段），請只看這幾段，回答兩個是非題：

1. 「有人或時刻」：開場有沒有出現一個具體的人做了什麼，或一個具體的時刻／場景？
   - 如果是「主講者認為……」「這集談了……」「某公司宣布……」這種報告式轉述，答 false。
   - 真的有一個具體的人的動作、對話、遭遇，或一個具體時刻，答 true。
2. 「想法轉彎」：讀不讀得出作者原本怎麼想、被什麼卡住或挑戰（思考有轉折）？
   - 讀得出作者原本的想法被什麼打破、卡住或拉扯，答 true；只是平鋪直敘介紹主題或整理重點，答 false。

=== 開場前三段 ===
{opening}

=== 輸出格式（最高優先）===
只輸出一個 JSON 物件，不要有其他文字：
{{"有人或時刻": true, "想法轉彎": true, "理由": "一句話說明"}}
"""

REWRITE_PROMPT = """你是這篇文章的作者。總編輯看完你的開場後給了這個意見：
{reason}

請只重寫開場（第一個小標之前的內容），第一個小標之後的正文一個字都不會動。
規則：
- 開場要從一個真實的人或一個具體的時刻寫起，不要用報告式轉述（「主講者認為…」「這集談了…」）。
- 要讓讀者讀得出你原本怎麼想、被什麼卡住或挑戰（想法怎麼轉彎）。
- 不要用「假設你」開場。
- 只能用原本開場和下面素材裡有的事實與數字，不要自己編造任何數字。
- 不要出現「素材」「逐字稿」「研究來源」這類查證過程的字眼。
- 控制篇幅，自然銜接第一個小標之後的正文。

=== 原本的開場 ===
{lead}

=== 第一個小標之後（只供參考，不准改）===
{rest}

=== 素材（查數字用）===
{pack}

=== 輸出格式（最高優先）===
只輸出新的開場，用下面兩行包起來，中間不要有其他說明：
<<<OPENING>>>
（新的開場）
<<<END>>>
"""


def opening_paragraphs(article_md: str, n: int = 3) -> list[str]:
    """取第一個 ##/###/#### 小標之前的前 n 個正文段落。"""
    if n <= 0:
        return []
    head = _HEADING_SPLIT.split(article_md or "", maxsplit=1)[0]
    out: list[str] = []
    for raw_block in re.split(r"\n\s*\n", head):
        lines = [ln for ln in raw_block.splitlines() if not ln.lstrip().startswith("#")]
        s = "\n".join(lines).strip()
        if not s:
            continue
        if s.startswith(">"):
            continue
        if s.startswith("**Subtitle"):
            continue
        if _ITALIC_SUBTITLE.fullmatch(s):
            continue
        if _HR_LINE.fullmatch(s):
            continue
        out.append(s)
        if len(out) >= n:
            break
    return out


def judge_opening(article_md: str, chat=None) -> dict | None:
    """判讀開場前三段。失敗或關閉一律回 None（放行）。"""
    try:
        if os.getenv("OPENING_JUDGE") == "0":
            return None
        paras = opening_paragraphs(article_md, n=3)
        if len("".join(paras)) < 40:
            return None
        prompt = JUDGE_PROMPT.format(opening="\n\n".join(paras))
        if chat is None:
            from substack_radar import quality_loop
            raw = quality_loop._oss_chat("audit", prompt, 600)
        else:
            raw = chat(prompt)
        if not isinstance(raw, str):
            return None
        start = raw.find("{")
        if start < 0:
            return None
        data, _ = json.JSONDecoder(strict=False).raw_decode(raw, start)
        if not isinstance(data, dict):
            return None
        if "有人或時刻" not in data or "想法轉彎" not in data:
            return None
        a = data["有人或時刻"]
        b = data["想法轉彎"]
        if not isinstance(a, bool) or not isinstance(b, bool):
            return None
        reason = str(data.get("理由") or "").strip()[:200]
        return {
            "pass": a and b,
            "有人或時刻": a,
            "想法轉彎": b,
            "理由": reason,
        }
    except Exception:
        return None


def rewrite_opening(article_md: str, reason: str, pack: str, chat=None) -> tuple[str, bool]:
    """只重寫第一個小標之前的開場一次。任何失敗一律回 (article_md, False)。"""
    try:
        from substack_radar import aeo_gate, quality_loop, style_gate

        lead, rest = quality_loop._split_lead(article_md)
        if not rest.strip():
            return article_md, False
        prompt = REWRITE_PROMPT.format(
            reason=str(reason or "").strip(),
            lead=lead.strip(),
            rest=rest[:2500],
            pack=(pack or "")[:60000],
        )
        if chat is None:
            raw = quality_loop.run_writer_text(prompt, quality_loop.AUDIT_TIMEOUT_S)[0]
        else:
            raw = chat(prompt)
        if not isinstance(raw, str):
            return article_md, False
        m = _OPENING_BLOCK.search(raw)
        new_lead = m.group(1).strip() if m else ""
        if len(new_lead) < 30:
            return article_md, False
        allowed = quality_loop._plain_numbers(lead) | quality_loop._plain_numbers(pack or "")
        if quality_loop._plain_numbers(new_lead) - allowed:
            return article_md, False
        cleaned_lead = re.sub(r"\]\([^)]*\)", "]", new_lead)
        if style_gate._PROCESS_LEAK.search(cleaned_lead):
            return article_md, False
        first_paras = opening_paragraphs(new_lead, n=1)
        if new_lead.lstrip().startswith("假設你") or (first_paras and first_paras[0].startswith("假設你")):
            return article_md, False
        candidate = new_lead + "\n\n" + rest.lstrip()
        if any(v.rule.startswith("A1") for v in aeo_gate.check(candidate)):
            return article_md, False
        return candidate, True
    except Exception:
        return article_md, False
