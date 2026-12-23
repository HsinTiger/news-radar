"""投稿文字裡夾的一般網址 → 網頁內文（2026-12-14 一站式投稿）。

主編可以在同一格裡貼文字＋好幾個連結。YouTube 連結由 drain 的深度素材包處理（逐字稿），
這裡只抓一般網頁，每個連結的內文接在素材後面，最多 5 個、每個最多 8,000 字。
抓不到或太短（< 200 字）的就略過，不硬塞。
"""
from __future__ import annotations

import html
import re
from urllib.parse import urlsplit

_URL = re.compile(r"https?://[^\s)\]」』>）]+")
_YT = re.compile(r"(?:youtube\.com|youtu\.be)/", re.I)
MAX_LINKS = 5
MAX_CHARS = 8000
MIN_CHARS = 200
# 個人文件、跟 AI 的對話：有連結的人就讀得到，但那是他給我們看的，不能印在公開文章裡
_PRIVATE_HOSTS = ("docs.google.com", "drive.google.com", "notebooklm.google.com", "gemini.google.com", "g.co",
                  "notion.so", "notion.site", "dropbox.com", "1drv.ms", "onedrive.live.com", "sharepoint.com",
                  "icloud.com", "hackmd.io", "chatgpt.com", "chat.openai.com", "claude.ai", "perplexity.ai")


def _fetch(url: str) -> str:
    from scripts.submit_source import _fetch_page_text
    return _fetch_page_text(url) or ""


def links_in(body: str) -> list[str]:
    urls = [u.rstrip(".,，。、；;:：") for u in _URL.findall(body or "")]
    return list(dict.fromkeys(u for u in urls if not _YT.search(u)))[:MAX_LINKS]


def resolve(body: str, *, fetch=_fetch) -> tuple[str, int]:
    """回 (補上連結內文的素材, 抓到幾個連結)。"""
    blocks = []
    for url in links_in(body):
        try:
            text = (fetch(url) or "").strip()
        except Exception as exc:                      # noqa: BLE001
            print(f"[Links] ⚠️ {url[:60]} 抓不到：{str(exc)[:80]}")
            continue
        if len(text) >= MIN_CHARS:
            blocks.append(f"# 連結素材：{url}\n\n{text[:MAX_CHARS]}")
    if blocks:
        print(f"[Links] 投稿裡的連結 → 抓到 {len(blocks)} 篇內文")
        return (body or "").rstrip() + "\n\n" + "\n\n".join(blocks) + "\n", len(blocks)
    return body or "", 0


def _can_list(url: str) -> bool:
    """公開網站才列。區網、內網（沒有網域或直接用 IP）在這台 Mac 讀得到，不代表讀者點得開；
    帶登入代碼的連結（電子報常見）等於把他的帳號印出去。"""
    if re.search(r"[?&](?:token|access_token|auth|key|sig|signature|jwt|code)=", url, re.I):
        return False
    try:
        host = (urlsplit(url).hostname or "").lower()
    except ValueError:
        return False
    if not re.search(r"\.[a-z][a-z0-9-]+$", host) or host.endswith((".local", ".internal", ".lan", ".corp", ".intra")):
        return False
    return not any(host == h or host.endswith("." + h) for h in _PRIVATE_HOSTS)


def _video_title(url: str) -> str:
    from scripts.submit_substack import _youtube_title
    return _youtube_title(url)


def _page_title(url: str) -> str:
    import httpx
    page = httpx.get(url, timeout=15, follow_redirects=True,
                     headers={"User-Agent": "Mozilla/5.0", "Accept-Language": "zh-TW,zh;q=0.9,en;q=0.8"}).text[:300_000]
    m = (re.search(r"""<meta[^>]+property=["']og:title["'][^>]+content=(["'])(.*?)\1""", page, re.I | re.S)
         or re.search(r"<title[^>]*>()(.*?)</title>", page, re.I | re.S))
    return html.unescape(m.group(2)).strip() if m else ""


def _titled(get, url: str) -> str:
    try:
        return str(get(url) or "").strip()
    except Exception as exc:                          # noqa: BLE001
        print(f"[Links] ⚠️ 查不到標題 {url[:60]}：{str(exc)[:80]}")
        return ""


def attached(body: str, read: str = "", *, video_title=_video_title, page_title=_page_title) -> list[dict]:
    """主編附在投稿裡、可以列給讀者看的連結（影片在前、網頁在後）。

    body 是他投的原文，不含程式疊上去的素材包——素材包裡自動查到的報告不是他附的。
    網頁要單獨一行才算他附的（貼整篇文章時，內文裡的連結不是他要列的來源），
    而且真的讀到內文才列（read 是 resolve() 之後的素材），死連結不列。
    """
    from substack_radar.fb_follow import _canonical_source

    tail = ".,，。、；;:："
    alone = {line.strip().rstrip(tail) for line in (body or "").splitlines()}
    videos, pages = {}, {}
    for url in (u.rstrip(tail) for u in _URL.findall(body or "")):
        key = _canonical_source(url)
        if key.startswith("yt:"):
            videos.setdefault(key, "https://youtu.be/" + key[3:])      # 網址後面直接接中文字也不會壞
        elif url in alone and not _YT.search(url) and f"# 連結素材：{url}\n" in (read or "") and _can_list(url):
            pages.setdefault(key, url)
    return ([{"title": "🎥 " + (_titled(video_title, u) or "投稿影片"), "url": u, "own": True} for u in videos.values()]
            + [{"title": _titled(page_title, u) or re.sub(r"^www\.", "", urlsplit(u).hostname or ""), "url": u, "own": True}
               for u in pages.values()])
