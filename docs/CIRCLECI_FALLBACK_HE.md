# חלופת CI חינמית ל-GitHub Actions

## למה

כאשר GitHub Actions אינו מקצה Runner (למשל job שנכשל עם `runner_id=0` ובלי steps), אפשר להריץ את בדיקות הקוד ואת תהליך ההפקה דרך CircleCI, בלי לשנות את המאגר הראשי ובלי לשלם.

נכון לבדיקה ב-22 בדצמבר 2026, CircleCI מפרסמת תוכנית Free במחיר $0, ללא כרטיס אשראי, עם 30,000 credits בחודש ועד 6,000 דקות build במשאב Docker קטן. כשנגמרת המכסה החינמית, הבניות האישיות נחסמות עד לחידוש החודשי; אין צורך להפעיל Auto-refill או מסלול בתשלום. יש לבדוק את המכסה שנותרה בחשבון CircleCI לפני שימוש ממושך.

מקורות רשמיים:
- https://circleci.com/pricing/
- https://circleci.com/docs/guides/plans-pricing/credits/

## הפעלה חד-פעמית

1. פתח חשבון CircleCI בתוכנית Free וחבר את GitHub.
2. בחר את המאגר `mv89-heb/kids-youtube-studio` והפעל את הפרויקט.
3. צור Context בשם `kids-youtube-studio-secrets` והגבל את השימוש בו לחשבון המתחזק בלבד.
4. הוסף ל-Context את שלושת המשתנים הבאים:
   - `KAGGLE_USERNAME`
   - `KAGGLE_KEY`
   - `MEDIA_FREE_QUOTA_EVIDENCE_JSON`
5. אין צורך להוסיף Gemini API key או פרטי YouTube למסלול בדיקת העשן המוגדר כאן.
6. לפני **כל הרצת הפקת Kaggle**, עדכן את `MEDIA_FREE_QUOTA_EVIDENCE_JSON` ב-Context עם הצהרת מכסה חדשה שנבדקה באותו רגע (עד 30 דקות לפני תחילת ההפקה) עבור `KAGGLE_GPU`, עם עלות מדויקת 0, יתרה חיובית, מקור רשמי של Kaggle והמודל `kaggle-free-gpu`. הערך ב-Context אינו מתרענן מעצמו: הצהרה שהוזנה היום תהיה חסומה בהרצה עתידית לאחר שתתיישן. אין להעתיק יתרה ישנה או להמציא נתוני מכסה.
7. פתח CircleCI → Project → Run pipeline. כדי להריץ בדיקות בלבד, השאר `run_kaggle_episode=false`. כדי להפעיל בדיקת הפקת 3 סצנות, הגדר `run_kaggle_episode=true`; ברירות המחדל משתמשות ב-storyboard המוכן בן 3 הסצנות.

## מה רץ

- כל pipeline מריץ Python tests ובניית Docker image.
- הפקת Kaggle היא ידנית בלבד, ולא רצה בכל push.
- ההפקה משתמשת ב-Kaggle GPU; CircleCI משמשת רק כמכונת תזמור והכנה.
- ברירת המחדל היא LTX/Hybrid, Piper Noa בעברית ו-keyframes מקומיים.
- אין קריאת Gemini, אין Image API חיצוני, ואין צורך במפתח Gemini במסלול ה-smoke test.
- `AUTO_UPLOAD_ENABLED=false` ו-`AUTO_PUBLISH_ENABLED=false` מוגדרים בתוך ה-job. לא מתבצעת העלאה או פרסום ל-YouTube.
- אם מכסת Kaggle אינה מאומתת או שהמכסה הסתיימה, ההפקה נעצרת לפני שליחת משימת GPU.

## מגבלות והגנות

- CircleCI Free אינה מספקת GPU במסלול הזה. ה-GPU נשאר ב-Kaggle; CircleCI אינה מחליפה אותו.
- מכסת CircleCI היא מכסת compute נפרדת. אין להפעיל Auto-refill או לשדרג תוכנית.
- הקובץ אינו מופעל עד שחיבור המאגר ל-CircleCI הושלם. הוספת הקובץ ל-GitHub לבדה אינה מפעילה CI.
- יש להשתמש ב-Context מוגבל ולא לחשוף סודות ב-project-wide variables או בלוגים.
- GitHub Actions נשאר ללא שינוי. כאשר הקצאת ה-Runners תחזור, אפשר להמשיך להשתמש בו כרגיל.
