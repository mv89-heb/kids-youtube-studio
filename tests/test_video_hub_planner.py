import pytest

from app.video_hub_planner import build_episode_plan


def test_five_minute_plan_is_one_segment_with_thirty_scenes():
    plan = build_episode_plan(5)
    assert plan["total_seconds"] == 300
    assert plan["scene_count"] == 30
    assert plan["segment_count"] == 1
    assert plan["execution_enabled"] is False


def test_ten_minute_plan_is_split_into_two_resumable_segments():
    plan = build_episode_plan(10)
    assert plan["segment_count"] == 2
    assert [(s["start_seconds"], s["duration_seconds"]) for s in plan["segments"]] == [
        (0, 300), (300, 300)
    ]
    assert plan["segments"][0]["last_scene"] + 1 == plan["segments"][1]["first_scene"]


def test_thirty_minute_plan_has_six_segments_and_180_scenes():
    plan = build_episode_plan(30)
    assert plan["scene_count"] == 180
    assert plan["segment_count"] == 6
    assert plan["segments"][-1]["duration_seconds"] == 300
    assert plan["scenes"][-1]["start_seconds"] == 1790


def test_partial_final_scene_is_trimmed_to_remaining_duration():
    plan = build_episode_plan(1, scene_duration_seconds=17)
    assert plan["scenes"][-1]["start_seconds"] == 51
    assert plan["scenes"][-1]["duration_seconds"] == 9


@pytest.mark.parametrize("duration", [0, 31, -1])
def test_duration_outside_supported_planning_range_is_rejected(duration):
    with pytest.raises(ValueError):
        build_episode_plan(duration)


def test_invalid_scene_duration_is_rejected():
    with pytest.raises(ValueError):
        build_episode_plan(5, scene_duration_seconds=4)
