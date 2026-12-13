# kids-youtube-studio

אפליקציית Web מבוססת FastAPI ליצירת סרטוני יוטיוב לילדים בעברית (3–5 דקות, 18–30 סצנות) ופרסום אוטומטי ל-YouTube, מוכנה לפריסה ב-GitHub וב-Render.

## יכולות עיקריות
- **תסריט ו-Storyboard בעברית:** Structured Output עם Pydantic דרך `google-genai` (`gemini-4-hydrogen`, ניתן להגדרה דרך `GEMINI_TEXT_MODEL`).
- **איורי 16:9 עם עקביות דמות:** הפקת `character_ref.jpg` תחילה ושימוש בה כרפרנס לכל סצנה דרך `gemini-3.1-flash-lite-image`, עם Fallback אוטומטי ל-Pollinations במקרה של שגיאת מכסה/תשלום (`402`/`429`).
- **קריינות בעברית:** `edge-tts` בקולות `he-IL-HilaNeural` ו-`he-IL-AvriNeural` עם מדידת אורך מדויקת דרך `ffprobe`.
- **עריכת וידאו ב-FFmpeg:** קליפים באיכות `720p` (`1280x720`) ב-`24fps` באורך הקריינות + `0.45` שניות, תנועת מצלמה עדינה (`zoompan` לסירוגין Zoom-In / Zoom-Out), איחוד ב-`concat`, ומיקס מוזיקת רקע (`volume=0.10`) אם קיים `assets/bg_music.mp3`.
- **פרסום ליוטיוב:** Resumable Upload ב-YouTube Data API v3 עם `selfDeclaredMadeForKids: True`, `categoryId: "27"` והעלאת Thumbnail מוגנת ב-`try/except`.
- **ניקוי דיסק קשיח:** כל הקבצים הזמניים נשמרים תחת `/tmp/{job_id}` ונמחקים אוטומטית בבלוק `finally`.

## הרצה מקומית
```bash
python -m venv .venv
.venv\Scripts\activate  # Windows
pip install -r requirements.txt
uvicorn app.main:app --host 0.0.0.0 --port 10000
```

## הפקת `YOUTUBE_REFRESH_TOKEN` ל-Render
```bash
python scripts/get_youtube_token.py client_secrets.json
```

## משתני סביבה נדרשים (Render / מקומי)
- `GEMINI_API_KEY`
- `YOUTUBE_CLIENT_ID`
- `YOUTUBE_CLIENT_SECRET`
- `YOUTUBE_REFRESH_TOKEN`
- `GEMINI_TEXT_MODEL` (אופציונלי, ברירת מחדל: `gemini-4-hydrogen`)
- `GEMINI_IMAGE_MODEL` (אופציונלי, ברירת מחדל: `gemini-3.1-flash-lite-image`)
