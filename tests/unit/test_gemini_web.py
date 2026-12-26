"""Gemini 網頁版寫手（2026-12-21 主編：寫稿先用網頁版，不行才 agy，再不行才 Claude）。

測：開關、暫停、鎖、「答完了沒」的判斷，以及三個接點（寫稿主迴圈、小修／重寫、週會）——
網頁版失敗時一定要照舊走 agy。全部用假頁面／假函式，絕不開真的 Chrome（conftest 也擋著）。
"""
from __future__ import annotations

import asyncio
import csv
import fcntl
import os
import types
from datetime import datetime, timedelta

import pytest
from pydantic import BaseModel

from src import gemini_web as gw

NEON = "Gemini Neon (High)"


@pytest.fixture
def web_on(monkeypatch, tmp_path):
    prof = tmp_path / "profile"
    prof.mkdir()
    monkeypatch.setattr(gw, "PROFILE", prof)
    monkeypatch.setenv("GEMINI_WEB", "1")
    monkeypatch.delenv("GEMINI_WEB_MODE", raising=False)
    monkeypatch.setattr(gw, "sys", types.SimpleNamespace(platform="darwin"))
    monkeypatch.setattr(gw, "_ensure_chrome", lambda: None)
    return prof


def _calls():
    from src import run_log
    path = run_log.LOG_DIR / "llm_calls.csv"
    if not path.exists():
        return []
    with open(path, encoding="utf-8") as f:
        return [(r["provider"], r["ok"]) for r in csv.DictReader(f)]


# ---------- 開關與暫停 ----------

def test_mode_for_routes_gemini_only(monkeypatch):
    monkeypatch.delenv("GEMINI_WEB_MODE", raising=False)
    assert gw.mode_for(NEON) == "Neon"
    assert gw.mode_for("Gemini Hydrogen (Medium)") == "Neon"   # 氦遇長題答非所問（12-21 實測），一律 Neon
    assert gw.mode_for("gemini-4-carbon-high") == "Neon"       # Carbon 要 Ultra，Pro 帳號沒有
    assert gw.mode_for("Claude Sonnet 5.5 (High)") is None
    assert gw.mode_for(None) is None


def test_enabled_needs_switch_mac_and_profile(web_on, monkeypatch):
    assert gw.enabled()
    monkeypatch.setenv("GEMINI_WEB", "0")
    assert not gw.enabled()
    monkeypatch.setenv("GEMINI_WEB", "1")
    monkeypatch.setattr(gw, "sys", types.SimpleNamespace(platform="linux"))   # 雲端排程沒有這個 Chrome
    assert not gw.enabled()
    monkeypatch.setattr(gw, "sys", types.SimpleNamespace(platform="darwin"))
    monkeypatch.setattr(gw, "PROFILE", web_on / "missing")
    assert not gw.enabled()


def test_wants_respects_off_pause_length_and_failures(web_on, monkeypatch):
    assert gw.wants(NEON, "短題")
    assert not gw.wants("Claude Opus 5.5 (High)", "短題")
    with gw.off():
        assert not gw.wants(NEON, "短題")
    assert gw.wants(NEON)                                   # off() 只管那一段
    assert not gw.wants(NEON, "字" * (gw.MAX_CHARS + 1))
    monkeypatch.setattr(gw, "_fails", gw.MAX_FAILS_PER_PROCESS)
    assert not gw.wants(NEON)
    monkeypatch.setattr(gw, "_fails", 0)
    gw.pause("captcha", "測試")
    assert not gw.wants(NEON)


def test_pause_lengths_and_expiry():
    now = datetime(2026, 12, 21, 6, 0)
    gw.pause("login", "要重新登入", now=now)
    info = gw.paused(now=now + timedelta(hours=11, minutes=59))
    assert info and info["kind"] == "login"
    assert gw.paused(now=now + timedelta(hours=12, minutes=1)) is None
    gw.pause("quota", "上限", now=now)
    assert gw.paused(now=now + timedelta(hours=4, minutes=59))
    assert gw.paused(now=now + timedelta(hours=5, minutes=1)) is None


# ---------- ask() ----------

def test_ask_success_resets_failures(web_on, monkeypatch):
    monkeypatch.setattr(gw, "_fails", 1)
    seen = {}

    def fake_run(prompt, mode, wait_s):
        seen.update(prompt=prompt, mode=mode, wait_s=wait_s)
        return "答案"

    monkeypatch.setattr(gw, "_run", fake_run)
    assert gw.ask("題目", NEON, 600) == "答案"
    assert seen == {"prompt": "題目", "mode": "Neon", "wait_s": 600}
    assert gw._fails == 0


def test_ask_refuses_when_switched_off(monkeypatch):
    monkeypatch.setattr(gw, "_run", lambda *a: pytest.fail("關掉了還去開網頁"))
    with pytest.raises(gw.GeminiWebUnavailable) as ei:
        gw.ask("題目", NEON, 600)
    assert ei.value.kind == "skip"


def test_ask_captcha_pauses_and_raises(web_on, monkeypatch):
    def fake_run(*_a):
        raise gw.GeminiWebUnavailable("證明你是人類", "captcha")

    monkeypatch.setattr(gw, "_run", fake_run)
    with pytest.raises(gw.GeminiWebUnavailable) as ei:
        gw.ask("題目", NEON, 600)
    assert ei.value.kind == "captcha"
    assert gw.paused()["kind"] == "captcha"
    assert not gw.wants(NEON)


def test_ask_retries_once_on_non_answer(web_on, monkeypatch):
    calls = []

    def fake_run(*_a):
        calls.append(1)
        if len(calls) == 1:
            raise gw.GeminiWebUnavailable("答非所問：我只是個語言模型", "non_answer")
        return "第二次就好"

    monkeypatch.setattr(gw, "_run", fake_run)
    assert gw.ask("題目", NEON, 600) == "第二次就好"
    assert len(calls) == 2


def test_two_plain_errors_pause_for_an_hour(web_on, monkeypatch):
    def boom(*_a):
        raise RuntimeError("頁面爆了")

    monkeypatch.setattr(gw, "_run", boom)
    for _ in range(2):
        with pytest.raises(gw.GeminiWebUnavailable):
            gw.ask("題目", NEON, 600)
    assert gw.paused()["kind"] == "flaky"


def test_busy_lock_does_not_count_as_failure(web_on, monkeypatch):
    monkeypatch.setattr(gw, "LOCK_WAIT_S", 0)
    monkeypatch.setattr(gw, "_run", lambda *a: pytest.fail("鎖在別人手上還去開網頁"))
    gw.STATE_DIR.mkdir(parents=True, exist_ok=True)
    fd = os.open(gw.LOCK, os.O_RDWR | os.O_CREAT, 0o600)
    fcntl.flock(fd, fcntl.LOCK_EX)
    try:
        with pytest.raises(gw.GeminiWebUnavailable) as ei:
            gw.ask("題目", NEON, 600)
    finally:
        fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)
    assert ei.value.kind == "busy"
    assert gw._fails == 0 and gw.paused() is None


# ---------- 「答完了沒」：假頁面 ----------

def S(n, stop, copy, text):
    return {"n": n, "stop": stop, "copy": copy, "text": text}


class _Loc:
    def __init__(self, page, kind):
        self.page, self.kind = page, kind

    @property
    def first(self):
        return self

    @property
    def last(self):
        return self

    def count(self):
        st = self.page.state
        return {"resp": st["n"], "copy": int(st["copy"]), "md": 1}.get(self.kind, 0)

    def locator(self, sel):
        return _Loc(self.page, "copy" if sel == gw.SEL_COPY else "md")

    def inner_text(self, timeout=None):
        return self.page.state["text"]

    def click(self, timeout=None):
        self.page.clicked.append(self.kind)


class _Page:
    url = "https://gemini.google.com/app"

    def __init__(self, states, copied=None):
        self.states, self.i, self.copied, self.clicked = states, 0, copied, []

    @property
    def state(self):
        return self.states[min(self.i, len(self.states) - 1)]

    def wait_for_timeout(self, _ms):
        self.i += 1

    def locator(self, sel):
        return _Loc(self, "resp" if sel == gw.SEL_RESP else "other")

    def evaluate(self, js):
        if js == gw.JS_STOP_VISIBLE:
            return self.state["stop"]
        if js == gw.JS_COPY_HOOK:
            return None
        if "__nrCopied" in js:
            return self.copied
        return ""


def test_wait_answer_waits_for_stop_button_and_stable_text():
    page = _Page([S(0, False, False, ""), S(1, True, False, "寫到一半"), S(1, True, False, "寫到一半，還在寫"),
                  S(1, False, True, "完整答案"), S(1, False, True, "完整答案")], copied="完整答案（複製鈕）")
    assert gw._wait_answer(page, 0, 120) == "完整答案（複製鈕）"
    assert "copy" in page.clicked


def test_wait_answer_falls_back_to_markdown_text():
    page = _Page([S(1, False, True, "畫面上的答案")] * 3, copied=None)
    assert gw._wait_answer(page, 0, 120) == "畫面上的答案"


def test_short_limit_reply_counts_as_quota():
    t = "你已達到今天的使用上限，請稍後再試。"
    with pytest.raises(gw.GeminiWebUnavailable) as ei:
        gw._wait_answer(_Page([S(1, False, True, t)] * 3, copied=t), 0, 120)
    assert ei.value.kind == "quota"


def test_long_answer_mentioning_limits_is_fine():
    t = "台股融資餘額已達上限的說法不對。" + "內容" * 300
    assert gw._wait_answer(_Page([S(1, False, True, t)] * 3, copied=t), 0, 120) == t


def test_non_answer_is_flagged():
    t = "我只是個語言模型，對這個內容無法了解或回應，所以無法幫上忙。"
    with pytest.raises(gw.GeminiWebUnavailable) as ei:
        gw._wait_answer(_Page([S(1, False, True, t)] * 3, copied=t), 0, 120)
    assert ei.value.kind == "non_answer"


def test_wait_answer_gives_up_after_deadline(monkeypatch):
    clock = iter(range(0, 100_000, 50))
    monkeypatch.setattr(gw, "time", types.SimpleNamespace(monotonic=lambda: next(clock), sleep=lambda s: None))
    with pytest.raises(gw.GeminiWebUnavailable, match="還沒答完"):
        gw._wait_answer(_Page([S(1, True, False, "一直在寫")]), 0, 120)


def test_login_redirect_is_reported_as_login():
    page = _Page([S(0, False, False, "")])
    page.url = "https://accounts.google.com/v3/signin/identifier?continue=https://gemini.google.com"
    with pytest.raises(gw.GeminiWebUnavailable) as ei:
        gw._wait_answer(page, 0, 120)
    assert ei.value.kind == "login"


# ---------- 接點一：小修／重寫／稽核（quality_loop._run_agy_once） ----------

def test_quality_loop_uses_web_first(monkeypatch):
    from substack_radar import quality_loop as ql
    monkeypatch.setattr(ql, "_web_wants", lambda m, p="": True)
    monkeypatch.setattr(gw, "ask", lambda prompt, model, timeout_s=None: "網頁版的稿")
    monkeypatch.setattr(ql, "_run_agy_once_impl", lambda *a: pytest.fail("網頁版成功就不該叫 agy"))
    assert ql._run_agy_once("題目", NEON, 600) == "網頁版的稿"
    assert ql._LAST_PROVIDER["name"] == "gemini_web"
    assert _calls() == [("gemini_web", "Y")]


def test_quality_loop_falls_back_to_agy_when_web_fails(monkeypatch):
    from substack_radar import quality_loop as ql

    def web_fail(prompt, model, timeout_s=None):
        raise gw.GeminiWebUnavailable("要重新登入", "login")

    monkeypatch.setattr(ql, "_web_wants", lambda m, p="": True)
    monkeypatch.setattr(gw, "ask", web_fail)
    monkeypatch.setattr(ql, "_run_agy_once_impl", lambda prompt, model, timeout_s: "agy 的稿")
    assert ql._run_agy_once("題目", NEON, 600) == "agy 的稿"
    assert ql._LAST_PROVIDER["name"] == "antigravity_cli"
    assert _calls() == [("gemini_web", "N"), ("antigravity_cli", "Y")]


def test_quality_loop_does_not_call_dead_agy_after_web_fails(monkeypatch):
    from src import llm_brain
    from substack_radar import quality_loop as ql

    def web_fail(prompt, model, timeout_s=None):
        raise gw.GeminiWebUnavailable("頁面改版", "error")

    monkeypatch.setattr(llm_brain, "_AGY_DEAD_SNAPSHOT", {"gemini"})
    monkeypatch.setattr(ql, "_web_wants", lambda m, p="": True)
    monkeypatch.setattr(gw, "ask", web_fail)
    monkeypatch.setattr(ql, "_run_agy_once_impl", lambda *a: pytest.fail("agy 的 Gemini 沒額度還去叫"))
    with pytest.raises(RuntimeError, match="agy 這家也沒額度"):
        ql._run_agy_once("題目", NEON, 600)


def test_dead_gemini_family_still_gets_web(monkeypatch):
    from src import llm_brain
    from substack_radar import quality_loop as ql
    monkeypatch.setattr(llm_brain, "_AGY_DEAD_SNAPSHOT", {"gemini", "claude"})
    monkeypatch.setattr(ql, "_web_wants", lambda m, p="": True)
    assert not ql.agy_family_dead(NEON)
    assert ql.agy_family_dead("Claude Opus 5.5 (High)")
    assert not ql.agy_is_dead()
    monkeypatch.setattr(ql, "_web_wants", lambda m, p="": False)
    assert ql.agy_family_dead(NEON) and ql.agy_is_dead()


def test_writer_label_says_web(monkeypatch):
    from substack_radar import quality_loop as ql
    monkeypatch.setenv("SUBSTACK_COMPOSER_BACKEND", "antigravity_cli,gateway,claude_cli")
    monkeypatch.setattr(ql, "_web_wants", lambda m, p="": True)
    monkeypatch.setattr(gw, "ask", lambda prompt, model, timeout_s=None: "重寫好的稿")
    monkeypatch.setattr("src.llm_brain._agy_model_chain", lambda: [NEON, "Claude Opus 5.5 (High)"])
    text, label = ql.run_writer_text("重寫", 600)
    assert text == "重寫好的稿"
    assert label.startswith("Gemini 網頁版")


# ---------- 接點二：週會不走網頁版（兩位鬼才要兩個不同模型） ----------

def test_growth_meeting_never_uses_web(monkeypatch):
    from substack_radar import quality_loop as ql
    from substack_radar.growth import meeting
    seen = []

    def fake_once(prompt, model, timeout_s):
        seen.append(gw._OFF.get())
        return "建議"

    monkeypatch.setattr(ql, "_run_agy_once", fake_once)
    monkeypatch.setattr(ql, "agy_family_dead", lambda m: False)
    out, model = meeting._agy_chat("題目", NEON)
    assert (out, model, seen) == ("建議", NEON, [True])
    assert gw._OFF.get() is False


# ---------- 接點三：寫稿主迴圈（llm_brain） ----------

class _Out(BaseModel):
    title: str


def test_try_agy_web_returns_parsed_json(monkeypatch):
    from src import llm_brain
    monkeypatch.setattr(gw, "ask", lambda prompt, model, timeout_s=None: '好的：```json\n{"title": "網頁版"}\n```')

    async def no_agy(*_a, **_k):
        raise AssertionError("網頁版成功就不該叫 agy")

    monkeypatch.setattr(llm_brain.asyncio, "create_subprocess_exec", no_agy)
    r = asyncio.run(llm_brain._try_agy(system="系統", prompt="題目", response_model=_Out, timeout_s=600,
                                       model_name=NEON, allow_web=True))
    assert r.data.title == "網頁版" and r.provider == "gemini_web"


def test_try_agy_web_only_does_not_call_agy(monkeypatch):
    from src import llm_brain

    def web_fail(*_a, **_k):
        raise gw.GeminiWebUnavailable("頁面改版", "error")

    async def no_agy(*_a, **_k):
        raise AssertionError("web_only 不准叫 agy")

    monkeypatch.setattr(gw, "ask", web_fail)
    monkeypatch.setattr(llm_brain.asyncio, "create_subprocess_exec", no_agy)
    r = asyncio.run(llm_brain._try_agy(system="系統", prompt="題目", response_model=_Out, timeout_s=600,
                                       model_name=NEON, allow_web=True, web_only=True))
    assert r.data is None and r.provider == "gemini_web" and "gemini_web" in r.raw_error
    assert _calls() == [("gemini_web", "N")]


def _fake_chain(monkeypatch, chain, dead=frozenset(), web_answers=False):
    from src import llm_brain
    calls = []

    async def fake_try_agy(**kw):
        calls.append((kw["model_name"], kw["allow_web"], kw["web_only"]))
        if kw["allow_web"] and web_answers:
            return llm_brain.LLMResult(data=_Out(title="網頁版"), provider="gemini_web", model="Gemini 網頁版 Neon")
        if kw["allow_web"] and kw["web_only"]:          # 跟真的 _try_agy 一樣：只試網頁版、失敗就回 gemini_web
            return llm_brain.LLMResult(data=None, provider="gemini_web", model="Gemini 網頁版 Neon",
                                       raw_error="gemini_web: 頁面改版")
        return llm_brain.LLMResult(data=None, provider="antigravity_cli", model=kw["model_name"],
                                   raw_error="schema 不合")

    monkeypatch.setattr(llm_brain, "_try_agy", fake_try_agy)
    monkeypatch.setattr(llm_brain, "_agy_available", lambda: True)
    monkeypatch.setattr(llm_brain, "_agy_model_chain", lambda: list(chain))
    monkeypatch.setattr(llm_brain, "_dead_families_snapshot", lambda: set(dead))
    monkeypatch.setattr(llm_brain, "_gemini_web_ok", lambda m: "gemini" in m.lower())
    monkeypatch.setattr(llm_brain, "AGY_RETRIES_PER_MODEL", 2)
    r = asyncio.run(llm_brain.call_for_json(system="s", prompt="p", response_model=_Out,
                                            backends=("antigravity_cli",)))
    return r, calls


def test_writer_loop_tries_web_once_then_agy(monkeypatch):
    r, calls = _fake_chain(monkeypatch, [NEON, "Gemini Hydrogen (Medium)"])
    assert r.data is None
    assert [c[1] for c in calls] == [True, False, False, False]      # 網頁版只試第一次
    assert not any(c[2] for c in calls)


def test_writer_loop_web_success_is_logged_as_web(monkeypatch):
    r, calls = _fake_chain(monkeypatch, [NEON, "Claude Opus 5.5 (High)"], web_answers=True)
    assert r.data.title == "網頁版" and len(calls) == 1
    assert _calls() == [("gemini_web", "Y")]


def test_dead_gemini_family_gets_web_only_once(monkeypatch):
    r, calls = _fake_chain(monkeypatch, [NEON, "Gemini Hydrogen (Medium)", "Claude Opus 5.5 (High)"],
                           dead={"gemini"})
    assert calls == [(NEON, True, True),
                     ("Claude Opus 5.5 (High)", False, False), ("Claude Opus 5.5 (High)", False, False)]


def test_failed_chain_after_web_only_is_logged_once_as_web(monkeypatch):
    # 只剩網頁版可試、網頁版又失敗：網頁版那筆失敗在 _try_agy 裡記，主迴圈收尾照舊記 agy，不重複記成網頁版。
    r, calls = _fake_chain(monkeypatch, [NEON], dead={"gemini"})
    assert r.data is None and calls == [(NEON, True, True)]
    assert _calls() == [("antigravity_cli", "N")]


# ---------- 2026-12-21：正文初稿和整篇重寫交給 agy ----------
# 實測同一份調研、同一套規則：網頁版只寫 1,350–1,700 字（規定 2,000 起），agy 寫 2,800–3,000 字。

def test_drafts_skip_web_unless_switched_on(monkeypatch):
    monkeypatch.delenv("GEMINI_WEB_DRAFT", raising=False)
    with gw.off_for_drafts():
        assert gw._OFF.get() is True
    assert gw._OFF.get() is False                      # 出了這段，標題台、調研摘要照樣先走網頁版
    monkeypatch.setenv("GEMINI_WEB_DRAFT", "1")
    with gw.off_for_drafts():
        assert gw._OFF.get() is False


def test_final_writer_call_runs_with_web_off(monkeypatch):
    from substack_radar import composer
    from tests.unit.test_substack_research_writer_contract import _brief, _sources

    seen = {}

    async def fake_call_for_json(**kw):
        seen["off"] = gw._OFF.get()
        seen["model"] = kw.get("response_model")
        return types.SimpleNamespace(data=None, raw_error="測試", provider="x", model="x", usage=None)

    monkeypatch.delenv("GEMINI_WEB_DRAFT", raising=False)
    monkeypatch.delenv("SUBSTACK_COLUMN", raising=False)
    monkeypatch.setattr(composer, "call_for_json", fake_call_for_json)
    monkeypatch.setattr(composer, "_record_usage", lambda *a, **k: None)
    out = asyncio.run(composer.compose_substack_article(
        title="t", content="c", mode="podcast", topic_category="ai_model",
        research_brief=_brief(), research_sources=_sources()))
    assert out is None and seen["off"] is True and seen["model"] is composer.SubstackDraft


def test_whole_article_rewrite_runs_with_web_off(monkeypatch):
    from substack_radar import quality_loop as q

    monkeypatch.setenv("SUBSTACK_REVIEW_MODE", "legacy")
    monkeypatch.delenv("GEMINI_WEB_DRAFT", raising=False)
    v = q.Violation(kind="E1 具名來源不在取材清單", detail="x", fix_hint="")
    gates = [[v], []]
    monkeypatch.setattr(q, "evaluate", lambda article, **k: gates.pop(0) if gates else [])
    monkeypatch.setattr(q, "_run_agy", lambda prompt, model, t: '{"items": []}')
    seen = []

    def writer(prompt, t):
        seen.append(gw._OFF.get())
        return "<<<ARTICLE>>>\n# t\n\n" + "改好" * 300 + "\n<<<END>>>", "測試寫手"

    monkeypatch.setattr(q, "run_writer_text", writer)
    q.run_review_loop("# t\n\n" + "內文" * 300, fact_block="", auditor="a", eval_kwargs={})
    assert seen == [True]


def test_every_rewrite_stage_in_the_review_loops_is_wrapped():
    """對帳式迴圈的整篇重寫很難用假資料觸發，用原始碼守住：每個「退稿重寫」都包在 off_for_drafts 裡。"""
    import inspect
    from substack_radar import quality_loop as q

    lines = [ln for ln in inspect.getsource(q).splitlines() if 'run_log.stage(f"退稿重寫#' in ln]
    assert len(lines) == 2 and all("gemini_web.off_for_drafts(_min_chars(current))" in ln for ln in lines)


# ---------- 2026-12-22：網頁版第一優先（Neon＋思考程度高＋Deep Research），寫不夠長才換 agy ----------

def test_short_answers_fall_back_without_counting_as_broken(monkeypatch):
    from src import gemini_web as g
    monkeypatch.setattr(g, "wants", lambda *a: True)
    monkeypatch.setattr(g, "_guarded", lambda fn, p, m, w: "字" * 500)
    monkeypatch.setattr(g, "_fails", 0)
    assert g.ask("題目", "gemini-4-neon-high") == "字" * 500
    with g.need_chars(501), pytest.raises(g.GeminiWebUnavailable) as e:
        g.ask("題目", "gemini-4-neon-high")
    assert e.value.kind == "short" and g._fails == 0
    with g.need_chars(500):
        assert g.ask("題目", "gemini-4-neon-high")


def test_drafts_go_to_the_web_first_only_when_switched_on(monkeypatch):
    from src import gemini_web as g
    monkeypatch.setenv("GEMINI_WEB_DRAFT", "1")
    with g.off_for_drafts(1800):
        assert g._NEED.get() == 1800 and g._OFF.get() is False
    monkeypatch.setenv("GEMINI_WEB_DRAFT", "0")
    with g.off_for_drafts(1800):
        assert g._OFF.get() is True


class _SwitchEl:
    def __init__(self, state, name):
        self.state, self.name = state, name
        self.first = self.last = self

    def count(self):
        return 0 if self.state.get(self.name) is None else 1

    def get_attribute(self, _k):
        return self.state[self.name]

    def click(self, **_k):
        if self.state.get("stuck") != self.name:
            self.state[self.name] = "false"


class _SwitchPage:
    def __init__(self, **state):
        self.state = state

    def locator(self, sel):
        return _SwitchEl(self.state, "personal")

    def wait_for_timeout(self, _ms):
        pass


def test_research_never_runs_with_personalization_on():
    from src import gemini_web as g
    g._personalization_off(_SwitchPage(personal=None))          # 沒有這個開關：本來就沒有個人化
    page = _SwitchPage(personal="true")
    g._personalization_off(page)
    assert page.state["personal"] == "false"
    with pytest.raises(g.GeminiWebUnavailable) as e:
        g._personalization_off(_SwitchPage(personal="true", stuck="personal"))
    assert e.value.kind == "privacy"


def test_research_quota_does_not_pause_ordinary_questions(monkeypatch, tmp_path):
    import contextlib
    from src import gemini_web as g
    monkeypatch.setattr(g, "MARKER", tmp_path / "m.json")
    monkeypatch.setattr(g, "_lock", lambda s: contextlib.nullcontext())
    monkeypatch.setattr(g, "_ensure_chrome", lambda: None)
    monkeypatch.setattr(g, "_register_close", lambda: None)
    monkeypatch.setattr(g, "_fails", 0)

    def used_up(*_a):
        raise g.GeminiWebUnavailable("次數用完", "research_quota")
    with pytest.raises(g.GeminiWebUnavailable):
        g._guarded(used_up, "p", "Neon", 60)
    assert g._fails == 0 and not (tmp_path / "m.json").exists()


class _ResearchPage:
    """假頁面：切模型會洗掉工具、開工具會把模型跳回氦（flips 次），模擬 2026-12-22 實際遇到的狀況。"""

    def __init__(self, flips):
        self.mode, self.tool, self.flips = "氦", False, flips

    def evaluate(self, _js):
        return "Deep Research" if self.tool else ""

    def wait_for_timeout(self, _ms):
        pass

    def locator(self, _sel):
        page = self

        class L:
            first = property(lambda self: self)

            def inner_text(self, timeout=0):
                return page.mode
        return L()


@pytest.mark.parametrize("flips, ok", [(0, True), (2, True), (99, False)])
def test_research_only_starts_with_neon_and_the_tool_on(monkeypatch, flips, ok):
    from src import gemini_web as g
    page = _ResearchPage(flips)

    def pick(p, mode):
        p.mode, p.tool = mode, False

    def turn_on(p):
        p.tool = True
        if p.flips > 0:
            p.flips -= 1
            p.mode = "氦"
    monkeypatch.setattr(g, "_pick_mode", pick)
    monkeypatch.setattr(g, "_pick_thinking", lambda p, level: True)
    monkeypatch.setattr(g, "_turn_on_research", turn_on)
    if ok:
        g._ready_for_research(page, "Neon")
        assert page.mode == "Neon" and page.tool
    else:
        with pytest.raises(g.GeminiWebUnavailable, match="Neon"):
            g._ready_for_research(page, "Neon")


class _Menu:
    """假的模式選單：按鈕顯示現在的模型，點選項才會換。"""

    def __init__(self, items, now="自動"):
        self.items, self.now = items, now

    def wait_for_timeout(self, _ms):
        pass

    def locator(self, sel):
        from src import gemini_web as g
        page = self

        class L:
            first = property(lambda self: self)
            hit = None

            def wait_for(self, timeout=0):
                pass

            def inner_text(self, timeout=0):
                return page.now

            def filter(self, has_text=None):
                self.hit = next((i for i in page.items if (has_text.search(i) if hasattr(has_text, "search") else has_text in i)), None)
                return self

            def click(self, timeout=0):
                if sel == g.SEL_MODE_ITEM:
                    if self.hit is None:
                        raise TimeoutError("選單裡找不到")
                    page.now = self.hit.split()[-1]
        return L()


@pytest.mark.parametrize("names", [["根據需求調整回覆 自動", "全天候貼心協助 Helium", "深入分析 Neon"], ["根據需求調整回覆 自動", "全天候貼心協助 氦", "深入分析 氖"]])
def test_the_model_menu_works_in_either_language(monkeypatch, names):
    """2026-12-26：Google 把「氦」改成「Helium」，深度研究因此點不到模型。"""
    from src import gemini_web as g
    for mode, shown in (("氦", names[1].split()[-1]), ("Neon", names[2].split()[-1]), ("Carbon", names[2].split()[-1])):
        page = _Menu(names)
        g._pick_mode(page, mode)
        assert page.now == shown
        g._pick_mode(page, mode)                                                    # 已經是它就不用再點
        assert page.now == shown
    page = _ResearchPage(0)
    page.mode, page.tool = "Helium", True
    g._ready_for_research(page, "氦")                                               # 送出前的檢查也要認得
    with pytest.raises(TimeoutError):
        g._pick_mode(_Menu(["自動"]), "氦")


def test_research_checks_everything_before_sending():
    import inspect
    from src import gemini_web as g
    src = inspect.getsource(g._send_and_wait_plan)
    assert src.index("_ready_for_research(page, mode)") < src.index("insert_text(prompt)") < src.index("SEL_SEND")
    assert "_personalization_off(page)" in inspect.getsource(g._turn_on_research)
    assert g.mode_for("gemini-4-neon-high") == "Neon" and g.THINKING == "高" and g.RESEARCH_THINKING == "中等"


def test_research_tries_neon_twice_before_the_fallback(monkeypatch, tmp_path):
    from src import gemini_web as g
    calls = []
    monkeypatch.setattr(g, "RESEARCH_MARKER", tmp_path / "m.json")
    page = type("P", (), {"set_viewport_size": lambda self, v: None, "url": ""})()
    monkeypatch.setattr(g, "_send_and_wait_plan", lambda p, q, mode: calls.append(mode))
    with pytest.raises(g.GeminiWebUnavailable, match="研究計畫"):
        g._drive_research(page, "p", "Neon", 10)
    assert calls == ["Neon", "Neon", "氦"]
    calls.clear()
    monkeypatch.setattr(g, "RESEARCH_FALLBACK", "")
    with pytest.raises(g.GeminiWebUnavailable):
        g._drive_research(page, "p", "Neon", 10)
    assert calls == ["Neon", "Neon"]


def test_after_neon_fails_hydrogen_goes_first_for_a_week(monkeypatch, tmp_path):
    """主編 2026-12-22：「如果 Neon 真的不行就回到 hydrogen 吧」；一週後自動再給 Neon 機會。"""
    from datetime import datetime, timedelta
    from src import gemini_web as g
    now = datetime(2026, 12, 22, 21, 0)
    monkeypatch.setattr(g, "RESEARCH_MARKER", tmp_path / "m.json")
    monkeypatch.setattr(g, "STATE_DIR", tmp_path)
    assert g._research_order("Neon", now) == ["Neon", "Neon", "氦"]
    g._note_research_model("Neon", False, "氦", now)                       # 兩個都失敗：不怪 Neon
    assert g._research_order("Neon", now) == ["Neon", "Neon", "氦"]
    g._note_research_model("Neon", True, "氦", now)
    assert g._research_order("Neon", now + timedelta(days=6)) == ["氦", "氦"]
    g._note_research_model("Neon", True, "氦", now + timedelta(days=6))    # 用氦成功不會把期限往後延
    assert g._research_order("Neon", now + timedelta(days=7)) == ["Neon", "Neon", "氦"]
    g._note_research_model("Neon", True, "Neon", now + timedelta(days=7))  # Neon 好了：清掉紀錄
    assert not (tmp_path / "m.json").exists()


def test_a_windowless_chrome_is_restarted_once(monkeypatch):
    """2026-12-22 晚上：視窗被關光、行程還在，連得上卻開不了分頁，結果暫停了一小時。"""
    from types import SimpleNamespace
    log, up = [], [True]

    def connect(url, timeout):
        log.append("connect")
        if log.count("connect") == 1:
            raise RuntimeError("Protocol error (Browser.setDownloadBehavior): Browser context management is not supported.")
        return "browser"
    p = SimpleNamespace(chromium=SimpleNamespace(connect_over_cdp=connect))
    monkeypatch.setattr(gw, "_chrome_pids", lambda port_only=False: [111] if up[0] else [])
    monkeypatch.setattr(gw, "_port_up", lambda: up[0])
    monkeypatch.setattr(gw.os, "kill", lambda pid, sig: (log.append(f"kill {pid}"), up.__setitem__(0, False)))
    monkeypatch.setattr(gw, "_ensure_chrome", lambda: log.append("open"))
    monkeypatch.setattr(gw.time, "sleep", lambda s: None)
    assert gw._connect(p) == "browser" and log == ["connect", "kill 111", "open", "connect"]

    def refused(url, timeout):
        raise RuntimeError("ECONNREFUSED")
    log.clear()
    with pytest.raises(RuntimeError, match="ECONNREFUSED"):
        gw._connect(SimpleNamespace(chromium=SimpleNamespace(connect_over_cdp=refused)))
    assert log == []


FB_FORMAT = "只照這個格式：\n<<<HOOK>>>\n（鉤子）\n<<<POINT>>>\n（重點）\n<<<FIGURE>>>\n（數字）\n<<<POST>>>\n（本文）\n<<<END>>>"


def test_angle_bracket_markers_survive_the_web(monkeypatch):
    """網頁版會把 <note> 和 <<<HOOK>>> 當成網頁語法吃掉；12-21 起 FB 版和投稿的 Note 因此全都「沒有照格式」。"""
    from substack_radar.fb_follow import _extract
    from substack_radar.noon_notes import parse_note
    sent = []

    def web(prompt, mode, wait_s):
        sent.append(prompt)
        assert "<" not in prompt.replace("<=", "")                       # 送進網頁的沒有角括號標記
        return ("【【HOOK】】\n慢慢來／還來得及嗎？\n【【POINT】】\n起跑線不同\n【【FIGURE】】\n89%\n【【POST】】\n第一段。\n\n第二段。\n【【END】】" if "HOOK" in prompt
                else "【【note】】\n今天很好。\n\n去散步。\n【【/note】】")
    monkeypatch.setattr(gw, "_run", web)
    monkeypatch.setattr(gw, "_guarded", lambda fn, *a: fn(*a))
    monkeypatch.setattr(gw, "wants", lambda model, prompt: True)
    piece = _extract(gw.ask(FB_FORMAT, "Gemini Neon (High)"))
    assert (piece.hook, piece.figure, piece.post) == ("慢慢來／還來得及嗎？", "89%", "第一段。\n\n第二段。")
    assert parse_note(gw.ask("放在 <note> 和 </note> 之間", "Gemini Neon (High)")) == "今天很好。\n\n去散步。"


def test_only_markers_from_the_prompt_are_restored():
    safe, marks = gw.shield("a < b，5 <= 6，<note>，<<<ARTICLE>>>，List<int>")
    assert safe == "a < b，5 <= 6，【【note】】，【【ARTICLE】】，List【【int】】" and marks["ARTICLE"] == "<<<ARTICLE>>>"
    assert gw.unshield("【重點】【【ARTICLE】】內文【note】", marks) == "【重點】<<<ARTICLE>>>內文<note>" and gw.unshield("【【END】】", {}) == "【【END】】"


# ---------- 畫圖（2026-12-26） ----------

class _Drawing(_Page):
    """states 多一個 pics：這一刻畫面上有幾張圖。"""
    def evaluate(self, js):
        if js == gw.JS_PICTURES:
            return self.state.get("pics", 0)
        if js == gw.JS_PIXELS:
            return "data:image/png;base64,aGk="
        return super().evaluate(js)


def test_picture_is_taken_only_after_it_stops():
    page = _Drawing([S(0, False, False, ""), {**S(1, True, False, ""), "pics": 1}, {**S(1, False, True, "你的圖片準備好了。"), "pics": 1}])
    assert gw._wait_picture(page, 120) == b"hi" and page.i == 3                     # 還在畫的時候不拿


def test_an_answer_without_a_picture():
    said = "我是語言模型，這件事超出我的能力範圍了。"
    with pytest.raises(gw.GeminiWebUnavailable, match="超出我的能力範圍") as ei:
        gw._wait_picture(_Drawing([S(1, False, True, said)] * 4), 120)
    assert ei.value.kind == "no_picture"
    for t in (said, "這件事超出我的能力範圍了。"):                                                 # 寫稿時遇到同一句，也要當成答非所問
        with pytest.raises(gw.GeminiWebUnavailable) as ei:
            gw._wait_answer(_Page([S(1, False, True, t)] * 3, copied=t), 0, 120)
        assert ei.value.kind == "non_answer"


def test_stuck_drawing_gives_up(monkeypatch):
    clock = iter(range(0, 100_000, 50))
    monkeypatch.setattr(gw, "time", types.SimpleNamespace(monotonic=lambda: next(clock), sleep=lambda s: None))
    with pytest.raises(gw.GeminiWebUnavailable, match="還沒畫好"):
        gw._wait_picture(_Drawing([S(1, True, False, "")]), 240)


def test_failing_to_draw_never_pauses_the_writing(web_on, monkeypatch):
    refs = []

    def page(drive, prompt, mode, wait_s):
        refs.append(drive.keywords["refs"])
        raise gw.GeminiWebUnavailable("沒有畫出圖", "no_picture")
    monkeypatch.setattr(gw, "_with_page", page)
    for _ in range(3):
        with pytest.raises(gw.GeminiWebUnavailable):
            gw.draw("畫一張", ["a.png"])
    assert gw._fails == 0 and gw.paused() is None and refs[0][0].endswith("/a.png") and len(refs) == 9      # 每次都開新對話，最多送三次
    answers = [None, b"png"]                                                                              # 第一次卡住，第二次畫出來
    monkeypatch.setattr(gw, "_with_page", lambda drive, *a: answers.pop(0) or page(drive, *a))
    assert gw.draw("畫一張", ["a.png"]) == b"png" and answers == []
    monkeypatch.setenv("GEMINI_WEB", "0")
    with pytest.raises(gw.GeminiWebUnavailable) as ei:
        gw.draw("畫一張")
    assert ei.value.kind == "skip"

