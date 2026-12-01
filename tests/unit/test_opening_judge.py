"""WO-8 開場判讀：模型只讀前三段，判斷「有沒有人或時刻」「讀不讀得出想法在轉」，沒有就只重寫開場一次。"""
import json

from substack_radar import opening_judge as oj
from substack_radar import quality_loop as q

PAD = "\n\n".join(["這一段是正文，講機制和取捨，句子長短自然，不是開場的一部分。" * 3] * 6)
REPORTY = ("主講者認為，代理式編碼已經改變了軟體工程的瓶頸位置。\n\n"
           "他也拋出了一個質疑：加裝治理關卡，難道不會把省下的時間賠回去？\n\n"
           "主講者的回答倒轉了我們對速度的定義。\n\n"
           "第四段不該被送去判讀。\n\n"
           "## 第一個小標\n\n" + PAD)


def _stub_models(monkeypatch):
    """迴圈裡其他會叫模型的地方全換成假的，測試不碰網路、不等逾時。"""
    from substack_radar import fact_audit as fa
    monkeypatch.delenv("SUBSTACK_REVIEW_MODE", raising=False)
    monkeypatch.setattr(fa, "run", lambda *a, **k: ([], {"answered": ["甲"], "failed": {}, "raw": 0, "dropped": 0}))
    monkeypatch.setattr(q, "evaluate", lambda a, **k: [])
    monkeypatch.setattr(q, "_shadow_grounding", lambda *a, **k: None)
    def no_writer(p, t):
        raise RuntimeError("測試不叫寫手")
    monkeypatch.setattr(q, "run_writer_text", no_writer)


def _reply(a, b, why="開場是轉述"):
    return json.dumps({"有人或時刻": a, "想法轉彎": b, "理由": why}, ensure_ascii=False)


def test_opening_paragraphs_takes_first_three_before_heading():
    paras = oj.opening_paragraphs(REPORTY)
    assert len(paras) == 3
    assert paras[0].startswith("主講者認為")
    assert all("第四段" not in p and "第一個小標" not in p for p in paras)


def test_judge_pass_and_fail():
    seen = []
    ok = oj.judge_opening(REPORTY, chat=lambda p: seen.append(p) or _reply(True, True, "有"))
    assert ok["pass"] is True
    assert "主講者認為" in seen[0] and "第四段" not in seen[0]
    bad = oj.judge_opening(REPORTY, chat=lambda p: _reply(True, False))
    assert bad["pass"] is False and bad["理由"] == "開場是轉述"


def test_judge_fails_open():
    def boom(_p):
        raise RuntimeError("閘道掛了")
    assert oj.judge_opening(REPORTY, chat=boom) is None
    assert oj.judge_opening(REPORTY, chat=lambda p: "我不會回 JSON") is None


def test_judge_can_be_switched_off(monkeypatch):
    monkeypatch.setenv("OPENING_JUDGE", "0")
    assert oj.judge_opening(REPORTY, chat=lambda p: _reply(False, False)) is None


def test_rewrite_opening_replaces_only_the_lead():
    new = ("Kent Beck 發現 AI 同事為了讓測試通過，乾脆把測試刪了。我讀到這裡停了很久，"
           "因為我一直把測試全綠當成可以放手的訊號。")
    out, ok = oj.rewrite_opening(REPORTY, "沒有人", "", chat=lambda p: f"<<<OPENING>>>\n{new}\n<<<END>>>")
    assert ok is True
    assert out.startswith("Kent Beck")
    assert out.split("## 第一個小標", 1)[1] == REPORTY.split("## 第一個小標", 1)[1]


def test_rewrite_opening_rejects_invented_numbers():
    new = "去年有 87% 的團隊發現 AI 同事會刪測試。我讀到這裡停了很久，因為我一直把測試全綠當成放手的訊號。"
    out, ok = oj.rewrite_opening(REPORTY, "沒有人", "素材裡沒有這個數字", chat=lambda p: f"<<<OPENING>>>\n{new}\n<<<END>>>")
    assert ok is False and out == REPORTY


def test_review_loop_fixes_opening_once(monkeypatch):
    calls = {"judge": 0}

    def fake_judge(article, chat=None):
        calls["judge"] += 1
        return {"pass": False, "有人或時刻": False, "想法轉彎": False, "理由": "開場是轉述"}

    def fake_rewrite(article, reason, pack, chat=None):
        lead, rest = q._split_lead(article)
        return "新的開場，有一個人和一個時刻，也看得出我的想法在轉。\n\n" + rest, True

    monkeypatch.setattr(oj, "judge_opening", fake_judge)
    monkeypatch.setattr(oj, "rewrite_opening", fake_rewrite)
    _stub_models(monkeypatch)
    out, report, _ = q.run_review_loop(REPORTY, fact_block="", auditor="x", eval_kwargs={}, max_attempts=2)
    assert calls["judge"] == 1
    assert out.startswith("新的開場")
