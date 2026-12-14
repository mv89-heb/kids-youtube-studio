# kids-youtube-studio

אפליקציית Web מבוססת FastAPI ליצירת סרטוני יוטיוב לילדים בעברית (3–5 דקות, 18–30 סצנות) ופרסום אוטומטי ל-YouTube, מוכנה לפריסה ב-GitHub וב-Render.

## יכולות עיקריות
- **סדרת "החבר הקטן" מובנית:** נעילת דמות קבועה באמצעות תמונת מאסטר (`assets/world_kids_character_master.jpg`) + 10 פרקי השקה לבחירה בלחיצה אחת וכפתור להצעת פרקים חדשים.
- **תסריט ו-Storyboard בעברית:** Structured Output עם Pydantic דרך `google-genai` (`gemini-4-hydrogen` עם Fallback אוטומטי ל-`gemini-3.5-flash-lite` ול-`gemini-2.5-flash` במקרה של שגיאת הרשאה או זמינות).
- **איורי 16:9 עם עקביות דמות:** שימוש ב-`assets/world_kids_character_master.jpg` כרפרנס קבוע במצב סדרה דרך `gemini-3.1-flash-lite-image`, עם Fallback אוטומטי ל-Pollinations במקרה של שגיאת מכסה/תשלום (`402`/`429`).
- **קריינות בעברית:** `edge-tts` בקולות `he-IL-HilaNeural` ו-`he-IL-AvriNeural` עם מדידת אורך מדויקת דרך `ffprobe`.
- **עריכת וידאו ב-FFmpeg:** קליפים באיכות `720p` (`1280x720`) ב-`24fps` באורך הקריינות + `0.45` שניות, תנועת מצלמה עדינה (`zoompan` לסירוגין Zoom-In / Zoom-Out), איחוד ב-`concat`, ומיקס נעימת ערש רגועה ללא זכויות יוצרים (`assets/bg_music.mp3`) בעוצמה `volume=0.10`.
- **פרסום ליוטיוב:** Resumable Upload דרך פרויקט Google Cloud ייעודי להעלאה בלבד, שמזהה הפרויקט שלו מתחיל ב-`mfk110-`, עם `selfDeclaredMadeForKids: true` וקטגוריה 27. פרטי OAuth נפרדים מהסטודיו.
- **הגנת זכויות:** כל העלאה חסומה עד שקובץ `assets/content_rights_manifest.json` כולל אישור מפורש, ספקים, רישיונות וקישורי ראיות עבור יצירת התמונות והקריינות.
- **פרסום ציבורי:** מושבת כברירת מחדל באמצעות `AUTO_PUBLISH_ENABLED=false`; אין אפשרות לעקוף את שער זכויות היוצרים דרך ה-API.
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

## הפקת פרטי OAuth ייעודיים ל-YouTube Upload
ב-Windows PowerShell:
```powershell
python scripts/get_youtube_token.py client_secrets.json
```
הסקריפט מציג את שלושת משתני ה-OAuth תחת התחילית `YOUTUBE_UPLOAD_`. יש להגדיר בנפרד את `YOUTUBE_UPLOAD_PROJECT_ID` לפי מזהה פרויקט Google Cloud הייעודי להעלאות (חייב להתחיל ב-`mfk110-`). אין להעתיק את הערכים לצ'אט.

## משתני סביבה נדרשים ב-Render

**חובה להפעלה:**
- `STUDIO_ACCESS_PASSWORD` — סיסמת מנהל לסטודיו.
- `GEMINI_API_KEY` — מפתח Gemini.
- `YOUTUBE_UPLOAD_PROJECT_ID` — מזהה פרויקט Google Cloud ייעודי, מתחיל ב-`mfk110-`.
- `YOUTUBE_UPLOAD_CLIENT_ID` — OAuth Client ID של פרויקט ההעלאות.
- `YOUTUBE_UPLOAD_CLIENT_SECRET` — OAuth Client Secret.
- `YOUTUBE_UPLOAD_REFRESH_TOKEN` — Refresh Token עם הרשאת `youtube.upload`.

**הגדרות מערכת ואוטומציה:**
- `PORT` — ברירת מחדל `10000`.
- `GEMINI_TEXT_MODEL` — ברירת מחדל `gemini-4-hydrogen`.
- `GEMINI_IMAGE_MODEL` — ברירת מחדל `gemini-3.1-flash-lite-image`.
- `DATABASE_URL` — נדרש לאוטומציה עמידה.
- `AUTOMATION_WEBHOOK_TOKEN` — טוקן לאימות נקודת האוטומציה.
- `AUTOMATION_ENABLED` — הפעלת נקודת האוטומציה; ברירת מחדל `true` בקובץ Render.
- `AUTO_UPLOAD_ENABLED` — מאפשר העלאה אוטומטית לאחר שכל שערי הבדיקה עברו; ברירת מחדל `true` בקובץ Render.
- `AUTO_UPLOAD_PRIVACY_STATUS` — ברירת מחדל `private`.
- `AUTO_PUBLISH_ENABLED` — פרסום ציבורי; חייב להישאר `false` עד אישור מפורש.
- `CONTENT_RIGHTS_MANIFEST_PATH` — ברירת מחדל `assets/content_rights_manifest.json`.
- `BG_MUSIC_LICENSE_CONFIRMED` — חייב להישאר `false` עד שיש רישיון מוזיקה מתועד.

**אופציונליים עם ברירות מחדל בקוד:**
- `EXPORT_DIR`, `WORK_TMP_DIR`, `POLLINATIONS_API_KEY`, `FFMPEG_BIN`, `FFPROBE_BIN`.

אין צורך להגדיר משתנים ישנים בשם `YOUTUBE_CLIENT_ID`, `YOUTUBE_CLIENT_SECRET` או `YOUTUBE_REFRESH_TOKEN`; מנגנון ההעלאה קורא רק את שמות `YOUTUBE_UPLOAD_*`.


## מדיניות העלאה לערוץ ילדים

הסטודיו הוא סביבת ניהול ליוצר מבוגר בלבד. פעולות כתיבה ב-YouTube Data API מתבצעות דרך פרויקט Upload נפרד, אישי לבעל הערוץ, שמזהה פרויקט Google Cloud שלו מתחיל ב-`mfk110-`. אין להשתמש בפרויקט ה-API של ממשק הסטודיו לצורך העלאות. כל סרטון שמיועד לילדים מסומן `selfDeclaredMadeForKids: true`.

לפני כל העלאה נדרש קובץ זכויות תקין בנתיב `CONTENT_RIGHTS_MANIFEST_PATH`. הקובץ חייב לכלול אישור בעלים, תאריך בדיקה, ספקים, שמות רישיונות וקישורי ראיות עבור תמונות וקריינות. אין ליצור אישור או ראיה באופן אוטומטי. פרסום ציבורי חסום עד להפעלה מפורשת של `AUTO_PUBLISH_ENABLED=true` לאחר בדיקות הבעלים.


## Rights and audio defaults

No background music is included in the new channel build until a rights-verified track is supplied. Add the exact approved track and set `BG_MUSIC_LICENSE_CONFIRMED=true` only after its commercial-use license is documented in the rights manifest. The initial rights manifest intentionally blocks all uploads until the owner completes a documented review.
