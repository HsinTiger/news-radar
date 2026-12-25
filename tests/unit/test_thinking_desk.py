"""思辨桌（2026-12-26 主編）：先困惑、反過來問、撞牆、換一把尺，觀點最後才長出來；動筆照著這條路寫。

測試裡的話都是編的：這個 repo 是公開的，主編真正的對話只放本機。
"""
import json

import pytest

from substack_radar import thinking_desk as td

MAIN = {"id": "B1", "topic": "加薪", "latest": "立場", "text": "原話：（編的）把事情做完不等於加薪"}
SUPPORT = {"id": "B2", "topic": "檢查", "latest": "立場", "text": "原話：（編的）我會自己檢查過才算做完"}
BRIEF = {"question": "我做得更快，為什麼還是加不了薪？", "rumor": "會用工具的人就會加薪", "mismatch": "我早就不信把事情做完就會加薪",
         "thesis": "舊主張", "counter": "舊反對", "outline": [{"head": "舊小標", "claim": "舊主張", "need": "x"}], "wallet": "薪水單", "hook": None}
LONG = "這是一段夠長的回答，裡面有理由、有反例，也有還沒想清楚的地方，讀起來像在跟朋友討論一件真的卡住的事。"


def step(i, **kw):
    return {"head": f"第{i}個想不通的地方" if i % 2 else f"為什麼第{i}步走不下去？", "ask": f"問題{i}", "first": f"一開始覺得答案很簡單，努力就好{i}", "turn": f"碰到事實{i}", "claim": f"後來才看懂沒人願意收拾爛攤子{i}", **kw}


def path(**kw):
    return {"doubt": "外面說會加薪，他覺得怪", "lens": "收尾", "lens_means": "出事的時候誰要收拾", "steps": [step(i) for i in range(1, 5)],
            "thesis": "誰收尾誰吃虧", "counter": "收尾也會累積信任", "me": "我會先問清楚再動手", "unsure": ["制度會不會改，看到退件機制我會改觀", "寫清楚有沒有用"], **kw}


def desk(answer=None, stance='{"conflict":false}', log=None):
    """回 (ask, push)：助手和替身各一個假模型。"""
    def ask(p):
        if log is not None:
            log.append(("ask", p))
        return json.dumps(answer or path(), ensure_ascii=False) if "一步一步想通" in p else LONG

    def push(p):
        if log is not None:
            log.append(("push", p))
        return stance if "最清楚他說過什麼" in p else "（替身）" + LONG
    return ask, push


def run(tmp_path, log=None, brief=BRIEF, **kw):
    ask, push = desk(log=log, **kw)
    return td.think(dict(brief), MAIN, SUPPORT, "【數據】R1 41%", [MAIN], ask=ask, push=push, root=tmp_path)


def test_the_assistant_answers_and_the_stand_in_pushes_back_twice(tmp_path):
    log = []
    got = run(tmp_path, log)
    assert [who for who, _ in got["talk"]] == ["Hsin", "助手", "Hsin", "助手", "Hsin", "助手"]
    first = got["talk"][0][1]
    assert BRIEF["rumor"] in first and BRIEF["mismatch"] in first and "反過來" in first and "誰要扛" in first
    pushes = [p for who, p in log if who == "push" and "你扮演 Hsin" in p]
    assert len(pushes) == 2 and "最像分析師" in pushes[0] and "當一把尺" in pushes[1]
    answers = [p for who, p in log if who == "ask" and "正在陪 Hsin" in p]
    assert len(answers) == 3 and all("41%" in p for p in answers)


def test_the_new_outline_is_the_path_not_the_old_claim(tmp_path):
    got = run(tmp_path)
    assert got["thesis"] == "誰收尾誰吃虧" and got["counter"] == "收尾也會累積信任"
    assert [o["head"] for o in got["outline"]] == [s["head"] for s in got["path"]["steps"]] and "舊主張" not in json.dumps(got["outline"], ensure_ascii=False)
    assert got["question"] == BRIEF["question"] and got["wallet"] == BRIEF["wallet"]


def test_the_stand_in_only_knows_what_he_really_said(tmp_path):
    log = []
    (tmp_path / "his_prompts.md").write_text("# x\n\n## 1 反過來問\n（編的）有沒有可能是乙吃掉甲\n\n## 2 給範本\n不該出現的別人文章\n\n## 3 語氣\n（編的）不要像分析師\n\n## 4 角度\n（編的）重點是誰要收拾\n", encoding="utf-8")
    run(tmp_path, log)
    push = next(p for who, p in log if who == "push" and "你扮演 Hsin" in p)
    assert MAIN["text"] in push and SUPPORT["text"] in push and "不可以編造他的經歷" in push
    assert "乙吃掉甲" in push and "誰要收拾" in push and "不該出現的別人文章" not in push


def test_works_without_the_private_sample(tmp_path):
    assert "反過來問" in td.his_moves(tmp_path / "nowhere") and td.voice(tmp_path / "nowhere") == ""
    assert run(tmp_path / "nowhere")["path"]["lens"] == "收尾"


@pytest.mark.parametrize("change,word", [
    ({"steps": [step(1), step(2), step(3)]}, "steps 要"),
    ({"steps": [step(i, head="結論：都一樣") for i in range(1, 5)]}, "小標"),
    ({"steps": [step(i, head=f"為什麼{i}？") for i in range(1, 5)]}, "每個都是問句"),
    ({"steps": [step(1, claim="一開始覺得答案很簡單，努力就好1"), step(2), step(3), step(4)]}, "沒有改變"),
    ({"steps": [step(1, turn="助手指出這條路不通"), step(2), step(3), step(4)]}, "助手"),
    ({"lens": "摩擦力"}, "用過了"),
    ({"lens": "一個長到不像話的概念"}, "lens 要"),
    ({"unsure": ["只有一件"]}, "unsure"),
    ({"thesis": ""}, "缺 thesis"),
    ({"doubt": "節目裡的來賓說的"}, "影片、節目"),
])
def test_a_path_without_real_thinking_is_sent_back(change, word):
    assert any(word in i for i in td.check_path(path(**change))), td.check_path(path(**change))


def test_a_good_path_passes():
    assert td.check_path(path()) == [] and td.check_path(None) == ["沒有輸出 JSON 物件"]


def test_problems_go_back_with_the_reason(tmp_path):
    seen, answers = [], [path(lens="信用"), path()]

    def ask(p):
        if "一步一步想通" not in p:
            return LONG
        seen.append(p)
        return json.dumps(answers.pop(0), ensure_ascii=False)
    got = td.think(dict(BRIEF), MAIN, None, "m", [MAIN], ask=ask, push=desk()[1], root=tmp_path)
    assert got["path"]["lens"] == "收尾" and "「信用」用過了" in seen[1]


def test_a_conclusion_against_his_stance_never_gets_through(tmp_path, capsys):
    against = '{"conflict":true,"id":"B1","why":"他說過相反的話"}'
    assert run(tmp_path, stance=against) is None and "跟他說過的立場相反" in capsys.readouterr().out


@pytest.mark.parametrize("brief", [{**BRIEF, "rumor": ""}, {**BRIEF, "mismatch": None}])
def test_no_doubt_no_discussion(tmp_path, brief):
    log = []
    assert run(tmp_path, log, brief=brief) is None and log == []


def test_a_broken_or_silent_model_falls_back_to_the_old_way(tmp_path):
    def boom(p):
        raise RuntimeError("quota")
    assert td.think(dict(BRIEF), MAIN, None, "m", [], ask=boom, push=boom, root=tmp_path) is None
    assert td.think(dict(BRIEF), MAIN, None, "m", [], ask=lambda p: "嗯", push=desk()[1], root=tmp_path) is None
    quiet = lambda p: desk()[0](p) if "一步一步想通" in p else "嗯"                    # noqa: E731
    assert td.think(dict(BRIEF), MAIN, None, "m", [], ask=quiet, push=desk()[1], root=tmp_path) is None      # 討論是空的，整理得再漂亮也不算


def written():
    return {**BRIEF, "path": path(), "talk": [["Hsin", "問"], ["助手", "答"]], "hook": {"what": "央行升息", "date": "2026-12-17"}}


def test_the_writer_follows_the_change_of_mind():
    p = td.essay_prompt(written(), MAIN, SUPPORT, "【數據】", sample="（語氣範本）")
    for s in path()["steps"]:
        assert s["head"] in p and f"{s['first']} → {s['turn']} → {s['claim']}" in p
    assert "央行升息" in p and "收尾，出事的時候誰要收拾" in p and "（語氣範本）" in p and "【助手】\n答" in p
    assert "經歷只有這些" in p and "加不加班" in p and "不要一開頭就宣布結論" in p and "不用搞得像分析師" in p
    assert td.WHOLE in p and "這次先從開頭" not in p and "第一行標題" in p
    assert "上一版的問題" not in p and "- 太短" in td.essay_prompt(written(), MAIN, None, "", sample="", feedback=["太短"])


def test_the_web_version_writes_it_in_two_halves():
    log, answers = [], ["標題\n副標\n\n開頭。\n\n## 前半的小標\n\n前半。", "標題又寫一次\n\n## 後半的小標\n\n後半。"]
    raw = td.write_in_halves(written(), MAIN, None, "", sample="", chat=lambda p: log.append(p) or answers[len(log) - 1], feedback=["太短"])
    assert raw == "標題\n副標\n\n開頭。\n\n## 前半的小標\n\n前半。\n\n## 後半的小標\n\n後半。"
    heads = [s["head"] for s in path()["steps"]]
    assert f"寫到「{heads[1]}」那一步為止" in log[0] and "不要收尾" in log[0] and f"從「{heads[2]}」那一步開始寫到最後" in log[1]
    assert "【前面已經寫好的】\n標題" in log[1] and "不要標題和副標" in log[1] and all(td.WHOLE not in p and "- 太短" in p for p in log)


def test_the_sample_is_the_whole_article_without_the_scene_gemini_made_up(tmp_path):
    (tmp_path / "published.md").write_text("開頭第一段。\n\n▉ 小標\n\n中間那段。\n\n跟前輩私下聊起這件事，他說別怕。\n\n結尾。\n\n[Subscribe now](x)\n", encoding="utf-8")
    assert td.voice(tmp_path) == "開頭第一段。\n\n## 小標\n\n中間那段。\n\n結尾。"


def test_lines_copied_from_the_voice_sample_are_found():
    sample = "這些念頭在我腦子裡轉了很久，直到前陣子發生一件事，才讓我停下來重想。"
    assert td.borrowed("房租漲了。這些念頭在我腦子裡轉了很久，直到我打開帳單。", sample) == ["這些念頭在我腦子裡轉了很久直到"]
    assert td.borrowed("我想了很久，還是決定先問清楚。", sample) == [] and td.borrowed("隨便一句話", "") == []
