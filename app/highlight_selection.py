"""Choose a contiguous Short at scene boundaries using storyboard metadata."""

from collections.abc import Sequence


def select_highlight(
    scenes: Sequence, durations: Sequence[float], max_duration: float = 36.0, intro_seconds: float = 0.0
) -> tuple[float, float] | None:
    """Prefer a discovery or resolution with enough context and a complete ending."""
    if len(scenes) != len(durations) or not scenes or any(d <= 0 for d in durations):
        return None
    starts = [max(0.0, intro_seconds)]
    for duration in durations:
        starts.append(starts[-1] + duration)
    candidates = []
    for first in range(len(scenes)):
        for last in range(first + 1, len(scenes) + 1):
            length = starts[last] - starts[first]
            if length > max_duration:
                break
            if length < min(12.0, max_duration):
                continue
            steps = " ".join(getattr(s, "story_step", "") for s in scenes[first:last]).lower()
            payoff = any(term in steps for term in ("גילוי", "פתרון", "הצלחה", "discovery", "resolution", "reveal"))
            attempt = any(term in steps for term in ("ניסיון", "מכשול", "attempt", "obstacle"))
            score = (int(payoff), int(attempt), length, -first)
            candidates.append((score, starts[first], length))
    if not candidates:
        return None
    _, start, length = max(candidates)
    return start, length
