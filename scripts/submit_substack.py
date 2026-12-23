#!/usr/bin/env python3
"""Submit a source destined for a SUBSTACK draft (not Meta).

This is the Substack counterpart to scripts/submit_source.py. It is kept as a
SEPARATE script so the two manual-submit paths stay cleanly divided:

    submit_source.py    → Meta (fb / ig / threads)  → tags platform:*  feed_name=user_submission
    submit_substack.py  → Substack draft            → tags substack_source  feed_name=user_substack

A Substack submission is written into the SAME news_items table (so it rides the
existing state-branch DB sync), but with:
  - feed_name = "user_substack"          → Meta pipeline keys on user_submission, so it skips this
  - tags      = ["substack_source", ...] → NO platform:* tags, so Meta publish never targets it

The local Mac then composes the draft from this row, token-free, via:
    substack_radar/compose.py morning --news-id <id>
(see scripts/drain_substack.py / the launchd drain job).

Usage (same shape as submit_source.py):
    python scripts/submit_substack.py --url "https://..."        --note "..."
    python scripts/submit_substack.py --text "full article body" --note "title"
    python scripts/submit_substack.py --yt  "https://youtu.be/.." --note "..."
"""
from __future__ import annotations
import hashlib, json, re, sys
from datetime import datetime, timezone
from pathlib import Path

_HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_HERE))

from src import db as dbmod
from src.schema import NewsItem
from substack_radar.hsin_brief import brief_block

# Reuse the proven fetch/transcript helpers from the Meta submit script —
# single source of truth, no duplication of the scraping logic.
from scripts.submit_source import (
    _fetch_page_text,
    _extract_yt_transcript,
    _make_news_id,
    YT_VIDEO_ID_RE,
)

SUBSTACK_TAG = "substack_source"
SUBSTACK_FEED = "user_substack"


def _submission_url(conn, url: str | None, news_id: str) -> str | None:
    """Keep a Substack submission separate when harvest already owns the URL.

    ``news_items.url`` is globally unique, while a harvested article and an
    owner-requested Substack draft are different workflow objects.  A URL
    fragment is browser-safe (it is not sent to the source server), stable for
    idempotency, and preserves a clickable link to the original source.
    """
    if not url or not url.lower().startswith(("http://", "https://")):
        return url
    owner = conn.execute(
        "SELECT id FROM news_items WHERE url=? LIMIT 1",
        (url,),
    ).fetchone()
    if not owner or owner["id"] == news_id:
        return url
    separator = "&" if "#" in url else "#"
    return f"{url}{separator}news-radar-substack={news_id}"


DESTINATIONS = ("article", "fb", "note")   # 2026-12-14 一站式投稿
_DEST_TAGS: list[str] = []                 # main() 依 --destinations 設定；空的＝舊行為（只寫文章）


def _save_substack_item(news_id: str, *, url: str | None, title: str,
                        body: str, source_type: str, extra_tags: list[str],
                        immediate: bool = False,
                        publish_now: bool = False,
                        submission_id: str = "",
                        variant: bool = False) -> dict:
    if submission_id and not re.fullmatch(r"[A-Za-z0-9_-]{8,80}", submission_id):
        raise ValueError("invalid control-plane submission id")
    if variant:
        # 儀表板「重產新版本」（2026-10-06）。平常同一個素材再投一次會刻意併入同一篇
        # （test_duplicate_substack_source_merges_*），重產則要當成獨立的新稿：身分證改由
        # 「素材＋這次投稿編號」組成。同一筆投稿重送仍然冪等。
        if not submission_id:
            raise ValueError("variant submissions require a control-plane submission id")
        news_id = _make_news_id(f"{news_id}:variant:{submission_id}")
        extra_tags = [*extra_tags, "regenerated"]
        if url and not url.lower().startswith(("http://", "https://")):
            # 全文投稿的合成網址（manual-text://雜湊）不會走 _submission_url 的去重，
            # 同一份全文重產會撞 news_items.url 的 UNIQUE；加上投稿編號區隔。
            url = f"{url}#variant-{submission_id}"
    conn = dbmod.get_conn()
    desired_tags = [
        SUBSTACK_TAG,
        "user_submission_substack",
        *extra_tags,
        *([f"control_submission:{submission_id}"] if submission_id else []),
        *(
            [
                "control_substack_route:"
                f"{submission_id}:"
                f"{'publish_now' if publish_now else 'draft_priority' if immediate else 'draft'}"
            ]
            if submission_id
            else []
        ),
        *(["immediate"] if immediate else []),
        *(["publish_now"] if publish_now else []),
        *_DEST_TAGS,
        # 2026-12-17：同一份素材投好幾次會併成同一篇，dest: 只剩聯集；逐筆記下這次投稿勾了什麼，
        # FB／Note 的結果才回得到勾的那一筆（drain_substack.compose_plan）。
        *([f"control_dest:{submission_id}:{tag[5:]}" for tag in _DEST_TAGS] if submission_id else []),
    ]
    if dbmod.news_exists(conn, news_id):
        row = conn.execute(
            "SELECT COALESCE(tags,'[]') AS tags FROM news_items WHERE id=?",
            (news_id,),
        ).fetchone()
        try:
            tags = json.loads(row["tags"] or "[]") if row else []
        except (json.JSONDecodeError, TypeError):
            tags = []
        merged_tags = list(dict.fromkeys([*tags, *desired_tags]))
        if merged_tags != tags:
            conn.execute(
                "UPDATE news_items SET tags=? WHERE id=?",
                (json.dumps(merged_tags, ensure_ascii=False), news_id),
            )
            conn.commit()
        conn.close()
        return {"status": "already_exists", "id": news_id}
    stored_url = _submission_url(conn, url, news_id)
    now = datetime.now(timezone.utc).isoformat()
    item = NewsItem(
        id=news_id,
        feed_name=SUBSTACK_FEED,
        feed_tier="primary",
        source_type=source_type,
        url=stored_url,
        title=title[:120] or "Substack submission",
        published_at=now,
        fetched_at=now,
        clean_markdown=body or "",
        word_count=len((body or "").split()),
        og_image_url=None,
        # `immediate` 標籤讓 Mac 端的 current-control drain 優先挑出這篇；
        # 所有帶 control_submission lineage 的新投稿都由已載入的快速 worker 服務，
        # 不會落入未啟用的 legacy hourly backlog。見 --only-current-control。
        tags=desired_tags,
        status="fetched",
    )
    dbmod.upsert_news(conn, item)
    conn.close()
    return {"status": "created", "id": news_id, "title": item.title,
            "word_count": item.word_count, "target": "substack"}


def _page_title(text: str) -> str:
    """素材的第一行當標題。主編的投稿說明、錄音與截圖的檔案編號、單獨一行的網址都不當標題。"""
    for line in (text or "").splitlines():
        line = line.strip().lstrip("#").strip()
        if line.startswith(("[[SCREENSHOTS:", "[[AUDIO:")) or re.fullmatch(r"https?://\S+", line):
            continue
        if len(line) >= 4:
            return line[:80]
    return ""


def _youtube_title(url: str) -> str:
    """抓不到字幕時，至少用 oEmbed 拿到影片真正的標題。失敗回空字串。"""
    try:
        import urllib.parse
        import urllib.request
        api = "https://www.youtube.com/oembed?format=json&url=" + urllib.parse.quote(url, safe="")
        with urllib.request.urlopen(api, timeout=10) as resp:
            return str(json.loads(resp.read().decode("utf-8")).get("title") or "")[:100]
    except Exception:
        return ""


def process_url(url: str, note: str = "", immediate: bool = False,
                publish_now: bool = False,
                submission_id: str = "", variant: bool = False) -> dict:
    news_id = _make_news_id("substack_" + url)
    body = _fetch_page_text(url) or ""
    if len(body.strip()) < 80:
        return {
            "status": "error",
            "error": "URL yielded insufficient readable text; paste the full text instead",
        }
    title = _page_title(body) or url.split("/")[-1][:80] or "網路文章"
    body = brief_block(note) + body
    return _save_substack_item(news_id, url=url, title=title, body=body,
                               source_type="article", extra_tags=[], immediate=immediate,
                               publish_now=publish_now,
                               submission_id=submission_id, variant=variant)


def process_text(text: str, note: str = "", immediate: bool = False,
                 publish_now: bool = False,
                 submission_id: str = "", variant: bool = False) -> dict:
    h = hashlib.md5(text.encode()).hexdigest()
    news_id = _make_news_id(f"substack_text_{h}")
    title = _page_title(text)
    if not title:                                     # 只有錄音、截圖或連結：有影片就用片名
        video = YT_VIDEO_ID_RE.search(text)
        title = (_youtube_title("https://youtu.be/" + video.group(1)) if video else "") \
            or ("截圖素材" if "[[SCREENSHOTS:" in text else "主編手記")
    text_body = brief_block(note) + text
    # news_items.url 是 UNIQUE NOT NULL：全文投稿沒有來源網址，但不能用空字串——
    # 第二篇 url='' 會撞 UNIQUE constraint 整個 submit 崩掉（2026-07-05 修）。
    # 改用每篇唯一的合成 url（非 http scheme，下游不會去抓）＝內容雜湊，天然去重。
    synthetic_url = f"manual-text://{h}"
    return _save_substack_item(news_id, url=synthetic_url, title=title, body=text_body,
                               source_type="text", extra_tags=["user_text"], immediate=immediate,
                               publish_now=publish_now,
                               submission_id=submission_id, variant=variant)


def process_youtube(url: str, note: str = "", immediate: bool = False,
                    publish_now: bool = False,
                    submission_id: str = "", variant: bool = False) -> dict:
    info = _extract_yt_transcript(url)
    if not info:
        # No transcript — fall back to treating it as a URL source.
        # 仍標 youtube + enrich_yt：Mac 端 drain 會用 Whisper 把無字幕影片轉出來。
        news_id = _make_news_id("substack_yt_nocap_" + _make_news_id(url))
        yt_title = _youtube_title(url) or "YouTube 影片"
        body = (brief_block(note)
                + f"# {yt_title}\n\n（無字幕，Mac 端會用 Whisper 轉逐字稿）\n\n## 種子來源\n{url}\n")
        return _save_substack_item(news_id, url=url, title=yt_title,
                                   body=body, source_type="youtube",
                                   extra_tags=["youtube", "video", "enrich_yt", "no_caption"],
                                   immediate=immediate, publish_now=publish_now,
                                   submission_id=submission_id, variant=variant)
    news_id = _make_news_id("substack_yt_" + info["video_id"])
    title = info["title"]
    body = (brief_block(note)
            + f"# {info['title']}\n\n(YouTube transcript, lang={info['language']})\n\n{info['transcript']}")
    return _save_substack_item(news_id, url=url, title=title, body=body,
                               source_type="youtube", extra_tags=["youtube", "video", "enrich_yt"],
                               immediate=immediate, publish_now=publish_now,
                               submission_id=submission_id, variant=variant)


def process_youtube_multi(urls: list[str], note: str = "", immediate: bool = False,
                          publish_now: bool = False,
                          submission_id: str = "", variant: bool = False) -> dict:
    """多支 YouTube 種子（巨人之聲多源）：把全部網址寫進 body，讓 Mac 端 drain
    觸發 enrich_youtube_sources.py 建『一主題 × 多一手源 + 書面深度報告』素材包。"""
    urls = [u.strip() for u in urls if u.strip()]
    if not urls:
        return {"status": "error", "error": "no youtube urls"}
    if len(urls) == 1:
        return process_youtube(
            urls[0], note, immediate=immediate, publish_now=publish_now,
            submission_id=submission_id, variant=variant,
        )
    key = hashlib.md5("|".join(sorted(urls)).encode()).hexdigest()
    news_id = _make_news_id("substack_ytmulti_" + key)
    seeds = "\n".join(urls)
    title = _youtube_title(urls[0]) or "多支 YouTube 影片"
    body = (brief_block(note) + f"# {title}\n\n（{len(urls)} 支 YouTube 種子；Mac 端會自動建深度素材包："
            f"全逐字稿（無字幕走 Whisper）＋自動搜尋對應書面深度報告）\n\n## 種子來源\n{seeds}\n")
    return _save_substack_item(news_id, url=urls[0], title=title, body=body,
                               source_type="youtube",
                               extra_tags=["youtube", "video", "enrich_yt", "multi_source"],
                               immediate=immediate, publish_now=publish_now,
                               submission_id=submission_id, variant=variant)


_RAW_BASE = "https://raw.githubusercontent.com/HsinTiger/news-radar/main/"


def process_images(paths: list[str], note: str = "", immediate: bool = False,
                   publish_now: bool = False,
                   submission_id: str = "", variant: bool = False) -> dict:
    """One or more uploaded screenshots → ONE Substack draft seed.

    There is no OCR in the cloud, so `note` is REQUIRED and used as the textual
    seed (what the images are about / your angle). The images are embedded as
    markdown refs so compose.py can reference them in the draft.
    """
    paths = [p.strip() for p in paths if p.strip()]
    if not paths:
        return {"status": "error", "error": "no image paths"}
    if not note.strip():
        return {"status": "error", "error": "note required for image submission (no OCR — describe the topic/angle)"}

    key = "|".join(sorted(paths))
    news_id = _make_news_id("substack_img_" + hashlib.md5(key.encode()).hexdigest())
    refs = "\n".join(f"![screenshot]({_RAW_BASE}{p})" for p in paths)
    body = brief_block(note) + f"# 截圖素材（{len(paths)} 張）\n\n（使用者上傳 {len(paths)} 張截圖作為素材）\n\n{refs}"
    return _save_substack_item(news_id, url=_RAW_BASE + paths[0], title=f"截圖素材（{len(paths)} 張）", body=body,
                               source_type="image", extra_tags=["user_image", f"images:{len(paths)}"],
                               immediate=immediate, publish_now=publish_now,
                               submission_id=submission_id, variant=variant)


def main():
    import argparse
    p = argparse.ArgumentParser(description="Submit a source for a SUBSTACK draft")
    p.add_argument("--url", type=str)
    p.add_argument("--text", type=str)
    p.add_argument("--yt", type=str, help="YouTube 網址；可逗號分隔多支（巨人之聲多源種子）")
    p.add_argument("--images", type=str, help="comma-separated repo-relative image paths")
    p.add_argument("--note", type=str, default="")
    p.add_argument("--immediate", action="store_true",
                   help="標記 immediate → Mac 端快速 drain（每 5 分鐘）優先立刻寫稿，不等每小時排程")
    p.add_argument(
        "--publish-now",
        action="store_true",
        help="完成寫稿、封面與品質閘門後發布同一個 Substack draft",
    )
    p.add_argument("--submission-id", default="",
                   help="Social Ops control-plane ID; stored as metadata for truthful draft reporting")
    p.add_argument("--variant", action="store_true",
                   help="重產新版本：當成獨立的新稿，不併入同一素材的舊投稿（需要 --submission-id）")
    p.add_argument("--destinations", default="",
                   help="一站式投稿：article,fb,note（逗號分隔；空的＝只寫文章）")
    args = p.parse_args()
    dests = [d.strip() for d in (args.destinations or "").split(",") if d.strip()]
    unknown = [d for d in dests if d not in DESTINATIONS]
    if unknown:
        print(json.dumps({"status": "error", "error": f"unknown destinations: {unknown}"}, ensure_ascii=False))
        return 1
    global _DEST_TAGS
    _DEST_TAGS = [f"dest:{d}" for d in dict.fromkeys(dests)]

    if args.url:
        result = process_url(args.url, args.note, immediate=args.immediate,
                             publish_now=args.publish_now,
                             submission_id=args.submission_id, variant=args.variant)
    elif args.text:
        result = process_text(args.text, args.note, immediate=args.immediate,
                              publish_now=args.publish_now,
                              submission_id=args.submission_id, variant=args.variant)
    elif args.yt:
        result = process_youtube_multi(args.yt.split(","), args.note, immediate=args.immediate,
                                       publish_now=args.publish_now,
                                       submission_id=args.submission_id, variant=args.variant)
    elif args.images:
        result = process_images(args.images.split(","), args.note, immediate=args.immediate,
                                publish_now=args.publish_now,
                                submission_id=args.submission_id, variant=args.variant)
    else:
        result = {"status": "error", "error": "one of --url / --text / --yt / --images required"}

    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result.get("status") in ("created", "already_exists") else 1


if __name__ == "__main__":
    sys.exit(main())
