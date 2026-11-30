"""想法轉變（我以前以為……）是鼓勵的寫法，不算虛構經歷。"""
from substack_radar.style_gate import style_feedback

PAD = "我覺得這件事值得慢慢想。後來我改變了看法。"


def test_change_of_mind_is_not_an_experience_claim():
    for s in ["我以前以為毛利會一直漲。", "我過去一直認為這家公司很穩。", "我曾經覺得 AI 只是泡沫。"]:
        assert not any("經歷庫" in i["問題"] for i in style_feedback(s + PAD)), s
    assert any("經歷庫" in i["問題"] for i in style_feedback("我以前在券商上班。" + PAD))
