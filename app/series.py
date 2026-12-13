"""Series branding, locked character anchor, and curated/AI episode ideas for 'נומי הדובון'."""

from __future__ import annotations

import logging
import os
import random
from typing import Literal

from google import genai
from pydantic import BaseModel, Field

logger = logging.getLogger(__name__)

SERIES_NAME_HE = "נומי הדובון"
SERIES_TAGLINE_HE = "סיפורי לילה טוב, רגשות והרגלים לילדים (גילאי 3–6)"

# Locked English visual anchor so every episode keeps the exact same hero & style
NUMI_CHARACTER_ANCHOR_EN = (
    "Numi, an adorable small warm honey-brown teddy bear cub with soft fluffy fur, "
    "round ears with cream inner patches, big gentle dark-brown eyes, a tiny dark button nose, "
    "wearing a cozy pastel sky-blue bedtime pajama shirt and matching scarf dotted with tiny "
    "golden stars, soft warm 3D Pixar-style children's picture-book illustration, calm "
    "low-stimulation lighting, cozy storybook textures"
)


class EpisodeIdea(BaseModel):
    """Single recommended episode ready for 1-click form fill."""

    episode_number: int = Field(default=1, ge=1)
    title: str = Field(description="Short Hebrew episode title featuring נומי הדובון.")
    topic: str = Field(description="Full Hebrew story topic prompt for video generation.")
    category: str = Field(description="Short Hebrew category badge (e.g. לפני השינה, רגשות, הרגלים).")
    target_age: Literal["3-5", "4-6", "5-8", "7-10"] = Field(default="4-6")
    duration_minutes: int = Field(default=4, ge=3, le=5)
    voice: Literal["he-IL-HilaNeural", "he-IL-AvriNeural"] = Field(default="he-IL-HilaNeural")


class EpisodeIdeaList(BaseModel):
    """Structured list of generated Hebrew episode ideas."""

    episodes: list[EpisodeIdea] = Field(min_length=3, max_length=6)


LAUNCH_EPISODES: list[dict] = [
    {
        "episode_number": 1,
        "title": "נומי הדובון ופחד החושך",
        "topic": "נומי הדובון שפחד מהחושך בחדר וגילה איך הכוכבים והירח הופכים את הלילה למקום נעים ובטוח",
        "category": "לפני השינה",
        "target_age": "3-5",
        "duration_minutes": 4,
        "voice": "he-IL-HilaNeural",
    },
    {
        "episode_number": 2,
        "title": "נומי הדובון לומד לשתף חברים",
        "topic": "נומי הדובון לומד לשתף את הצעצוע האהוב עליו עם החברים בגן ומגלה שהמשחק יחד כיף כפליים",
        "category": "חברות וערכים",
        "target_age": "4-6",
        "duration_minutes": 4,
        "voice": "he-IL-HilaNeural",
    },
    {
        "episode_number": 3,
        "title": "נומי הדובון צוחק עם מברשת השיניים",
        "topic": "נומי הדובון הופך את צחצוח השיניים לפני השינה למשחק קסום שמבריח את חיידקי הסוכר",
        "category": "הרגלים",
        "target_age": "3-5",
        "duration_minutes": 4,
        "voice": "he-IL-HilaNeural",
    },
    {
        "episode_number": 4,
        "title": "נומי הדובון והענן הכועס",
        "topic": "נומי הדובון מתמודד עם כעס ותסכול כשמגדל הקוביות נופל, ולומד לנשום עמוק ולהירגע",
        "category": "רגשות",
        "target_age": "4-6",
        "duration_minutes": 4,
        "voice": "he-IL-HilaNeural",
    },
    {
        "episode_number": 5,
        "title": "היום הראשון של נומי בגן החדש",
        "topic": "היום הראשון של נומי הדובון בגן החדש, פרידה רגועה מאמא ואבא והכרת חברים טובים",
        "category": "גן וחברים",
        "target_age": "3-5",
        "duration_minutes": 4,
        "voice": "he-IL-HilaNeural",
    },
    {
        "episode_number": 6,
        "title": "נומי הדובון והאח הקטן שהגיע הביתה",
        "topic": "נומי הדובון הופך לאח גדול, לומד להתמודד עם קנאה קטנה ומגלה כמה כיף לאהוב ולעזור לתינוק",
        "category": "משפחה",
        "target_age": "4-6",
        "duration_minutes": 4,
        "voice": "he-IL-HilaNeural",
    },
    {
        "episode_number": 7,
        "title": "נומי הדובון מסדר את החדר לפני השינה",
        "topic": "נומי הדובון מארגן את הצעצועים והספרים בכיף לפני השינה כדי שהחדר יהיה רגוע ונעים",
        "category": "הרגלים",
        "target_age": "3-5",
        "duration_minutes": 4,
        "voice": "he-IL-HilaNeural",
    },
    {
        "episode_number": 8,
        "title": "נומי הדובון ותיבת הקסמים של המוצץ",
        "topic": "סיפור עדין ומרגיע על נומי הדובון שגדל ובוחר לשמור את המוצץ שלו בתיבת קסמים מיוחדת",
        "category": "גמילה וגדילה",
        "target_age": "3-5",
        "duration_minutes": 4,
        "voice": "he-IL-HilaNeural",
    },
    {
        "episode_number": 9,
        "title": "נומי הדובון הולך לרופא השיניים",
        "topic": "נומי הדובון מגיע לביקור ראשון אצל רופאת שיניים חייכנית ומגלה שהבדיקה קלה ולא מפחידה",
        "category": "אומץ וביטחון",
        "target_age": "4-6",
        "duration_minutes": 4,
        "voice": "he-IL-HilaNeural",
    },
    {
        "episode_number": 10,
        "title": "נומי הדובון ומסע החלומות הטובים",
        "topic": "סיפור הרדמה איטי ומרגיע על נומי הדובון שמפליג על ענן רך אל ארץ החלומות הטובים",
        "category": "לפני השינה",
        "target_age": "3-5",
        "duration_minutes": 5,
        "voice": "he-IL-HilaNeural",
    },
]

BONUS_CURATED_EPISODES: list[dict] = [
    {
        "episode_number": 11,
        "title": "נומי הדובון והסערה בחלון",
        "topic": "נומי הדובון שומע גשם ורעמים בחורף ומגלה איך צלילי הגשם הופכים לשיר ערש מרגיע",
        "category": "עונות ורוגע",
        "target_age": "3-5",
        "duration_minutes": 4,
        "voice": "he-IL-HilaNeural",
    },
    {
        "episode_number": 12,
        "title": "נומי הדובון טועם קשת של ירקות",
        "topic": "נומי הדובון סקרן לטעום ירקות ופירות צבעוניים ומגלה שכל צבע נותן כוח מיוחד לגוף",
        "category": "הרגלים",
        "target_age": "4-6",
        "duration_minutes": 4,
        "voice": "he-IL-HilaNeural",
    },
    {
        "episode_number": 13,
        "title": "נומי הדובון לומד לחכות בסבלנות",
        "topic": "נומי הדובון מחכה בתור למגלשה בגינה ומגלה משחקים קטנים שעוזרים לחכות בסבלנות ובחיוך",
        "category": "רגשות",
        "target_age": "4-6",
        "duration_minutes": 4,
        "voice": "he-IL-HilaNeural",
    },
    {
        "episode_number": 14,
        "title": "נומי הדובון ומילת הקסם תודה",
        "topic": "נומי הדובון מגלה איך המילים הקטנות בבקשה ותודה ממלאות את היער בחיוכים וחברים",
        "category": "חברות וערכים",
        "target_age": "3-5",
        "duration_minutes": 4,
        "voice": "he-IL-HilaNeural",
    },
    {
        "episode_number": 15,
        "title": "נומי הדובון והאור הקטן של חנוכה",
        "topic": "נומי הדובון מדליק נרות חנוכה עם המשפחה ולומד שגם אור קטן אחד מאיר חדר שלם",
        "category": "חגים",
        "target_age": "4-6",
        "duration_minutes": 4,
        "voice": "he-IL-HilaNeural",
    },
    {
        "episode_number": 16,
        "title": "נומי הדובון לומד לבקש עזרה",
        "topic": "נומי הדובון מנסה לשרוך נעליים לבד, מרגיש שזה קשה ומגלה שלבקש עזרה זה סימן לאומץ",
        "category": "אומץ וביטחון",
        "target_age": "4-6",
        "duration_minutes": 4,
        "voice": "he-IL-HilaNeural",
    },
    {
        "episode_number": 17,
        "title": "נומי הדובון ואמבטיית הקצף המרגיעה",
        "topic": "נומי הדובון נהנה מאמבטיית בועות חמימה בערב כחלק משגרת לילה טוב שלווה ומהנה",
        "category": "לפני השינה",
        "target_age": "3-5",
        "duration_minutes": 4,
        "voice": "he-IL-HilaNeural",
    },
    {
        "episode_number": 18,
        "title": "נומי הדובון שומר על הטבע ושותל פרח",
        "topic": "נומי הדובון שותל זרע קטן בגינה, משקה אותו בסבלנות ולומד איך לשמור על הטבע והסביבה",
        "category": "טבע ומדע",
        "target_age": "4-6",
        "duration_minutes": 4,
        "voice": "he-IL-AvriNeural",
    },
]


def suggest_new_episodes(
    count: int = 5,
    existing_titles: list[str] | None = None,
) -> tuple[list[dict], Literal["gemini", "curated"]]:
    """Generate fresh Hebrew episode ideas for נומי הדובון via Gemini, with curated fallback."""
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    excluded = set(existing_titles or [])

    if api_key:
        primary_model = os.getenv("GEMINI_TEXT_MODEL", "gemini-4-hydrogen").strip() or "gemini-4-hydrogen"
        candidate_models = list(dict.fromkeys([primary_model, "gemini-3.5-flash-lite", "gemini-2.5-flash"]))
        client = genai.Client(api_key=api_key)
        excluded_text = ", ".join(sorted(excluded)) if excluded else "ללא"
        prompt = (
            f"אתה אסטרטג תוכן לערוץ יוטיוב מצליח לילדים בעברית בשם '{SERIES_NAME_HE}'.\n"
            f"הנישה: {SERIES_TAGLINE_HE}.\n"
            f"הצע בדיוק {count} רעיונות חדשים ומקוריים לפרקים עם פוטנציאל צפייה חוזרת גבוה "
            "להורים ולילדים (לפני השינה, רגשות, הרגלים יומיומיים, חברות, או חגים/עונות בישראל).\n"
            f"אל תחזור על הכותרות הקיימות האלה: {excluded_text}.\n"
            "החזר JSON תקין לפי הסכמה עם `title` קצר וקליט שמתחיל או כולל את 'נומי הדובון', "
            "`topic` מלא להפקת התסריט, `category` קצר בעברית, `target_age` ('3-5' או '4-6'), "
            "`duration_minutes` (4 או 5), ו-`voice` ('he-IL-HilaNeural')."
        )
        for model_name in candidate_models:
            try:
                interaction = client.interactions.create(
                    model=model_name,
                    input=prompt,
                    response_format={
                        "type": "text",
                        "mime_type": "application/json",
                        "schema": EpisodeIdeaList.model_json_schema(),
                    },
                )
                raw = getattr(interaction, "output_text", None)
                if raw:
                    parsed = EpisodeIdeaList.model_validate_json(raw)
                    items = [ep.model_dump() for ep in parsed.episodes[:count]]
                    for i, ep in enumerate(items, start=11):
                        ep["episode_number"] = i
                    return items, "gemini"
            except Exception as exc:
                logger.warning("Gemini episode suggestion with '%s' failed: %s", model_name, exc)

    candidates = [ep for ep in BONUS_CURATED_EPISODES if ep["title"] not in excluded]
    if len(candidates) < count:
        candidates = list(BONUS_CURATED_EPISODES)
    selected = random.sample(candidates, k=min(count, len(candidates)))
    return [dict(item) for item in selected], "curated"
