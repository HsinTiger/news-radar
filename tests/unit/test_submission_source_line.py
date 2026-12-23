"""2026-12-23：主編用「錄音＋影片連結」投稿，文章開頭和文末把錄音的檔案編號當成來源印出來。

不貼網址的投稿（錄音、貼文字、截圖）入庫時用 manual-text:// 假網址佔位，標題是素材第一行——
可能是檔案編號，也可能是他寫給我們的話。這兩樣都不能給讀者看。
主編 12-23 同意的規則：有附影片就列影片當來源，什麼連結都沒有就不印來源那行。
"""
import inspect

import pytest

from substack_radar import compose, link_material
from substack_radar.composer import assert_reader_ready_markdown

FAKE = "manual-text://0123456789abcdef0123456789abcdef"
MARK = "[[AUDIO:00000000-aaaa-bbbb-cccc-000000000000:3:view]]"
PRIVATE = "（編的）這段請幫我寫得輕鬆一點，不要照抄我講的話"
VIDEO = {"title": "🎥 一支談存錢的影片", "url": "https://youtu.be/AAAAAAAAAAA?si=share-code",
         "quality": True, "own": True}
STUDY = {"title": "Median Net Worth by Age in America", "url": "https://www.lambdafin.com/articles/median-net-worth-by-age"}
ARTICLE = "Median net worth in America 的中位數，看的是淨值。"
COLUMN = "文章標題｜Hsin選觀點"


def _article(title, url, reports):
    """照 compose 實際的順序組出讀者看得到的兩塊。"""
    main_title, main_url = compose._main_source(title, url, reports)
    return (compose._column_header(COLUMN, source_title=main_title, source_url=main_url),
            compose._sources_block(source_title=main_title, source_url=main_url, reports=reports, article=ARTICLE))


# ── 印給讀者看的來源 ────────────────────────────────────────────────

@pytest.mark.parametrize("title", [MARK, PRIVATE, "截圖素材", "主編手記"])
def test_submission_without_any_link_prints_no_source_line(title):
    header, block = _article(title, FAKE, [STUDY])
    assert "Hsin選觀點" in header and "本篇根據" not in header
    assert "主來源" not in block and "延伸研究**（1 源）" in block      # 查到的資料照列
    for text in (header, block):
        assert "manual-text" not in text and "AUDIO" not in text and title[:12] not in text


def test_submission_without_link_or_research_has_no_source_section():
    header, block = _article(PRIVATE, FAKE, [])
    assert block == "" and "本篇根據" not in header


def test_attached_video_becomes_the_source_and_is_listed_once():
    header, block = _article(MARK, FAKE, [VIDEO, STUDY])
    link = "[一支談存錢的影片](https://youtu.be/AAAAAAAAAAA)"
    assert f"本篇根據：{link}" in header and f"**主來源**：{link}" in block
    assert block.count("AAAAAAAAAAA") == 1 and "延伸研究**（1 源）" in block and "\n1. [Median" in block
    assert "si=" not in header + block                              # 分享追蹤碼不公開
    assert "AUDIO" not in header + block


def test_second_attached_video_stays_in_the_list():
    other = {"title": "🎥 第二支", "url": "https://www.youtube.com/watch?v=abcdefghijk&si=zzz&t=30", "own": True}
    _, block = _article(MARK, FAKE, [VIDEO, other])
    assert "**主來源**：[一支談存錢" in block
    assert "1. [🎥 第二支](https://www.youtube.com/watch?v=abcdefghijk&t=30)" in block


def test_found_report_is_never_promoted_to_the_source():
    """程式自己查到的資料不是他投的東西，不能冒充「本篇根據」。"""
    header, block = _article(PRIVATE, FAKE, [STUDY, {"title": "某報告", "url": "https://x.example/a", "quality": True}])
    assert "本篇根據" not in header and "主來源" not in block


def test_normal_submission_keeps_its_own_link():
    url = "https://youtu.be/AAAAAAAAAAA?si=abc"
    header, block = _article("一支影片的標題", url, [{**VIDEO, "title": "🎥 一支影片的標題"}, STUDY])
    assert "本篇根據：[一支影片的標題](https://youtu.be/AAAAAAAAAAA)" in header
    assert block.count("AAAAAAAAAAA") == 1                          # 主來源列過就不在延伸研究再列一次
    header, _ = _article("一篇網頁", "https://a.example/post?id=3&si=keep&q=a%20b", [])
    assert "[一篇網頁](https://a.example/post?id=3&si=keep&q=a%20b)" in header   # 別的網站的參數不動
    header, _ = _article("一篇網頁", "https://a.example/post?id=3&utm_source=ig&fbclid=xyz", [])
    assert "(https://a.example/post?id=3)" in header                              # 分享追蹤碼拿掉


@pytest.mark.parametrize("bad", [FAKE, "javascript:alert(1)", "file:///etc/passwd", "", None])
def test_printers_refuse_non_web_links_even_when_called_directly(bad):
    """就算呼叫的人忘了先過 _main_source，也不會印出來。"""
    header = compose._column_header(COLUMN, source_title=PRIVATE, source_url=bad)
    block = compose._sources_block(source_title=PRIVATE, source_url=bad, reports=[STUDY], article=ARTICLE)
    assert PRIVATE[:12] not in header + block and "主來源" not in block


def test_compose_passes_only_the_chosen_source_to_readers():
    src = inspect.getsource(compose._run_inner)
    assert "_with_attached(used_reports, _attached(primary_content, raw_content))" in src
    assert 'main_title, main_url = _main_source(source.get("title"), source_url, used_reports)' in src
    assert src.count("source_title=main_title, source_url=main_url") == 2
    assert 'source_title=source.get("title")' not in src


@pytest.mark.parametrize("leak", [MARK, "（（AUDIO:x:3:view））", f"[x]({FAKE})", "[[SCREENSHOTS:abcdefgh:2]]"])
def test_last_gate_blocks_file_codes_and_fake_links(leak):
    assert_reader_ready_markdown("正常的文章")
    with pytest.raises(ValueError):
        assert_reader_ready_markdown(f"正文\n\n{leak}\n")


# ── 他附的連結有哪些 ────────────────────────────────────────────────

def test_attached_lists_videos_first_then_pages_that_could_be_read():
    body = ("看這個\nhttps://a.example/post。\n還有 https://youtu.be/AAAAAAAAAAA?si=x這支很好\n"
            "https://dead.example/x\n內文剛好提到 https://inline.example/p 而已")
    read = body + "".join(f"\n\n# 連結素材：https://{h}\n\n" + "字" * 300 for h in ("a.example/post", "inline.example/p"))
    got = link_material.attached(body, read, video_title=lambda u: "影片標題", page_title=lambda u: "網頁標題")
    assert [(r["title"], r["url"]) for r in got] == [
        ("🎥 影片標題", "https://youtu.be/AAAAAAAAAAA"), ("網頁標題", "https://a.example/post")]
    assert all(r["own"] for r in got)


def test_attached_ignores_links_he_did_not_paste():
    """素材包會把自動搜到的報告疊進素材，那些不是他附的。"""
    read = "內文\n\n# 連結素材：https://auto.example/found\n\n" + "字" * 300
    assert link_material.attached("內文", read, video_title=lambda u: "x", page_title=lambda u: "x") == []


@pytest.mark.parametrize("url", [
    "https://docs.google.com/document/d/abc/edit", "https://drive.google.com/file/d/abc/view",
    "https://www.notion.so/me/abc", "https://foo.notion.site/abc", "https://chatgpt.com/share/abc",
    "https://claude.ai/share/abc", "https://gemini.google.com/share/abc", "https://g.co/gemini/share/abc",
    "https://1drv.ms/w/abc", "https://acme.sharepoint.com/x", "https://www.dropbox.com/s/abc/x.pdf",
    "http://192.168.1.5/wiki", "http://wiki/page", "https://news.example/open?id=3&token=abc",
])
def test_private_pages_ai_chats_and_login_links_are_never_listed(url):
    read = f"{url}\n\n# 連結素材：{url}\n\n" + "字" * 300
    assert link_material.attached(url, read, video_title=lambda u: "x", page_title=lambda u: "x") == []


def test_video_without_a_readable_title_is_still_listed_plainly():
    got = link_material.attached("https://youtu.be/AAAAAAAAAAA", "", video_title=lambda u: "", page_title=lambda u: "")
    assert got == [{"title": "🎥 投稿影片", "url": "https://youtu.be/AAAAAAAAAAA", "own": True}]


def test_page_without_a_title_falls_back_to_its_site_name():
    body = "https://www.a.example/post"
    read = body + "\n\n# 連結素材：https://www.a.example/post\n\n" + "字" * 300
    got = link_material.attached(body, read, video_title=lambda u: "", page_title=lambda u: "")
    assert got == [{"title": "a.example", "url": "https://www.a.example/post", "own": True}]


def test_merge_keeps_the_bundle_title_and_adds_what_the_bundle_missed():
    bundle = [VIDEO, STUDY]
    extra = [{"title": "🎥 投稿影片", "url": "https://www.youtube.com/watch?v=AAAAAAAAAAA", "own": True},
             {"title": "網頁標題", "url": "https://a.example/post", "own": True}]
    merged = compose._with_attached(bundle, extra)
    assert [r["title"] for r in merged] == [VIDEO["title"], "網頁標題", STUDY["title"]]


# ── 入庫時的標題 ────────────────────────────────────────────────────

def _saved_title(monkeypatch, text, yt=""):
    import scripts.submit_substack as sub
    saved = {}
    monkeypatch.setattr(sub, "_save_substack_item", lambda nid, **kw: saved.update(kw) or {"status": "created"})
    monkeypatch.setattr(sub, "_youtube_title", lambda url: yt)
    sub.process_text(text, note="【我的想法】別公開這句")
    return saved["title"]


def test_recording_code_and_bare_links_are_never_the_title(monkeypatch):
    text = f"{MARK}\nhttps://youtu.be/AAAAAAAAAAA?si=x"
    assert _saved_title(monkeypatch, text, yt="影片真正的標題") == "影片真正的標題"
    assert _saved_title(monkeypatch, text) == "主編手記"               # 查不到影片標題也不退回編號或網址
    assert _saved_title(monkeypatch, MARK.replace(":view", ":material")) == "主編手記"
    assert _saved_title(monkeypatch, "[[SCREENSHOTS:abcdefgh:2]]") == "截圖素材"
    assert _saved_title(monkeypatch, f"{MARK}\n一段很有意思的素材\n第二行") == "一段很有意思的素材"
