# Worker להפקת תוכניות פרקים (AI Video Hub)

`app/video_hub_worker.py` הוא Worker עצמאי שמבצע את תוכניות הפרקים שנשמרות
ב־PostgreSQL דרך `app/video_hub_store.py` (פרק עד 30 דקות, מקטעים עד 5 דקות,
checkpoint לכל סצנה). עלות: **$0 בלבד** — אין ספקים בתשלום ואין executor
שמופעל כברירת מחדל.

## הרצה

נדרש `DATABASE_URL` לאותו מסד שהאפליקציה שומרת בו תוכניות.

מחזור אחד חסום (מתאים ל־cron):

```bash
python -m app.video_hub_worker --executor ffmpeg-placeholder \
    --output-dir out/video-hub --once --max-scenes-per-job 30
```

פולינג מתמשך (עצירה נקייה ב־SIGTERM/SIGINT):

```bash
python -m app.video_hub_worker --executor ffmpeg-placeholder \
    --output-dir out/video-hub --loop --poll-seconds 30
```

אפשרויות: `--job-id` (ניתן לחזור; בלי זה מגלה משימות `queued`/`running`
מהישנה לחדשה), `--lease-seconds` (ברירת מחדל 900), `--heartbeat-seconds`
(ברירת מחדל 30), `--requeue-failed`, `--worker-id`.

קודי יציאה: `0` הושלם/פנוי, `3` יש משימות חסומות/נכשלות, `2` שגיאת הגדרה.
הדוח מודפס כ־JSON ל־stdout, לוגים ל־stderr.

## ה־executor המקומי — בכנות

`ffmpeg-placeholder` מרנדר לכל סצנה קובץ MP4 אמיתי מקומית עם FFmpeg
(`provider_id=ffmpeg`, `model_id=lavfi-color-placeholder-v1`): קליפ צבע אחיד
ושקט, צבע דטרמיניסטי לפי מקטע. זה מוכיח את צינור התור/heartbeat/חידוש מקצה
לקצה ב־$0, אבל **זו לא הפקת תוכן לפרק** ואסור להציג את הפלט כסצנה שנוצרה.
הנתיב דטרמיניסטי לפי (משימה, סצנה), הכתיבה אטומית (קובץ זמני + rename),
וקובץ תקין מניסיון קודם מנוצל מחדש במקום רינדור חוזר. executor אמיתי
(מנוע הקרטון / Kaggle) יתחבר מאחורי אותו ממשק `SceneExecutor` ויקבל
`SceneContext` עם `idempotency_key` יציב לכל סצנה ודגל `lease_lost`.

## סמנטיקת בטיחות

- **Idempotency:** תביעת סצנה אטומית בחנות (`SKIP LOCKED`), השלמה/כישלון רק
  לבעל ה־lease, נעילת advisory לכל משימה כך שסצנות רצות לפי סדר התוכנית,
  והרצה חוזרת על משימה שהושלמה לא תובעת ולא מבצעת כלום.
- **Heartbeat:** שרשור רקע מחדש את ה־lease בזמן ביצוע. אם ה־lease אבד,
  ה־Worker לא מסמן השלמה.
- **חידוש אחרי קריסה:** בכל מחזור, סצנות `running` שה־lease שלהן פג עוברות
  ל־`submission_unknown`. **אין ניסיון חוזר אוטומטי** כשסטטוס הבקשה לספק
  אינו ידוע — לא במחזור הבא ולא עם `--requeue-failed`. סצנות בהמשך הפרק לא
  רצות מעבר לסצנה לא־ידועה/נכשלת (רציפות), ומשימה חסומה לא נאספת בגילוי
  האוטומטי אלא רק בהרצה מפורשת עם `--job-id`.
- **כישלון מוגדר** (`not_submitted`/`rejected`) חוזר לתור רק בבקשה מפורשת
  `--requeue-failed`, פעם אחת להרצה; החנות עצמה מסרבת להחזיר לתור הגשה
  לא־ידועה. שגיאת executor לא־מסווגת מטופלת כלא־ידועה (fail-closed).
- תוצאת executor נבדקת לפני השלמה: `provider_id`/`model_id`/`output_uri`
  לא־ריקים ו־SHA־256 תקין; אחרת הסצנה מוסגרת כלא־ידועה ולא מסומנת כהושלמה.

## טיפול ידני ב־`submission_unknown`

זו החלטת מפעיל, לא אוטומציה: בודקים מול הספק אם הבקשה התקבלה ומה הפלט.
אם יש פלט תקין — מעדכנים את הסצנה ל־`completed` עם ה־URI וה־SHA־256 האמיתיים.
אם מוכח שלא הוגש כלום — מחזירים ל־`queued` ידנית. עד אז הפרק נשאר חסום
בכוונה, כדי לא לשלם/ליצור פעמיים ולא לשבור רציפות.

## מה עדיין חסר (מחוץ לתחום ה־Worker)

- executor תוכן אמיתי (קרטון/Kaggle) מאחורי `SceneExecutor`.
- חיבור פלט הסצנות לשכבת האחסון הקבועה במקום `file://` מקומי, וחיבור
  סצנות למקטע/פרק שלם.
- תזמון הרצה (cron/Workflow) — לא נגענו ב־`.github/workflows`.
