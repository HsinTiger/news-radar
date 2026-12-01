"""2026-12-01：重寫沿用舊草稿時新正文推不上去；--fresh-draft 讓重寫另推新草稿。"""
import sys
from pathlib import Path

from substack_radar import compose

SRC = (Path(__file__).resolve().parents[2] / "substack_radar" / "compose.py").read_text(encoding="utf-8")


def test_flag_parses(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["compose.py", "morning", "--fresh-draft"])
    assert compose.parse_args().fresh_draft is True
    monkeypatch.setattr(sys, "argv", ["compose.py", "morning"])
    assert compose.parse_args().fresh_draft is False


def test_fresh_draft_drops_reused_id_but_refuses_published():
    block = SRC[SRC.index('draft_id: Optional[int | str] = existing_evidence.get("draft_id")'):]
    block = block[:block.index("publication: Optional")]
    assert 'getattr(args, "fresh_draft", False)' in block
    assert "draft_id = None" in block                      # 重寫時不沿用舊 id，才會走到 push
    assert 'existing_evidence.get("public_url")' in block   # 已發布的拒絕


def test_fresh_draft_does_not_repost_fb():
    i = SRC.index("from substack_radar.fb_follow import post_with_draft")
    assert 'getattr(args, "fresh_draft", False)' in SRC[i - 400:i]
