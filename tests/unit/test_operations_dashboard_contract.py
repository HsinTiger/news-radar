import re
from pathlib import Path

from scripts.sync_social_ops import build_editorial_contract


REPO = Path(__file__).resolve().parents[2]


def test_legacy_substack_submit_route_is_same_origin_compatibility_entry() -> None:
    html = (REPO / "substack-submit" / "index.html").read_text(encoding="utf-8")
    assert "../dashboard/?view=submit" in html
    assert "localStorage" not in html
    assert "sessionStorage" not in html
    assert "removeItem" not in html


def test_unified_dashboard_exposes_owner_workflow_views() -> None:
    html = (REPO / "dashboard" / "index.html").read_text(encoding="utf-8")
    app = (REPO / "dashboard" / "app.js").read_text(encoding="utf-8")
    assert 'type="module"' in html
    for view in ("overview", "substack", "meta", "health", "submit"):
        assert f'data-view="{view}"' in html
    assert "ops-core.mjs" in app
    assert "clearToken()" not in app
    assert "response.status === 401" in app


def test_dashboard_versions_runtime_modules_to_avoid_stale_publish_capabilities() -> None:
    html = (REPO / "dashboard" / "index.html").read_text(encoding="utf-8")
    app = (REPO / "dashboard" / "app.js").read_text(encoding="utf-8")

    script_version = re.search(r'src="app\.js\?v=([^"]+)"', html)
    core_version = re.search(r'from "\./ops-core\.mjs\?v=([^"]+)"', app)

    assert script_version, "dashboard entry script must be cache-versioned"
    assert core_version, "dashboard core module must be cache-versioned"
    assert script_version.group(1) == core_version.group(1)


def test_public_runtime_refreshes_submission_capabilities() -> None:
    app = (REPO / "dashboard" / "app.js").read_text(encoding="utf-8")
    load_public = app.split("async function loadPublicData()", 1)[1].split(
        "async function loadPrivateData", 1
    )[0]

    assert "updateSubmissionUi();" in load_public
    assert "renderSubmissionMode" not in app


def test_dashboard_offers_one_stop_submission() -> None:
    """2026-12-14 主編：投稿頁改成多媒體一站式投稿，目的地可多選（Note／文章草稿／文章直發／FB）。"""
    html = (REPO / "dashboard" / "index.html").read_text(encoding="utf-8")
    app = (REPO / "dashboard" / "app.js").read_text(encoding="utf-8")

    assert 'id="editorial-plan"' in html
    assert "最近 7 天的 Podcast" in html
    assert "怎麼賺錢、優勢能否維持、財務是否支持" in html
    assert "一站式投稿" in html
    for value in ("note", "draft", "publish", "fb"):
        assert f'name="destination" value="{value}"' in html
    assert "你看過全文按「貼」才貼" in html
    assert "寄信給訂閱者" in html
    for element in ('id="source-text"', 'id="source-images"', 'id="source-audio"', 'id="record-button"',
                    'name="audio-role"', 'id="submission-view"', 'id="submission-note"', 'accept="audio/*"'):
        assert element in html
    for retired in ('name="target"', 'name="source"', 'name="substack-mode"', 'name="meta-mode"', 'name="platform"'):
        assert retired not in html
    assert "MediaRecorder" in app
    assert "/note-decision" in app and "/audio" in app
    for helper in ("buildOneStopPayload", "splitBase64", "noteView", "fbView", "destinationSummary", "validateOneStop"):
        assert helper in app
    assert "window.confirm" in app          # 直發會寄信給訂閱者，送出前要再確認一次
    assert "公開 URL 與 post ID" in app


def test_worker_contract_carries_substack_metadata_and_editorial_contract() -> None:
    worker = (REPO / "cloudflare-worker" / "worker.js").read_text(encoding="utf-8")
    migration = (
        REPO / "cloudflare-worker" / "migrations" / "0009_substack_operations.sql"
    ).read_text(encoding="utf-8")
    assert "CREATE TABLE IF NOT EXISTS substack_drafts" in migration
    assert 'substack_drafts: listField(body, "substack_drafts")' in worker
    assert "recent_substack_drafts" in worker
    assert "editorial_contract" in worker
    assert "body_markdown" not in migration
    assert "content" not in migration


def test_dashboard_editorial_contract_reports_the_two_stage_writer() -> None:
    contract = build_editorial_contract(REPO)

    assert contract["schema_version"] == 3
    assert contract["podcast"]["target_chars"] == [4200, 6500]
    assert contract["company"]["target_chars"] == [3800, 6000]
    assert contract["podcast"]["research_sources"] == [5, 10]
    assert "主來源消化" in contract["writer"]["source_strategy"]
    assert "資訊價值閘門" in contract["writer"]["source_strategy"]
    assert "主張—證據圖" in contract["writer"]["source_strategy"]
    assert "Firecrawl" in contract["writer"]["method_sources"]
    assert "OpenSquilla" in contract["writer"]["method_sources"]
    assert "MoAI" in contract["writer"]["method_sources"]
    assert "就地解釋" in contract["writer"]["cognitive_load"]   # 2026-11-16 主編：不要名詞方塊


def test_dashboard_submission_query_does_not_scan_audit_events_per_row() -> None:
    """2026-10-08：每列一個 audit_events 子查詢（無索引＝每列全表掃描）＋每 60 秒輪詢，
    一晚吃光 D1 免費版每天 500 萬筆讀取，整個投稿系統停擺到 UTC 午夜。"""
    worker = (REPO / "cloudflare-worker" / "worker.js").read_text(encoding="utf-8")
    query = worker.split("FROM submissions s ORDER BY s.created_at DESC LIMIT 25", 1)[0].rsplit("env.DB.prepare(", 1)[1]
    assert "audit_events" not in query
    assert "idempotency_key" in query  # 重產來源編在自己那一列，零額外讀取


def test_dashboard_polls_only_when_visible_and_not_every_minute() -> None:
    app = (REPO / "dashboard" / "app.js").read_text(encoding="utf-8")
    poll = app.split("function startPolling()", 1)[1].split("\n}\n", 1)[0]
    assert "document.hidden" in poll
    assert re.search(r"POLL_MS = (\d+)", app) and int(re.search(r"POLL_MS = (\d+)", app).group(1)) >= 120000


def test_dashboard_reads_stay_small_after_d1_daily_limit_incident() -> None:
    """2026-12-14：儀表板每開一次就整張掃 knowledge_items（約 31 萬筆，頁面沒用到）和
    data_health_snapshots（約 12 萬筆），一天開十來次就把整個帳號的 D1 免費讀取額度用光，
    投稿系統和套利王一起停到 UTC 午夜。"""
    worker = (REPO / "cloudflare-worker" / "worker.js").read_text(encoding="utf-8")
    body = worker.split("async function dashboard(env, cors) {", 1)[1].split("\n}\n", 1)[0]
    assert "FROM knowledge_items" not in body
    health = body.split("FROM data_health_snapshots", 1)[1].split("WHERE rn=1", 1)[0]
    assert "captured_at >= ?" in health and "platform IN (" in health
    catch = worker.split('console.error("unhandled", error);', 1)[1].split("internal_error", 1)[0]
    assert "exceeded D1's free tier daily" in catch and "db_daily_limit" in catch and "503" in catch


def test_dashboard_says_outage_not_reauth_and_stops_polling_when_idle() -> None:
    app = (REPO / "dashboard" / "app.js").read_text(encoding="utf-8")
    poll = app.split("function startPolling()", 1)[1].split("\n}\n", 1)[0]
    assert "IDLE_STOP_MS" in poll
    assert "不是 token 的問題" in app and "後台暫停中" in app
