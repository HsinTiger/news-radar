"""2026-12-01：程式裡寫死的 agy 模型名稱都必須是 agy 現在有的（`agy models`），下架的會回 invalid model selection。

2026-12-20：agy 把 Gemini 的顯示名稱拿掉「4」（Gemini 4 Neon (High) → Gemini Neon (High)），另外多了 Gemini Helium。
舊名字不算額度錯誤，每次呼叫都先失敗再靜默退回閘道（12-20 週會兩位鬼才都掉到 glm-5.3-flash），所以名單照 `agy models` 更新。
"""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CURRENT = {
    *(f"Gemini Neon ({e})" for e in ("Low", "Medium", "High", "XHigh")),
    *(f"Gemini Carbon ({e})" for e in ("Low", "Medium", "High")),
    *(f"Gemini Hydrogen ({e})" for e in ("Low", "Medium", "High", "XHigh")),
    *(f"Gemini Helium ({e})" for e in ("Low", "Medium", "High", "XHigh")),
    *(f"Claude Opus 5.5 ({e})" for e in ("Low", "Medium", "High")),
    *(f"Claude Sonnet 5.5 ({e})" for e in ("Low", "Medium", "High")),
}
LABEL = re.compile(r"(?:Claude|Gemini) [A-Za-z0-9. ]+? \((?:Low|Medium|High|XHigh|Thinking)\)")


def _code_labels():
    for d in ("substack_radar", "src", "scripts"):
        for p in (ROOT / d).rglob("*.py"):
            for n, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
                code = line.split("#", 1)[0]
                for m in LABEL.findall(code):
                    yield f"{p.relative_to(ROOT)}:{n}", m


def test_every_hardcoded_agy_label_is_current():
    stale = [(where, m) for where, m in _code_labels() if m not in CURRENT]
    assert not stale, stale


def test_defaults_point_to_current_models():
    """另開一個 Python 讀預設值（不設環境變數），不在測試行程裡 reload 模組。"""
    import json, os, subprocess, sys
    env = {k: v for k, v in os.environ.items() if not k.startswith(("SUBSTACK_AUDIT", "AGY_", "SUBSTACK_EXTRACT"))}
    env["NEWS_RADAR_SKIP_DOTENV"] = "1"
    code = ("import json,os\n"
            "for k in [k for k in os.environ if k.startswith(('SUBSTACK_AUDIT','AGY_','SUBSTACK_EXTRACT'))]: del os.environ[k]\n"
            "from substack_radar import quality_loop as q, filings_desk as fd\n"
            "from src import llm_brain as lb\n"
            "for k in [k for k in os.environ if k.startswith(('SUBSTACK_AUDIT','AGY_','SUBSTACK_EXTRACT'))]: del os.environ[k]\n"
            "import importlib; q=importlib.reload(q); fd=importlib.reload(fd); lb=importlib.reload(lb)\n"
            "print(json.dumps({'a':q.AUDIT_MODEL,'f':q.AUDIT_FALLBACK_MODEL,'c':q.AUDIT_MODEL_CHAIN,"
            "'x':fd.EXTRACT_AGY_MODEL,'m':lb.AGY_MODEL,'mc':lb.AGY_MODEL_CHAIN}))")
    out = subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=env, capture_output=True, text=True, timeout=120)
    d = json.loads(out.stdout.strip().splitlines()[-1])
    assert d["a"] in CURRENT and d["f"] in CURRENT
    assert d["a"].startswith("Claude") and d["f"].startswith("Gemini")      # 稽核要跟寫手換家族
    assert d["c"] and all(m in CURRENT for m in d["c"])
    assert d["x"] in CURRENT
    assert d["m"] == "" or d["m"] in CURRENT
    assert all(m.strip() in CURRENT for m in d["mc"].split(",") if m.strip())


def test_no_old_gemini_4_labels_left():
    """舊名「Gemini 4 Neon (High)」這種寫法一個都不能留在程式裡（含註解，免得有人照抄）。"""
    import re as _re
    old = _re.compile(r"Gemini 4 (?:Neon|Carbon|Hydrogen|Argon) \(")
    hits = []
    for d in ("substack_radar", "src", "scripts"):
        for p in (ROOT / d).rglob("*.py"):
            for n, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
                if old.search(line):
                    hits.append(f"{p.relative_to(ROOT)}:{n}")
    assert not hits, hits

