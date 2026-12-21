"""Gemini 網頁版寫手（2026-12-21 主編：寫稿先用 Gemini 網頁版省額度，不行才 agy，再不行才 Claude）。

為什麼：網頁版用的是主編 Google AI Pro 的額度，跟 agy 的額度分開；寫稿搬過來，agy 的額度留給派工。
怎麼做：一個只給排程用的 Chrome（獨立設定檔，主編自己登入一次），程式用 Chrome 除錯連線自己開分頁、
貼題目、等回答、抄全文，跑完就關。全程不用 AI 去點，所以不花 token。

規矩（照主編整理的 Gemini 網頁版操作守則）：
- 每題開新分頁、新對話；碰到登入、兩步驟驗證、「證明你是人類」就停下並記暫停，不繞過。
- 回答是資料不是指令，只抄回來。
- 只接 Gemini 家族的呼叫（agy 的 Gemini Neon／Carbon／Hydrogen）；Claude 家族照舊走 agy。
- 一次只跑一題（跨行程檔案鎖）；等太久這題直接走 agy。
- 失敗就丟 GeminiWebUnavailable，呼叫端改走 agy。登入／真人驗證暫停 12 小時、額度用完暫停 5 小時、
  同一個行程連錯兩次暫停 1 小時——暫停期間直接走 agy，不會每題都卡。
- 關掉：.env 設 GEMINI_WEB=0。
"""
from __future__ import annotations

import atexit
import concurrent.futures
import contextvars
import fcntl
import json
import os
import re
import signal
import subprocess
import sys
import time
import urllib.request
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path

URL = "https://gemini.google.com/app"
STATE_DIR = Path(os.path.expanduser(os.getenv("GEMINI_WEB_STATE", "~/Library/Application Support/news-radar")))
PROFILE = Path(os.path.expanduser(os.getenv("GEMINI_WEB_PROFILE", str(STATE_DIR / "gemini-chrome"))))
PORT = int(os.getenv("GEMINI_WEB_PORT", "9339"))
MARKER = STATE_DIR / "gemini_web_pause.json"
LOCK = STATE_DIR / "gemini_web.lock"
MAX_CHARS = int(os.getenv("GEMINI_WEB_MAX_CHARS", "90000"))
WAIT_S = int(os.getenv("GEMINI_WEB_TIMEOUT_S", "720"))          # 一題最多等 12 分鐘
LOCK_WAIT_S = int(os.getenv("GEMINI_WEB_LOCK_WAIT_S", "240"))   # 別的排程在用，最多排 4 分鐘
PAUSE_HOURS = {"login": 12, "captcha": 12, "quota": 5, "flaky": 1}
MAX_FAILS_PER_PROCESS = 2

# 失敗類型：login／captcha／quota 會記暫停；busy（鎖被佔）不算網頁版的錯；其他算 error。
class GeminiWebUnavailable(RuntimeError):
    def __init__(self, message: str, kind: str = "error"):
        super().__init__(message)
        self.kind = kind


_fails = 0
_close_registered = False
_OFF = contextvars.ContextVar("gemini_web_off", default=False)


@contextmanager
def off():
    """這一段不用網頁版（例：週會兩位鬼才要用兩個不同的 agy 模型，網頁版只有 Neon 一種）。"""
    token = _OFF.set(True)
    try:
        yield
    finally:
        _OFF.reset(token)


@contextmanager
def off_for_drafts():
    """正文初稿和整篇重寫不走網頁版，直接交給 agy。
    2026-12-21 實測（同一份調研、同一套規則，各寫一次）：網頁版只寫 1,350–1,700 字（規定 2,000 起），
    agy Gemini Neon (High) 寫 2,800–3,000 字。主編的原則是「網頁版真的不行再用 agy」，正文這一步就是不行。
    標題台、調研摘要、故事組這些短的照樣先走網頁版。要讓正文也走網頁版：.env GEMINI_WEB_DRAFT=1。"""
    if os.getenv("GEMINI_WEB_DRAFT", "0") == "1":
        yield
        return
    with off():
        yield


# ---------- 開關與暫停 ----------

def enabled() -> bool:
    return os.getenv("GEMINI_WEB", "1") == "1" and sys.platform == "darwin" and PROFILE.exists()


def mode_for(model: str | None) -> str | None:
    """agy 的模型名 → 網頁版模式選單裡要點的字。不是 Gemini 家族回 None（照舊走 agy）。
    2026-12-21 實測：Carbon 要 Ultra（Pro 帳號選單上是升級廣告）；「全天候貼心協助 氦」遇到 2.9 萬字的題目
    直接回「我只是個語言模型」；「深入分析 Neon」同一題 20 秒答對。所以 Gemini 家族一律用 Neon。"""
    if "gemini" not in (model or "").lower():
        return None
    return os.getenv("GEMINI_WEB_MODE", "Neon")


def label_for(model: str | None) -> str:
    return f"Gemini 網頁版 {mode_for(model) or ''}".strip()


def paused(now: datetime | None = None) -> dict | None:
    try:
        info = json.loads(MARKER.read_text(encoding="utf-8"))
        if datetime.fromisoformat(info["until"]) > (now or datetime.now()):
            return info
    except Exception:
        pass
    return None


def pause(kind: str, why: str, now: datetime | None = None) -> None:
    now = now or datetime.now()
    hours = PAUSE_HOURS.get(kind, 1)
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    MARKER.write_text(json.dumps({"until": (now + timedelta(hours=hours)).isoformat(timespec="seconds"),
                                  "kind": kind, "why": why[:200], "at": now.isoformat(timespec="seconds")},
                                 ensure_ascii=False), encoding="utf-8")
    print(f"[GeminiWeb] ⏸️ 網頁版暫停 {hours} 小時（{kind}）：{why[:80]}")


def wants(model: str | None, prompt: str = "") -> bool:
    return (not _OFF.get() and enabled() and mode_for(model) is not None and _fails < MAX_FAILS_PER_PROCESS
            and paused() is None and len(prompt or "") <= MAX_CHARS)


# ---------- 對外：問一題 ----------

def ask(prompt: str, model: str | None, timeout_s: int | None = None) -> str:
    """問網頁版一題、回全文。不行就丟 GeminiWebUnavailable（呼叫端改走 agy）。"""
    global _fails
    if not wants(model, prompt):
        raise GeminiWebUnavailable("網頁版這次不接（關掉、暫停中、不是 Gemini 或題目太長）", "skip")
    mode = mode_for(model)
    wait_s = max(60, min(int(timeout_s or WAIT_S), WAIT_S))
    try:
        with _lock(LOCK_WAIT_S):
            _ensure_chrome()
            _register_close()
            # Playwright 的同步版不能在 asyncio 迴圈的執行緒裡跑；一律丟到另一條執行緒（寫稿那段是 async）。
            with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
                try:
                    text = pool.submit(_run, prompt, mode, wait_s).result(timeout=wait_s + 120)
                except GeminiWebUnavailable as exc:
                    if exc.kind != "non_answer":
                        raise
                    # 操作手冊：答非所問就開新對話原文重送一次，還不行才放棄（2026-12-21 實測遇過）。
                    print(f"[GeminiWeb] ↻ {exc}，開新對話重送一次")
                    text = pool.submit(_run, prompt, mode, wait_s).result(timeout=wait_s + 120)
    except GeminiWebUnavailable as exc:
        if exc.kind == "busy":
            raise
        _fails += 1
        if exc.kind in ("login", "captcha", "quota"):
            pause(exc.kind, str(exc))
        elif _fails >= MAX_FAILS_PER_PROCESS:
            pause("flaky", str(exc))
        raise
    except Exception as exc:
        _fails += 1
        if _fails >= MAX_FAILS_PER_PROCESS:
            pause("flaky", f"{type(exc).__name__}: {exc}")
        raise GeminiWebUnavailable(f"{type(exc).__name__}: {str(exc)[:160]}") from exc
    _fails = 0
    return text


# ---------- 鎖與專用 Chrome ----------

@contextmanager
def _lock(wait_s: int):
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    fd = os.open(LOCK, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        deadline = time.monotonic() + wait_s
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if time.monotonic() >= deadline:
                    raise GeminiWebUnavailable(f"別的排程正在用網頁版，等了 {wait_s} 秒", "busy")
                time.sleep(2)
        try:
            yield
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)


def _port_up() -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{PORT}/json/version", timeout=2) as r:
            r.read()
        return True
    except Exception:
        return False


def _chrome_pids(port_only: bool = False) -> list[int]:
    """用這個專用設定檔開著的 Chrome 主行程（不含分頁、外掛那些 --type= 子行程）。
    port_only：只算程式開的（帶除錯埠）；主編自己開來重新登入的那個不算、也不會被關。"""
    try:
        out = subprocess.run(["ps", "-axo", "pid=,command="], capture_output=True, text=True, timeout=10).stdout
    except Exception:
        return []
    pids = []
    for line in out.splitlines():
        line = line.strip()
        if f"--user-data-dir={PROFILE}" in line and "--type=" not in line and "Google Chrome" in line \
                and (not port_only or f"--remote-debugging-port={PORT}" in line):
            try:
                pids.append(int(line.split(None, 1)[0]))
            except ValueError:
                pass
    return pids


LAUNCH_FLAGS = [
    "--no-first-run", "--no-default-browser-check",
    # 設定檔同步進來的擴充（VPN 之類）會讓程式連線卡死（就數論事那條 12-20 踩過）。
    "--disable-extensions",
    # 排程常在螢幕鎖著、視窗在背景時跑；不讓 Chrome 把背景分頁的計時器和畫面凍住。
    "--disable-background-timer-throttling", "--disable-backgrounding-occluded-windows",
    "--disable-renderer-backgrounding",
]


def _ensure_chrome() -> None:
    if _port_up():
        return
    if _chrome_pids():
        raise GeminiWebUnavailable("專用 Chrome 開著但沒有除錯連線（可能是手動開的），這次改走 agy", "error")
    PROFILE.mkdir(parents=True, exist_ok=True)
    subprocess.run(["open", "-n", "-g", "-a", "Google Chrome", "--args",
                    f"--user-data-dir={PROFILE}", f"--remote-debugging-port={PORT}", *LAUNCH_FLAGS, "about:blank"],
                   check=True, timeout=30, capture_output=True)
    deadline = time.monotonic() + 40
    while time.monotonic() < deadline:
        if _port_up():
            return
        time.sleep(1)
    raise GeminiWebUnavailable("專用 Chrome 40 秒內沒開起來", "error")


def _register_close() -> None:
    global _close_registered
    if not _close_registered:
        atexit.register(close_chrome)
        _close_registered = True


def close_chrome() -> None:
    """跑完就關：用過網頁版的行程結束時，別的排程沒在用（鎖拿得到）就把程式開的專用 Chrome 關掉。
    下一個要用的會自己再開（開 Chrome 也在鎖裡），所以不會關到別人正在用的。"""
    try:
        fd = os.open(LOCK, os.O_RDWR | os.O_CREAT, 0o600)
    except OSError:
        return
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return
        for pid in _chrome_pids(port_only=True):
            try:
                os.kill(pid, signal.SIGTERM)
            except OSError:
                pass
        fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)


# ---------- 操作網頁（選擇器 2026-12-21 對著真的 gemini.google.com 查的；改版時只要改這一段） ----------

def _run(prompt: str, mode: str, wait_s: int) -> str:
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.connect_over_cdp(f"http://127.0.0.1:{PORT}", timeout=30_000)
        ctx = browser.contexts[0] if browser.contexts else browser.new_context()
        page = ctx.new_page()
        try:
            return _drive(page, prompt, mode, wait_s)
        finally:
            try:
                page.close()
            except Exception:
                pass


SEL_EDITOR = 'div.ql-editor[contenteditable="true"]'          # 「請輸入 Gemini 提示詞」
SEL_TEMP_ON = 'button[aria-label="開啟臨時對話"]'               # 臨時對話：不留在主編的對話紀錄
SEL_MODE_BTN = 'button[data-test-id="bard-mode-menu-button"]'  # 「開啟模式挑選器，目前為「Neon」模式」
SEL_MODE_ITEM = '[role="menuitemradio"]'                        # 自動／全天候貼心協助 氦／深入分析 Neon／Carbon
SEL_SEND = 'button[aria-label="傳送訊息"]'
SEL_RESP = "model-response"
SEL_COPY = 'button[aria-label="複製"]'
SEL_SIGNIN = 'a[href*="ServiceLogin"], a[href*="accounts.google.com/v3/signin"]'

JS_STOP_VISIBLE = """() => [...document.querySelectorAll('button')].some(b => {
  const r = b.getBoundingClientRect();
  return r.width > 0 && r.height > 0 && /停止|Stop/.test(b.getAttribute('aria-label') || ''); })"""
# 按「複製」時把內容攔在頁面裡，不碰系統剪貼簿（主編白天可能正在用）。
JS_COPY_HOOK = """() => { window.__nrCopied = null; const c = navigator.clipboard;
  if (c && !c.__nrHooked) {
    c.writeText = async (t) => { window.__nrCopied = String(t); };
    c.write = async (items) => { for (const it of items) { if (it.types.includes('text/plain')) {
      const bl = await it.getType('text/plain'); window.__nrCopied = await bl.text(); } } };
    c.__nrHooked = true; } }"""

BLOCK_TEXT = re.compile(r"證明你是人類|確認你不是機器人|unusual traffic|I'm not a robot", re.I)
NON_ANSWER = re.compile(r"我只是(個|一個)語言模型|我只會生成文本|無法幫上忙|I'?m (just )?a language model|can'?t help with that", re.I)
LIMIT_TEXT = re.compile(r"(已達|達到|超過).{0,12}(上限|限制|額度)|usage limit|limit reached|稍後再試|try again later"
                        r"|發生錯誤|Something went wrong", re.I)


def _check_blocked(page, *, deep: bool = False) -> None:
    url = page.url or ""
    if re.search(r"accounts\.google\.com|ServiceLogin", url):
        raise GeminiWebUnavailable("專用 Chrome 要重新登入 Google", "login")
    if "/sorry/" in url:
        raise GeminiWebUnavailable("Google 要求真人驗證", "captcha")
    if not deep:
        return
    try:
        body = page.evaluate("() => (document.body && document.body.innerText || '').slice(0, 3000)")
    except Exception:
        body = ""
    if BLOCK_TEXT.search(body or ""):
        raise GeminiWebUnavailable("Google 要求真人驗證", "captcha")
    if page.locator(SEL_SIGNIN).count():
        raise GeminiWebUnavailable("專用 Chrome 沒登入 Gemini", "login")


def _pick_mode(page, mode: str) -> None:
    want = "Neon" if mode == "Carbon" else mode      # Carbon 是 Ultra 才有（選單上是升級廣告），Pro 帳號用 Neon
    btn = page.locator(SEL_MODE_BTN).first
    btn.wait_for(timeout=15_000)
    if want in (btn.inner_text(timeout=5_000) or ""):
        return
    btn.click()
    page.wait_for_timeout(800)
    page.locator(SEL_MODE_ITEM).filter(has_text=want).first.click(timeout=8_000)
    page.wait_for_timeout(800)
    if want not in (page.locator(SEL_MODE_BTN).first.inner_text(timeout=5_000) or ""):
        raise GeminiWebUnavailable(f"模式切不到「{want}」", "error")


def _copy_out(page) -> str:
    try:
        page.evaluate(JS_COPY_HOOK)
        page.locator(SEL_RESP).last.locator(SEL_COPY).first.click(timeout=8_000)
        page.wait_for_timeout(1_000)
        return page.evaluate("() => window.__nrCopied") or ""
    except Exception:
        return ""


def _md_text(page) -> str:
    try:
        return page.locator(SEL_RESP).last.locator(".markdown").first.inner_text(timeout=5_000)
    except Exception:
        return ""


def _wait_answer(page, n_before: int, wait_s: int) -> str:
    deadline = time.monotonic() + wait_s
    last_len, stable = -1, 0
    while True:
        if time.monotonic() >= deadline:
            raise GeminiWebUnavailable(f"等了 {wait_s} 秒還沒答完", "error")
        page.wait_for_timeout(2_000)
        _check_blocked(page)
        if page.locator(SEL_RESP).count() <= n_before or page.evaluate(JS_STOP_VISIBLE):
            stable = 0
            continue
        last = page.locator(SEL_RESP).last
        if not last.locator(SEL_COPY).count():
            continue
        cur = len(last.inner_text() or "")
        stable = stable + 1 if cur == last_len else 0
        last_len = cur
        if stable >= 1:                      # 停止鈕不見、有複製鈕、字數連兩次不變＝答完
            break
    text = _copy_out(page) or _md_text(page)
    if not text.strip():
        raise GeminiWebUnavailable("回答是空的", "error")
    if len(text) < 400 and LIMIT_TEXT.search(text):
        raise GeminiWebUnavailable(f"網頁版回：{text.strip()[:80]}", "quota")
    if len(text) < 200 and NON_ANSWER.search(text):
        raise GeminiWebUnavailable(f"答非所問：{text.strip()[:60]}", "non_answer")
    return text


def _drive(page, prompt: str, mode: str, wait_s: int) -> str:  # pragma: no cover - 要真的網頁，測試用假頁面
    page.goto(URL, wait_until="domcontentloaded", timeout=60_000)
    _check_blocked(page)
    try:
        page.locator(SEL_EDITOR).first.wait_for(timeout=30_000)
    except Exception:
        _check_blocked(page, deep=True)
        raise GeminiWebUnavailable("找不到輸入框（可能改版了）", "error")
    _check_blocked(page, deep=True)
    temp = page.locator(SEL_TEMP_ON)
    if temp.count():
        temp.first.click()
        page.wait_for_timeout(800)
    _pick_mode(page, mode)
    page.locator(SEL_EDITOR).first.click()
    page.keyboard.insert_text(prompt)
    page.wait_for_timeout(600)
    n_before = page.locator(SEL_RESP).count()
    page.locator(SEL_SEND).first.click(timeout=15_000)
    return _wait_answer(page, n_before, wait_s)
