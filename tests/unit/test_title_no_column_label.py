"""2026-12-01：Substack 上的標題不帶「｜專欄名」，專欄靠分區；本機 metadata 仍保留專欄名。"""
from pathlib import Path

from substack_radar import compose

ROOT = Path(__file__).resolve().parents[2]


def test_display_title_strips_column_label():
    assert compose.substack_display_title("測試全綠燈就上線｜智取未來") == "測試全綠燈就上線"
    assert compose.substack_display_title("吹牛免稅｜舊式前綴") == "舊式前綴"
    assert compose.substack_display_title("沒有專欄名的標題") == "沒有專欄名的標題"


def test_substack_post_uses_display_title_but_section_uses_labeled_title():
    src = (ROOT / "substack_radar" / "compose.py").read_text(encoding="utf-8")
    assert "title=substack_display_title(title)," in src
    assert "substack_section_id_for(title)" in src          # 分區仍靠帶專欄名的內部標題


def test_labeled_internal_title_still_routes_to_section(monkeypatch):
    monkeypatch.setenv("SUBSTACK_SECTION_IDS", '{"智取未來": 42}')
    labeled = compose.apply_column_prefix("測試全綠燈就上線", "ai")
    assert labeled.endswith("｜智取未來")
    assert compose.substack_section_id_for(labeled) == 42


def test_stats_report_reads_column_from_local_metadata():
    src = (ROOT / "scripts" / "substack_stats_report.py").read_text(encoding="utf-8")
    assert 'column_of(src.get("_title") or s["title"])' in src
