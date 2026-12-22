# הפעלת Kaggle GPU ממחשב Windows

## למה קיים המסלול הזה
כאשר GitHub Actions אינו מצליח להקצות Hosted Runner (למשל Jobs עם `runner_id=0` ובלי שלבים), אפשר להפעיל את שלב ההכנה וההעלאה ל-Kaggle מהמחשב המקומי. יצירת הווידאו עצמה עדיין רצה ב-Kaggle GPU. המסלול המקומי אינו צורך דקות GitHub Actions.

## דרישות
- Windows 10/11 ו-Windows PowerShell 5.1.
- Python 3.11.
- FFmpeg זמין ב-`PATH` (הפקודה `ffmpeg -version` צריכה לעבוד).
- חשבון Kaggle מאומת, מפתח API, וגישה פעילה ל-GPU חינמי.
- שכפול עדכני של המאגר והענף `fix/restore-safe-free-rendering-and-ai-tool-roadmap`.

## הפעלה — בדיקת 3 סצנות
פתח PowerShell בתיקיית המאגר ועדכן את הענף:

```powershell
git fetch origin
git switch fix/restore-safe-free-rendering-and-ai-tool-roadmap
git pull
```

הרץ:

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
.\scripts\run_kaggle_episode_windows.ps1
```

הסקריפט יבקש:
1. אישור מפורש שבדקת בחשבון Kaggle שיש יתרת GPU חיובית ושעלות השימוש היא $0.
2. את יתרת שעות ה-GPU שמוצגת בחשבון.
3. שם משתמש Kaggle ומפתח API (המפתח מוזן כשדה מוסתר).

המפתח מועבר לתהליך דרך משתני סביבה בלבד, אינו נשמר בקובץ בפרויקט, ומשתני הסביבה נמחקים בסיום. הסקריפט מבצע בדיקת מכסה לפני התקנת חבילות, העלאת Dataset או הפעלת GPU Kernel.

## תוצר
בסיום מוצג נתיב MP4 מתוך תיקיית `output`. אם אין קובץ MP4, הסקריפט נכשל ואינו מדווח על הצלחה. תוצר Kaggle נשמר כפרטי. העלאה ל-YouTube מושבתת ואינה מופעלת במסלול הזה.

## הגדרות נוספות
אפשר לשנות את מספר הסצנות או מנוע הווידאו:

```powershell
.\scripts\run_kaggle_episode_windows.ps1 -SceneCount 3 -VideoEngine hybrid
```

אפשרויות סצנות: 3, 6, 18 או 24. מנועים: `hybrid`, `ltx`, `cogvideox`.

## גבולות ואזהרות
- אין להזין יתרת מכסה משוערת. יש לבדוק אותה מחדש לפני כל הפעלה; הראיה תקפה ל-30 דקות.
- אין להפעיל אם Kaggle מציג מכסה אפסית, עלות אפשרית או מידע לא ברור.
- בדיקת המכסה היא הצהרה של המפעיל על סמך חשבון Kaggle, לא API אוטומטי של Kaggle.
- המחשב המקומי משמש להכנת ה-assets ולהפעלת Kaggle CLI; הוא אינו נדרש ל-GPU מקומי.
- LTX/CogVideoX עדיין דורשים benchmark אמיתי. אין הבטחה שהמודל יצליח לטעון או להפיק על כל GPU שמוקצה ב-Kaggle.
- אין להפעיל `--auto-upload`. פרסום נשאר מחוץ למסלול הבדיקה עד בדיקת זכויות ואישור נפרד.
