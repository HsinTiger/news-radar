"""投稿錄音 → 文字（2026-12-14 一站式投稿）。

投稿頁把錄音切段存在雲端，素材開頭留標記 `[[AUDIO:<投稿編號>:<段數>:<material|view>]]`；
寫稿前在這裡用 owner token 取回、接起來，直接交給 Gemini 聽（media_reader；主編 12-14：不用讓 Mac
先轉一手），原檔與逐字稿備份到私人 repo；Gemini 不能用才退回本機語音模型。

- view：主編說的是「我自己的想法」→ 接在 brief 的 view 後面，寫手會拿來當文章主幹。
- material：錄音本身是素材 → 換成一段「錄音素材」放進正文。
轉錄失敗就把標記拿掉、回報 0 字，由 compose 的「素材夠不夠」那一關決定要不要通知主編。
"""
from __future__ import annotations

import base64
import json
import os
import re
import tempfile
import urllib.request
from pathlib import Path

_MARK = re.compile(r"\[\[AUDIO:([A-Za-z0-9_-]{8,80}):(\d+):(material|view)\]\]\n*")
API = os.getenv("SOCIAL_OPS_API_URL") or "https://news-radar-submit.smartmmmoney.workers.dev"
_EXT = {"audio/mp4": ".m4a", "audio/x-m4a": ".m4a", "audio/m4a": ".m4a", "audio/aac": ".aac",
        "audio/mpeg": ".mp3", "audio/mp3": ".mp3", "audio/wav": ".wav", "audio/x-wav": ".wav",
        "audio/webm": ".webm", "audio/ogg": ".ogg"}


def _fetch(submission_id: str) -> list[dict]:
    req = urllib.request.Request(
        f"{API.rstrip('/')}/api/submissions/{submission_id}/audio",
        headers={"Authorization": f"Bearer {os.environ['SOCIAL_OPS_OWNER_TOKEN']}",
                 "User-Agent": "news-radar-compose"})
    with urllib.request.urlopen(req, timeout=120) as resp:
        return json.loads(resp.read().decode("utf-8")).get("chunks") or []


def _transcribe(path: str) -> str:
    """mlx-whisper small（Metal）優先；不行再用 faster-whisper small（CPU）。base 的中文不能用，不退到 base。"""
    try:
        from scripts.enrich_youtube_sources import _mlx_transcribe
        text = _mlx_transcribe(path)
        if text:
            return text
    except Exception as exc:                          # noqa: BLE001
        print(f"[Audio] ⚠️ mlx-whisper 不能用：{str(exc)[:80]}")
    try:
        from faster_whisper import WhisperModel
        model = WhisperModel("small", device="cpu", compute_type="int8")
        segments, _ = model.transcribe(path, language=None, vad_filter=True)
        return " ".join(s.text.strip() for s in segments).strip()
    except Exception as exc:                          # noqa: BLE001
        print(f"[Audio] ⚠️ faster-whisper 也失敗：{str(exc)[:80]}")
        return ""


def resolve(body: str, brief: dict | None = None, *, fetch=_fetch, transcribe=None, read=None) -> tuple[str, dict, int]:
    """把錄音標記換成文字。回 (新素材, 新 brief, 轉出的字數)；沒有標記回 (原文, 原 brief, -1)。"""
    brief = dict(brief or {})
    m = _MARK.search(body or "")
    if not m:
        return body or "", brief, -1
    text = ""
    try:
        chunks = sorted(fetch(m.group(1)), key=lambda c: int(c.get("idx", 0)))
        if chunks:
            data = b"".join(base64.b64decode(c["data_b64"]) for c in chunks)
            mime = chunks[0].get("mime", "") or "audio/mp4"
            if transcribe is not None:                # 明確指定本機轉錄（測試、手動補救）
                with tempfile.TemporaryDirectory() as tmp:
                    path = Path(tmp) / f"voice{_EXT.get(mime, '.m4a')}"
                    path.write_bytes(data)
                    text = transcribe(str(path)).strip()
            else:
                from substack_radar.media_reader import read_audio
                text = (read or read_audio)(m.group(1), data, mime).strip()
    except Exception as exc:                          # noqa: BLE001
        print(f"[Audio] ⚠️ 錄音取回或轉錄失敗：{str(exc)[:120]}")
    role = m.group(3)
    print(f"[Audio] 錄音（{'我的想法' if role == 'view' else '素材'}）→ 轉出 {len(text)} 字")
    if role == "view" and text:
        brief["view"] = ((brief.get("view") or "") + "\n\n" + text).strip()
        block = ""
    else:
        block = f"# 錄音素材（文字由系統轉錄，可能有錯字）\n\n{text}\n\n" if text else ""
    return _MARK.sub(block, body, count=1), brief, len(text)
