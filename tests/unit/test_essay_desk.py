"""審題台（2026-12-22 主編）：每篇自己審題；影片只是起點，內容不進寫手；備兩篇，發文日挑一篇。"""
import json
import re
import plistlib
import random
from datetime import date
from pathlib import Path

import pytest

from substack_radar import essay_desk as ed


@pytest.fixture(autouse=True)
def _titles(monkeypatch):
    monkeypatch.setattr(ed, "_video_title", lambda url: "真正的片名")


TUE, MON, THU, FRI = date(2026, 12, 22), date(2026, 12, 28), date(2026, 12, 24), date(2026, 12, 25)
LEDGER = {"beliefs": [{"id": f"B{i}", "topic": f"主題{i}", "question": "？", "history": [{"date": "2026-04-17", "quote": f"原話{i}", "stance": f"立場{i}"}]} for i in range(1, 6)]}
PULSE = {"N": [{"id": "N1", "title": "央行升息半碼 千萬房貸族年多繳7725元", "source": "ETtoday 即時", "date": "2026-12-17", "url": "https://news/1", "outlets": 2}],
         "P": [{"id": "P1", "title": "尾牙辦在外縣市的交通車費用", "source": "PTT科技工作板", "date": "2026-12-22", "url": ""}],
         "V": [{"id": "V1", "title": "The Most Exhausting Year On Wall Street", "source": "Prof G", "date": "2026-12-21", "url": "https://youtu.be/v1"}]}
BRIEF = {"candidates": ["a"], "why": "w", "spark": "S1", "wallet": "每個月薪水單上的那個數字", "gap": "大媒體寫企業調薪，我們問做更快到底換到什麼", "main": "B1", "support": "B2", "question": "我做得更快，為什麼還是加不了薪？", "thesis": "先把題目定義對的人才有籌碼", "rumor": "大家都說會用工具就會加薪", "mismatch": "我早就不信把事情做完就會加薪",
         "insight": "初稿越便宜，返工越貴", "outline": [{"head": f"第{x}個問題", "claim": "主張", "need": "台灣數據"} for x in "一二三"], "counter": "基層沒有權力重訂需求", "counter_need": "考績數據"}
ROWS = [{"item": f"2025年第{i}項", "value": f"{40 + i}%", "source": f"主計總處{i}", "url": f"https://s/{i}", "quote": f"比例為{40 + i}%", "check": "quote"} for i in range(1, 8)]
# 每段都不一樣（閘門會擋「同樣的話講太多次」）；只用不會撞到禁用詞的字
_POOL = "春夏秋冬晨午昏夜陰晴風雨雲雪霜露山海江湖河林田溪谷原石泉花草竹松梅蘭菊荷桃李杏橘紅黃藍綠紫白黑灰金銀銅鐵木火土水日月星辰"
_R = random.Random(7)
PARAS = ["，".join("我" + "".join(_R.sample(_POOL, 15)) for _ in range(4)) + "。" for _ in range(27)]
BODY = "\n\n".join(["我以前覺得交出去就好，現在卡住我的是另一個問題。做得更快，為什麼還是加不了薪？"] + [f"## 第{x}個問題\n\n" + "\n\n".join(PARAS[k * 9:k * 9 + 9]) for k, x in enumerate("一二三")] + ["主計總處的數字是 41%，另一項是 42%。我還沒想通的是，這個差距會停在哪裡？"])
ESSAY = "做得快卻加不了薪\n我想弄清楚籌碼到底在哪裡\n\n" + BODY


def bars(title, a, b, after):
    return {"type": "bars", "title": title, "unit": "%", "note": "來源：主計總處1", "after": after, "items": [{"label": "甲", "value": a}, {"label": "乙", "value": b}]}


def chat(overrides=None, log=None, matches=None):
    def f(p):
        if log is not None:
            log.append(p)
        if "最清楚他說過什麼" in p:
            return '{"conflict":false}'
        if "審題編輯" in p:
            return json.dumps({**BRIEF, **(overrides or {})}, ensure_ascii=False)
        if "論證階梯，和一張核對過的數據表" in p:
            return json.dumps(matches or {"1": ["R1", "R2"], "2": ["R3"], "3": ["R4"], "counter": ["R5"]})
        if "圖表規格" in p:
            return json.dumps([bars("第一張", 41, 42, 2), bars("第二張", 42, 44, 5)], ensure_ascii=False)
        return ESSAY
    return f


def checker(experience="[]", numbers='{"wrong":[],"clash":[]}', weak=None, stance='{"conflict":false}'):
    """查核用的模型：三種問題各回各的。"""
    def f(p):
        if "最清楚他說過什麼" in p:
            return stance
        if "不服氣的讀者" in p:
            return json.dumps({"weakest": weak or "", "answered": weak is None}, ensure_ascii=False)
        return numbers if "事實查核員" in p else experience
    return f


def spark_draft(root, name="舊稿", secret="黃仁勳在節目裡說了一段秘密內容"):
    d = root / "2026-12-13" / name
    d.mkdir(parents=True, exist_ok=True)
    (d / "metadata.json").write_text(json.dumps({"title": f"{name}｜Hsin選觀點", "subtitle": "s", "mode": "morning", "audit_warnings": []}), encoding="utf-8")
    (d / "Article_Substack.md").write_text(f"# x\n\n> 本篇根據：[某支影片](https://youtu.be/abc123XYZ_-)\n\n{secret}\n", encoding="utf-8")


def prep(tmp_path, day=FRI, **kw):
    root = tmp_path / "drafts"
    spark_draft(root)
    pushed = []
    args = dict(live=True, state_path=tmp_path / "s.json", drafts_dir=root, published=set(), ledger=LEDGER, experiences_md="", notes=["不要被影片帶偏"], chat=chat(), write_chat=chat(),
                audit_chat=checker(), research=lambda b: {"rows": ROWS}, cover=lambda t, s, d: None, pulse=PULSE, flagship_path=tmp_path / "f.json", push=lambda a, t, s, c: pushed.append(t) or 900 + len(pushed),
                render=lambda spec, path: Path(path).write_bytes(b"x") and Path(path))
    args.update(kw)
    return ed.prepare(day, **args), pushed, tmp_path / "s.json"


def test_video_content_never_reaches_the_writer(tmp_path):
    log = []
    r, pushed, sp = prep(tmp_path, day=FRI, chat=chat(log=log), write_chat=chat(log=log))
    assert r["status"] == "ready" and pushed == ["做得快卻加不了薪｜Hsin選觀點"] and (r["slot"], r["kind"]) == ("money", "backup")
    assert not any("秘密內容" in p for p in log)                                       # 影片內容任何一步都看不到
    brief, essay = log[0], next(p for p in log if "【論證的階梯，照這個順序寫】" in p)
    assert "某支影片" in brief and "不要被影片帶偏" in brief and "某支影片" not in essay and "https://s/1" in essay
    art = (tmp_path / "drafts" / r["folder"] / "Article_Substack.md").read_text(encoding="utf-8")
    assert "發想起點：[真正的片名]" in art and "發想起點：[某支影片]" not in art and "想法是我的，研究和文字跟 AI 一起整理" in art and "[主計總處1](https://s/1)" in art
    assert art.count("![") == 2 and "## 第一個問題\n\n![" not in art                      # 圖不貼在小標正下方


TIMELY = {"hook": {"id": "N1", "what": "央行升息半碼，千萬房貸一年多繳七千多"}, "spark": "V1"}
SAT, WED = date(2026, 12, 26), date(2026, 12, 23)


@pytest.mark.parametrize("day, ready, want", [
    (TUE, [], ("timely", "work", "2026-12-24")), (TUE, [{"for": "2026-12-24", "kind": "timely"}, {"kind": "backup"}], None),
    (date(2026, 12, 25), [], ("backup", "money", "")), (date(2026, 12, 25), [{"kind": "backup"}], None), (SAT, [{"kind": "backup"}], ("timely", "money", "2026-12-28")),
])
def test_timely_pieces_are_written_right_before_they_go_out(day, ready, want):
    assert ed.plan(day, ready, {}) == want
    assert ed.plan(TUE, [{"kind": "backup"}], {"2026-12-24": {"approved": True}}) is None                       # 那天已經排好了
    assert ed.plan(MON, [], {}, target=MON) == ("timely", "money", "2026-12-28")                                # 當天沒稿：馬上補寫


def test_a_timely_piece_starts_from_something_that_happened_this_week(tmp_path):
    log = []
    r, pushed, sp = prep(tmp_path, day=TUE, chat=chat(TIMELY, log, {"hook": [], "1": ["R1", "R2"], "2": ["R3"], "3": ["R4"], "counter": ["R5"]}), write_chat=chat(log=log))
    assert (r["status"], r["kind"], r["for"]) == ("ready", "timely", "2026-12-24")
    brief, essay = log[0], next(p for p in log if "【論證的階梯，照這個順序寫】" in p)
    assert "央行升息半碼 千萬房貸族年多繳7725元" in brief and "尾牙辦在外縣市" in brief and "Exhausting Year" in brief and "市井小民" in brief
    assert "【這一週發生的事" in essay and "7725" in essay and "每個月薪水單上的那個數字" in essay and "Exhausting" not in essay and "某支影片" not in brief
    art = (tmp_path / "drafts" / r["folder"] / "Article_Substack.md").read_text(encoding="utf-8")
    assert "這一週的新聞：[央行升息半碼 千萬房貸族年多繳7725元（ETtoday）](https://news/1)" in art and "發想起點：[The Most Exhausting Year On Wall Street](https://youtu.be/v1)" in art
    other = chat({"question": "我該先存錢還是先投資？", "main": "B3", "support": None})
    assert prep(tmp_path, day=WED, chat=other)[0]["status"] == "ready" and prep(tmp_path, day=WED)[0]["status"] == "enough"          # 隔天只補後備，之後就不寫了


def test_the_research_checks_the_news_itself_first():
    from substack_radar import research_pack as rp
    p = rp.brief_prompt({**BRIEF, "hook": {**PULSE["N"][0], "what": "央行升息半碼"}})
    assert p.index("先查證這件事") < p.index("需要的數據") and "7725" in p and "每個月薪水單上的那個數字" in p
    assert "先查證這件事" not in rp.brief_prompt(BRIEF)


def test_unfinished_or_thin_research_keeps_the_same_brief(tmp_path):
    asked = []
    r, _, sp = prep(tmp_path, research=lambda b: {"pending": True, "rows": []})
    assert r["status"] == "research_pending"
    r, pushed, _ = prep(tmp_path, chat=chat(log=asked), research=lambda b: {"rows": ROWS[:3]})
    assert r["status"] == "no_research" and pushed == [] and not any("審題編輯" in p for p in asked)       # 沿用同一個題目
    assert json.loads(sp.read_text(encoding="utf-8"))["briefs"]["backup"]["nights"] == 1                             # 還在跑的那晚不算
    for _ in range(2):
        prep(tmp_path, research=lambda b: None)
    prep(tmp_path, chat=chat({"question": "換一題可以嗎？"}, asked), research=lambda b: None)
    assert json.loads(sp.read_text(encoding="utf-8"))["briefs"]["backup"]["question"] == "換一題可以嗎？"              # 三晚都不行就換題


@pytest.mark.parametrize("change, word", [
    ({"question": "這支影片在說什麼？"}, "影片"), ({"question": "沒有問號"}, "question"), ({"main": "B9"}, "main"), ({"support": "B1"}, "support"),
    ({"outline": BRIEF["outline"][:2]}, "outline"), ({"thesis": ""}, "thesis"), ({"wallet": ""}, "wallet"), ({"gap": " "}, "gap"),
    ({"rumor": ""}, "rumor"), ({"mismatch": ""}, "mismatch"), ({"rumor": "節目裡都這樣講"}, "影片"),
])
def test_bad_briefs_are_sent_back(change, word):
    avail = {"main": ["B1"], "support": ["B1", "B2"]}
    assert any(word in x for x in ed.check_brief({**BRIEF, **change}, "backup", {}, [], avail))
    assert ed.check_brief(dict(BRIEF), "backup", {}, [], avail) == []
    assert ed.check_brief(dict(BRIEF), "backup", {}, [], avail, asked=[BRIEF["question"]])
    good = {**BRIEF, **TIMELY}
    assert ed.check_brief(good, "timely", PULSE, [], avail) == [] and good["hook"]["url"] == "https://news/1" and good["spark"]["title"].startswith("The Most")
    for hook in (None, {"id": "V1", "what": "x"}, {"id": "N9", "what": "x"}, {"id": "N1", "what": ""}):                # 一定要是台灣這一週的事
        assert any("hook" in x for x in ed.check_brief({**BRIEF, "hook": hook}, "timely", PULSE, [], avail))


@pytest.mark.parametrize("body, word", [
    (BODY.replace("我以前覺得", "那集節目裡的來賓說，我以前覺得", 1), "轉述"), (BODY.replace("41%", "99%"), "數字 99"), (BODY.replace("## 第二個問題\n\n", "").replace("## 第三個問題\n\n", ""), "小標"),
    (BODY[:700], "字數"), (BODY + "\n\n上個月我被主管叫去談。", "沒有依據"), (BODY.replace("## 第一個問題", "## 第一個問題：為什麼"), "冒號"),
    (BODY + "\n\n我原本以為這樣就好。\n\n我原本以為那樣就好。", "我原本以為"), (BODY + "\n\n很多人碰過的情況是這樣。" * 3, "的情況是"), (BODY + "\n\n你可能會皺眉頭問，那怎麼辦。\n\n你大概會皺起眉頭說不對。", "皺眉"),
    (BODY + "\n\n你可能會問，那怎麼辦。" * 4, "你可能會問"), (BODY + "\n\n看到這裡我愣了一下。", "罐頭情緒"),
    (BODY + "\n\n這一段沒有直接拿來對照的統計數字，但我覺得很清楚。", "工作過程"), (BODY + "\n\n我在提供的資料裡看到這件事。", "工作過程"),
    (BODY + "\n\n品傳媒轉引央行統計，我看了一下。", "出處"), (BODY + "\n\nyuantatop.com整理的統計，我看了一下。", "網站名稱"),
    (BODY + "\n\n指數是 41，季增 42%，年減 41%，基期 42，再看 41 倍。", "塞了 5 個數字"),
])
def test_essay_gates(body, word):
    allowed = "41% 42%"
    assert ed.check_essay("做得快卻加不了薪", "副標", BODY, allowed=allowed, judgment_text="") == []
    assert any(word in i for i in ed.check_essay("做得快卻加不了薪", "副標", body, allowed=allowed, judgment_text=""))


def test_copying_the_brief_or_repeating_yourself_is_rejected():
    kw = dict(allowed="41% 42%", judgment_text="")
    brief = {**BRIEF, "thesis": "組織最大的隱性成本變成做白工與替錯誤買單", "insight": "初稿越廉價返工的成本反而被推得越高"}
    assert ed.check_essay("做得快卻加不了薪", "副標", BODY, brief=brief, **kw) == []
    one = BODY + "\n\n組織最大的隱性成本，變成做白工與替錯誤買單。"
    assert not [i for i in ed.check_essay("t", "s", one, brief=brief, **kw) if "照抄" in i]                 # 一句還好
    assert [i for i in ed.check_essay("t", "s", one + "初稿越廉價返工的成本反而被推得越高。", brief=brief, **kw) if "照抄" in i]
    again = BODY + "".join(f"\n\n對領薪水的人來說，這是第{x}件事。" for x in "甲乙丙丁戊")
    assert [i for i in ed.check_essay("t", "s", again, **kw) if "講太多次" in i and "領薪水" in i]


MATCHED = {"1": ROWS[:2], "2": ROWS[2:4], "3": [], "counter": ROWS[4:5]}


def write(outputs, tries=6, **kw):
    """outputs 依序當成模型的回答；回 (結果, 每次的提示詞)。"""
    prompts, queue = [], list(outputs)

    def model(p):
        prompts.append(p)
        return queue.pop(0) if queue else outputs[-1]

    main = {"id": "B1", "text": "原話1"}
    return ed.write_essay(dict(BRIEF), main, None, MATCHED, chat=model, audit_chat=kw.pop('auditor', None) or checker(**kw), tries=tries), prompts


def test_later_rounds_fix_the_previous_draft_instead_of_starting_over():
    long_title = ESSAY.replace("做得快卻加不了薪", "我做得比別人快很多但是過了三年還是加不了薪水的原因到底出在哪裡", 1)
    r, prompts = write([long_title, ESSAY])
    assert r["ok"] and r["tries"] == 2 and r["title"] == "做得快卻加不了薪"
    assert "【論證的階梯" in prompts[0] and "只改被點名的地方" in prompts[1]
    assert "標題要 20 字以內" in prompts[1] and PARAS[3] in prompts[1] and "https://s/1" in prompts[1]              # 帶著上一版和核對過的數據


@pytest.mark.parametrize("before, after", [
    ("最先變多的往往不是好成果，而是半成品。", "最先變多的往往是半成品。"), ("企業最怕的就不是沒人寫稿，而是沒人敢背書。", "企業最怕的就是沒人敢背書。"),
    ("既不是最底層，也不是最高層，而是中間那群人。", "是中間那群人。"), ("這並不是能力的問題，而是位置的問題。", "這是位置的問題。"), ("這不是壞事。我們是不是該停下來？", "這不是壞事。我們是不是該停下來？"),
    ("預算握在上面手裡，\n\n只是多數人不知道、", "預算握在上面手裡。\n\n只是多數人不知道。"),
])
def test_not_a_but_b_is_said_once_and_the_rest_goes_straight_to_the_point(before, after):
    first = "瓶頸不是速度，而是方向。"
    assert ed.plain_talk(first + before) == first + after


def test_he_never_said_he_is_that_kind_of_person():
    assert ed.plain_talk("最吃虧的應該是像我這樣自己驗收、自己吞重工的人。") == "最吃虧的應該是自己驗收、自己吞重工的人。"
    assert ed.plain_talk("像我這樣想的時候，會先停一下。") == "像我這樣想的時候，會先停一下。"


def test_a_worse_revision_is_thrown_away():
    long_title = ESSAY.replace("做得快卻加不了薪", "我做得比別人快很多但是過了三年還是加不了薪水的原因到底出在哪裡", 1)
    worse = long_title.replace("我想弄清楚籌碼到底在哪裡", "副標" * 20, 1).replace("41%", "99%")
    r, prompts = write([long_title, worse, ESSAY])
    assert r["ok"] and r["tries"] == 3 and "99%" not in prompts[2] and prompts[2] == prompts[1]


def test_a_useless_first_draft_is_rewritten_from_scratch():
    r, prompts = write(["抱歉，我沒辦法寫這篇。", ESSAY])
    assert r["ok"] and "【論證的階梯" in prompts[1] and "只改被點名的地方" not in prompts[1]


def test_gives_up_after_the_limit_and_says_why():
    r, prompts = write([ESSAY.replace("41%", "99%")], tries=3)
    assert not r["ok"] and len(prompts) == 3 and any("數字 99" in i for i in r["issues"])


def test_persuasion_round_happens_once_and_never_costs_us_the_article():
    r, prompts = write([ESSAY, ESSAY.replace("41%", "99%")], weak="樣本太小", tries=4)
    assert r["ok"] and "41%" in r["body"] and "說服力：樣本太小" in prompts[1] and len(prompts) == 4            # 補強版一直沒過：用原本那版
    better = ESSAY.replace("我還沒想通的是", "樣本小這件事我認。我還沒想通的是")
    r, prompts = write([ESSAY, better], weak="樣本太小")
    assert r["ok"] and "樣本小這件事我認" in r["body"] and len(prompts) == 2


def test_no_article_goes_out_when_the_audit_never_answers():
    for broken in ({"experience": "（壞掉）"}, {"numbers": "（壞掉）"}):
        r, prompts = write([ESSAY], tries=3, **broken)
        assert not r["ok"] and any("沒有回應" in i for i in r["issues"]) and len(prompts) == 1          # 同一版再查，不重寫


def test_references_list_only_what_the_text_really_uses():
    rows = [{"item": "a", "value": "52%（較 2025 年增加）", "source": "甲", "url": "https://a", "check": "quote"}, {"item": "b", "value": "38%", "source": "某網站引述乙", "url": "https://b", "check": "quote"}]
    spark = {"title": "t", "source_title": "只著重有數據支持的論點\n重新撰寫我們的獨特視角", "source_url": "https://youtu.be/abc?si=xyz"}
    refs = ed._references(rows, "2025 年的調查裡，38% 覺得薪水有提升。", spark)
    assert refs == "1. [乙（轉引）](https://b)\n2. 題目的發想起點：[真正的片名](https://youtu.be/abc)"          # 他投稿時寫給我們的話不可以印出去


def test_dates_do_not_count_as_numbers_in_a_sentence():
    text = BODY + "\n\n央行在 2026 年 12 月 18 日把利率調到 41%，另一項是 42%。"
    assert not [i for i in ed.check_essay("t", "s", text, allowed="41% 42%", judgment_text="") if "塞了" in i]


def test_topics_already_published_are_not_asked_again(tmp_path, monkeypatch):
    monkeypatch.setattr(ed.daily_publish, "_load_ledger", lambda: {
        "2026-12-22#主打": {"title": "我改變了對買房的看法｜Hsin選觀點", "post_url": "u"}, "2026-08-01": {"title": "很久以前的題目｜吹牛免稅", "post_url": "u"}, "2026-12-21": {"title": "沒發成的", "post_url": ""}})
    log = []
    r, _, _ = prep(tmp_path, published=None, chat=chat(log=log))
    assert r["status"] == "ready" and "我改變了對買房的看法" in log[0] and "很久以前的題目" not in log[0] and "沒發成的" not in log[0]


def test_his_recordings_shape_the_topic(tmp_path):
    for name, text in (("a", "我必須說這是最需要的一句當頭棒喝，我也是受傷的其中一員。"), ("b", "測試錄音一二三四五六七八九十，聽得到嗎聽得到嗎"), ("c", "短")):
        d = tmp_path / "2026" / "12" / name
        d.mkdir(parents=True)
        (d / "audio_transcript.md").write_text(text, encoding="utf-8")
    assert ed.his_recordings(tmp_path) == ["我必須說這是最需要的一句當頭棒喝，我也是受傷的其中一員。"] and ed.his_recordings(tmp_path / "沒有") == []


def test_two_drafts_and_the_better_one_wins():
    a, b = {"title": "甲文", "body": "一"}, {"title": "乙文", "body": "二"}
    likes_b = lambda p: json.dumps({"better": "甲" if p.index("乙文") < p.index("甲文") else "乙", "why": "x"}, ensure_ascii=False)     # noqa: E731
    assert ed.better(a, b, chat=likes_b) is b
    assert ed.better(a, b, chat=lambda p: '{"better":"乙","why":"只是愛選後面那篇"}') is a                      # 換順序就改口：不算數
    assert ed.better(a, b, chat=lambda p: "壞掉") is a


def test_one_failed_draft_does_not_waste_the_night(tmp_path):
    bad, n = ESSAY.replace("41%", "99%"), []

    def writer(p):
        n.append(p)
        return bad if len(n) <= ed.WRITE_TRIES else ESSAY
    r, pushed, _ = prep(tmp_path, write_chat=writer)
    assert r["status"] == "ready" and len(pushed) == 1


PIECE = {"ok": True, "title": "做得快卻加不了薪", "subtitle": "我想弄清楚籌碼到底在哪裡", "body": BODY, "tries": 1}


def desk(title, subtitle="省下來的時間，換到的常常只是更多交辦", heads=()):
    return lambda p: json.dumps({"titles": [title] * 6, "best": 1, "subtitle": subtitle, "subheads": list(heads), "key_points": [], "note": ""}, ensure_ascii=False)


def test_each_section_only_gets_the_data_that_fits_it():
    say = lambda o: (lambda p: json.dumps(o))            # noqa: E731
    m = ed.match_rows(BRIEF, ROWS, chat=say({"1": [["R1", 3], ["R1", 3], ["R99", 3]], "2": ["2"], "3": [["R6", 1]], "counter": [["R1", 2], ["R3", 2]]}))
    assert [[r["value"] for r in m[k]] for k in ("1", "2", "3", "counter")] == [["41%"], ["42%"], [], ["43%"]]          # 重複和不存在的都不收
    text = ed.matched_material(BRIEF, m)
    assert text.index("41%") < text.index("第 2 節") < text.index("42%") < text.index("這一節不放數字，用推理寫") and "47%" not in text
    assert ed.match_rows(BRIEF, ROWS, chat=lambda p: "壞掉") is None


def test_charts_can_use_the_whole_series_of_a_picked_number():
    rate = lambda y, v: {"item": f"{y}年全年、台灣、五大銀行月平均新承做購屋貸款利率（年息）〔口徑同上〕", "value": v, "source": "央行", "url": f"u{y}", "quote": v, "check": "quote"}     # noqa: E731
    rows = [rate(2021, "1.35%"), rate(2022, "1.626%"), rate(2023, "2.079%"), {"item": "2024年、全國、家計房貸負擔率", "value": "46.62%", "source": "內政部", "url": "x", "quote": "", "check": "quote"},
            {"item": "2024年、台灣、五大銀行月平均新承做購屋貸款金額", "value": "800 億元", "source": "央行", "url": "y", "quote": "", "check": "quote"}]
    assert [r["value"] for r in ed.with_series([rows[2]], rows)] == ["2.079%", "1.35%", "1.626%"]


def test_a_finished_draft_is_kept_when_only_the_charts_fail(tmp_path):
    good, wrote = chat(), []
    nope = lambda p: "[]" if "圖表規格" in p else good(p)                    # noqa: E731
    writer = lambda p: wrote.append(p) or ESSAY                             # noqa: E731
    r, pushed, sp = prep(tmp_path, chat=nope, write_chat=writer)
    assert r["status"] == "failed" and "圖表不足" in r["issues"][0] and pushed == []
    n = len(wrote)
    one = lambda p: json.dumps([bars("第一張", 41, 42, 2)], ensure_ascii=False) if "圖表規格" in p else good(p)      # noqa: E731
    r, pushed, _ = prep(tmp_path, chat=one, write_chat=writer)
    assert r["status"] == "ready" and len(wrote) == n and len(pushed) == 1                                      # 沒重寫；第二次一張圖也發
    assert "backup" not in json.loads(sp.read_text(encoding="utf-8"))["briefs"]


def test_a_topic_the_research_cannot_support_is_dropped(tmp_path):
    r, pushed, sp = prep(tmp_path, chat=chat(matches={"1": ["R1"], "2": [], "3": ["R2"], "counter": []}))
    assert r["status"] == "no_research" and pushed == []
    asked = []
    prep(tmp_path, chat=chat({"question": "換一題可以嗎？"}, asked), research=lambda b: None)
    assert any("審題編輯" in p for p in asked)                                                                       # 下一晚直接換題


PATH = {"doubt": "外面說會加薪，他覺得怪", "lens": "收尾", "lens_means": "出事誰收拾", "thesis": "誰收尾誰吃虧", "counter": "收尾也累積信任", "me": "先問清楚再動手", "unsure": ["甲", "乙"],
        "steps": [{"head": f"第{x}個問題", "ask": f"他問自己{x}", "first": f"原本想{x}", "turn": f"撞到{x}", "claim": f"後來信{x}"} for x in "一二三四"]}
THOUGHT = {"thesis": PATH["thesis"], "counter": PATH["counter"], "path": PATH, "talk": [["Hsin", "問"], ["助手", "答"]], "outline": [{"head": s["head"], "claim": s["claim"], "need": s["turn"]} for s in PATH["steps"]]}
PARAS += ["，".join("我" + "".join(_R.sample(_POOL, 15)) for _ in range(4)) + "。" for _ in range(9)]
PATH_BODY = "\n\n".join(["外面都說會用工具就會加薪，我一直覺得哪裡怪怪的。"] + [f"## 第{x}個問題\n\n" + "\n\n".join(PARAS[k * 9:k * 9 + 9]) for k, x in enumerate("一二三四")] + ["主計總處的數字是 41%。我還沒想通的是，這個差距會停在哪裡？"])


def glue(body):
    """小標還在，小標之間的段落全黏成一塊（2026-12-26 試寫，順稿真的這樣回來：60 段變 12 塊，字數一個沒少）。"""
    out = []
    for p in body.split("\n\n"):
        if out and not p.startswith("##") and not out[-1].startswith("##"):
            out[-1] += p
        else:
            out.append(p)
    return "\n\n".join(out)


def test_the_thinking_comes_before_the_writing(tmp_path):
    log, thought = [], []
    writer = lambda p: log.append(p) or "做得快卻加不了薪\n我想弄清楚籌碼到底在哪裡\n\n" + PATH_BODY                       # noqa: E731
    keep = chat(matches={"1": ["R1", "R2"], "2": ["R3"], "3": ["R4"], "4": [], "counter": ["R5"]})
    nope = lambda p: "[]" if "圖表規格" in p else keep(p)                                                            # noqa: E731
    think = lambda brief, main, support, rows, judgments: thought.append((brief["question"], len(rows), len(judgments))) or dict(THOUGHT)      # noqa: E731
    r, _, sp = prep(tmp_path, chat=nope, write_chat=writer, think=think)
    assert "圖表不足" in r["issues"][0] and thought == [(BRIEF["question"], len(ROWS), 5)]                              # 研究完才想，看得到全部數據
    assert "原本想一 → 撞到一 → 後來信一" in log[0] and "撞到四" in log[0] and "【論證的階梯，照這個順序寫】" not in log[0]
    assert json.loads(sp.read_text(encoding="utf-8"))["briefs"]["backup"]["path"]["lens"] == "收尾"
    r, pushed, _ = prep(tmp_path, chat=keep, write_chat=writer, think=think)
    assert r["status"] == "ready" and len(thought) == 1 and pushed                                                  # 想過的不重想
    art = (tmp_path / "drafts" / r["folder"] / "Article_Substack.md").read_text(encoding="utf-8")
    assert art.count("\n## 第") == 4


def test_a_bad_writing_night_does_not_cost_the_thinking(tmp_path):
    thought = []
    think = lambda *a: thought.append(1) or dict(THOUGHT)                                                           # noqa: E731
    r, _, sp = prep(tmp_path, write_chat=lambda p: "寫壞了", think=think)
    assert r["status"] == "failed" and json.loads(sp.read_text(encoding="utf-8"))["briefs"]["backup"]["path"]["lens"] == "收尾"
    prep(tmp_path, write_chat=lambda p: "寫壞了", think=think)
    assert thought == [1]                                                                                           # 第二晚照同一條路寫，不重想


def test_the_two_drafts_are_written_in_two_different_ways(tmp_path):
    asked = []
    whole = "做得快卻加不了薪\n副標\n\n" + PATH_BODY.replace("41%。", "41%，另一項是 42%。")
    front, back = whole.split("## 第三個問題")[0].strip(), "## 第三個問題" + whole.split("## 第三個問題")[1]
    writer = lambda p: asked.append("整篇" if ed.thinking_desk.WHOLE in p else "後半" if "【前面已經寫好的】" in p else "前半" if "這次先從開頭" in p else "修") or {"整篇": whole, "前半": front, "後半": back}.get(asked[-1], whole)      # noqa: E731
    r, pushed, _ = prep(tmp_path, chat=chat(matches={"1": ["R1", "R2"], "2": ["R3"], "3": ["R4"], "4": [], "counter": ["R5"]}), write_chat=writer, think=lambda *a: dict(THOUGHT))
    assert r["status"] == "ready" and pushed and [a for a in asked if a != "修"] == ["前半", "後半", "整篇"]


def test_when_the_thinking_fails_the_old_way_still_delivers(tmp_path):
    log = []
    r, pushed, _ = prep(tmp_path, chat=chat(log=log), write_chat=chat(log=log), think=lambda *a: None)
    assert r["status"] == "ready" and pushed and any("【論證的階梯，照這個順序寫】" in p for p in log)


def test_thinking_pieces_have_room_but_few_numbers(monkeypatch):
    gate = lambda body, **k: ed.check_essay("做得快卻加不了薪", "副標", body, allowed=" ".join(f"{n}%" for n in range(41, 80)), judgment_text="", brief={**BRIEF, **THOUGHT})      # noqa: E731
    assert gate(PATH_BODY) == []
    assert any("字數" in i and "2000–7000" in i for i in gate(BODY)) and any("小標 3 個" in i for i in gate(BODY))
    crowded = PATH_BODY + "\n\n" + "\n\n".join(f"第{x}筆是 {n}%。" for x, n in zip("甲乙丙丁戊己庚辛壬癸子丑寅卯辰", range(45, 60)))
    assert any("數字太多" in i for i in gate(crowded))
    monkeypatch.setattr(ed.thinking_desk, "voice", lambda: "這些念頭在我腦子裡轉了很久，直到前陣子發生一件事")
    assert any("照抄了語氣範本" in i for i in gate(PATH_BODY + "\n\n這些念頭在我腦子裡轉了很久，所以我去查了。"))


def test_a_thinking_piece_may_open_with_what_everyone_says():
    gate = lambda body: ed.check_essay("做得快卻加不了薪", "副標", body, allowed="41%", judgment_text="", brief={**BRIEF, **THOUGHT})      # noqa: E731
    later = "外面都這樣講。\n\n新聞也這樣寫。\n\n" + PATH_BODY
    never = "外面都這樣講。\n\n新聞也這樣寫。\n\n大家都點頭。\n\n沒有人懷疑。\n\n" + PATH_BODY
    assert gate(later) == [] and any("前四段" in i for i in gate(never))
    assert any("前兩段" in i for i in ed.check_essay("做得快卻加不了薪", "副標", "外面都這樣講。\n\n新聞也這樣寫。\n\n" + BODY, allowed="41% 42%", judgment_text=""))


def test_the_last_pass_only_changes_how_it_sounds():
    piece = {"ok": True, "title": "做得快卻加不了薪", "subtitle": "副標", "body": PATH_BODY, "tries": 1}
    text = lambda body: "做得快卻加不了薪\n副標\n\n" + body                                                       # noqa: E731
    clean, bad = (lambda d: ([], d)), (lambda d: (["沒有依據：x"], d))                                             # noqa: E731
    softer = PATH_BODY.replace("我一直覺得哪裡怪怪的", "可是我老是覺得哪裡怪怪的")
    got = ed._loosen(piece, clean, lambda p: text(softer))
    assert got["body"] == softer and got["before_loosen"] == PATH_BODY and got["ok"]
    glued = glue(softer)
    assert ed._cjk(glued) == ed._cjk(softer) and ed._paras(glued) < ed._paras(softer) * 0.8
    for raw, review in ((text(softer.replace("41%", "43%")), clean), (text(softer[:1500]), clean), (text(softer), bad), ("", clean), (text(glued), clean)):
        assert ed._loosen(piece, review, lambda p, raw=raw: raw) is piece                                           # 動到數字、變短、查出問題、沒回應、段落黏在一起：用原本的

    def boom(p):
        raise RuntimeError("quota")
    assert ed._loosen(piece, clean, boom) is piece


def test_a_wall_of_text_is_sent_back():
    found = lambda body: [i for i in ed.check_essay("做得快卻加不了薪", "副標", body, allowed=PATH_BODY, judgment_text="原話", brief={**BRIEF, **THOUGHT}) if "段落太長" in i]      # noqa: E731
    assert found(glue(PATH_BODY)) and not found(PATH_BODY)


def test_a_number_that_reads_wrong_is_dropped_not_footnoted():
    wrong = '{"wrong":[{"sentence":"主計總處的數字是 41%。","reader_thinks":"以為四成的人都加薪了","fix":"補一句說明"}],"clash":[]}'
    calls = []
    check = checker()
    audit_ = lambda p: (calls.append(1) or (wrong if len(calls) == 1 else check(p))) if "事實查核員" in p else check(p)      # noqa: E731
    fixes = []
    fix = lambda p: fixes.append(p) or p.split("【文章】\n", 1)[1].split("\n\n【格式】")[0].split("\n\n第一行標題，")[0]          # noqa: E731
    r = ed.write_essay({**BRIEF, **THOUGHT}, {"id": "B1", "text": "原話"}, None, {str(i): ROWS[:1] for i in range(1, 5)} | {"counter": []},
                       chat=lambda p: "做得快卻加不了薪\n副標\n\n" + PATH_BODY, fix_chat=fix, audit_chat=audit_, whole=True)
    assert r["ok"] and "41%" not in r["body"] and not any("補一句說明" in p for p in fixes)                          # 沒有叫它補說明


def test_the_headings_of_a_thinking_piece_are_not_rewritten():
    new = desk("你做得更快，薪水呢？", heads=["省下的時間去了哪裡", "誰在決定這件事算數", "我還沒想通的那一段"])
    piece = {**PIECE, "body": BODY.replace("## 第二個問題", "## 所以真正的問題是什麼")}                                 # 標題台不喜歡「所以」開頭
    assert "## 誰在決定這件事算數" in ed.retitle(piece, "原話", chat=new, audit_chat=checker())["body"]
    kept = ed.retitle(piece, "原話", chat=new, audit_chat=checker(), keep_heads=True)
    assert kept["body"] == piece["body"] and kept["title"] == "你做得更快，薪水呢？"


def test_the_headline_desk_names_the_article():
    r = ed.retitle(PIECE, "原話", chat=desk("你做得更快，薪水呢？"), audit_chat=checker())
    assert r["title"] == "你做得更快，薪水呢？" and r["subtitle"].startswith("省下來") and r["title_style"] and r["body"].count("## ") == 3
    for chat_, audit_ in ((desk("我上個月被主管叫去談"), checker(experience='["我上個月被主管叫去談"]')),              # 標題編了一件事
                          (desk("那集節目教我的加薪"), checker()), (lambda p: "壞掉", checker())):                 # 變成轉述、標題台掛掉
        assert ed.retitle(PIECE, "原話", chat=chat_, audit_chat=audit_)["title"] == PIECE["title"]


def test_invented_scenes_are_cut_by_the_program_not_sent_back():
    fake = "下班跟同事聊起來，" + "".join(random.Random(3).sample(_POOL, 60)) + "。"
    short, last = ESSAY, 27
    while ed._cjk(short.split("\n\n", 1)[1]) >= ed.MIN_CJK:                                             # 縮到「有那句才夠長」
        last -= 1
        short = short.replace("\n\n" + PARAS[last], "", 1)
    dirty = short.replace("我還沒想通的是", fake + "我還沒想通的是")
    r, prompts = write([dirty, ESSAY], auditor=lambda p: json.dumps([fake], ensure_ascii=False) if "編造作者經歷" in p and fake in p else checker()(p))
    assert r["ok"] and fake not in prompts[1] and "字數" in prompts[1] and "第三個問題」那一節" in prompts[1]   # 退回去補字的那一版已經沒有那句
    r, prompts = write([ESSAY.replace("我還沒想通的是", fake + "我還沒想通的是")], experience=json.dumps([fake], ensure_ascii=False))
    assert r["ok"] and fake not in r["body"] and len(prompts) == 2 and "後面拿掉了一句" in prompts[1]             # 刪完請它接順一次


def test_a_heading_about_something_he_never_did_is_renamed():
    bad = BODY.replace("## 第二個問題", "## 我踩了同一個坑")
    fixes = []
    fix = lambda p: fixes.append(p) or "做得快卻加不了薪\n副標\n\n" + BODY                                           # noqa: E731
    seen = lambda p: '["我踩了同一個坑"]' if "我踩了同一個坑" in p and "編造作者經歷" in p else checker()(p)                  # noqa: E731
    r = ed.write_essay(BRIEF, {"id": "B1", "text": "原話"}, None, {"1": ROWS[:2], "2": [], "3": [], "counter": []}, chat=lambda p: "做得快卻加不了薪\n副標\n\n" + bad, fix_chat=fix, audit_chat=seen)
    assert r["ok"] and "踩了" not in r["body"] and "小標「我踩了同一個坑」" in fixes[0]


def test_the_hole_left_by_a_cut_is_smoothed_or_left_as_is():
    fake = "上星期主管把我叫進去談。"
    dirty = ESSAY.replace("我還沒想通的是", fake + "我還沒想通的是")
    honest = lambda p: json.dumps([fake], ensure_ascii=False) if "編造作者經歷" in p and fake in p else checker()(p)      # noqa: E731
    smooth = ESSAY.replace("我還沒想通的是", "講到這裡要停一下。我還沒想通的是")
    r, prompts = write([dirty, smooth], auditor=honest)
    assert "講到這裡要停一下" in r["body"] and "另一項是 42%」後面拿掉了一句" in prompts[1] and len(prompts) == 2
    r, prompts = write([dirty], auditor=honest, tries=4)                                                      # 每次都把編造的話加回來
    assert r["ok"] and fake not in r["body"]
    assert ed._before("甲說了話。乙編的。丙編的。丁。", ["乙編的。", "丙編的。"]) == ["甲說了話"]


def test_numbers_whose_meaning_drifted_are_fixed_or_removed():
    bad = json.dumps({"wrong": [{"sentence": "主計總處的數字是 41%，另一項是 42%", "reader_thinks": "這是官方統計", "fix": "這是問卷自評"}], "clash": []}, ensure_ascii=False)
    r, prompts = write([ESSAY], numbers=bad)
    assert r["ok"] and "41%" not in r["body"] and "這是問卷自評" in prompts[1] and len(prompts) == 4          # 改兩輪還不對就整句刪掉，再接順一次
    fixed = ESSAY.replace("主計總處的數字是 41%", "主計總處問卷裡自己覺得有的是 41%")
    r, prompts = write([ESSAY, fixed], auditor=lambda p: (bad if "事實查核員" in p and "主計總處的數字是" in p else checker()(p)))
    assert r["ok"] and "自己覺得有的是 41%" in r["body"] and len(prompts) == 2


def test_nothing_goes_out_against_what_he_said():
    """2026-12-22：他選「升息後閒錢照買 ETF」，審題卻寫成「閒錢先還房貸」。"""
    asked = []

    def model(p):
        asked.append(p)
        if "最清楚他說過什麼" in p:
            return '{"conflict":true,"with":"B1","why":"他說照買，這篇寫先還房貸"}' if "先還房貸" in p.split("【這篇要用他的名義講的】")[-1] else '{"conflict":false}'
        return json.dumps({**BRIEF, "thesis": "閒錢先還房貸比較穩" if len([x for x in asked if "審題編輯" in x]) == 1 else BRIEF["thesis"]}, ensure_ascii=False)
    judgments = [{"id": "B1", "topic": "閒錢", "latest": "照買 ETF"}, {"id": "B2", "topic": "x", "latest": "y"}]
    b = ed.make_brief("backup", "money", {}, [], [], judgments, {"main": ["B1"], "support": ["B1", "B2"]}, [], chat=model)
    briefs = [p for p in asked if "審題編輯" in p]
    assert b["thesis"] == BRIEF["thesis"] and len(briefs) == 2 and "他說照買，這篇寫先還房貸" in briefs[1]
    main = {"id": "B1", "text": "照買"}
    for stance, word in (('{"conflict":true,"with":"B1","why":"寫反了"}', "立場相反"), ("壞掉", "立場查核沒有回應")):
        r = ed.write_essay(dict(BRIEF), main, None, MATCHED, chat=lambda p: ESSAY, audit_chat=checker(stance=stance), judgments=judgments, tries=3)
        assert not r["ok"] and any(word in i for i in r["issues"])


def test_the_daily_question_wording_never_reaches_the_writer():
    raw = "- 他選的（2026-12-21）：照買 ETF；選項說明：房貸利率才 2% 多。\n- 2026-12-16｜立場：改觀了（選項原文；選項說明：瓶頸早就移到「定義需求」）｜更確定了（選項原文）"
    said = ed.spoken_dates(raw, date(2026, 12, 26))
    assert "選項" not in said and "他選的" not in said and "照買 ETF；房貸利率才 2% 多" in said and "改觀了（瓶頸早就移到「定義需求」）｜更確定了" in said
    assert any("工作過程" in i for i in ed.check_essay("標題", "副標", BODY + "\n\n我以前挑選項的時候也是這樣。", allowed="41% 42%", judgment_text=""))


def test_his_past_views_are_told_without_exact_dates():
    text = "- 2026-04-17｜原話：瓶頸在驗收\n- 2026-12-16｜立場：改觀了\n2021 年高點"
    assert ed.spoken_dates(text, THU) == "- 以前｜原話：瓶頸在驗收\n- 最近｜立場：改觀了\n2021 年高點"


def test_unsupported_sentences_are_cut_but_headings_survive():
    out = ed._prune("## 小標\n\n我每天加班到十點。我還在想。\n\n## 第二節\n\n好。", ["我每天加班到十點"])
    assert out == "## 小標\n\n我還在想。\n\n## 第二節\n\n好。"


def state(tmp_path, ready):
    (tmp_path / "s.json").write_text(json.dumps({"ready": ready, "used": []}), encoding="utf-8")
    return dict(state_path=tmp_path / "s.json", flagship_path=tmp_path / "f.json")


def item(i, slot, **kw):
    return {**kw, "draft_id": str(i), "folder": f"f{i}", "title": f"t{i}", "slot": slot, "main": f"B{i}", "question": f"q{i}？"}


def test_schedule_prefers_the_days_slot_and_respects_deletion(tmp_path):
    kw = state(tmp_path, [item(1, "work"), item(2, "money"), item(3, "money")])
    r = ed.schedule(MON, alive=lambda x: x["draft_id"] != "2", **kw)                       # 2 被主編刪掉
    f, s = json.loads((tmp_path / "f.json").read_text()), json.loads((tmp_path / "s.json").read_text())
    assert r["status"] == "scheduled" and f["2026-12-28"]["draft_id"] == "3" and f["2026-12-28"]["replaces_regular"] is True
    assert [x["draft_id"] for x in s["ready"]] == ["1"] and {(u["draft_id"], u.get("vetoed", False)) for u in s["used"]} == {("2", True), ("3", False)}
    assert ed.schedule(MON, **kw)["status"] == "already_scheduled" and ed.schedule(TUE, **kw)["status"] == "not_today"


def test_schedule_takes_the_timely_piece_and_drops_expired_ones(tmp_path):
    old, now, spare = item(1, "money", kind="timely", **{"for": "2026-12-24"}), item(2, "money", kind="timely", **{"for": "2026-12-28"}), item(3, "money", kind="backup")
    kw = state(tmp_path, [spare, old, now])
    assert ed.schedule(MON, **kw)["draft_id"] == "2"
    s = json.loads((tmp_path / "s.json").read_text())
    assert [x["draft_id"] for x in s["ready"]] == ["3"] and any(x.get("stale") and x["question"] == "q1？" and "main" not in x for x in s["used"])
    kw = state(tmp_path, [old, spare])
    (tmp_path / "f.json").unlink()
    assert ed.schedule(MON, **kw)["draft_id"] == "3"                                                              # 沒有當天的就用後備，過期的時事不發


def test_schedule_never_overrides_the_editor_and_reports_empty(tmp_path):
    kw = state(tmp_path, [])
    assert ed.schedule(THU, **kw)["status"] == "nothing_ready" and not (tmp_path / "f.json").exists()
    (tmp_path / "f.json").write_text(json.dumps({"2026-12-24": {"approved": False, "draft_id": "9"}}))
    kw = {**state(tmp_path, [item(1, "work")]), "flagship_path": tmp_path / "f.json"}
    assert ed.schedule(THU, **kw)["status"] == "reserved" and json.loads((tmp_path / "f.json").read_text())["2026-12-24"]["draft_id"] == "9"


def test_dry_run_changes_nothing(tmp_path):
    r, pushed, sp = prep(tmp_path, live=False)
    assert r["status"] == "dry_run" and len(r["charts"]) == 2 and pushed == [] and not sp.exists()


def test_launchd_slots():
    root = Path(__file__).resolve().parents[2]
    d = plistlib.loads((root / "scripts" / "com.hsin.news-radar.essay-desk.plist").read_bytes())
    assert sorted((c["Hour"], c["Minute"]) for c in d["StartCalendarInterval"]) == [(10, 40), (14, 10), (21, 10)]
    assert "substack_radar.essay_desk" in (root / "scripts" / "news_radar_essay_desk.sh").read_text()
