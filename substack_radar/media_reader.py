"""投稿的錄音、截圖直接交給 Gemini 讀（2026-12-14 主編：不用讓 Mac 先轉一手，直接丟給 LLM 當素材）。

- Gemini 一次讀完原檔，同一步吐出逐字稿／圖上文字與圖說。後面的寫手和稽核要拿文字對帳
  （「每一句都對得到他說過的話」），所以讀出來的文字一定要留。
- 原檔＋讀出來的文字存進私人 repo（~/news-radar-media → HsinTiger/news-radar-media）並推上 GitHub 備份；
  主編 12-14 選的。news_radar 的 repo 是公開的，原檔絕對不能放進去——推之前會確認備份 repo 是私人的。
- 讀過的投稿有快取：同一份投稿重寫不會再叫一次 Gemini。
- Gemini 不能用時退回本機：錄音用 mlx-whisper small，截圖用 macOS 文字辨識。
"""
from __future__ import annotations

import json
import os
import subprocess
import tempfile
from datetime import datetime
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
MEDIA_REPO = Path(os.getenv("NEWS_RADAR_MEDIA_REPO") or (Path.home() / "news-radar-media"))
MEDIA_REMOTE = "HsinTiger/news-radar-media"
MODELS = ("gemini-3-flash-preview", "gemini-flash-latest")
_EXT = {"audio/mp4": ".m4a", "audio/x-m4a": ".m4a", "audio/m4a": ".m4a", "audio/aac": ".aac",
        "audio/mpeg": ".mp3", "audio/mp3": ".mp3", "audio/wav": ".wav", "audio/x-wav": ".wav",
        "audio/webm": ".webm", "audio/ogg": ".ogg",
        "image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp"}

AUDIO_PROMPT = ("逐字轉錄這段錄音。用台灣繁體中文，照說話的人原本的用字，不要潤飾、不要摘要、不要補字；"
                "聽不清楚的地方寫［聽不清楚］。只輸出逐字稿，不要加任何說明。")
IMAGE_PROMPT = ("這幾張截圖是寫作素材。請依圖片順序：1. 照抄圖上所有文字（保持原文，不翻譯、不改寫）；"
                "2. 圖表或照片用一句話說明它在表達什麼，寫成「（圖說：…）」。每張圖前面標「第 N 張」。"
                "說明用台灣繁體中文，不要加你自己的評論或推論。")

_private_checked: bool | None = None


def folder(submission_id: str, when: datetime | None = None) -> Path:
    """這份投稿在備份 repo 裡的資料夾（YYYY/MM/<投稿編號>）；已經有就沿用。"""
    hits = sorted(MEDIA_REPO.glob(f"*/*/{submission_id}"))
    if hits:
        return hits[0]
    when = when or datetime.now()
    return MEDIA_REPO / f"{when:%Y}" / f"{when:%m}" / submission_id


def _gemini(parts: list[tuple[bytes, str]], prompt: str) -> tuple[str, str]:
    key = os.environ.get("GEMINI_API_KEY")
    if not key:
        from dotenv import load_dotenv
        load_dotenv(REPO / ".env", override=True)
        key = os.environ.get("GEMINI_API_KEY", "")
    from google import genai
    from google.genai import types

    client = genai.Client(api_key=key)
    last: Exception | None = None
    for model in MODELS:
        try:
            resp = client.models.generate_content(
                model=model, contents=[*[types.Part.from_bytes(data=d, mime_type=m) for d, m in parts], prompt])
            text = (resp.text or "").strip()
            if text:
                return text, model
        except Exception as exc:                      # noqa: BLE001
            last = exc
            print(f"[Media] ⚠️ {model} 讀不了：{str(exc)[:100]}")
    raise RuntimeError(f"Gemini 都讀不了：{last}")


def _local_audio(path: str) -> str:
    try:
        from scripts.enrich_youtube_sources import _mlx_transcribe
        return _mlx_transcribe(path)
    except Exception as exc:                          # noqa: BLE001
        print(f"[Media] ⚠️ 本機語音模型也不能用：{str(exc)[:80]}")
        return ""


def _local_images(paths: list[str]) -> str:
    from substack_radar.screenshots import _ocr
    try:
        return _ocr(paths)
    except Exception as exc:                          # noqa: BLE001
        print(f"[Media] ⚠️ 本機文字辨識也失敗：{str(exc)[:80]}")
        return ""


def _write_meta(d: Path, key: str, info: dict) -> None:
    path = d / "meta.json"
    try:
        meta = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    except Exception:                                 # noqa: BLE001
        meta = {}
    meta[key] = {**info, "at": datetime.now().isoformat(timespec="seconds")}
    path.write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def read_audio(submission_id: str, data: bytes, mime: str, *, ask=None, local=None, push=True) -> str:
    """錄音 → 逐字稿。Gemini 直接聽；不行才用本機語音模型。原檔與逐字稿都留在備份 repo。"""
    d = folder(submission_id)
    cached = d / "audio_transcript.md"
    if cached.exists():
        return cached.read_text(encoding="utf-8").strip()
    d.mkdir(parents=True, exist_ok=True)
    audio_path = d / f"audio{_EXT.get(mime, '.m4a')}"
    audio_path.write_bytes(data)
    text, by = "", ""
    try:
        text, by = (ask or _gemini)([(data, mime)], AUDIO_PROMPT)
    except Exception as exc:                          # noqa: BLE001
        print(f"[Media] ⚠️ 錄音交給 Gemini 失敗，改用本機：{str(exc)[:100]}")
    if not text:
        text, by = (local or _local_audio)(str(audio_path)).strip(), "local-whisper"
    if text:
        cached.write_text(text + "\n", encoding="utf-8")
    _write_meta(d, "audio", {"file": audio_path.name, "mime": mime, "bytes": len(data), "read_by": by if text else "",
                             "chars": len(text)})
    if push:
        backup()
    print(f"[Media] 錄音 {len(data) / 1e6:.1f} MB → {len(text)} 字（{by or '沒讀出來'}）")
    return text


def read_images(submission_id: str, images: list[tuple[bytes, str]], *, ask=None, local=None, push=True) -> str:
    """截圖 → 圖上文字＋圖說。Gemini 直接看；不行才用 macOS 文字辨識。原檔與文字都留在備份 repo。"""
    d = folder(submission_id)
    cached = d / "images.md"
    if cached.exists():
        return cached.read_text(encoding="utf-8").strip()
    d.mkdir(parents=True, exist_ok=True)
    paths = []
    for i, (data, mime) in enumerate(images, 1):
        path = d / f"shot{i}{_EXT.get(mime, '.jpg')}"
        path.write_bytes(data)
        paths.append(str(path))
    text, by = "", ""
    if images:
        try:
            text, by = (ask or _gemini)(images, IMAGE_PROMPT)
        except Exception as exc:                      # noqa: BLE001
            print(f"[Media] ⚠️ 截圖交給 Gemini 失敗，改用本機：{str(exc)[:100]}")
        if not text:
            text, by = (local or _local_images)(paths).strip(), "macos-ocr"
    if text:
        cached.write_text(text + "\n", encoding="utf-8")
    _write_meta(d, "images", {"files": [Path(p).name for p in paths], "read_by": by if text else "", "chars": len(text)})
    if push:
        backup()
    print(f"[Media] 截圖 {len(images)} 張 → {len(text)} 字（{by or '沒讀出來'}）")
    return text


def _repo_is_private(run=subprocess.run) -> bool:
    """推之前確認備份 repo 還是私人的（一個行程只查一次）。查不到就當作不是，寧可不推。"""
    global _private_checked
    if _private_checked is None:
        try:
            out = run(["gh", "repo", "view", MEDIA_REMOTE, "--json", "visibility", "--jq", ".visibility"],
                      capture_output=True, text=True, timeout=60)
            _private_checked = out.returncode == 0 and out.stdout.strip().upper() == "PRIVATE"
        except Exception:                             # noqa: BLE001
            _private_checked = False
    return _private_checked


def backup(*, run=subprocess.run) -> bool:
    """把備份 repo 的新檔案 commit 並推上 GitHub。失敗只印警告，下次再推（檔案都還在本機）。"""
    if not (MEDIA_REPO / ".git").exists():
        print(f"[Media] ⚠️ 找不到備份 repo（{MEDIA_REPO}），原檔先留在本機")
        return False
    git = ["git", "-C", str(MEDIA_REPO)]
    try:
        run([*git, "add", "-A"], check=True, capture_output=True, timeout=60)
        staged = run([*git, "diff", "--cached", "--quiet"], capture_output=True, timeout=60)
        if staged.returncode != 0:
            run([*git, "commit", "-q", "-m", f"投稿原檔 {datetime.now():%Y-%m-%d %H:%M}"], check=True,
                capture_output=True, timeout=60)
        if not _repo_is_private(run):
            print("[Media] 🛑 備份 repo 不是私人的（或查不到），不推；原檔留在本機")
            return False
        pushed = run([*git, "push", "-q", "origin", "HEAD"], capture_output=True, text=True, timeout=180)
        if pushed.returncode != 0:
            print(f"[Media] ⚠️ 推不上去，下次再推：{(pushed.stderr or '')[:120]}")
            return False
        return True
    except Exception as exc:                          # noqa: BLE001
        print(f"[Media] ⚠️ 備份失敗，下次再推：{str(exc)[:120]}")
        return False
