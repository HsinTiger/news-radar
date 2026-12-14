"""主編投稿的素材門檻（2026-12-14：直接貼的 1,097 字被當成「沒抓到內容」擋掉）。"""
from substack_radar.compose import submission_material_gate as gate

TEXT_1097 = "字" * 1097


def test_pasted_text_is_material_itself():
    assert gate(TEXT_1097, "", source_url="manual-text://7704e56915791faa2ee32a0630e7e317") is None


def test_pasted_text_too_short_gets_a_relevant_reason():
    msg = gate("字" * 100, "", source_url="manual-text://abc")
    assert msg and "貼的文字太短" in msg and "字幕" not in msg


def test_links_still_need_real_content():
    msg = gate(TEXT_1097, "", source_url="https://www.youtube.com/watch?v=x")
    assert msg and "沒抓到內容" in msg


def test_screenshots_and_own_view_lower_the_bar():
    assert gate("字" * 300, "", source_url="https://x", shot_chars=300) is None
    assert gate("字" * 10, "我" * 200, source_url="https://x") is None
