import plistlib
from pathlib import Path

from substack_radar import compose, composer, promise_cover
from src import llm_brain, notify


REPO = Path(__file__).resolve().parents[2]


def test_editorial_profile_routes_daily_weekly_and_deep_bundles() -> None:
    assert composer.resolve_editorial_profile("morning").name == "daily"
    assert composer.resolve_editorial_profile("evening").name == "daily"
    assert composer.resolve_editorial_profile("podcast").name == "weekly"
    assert composer.resolve_editorial_profile("company").name == "weekly"
    assert composer.resolve_editorial_profile("morning", has_deep_bundle=True).name == "weekly"
    assert composer.resolve_editorial_profile("company", override="daily").name == "daily"


def test_daily_prompt_is_compact_human_and_writing_only() -> None:
    profile = composer.resolve_editorial_profile("morning")
    system = composer._build_system_instruction(profile)
    prompt = composer._build_user_prompt(
        raw_title="測試來源",
        raw_content="一份含日期、人物與數字的測試素材。",
        mode="morning",
        topic_category="ai_application",
        editorial_note="",
        profile=profile,
    )
    combined = system + prompt

    assert "先說人話" in combined
    assert "先建立共同背景" in combined
    assert "像人，不演人" in combined
    assert "虛構第一手經驗" in combined
    assert "證據" in combined and "推論" in combined and "未知" in combined
    assert "1800–2800" in combined
    assert "具體回信問題" in combined
    assert "🖼 視覺位置" not in combined
    assert "Path B" not in combined
    assert "Path C" not in combined
    assert "chart_prompt" not in combined
    assert "Manny" not in combined and "曼報" not in combined
    assert "Aporia" not in combined
    output_example = prompt.split("=== 輸出格式", 1)[1]
    assert "//" not in output_example
    assert "cover_character" not in output_example
    assert "cover_image_prompt" not in output_example
    assert set(composer.SubstackDraft.model_json_schema()["properties"]) == {
        "title",
        "subtitle",
        # 2026-08-12：Substack 草稿本來就有 search_engine_title/description 兩欄，
        # 我們一直留空，等於把 15 字的鉤子標題交給搜尋引擎當線索。
        "seo_title",
        "seo_description",
        # 2026-08-16：tag 是站內導覽與 SEO/AEO 的入口，由模型產生、由
        # normalise_tags() 併回既有詞彙，避免 263 個 tag 繼續分裂。
        "tags",
        "body_markdown",
        # 2026-09-20：FB 版跟 Substack 同一次輸出（fb_follow.post_with_draft），零額外寫手呼叫
        "fb_hook",
        "fb_point",
        "fb_figure",
        "fb_post",
    }


def test_antigravity_schema_prompt_has_only_current_writer_fields() -> None:
    compact, required = llm_brain._compact_schema_for_prompt(composer.SubstackDraft)
    combined = compact + "\n" + ", ".join(required)

    assert required == (
        "title",
        "subtitle",
        "seo_title",
        "seo_description",
        "tags",
        # 2026-09-20：FB 粉專版跟 Substack 同一次寫（fb_follow.compose_brief）。
        "fb_hook",
        "fb_point",
        "fb_figure",
        "fb_post",
        "body_markdown",
    )
    assert "cover_character" not in compact
    assert "cover_image_prompt" not in compact
    assert "generated_by" not in combined
    assert "hook_type" not in combined
    assert "metaphor_domain_used" not in combined
    assert "open_ending_form" not in combined
    assert "reading_time_minutes" not in combined


def test_weekly_prompt_requires_synthesis_countercase_and_watch_signal() -> None:
    profile = composer.resolve_editorial_profile("company")
    system = composer._build_system_instruction(profile)
    prompt = composer._build_user_prompt(
        raw_title="Example Corp",
        raw_content="財報事實與管理層說法。",
        mode="company",
        topic_category="us_stocks",
        editorial_note="",
        profile=profile,
    )
    combined = system + prompt

    assert "3000–4000" in combined   # 2026-11-21 週末旗艦：一篇 3000–4000、上下篇合計 6000–8000
    assert "最強反方" in combined
    assert "後續訊號" in combined
    assert "財報事實" in combined
    assert "資料未揭露" in combined


def test_podcast_prompt_uses_the_dialogue_as_a_launchpad_not_a_summary() -> None:
    profile = composer.resolve_editorial_profile("podcast")
    prompt = composer._build_user_prompt(
        raw_title="A long interview",
        raw_content="主持人追問，來賓回答。",
        mode="podcast",
        topic_category="ai_model",
        editorial_note="",
        profile=profile,
    )

    assert "Podcast 是起點，不是文章主題" in prompt
    assert "延伸問題" in prompt
    assert "來賓的主張" in prompt and "作者的推論" in prompt
    assert "不要摘要整集" in prompt


def test_profile_specific_audit_and_obsolete_marker_warning() -> None:
    daily = composer.resolve_editorial_profile("morning")
    body = "具體段落。" * 80 + "\n\n> 🖼 視覺位置 · 舊標記\n\n你會先觀察哪一個訊號？"
    draft = composer.SubstackDraft(
        title="這件事值得重看",
        subtitle="一個具體反差，讓舊答案開始失效",
        body_markdown=body,
    )
    warnings = composer.audit_substack_draft(draft, profile=daily)

    assert any("字數低於下限" in warning for warning in warnings)
    assert any("舊內文視覺標記" in warning for warning in warnings)


def test_reader_ready_article_removes_every_production_instruction(tmp_path) -> None:
    draft = composer.SubstackDraft(
        title="把製程留在後台",
        subtitle="讀者只需要文章，不需要知道文章怎麼生產",
        body_markdown=(
            "🧠 產文路線：legacy · 模型 old（發布前刪此行）\n\n"
            "第一段是讀者需要的內容。\n\n"
            "🖼 視覺位置 · 舊內文插圖\n\n"
            "場景描述：這是製程資料。\n\n"
            "🔍 Path B · Google 搜：不該出現在文章裡\n\n"
            "🎨 Path C · 生圖 prompt：internal image instruction\n\n"
            "第二段仍然是讀者需要的內容。"
        ),
    )
    draft.generated_by = "Codex CLI · 模型 gpt-latest"

    article = compose.write_article_substack_md(
        tmp_path,
        draft,
        sources_block=(
            "> 📚 **本文取材**（公開來源、可點擊查證）\n"
            "> 主來源 — [測試訪談](https://example.com/interview)\n\n"
        ),
    )
    compose.append_footer_block(article_md_path=article)
    text = article.read_text(encoding="utf-8")

    assert "第一段是讀者需要的內容" in text
    assert "第二段仍然是讀者需要的內容" in text
    # 2026-11-07：產文路線只寫在通知信，不進文章（手動發布會原封不動帶出去）
    assert "產文路線" not in text and "gpt-latest" not in text
    assert "發布前刪此行" not in text
    assert "本文取材" in text and "https://example.com/interview" in text
    assert text.index("第二段仍然是讀者需要的內容") < text.index("本文取材")
    # 2026-08-16：footer 收尾從「覺得我哪個判斷站不住，直接回信」改成留言邀請——
    # owner 覺得原句太銳利，像在下戰帖。
    # 2026-12-14：拿掉頁尾制式的留言邀請——每篇結尾已經自己問讀者一個具體問題
    assert "有想法？留言區聊聊" not in text
    for forbidden in (
        "視覺位置",
        "Path B",
        "Path C",
        "生圖 prompt",
        "封面圖 Prompt",
        "substack-editor",
        "發布前刪",
    ):
        assert forbidden not in text


def test_windows_writer_backend_is_codex_then_claude(monkeypatch) -> None:
    monkeypatch.setattr(composer, "SUBSTACK_BACKEND", "codex_cli,claude_cli")

    assert composer._resolve_backends() == ("codex_cli", "claude_cli")


def test_single_claude_override_never_reintroduces_gemini(monkeypatch) -> None:
    monkeypatch.setattr(composer, "SUBSTACK_BACKEND", "claude_cli")

    assert composer._resolve_backends() == ("claude_cli",)


def test_reader_artifacts_keep_character_cover_without_cover_prompt(
    monkeypatch, tmp_path
) -> None:
    captured = {}

    def fake_character_cover(**kwargs):
        captured.update(kwargs)
        cover = kwargs["output_dir"] / "cover.png"
        cover.write_bytes(b"\x89PNG\r\n")
        return cover

    monkeypatch.setattr(
        "substack_radar.character_cover.render_character_cover",
        fake_character_cover,
    )

    cover = compose.render_substack_cover(
        title="對談留下的真正問題",
        subtitle="從一場訪談延伸出可獨立成立的判斷",
        topic_category="ai_model",
        output_dir=tmp_path,
        mode="podcast",
    )

    assert cover == tmp_path / "cover.png"
    assert cover.is_file()
    assert captured["mode"] == "podcast"
    assert captured["character"] is None  # mode selects 達達; writer does not prompt it


def test_editorial_schedule_is_one_noon_batch_plus_one_combined_weekly_job() -> None:
    installer = (REPO / "scripts" / "install_substack_daily_agents.sh").read_text(
        encoding="utf-8"
    )
    worker = (REPO / "scripts" / "substack_editorial_worker.sh").read_text(
        encoding="utf-8"
    )
    fast_worker = (REPO / "scripts" / "drain_substack_fast.sh").read_text(
        encoding="utf-8"
    )
    legacy_setup = (REPO / "substack_radar" / "setup_launchd.sh").read_text(
        encoding="utf-8"
    )

    noon = plistlib.loads(
        (REPO / "scripts" / "com.hsin.news-radar.substack-podcast-noon.plist").read_bytes()
    )
    company = plistlib.loads(
        (REPO / "scripts" / "com.hsin.news-radar.company-compose.plist").read_bytes()
    )

    # 2026-10-15 起（信哥）：寫稿改到早上，07:30 由 daily-publish 發一篇並寄信。
    #   平日 06:00 Podcast 第一篇（含抓素材）＋06:30 第二篇；週末 06:00 公司分析＋06:30 Podcast。
    #   標籤沿用 substack-podcast-noon（儀表板與同步程式靠它），內容已是早上第一篇。
    # 2026-10-18 起一天只寫一篇（信哥）：一三五 吹牛免稅、二四 智取未來，06:00 寫、10:00 重試；
    # 六日 賺錢有道 06:00、13:00 重試。不再寫第二篇備案稿。
    weekend = (6, 0)
    assert noon["StartCalendarInterval"] == (
        [{"Weekday": d, "Hour": 4, "Minute": 0} for d in (1, 3, 5)]      # 2026-10-19：04:00 寫一次，不重寫
    )
    assert noon["ProgramArguments"][-1] == "podcast-first"
    assert not (REPO / "scripts" / "com.hsin.news-radar.substack-podcast-second.plist").exists() or \
        "substack-podcast-second" not in installer.split("LEGACY_AGENTS")[0]
    ai = plistlib.loads((REPO / "scripts" / "com.hsin.news-radar.substack-ai.plist").read_bytes())
    assert ai["StartCalendarInterval"] == (
        [{"Weekday": d, "Hour": 4, "Minute": 0} for d in (2, 4)]
    )
    assert ai["ProgramArguments"][-1] == "ai-first"
    assert company["StartCalendarInterval"] == (
        [{"Weekday": d, "Hour": 4, "Minute": 0} for d in weekend]
    )
    assert company["ProgramArguments"][-1] == "weekly"
    publish = plistlib.loads(
        (REPO / "scripts" / "com.hsin.news-radar.daily-publish.plist").read_bytes()
    )
    # 07:30 正式發；09:30、14:30 補發（2026-10-17：寫稿拖到 08:25，07:30 那輪等不到就整天沒發）
    # 10/19 起四週做發文時間實驗：雙數週改 17:00 發、18:30 補發（組別由 daily_publish.send_arm 決定）
    # 2026-10-19：寫稿提前到 04:00 後 09:30 用不到，拿掉（07:30 本來就會等到 08:15）
    # 傍晚組 18:30 也拿掉：兩組寫稿時間相同，17:00 時第二輪早已寫完
    # 一天一個寄出時段：早上週 07:30、傍晚週 17:00，沒有補發（信哥 2026-10-19）
    assert publish["StartCalendarInterval"] == [{"Hour": 7, "Minute": 30}, {"Hour": 17, "Minute": 0}]
    assert "substack_radar.daily_publish" in publish["ProgramArguments"][-1]
    for plist in (noon, ai, company, publish):
        assert "HOME_DIR/.local/bin" in plist["EnvironmentVariables"]["PATH"]  # claude／agy 在這裡
    assert not (REPO / "scripts" / "com.hsin.news-radar.substack-daily.plist").exists()
    assert not (REPO / "scripts" / "com.hsin.news-radar.substack-podcast-noon-1.plist").exists()
    assert not (REPO / "scripts" / "com.hsin.news-radar.substack-podcast-noon-2.plist").exists()
    assert not (REPO / "scripts" / "com.hsin.news-radar.company-pick.plist").exists()

    active_agents = installer.split("AGENTS=(", 1)[1].split(")", 1)[0]
    legacy_agents = installer.split("LEGACY_AGENTS=(", 1)[1].split(")", 1)[0]
    assert "substack-podcast-noon" in active_agents
    assert "substack-podcast-second" not in active_agents and "substack-ai" in active_agents   # 2026-10-18 一天一篇
    assert "company-compose" in active_agents
    assert "daily-publish" in active_agents
    assert "company-pick" not in active_agents
    assert "substack-podcast-noon-1" in legacy_agents
    assert "substack-podcast-noon-2" in legacy_agents
    assert "company-pick" in legacy_agents
    assert "compose.py podcast" not in installer
    assert "compose.py evening" not in installer
    for legacy_label in (
        "com.hsin.news-radar.substack-morning",
        "com.hsin.news-radar.substack-podcast1",
        "com.hsin.news-radar.substack-podcast2",
        "com.hsin.news-radar.substack-podcast3",
        "com.hsin.news-radar.substack-evening",
        "com.newsradar.substack_morning",
        "com.newsradar.substack_evening",
        "com.newsradar.substack_podcast",
        "com.newsradar.substack_podcast2",
        "com.newsradar.substack_podcast3",
        "com.newsradar.company_pick",
        "com.newsradar.substack_company",
    ):
        assert legacy_label in installer
    assert "state_store.py lock" in worker
    assert "state_store.py pull" in worker
    assert "state_store.py push" in worker
    assert "--require-substack-draft" in worker
    assert "podcast-batch" in worker
    # podcast-batch（相容保留）兩次＋早上 podcast-first、podcast-second 各一次
    assert worker.count("substack_radar/compose.py podcast") == 5   # 2026-10-18 多了 ai-first（podcast --column ai）
    assert "podcast-first" in worker and "podcast-second" in worker
    assert "substack_radar/compose.py podcast --harvest --editorial-profile weekly" in worker
    assert "substack_radar/compose.py podcast --editorial-profile weekly" in worker
    assert "COMPOSE_ARGS=(morning" not in worker
    pick_index = worker.index("scripts/pick_company_candidate.py")
    company_index = worker.index("substack_radar/compose.py company")
    assert pick_index < company_index
    assert "install_substack_daily_agents.sh" in legacy_setup
    assert "compose.py podcast" not in legacy_setup
    assert "compose.py evening" not in legacy_setup
    assert "git fetch --quiet origin main" in fast_worker
    assert "git merge --ff-only origin/main" in fast_worker
    assert fast_worker.index("git fetch --quiet origin main") < fast_worker.index(
        "scripts/drain_substack.py"
    )


def test_public_cadence_copy_matches_the_reader_facing_promise() -> None:
    """對外承諾：每天早上發一篇（2026-10-15 起平日 Podcast 精選、週末公司拆解）。
    每天產好幾篇草稿是我們自己的排程（緩衝），不是給讀者看的數字——2026-08-17 owner
    明確區分了這兩件事。"""
    # 2026-10-17 信哥：頁尾要帶「替讀者過濾出有意義資訊」的意涵；平日 Podcast、週末兩天各一篇公司拆解。
    # 2026-12-14 主編：發文表改成週一吹牛免稅、週四智取未來，頁尾照實寫
    expected = "替你濾掉雜訊 · 每週一、四各一封"

    assert expected in compose.build_footer_block()
    assert promise_cover.SLOGAN == expected


def test_success_notification_uses_editorial_profile_not_obsolete_metadata() -> None:
    html, plain = notify._success_body(
        mode="morning",
        title="測試標題",
        subtitle="這是一個足夠長的測試副標",
        url=None,
        body_md="測試內文",
        metadata={
            "chinese_chars": 1800,
            "word_floor": 1400,
            "word_cap": 2200,
            "editorial_profile": "daily",
        },
        warnings=[],
        onedrive_path=None,
    )
    combined = html + plain

    assert "Profile" in combined and "daily" in combined
    assert "Metaphor" not in combined
    assert "Hook type" not in combined
    assert "Open ending" not in combined


def test_legacy_runtime_prompt_fragments_are_removed() -> None:
    # manny_skills/ 自 2026-08-10 起刻意載入（分析與文風框架），不再列為遺留物；
    # 提示詞裡不得出現對標來源名稱，由 test_daily_prompt_is_compact_human_and_writing_only 守著。
    for relative in (
        "substack_radar/config/substack_soul.md",
        "substack_radar/config/substack_voice_anchor.md",
        "substack_radar/config/company_analysis_soul.md",
        "scripts/launchd/com.newsradar.substack_company.plist",
    ):
        assert not (REPO / relative).exists(), relative


def test_sources_block_drops_results_unrelated_to_article():
    """2026-11-06 哈比人那篇：延伸研究 9 條全無關，含 cloudfront 上的色情站。只列跟文章有關的。"""
    from substack_radar.compose import _sources_block

    article = "Gregory Forth 在弗洛勒斯島訪談島民，談 Homo floresiensis 與 Liang Bua 洞穴的化石定年。"
    reports = [
        {"title": "Homo floresiensis - Wikipedia", "url": "https://en.wikipedia.org/wiki/Homo_floresiensis"},
        {"title": "日本顶级Ins网红 输球后", "url": "https://d30jiv114od60v.cloudfront.net/archives/224706.html"},
        {"title": "搬家的車有哪些?3個方向教您怎麼搬最省錢", "url": "https://www.ifu-move.com/article/x"},
        {"title": "16 Of The Funniest Reddit Comments", "url": "https://www.buzzfeed.com/a/funny-reddit-comments"},
        {"title": "Homo luzonensis | BFOmetr", "url": "https://bfometr.ru/blog/homo-luzonensis"},
    ]
    out = _sources_block(source_title="JRE", source_url="https://youtube.com/watch?v=1", reports=reports,
                         article=article)
    assert "wikipedia.org/wiki/Homo_floresiensis" in out
    for bad in ("cloudfront", "ifu-move", "buzzfeed", "bfometr"):
        assert bad not in out
