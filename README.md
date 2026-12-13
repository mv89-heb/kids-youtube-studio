# kids-youtube-studio

אפליקציית Web מבוססת FastAPI ליצירת סרטוני יוטיוב לילדים בעברית (3–5 דקות, 18–30 סצנות) ופרסום אוטומטי ל-YouTube, מוכנה לפריסה ב-GitHub וב-Render.

## יכולות עיקריות
- **סדרת "נומי הדובון" מובנית:** נעילת דמות קבועה באמצעות תמונת מאסטר (`assets/numi_master_ref.jpg`) + 10 פרקי השקה לבחירה בלחיצה אחת וכפתור להצעת פרקים חדשים.
- **תסריט ו-Storyboard בעברית:** Structured Output עם Pydantic דרך `google-genai` (`gemini-4-hydrogen` עם Fallback אוטומטי ל-`gemini-3.5-flash-lite` ול-`gemini-2.5-flash` במקרה של שגיאת הרשאה או זמינות).
- **איורי 16:9 עם עקביות דמות:** שימוש ב-`assets/numi_master_ref.jpg` כרפרנס קבוע במצב סדרה דרך `gemini-3.1-flash-lite-image`, עם Fallback אוטומטי ל-Pollinations במקרה של שגיאת מכסה/תשלום (`402`/`429`).
- **קריינות בעברית:** `edge-tts` בקולות `he-IL-HilaNeural` ו-`he-IL-AvriNeural` עם מדידת אורך מדויקת דרך `ffprobe`.
- **עריכת וידאו ב-FFmpeg:** קליפים באיכות `720p` (`1280x720`) ב-`24fps` באורך הקריינות + `0.45` שניות, תנועת מצלמה עדינה (`zoompan` לסירוגין Zoom-In / Zoom-Out), איחוד ב-`concat`, ומיקס נעימת ערש רגועה ללא זכויות יוצרים (`assets/bg_music.mp3`) בעוצמה `volume=0.10`.
- **פרסום ליוטיוב:** Resumable Upload ב-YouTube Data API v3 עם `selfDeclaredMadeForKids: True`, `categoryId: "27"` והעלאת Thumbnail מוגנת ב-`try/except`.
- **ניקוי דיסק קשיח:** כל קובצי העבודה נשמרים תחת `/tmp/{job_id}` ונמחקים אוטומטית בבלוק `finally`.
- **הורדת תוצר:** קובץ MP4 זמין להורדה מאובטחת עד 12 שעות, עד 3 קבצים לכל היותר. הקבצים זמניים ונמחקים באתחול/פריסה של Render Free.

## אבטחת גישה
- ממשק הניהול וכל נתיבי ה-API הפרטיים מוגנים ב-HTTP Basic Auth.
- יש להגדיר ב-Render את הסוד `STUDIO_ACCESS_PASSWORD`. שם המשתמש הוא `admin`.
- אם הסוד חסר, הסטודיו ננעל ומחזיר `503` במקום להיחשף ללא הגנה.
- `/health` נשאר ציבורי לבדיקת Render ואינו חושף מצב או שמות של סודות.
- תיעוד OpenAPI/Swagger הציבורי מושבת.
- מתבצעת הפקה אחת בכל פעם כדי להגן על הזיכרון והמשאבים של מופע Free יחיד.

## הרצה מקומית
```powershell
python -m venv .venv
.venv\\Scripts\\Activate.ps1
pip install -r requirements-dev.txt
$env:STUDIO_ACCESS_PASSWORD = "בחר-סיסמה-חזקה-מקומית"
uvicorn app.main:app --host 0.0.0.0 --port 10000
```

## בדיקות
```powershell
pytest -q
docker build -t kids-youtube-studio .
```

היסטוריית משימות נשמרת בזיכרון התהליך בלבד כרגע. הפעלה מחדש או פריסה חדשה מאפסות אותה; תור עמיד דורש מסד נתונים/שירות תורים חיצוני שלא נוצר כחלק מהתיקון הזה.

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
