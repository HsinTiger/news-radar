"""WO-7 補充邊界測試：標題新規格、副標驗證、選股權值股過濾與事件加分。"""
import importlib.util
import json
import sqlite3
import sys
from collections import Counter
from pathlib import Path

from substack_radar import headline_desk as hd

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import pick_company_candidate as pk  # noqa: E402

BODY = "我原本以為漲價只是一家公司的事，2,650 億市值與 3.5% 毛利變化都在這條供應鏈。" * 10


def test_title_ok_edge_cases():
    assert hd.title_ok("AI 讓個人工作方式改變了")
    assert hd.title_ok("ChatGPT 帶來的真正影響")
    assert not hd.title_ok("")
    assert not hd.title_ok("   ")
    assert not hd.title_ok("TSMC 擴產背後的代價")
    assert not hd.title_ok("TSM 的選擇")
    assert not hd.title_ok("問題|誰來買單")
    assert not hd.title_ok("問題 | 誰來買單")
    assert not hd.title_ok("微軟不只想賣軟體，開始賣電")
    assert not hd.title_ok("不是成本，而是時間")
    assert not hd.title_ok("不是成本，是時間")
    assert hd.title_ok("這不是你以為的那種問題")


def test_subtitle_ok_edge_cases():
    base = "我原本以為這只是單一公司的問題，看完才發現整條鏈都在動了"
    assert hd.subtitle_ok(base, BODY, "完全不同的標題")
    # 「我們」不算「我」，除非另有獨立的「我」
    assert not hd.subtitle_ok("我們原本以為這只是單一公司的問題，看完才發現整條鏈都在動了", BODY, "他題")
    assert hd.subtitle_ok("我們原本以為沒事，但我看完後發現整條供應鏈都已經在動了", BODY, "他題")
    # 千分位逗號比對與重複數字
    assert hd.subtitle_ok("我原本以為 2650 億只是小事，看完才發現整條鏈都動起來了", BODY, "他題")
    assert hd.subtitle_ok("我原本以為毛利只差 3.5 個點，看完才發現整條鏈都動起來了", BODY, "他題")
    assert not hd.subtitle_ok("我原本以為 2650 億跟 2650 億一樣，看完發現整條鏈都動了", BODY, "他題")
    # 網址、分隔線與完整標題
    assert not hd.subtitle_ok("我原本以為是小事，詳情看 https://a.b 這條鏈都動起來了", BODY, "他題")
    assert not hd.subtitle_ok("我原本以為是小事｜看完才發現整條供應鏈都已經開始動起來了", BODY, "他題")
    assert not hd.subtitle_ok("我原本以為這只是單一公司的問題，看完才發現整條鏈都在動了", BODY, "單一公司的問題")
    # 空白 title 不該誤擋
    assert hd.subtitle_ok(base, BODY, "")


def test_polish_converts_simplified_subtitle_and_checks_against_chosen_title():
    reply = {
        "titles": ["新選出的主標題在這裡"],
        "best": 1,
        "key_points": [],
        "note": "",
        "subheads": [],
        "subtitle": "我原本以为只是单一公司的问题，看完才发现整条供应链都在动了",
    }
    out = hd.polish(
        title="舊標題",
        subtitle="舊副標",
        body=BODY,
        column="賺錢有道",
        chat=lambda p: json.dumps(reply, ensure_ascii=False),
        arm="neutral",
    )
    assert out["title"] == "新選出的主標題在這裡"
    assert out["subtitle"] == "我原本以為只是單一公司的問題，看完才發現整條供應鏈都在動了"

    # 若副標包含新選出的標題，應被擋掉
    reply["subtitle"] = "我原本以為新選出的主標題在這裡只是小事，現在看整條鏈都在動"
    out2 = hd.polish(
        title="舊標題",
        subtitle="舊副標",
        body=BODY,
        column="賺錢有道",
        chat=lambda p: json.dumps(reply, ensure_ascii=False),
        arm="neutral",
    )
    assert out2["subtitle"] is None


def test_pick_company_main_all_megacaps_and_dry_run(tmp_path, monkeypatch, capsys):
    spec = importlib.util.spec_from_file_location(
        "pick_extra", Path(__file__).resolve().parents[2] / "scripts" / "pick_company_candidate.py"
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    cfg = tmp_path / "substack_radar" / "config"
    cfg.mkdir(parents=True)
    (cfg / "company_megacaps.txt").write_text("# comment\naapl\nNVDA\n", encoding="utf-8")
    pool = cfg / "company_pool.txt"
    pool.write_text("AAPL\tApple Inc.\nIFNNY\tInfineon Technologies\nON\tON Semiconductor\n", encoding="utf-8")

    db_path = tmp_path / "news.db"
    conn = sqlite3.connect(str(db_path))
    conn.execute("CREATE TABLE news_items (title TEXT, clean_markdown TEXT, fetched_at TEXT, feed_name TEXT)")
    conn.execute(
        "INSERT INTO news_items VALUES (?, ?, datetime('now'), ?)",
        ("Infineon Technologies 宣布漲價", "供應鏈缺貨擴大", "TechNews 科技新報"),
    )
    conn.commit()
    conn.close()

    monkeypatch.setattr(mod, "REPO", tmp_path)
    monkeypatch.setattr(mod, "POOL_PATH", pool)
    monkeypatch.setattr(mod, "NEXT_PATH", tmp_path / ".company_next")
    monkeypatch.setattr(mod, "DONE_PATH", tmp_path / ".company_done")
    monkeypatch.setattr(mod, "FAILED_PATH", tmp_path / ".company_failed")
    monkeypatch.setattr(mod, "DB", db_path)
    monkeypatch.setattr(mod.subprocess, "run", lambda *a, **k: None)

    assert mod.main(["--dry-run"]) == 0
    captured = capsys.readouterr().out
    assert "事件" in captured and "IFNNY" in captured

    # 池內只剩權值股時應回傳 3
    pool.write_text("AAPL\tApple Inc.\nNVDA\tNvidia\n", encoding="utf-8")
    assert mod.main([]) == 3
