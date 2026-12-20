"""
News Radar · pytest 共用 fixtures

設計原則：
  - 所有 fixture 都是 deterministic：不打網路、不動 production DB。
  - 測試資料存在 tests/fixtures/，寫實但精簡。
  - temp DB 走 tmp_path + init_db(), 每個測試互不干擾。

若 pytest 尚未安裝：`pip install pytest pytest-asyncio`
"""
from __future__ import annotations
import sys
from pathlib import Path

import pytest

_BASE = Path(__file__).resolve().parent.parent
# 把 news_radar/ 加入 sys.path，tests 以 `from src.xxx import` 引用
sys.path.insert(0, str(_BASE))

FIXTURES = Path(__file__).resolve().parent / "fixtures"


@pytest.fixture
def fixtures_dir() -> Path:
    return FIXTURES


@pytest.fixture
def sample_html_en() -> str:
    """Simon Willison 風格的一篇 tech blog HTML fixture。"""
    path = FIXTURES / "sample_blog_en.html"
    return path.read_text(encoding="utf-8")


@pytest.fixture
def sample_html_paywall() -> str:
    """模擬被 paywall 擋下、只剩標題 + login prompt 的極短 HTML。"""
    path = FIXTURES / "sample_paywall.html"
    return path.read_text(encoding="utf-8")


@pytest.fixture
def minimal_config() -> dict:
    """最小可用的 config dict，給 cleaner/fetcher 吃。"""
    return {
        "feeds": [],
        "filters": {
            "min_word_count": 100,
            "max_age_hours": 168,
            "duplicate_similarity": 0.85,
        },
        "keywords": {
            "must_include_any": ["OpenAI", "Anthropic", "NVIDIA"],
            "must_exclude_any": ["crypto", "NFT"],
        },
    }


@pytest.fixture
def tmp_db(tmp_path, monkeypatch):
    """為每個測試建立一個獨立的 SQLite DB。
    monkeypatch 把 db.DB_PATH 指到 tmp 位置，避免汙染 production。
    """
    from src import db as dbmod

    tmp_db_path = tmp_path / "test_radar.db"
    schema_src = _BASE / "data" / "01_harvest" / "schema.sql"
    schema_dst = tmp_path / "schema.sql"
    schema_dst.write_text(schema_src.read_text(encoding="utf-8"), encoding="utf-8")

    monkeypatch.setattr(dbmod, "DB_PATH", tmp_db_path)
    monkeypatch.setattr(dbmod, "SCHEMA_PATH", schema_dst)

    dbmod.init_db()
    yield tmp_db_path


@pytest.fixture(autouse=True)
def _isolate_live_runtime_markers(tmp_path_factory, monkeypatch):
    """測試不准碰 Mac 上真實的執行期狀態檔。

    2026-10-09：模擬「推送成功」的既有測試會走到清除 Substack 登入失效標記的路徑，
    清的是 data/substack_drafts/ 底下真的那一份——跑一次完整測試，排程的防空轉保護
    就被拿掉了。所有這類路徑一律導向暫存目錄。"""
    sandbox = tmp_path_factory.mktemp("runtime-markers")
    try:
        from src import run_log
        monkeypatch.setattr(run_log, "LOG_DIR", sandbox / "writing-logs")   # 測試不准寫進正式寫稿紀錄
    except Exception:
        pass
    try:
        # 測試絕不准去點真的 Gemini 網頁版（2026-12-21）：設定檔指到不存在的地方＝關掉；
        # 暫停標記和鎖也放暫存目錄；真的開網頁那一步換成直接報錯。
        from src import gemini_web
        monkeypatch.setenv("GEMINI_WEB", "0")
        monkeypatch.setattr(gemini_web, "STATE_DIR", sandbox / "gemini-web")
        monkeypatch.setattr(gemini_web, "PROFILE", sandbox / "gemini-web" / "no-profile")
        monkeypatch.setattr(gemini_web, "MARKER", sandbox / "gemini-web" / "pause.json")
        monkeypatch.setattr(gemini_web, "LOCK", sandbox / "gemini-web" / "lock")
        monkeypatch.setattr(gemini_web, "_fails", 0)
        monkeypatch.setattr(gemini_web, "_close_registered", True)

        def _no_real_chrome(*_a, **_k):
            raise AssertionError("測試不准開真的 Chrome")

        monkeypatch.setattr(gemini_web, "_ensure_chrome", _no_real_chrome)
        monkeypatch.setattr(gemini_web, "_run", _no_real_chrome)
    except Exception:
        pass
    try:
        from src import llm_brain
        monkeypatch.setattr(llm_brain, "AGY_DEAD_MARKER", sandbox / ".agy_dead.json")
        monkeypatch.setattr(llm_brain, "_AGY_DEAD_SNAPSHOT", set())   # 行程內狀態也不准跨測試殘留
    except Exception:
        pass
    try:
        from substack_radar import compose
        monkeypatch.setattr(compose, "SUBSTACK_AUTH_MARKER", sandbox / ".substack_auth_failed")
    except Exception:
        pass
    try:
        from scripts import drain_substack
        monkeypatch.setattr(drain_substack, "ATTEMPTS_FILE", sandbox / ".substack_attempts.json")
        monkeypatch.setattr(drain_substack, "_substack_login_ok", lambda: True)
        monkeypatch.setattr(drain_substack, "_in_morning_window", lambda now=None: False)
    except Exception:
        pass


@pytest.fixture(autouse=True)
def _no_live_model_calls(monkeypatch):
    """測試不准真的叫模型或查 agy 上架清單（2026-10-17：加了「只試架上模型」後，兩個測試
    真的打到本機閘道、拿到模型的隨機回覆）。要測這些的測試自己再 monkeypatch。"""
    try:
        from substack_radar import quality_loop
        def _blocked(*_a, **_k):
            raise RuntimeError("測試中不准呼叫開源模型閘道")
        monkeypatch.setattr(quality_loop, "_oss_chat", _blocked)
        # 2026-11-16：重寫與標題台改成照寫稿順序（Haiku 優先），測試也不准真的叫 Claude CLI
        monkeypatch.setenv("CLAUDE_CLI_BIN", "claude-blocked-in-tests")   # which() 找不到＝不會真的叫
    except Exception:
        pass
    try:
        from src import agy_models
        monkeypatch.setattr(agy_models, "available_models", lambda **_k: [])
    except Exception:
        pass


@pytest.fixture(autouse=True)
def _isolate_writing_logs(tmp_path, monkeypatch):
    """測試不准寫進正式的 logs/writing/*.csv（2026-11-22 跑測試把審稿紀錄混進正式帳，還原時誤刪正式資料）。"""
    try:
        from src import run_log
    except Exception:
        return
    monkeypatch.setattr(run_log, "LOG_DIR", tmp_path / "writing_logs")


@pytest.fixture(autouse=True)
def _no_private_experiences(tmp_path, monkeypatch):
    """測試不讀信哥本機的私人原話（data/private，不進 git），不然換一台機器結果就不同。"""
    from substack_radar import composer, style_gate
    missing = tmp_path / "no-private-experiences.md"
    monkeypatch.setattr(composer, "HSIN_PRIVATE_EXPERIENCES_PATH", missing)
    monkeypatch.setattr(style_gate, "PRIVATE_EXPERIENCES_PATH", missing)
