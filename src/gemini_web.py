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
import base64
import concurrent.futures
import contextvars
import fcntl
import functools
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
RESEARCH_WAIT_S = int(os.getenv("GEMINI_WEB_RESEARCH_S", "2400"))   # Deep Research 最多等 40 分鐘（2026-12-22 實測一次 7 分鐘、一次超過 22 分鐘）
# 深度研究用 Neon＋中等：2026-12-22 實測 Neon「高」四次都生不出研究計畫，「中等」50 秒就有。
RESEARCH_THINKING = os.getenv("GEMINI_WEB_RESEARCH_THINKING", "中等")
# 備案：2026-12-22 下午 Neon 的深度研究 11 次只成功 1 次（一直停在「正在生成研究計畫」，一句話的題目也一樣），氦 2 次都成功。
# 主編要 Neon，所以永遠先試 Neon；兩次不行才用氦，總比沒有研究好。設成空字串就不用備案。
RESEARCH_FALLBACK = os.getenv("GEMINI_WEB_RESEARCH_FALLBACK", "氦")
PLAN_WAIT_S = int(os.getenv("GEMINI_WEB_PLAN_S", "240"))        # 等研究計畫；畫面會卡住，每分鐘重新整理一次對話
THINKING = os.getenv("GEMINI_WEB_THINKING", "高")               # 思考程度：低／中等／高。2026-12-22 發現一直停在「低 快速高效」
LOCK_WAIT_S = int(os.getenv("GEMINI_WEB_LOCK_WAIT_S", "240"))   # 別的排程在用，最多排 4 分鐘
PAUSE_HOURS = {"login": 12, "captcha": 12, "quota": 5, "flaky": 1}
MAX_FAILS_PER_PROCESS = 2

# 失敗類型：login／captcha／quota 會記暫停；busy（鎖被佔）不算網頁版的錯；其他算 error。
class GeminiWebUnavailable(RuntimeError):
    def __init__(self, message: str, kind: str = "error", chat: str = ""):
        super().__init__(message)
        self.kind = kind
        self.chat = chat          # kind="pending"：研究還在 Google 那邊跑，下次用這個對話回來收報告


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


_NEED = contextvars.ContextVar("gemini_web_need", default=0)


@contextmanager
def need_chars(n: int):
    """這一段的回答至少要有 n 個中文字；網頁版寫太短就當成這題不行，改走 agy（2026-12-22 主編：正文也先給網頁版）。
    太短不算網頁版壞掉，不計入連錯次數。"""
    token = _NEED.set(int(n))
    try:
        yield
    finally:
        _NEED.reset(token)


@contextmanager
def off_for_drafts(min_chars: int = 0):
    """正文初稿和整篇重寫不走網頁版，直接交給 agy。
    2026-12-21 實測（同一份調研、同一套規則，各寫一次）：網頁版只寫 1,350–1,700 字（規定 2,000 起），
    agy Gemini Neon (High) 寫 2,800–3,000 字。主編的原則是「網頁版真的不行再用 agy」，正文這一步就是不行。
    標題台、調研摘要、故事組這些短的照樣先走網頁版。要讓正文也走網頁版：.env GEMINI_WEB_DRAFT=1。
    2026-12-22 補記：那次實測時「思考程度」停在「低」；改成「高」並重測後的結論見 need_chars。"""
    if os.getenv("GEMINI_WEB_DRAFT", "0") == "1":
        with need_chars(min_chars):          # 網頁版先寫，寫不到這個字數就自動換 agy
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

# 網頁版把角括號當成網頁語法吃掉：「<note>」整個不見、「<<<HOOK>>>」變成「<<>>」。12-21 網頁版排第一之後，
# FB 版、投稿的 Note、文章和開頭重寫全都被判「沒有照格式」，掉到最後面的後備模型去寫（2026-12-23 主編問
# 「FB 似乎一直過不了檢查」才查到）。送出前換成不會被吃的符號，收回來再換回去，呼叫端不用知道。
_MARK = re.compile(r"<<<\s*(/?[A-Za-z_]+)\s*>>>|<(/?[a-z][a-z_]{1,20})>")


def shield(prompt: str) -> tuple[str, dict[str, str]]:
    names: dict[str, str] = {}

    def swap(m):
        key = m[1] or m[2]
        names.setdefault(key, m[0])
        return f"【【{key}】】"
    return _MARK.sub(swap, prompt or ""), names


def unshield(text: str, names: dict[str, str]) -> str:
    return re.sub(r"【\s*【?\s*(/?[A-Za-z_]+)\s*】?\s*】", lambda m: names.get(m[1], m[0]), text or "") if names else text


def ask(prompt: str, model: str | None, timeout_s: int | None = None) -> str:
    """問網頁版一題、回全文。不行就丟 GeminiWebUnavailable（呼叫端改走 agy）。"""
    if not wants(model, prompt):
        raise GeminiWebUnavailable("網頁版這次不接（關掉、暫停中、不是 Gemini 或題目太長）", "skip")
    safe, marks = shield(prompt)
    text = unshield(_guarded(_run, safe, mode_for(model), max(60, min(int(timeout_s or WAIT_S), WAIT_S))), marks)
    need = _NEED.get()
    got = len(re.findall(r"[\u4e00-\u9fff]", text))
    if need and got < need:
        raise GeminiWebUnavailable(f"網頁版只寫了 {got} 個中文字，這題要 {need} 個", "short")
    return text


def research(prompt: str, timeout_s: int | None = None, resume: str = "") -> dict:
    """Deep Research（2026-12-22 主編：第一優先交給網頁版最好的模型＋deep research）。回 {"text", "html", "seconds"}。

    臨時對話沒有這個工具，只能用一般對話；一般對話預設開著「個人化智慧服務」（會參考主編的私人資料），
    所以每次都先在這次對話裡關掉、確認關好才開始，關不掉就不做。官方說明：工具選單的開關只管這次對話。"""
    if _OFF.get() or not enabled() or _fails >= MAX_FAILS_PER_PROCESS or paused() is not None:
        raise GeminiWebUnavailable("網頁版這次不接（關掉或暫停中）", "skip")
    t0 = time.monotonic()
    wait_s, mode = int(timeout_s or RESEARCH_WAIT_S), os.getenv("GEMINI_WEB_MODE", "Neon")
    if resume:       # 上次等不到的那份：回同一個對話收
        out = _guarded(_run_collect, resume, mode, wait_s)
    else:
        # 等計畫最多要試三次，每次 PLAN_WAIT_S，加在外層的總時限裡
        out = _guarded(_run_research, prompt, mode, wait_s + 3 * PLAN_WAIT_S)
    return {**out, "seconds": int(time.monotonic() - t0)}


def draw(prompt: str, refs=(), timeout_s: int = 150) -> bytes:
    """用「建立圖像」畫一張，回 PNG 內容。refs＝附上去的參考圖（角色設定圖）。畫不出來丟 GeminiWebUnavailable（kind=no_picture，不影響寫稿）。

    正常一分鐘左右；2026-12-26 試畫 17 次有 4 次整個卡住、3 次答非所問，開新對話重送就好了，最多送三次。"""
    if _OFF.get() or not enabled() or _fails >= MAX_FAILS_PER_PROCESS or paused() is not None:
        raise GeminiWebUnavailable("網頁版這次不接（關掉或暫停中）", "skip")
    drive = functools.partial(_drive_picture, refs=[str(Path(r).resolve()) for r in refs])
    for last in (False, False, True):
        try:
            return _guarded(lambda p, mode, wait_s: _with_page(drive, p, mode, wait_s), prompt, os.getenv("GEMINI_WEB_MODE", "Neon"), timeout_s)
        except GeminiWebUnavailable as exc:
            if last or exc.kind != "no_picture":
                raise
            print(f"[GeminiWeb] ↻ {exc}，開新對話重畫一次")
    raise AssertionError("不會走到這裡")


def _guarded(fn, prompt: str, mode: str, wait_s: int):
    """排隊拿鎖、開專用 Chrome、跑一題；登入／真人驗證／額度用完會記暫停。"""
    global _fails
    try:
        with _lock(LOCK_WAIT_S):
            _ensure_chrome()
            _register_close()
            # Playwright 的同步版不能在 asyncio 迴圈的執行緒裡跑；一律丟到另一條執行緒（寫稿那段是 async）。
            with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
                try:
                    out = pool.submit(fn, prompt, mode, wait_s).result(timeout=wait_s + 120)
                except GeminiWebUnavailable as exc:
                    if exc.kind != "non_answer":
                        raise
                    # 操作手冊：答非所問就開新對話原文重送一次，還不行才放棄（2026-12-21 實測遇過）。
                    print(f"[GeminiWeb] ↻ {exc}，開新對話重送一次")
                    out = pool.submit(fn, prompt, mode, wait_s).result(timeout=wait_s + 120)
    except GeminiWebUnavailable as exc:
        if exc.kind in ("busy", "research_quota", "pending", "no_picture"):      # 深度研究的次數用完或還在跑、這次畫不出圖：一般問答還能用，不暫停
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
    return out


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
    return _with_page(_drive, prompt, mode, wait_s)


def _run_research(prompt: str, mode: str, wait_s: int) -> dict:
    return _with_page(_drive_research, prompt, mode, wait_s)


def _run_collect(chat: str, mode: str, wait_s: int) -> dict:
    return _with_page(_drive_collect, chat, mode, wait_s)


def _connect(p):
    """連上專用 Chrome。視窗被關光、行程還活著的時候，連得上埠卻開不了分頁；重開一次就好。

    2026-12-22 晚上遇到，當時只會暫停一小時，那一小時的稿子和深度研究都做不了。"""
    link = lambda: p.chromium.connect_over_cdp(f"http://127.0.0.1:{PORT}", timeout=30_000)      # noqa: E731
    try:
        return link()
    except Exception as exc:
        if "context management is not supported" not in str(exc):
            raise
    print("[GeminiWeb] ↻ 專用 Chrome 沒有視窗了，重開再連一次")
    for pid in _chrome_pids(port_only=True):                 # 只關程式自己開的，主編手動開的不動
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            pass
    for _ in range(20):
        if not _port_up() and not _chrome_pids(port_only=True):
            break
        time.sleep(1)
    _ensure_chrome()
    return link()


def _with_page(drive, prompt: str, mode: str, wait_s: int):
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = _connect(p)
        ctx = browser.contexts[0] if browser.contexts else browser.new_context()
        page = ctx.new_page()
        try:
            return drive(page, prompt, mode, wait_s)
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
NON_ANSWER = re.compile(r"我只?是(個|一個)?語言模型|超出我的能力範圍|我只會生成文本|無法幫上忙|I'?m (just )?a language model|can'?t help with that", re.I)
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


# 選單上的名字 Google 會中英文換來換去：2026-12-26「氦」變成「Helium」，程式找不到，深度研究整個做不成。兩種都認。
SHOWN_AS = {"氦": ("氦", "Helium"), "Neon": ("Neon", "氖"), "Carbon": ("Carbon", "碳")}


def _name_re(mode: str) -> re.Pattern:
    return re.compile("|".join(re.escape(n) for n in SHOWN_AS.get(mode, (mode,))), re.I)


def _pick_mode(page, mode: str) -> None:
    want = "Neon" if mode == "Carbon" else mode      # Carbon 是 Ultra 才有（選單上是升級廣告），Pro 帳號用 Neon
    name = _name_re(want)
    btn = page.locator(SEL_MODE_BTN).first
    btn.wait_for(timeout=15_000)
    if name.search(btn.inner_text(timeout=5_000) or ""):
        return
    btn.click()
    page.wait_for_timeout(800)
    page.locator(SEL_MODE_ITEM).filter(has_text=name).first.click(timeout=8_000)
    page.wait_for_timeout(800)
    if not name.search(page.locator(SEL_MODE_BTN).first.inner_text(timeout=5_000) or ""):
        raise GeminiWebUnavailable(f"模式切不到「{want}」", "error")


def _pick_thinking(page, level: str) -> bool:
    """思考程度（模式選單的子選單，要滑過去才展開）。選不到不算失敗，用原本的程度繼續，但要印出來。"""
    if not level:
        return False
    try:
        page.locator(SEL_MODE_BTN).first.click()
        page.wait_for_timeout(900)
        page.locator('[role="menuitem"]').filter(has_text="思考程度").last.hover(timeout=5_000)
        page.wait_for_timeout(900)
        item = page.locator(SEL_MODE_ITEM).filter(has_text=re.compile(rf"^\s*{re.escape(level)}\s")).last
        if item.get_attribute("aria-checked") != "true":
            item.click(timeout=5_000)
        page.wait_for_timeout(600)
        page.keyboard.press("Escape")
        page.wait_for_timeout(400)
        return True
    except Exception as exc:
        print(f"[GeminiWeb] ⚠️ 思考程度沒切到「{level}」，用原本的：{str(exc)[:80]}")
        for _ in range(2):
            page.keyboard.press("Escape")
        page.wait_for_timeout(400)
        return False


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
    _pick_thinking(page, THINKING)
    page.locator(SEL_EDITOR).first.click()
    page.keyboard.insert_text(prompt)
    page.wait_for_timeout(600)
    n_before = page.locator(SEL_RESP).count()
    page.locator(SEL_SEND).first.click(timeout=15_000)
    return _wait_answer(page, n_before, wait_s)


# ---------- Deep Research（2026-12-22） ----------

SEL_TOOLS = 'button[aria-label="上傳與工具"]'
SEL_PERSONAL = '.cdk-overlay-container [role="switch"][aria-label="個人化智慧服務"]'
SEL_PANEL = "deep-research-immersive-panel"
START_RE = re.compile(r"開始研究|Start research")
RESEARCH_LIMIT = re.compile(r"(Deep Research|深入研究|研究).{0,30}(上限|額度|limit)", re.I)


# 輸入框附近開著的工具（開啟後會出現可以取消的小標籤，提示字也會變成「你想研究什麼？」）
JS_ACTIVE_TOOLS = """() => { const e = document.querySelector('div.ql-editor'); if (!e) return '';
  let n = e; for (let i = 0; i < 9 && n.parentElement; i++) n = n.parentElement;
  const on = /研究|research/i.test(e.getAttribute('data-placeholder') || '') ? 'Deep Research ' : '';
  return on + [...n.querySelectorAll('button')].map(b => (b.innerText || '') + ' ' + (b.getAttribute('aria-label') || '')).join(' '); }"""


def _open_tools(page) -> None:
    page.locator(SEL_TOOLS).first.click(timeout=15_000)
    page.wait_for_timeout(1_200)
    page.locator('.cdk-overlay-container [role="menuitem"]').filter(has_text="更多工具").first.hover(timeout=8_000)
    page.wait_for_timeout(1_600)


def _personalization_off(page) -> None:
    """選單要已經展開。沒有這個開關（功能沒開放）＝本來就沒有個人化；有開關就一定要確認關掉。"""
    sw = page.locator(SEL_PERSONAL)
    if not sw.count():
        return
    if sw.first.get_attribute("aria-checked") != "false":
        sw.first.click(timeout=8_000)
        page.wait_for_timeout(1_200)
    if sw.first.get_attribute("aria-checked") != "false":
        raise GeminiWebUnavailable("關不掉這次對話的個人化，不做深度研究", "privacy")


def _turn_on_research(page) -> None:
    _open_tools(page)
    _personalization_off(page)
    tool = page.locator('.cdk-overlay-container [role="menuitemcheckbox"]').filter(has_text="Deep Research")
    if not tool.count() or not tool.first.is_visible():      # 關掉個人化之後選單可能收起來
        page.keyboard.press("Escape")
        page.wait_for_timeout(500)
        _open_tools(page)
    if not tool.count():
        raise GeminiWebUnavailable("工具選單裡沒有 Deep Research", "research_quota")
    if tool.first.get_attribute("aria-disabled") == "true":
        raise GeminiWebUnavailable("Deep Research 現在不能用（可能次數用完）", "research_quota")
    if tool.first.get_attribute("aria-checked") != "true":
        tool.first.click(timeout=8_000)
    else:
        page.keyboard.press("Escape")
    page.wait_for_timeout(1_500)


def _ready_for_research(page, mode: str, tries: int = 3) -> None:
    """送出前三件事要同時成立：模型是 Neon、Deep Research 開著、個人化關掉。

    主編 2026-12-22：「記得用 Neon，出來的報告品質有差」。切模型會把 Deep Research 洗掉、開工具也可能把模型跳回氦，
    所以兩邊都設好之後再一起檢查，不成立就重來；三次都不成立就不送。"""
    shown, on = "", False
    for _ in range(tries):
        if not _name_re(mode).search(page.locator(SEL_MODE_BTN).first.inner_text(timeout=5_000) or ""):
            _pick_mode(page, mode)
            _pick_thinking(page, RESEARCH_THINKING if mode == "Neon" else "")
        if "Deep Research" not in (page.evaluate(JS_ACTIVE_TOOLS) or ""):
            _turn_on_research(page)
        for _ in range(6):                                    # 小標籤要一兩秒才出現
            shown = re.sub(r"\s+", " ", page.locator(SEL_MODE_BTN).first.inner_text(timeout=5_000) or "").strip()
            on = "Deep Research" in (page.evaluate(JS_ACTIVE_TOOLS) or "")
            if on and _name_re(mode).search(shown):
                print(f"[GeminiWeb] 🔎 深度研究，模型 {shown}")
                return
            page.wait_for_timeout(700)
    raise GeminiWebUnavailable(f"深度研究要用 {mode} 而且工具開著才送；現在模型「{shown}」、工具{'開' if on else '沒開'}", "error")


# ---------- 畫圖（2026-12-26 主編：封面用網頁版的生圖，瑞瑞跟達達換可愛的新版本） ----------

JS_PICTURES = """() => { const r = [...document.querySelectorAll('model-response')].pop();
  return r ? [...r.querySelectorAll('img')].filter(i => i.naturalWidth > 600).length : 0; }"""
# 圖是 blob:，用 fetch 抓不到；畫到畫布上再讀出來
JS_PIXELS = """() => { const r = [...document.querySelectorAll('model-response')].pop();
  const i = [...r.querySelectorAll('img')].filter(i => i.naturalWidth > 600)[0], c = document.createElement('canvas');
  c.width = i.naturalWidth; c.height = i.naturalHeight; c.getContext('2d').drawImage(i, 0, 0); return c.toDataURL('image/png'); }"""


def _attach(page, path: str) -> None:
    page.locator(SEL_TOOLS).first.click(timeout=15_000)
    page.wait_for_timeout(1_000)
    with page.expect_file_chooser(timeout=15_000) as picked:
        page.locator('.cdk-overlay-container [role="menuitem"]').filter(has_text="上傳檔案").first.click(timeout=8_000)
    picked.value.set_files(path)
    page.wait_for_timeout(3_500)


def _wait_picture(page, wait_s: int) -> bytes:
    """等到圖出來、停止鈕不見。回答完了卻沒有圖，就是這次畫不出來。"""
    deadline = time.monotonic() + wait_s
    while time.monotonic() < deadline:
        page.wait_for_timeout(3_000)
        _check_blocked(page)
        if page.evaluate(JS_STOP_VISIBLE):
            continue
        if page.evaluate(JS_PICTURES):
            page.wait_for_timeout(2_000)
            return base64.b64decode(page.evaluate(JS_PIXELS).split(",", 1)[1])
        last = page.locator(SEL_RESP)
        if last.count() and last.last.locator(SEL_COPY).count():
            page.wait_for_timeout(4_000)                 # 字先出來、圖晚一點
            if page.evaluate(JS_PICTURES):
                continue
            raise GeminiWebUnavailable(f"沒有畫出圖：{_md_text(page).strip()[:80]}", "no_picture")
    raise GeminiWebUnavailable(f"等了 {wait_s} 秒還沒畫好", "no_picture")


def _drive_picture(page, prompt: str, mode: str, wait_s: int, refs=()) -> bytes:  # pragma: no cover - 要真的網頁
    page.goto(URL, wait_until="domcontentloaded", timeout=60_000)
    _check_blocked(page)
    page.locator(SEL_EDITOR).first.wait_for(timeout=30_000)
    _check_blocked(page, deep=True)
    _pick_mode(page, mode)
    _open_tools(page)
    _personalization_off(page)
    page.keyboard.press("Escape")
    page.keyboard.press("Escape")
    page.wait_for_timeout(500)
    for ref in refs:
        _attach(page, ref)
    page.locator(SEL_TOOLS).first.click(timeout=15_000)
    page.wait_for_timeout(1_000)
    tool = page.locator('.cdk-overlay-container [role="menuitemcheckbox"]').filter(has_text="建立圖像")
    if not tool.count() or tool.first.get_attribute("aria-disabled") == "true":
        raise GeminiWebUnavailable("工具選單裡的「建立圖像」現在不能用", "no_picture")
    if tool.first.get_attribute("aria-checked") != "true":
        tool.first.click(timeout=8_000)
    else:
        page.keyboard.press("Escape")
    page.wait_for_timeout(1_500)
    page.locator(SEL_EDITOR).first.click()
    page.keyboard.insert_text(prompt)
    page.wait_for_timeout(900)
    page.locator(SEL_SEND).first.click(timeout=60_000)      # 參考圖還在上傳時，送出鈕會先不能按
    return _wait_picture(page, wait_s)


RESEARCH_MARKER = STATE_DIR / "gemini_research_model.json"
RESEARCH_RETRY_DAYS = 7


def _research_order(mode: str, now: datetime | None = None) -> list[str]:
    """先試哪個模型。主編 2026-12-22：要 Neon；「如果 Neon 真的不行就回到 hydrogen 吧」。

    Neon 失敗過就一週內直接用氦（每試一次 Neon 要空等 8 分鐘，還會留下卡住的研究），一週後自動再試。"""
    if not RESEARCH_FALLBACK or RESEARCH_FALLBACK == mode:
        return [mode, mode]
    try:
        bad = datetime.fromisoformat(json.loads(RESEARCH_MARKER.read_text(encoding="utf-8"))["failed_at"])
        if (now or datetime.now()) - bad < timedelta(days=RESEARCH_RETRY_DAYS):
            return [RESEARCH_FALLBACK, RESEARCH_FALLBACK]
    except Exception:
        pass
    return [mode, mode, RESEARCH_FALLBACK]


def _note_research_model(mode: str, ok: bool, used: str | None, now: datetime | None = None) -> None:
    """只有「換成氦就成功」才記 Neon 不行；兩個都失敗多半是 Google 那邊整個有狀況，不算 Neon 的帳。"""
    if ok and used == mode:
        RESEARCH_MARKER.unlink(missing_ok=True)
    elif ok and used == RESEARCH_FALLBACK and len(_research_order(mode, now)) == 3:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        RESEARCH_MARKER.write_text(json.dumps({"model": mode, "failed_at": (now or datetime.now()).isoformat(timespec="seconds")}), encoding="utf-8")
        print(f"[GeminiWeb] {mode} 的深度研究不行、{used} 可以：接下來 {RESEARCH_RETRY_DAYS} 天直接用 {used}")


def _send_and_wait_plan(page, prompt: str, mode: str):
    """送出題目、等「開始研究」出現，回那顆按鈕；這次沒成功回 None（讓外面重送）。

    2026-12-22 實測會遇到兩種怪狀況：計畫其實好了、畫面沒更新（重新整理就看到）；整個對話不見、退回首頁（要重送）。"""
    page.goto(URL, wait_until="domcontentloaded", timeout=60_000)
    _check_blocked(page)
    page.locator(SEL_EDITOR).first.wait_for(timeout=30_000)
    _check_blocked(page, deep=True)
    page.wait_for_timeout(2_000)
    _pick_mode(page, mode)
    _pick_thinking(page, RESEARCH_THINKING if mode == "Neon" else "")
    _ready_for_research(page, mode)
    page.locator(SEL_EDITOR).first.click()
    page.keyboard.insert_text(prompt)
    page.wait_for_timeout(1_200)
    page.locator(SEL_SEND).first.click(timeout=15_000)
    start = page.get_by_role("button", name=START_RE)
    began, reloaded, chat = time.monotonic(), time.monotonic(), ""
    while time.monotonic() - began < PLAN_WAIT_S:
        page.wait_for_timeout(3_000)
        _check_blocked(page)
        if start.count() and start.first.is_visible():
            return start.first
        m = re.search(r"/app/([0-9a-f]{8,})", page.url or "")
        chat = m.group(0) if m else chat
        waited = time.monotonic() - began
        if waited > 12 and not m and not page.locator("user-query").count():
            print("[GeminiWeb] ↻ 對話不見了，重送一次")
            return None
        tail = _md_text(page)
        if RESEARCH_LIMIT.search(tail or ""):
            raise GeminiWebUnavailable(f"深度研究次數用完：{tail[:80]}", "research_quota")
        if chat and time.monotonic() - reloaded > 60:
            page.goto(f"https://gemini.google.com{chat}", wait_until="domcontentloaded", timeout=60_000)
            reloaded = time.monotonic()
    print(f"[GeminiWeb] ↻ {mode} 等了 {PLAN_WAIT_S} 秒沒有研究計畫")
    stop = page.locator('button[aria-label*="停止"]')      # 不停掉的話它會在伺服器上一直跑，可能佔住名額
    if stop.count() and stop.first.is_visible():
        stop.first.click()
        page.wait_for_timeout(1_500)
    return None


def _drive_research(page, prompt: str, mode: str, wait_s: int) -> dict:  # pragma: no cover - 要真的網頁，測試用假頁面
    page.set_viewport_size({"width": 1380, "height": 950})
    start = used = None
    for used in _research_order(mode):
        start = _send_and_wait_plan(page, prompt, used)
        if start is not None:
            break
    _note_research_model(mode, start is not None, used)
    if start is None:
        raise GeminiWebUnavailable("每個模型都沒有出現研究計畫", "error")
    start.click()
    page.wait_for_timeout(4_000)
    chat = re.search(r"/app/[0-9a-f]{8,}", page.url or "")
    return _collect_report(page, chat.group(0) if chat else "", used, wait_s - 3 * PLAN_WAIT_S)


def _drive_collect(page, chat: str, mode: str, wait_s: int) -> dict:  # pragma: no cover - 要真的網頁
    if not re.fullmatch(r"/app/[0-9a-f]{8,}", chat):
        raise GeminiWebUnavailable(f"不是對話網址：{chat[:40]}", "error")
    page.set_viewport_size({"width": 1380, "height": 950})
    _open_chat(page, chat)
    return _collect_report(page, chat, "（接續上次）", wait_s)


def _open_chat(page, chat: str) -> None:
    page.goto(f"https://gemini.google.com{chat}", wait_until="domcontentloaded", timeout=60_000)
    _check_blocked(page)
    page.wait_for_timeout(5_000)
    chip = page.locator("immersive-entry-chip")               # 報告做好後要點一下那張卡片，面板才會打開
    if chip.count() and not page.locator(SEL_PANEL).count():
        chip.last.click(timeout=8_000)
        page.wait_for_timeout(2_000)


def _collect_report(page, chat: str, used: str, wait_s: int) -> dict:
    deadline, last, stable, reloaded = time.monotonic() + max(wait_s, 60), -1, 0, time.monotonic()
    while time.monotonic() < deadline:
        page.wait_for_timeout(6_000)
        _check_blocked(page)
        panel = page.locator(SEL_PANEL)
        if not page.evaluate(JS_STOP_VISIBLE) and panel.count():
            text = panel.first.inner_text() or ""
            stable = stable + 1 if len(text) == last and len(text) > 2_000 else 0
            last = len(text)
            if stable >= 1:
                return {"text": text, "html": panel.first.evaluate("e => e.outerHTML"), "model": used}
        if chat and time.monotonic() - reloaded > 180:        # 畫面會卡住：每 3 分鐘重新整理一次
            _open_chat(page, chat)
            reloaded = time.monotonic()
    raise GeminiWebUnavailable(f"深度研究等了 {int(wait_s)} 秒還沒好，下次再回來收", "pending" if chat else "error", chat)
