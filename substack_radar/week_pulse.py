"""這一週大家在談什麼：審題台的靈感來源。

主編 2026-12-22：題目要接地氣、趕得上時事；節目專欄那批來源談的都是當週最熱的事，拿來當啟發寫自己的觀點，
不時結合我們的生活、台灣的新聞；寫天下、商周不見得會報的，他們太大，不在乎市井小民的聲音。

三種來源，都只給標題，不給內容（寫手不會看到任何一支影片、一篇報導在講什麼）：
- N 台灣這一週的新聞：只留跟荷包、工作、生活有關的，同一件事併成一則，越多家報的排越前面
- P 鄉民在問什麼：PTT 股票／科技工作／房屋板，和 Google 搜尋趨勢
- V 國外節目在談什麼：節目專欄 40 個、AI 專欄 26 個頻道這一週的標題
"""
from __future__ import annotations

import json
import re
import sqlite3
import subprocess
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, timedelta
from pathlib import Path

DAYS = 7
LIMIT = {"N": 45, "P": 30, "V": 30}
NEWS_FEEDS = ("ETtoday 即時", "自由時報 政治", "TechNews 科技新報", "中央社 國際", "中央社 政治", "中央社 財經", "公視新聞 PTS",
              "金管會 新聞稿", "中央銀行 新聞稿", "行政院 消費警訊", "行政院 本院新聞", "證交所 官方訊息")
OFFICIAL = ("金管會", "中央銀行", "行政院")
WALLET = re.compile(
    r"薪|加班|裁員|失業|就業|缺工|年終|尾牙|獎金|工時|勞保|勞退|退休|年金|健保|長照|育兒|托育|生育|補助|普發|津貼|"
    r"房租|租屋|租金|房貸|青安|買房|房價|囤房|物價|通膨|漲價|調漲|降價|電費|油價|水費|票價|存款|定存|升息|降息|信用卡|"
    r"網銀|盜刷|詐騙|個資|保費|理賠|ETF|定期定額|配息|殖利率|存股|散戶|當沖|融資|學貸|報稅|所得稅|房屋稅|扣繳|"
    r"外送|超商|便當|早餐|咖啡|手搖|通勤|捷運|停車|離職|轉職|過勞|職災|勞動部|工會|罷工|責任制|"
    r"AI.{0,12}(?:工作|職場|取代|工程師|裁)|(?:工作|職場|取代|工程師|裁).{0,12}AI")
NOISE = re.compile(r"廣編|廣告|業配|贊助|置入|特企|PR稿|酒駕|性侵|猥褻|兇殺|命案|分屍|婚外情|走光|開獎|樂透|威力彩|星座|運勢|統一發票|選舉|立委.{0,6}質詢|獨家贈品|黨工|黨部|國民黨|民進黨|民眾黨|抵押房產|柯志恩|鄭麗文|沈伯洋")
_ZH = re.compile(r"[\u4e00-\u9fff]")


def _grams(title: str) -> set[str]:
    text = re.sub(r"[^\u4e00-\u9fffA-Za-z0-9]", " ", title)
    zh = "".join(ch if _ZH.match(ch) else " " for ch in text)
    return {w[i:i + 2] for w in zh.split() for i in range(len(w) - 1)} | {w.lower() for w in re.findall(r"[A-Za-z][A-Za-z0-9]{2,}", text)}


def cluster(items: list[dict], *, limit: int) -> list[dict]:
    """同一件事併成一則。回 [{title, source, date, url, outlets}]，越多家報、越新的排越前面；官方公告多給一點。"""
    groups: list[dict] = []
    for it in sorted(items, key=lambda x: x["date"], reverse=True):
        g = _grams(it["title"])
        if len(g) < 4:
            continue
        home = next((c for c in groups if len(g & c["grams"]) >= 5 and len(g & c["grams"]) / min(len(g), len(c["grams"])) >= 0.4), None)
        if home:
            home["feeds"].add(it["source"])
            home["n"] += 1
        else:
            groups.append({**it, "grams": g, "feeds": {it["source"]}, "n": 1})
    score = lambda c: (3 * len(c["feeds"]) + min(c["n"], 6) + (2 if c["source"].startswith(OFFICIAL) else 0) + (1 if re.search(r"\d", c["title"]) else 0), c["date"])      # noqa: E731
    out, per = [], {}
    for c in sorted(groups, key=score, reverse=True):
        word = (WALLET.search(c["title"]) or re.search("$", "")).group(0)
        per[word] = per.get(word, 0) + 1
        if per[word] <= 2:                               # 「普發一萬」一週有六則，留兩則就好，把位子讓給別的事
            out.append({"title": c["title"], "source": c["source"], "date": c["date"], "url": c["url"], "outlets": len(c["feeds"]), "count": c["n"]})
    return out[:limit]


def taiwan_news(day: date, *, db_path=None, limit: int = LIMIT["N"]) -> list[dict]:
    try:
        from substack_radar.compose import NEWS_DB_PATH
        conn = sqlite3.connect(f"file:{db_path or NEWS_DB_PATH}?mode=ro", uri=True)
        try:
            marks = ",".join("?" * len(NEWS_FEEDS))
            rows = conn.execute(f"SELECT title, feed_name, substr(published_at, 1, 10), url FROM news_items WHERE feed_name IN ({marks}) "
                                "AND substr(published_at, 1, 10) BETWEEN ? AND ?", (*NEWS_FEEDS, (day - timedelta(days=DAYS)).isoformat(), day.isoformat())).fetchall()
        finally:
            conn.close()
    except Exception as exc:                             # noqa: BLE001
        print(f"[WeekPulse] ⚠️ 讀不到新聞庫：{str(exc)[:80]}")
        return []
    keep = [{"title": t.strip(), "source": f, "date": d, "url": u} for t, f, d, u in rows if t and WALLET.search(t) and not NOISE.search(t)]
    return cluster(keep, limit=limit)


def street_talk(day: date, *, buzz=None, buzz_dir: Path | None = None, limit: int = LIMIT["P"]) -> list[dict]:
    """鄉民在問什麼。每天抓一次會存檔，這裡把這一週存過的併起來；整理表、公告、簡體的不要。"""
    from substack_radar import reader_signals
    folder = Path(buzz_dir) if buzz_dir is not None else reader_signals.BUZZ_DIR
    days: list[tuple[str, list[str]]] = []
    try:
        days.append((day.isoformat(), (buzz or reader_signals.taiwan_buzz)()))
    except Exception as exc:                             # noqa: BLE001
        print(f"[WeekPulse] ⚠️ 今天的熱門話題抓不到：{str(exc)[:80]}")
    for i in range(1, DAYS + 1):
        d = (day - timedelta(days=i)).isoformat()
        try:
            days.append((d, json.loads((folder / f"{d}.json").read_text(encoding="utf-8"))["items"]))
        except Exception:                                # noqa: BLE001
            continue
    out, seen = [], []
    for d, items in days:
        for x in items:
            source, _, title = x.partition("｜")
            if not source.startswith(("PTT", "Google")) or re.search(r"\[(?:情報|公告|問卷|創作|販售|徵才)\]|盤[中後]閒聊", title) or NOISE.search(title):
                continue
            title = re.sub(r"^\[[^\]]+\]\s*", "", title).strip()
            g = _grams(title)
            if len(_ZH.findall(title)) < 6 or not (WALLET.search(title) or source.startswith("PTT")) or any(len(g & s) >= 4 for s in seen):
                continue
            seen.append(g)
            out.append({"title": title, "source": source, "date": d, "url": ""})
    return out[:limit]


def _channel(bin_path: str, url: str) -> list[dict]:
    proc = subprocess.run([bin_path, "--flat-playlist", "--no-warnings", "-I", "1:3", "--extractor-args", "youtubetab:approximate_date",
                           "--print", "%(upload_date)s\t%(duration)s\t%(channel,playlist_channel,playlist_title)s\t%(title)s\t%(id)s", url], capture_output=True, text=True, timeout=25)
    rows = []
    for line in (proc.stdout or "").splitlines():
        parts = line.split("\t")
        if len(parts) == 5 and re.fullmatch(r"\d{8}", parts[0]):
            rows.append({"date": f"{parts[0][:4]}-{parts[0][4:6]}-{parts[0][6:]}", "seconds": float(parts[1]) if re.fullmatch(r"[\d.]+", parts[1]) else 0.0,
                         "source": parts[2].removesuffix(" - Videos"), "title": parts[3].strip(), "url": f"https://www.youtube.com/watch?v={parts[4]}"})
    return rows


def shows(day: date, *, sources=None, fetch=None, limit: int = LIMIT["V"], budget_s: int = 150) -> list[dict]:
    """節目專欄和 AI 專欄的頻道這一週出了什麼（十分鐘以上的才算節目）。只抓標題，一個頻道約一秒。"""
    if sources is None:
        from substack_radar.compose import AI_SOURCES_PATH
        from substack_radar.youtube_transcripts import PODCAST_SOURCES_PATH, load_sources
        sources = [s["url"] for p in (PODCAST_SOURCES_PATH, AI_SOURCES_PATH) for s in load_sources(p) if s.get("url")]
    if fetch is None:
        from substack_radar.youtube_transcripts import _yt_dlp_bin
        bin_path = _yt_dlp_bin()
        if not bin_path:
            return []
        fetch = lambda url: _channel(bin_path, url)      # noqa: E731

    def one(url: str) -> list[dict]:
        try:
            return fetch(url)
        except Exception:                                # noqa: BLE001
            return []
    found: list[dict] = []
    pool = ThreadPoolExecutor(5)
    jobs = [pool.submit(one, u) for u in sources]
    try:
        for job in as_completed(jobs, timeout=budget_s):
            found += job.result()
    except TimeoutError:
        print(f"[WeekPulse] ⏱️ 節目標題抓了 {budget_s} 秒還沒完，先用已經抓到的")
    pool.shutdown(wait=False, cancel_futures=True)
    first = (day - timedelta(days=DAYS)).isoformat()
    fresh = [x for x in found if first <= x["date"] <= day.isoformat() and x["seconds"] >= 600]
    per: dict[str, int] = {}
    out = []
    for x in sorted(fresh, key=lambda x: x["date"], reverse=True):
        if per.get(x["source"], 0) < 2 and x["title"] not in [o["title"] for o in out]:
            per[x["source"]] = per.get(x["source"], 0) + 1
            out.append({k: x[k] for k in ("title", "source", "date", "url")})
    return out[:limit]


def collect(day: date) -> dict[str, list[dict]]:
    """{"N": [...], "P": [...], "V": [...]}，每則帶 id（N1、P3…）。任何一種抓不到就是空的，不影響其他。"""
    out = {"N": taiwan_news(day), "P": street_talk(day), "V": shows(day)}
    for key, items in out.items():
        for i, x in enumerate(items, 1):
            x["id"] = f"{key}{i}"
    print(f"[WeekPulse] 這一週：台灣新聞 {len(out['N'])} 件、鄉民 {len(out['P'])} 則、節目 {len(out['V'])} 集")
    return out


def as_text(pulse: dict[str, list[dict]]) -> str:
    def line(x):
        tail = f"，{x['outlets']} 家報" if x.get("outlets", 1) > 1 else ""
        return f"{x['id']}｜{x['date'][5:]}｜{x['source'].split()[0]}{tail}｜{x['title'][:80]}"
    heads = {"N": "台灣這一週的新聞（跟荷包、工作、生活有關的）", "P": "鄉民在問什麼（PTT、Google 搜尋）", "V": "國外節目這一週在談什麼（只有標題）"}
    return "\n\n".join(f"〔{heads[k]}〕\n" + ("\n".join(line(x) for x in pulse.get(k) or []) or "（沒有）") for k in heads)
