from types import SimpleNamespace

from app.highlight_selection import select_highlight


def test_highlight_prefers_payoff_and_respects_boundaries():
    scenes = [SimpleNamespace(story_step=s) for s in ("פתיחה", "מכשול", "ניסיון", "גילוי", "סיום")]
    start, length = select_highlight(scenes, [8, 8, 8, 8, 8], max_duration=24, intro_seconds=4)
    assert start in (12, 20)
    assert length == 24
    assert start + length <= 44


def test_highlight_falls_back_when_timing_is_unavailable():
    assert select_highlight([], []) is None
    assert select_highlight([SimpleNamespace(story_step="")], [0]) is None
