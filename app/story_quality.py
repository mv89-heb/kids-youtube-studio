"""Local, advisory checks for generated Hebrew storyboards."""

from collections import Counter
import re
from typing import Any


def normalize_line(text: str) -> str:
    return " ".join(re.findall(r"[\w\u0590-\u05ff]+", text.lower()))


def age_guidance(age: str) -> str:
    return {
        "3-5": "משפטים קצרים ומוחשיים, מטרה אחת, חזרה מכוונת עם שינוי קטן, רגשות שמקבלים שם פשוט.",
        "4-6": "מטרה ברורה, שני ניסיונות שונים, שאלות קצרות, פתרון שהגיבור משתתף בו.",
        "5-8": "מניע ברור, רמזים מוקדמים, קשרי סיבה ותוצאה, פתרון יצירתי והומור עדין.",
    }.get(age.strip(), "שפה מוחשית, משפטים ברורים ועלילה שמתאימה לגיל המבוקש.")


def storyboard_warnings(scenes: list[Any]) -> list[str]:
    """Flag likely pacing and repetition issues for review without changing dialogue."""
    warnings: list[str] = []
    seen: dict[str, int] = {}
    for scene in scenes:
        n = scene.scene_number
        line = normalize_line(scene.narration_he)
        if line and line in seen:
            warnings.append(f"Scene {n} repeats narration from scene {seen[line]}.")
        elif line:
            seen[line] = n
        beats = scene.dialogue_beats
        for beat in beats:
            if len(normalize_line(beat.text_he).split()) > 20:
                warnings.append(f"Scene {n} has a long spoken line.")
        speakers = Counter(beat.speaker for beat in beats)
        if len(beats) >= 3 and len(speakers) == 1 and "narrator" not in speakers:
            warnings.append(f"Scene {n} has three or more lines from one speaker.")
    return warnings
