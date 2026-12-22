from types import SimpleNamespace

from app.pipeline import DialogueBeat, Scene, Storyboard, generate_storyboard
from app.story_quality import age_guidance, normalize_line, storyboard_warnings


def test_story_checks_are_advisory_and_preserve_hebrew():
    scenes = [
        Scene(scene_number=i, narration_he="החבר הקטן חיפש כדור.", image_prompt_en="A room",
              dialogue_beats=[DialogueBeat(text_he="איפה הכדור?", speaker="hero")])
        for i in (1, 2)
    ]
    assert normalize_line("איפה הכדור?!") == "איפה הכדור"
    assert len(storyboard_warnings(scenes)) == 1
    assert scenes[1].narration_he == "החבר הקטן חיפש כדור."
    assert age_guidance("3-5") != age_guidance("5-8")


def test_generated_story_requests_plan_and_accepts_older_schema(monkeypatch):
    from datetime import datetime, timezone

    monkeypatch.setenv("GEMINI_TEXT_FREE_QUOTA_VERIFIED", "true")
    monkeypatch.setenv("GEMINI_TEXT_FREE_QUOTA_REMAINING", "5")
    monkeypatch.setenv("GEMINI_TEXT_FREE_QUOTA_COST_USD", "0")
    monkeypatch.setenv("GEMINI_TEXT_FREE_QUOTA_CHECKED_AT", datetime.now(timezone.utc).isoformat())
    monkeypatch.setenv("GEMINI_TEXT_FREE_QUOTA_SOURCE", "https://aistudio.google.com/")
    monkeypatch.setenv("GEMINI_TEXT_FREE_QUOTA_MODELS", "gemini-4-hydrogen")
    old = Storyboard(
        youtube_title="כדור בגינה", youtube_description="סיפור", tags=["ילדים"],
        character_visual_anchor_en="A blue character",
        scenes=[Scene(scene_number=9, narration_he="הכדור התגלגל.", image_prompt_en="A garden")],
    )
    calls = []

    def create(**kwargs):
        calls.append(kwargs)
        return SimpleNamespace(output_text=old.model_dump_json())

    client = SimpleNamespace(interactions=SimpleNamespace(create=create))
    result = generate_storyboard("כדור בגינה", "4-6", 3, client=client, cartoon_dialogue_mode=True)
    assert "story_plan" in calls[0]["input"]
    assert "visual_action_he" in calls[0]["input"]
    assert result.scenes[0].scene_number == 1
    assert result.story_plan.goal == ""
