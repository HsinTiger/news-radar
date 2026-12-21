"""抓大放小（2026-12-19 主編選「路線圖＋粗體」）：讀者先掃骨架，想深入再讀那一節（像 BFS）。

- 每一節都要有一句粗體：沒有的那節，從原文挑一句一字不改加粗（標題台挑句子，程式只負責包 ** **）。
- 開場故事後、第一個小標前，放「這篇怎麼想的」箭頭路線圖：一行對應一個小標，連起來看得出想法怎麼走。
- 路線圖任何一行不合格就整張不放；寧可沒有，也不放錯的。
"""
from substack_radar import reading_layer as rl

S2 = "僱主那一份保費，很多時候早就算進了起薪。"
S3 = "吃虧的是沒有家底的受薪族。"

BODY = (
    "上個月薪資單寄來，我盯著勞保那一欄看了很久。\n\n"
    "節目說這是一場世代騙局，我一開始也點頭。\n\n"
    "## 補了 5,170 億，破產為什麼只延後 3 年？\n\n"
    "政府七年累計撥補 5,170 億元。破產年限只延到 2031 年。\n\n"
    "**撥補最後還是全國稅收埋單。**\n\n"
    "## 寫著僱主負擔的保費，最後是誰吞下去？\n\n"
    f"{S2}所以年輕人付的比帳面多。\n\n"
    "## 帳本遲早會平，只是代價不會平均分配\n\n"
    f"我目前傾向這樣看，{S3}這一點我還想再看看稅制。\n"
)

ROUTE = ["節目說這是一場世代騙局", "補了 5,170 億卻只延後 3 年", "現在傾向吃虧的是沒有家底的受薪族"]


def test_sections_follow_subheads_and_skip_the_opening():
    secs = rl.sections(BODY)
    assert [h for h, _ in secs] == ["補了 5,170 億，破產為什麼只延後 3 年？",
                                     "寫著僱主負擔的保費，最後是誰吞下去？",
                                     "帳本遲早會平，只是代價不會平均分配"]
    assert "撥補最後還是全國稅收埋單" in secs[0][1] and "##" not in secs[0][1]
    assert all("薪資單" not in text for _, text in secs)          # 開場不算一節
    assert rl.sections("沒有小標的短文。\n") == []
    assert len(rl.sections("開場。\n\n## 一\n\n甲。\n\n### 二\n\n乙。\n")) == 2   # ### 也算一節


def test_bold_gaps_lists_sections_without_a_real_bold_sentence():
    assert rl.bold_gaps(BODY) == [2, 3]
    short = "開場。\n\n## 一\n\n**AI** 很重要，這句不算粗體句。\n\n## 二\n\n**這一句夠長，算是粗體句。**\n"
    assert rl.bold_gaps(short) == [1]                              # 少於 6 個字的粗體不算


def test_apply_bold_wraps_the_exact_sentence_and_nothing_else():
    new, n = rl.apply_bold(BODY, {"2": S2, 3: S3})
    assert n == 2
    assert f"**{S2}**" in new and f"**{S3}**" in new
    assert new.replace("**", "") == BODY.replace("**", "")        # 只多了粗體記號，一個字都沒改
    assert new.count("**") == BODY.count("**") + 4
    assert rl.bold_gaps(new) == []


def test_apply_bold_skips_picks_it_cannot_trust():
    # 第 1 節本來就有粗體：不動
    assert rl.apply_bold(BODY, {"1": "政府七年累計撥補 5,170 億元。"}) == (BODY, 0)
    # 原文沒有這句（模型改寫過）：不動
    assert rl.apply_bold(BODY, {"2": "僱主那份保費其實早就算進起薪。"}) == (BODY, 0)
    # 太短、帶連結：不動
    assert rl.apply_bold(BODY, {"2": "所以年輕人"}) == (BODY, 0)
    linked = BODY.replace(S2, "[報導](https://example.com)說僱主那份早就算進起薪了。")
    assert rl.apply_bold(linked, {"2": "[報導](https://example.com)說僱主那份早就算進起薪了。"}) == (linked, 0)
    # 不是 dict：不動
    assert rl.apply_bold(BODY, ["x"]) == (BODY, 0)
    assert rl.apply_bold(BODY, None) == (BODY, 0)
    # 模型自己包了 ** **：拿掉再比對
    new, n = rl.apply_bold(BODY, {"2": f"**{S2}**"})
    assert n == 1 and f"**{S2}**" in new and f"****" not in new


def test_clean_route_tidies_each_line():
    raw = ["節目說這是一場世代騙局", "→ 補了5,170億卻只延後3年", "3. 現在傾向：吃虧的是沒有家底的受薪族。"]
    assert rl.clean_route(raw, BODY) == ["節目說這是一場世代騙局", "補了 5,170 億卻只延後 3 年",
                                         "現在傾向，吃虧的是沒有家底的受薪族"]


def test_clean_route_drops_the_whole_map_if_any_line_is_bad():
    assert rl.clean_route(ROUTE, BODY) == ROUTE
    assert rl.clean_route(ROUTE[:2], BODY) == []                                   # 行數要等於小標數
    assert rl.clean_route([ROUTE[0], "補了 6,000 億卻只延後 3 年", ROUTE[2]], BODY) == []   # 數字正文沒有
    assert rl.clean_route([ROUTE[0], "詳見 https://example.com 的報導", ROUTE[2]], BODY) == []
    assert rl.clean_route([ROUTE[0], "這部分我查不到可靠來源", ROUTE[2]], BODY) == []       # 查證口吻
    assert rl.clean_route([ROUTE[0], ROUTE[0], ROUTE[2]], BODY) == []                # 兩行一樣
    assert rl.clean_route([ROUTE[0], "太短了", ROUTE[2]], BODY) == []
    assert rl.clean_route([ROUTE[0], "這一行寫得太長了" * 5, ROUTE[2]], BODY) == []
    assert rl.clean_route("不是清單", BODY) == []
    two = "開場。\n\n## 一\n\n甲。\n\n## 二\n\n乙。\n"
    assert rl.clean_route(["第一行的一句話", "第二行的一句話"], two) == []           # 少於 3 節不放


def test_route_block_is_a_quote_with_arrows():
    assert rl.route_block(ROUTE) == ("> **這篇怎麼想的**\n"
                                     "> 節目說這是一場世代騙局\n"
                                     "> → 補了 5,170 億卻只延後 3 年\n"
                                     "> → 現在傾向吃虧的是沒有家底的受薪族")
    assert rl.route_block([]) == ""


def test_route_block_renders_as_one_substack_quote():
    # 用乾淨的 Python 跑真的 python-substack：別的測試會在 sys.modules 放假的 substack 套件
    import json
    import subprocess
    import sys

    md = "開場一句話。\n\n" + rl.route_block(ROUTE) + "\n\n## 小標\n\n內文。"
    code = ("import json, sys\nfrom substack.post import Post\np = Post('t', 's', 1)\n"
            "p.from_markdown(sys.stdin.read())\nprint(json.dumps(p.draft_body['content'], ensure_ascii=False))")
    out = subprocess.run([sys.executable, "-c", code], input=md, capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr[-500:]
    quotes = [n for n in json.loads(out.stdout) if n["type"] == "blockquote"]
    assert len(quotes) == 1 and len(quotes[0]["content"]) == 4     # 標題＋三行，各自一段


def test_insert_route_goes_after_the_opening_and_before_the_first_subhead():
    block = rl.route_block(ROUTE)
    new = rl.insert_route(BODY, ROUTE)
    assert new.index("我一開始也點頭") < new.index("這篇怎麼想的") < new.index("## 補了")
    assert f"我一開始也點頭。\n\n{block}\n\n## 補了" in new
    assert new.replace(block + "\n\n", "", 1) == BODY                # 其他地方一個字都沒動
    assert rl.insert_route(new, ROUTE) == new                        # 重跑不會放兩張
    assert rl.insert_route(BODY, []) == BODY
    assert rl.insert_route("## 直接是小標\n\n內文。\n\n## 二\n\n乙。\n\n## 三\n\n丙。\n", ROUTE) == \
        "## 直接是小標\n\n內文。\n\n## 二\n\n乙。\n\n## 三\n\n丙。\n"   # 沒有開場就不放
    assert rl.insert_route("只有一段，沒有小標。\n", ROUTE) == "只有一段，沒有小標。\n"


def test_apply_reading_layer_end_to_end():
    new, info = rl.apply_reading_layer(BODY, {"route": ROUTE, "bold": {"2": S2, "3": S3}})
    assert info == {"bold_added": 2, "route_lines": 3}
    assert f"**{S2}**" in new and f"**{S3}**" in new and "> **這篇怎麼想的**" in new
    assert rl.bold_gaps(new) == []
    # 路線圖不合格：粗體照補，路線圖不放
    new, info = rl.apply_reading_layer(BODY, {"route": ROUTE[:2], "bold": {"2": S2}})
    assert info == {"bold_added": 1, "route_lines": 0} and "這篇怎麼想的" not in new


def test_apply_reading_layer_never_raises():
    zero = {"bold_added": 0, "route_lines": 0}
    assert rl.apply_reading_layer(BODY, None) == (BODY, zero)
    assert rl.apply_reading_layer(BODY, {}) == (BODY, zero)
    assert rl.apply_reading_layer(BODY, {"route": None, "bold": []}) == (BODY, zero)
    assert rl.apply_reading_layer("", {"route": ROUTE, "bold": {"1": "x"}}) == ("", zero)


# ── 換一篇正文（停損），測邊界（原本是 WO-12 的隱藏測資）──────────────────────

LA = "停損設在哪裡，其實是在替自己的心情定價。"
LB = "大部分人砍在最低點，是因為規則是臨時想的。"
LQ = "停損只是工具，不是信仰本身而已。"

LBODY = (
    "# 不該算開場的主標\n\n"
    "那天盤中跌了 7%，我看著手機上的紅字發呆。\n\n"
    "### 你砍的是部位還是恐懼\n\n"
    f"{LA}\n\n"
    f"> {LQ}\n\n"
    "## 規則是什麼時候寫的？\n\n"
    f"{LB}我自己也這樣過。{LB}\n\n"
    "## 把規則寫在大跌之前\n\n"
    "營收下滑時先看現金，這是我給自己的第一條。\n\n"
    "**這一句本來就是粗體句子。**\n\n"
    "## 我還在想的事\n\n"
    f"{LA}\n\n"
    "![圖](https://example.com/a.png)\n"
)


def test_stoploss_sections_and_gaps_on_new_body():
    secs = rl.sections(LBODY)
    assert [h for h, _ in secs] == ["你砍的是部位還是恐懼", "規則是什麼時候寫的？", "把規則寫在大跌之前", "我還在想的事"]
    assert rl.bold_gaps(LBODY) == [1, 2, 4]
    edge = "開場。\n\n## 一\n\n**一二三四五**還不算。\n\n## 二\n\n**一二三四五六**就算。\n\n## 三\n\n** 一 二 三 四 五 **不算。\n"
    assert rl.bold_gaps(edge) == [1, 3]


def test_stoploss_bold_only_in_its_own_section():
    new, n = rl.apply_bold(LBODY, {4: LA})
    assert n == 1 and new.count(f"**{LA}**") == 1
    assert new.index(f"**{LA}**") > new.index("## 我還在想的事")
    assert new.replace("**", "") == LBODY.replace("**", "")


def test_stoploss_bold_skips_twice_and_quote_lines():
    assert rl.apply_bold(LBODY, {"2": LB}) == (LBODY, 0)          # 那一節出現兩次
    assert rl.apply_bold(LBODY, {"1": LQ}) == (LBODY, 0)          # 只出現在引用行
    assert rl.apply_bold(LBODY, {"4": "![圖](https://example.com/a.png)"}) == (LBODY, 0)


def test_stoploss_bold_key_types_and_garbage():
    assert rl.apply_bold(LBODY, {"x": LA, None: LA}) == (LBODY, 0)
    new, n = rl.apply_bold(LBODY, {"1": LA, 4: LA, "3": "營收下滑時先看現金，這是我給自己的第一條。"})
    assert n == 2                                              # 第 3 節本來就有粗體，不動
    assert new.count(f"**{LA}**") == 2


def test_stoploss_bold_length_limits():
    body = ("開場一句。\n\n## 一\n\n一二三四五六七。\n\n## 二\n\n一二三四五六。\n\n"
            "## 三\n\n" + "長" * 99 + "。\n\n## 四\n\n" + "短" * 100 + "。\n")
    new, n = rl.apply_bold(body, {"1": "一二三四五六七。", "2": "一二三四五六。",
                                   "3": "長" * 99 + "。", "4": "短" * 100 + "。"})
    assert n == 2
    assert "**一二三四五六七。**" in new and "**一二三四五六。**" not in new
    assert "**" + "長" * 99 + "。**" in new and "**" + "短" * 100 + "。**" not in new


def test_half_sentence_pick_stops_before_the_comma():
    assert rl.apply_bold(BODY, {"2": "僱主那一份保費，"}) == (BODY, 0)     # 去掉逗號只剩 7 個字，太短
    new, n = rl.apply_bold(BODY, {"2": "很多時候早就算進了起薪。"})          # 挑逗號後那半句
    assert n == 1 and "僱主那一份保費，**很多時候早就算進了起薪。**" in new
    new, n = rl.apply_bold(BODY, {"3": "我目前傾向這樣看，吃虧的是沒有家底的受薪族，"})
    assert n == 1 and "**我目前傾向這樣看，吃虧的是沒有家底的受薪族**。" in new   # 粗體停在標點前


def test_stoploss_route_clean_arrows_and_simplified():
    lines = ["那天跌了 7% 我在發呆", "-> 砍的是部位還是恐懼", "(3) 营收下滑时先看现金", "• 我還在想規則寫在哪。"]
    assert rl.clean_route(lines, LBODY) == ["那天跌了 7% 我在發呆", "砍的是部位還是恐懼", "營收下滑時先看現金", "我還在想規則寫在哪"]
    assert rl.clean_route(["→ → 那天跌了 7% 我在發呆", "1、砍的是部位還是恐懼", "2) 規則: 寫在大跌之前", "* 我還在想規則寫在哪"], LBODY) == \
        ["那天跌了 7% 我在發呆", "砍的是部位還是恐懼", "規則，寫在大跌之前", "我還在想規則寫在哪"]


def test_stoploss_route_bounds():
    ok = ["那天跌了 7% 我在發呆", "砍的是部位還是恐懼", "營收下滑時先看現金", "我還在想規則寫在哪"]
    assert rl.clean_route(ok, LBODY) == ok
    assert rl.clean_route([ok[0], ok[1], ok[2], "一二三四五六"], LBODY) != []          # 剛好 6 字
    assert rl.clean_route([ok[0], ok[1], ok[2], "一" * 34], LBODY) != []                # 剛好 34 字
    assert rl.clean_route([ok[0], ok[1], ok[2], "一" * 35], LBODY) == []
    assert rl.clean_route([ok[0], ok[1], ok[2], "一二三四五"], LBODY) == []
    assert rl.clean_route([ok[0], ok[1], ok[2], "我還在想 **規則** 寫在哪"], LBODY) == []
    assert rl.clean_route([ok[0], ok[1], ok[2], "我還在想[規則]寫在哪裡"], LBODY) == []
    assert rl.clean_route([ok[0], ok[1], ok[2], "規則請看 www.example.com"], LBODY) == []
    assert rl.clean_route([ok[0], ok[1], ok[2], "最後附上一份懶人包給你"], LBODY) == []
    assert rl.clean_route([ok[0], ok[1], ok[2], "那天跌了 8% 我在發呆"], LBODY) == []      # 8 正文沒有
    seven = "開場一句話。\n\n" + "".join(f"## 第{i}節小標\n\n內文{i}。\n\n" for i in range(1, 8))
    assert rl.clean_route([f"第 {i} 行的一句話" for i in range(1, 8)], seven) == []


def test_stoploss_insert_route_edge_cases():
    lines = ["那天跌了 7% 我在發呆", "砍的是部位還是恐懼", "營收下滑時先看現金", "我還在想規則寫在哪"]
    only_title = "# 主標\n\n> 引言一句。\n\n![圖](x.png)\n\n## 一\n\n甲。\n\n## 二\n\n乙。\n\n## 三\n\n丙。\n"
    assert rl.insert_route(only_title, lines) == only_title
    new = rl.insert_route(LBODY, lines)
    assert new.index("我看著手機上的紅字發呆") < new.index("這篇怎麼想的") < new.index("### 你砍的")
    assert rl.insert_route(new, lines) == new
    spaced = "開場一句。\n\n\n\n## 一\n\n甲。\n"
    assert rl.insert_route(spaced, ["起點的一句話"]) == "開場一句。\n\n> **這篇怎麼想的**\n> 起點的一句話\n\n## 一\n\n甲。\n"


def test_stoploss_apply_reading_layer_robust(monkeypatch):
    zero = {"bold_added": 0, "route_lines": 0}
    assert rl.apply_reading_layer(LBODY, {"route": "字串", "bold": "字串"}) == (LBODY, zero)
    lines = ["那天跌了 7% 我在發呆", "砍的是部位還是恐懼", "營收下滑時先看現金", "我還在想規則寫在哪"]
    new, info = rl.apply_reading_layer(LBODY, {"route": lines, "bold": {"4": LA}})
    assert info == {"bold_added": 1, "route_lines": 4}
    again, info2 = rl.apply_reading_layer(new, {"route": lines, "bold": {}})
    assert again == new and info2 == zero                      # 已經有路線圖：不再放
    def boom(*a, **k):
        raise RuntimeError("壞掉")
    monkeypatch.setattr(rl, "clean_route", boom)
    assert rl.apply_reading_layer(LBODY, {"route": lines, "bold": {"4": LA}}) == (LBODY, zero)


def test_prefix_and_colon_keep_numbers_intact():
    body = ("開場一句話。\n\n## 一\n\n營收成長 3.5 倍。\n\n## 二\n\n每天 12:30 開會。\n\n## 三\n\n其他內文。\n")
    assert rl.clean_route(["3.5 倍的成長怎麼來的", "每天 12:30 的那場會", "1. 我還在想這件事"], body) == \
        ["3.5 倍的成長怎麼來的", "每天 12:30 的那場會", "我還在想這件事"]


# ── 標題台交件、compose 接線 ──────────────────────────────────────────────


def test_headline_desk_skips_route_and_bold_when_switched_off(monkeypatch):
    """正式設定（2026-12-21 主編選「拿掉」）：不叫模型寫路線圖、不挑粗體句。"""
    import json

    from substack_radar import headline_desk

    monkeypatch.setenv("SUBSTACK_ROUTE_MAP", "0")
    seen = {}

    def chat(prompt):
        seen["prompt"] = prompt
        return json.dumps({"titles": [], "best": 1, "key_points": []}, ensure_ascii=False)

    headline_desk.polish(title="t", subtitle="", body=BODY, column="Hsin選觀點", chat=chat)
    assert "這篇不放路線圖、不補粗體" in seen["prompt"]
    assert "這篇有 3 個小標，就寫 3 行" not in seen["prompt"]
    assert "第 2 節、第 3 節" not in seen["prompt"]


def test_headline_desk_asks_for_route_and_missing_bold(monkeypatch):
    import json

    from substack_radar import headline_desk

    # 2026-12-21 正式 .env 設了 SUBSTACK_ROUTE_MAP=0；litellm 一被 import 就會把整份 .env 讀進環境變數，
    # 所以這支測「開著的時候」要自己釘住，不能靠預設值。
    monkeypatch.setenv("SUBSTACK_ROUTE_MAP", "1")

    seen = {}

    def chat(prompt):
        seen["prompt"] = prompt
        return json.dumps({"titles": [], "best": 1, "key_points": [], "route": ROUTE, "bold": {"2": S2}},
                          ensure_ascii=False)

    out = headline_desk.polish(title="t", subtitle="", body=BODY, column="Hsin選觀點", chat=chat)
    assert "這篇有 3 個小標，就寫 3 行" in seen["prompt"]
    assert "第 2 節、第 3 節" in seen["prompt"]                     # 只點名沒粗體的那幾節
    assert out["route"] == ROUTE and out["bold"] == {"2": S2}


def test_headline_desk_says_so_when_every_section_already_has_bold():
    from substack_radar.headline_desk import _bold_gap_request

    full, _ = rl.apply_bold(BODY, {"2": S2, "3": S3})
    assert "每一節都已經有粗體句" in _bold_gap_request(full)


def test_compose_applies_reading_layer_after_subheads_and_before_writing_files():
    import inspect

    from substack_radar import compose

    src = inspect.getsource(compose)
    i_sub = src.index('draft.body_markdown = desk["body"]')
    i_layer = src.index("apply_reading_layer(draft.body_markdown, desk)", i_sub)
    i_write = src.index("article_md = write_article_substack_md(", i_layer)
    assert i_layer - i_sub < 800 and i_write - i_layer < 3000
