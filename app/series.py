"""Original series identity and curated episode ideas for עולם הקטנטנים."""
from __future__ import annotations
import logging, os, random
from typing import Literal
from google import genai
from pydantic import BaseModel, Field
logger = logging.getLogger(__name__)
SERIES_NAME_HE = "עולם הקטנטנים"
SERIES_TAGLINE_HE = "סיפורים מקוריים, רגשות והרגלים טובים לילדים בגילאי 3–6"
CHARACTER_LABEL_HE = "החבר הקטן"
CHARACTER_ANCHOR_EN = ("An original small friendly sky-blue rounded woodland creature with two short leaf-shaped ears, warm amber eyes, three tiny freckles on each cheek, a soft cream belly, and a coral-orange scarf with exactly three small ivory dots. Distinct silhouette and original proportions, gentle curious expression, soft tactile 3D storybook illustration, warm natural light, calm low-stimulation palette. Do not resemble or reference any existing copyrighted character, franchise, studio style, mascot, artist, or trademark.")
CHARACTER_ANCHOR_2D_TV_EN = (
    "Clean modern 2D animated children's television series background style: warm painterly gouache textures, "
    "soft sunlight, crisp rounded shapes, harmonious pastel-bright colors, cozy living-world depth with open "
    "foreground floor space for 2D rigged characters. Original art direction only; do not resemble or reference "
    "any existing copyrighted character, franchise, show, studio, or trademark."
)

# Original multi-character cast for living dialogue episodes (mapped to Gemini 3.8 TTS voices)
CAST_MEMBERS: dict[str, dict[str, str]] = {
    "hero": {
        "name_he": "החבר הקטן",
        "voice": "Leda",
        "base_style": "cheerful, curious, expressive young Hebrew child character, natural playful rhythm",
    },
    "mom": {
        "name_he": "אמא",
        "voice": "Sulafat",
        "base_style": "warm, loving, patient Hebrew mother character, gentle and reassuring tone",
    },
    "dad": {
        "name_he": "אבא",
        "voice": "Achird",
        "base_style": "playful, warm, encouraging Hebrew father character, friendly humorous energy",
    },
    "friend": {
        "name_he": "נועה",
        "voice": "Vindemiatrix",
        "base_style": "sweet, imaginative, friendly young Hebrew kid character, bright and gentle tone",
    },
    "grandma": {
        "name_he": "סבתא",
        "voice": "Vindemiatrix",
        "base_style": "warm, wise, tender Hebrew grandmother character, unhurried affectionate rhythm",
    },
    "guide": {
        "name_he": "הגננת",
        "voice": "Sulafat",
        "base_style": "kind, calm, encouraging Hebrew kindergarten teacher or friendly doctor, clear reassuring tone",
    },
    "narrator": {
        "name_he": "מספר",
        "voice": "Sulafat",
        "base_style": "warm, engaging Hebrew children's TV storyteller, crisp clear pacing",
    },
}


def get_cast_voice(speaker: str, fallback_voice: str = "Sulafat") -> str:
    """Return the dedicated Gemini 3.8 TTS voice for a cast member."""
    member = CAST_MEMBERS.get((speaker or "").strip().lower())
    if member:
        return member["voice"]
    return fallback_voice


def get_cast_speech_style(speaker: str, emotion: str = "happy") -> str:
    """Build a dynamic Gemini 3.8 TTS speech_metadata style string for a speaker + emotion."""
    member = CAST_MEMBERS.get((speaker or "").strip().lower(), CAST_MEMBERS["narrator"])
    emotion_hints = {
        "happy": "smiling, warm, upbeat delivery",
        "curious": "inquisitive, wonder-filled, slightly lifted intonation",
        "excited": "bright, enthusiastic, joyful energy without shouting",
        "surprised": "gentle playful gasp and delighted surprise",
        "sad": "soft, tender, empathetic, slightly slower pace",
        "calm": "steady, soothing, reassuring warmth",
        "sleepy": "whisper-soft, dreamy, unhurried lullaby rhythm",
        "laughing": "lighthearted, giggly, warm amused delivery",
    }
    hint = emotion_hints.get((emotion or "happy").strip().lower(), emotion_hints["happy"])
    return f"{member['base_style']}; {hint}"
class EpisodeIdea(BaseModel):
    episode_number: int = Field(default=1, ge=1)
    title: str = Field(description="Short original Hebrew episode title for עולם הקטנטנים.")
    topic: str = Field(description="Full Hebrew story topic prompt.")
    category: str = Field(description="Short Hebrew category badge.")
    target_age: Literal["3-5", "4-6", "5-8"] = Field(default="4-6")
    duration_minutes: int = Field(default=4, ge=3, le=5)
    voice: Literal[
        "Sulafat",
        "Vindemiatrix",
        "Achird",
        "Leda",
        "he-IL-HilaNeural",
        "he-IL-AvriNeural",
    ] = Field(default="Sulafat")
class EpisodeIdeaList(BaseModel):
    episodes: list[EpisodeIdea] = Field(min_length=3, max_length=6)
LAUNCH_EPISODES = [
 {"episode_number":1,"title":"החבר הקטן ופחד החושך","topic":"חבר קטן וסקרן מגלה איך אור הירח והכוכבים עוזרים לו להרגיש בטוח בלילה.","category":"לפני השינה","target_age":"3-5","duration_minutes":4,"voice":"Vindemiatrix"},
 {"episode_number":2,"title":"לומדים לשתף במשחק","topic":"חבר קטן לומד לחלוק צעצוע אהוב עם חברים ומגלה שמשחק משותף מהנה יותר.","category":"חברות וערכים","target_age":"4-6","duration_minutes":4,"voice":"Sulafat"},
 {"episode_number":3,"title":"משימת צחצוח השיניים","topic":"חבר קטן הופך את צחצוח השיניים למשחק בוקר נעים ולומד לשמור על היגיינת הפה.","category":"הרגלים","target_age":"3-5","duration_minutes":4,"voice":"Sulafat"},
 {"episode_number":4,"title":"מה עושים כשכועסים?","topic":"מגדל קוביות נופל וחבר קטן לומד לזהות כעס, לעצור, לנשום ולבקש עזרה.","category":"רגשות","target_age":"4-6","duration_minutes":4,"voice":"Sulafat"},
 {"episode_number":5,"title":"היום הראשון בגן","topic":"חבר קטן מתכונן ליום הראשון בגן, נפרד מההורים ברוגע ומכיר חברים חדשים.","category":"גן וחברים","target_age":"3-5","duration_minutes":4,"voice":"Sulafat"},
 {"episode_number":6,"title":"האח הקטן שהגיע הביתה","topic":"חבר קטן מתמודד עם שינוי במשפחה אחרי שתינוק חדש מגיע ולומד שגם לו יש מקום ואהבה.","category":"משפחה","target_age":"4-6","duration_minutes":4,"voice":"Sulafat"},
 {"episode_number":7,"title":"מסדרים את החדר ביחד","topic":"חבר קטן מסדר צעצועים בדרך משחקית ומגלה איך סדר עוזר למצוא דברים ולנוח.","category":"הרגלים","target_age":"3-5","duration_minutes":4,"voice":"Sulafat"},
 {"episode_number":8,"title":"לילה טוב, חלומות טובים","topic":"סיפור הרדמה איטי על ענן רך, נשימות רגועות והכנה נעימה לשינה.","category":"לפני השינה","target_age":"3-5","duration_minutes":5,"voice":"Vindemiatrix"},
 {"episode_number":9,"title":"ביקור ראשון אצל רופא השיניים","topic":"חבר קטן מגיע לבדיקה אצל רופא שיניים ידידותי ומגלה איך מתכוננים לביקור.","category":"אומץ וביטחון","target_age":"4-6","duration_minutes":4,"voice":"Sulafat"},
 {"episode_number":10,"title":"מסע קטן בעולם הצבעים","topic":"חבר קטן יוצא למסע שבו הוא מזהה צבעים, צורות וחפצים בטבע.","category":"למידה","target_age":"3-5","duration_minutes":4,"voice":"Leda"},
]
BONUS_CURATED_EPISODES = [
 {"episode_number":11,"title":"רעמים וגשם בחלון","topic":"חבר קטן שומע רעמים וגשם ולומד דרכים נעימות להירגע כשמזג האוויר רועש.","category":"עונות ורוגע","target_age":"3-5","duration_minutes":4,"voice":"Vindemiatrix"},
 {"episode_number":12,"title":"קשת של פירות וירקות","topic":"חבר קטן טועם פירות וירקות בצבעים שונים ולומד על גיוון באוכל.","category":"תזונה","target_age":"4-6","duration_minutes":4,"voice":"Sulafat"},
 {"episode_number":13,"title":"לומדים לחכות בתור","topic":"חבר קטן מחכה לתור במגלשה ומגלה משחקים קטנים שעוזרים בסבלנות.","category":"רגשות","target_age":"4-6","duration_minutes":4,"voice":"Sulafat"},
 {"episode_number":14,"title":"מילים טובות שעושות טוב","topic":"חבר קטן מגלה איך בבקשה, תודה וסליחה עוזרות לחברות.","category":"חברות וערכים","target_age":"3-5","duration_minutes":4,"voice":"Sulafat"},
 {"episode_number":15,"title":"אור קטן של חנוכה","topic":"חבר קטן חוגג חנוכה עם המשפחה ולומד על אור, מסורת וזמן משותף.","category":"חגים","target_age":"4-6","duration_minutes":4,"voice":"Sulafat"},
 {"episode_number":16,"title":"לבקש עזרה זה אמיץ","topic":"חבר קטן מתקשה לשרוך נעליים ומגלה שלבקש עזרה הוא מעשה אמיץ.","category":"אומץ וביטחון","target_age":"4-6","duration_minutes":4,"voice":"Sulafat"},
 {"episode_number":17,"title":"אמבטיית בועות רגועה","topic":"חבר קטן נהנה משגרת ערב נעימה ולומד על ניקיון ובטיחות באמבטיה.","category":"הרגלים","target_age":"3-5","duration_minutes":4,"voice":"Vindemiatrix"},
 {"episode_number":18,"title":"שותלים פרח קטן","topic":"חבר קטן שותל זרע, משקה אותו בסבלנות ולומד לשמור על הטבע.","category":"טבע ומדע","target_age":"4-6","duration_minutes":4,"voice":"Achird"},
]
def suggest_new_episodes(count: int = 5, existing_titles: list[str] | None = None) -> tuple[list[dict], Literal["gemini", "curated"]]:
    """Generate original Hebrew episode ideas with curated fallback."""
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    excluded = set(existing_titles or [])
    if api_key:
        primary = os.getenv("GEMINI_TEXT_MODEL", "gemini-4-hydrogen").strip() or "gemini-4-hydrogen"
        models = list(dict.fromkeys([primary, "gemini-3.5-flash-lite", "gemini-3.1-flash-lite"]))
        client = genai.Client(api_key=api_key)
        prompt = f"צור בדיוק {count} רעיונות מקוריים לערוץ {SERIES_NAME_HE}. אל תחזור על: {sorted(excluded)}. השתמש בדמות מקורית בלבד; אין לחקות דמויות, מותגים או זיכיונות. החזר JSON לפי הסכמה."
        for model in models:
            try:
                response = client.interactions.create(model=model, input=prompt, response_format={"type":"text","mime_type":"application/json","schema":EpisodeIdeaList.model_json_schema()})
                raw = getattr(response, "output_text", None)
                if raw:
                    parsed = EpisodeIdeaList.model_validate_json(raw)
                    items = [episode.model_dump() for episode in parsed.episodes[:count]]
                    for index, episode in enumerate(items, start=11): episode["episode_number"] = index
                    return items, "gemini"
            except Exception as exc:
                logger.warning("Gemini episode suggestion with %s failed: %s", model, exc)
    candidates = [item for item in BONUS_CURATED_EPISODES if item["title"] not in excluded]
    if len(candidates) < count: candidates = list(BONUS_CURATED_EPISODES)
    return [dict(item) for item in random.sample(candidates, k=min(count, len(candidates)))], "curated"
