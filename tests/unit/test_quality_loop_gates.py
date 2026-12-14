"""品質閘門的回歸測試。每一條都對應 2026-08-18 瑞昱稿實際犯過的錯。"""
from substack_radar.fact_reconcile import reconcile
from substack_radar.quality_loop import evaluate

FACTS = {"2025 營收": 1.227e11, "2025 營業利益": 1.439e10, "2022 營業利益": 1.569e10}


def test_catches_order_of_magnitude_error():
    """稿子寫「營業利益僅有 14.39 億」，正確是 143.9 億。"""
    issues = reconcile("2025 年的營業利益卻僅有 14.39 億新臺幣。", FACTS)
    assert len(issues) == 1
    assert issues[0].written == 14.39
    assert abs(issues[0].expected - 1.439e10) < 1


def test_catches_the_same_error_in_the_other_direction():
    """稽核當下我把它更正成「1,439 億」，同樣錯 10 倍。閘門要對稱地抓。"""
    issues = reconcile("營業利益 1,439 億", FACTS)
    assert len(issues) == 1


def test_correct_numbers_produce_no_issue():
    assert reconcile("營收 1,227 億，營業利益 143.9 億。", FACTS) == []


def test_unrelated_amounts_are_not_flagged():
    """對不上事實表的數字一律放過——誤報一次就會讓人把閘門關掉。"""
    assert reconcile("全球市場規模約 7 兆美元。", FACTS) == []


def test_flags_analyst_consensus_written_as_management_guidance():
    """yfinance 給的是分析師共識 EPS，不是公司財測。"""
    art = "管理層的財報指引連續四季落空，管理層誠信度打折。"
    kinds = [v.kind for v in evaluate(art, fact_values={}, has_management_guidance=False)]
    assert "證據張冠李戴" in kinds


def test_allows_guidance_wording_when_real_guidance_exists():
    art = "管理層指引下修。"
    assert evaluate(art, fact_values={}, has_management_guidance=True) == []


def test_correct_consensus_wording_passes():
    art = "實際 EPS 連續四季低於分析師共識，賣方預估與實際脫節。"
    assert evaluate(art, fact_values={}, has_management_guidance=False) == []


def test_auditor_never_shares_a_family_with_the_writer():
    """寫手鏈的鏈尾也是 Claude Opus 4.6。稽核若用同一個模型，
    「不同模型互稽」的保證就沒了——同一個模型讀自己的輸出會重現同一組盲點。"""
    from substack_radar.quality_loop import auditor_for, AUDIT_MODEL, AUDIT_FALLBACK_MODEL

    assert auditor_for("Gemini 3.7 Flash (High)") == AUDIT_MODEL
    assert auditor_for("Claude Opus 4.6 (Thinking)") == AUDIT_FALLBACK_MODEL
    # generated_by 是「antigravity_cli · 模型 X」這種字串，也要判得出家族
    assert auditor_for("antigravity_cli · 模型 Claude Opus 4.6 (Thinking)") == AUDIT_FALLBACK_MODEL


# --- 證據法則 -------------------------------------------------------------
_SRCS = [{"publisher": "moneyweekly.com.tw", "title": "瑞昱獲利攀高峰",
          "excerpt": "瑞昱在乙太網路晶片的全球市佔率超過 50%，音訊晶片在 PC 市場高達 70% 以上。"}]


def test_evidence_rejects_a_source_not_in_the_list():
    """瑞昱稿把「戴爾電腦」寫成市調機構，而戴爾根本不在取材清單裡。"""
    from substack_radar.evidence_gate import check
    issues = check("根據 戴爾電腦 等機構數據，市佔率超過 50%。", sources=_SRCS)
    assert any(i.rule.startswith("E1") for i in issues)


def test_evidence_rejects_a_number_that_is_nowhere_in_the_sources():
    from substack_radar.evidence_gate import check
    issues = check("根據 moneyweekly 數據，交換器市佔率超過 88%。", sources=_SRCS)
    assert any(i.rule.startswith("E3") for i in issues)


def test_evidence_accepts_a_number_present_in_a_source_excerpt():
    from substack_radar.evidence_gate import check
    assert check("根據 moneyweekly 數據，乙太網路晶片市佔率超過 50%。", sources=_SRCS) == []


def test_evidence_ignores_numbers_without_attribution():
    """沒有歸屬語氣的數字多半是從事實表推導的比率，不在管轄範圍。"""
    from substack_radar.evidence_gate import check
    assert check("營益率只剩 10% 左右，這是高毛利低營益率的核心。", sources=_SRCS) == []


def test_locator_points_at_source_index_and_offset():
    """owner 要的是「哪篇文章的哪一段第幾個字」。"""
    from substack_radar.evidence_gate import locate
    where = locate("50", "%", _SRCS, "")
    assert where and "來源 #1" in where and "第" in where and "字" in where


def test_locator_requires_the_unit_not_just_the_digits():
    """只比裸數字時，「50%」曾命中來源裡的「1,350 億美元」、
    「15%」命中「合理本益比可給到 15 倍」——定位成功但完全不是同一件事。"""
    from substack_radar.evidence_gate import locate
    srcs = [{"publisher": "x", "excerpt": "全球半導體設備銷售額將由 1,350 億美元成長。"}]
    assert locate("50", "%", srcs, "") is None


def test_locator_folds_fullwidth_percent():
    """來源常寫全形「超過70％」，稿子寫半形「70%」。"""
    from substack_radar.evidence_gate import locate
    srcs = [{"publisher": "moneyweekly", "excerpt": "瑞昱乙太網路晶片全球市占率超過70％。"}]
    assert locate("70", "%", srcs, "", topic="瑞昱乙太網路晶片市佔率")


def test_locator_prefers_the_topically_closest_hit():
    """同一個「10%」可能在多個來源出現，要挑跟原句最相關的那個。"""
    from substack_radar.evidence_gate import locate
    srcs = [
        {"publisher": "old", "excerpt": "BGE IC 將於 2006 年占出貨比重超過 10%。"},
        {"publisher": "new", "excerpt": "Wi-Fi 7 在 PC 與路由器的採用率分別約為 15% 與 10%。"},
    ]
    where = locate("10", "%", srcs, "", topic="Wi-Fi 7 在 PC 與路由器的滲透率")
    assert where and "來源 #2" in where


def test_named_source_matching_is_not_greedy():
    """「理財周刊引述 Dell 的統計」要認得出來源標題裡的「理財周刊」。"""
    from substack_radar.evidence_gate import check
    srcs = [{"publisher": "moneyweekly.com.tw", "title": "數位家庭起飛 瑞昱獲利攀高峰 - 理財周刊",
             "excerpt": "瑞昱乙太網路晶片全球市占率超過70％。"}]
    issues = check("根據理財周刊引述 Dell 的統計，市佔率超過 70%。", sources=srcs)
    assert issues == []


def test_foreign_currency_amounts_are_not_reconciled():
    """2026-08-18 聯發科稿：「營收規模將衝上 70 至 120 億美元、拿下全球 ASIC
    市場」被比對到聯發科台幣淨利 1,181 億（×10 差 1.6%，落在容差內）。
    事實表是公司本位幣，稿子裡的外幣金額多半在講別人的市場規模。"""
    facts = {"2022 淨利": 1.181e11, "2024 營業利益": 1.024e11}
    assert reconcile("營收規模將衝上 70 至 120 億美元。", facts) == []
    assert reconcile("上看 20 億美元，比原先預期的 10 億美元翻倍。", facts) == []


def test_only_ten_fold_slips_are_reported():
    """真正的量級災難是「十億 vs 億」。查到 100、1000 倍只會撞出巧合。"""
    facts = {"營業利益": 1.024e11}
    assert reconcile("這個市場約 10 億元。", facts) == []      # ×100，不查
    assert len(reconcile("營業利益 102.4 億元。", facts)) == 1  # ×10，要抓


def test_chinese_numerals_with_units_are_flagged():
    """2026-08-18 三篇實測，同一條管線的中文數字分佈是 0／7／81 處——
    不是規則問題，是模型每次心情不同，所以要有閘門而不是只靠 prompt。"""
    from substack_radar.quality_loop import chinese_numerals
    hits = chinese_numerals("股價站上三千八百八十五元、本益比六十四倍，營收五千九百六十億。")
    assert len(hits) == 3


def test_ordinary_chinese_numerals_are_left_alone():
    """序數與慣用語不是量，不該被抓。"""
    from substack_radar.quality_loop import chinese_numerals
    assert chinese_numerals("第一次看到這三大廠商，兩者都值得注意。") == []


def test_cagr_label_states_the_real_span():
    """4 個年度資料點（2022→2025）只跨 3 年。標籤原本寫「近 4 年 CAGR」，
    寫手照抄成「過去四年的複合年成長率」——算式對、標籤錯。"""
    from substack_radar.company_financials import _format_md
    md = _format_md({"years": [2025, 2024, 2023, 2022], "currency": "TWD",
                     "revenue_b": [595.97, 530.59, 433.45, 548.8], "rev_cagr": 2.8})
    assert "2022→2025（3 年）" in md
    assert "近 4 年" not in md


def test_stale_target_prices_are_flagged():
    """2026-08-18 聯發科稿引用 2025-11 的報導（9 個月前）裡的「大摩目標價
    1,288 元、高盛 1,400 元」，而當時股價 3,885——等於暗示外資看空 65%。
    來源活著、也切題，就是過期。"""
    from substack_radar.evidence_gate import stale_claims
    srcs = [{"publisher": "n.yam.com", "url": "https://n.yam.com/Article/20251124477055",
             "excerpt": "摩根士丹利調降聯發科目標價至1288元，高盛下修至1400元。"}]
    issues = stale_claims("摩根士丹利調降目標價至 1,288 元，高盛下修至 1,400 元。", srcs)
    assert len(issues) == 2 and all(i.rule.startswith("E4") for i in issues)


def test_fresh_sources_do_not_trigger_staleness():
    from datetime import date, timedelta
    from substack_radar.evidence_gate import stale_claims
    d = date.today() - timedelta(days=30)   # 原本寫死 2026-08-13，滿 120 天後就算過期，2026-12-14 起這個測試自己壞掉
    srcs = [{"publisher": "x", "url": f"https://x.com/{d:%Y/%m/%d}/a", "excerpt": "目標價1288元"}]
    assert stale_claims("目標價 1,288 元。", srcs) == []


def test_source_date_is_read_from_the_url():
    from datetime import date
    from substack_radar.source_dates import published_on, age_days
    assert published_on("https://n.yam.com/Article/20251124477055") == date(2025, 11, 24)
    assert age_days("https://n.yam.com/Article/20251124477055", today=date(2026, 8, 18)) == 267
    assert published_on("https://money.udn.com/money/story/5612/9675870") is None


def test_undated_source_age_is_estimated_from_content_years():
    """瑞昱稿引用的理財周刊文章沒有任何日期格式，卻是約 18 年前的報導，
    提供了被寫成現況的市佔率。「日期不明」不等於新鮮。"""
    from datetime import date
    from substack_radar.source_dates import newest_year_mentioned, estimated_age_days
    text = "2003年起…2005全年營收…2006年占出貨比重…2007年展望"
    assert newest_year_mentioned(text) == 2007
    age = estimated_age_days("https://example.com/no-date", text, date(2026, 8, 18))
    assert age and age > 6000


def test_recent_content_is_not_aged_by_the_estimator():
    from datetime import date
    from substack_radar.source_dates import estimated_age_days
    assert estimated_age_days("https://x.com/a", "2026年第二季營收", date(2026, 8, 18)) == 0


def test_thousand_separated_amounts_are_parsed_whole():
    """「第二季營收 1,521.83 億元」曾被切成「521.83 億」，然後拿去跟年營收
    比對，報出一個不存在的 10 倍誤植。"""
    from substack_radar.fact_reconcile import article_amounts
    got = [(v, u) for v, u, _, _ in article_amounts("第二季營收 1,521.83 億元")]
    assert got == [(1521.83, "億")]


def test_rounded_figures_are_not_treated_as_scale_errors():
    """市值與股價每天在動，稿子寫「超過 6 兆」對上 6.2 兆是正常寫法。
    舊版用 3% 判斷，差 3.24% 就被推去比對錯誤量級，報出「6 兆對到年營收、
    差 0.1 倍」這種荒謬結果。"""
    facts = {"2025 營收": 5.9597e11, "市值": 6.2008e12}
    assert reconcile("一邊是超過 6 兆元的龐大市值。", facts) == []
    assert len(reconcile("2025 全年營收 596 億元。", facts)) == 1


# --- AEO 閘門（2026-08-19 從兩支影片萃取後實作） -------------------------
def test_aeo_flags_pronoun_opening_after_a_subhead():
    """AI 是擷取單一片段去比較；以代名詞開頭的段落被切出來時認不出主詞，
    就不會被引用（影片 07:38-07:57）。"""
    from substack_radar.aeo_gate import check
    issues = check("# 標題\n\n## 第一節\n它的毛利率是 49%，比同業高。")
    assert any(i.rule.startswith("A2") for i in issues)


def test_aeo_accepts_an_explicit_subject():
    from substack_radar.aeo_gate import check
    art = "# 標題\n\n截至 2026 年 8 月，毛利率 49%。\n\n## 第一節\n瑞昱的研發費用佔營收 28.6%。"
    assert [i for i in check(art) if i.rule.startswith("A2")] == []


def test_aeo_requires_one_time_anchor_when_perishable_numbers_appear():
    """時間錨點只需要全篇一個。第一版逐句檢查，誤報很兇。"""
    from substack_radar.aeo_gate import check
    assert any(i.rule.startswith("A3") for i in check("# 標題\n\n本益比 26 倍，毛利率 49%。"))
    assert [i for i in check("# 標題\n\n截至 2026 年 8 月，本益比 26 倍，毛利率 49%。")
            if i.rule.startswith("A3")] == []


# --- 專欄名改後綴（2026-08-19） -------------------------------------------
def test_column_label_goes_to_the_end():
    """Substack 沒有獨立的 email 主旨欄位，主旨就是標題。前綴等於每封信開頭
    5 個字都一樣，手機收件匣只顯示前 30–40 字元，差異部分被截掉。
    owner 五篇實測：帶前綴平均開信率 13.7%，不帶 19.5%。"""
    from substack_radar.compose import apply_column_prefix
    assert apply_column_prefix("台積電還能不能買？", "company") == "台積電還能不能買？｜賺錢有道"


def test_old_prefix_titles_are_migrated_not_stacked():
    from substack_radar.compose import apply_column_prefix
    assert apply_column_prefix("賺錢有道｜台積電還能不能買？", "company") == "台積電還能不能買？｜賺錢有道"
    assert apply_column_prefix("台積電還能不能買？｜賺錢有道", "company") == "台積電還能不能買？｜賺錢有道"
    # 退役的舊專欄名也要剝掉
    assert apply_column_prefix("科技前沿｜舊稿標題", "podcast") == "舊稿標題｜吹牛免稅"


def test_split_reads_both_prefix_and_suffix_forms():
    """2026-08-19 之前的稿子是前綴，之後是後綴；封面 kicker 兩種都要認得。"""
    from substack_radar.compose import split_column_prefix
    assert split_column_prefix("台積電還能不能買？｜賺錢有道") == ("賺錢有道", "台積電還能不能買？")
    assert split_column_prefix("賺錢有道｜台積電還能不能買？") == ("賺錢有道", "台積電還能不能買？")


# --- E1 精準度（2026-08-19 BTC 稿把三輪稽核燒在假警報上之後修的） -----------
_E1_SRCS = [{"publisher": "moneyweekly.com.tw",
             "title": "數位家庭起飛 瑞昱獲利攀高峰 - 理財周刊", "excerpt": "x" * 200}]


def _e1(art):
    from substack_radar.evidence_gate import check
    return [i for i in check(art, sources=_E1_SRCS) if i.rule.startswith("E1")]


def test_e1_ignores_generic_phrases_after_gen_ju():
    """「根據傳統的週期經驗」不是具名來源。第一版把這種一般說法當成機構報上來。"""
    assert _e1("根據傳統的週期經驗，底部通常出現在減半後。") == []


def test_e1_accepts_the_pipelines_own_data_providers():
    """CoinMetrics 是事實表的提供者，只是不在延伸來源清單裡。"""
    assert _e1("根據 CoinMetrics 的數據，MVRV 為 1.23。") == []


def test_e1_latin_names_compare_whole_words_not_substrings():
    """「CoinShares」曾靠 `oin` 三個字元比對到「CoinMetrics」，
    一個捏造的分析師就被當成合法出處放行。"""
    assert len(_e1("根據 CoinShares 研究主管 James Butterfill 的說法，資金正在回流。")) == 1


def test_e1_still_catches_org_suffixed_phantoms():
    assert len(_e1("根據摩根士丹利證券的研究評估，目標價下修。")) == 1


def test_e1_still_accepts_a_real_listed_source():
    assert _e1("根據理財周刊引述 Dell 的統計，市佔率超過 70%。") == []


def test_e1_rejects_descriptive_phrases_before_zhi_chu():
    """「指出／表示」在中文裡本來就是普通動詞（「用一套演算法表示…」），
    抽象題材的文章滿篇都是。2026-08-19 那篇談模擬假說的 podcast 被報了 8 項
    E1，全部是假的：「一套嚴密的因果演算法」「雖然」「我們必須明確」…
    機構名不含虛詞，用這個分。"""
    from substack_radar.evidence_gate import _looks_like_named_entity as looks
    for phrase in ("一套嚴密的因果演算法", "雖然", "在面對主觀感知與",
                   "我們必須明確", "嚴謹的反面論證架構", "**"):
        assert not looks(phrase), phrase


def test_e1_still_recognises_real_org_names():
    from substack_radar.evidence_gate import _looks_like_named_entity as looks
    for name in ("戴爾電腦", "摩根士丹利", "理財周刊", "鉅亨網", "經濟日報",
                 "CoinShares 研究主管"):
        assert looks(name), name


def test_inline_markdown_links_to_listed_sources_are_valid_attribution():
    """稽核 agent 修 E1 的正當做法之一，就是去取材清單找到出處、用行內連結標上。
    閘門直接對原始 markdown 比對時，抓到的名字會變成
    「[Campbell 提出的理論模型](https://www.prlog.or」，於是把一個修對了的
    句子繼續報成違規——差點讓我以為稽核在捏造來源。"""
    from substack_radar.evidence_gate import check
    srcs = [{"publisher": "prlog.org", "title": "New Quantum Experiments",
             "url": "https://www.prlog.org/13031782-new-quantum-experiments.html",
             "excerpt": "x" * 200}]
    art = ("目前已有科研團隊正依據 [Campbell 提出的理論模型]"
           "(https://www.prlog.org/13031782-new-quantum-experiments.html) 進行實驗。")
    assert [i for i in check(art, sources=srcs) if i.rule.startswith("E1")] == []


def test_currency_skipping_follows_the_reporting_currency():
    """第一版寫死「美元＝外幣」，對台股沒錯，對 Coinbase（本位幣就是 USD）
    等於把整篇金額全部略過，「Q2 營收 122 億美元」這種 10 倍誤植抓不到。"""
    usd = {"2026-06-30 營收": 1.22e9}
    twd = {"2025 營業利益": 1.439e10}
    assert len(reconcile("第二季營收 122 億美元。", usd, "USD")) == 1   # 本位幣，要查
    assert reconcile("第二季營收 12.2 億美元。", usd, "USD") == []      # 正確值
    assert reconcile("市場規模 120 億美元。", twd, "TWD") == []          # 外幣，略過


def test_quarterly_series_reaches_the_fact_values():
    """事實表只有年度時，寫「剛發佈的財報」的稿子會自己編季度數字；
    2026-08-19 的 Coinbase 稿寫「Q2 營收 12.2 億」其實是對的（1.22B），
    卻因為對不上而被稽核刪掉。"""
    from substack_radar.compose import _company_fact_values
    fv = _company_fact_values({"years": [2025], "revenue_b": [7.18],
                               "quarters": ["2026-06-30", "2026-03-31"],
                               "q_revenue_b": [1.22, 1.41]})
    assert fv["2026-06-30 營收"] == 1.22e9


def test_chinese_percentage_notation_is_flagged():
    """「八成六毛利救不了這家公司」——成數前面只有一位數字，
    原本的「2 位數字以上＋單位」規則抓不到。"""
    from substack_radar.quality_loop import chinese_numerals
    assert chinese_numerals("八成六毛利，市佔兩成，毛利率三成五。") == ["八成六", "兩成", "三成五"]


def test_cheng_idioms_are_not_flagged():
    from substack_radar.quality_loop import chinese_numerals
    assert chinese_numerals("這件事一成不變，他完成了任務，成本很高。") == []


def test_reconcile_compares_magnitudes_not_signs():
    """季度序列進事實表之後，虧損公司整篇都是負數。稿子寫
    「營業利益轉負為 -0.3 億美元」是對的（Q2 = -0.03B），但正則抓不到負號，
    +3e7 對不上 -3e7，接著誤配到另一季的 +3e8，報出不存在的 10 倍誤植。
    這個閘門查的是量級，正負號不是它的事。"""
    facts = {"2026-06-30 營業利益": -0.03e9, "2025-12-31 營業利益": 0.3e9,
             "2025-12-31 淨利": -0.67e9, "2026-06-30 營收": 1.22e9}
    ok = "營業利益轉負為 -0.3 億美元，最近 3 季分別虧損 6.7 億美元，Q2 營收 12.2 億美元。"
    assert reconcile(ok, facts, "USD") == []
    assert len(reconcile("Q2 營收 122 億美元。", facts, "USD")) == 1


def test_scale_match_requires_the_same_metric():
    """「平均 USDC 餘額創下 200 億美元新高」跟「2022 營業利益 -19.5 億」
    在數學上差剛好 10 倍，但根本不是同一件事。沒有指標鄰近判斷的話，
    任何兩個差 10 倍的數字都會被配成一對。"""
    facts = {"2022 營業利益": -1.95e9, "2026-06-30 營收": 1.22e9}
    assert reconcile("平均 USDC 餘額創下 200 億美元的歷史新高。", facts, "USD") == []
    assert len(reconcile("第二季營收 122 億美元。", facts, "USD")) == 1


def test_derived_percentages_are_not_treated_as_unsourced():
    """稿子寫「訂閱與服務營收 5.55 億，佔營收 45.5%」——5.55÷12.2＝45.5%，
    算式正確，但 45.5 在事實表與來源裡都查不到。推導出來的比率是分析，不是引用。"""
    from substack_radar.evidence_gate import _is_derived_ratio
    fv = {"2026-06-30 營收": 1.22e9, "訂閱服務營收": 5.55e8}
    assert _is_derived_ratio("45.5", "%", fv)
    assert not _is_derived_ratio("88.8", "%", fv)


# --- 標題要點名主體（2026-08-20 owner 反映收件匣看不出在講哪家公司）--------
def _title_warnings(title, aliases=()):
    from substack_radar.composer import audit_substack_draft, SubstackDraft, WEEKLY_PROFILE
    draft = SubstackDraft.model_construct(
        title=title, subtitle="副標補上具體反差與數字", body_markdown="內文" * 1200,
        tags=[], seo_title="x", seo_description="y")
    return [w for w in audit_substack_draft(draft, profile=WEEKLY_PROFILE,
                                            subject_aliases=aliases) if "標題" in w]


def test_company_title_must_name_the_subject():
    """21 篇 company 稿有 10 篇標題沒點名。Substack 沒有獨立的 email 主旨欄位，
    主旨就是標題——「49% 毛利背後的獲利漏斗」在收件匣看不出在講哪家公司。"""
    assert any("沒點名主體" in w for w in _title_warnings("49% 毛利背後的獲利漏斗", ("瑞昱", "Realtek")))
    assert _title_warnings("瑞昱 49% 毛利背後的獲利漏斗", ("瑞昱", "Realtek")) == []


def test_company_titles_get_a_longer_cap_but_no_colon():
    """15 字要同時塞鉤子與公司名，寫手只會留鉤子。對標的曼報自己也是 19–25 字，
    結構是「系列名＋冒號＋角度」。"""
    assert _title_warnings("瑞昱毛利 49% 背後的獲利漏斗", ("瑞昱",)) == []          # 公司稿上限 20 字
    # 2026-10-17 信哥：冒號標題很 AI 感，公司稿也不例外
    assert any("冒號" in w for w in _title_warnings("瑞昱：49% 毛利背後的獲利漏斗", ("瑞昱",)))
    assert any("標題過長" in w for w in
               _title_warnings("瑞昱：這是一個非常非常長的標題會超過二十個字元限制", ("瑞昱",)))


def test_non_company_titles_keep_the_old_rules():
    assert _title_warnings("當用戶不再打開 Canva") == []
    assert any("冒號" in w for w in _title_warnings("情緒：可能不是一種感覺"))

import pytest


# --- agy 全掛時退到 claude CLI（信哥 2026-09-20；那天週報就是 agy 全 429 → 稽核沒跑） ---

def test_audit_falls_back_to_claude_cli_when_agy_chain_is_down(monkeypatch):
    from substack_radar import quality_loop as q

    def dead_agy(*_a, **_k):
        raise RuntimeError("agy exit=3: RESOURCE_EXHAUSTED (code 429)")
    monkeypatch.setattr(q, "_run_agy_once", dead_agy)
    monkeypatch.setattr(q, "run_claude_cli", lambda prompt, t: "CLAUDE-AUDIT")
    assert q._run_agy("prompt", "Claude Opus 4.6 (Thinking)", 30) == "CLAUDE-AUDIT"


def test_audit_raises_when_agy_and_every_fallback_are_down(monkeypatch):
    from substack_radar import quality_loop as q

    monkeypatch.setattr(q, "_run_agy_once", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("429")))
    def all_down(*_a, **_k):
        raise RuntimeError("後備模型全部不可用；最後一個錯誤：OAuth session expired")
    monkeypatch.setattr(q, "run_fallback_text", all_down)
    with pytest.raises(RuntimeError, match="OAuth session expired"):
        q._run_agy("prompt", "Claude Opus 4.6 (Thinking)", 30)


def test_fallback_order_follows_the_owner_rule(monkeypatch):
    """信哥 2026-10-08／17：② 閘道 → ③ Haiku；設 LLM_HAIKU_STANDIN=1 時 agy 全掛 Haiku 頂到第一位。"""
    from substack_radar import quality_loop as q

    tried = []
    monkeypatch.setattr(q, "_oss_chat", lambda m, p, t: tried.append(f"oss:{m}") or (_ for _ in ()).throw(RuntimeError("down")))
    monkeypatch.setattr(q, "run_claude_cli", lambda p, t: tried.append("haiku") or "ok")
    monkeypatch.setattr(q, "_AGY_DEAD_FAMILIES", set())
    assert q.run_fallback_text("p", 10) == ("ok", "Claude Haiku")
    assert tried == ["oss:audit", "haiku"]
    tried.clear()
    monkeypatch.setattr(q, "_AGY_DEAD_FAMILIES", {"claude", "gemini"})
    monkeypatch.delenv("LLM_HAIKU_STANDIN", raising=False)
    q.run_fallback_text("p", 10)
    assert tried == ["oss:audit", "haiku"]   # 預設：agy 全掛也是閘道先頂
    tried.clear()
    monkeypatch.setenv("LLM_HAIKU_STANDIN", "1")
    assert q.run_fallback_text("p", 10)[1] == "Claude Haiku"
    assert tried == ["haiku"]                       # 開關打開：Haiku 暫代第一順位


def test_claude_fallback_is_haiku_not_paid_opus(monkeypatch):
    import subprocess
    from substack_radar import quality_loop as q

    seen = {}
    class Done:
        stdout = '{"is_error": false, "result": "ok"}'
    def fake_run(args, **kwargs):
        seen["args"], seen["input"] = args, kwargs.get("input")
        return Done()
    monkeypatch.setattr(q.shutil, "which", lambda _x: "/Users/hsin/.local/bin/claude")
    monkeypatch.setattr(subprocess, "run", fake_run)
    monkeypatch.delenv("CLAUDE_MODEL", raising=False)
    monkeypatch.setenv("CLAUDE_EFFORT", "")
    assert q.run_claude_cli("工單內容", 30) == "ok"
    args = seen["args"]
    assert args[args.index("--model") + 1] == "haiku"
    assert "--effort" not in args
    assert seen["input"] == "工單內容"              # 提示走 stdin，不放在參數裡


def test_claude_cli_error_is_not_silently_treated_as_pass(monkeypatch):
    import subprocess
    from substack_radar import quality_loop as q

    class Failed:
        stdout = '{"is_error": true, "result": "Failed to authenticate: OAuth session expired"}'
    monkeypatch.setattr(q.shutil, "which", lambda _x: "/x/claude")
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: Failed())
    with pytest.raises(RuntimeError, match="OAuth"):
        q.run_claude_cli("p", 30)
