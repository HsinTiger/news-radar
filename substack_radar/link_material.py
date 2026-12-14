"""投稿文字裡夾的一般網址 → 網頁內文（2026-12-14 一站式投稿）。

主編可以在同一格裡貼文字＋好幾個連結。YouTube 連結由 drain 的深度素材包處理（逐字稿），
這裡只抓一般網頁，每個連結的內文接在素材後面，最多 5 個、每個最多 8,000 字。
抓不到或太短（< 200 字）的就略過，不硬塞。
"""
from __future__ import annotations

import re

_URL = re.compile(r"https?://[^\s)\]」』>）]+")
_YT = re.compile(r"(?:youtube\.com|youtu\.be)/", re.I)
MAX_LINKS = 5
MAX_CHARS = 8000
MIN_CHARS = 200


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
