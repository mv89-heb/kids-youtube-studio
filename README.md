# kids-youtube-studio

## הפקה קולנועית

התנועה הקולנועית מופעלת כברירת מחדל. לאחר בחירת נושא, התסריט מגדיר לכל סצנה מוקד חזותי, הנחיות רציפות, תנועת מצלמה ותזמון צלילים. הדמויות, הדיאלוגים, הקריינות, הכתוביות, התמונות הממוזערות, הסרטונים הקצרים ואפשרויות הפרסום נשארים זמינים.

המעברים מחברים תמונה בתנועה ושומרים על תזמון הדיבור. אפשר לכבות את התנועה הקולנועית בטופס או באמצעות `cinematic_motion: false` ב־API. גם הרכבת ערכות הנפשה משתמשת במעברים חזותיים.

הדפים המוגנים `/cinematic-transitions` ו־`/cinematic-story` מציגים הדגמה של עולם השלג, מעבר דרך מסכים וסיפור גולל. ההדגמה נפרדת מהפקת הפרקים לפי נושא. מקורות תצלומי המסכים מתועדים ב־`assets/cinematic/sources.json`.

אפליקציית Web מבוססת FastAPI ליצירת סרטוני יוטיוב לילדים בעברית (3–5 דקות, 18–30 סצנות) ופרסום אוטומטי ל-YouTube, מוכנה לפריסה ב-GitHub וב-Render.

## יכולות עיקריות
- **סדרת "החבר הקטן" מובנית:** נעילת דמות קבועה באמצעות תמונת מאסטר (`assets/world_kids_character_master.jpg`) + 10 פרקי השקה לבחירה בלחיצה אחת וכפתור להצעת פרקים חדשים.
- **תסריט ו-Storyboard בעברית:** Structured Output עם Pydantic דרך `google-genai` (מודל יחיד שמוגדר ב-`GEMINI_TEXT_MODEL`, ורק לאחר אימות מכסה חינמית לחשבון ולמודל המדויק. אין מעבר אוטומטי למודל אחר).
- **איורי 16:9 עם עקביות דמות:** שימוש ב-`assets/world_kids_character_master.jpg` כרפרנס קבוע במצב סדרה דרך מודל Gemini יחיד שאומת כ-$0. אין Fallback אוטומטי ל-Pollinations; הוא חסום עד לאימות מכסה נפרדת.
- **קריינות בעברית:** Gemini 3.8 TTS (מודל TTS יחיד שאומת כ-$0, ללא מעבר אוטומטי למודל אחר) דרך `google-genai` Interactions API בקולות `Sulafat`, `Vindemiatrix`, `Achird`, `Leda`, עם מדידת אורך מדויקת דרך `ffprobe`.
- **עריכת וידאו ב-FFmpeg:** קליפים באיכות `720p` (`1280x720`) ב-`24fps` באורך הקריינות + `0.45` שניות, תנועת מצלמה עדינה (`zoompan` לסירוגין Zoom-In / Zoom-Out, מותאם לזיכרון Render Free), איחוד ב-`concat`, ומיקס מוזיקת רקע מאומתת רישיון (`assets/bg_music.mp3`) רק כאשר `BG_MUSIC_LICENSE_CONFIRMED=true`.
- **פרסום ליוטיוב:** Resumable Upload דרך פרויקט Google Cloud ייעודי להעלאה בלבד, שמזהה הפרויקט שלו מתחיל ב-`mfk110-`, עם `selfDeclaredMadeForKids: true` וקטגוריה 27. פרטי OAuth נפרדים מהסטודיו.
- **הגנת זכויות:** כל העלאה חסומה עד שקובץ `assets/content_rights_manifest.json` כולל אישור מפורש, ספקים, רישיונות וקישורי ראיות עבור יצירת התמונות והקריינות.
- **פרסום ציבורי:** מושבת כברירת מחדל באמצעות `AUTO_PUBLISH_ENABLED=false`; אין אפשרות לעקוף את שער זכויות היוצרים דרך ה-API.
- **ניקוי דיסק קשיח:** כל קובצי העבודה נשמרים תחת `/tmp/{job_id}` ונמחקים אוטומטית בבלוק `finally`.
- **הורדת תוצר:** קובץ MP4 זמין להורדה מאובטחת עד 12 שעות, עד 3 קבצים לכל היותר. הקבצים זמניים ונמחקים באתחול/פריסה של Render Free.

## AI Video Hub — מרכז מנועי וידאו

המסך המוגן `/video-hub` מציג קטלוג ספקי וידאו, מודלים פתוחים, כלי אנימציה והרכבה. הקטלוג מפריד בין API, כלים מקומיים, כלים ידניים וכלי עזר. סטטוס של ספק אינו אישור לשימוש: ספק לא מאומת נשאר חסום.

## Hybrid video generation on Kaggle

הפקת הווידאו מחולקת לפי סוג הסצנה, ולא נשענת על מודל יחיד:

- **סצנות דמות (`character_action`):** LTX-Video Image-to-Video מקבל את תמונת המאסטר של הדמות ואת פרומפט התנועה.
- **שוטי אווירה (`environment_broll`):** CogVideoX-2B Text-to-Video מיועד לשוטי טבע, חפצים וסביבה ללא דמויות, ורק ב-GPU מסוג Ampere ומעלה עם לפחות 14GB VRAM. Kaggle T4 הוא Turing (compute capability 7.5), ולכן גם עם INT8 הוא מנותב ל-LTX; אין להציג אותו כתמיכה מאומתת ב-CogVideoX.
- **רציפות וזכויות:** ברירת המחדל `KAGGLE_IMAGE_PROVIDER=local_reuse` אינה קוראת לשום Image API: סצנות דמות מקבלות keyframe מתמונת המאסטר, וסצנות אווירה מקבלות רקע מאויר פרוצדורלי. מצב `external` הוא opt-in בלבד; Pollinations נבדק ראשון ו-Gemini מותר רק כמוצא אחרון עם הוכחת $0.
- **Audit:** ה-Kaggle kernel שומר `video_manifest.json` עם המודל שבוצע בפועל לכל סצנה.
- **קריינות ללא Gemini:** `KAGGLE_TTS_PROVIDER=piper-he-noa` מפיק WAV בעברית מקומית. קול Noa מבוסס על [thewh1teagle/piper-he-noa](https://huggingface.co/thewh1teagle/piper-he-noa), ברישיון CC BY 4.0; יש להוסיף ייחוס מתאים לפני פרסום.
- **תסריט מוכן:** `assets/episodes/moonlit_meadow_3_scene_smoke_test.json` הוא ברירת המחדל לבדיקת עשן של שלוש סצנות (LTX, ו-CogVideoX רק ב-GPU תואם Ampere ומעלה; ב-T4 כל הסצנות חוזרות ל-LTX). `assets/episodes/moonlit_meadow_18_scene.json` הוא גרסת הפרק המלא בן 18 סצנות. שני המסלולים אינם דורשים Gemini Text או `GEMINI_API_KEY`. כאשר אין מכסת תמונות חינמית, המערכת משתמשת מחדש בתמונת המאסטר ואינה שולחת בקשת Gemini Image.
- **הגנת פרסום:** `AUTO_PUBLISH_ENABLED=false` ו-`auto_upload=false` נשארים ברירת המחדל; manifest הזכויות עדיין חוסם העלאה עד בדיקת בעלים.

ב-GitHub Actions → **Kaggle Free GPU Animated Episode** אפשר לבחור `hybrid`, `ltx` או `cogvideox`. ברירת המחדל היא `hybrid`. CogVideoX-2B מפיק קליפים של כ-6 שניות, 8fps, 720×480, ומקבל פרומפטים באנגלית בלבד. המודל ברישיון Apache 2.0. הוא עדיין דורש benchmark בחשבון Kaggle בפועל; סטטוס הקוד אינו הוכחה שהמכסה או זמן הריצה זמינים.

הפקת הפרקים מיועדת לרוץ מתוך GitHub Actions בלבד; אין צורך בהתקנה או בהפעלה מהמחשב המקומי. אם GitHub אינו מקצה Runner, יש לפתור את בעיית הקצאת ה-Runner לפני הפעלת ההפקה.

הערה: LTX-2.5 ו-Wan 2.2 TI2V-5B אינם מוגדרים כרגע למסלול Kaggle Free: הם דורשים משאבים גדולים יותר מהמסלול הקיים. אין להוריד או להפעיל אותם אוטומטית.


- `GET /api/video-hub/providers` — קטלוג ספקים וסטטוסי מדיניות (דורש הזדהות).
- `POST /api/video-hub/preflight` — בדיקת מדיניות בלבד. השרת אינו מקבל הצהרות מכסה או רישיון מהדפדפן.
- `POST /api/video-hub/plan` — תכנון פרק עד 30 דקות בחלוקה לסצנות ולמקטעים של עד 5 דקות. התכנון אינו מפעיל יצירת מדיה; כאשר `DATABASE_URL` מוגדר, התוכנית והסצנות נשמרות באופן idempotent עם `Idempotency-Key`.
- `GET /api/video-hub/jobs/{job_id}` — קריאת התוכנית ומצב כל סצנה שנשמרו.
- `app/video_hub_store.py` — אחסון Postgres עמיד לתוכניות ולסצנות, נעילות claim אטומיות, heartbeat, hashes ואיסור retry אוטומטי של תוצאות ספק לא ידועות.

**הגנת תקציב:** התקרה היא $0. ספק לא יופעל ללא מתאם מתאים, מכסה עדכנית ממקור שרת מהימן, עלות אפס ואישור רישיון. קרדיטים באתר אינם קרדיטים ל-API. אין ניסיונות בתשלום או Fallback בתשלום. נתב LTX/CogVideoX כבר משולב ב-Kaggle workflow אך ממתין ל-benchmark בחשבון; יתר ספקי הווידאו נשארים חסומים עד אימות והטמעת מתאמים.

הרחבת התכנון ל-30 דקות אינה אומרת שמנוע הרינדור הקיים כבר מסוגל להפיק פרק כזה. שכבת האחסון וה-heartbeat קיימות, אך עדיין אין worker שמחבר אותן לביצוע יצירת המדיה. נדרש להוסיף ולבדוק worker, ביצוע במקטעים, חידוש לאחר כשל, סנכרון אודיו ורציפות דמויות לפני הפקת פרקים ארוכים בפועל.

## אימות מכסות לפני יצירת מדיה

הפקת טקסט, תמונות, קריינות, מוזיקה ווידאו דרך ספק חיצוני חסומה כברירת מחדל עד לאימות מכסה חינמית בחשבון. עצם קיומו של `GEMINI_API_KEY` אינו אישור שהפעולה חינמית. Fallback אוטומטי למודל אחר או לספק אחר מושבת כדי למנוע חיוב או צריכת מכסה לא מתוכננת.

כדי למנוע עשרות משתני סביבה, המערכת תומכת במשתנה יחיד `MEDIA_FREE_QUOTA_EVIDENCE_JSON` ב-Render וב-GitHub Secret באותו שם. הוא מכיל רשומות נפרדות לפי ספק/פעולה חינמית: `GEMINI_TEXT`, `GEMINI_TTS`, `POLLINATIONS_IMAGE`, `KAGGLE_GPU`, `GITHUB_ACTIONS`. תמונות Gemini, Lyria ו־Gemini Omni בתשלום בלבד וחסומים קבוע בקוד במסלול $0; ראיות מכסה או דגלים אינם יכולים להפעיל אותם. אפשר להשאיר ספק ללא רשומה — הוא יישאר חסום. גם משתנים נפרדים לפי קידומת נתמכים לצורך תאימות.

מבנה לדוגמה בלבד (המספרים והתאריך אינם נתוני חשבון אמיתיים ואין להעתיק אותם כאישור):
```json
{
  "GEMINI_TEXT": {
    "verified": true,
    "remaining_units": 10,
    "cost_usd": 0,
    "checked_at": "2026-12-22T14:00:00Z",
    "source": "https://aistudio.google.com/",
    "models": ["gemini-4-hydrogen"]
  },
  "GITHUB_ACTIONS": {
    "verified": true,
    "remaining_units": 100,
    "cost_usd": 0,
    "checked_at": "2026-12-22T14:00:00Z",
    "source": "https://github.com/settings/billing",
    "models": ["github-hosted-runners"]
  }
}
```

לכל רשומה נדרשים: `verified=true`, יתרה חיובית, `cost_usd=0`, `checked_at` בפורמט ISO-8601 UTC, קישור HTTPS לדומיין הרשמי של הספק, ורשימת `models` עם מזהה מדויק. בדיקת המכסה תקפה ל-30 דקות בלבד. אין להזין ערכים משוערים. אם אין דרך לאמת את המכסה והעלות בחשבון, משאירים את הרשומה חסרה והמערכת חוסמת את הפעולה.

זהו אישור תפעולי ידני המבוסס על בדיקת בעל החשבון, לא חיבור אוטומטי למערכת חיוב של הספק. לעולם אין להגדיר `VERIFIED=true` ללא ראיה ממשית. אין ניסיון חוזר אוטומטי לאחר בקשה שתוצאתה אינה ידועה.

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
- `YOUTUBE_UPLOAD_PROJECT_ID` (חייב להתחיל ב-`mfk110-`)
- `YOUTUBE_UPLOAD_CLIENT_ID`
- `YOUTUBE_UPLOAD_CLIENT_SECRET`
- `YOUTUBE_UPLOAD_REFRESH_TOKEN`
- `AUTO_PUBLISH_ENABLED` (ברירת מחדל `false`)
- `CONTENT_RIGHTS_MANIFEST_PATH` (ברירת מחדל: `assets/content_rights_manifest.json`)
- `GEMINI_TEXT_MODEL` (אופציונלי, ברירת מחדל: `gemini-4-hydrogen`)
- תמונות: Pollinations בלבד במסלול $0; תמונות Gemini חסומות קבוע.
- `GEMINI_TTS_MODEL` (אופציונלי, ברירת מחדל: `gemini-3.8-flash-lite-tts`)


## מדיניות העלאה לערוץ ילדים

הסטודיו הוא סביבת ניהול ליוצר מבוגר בלבד. פעולות כתיבה ב-YouTube Data API מתבצעות דרך פרויקט Upload נפרד, אישי לבעל הערוץ, שמזהה פרויקט Google Cloud שלו מתחיל ב-`mfk110-`. אין להשתמש בפרויקט ה-API של ממשק הסטודיו לצורך העלאות. כל סרטון שמיועד לילדים מסומן `selfDeclaredMadeForKids: true`.

לפני כל העלאה נדרש קובץ זכויות תקין בנתיב `CONTENT_RIGHTS_MANIFEST_PATH`. הקובץ חייב לכלול אישור בעלים, תאריך בדיקה, ספקים, שמות רישיונות וקישורי ראיות עבור תמונות וקריינות. אין ליצור אישור או ראיה באופן אוטומטי. פרסום ציבורי חסום עד להפעלה מפורשת של `AUTO_PUBLISH_ENABLED=true` לאחר בדיקות הבעלים.


## Rights and audio defaults

No background music is included in the new channel build until a rights-verified track is supplied. Add the exact approved track and set `BG_MUSIC_LICENSE_CONFIRMED=true` only after its commercial-use license is documented in the rights manifest. The initial rights manifest intentionally blocks all uploads until the owner completes a documented review.

## שני מצבי אנימציה אוטומטיים ב-\$0
1. **אנימציית דמות בשכבות + ליפ-סינק (`puppet_2d`, ברירת מחדל בסטודיו):** מרנדר ב-Render/CPU ללא צורך ב-GPU — דמות "החבר הקטן" מונפשת עם ליפ-סינק אמיתי לפי אודיו Gemini TTS, מצמוץ, הבעות פנים, ניצוצות מרחפים וכתוביות עברית RTL מתוזמנות מעל רקעים מאוירים.
2. **אנימציית AI 3D מלאה ב-\$0 דרך Kaggle Free GPU (30 שעות בשבוע):** זמין דרך GitHub Actions ב-`.github/workflows/kaggle-animated-episode.yml` + `scripts/run_kaggle_episode.py` + `kaggle/animate_episode.py` (מודל קוד פתוח `LTX-Video`). להפעלה יש להוסיף ב-GitHub Secrets את `GEMINI_API_KEY`, `KAGGLE_USERNAME` ו-`KAGGLE_KEY` ולהריץ את ה-workflow מ-Actions → **Kaggle Free GPU Animated Episode (\$0)**.

## HyperFrames בשרת Render

תמונת ה־Docker כוללת Node.js 22, FFmpeg, Chromium ו־HyperFrames 0.10.68, כך שרינדור בשרת אפשרי טכנית. עם זאת, Render Free מוגבל ל־512MB זיכרון: רינדור HyperFrames עם Chromium עלול להיכשל מחוסר זיכרון (OOM), במיוחד בסצנות ארוכות או ברזולוציה גבוהה. המסלול האמין לרינדור מלא נשאר GitHub Actions; בשרת יש להשתמש ברינדור קצר/קל בלבד ולצפות לכשל אפשרי.

## מנוע ראשי ומנועים מוקפאים (2026-12-24)

- **מנוע ראשי:** HyperFrames (רינדור HTML/CSS עם כתוביות RTL) ב־GitHub Actions, ו־FFmpeg להרכבה, מעברים ומאסטרינג בשרת.
- **מוקפאים (קוד נשמר, לא מפתחים):** Remotion, Kaggle GPU, cartoon/puppet כמסלולים עצמאיים — משמשים רק כרכיבים קיימים בתוך ה־pipeline.
- סיבה: ריבוי מנועים חופפים מקשה על תחזוקה ואיכות. שיפור חדש נכנס למנוע הראשי בלבד.

## ניטור ובדיקת פריסה

- `GET /health` — בדיקה ציבורית ל־Render (בלי מידע רגיש).
- `GET /health/details` — בדיקה מאומתת: זמינות ffmpeg/ffprobe/node/hyperframes/chromium וספירת jobs לפי סטטוס. חוסר בבינארי נרשם בלוג כ־warning.
- אחרי פריסה: לוודא `/health` מחזיר ok, ואז `/health/details` עם הזדהות. אין שירות ניטור חיצוני בתשלום.

## איכות וידאו (2026-12-24)

- קידוד H.264 ב־CRF 20 (במקום 23) ואודיו AAC ב־160k (במקום 128k) ב־pipeline — חד יותר, קובץ גדול יותר, בלי עלות נוספת.
- רזולוציה 720p/24fps נשארת כברירת מחדל בטוחה ל־Render Free; כתוביות עברית ניתנות להפעלה בממשק.
