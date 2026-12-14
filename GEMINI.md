# חוקי פרויקט — `kids-youtube-studio`

מסמך זה מגדיר את עקרונות העבודה המחייבים בפרויקט `kids-youtube-studio`. כל תוספת או שינוי בקוד חייבים לעמוד בכללים הבאים:

## 1. ממשק משתמש (UI) וחוויית משתמש
- הממשק כולו יהיה בעברית מלאה עם כיווניות ימין-לשמאל (`dir="rtl"`, `lang="he"`).
- עיצוב Dark Mode נקי, קריא ומודרני, עם היררכיה ויזואלית ברורה.
- כל התאריכים והשעות יוצגו בפורמט **24 שעות** (`HH:MM:SS` / `DD/MM/YYYY HH:MM`).
- אין להשתמש בחלונות קופצים מיותרים (`alert`, `confirm`, מודאלים מיותרים) — כל החיוויים, ההתקדמות והשגיאות יוצגו בצורה מוטמעת (inline) בדף.

## 2. ניהול זיכרון ודיסק קשיח (Render-Safe)
- כל קבצי העבודה הזמניים של ריצה (תמונת רפרנס, איורי סצנות, קובצי אודיו, קליפים ווידאו מאוחד) יישמרו אך ורק תחת תיקיית הריצה הייחודית `/tmp/{job_id}`.
- תיקיית `/tmp/{job_id}` תימחק אוטומטית בתוך בלוק `finally` בסיום הריצה — הן בהצלחה והן בכישלון — כדי למנוע התמלאות דיסק בסביבת Render.
- אין לשמור קבצי מדיה זמניים בתיקיית הפרויקט.

## 3. הפרדת סודות ואבטחה
- אין לשמור מפתחות API, סודות OAuth או Refresh Tokens בקוד המקור או ב-Git.
- כל הסודות ייקראו אך ורק דרך משתני סביבה:
  - `GEMINI_API_KEY`
  - `YOUTUBE_UPLOAD_PROJECT_ID` (מתחיל ב-`mfk110-`)
  - `YOUTUBE_UPLOAD_CLIENT_ID`
  - `YOUTUBE_UPLOAD_CLIENT_SECRET`
  - `YOUTUBE_UPLOAD_REFRESH_TOKEN`
- הקבצים `.env` ו-`client_secrets.json` מוחרגים תמיד ב-`.gitignore`.

## 4. מודלים ותאימות API
- הפקת תסריט ו-Storyboard באמצעות `google-genai` (Interactions API) עם Pydantic Structured Output (ברירת מחדל: `gemini-4-hydrogen`, Fallback: `gemini-3.5-flash-lite` / `gemini-3.1-flash-lite`, ניתן לשינוי דרך `GEMINI_TEXT_MODEL`).
- הפקת איורים 16:9 (`1280x720`) באמצעות `gemini-3.1-flash-lite-image` עם Fallback אוטומטי ל-Pollinations במקרה של שגיאת מכסה/תשלום (`402`/`429`) כדי לאפשר עבודה גם בעלות \$0.
- הפקת קריינות בעברית באמצעות Gemini 3.8 TTS (`gemini-3.8-flash-lite-tts` עם Fallback ל-`gemini-3.8-flash-tts`, ניתן לשינוי דרך `GEMINI_TTS_MODEL`) בקולות `Sulafat`, `Vindemiatrix`, `Achird`, `Leda`.
