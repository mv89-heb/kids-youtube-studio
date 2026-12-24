# Benchmark ל-LTX-Video 0.9.5 על Kaggle T4 — תוכנית, רישוי וזמנים צפויים

סטטוס נכון ל-2026-12-24: **הסקריפט והטסטים מוכנים; ה-benchmark עצמו טרם הורץ בחשבון Kaggle.**
כל זמן רינדור במסמך הזה הוא **הערכת תכנון, לא מדידה**, עד שיתקבל `benchmark_result.json`
מריצה אמיתית. אין לסמן את המסלול כ-Ready לפני כן.

## מה מודדים ולמה

`kaggle/benchmark_ltx_i2v.py` מריץ Image-to-Video מתמונת הרפרנס של הדמות
(`assets/world_kids_character_master.jpg`, ‏1280×720) בדיוק בהגדרות הייצור של
`kaggle/animate_episode.py`: ‏fp16 על Turing, ‏sequential CPU offload, ‏VAE tiling/slicing,
‏768×448, ‏guidance 3.5. שני מקרים:

| מקרה | פריימים | צעדים | פלט | מטרה |
|---|---|---|---|---|
| `smoke` | 49 | 20 | ~2.0 שניות @24fps | בדיקה זולה: נטען? לא OOM? זמן סביר? |
| `production` | 121 | 32 | ~5.0 שניות @24fps | הגדרת סצנה אמיתית; ממנה אקסטרפולציה לפרק |

הפלט ב-`/kaggle/working/benchmark/`: ‏`benchmark_smoke.mp4`, ‏`benchmark_production.mp4`
ו-`benchmark_result.json` עם שם ה-GPU, ‏compute capability, ‏VRAM, זמני שלבים
(התקנה / הורדת מודל וטעינה / יצירה / ייצוא), שיא VRAM, החלטת הניתוב ל-GPU שזוהה,
ואקסטרפולציה לפרק של 18 סצנות. הסקריפט מסרב לרוץ על CPU, לא קורא לשום API בתשלום
(עלות $0), ולא ממציא תמונת רפרנס חלופית — אם התמונה חסרה הוא נכשל עם הוראות.

בדיקה מקומית בלי GPU ובלי הורדת מודל:

```bash
python kaggle/benchmark_ltx_i2v.py --dry-run \
    --reference assets/world_kids_character_master.jpg
```

## ניתוב CogVideoX-2B: חסום על T4 (מאומת בקוד ובטסטים)

`app/video_routing.py::supports_cogvideox` דורש **גם** compute capability ‏8.0 ומעלה
(Ampere+) **וגם** לפחות 14GB VRAM **וגם** שם GPU מוכר (L4/A10/A100/H100/RTX).
ה-T4 של Kaggle הוא Turing ‏(7.5, ‏~15–16GB), ולכן:

- `hybrid` על T4: כל הסצנות, כולל `environment_broll`, הולכות ל-LTX.
- בקשה מפורשת `cogvideox` על T4: יורדת ל-LTX, לא נכשלת ולא עוברת לספק בתשלום.
- INT8 לא משנה את זה — קוונטיזציה לא הופכת Turing ל-Ampere.
- P100 ‏(6.0) חסום גם הוא. L4/A10G/A100/RTX 4090 עם ≥14GB עוברים; ‏13.9GB לא;
  קריאת VRAM לא תקינה (NaN/inf) או capability ריק נכשלים סגור (fail-closed).

הבהרה על המספרים: ה-14GB הוא **שער שמרני של הפרויקט**, לא מינימום של המודל.
לפי כרטיס המודל של CogVideoX-2B, ב-diffusers עם אופטימיזציות אפשר לרדת לכ-4GB
(FP16) או כ-3.6GB (INT8), אבל אותם נתונים נבדקו על A100/H100 וההנחיה הרשמית היא
"Ampere ומעלה". לכן לא מרפים את השער בלי benchmark אמיתי על החומרה בפועל.
הטסטים: `tests/test_video_routing.py` ו-`tests/test_kaggle_ltx_benchmark.py`.

## רישוי מסחרי

### LTX-Video 0.9.5 — Open RAIL-M (לא Apache 2.0)

- מודל: `Lightricks/LTX-Video-0.9.5`. הקוד של LTX-Video הוא Apache 2.0, אבל
  **משקולות 0.9.5** כפופות לרישיון **LTX Video 2B 0.9.5 Open RAIL-M**
  (5 במרץ 2025, Lightricks Ltd.):
  https://huggingface.co/Lightricks/LTX-Video/resolve/main/ltx-video-2b-v0.9.5.license.txt
- הרישיון **מתיר שימוש מסחרי**, בכפוף למגבלות שימוש (use restrictions) המפורטות בו,
  ובכללן חובת **גילוי ברור שהתוכן נוצר ב-AI** בעת הפצת הפלט. תיאור הפרק ברירת
  המחדל כבר כולל גילוי כזה; אסור להסיר אותו.
- מגבלות השימוש עוברות גם לנגזרות של המודל. יש לשמור את קובץ הרישיון ולעבור על
  המגבלות לפני פרסום — זה לא ייעוץ משפטי, והאישור הסופי הוא של מתן
  (ראו `THIRD_PARTY_NOTICES.md` ושער הפרסום `AUTO_PUBLISH_ENABLED=false`).

### CogVideoX-2B — Apache 2.0

- מודל: `zai-org/CogVideoX-2b`, רישיון **Apache 2.0** — שימוש מסחרי מותר עם שמירת
  הודעות הרישיון/זכויות היוצרים. פלט: כ-6 שניות, 49 פריימים, 8fps, ‏720×480,
  פרומפטים באנגלית בלבד.
- בפועל הוא **לא ירוץ על ה-T4 של Kaggle** בגלל שער החומרה למעלה; הרישיון הנוח
  לא עוקף את החסימה. הוא רלוונטי רק אם יתווסף GPU מסוג Ampere ומעלה.

## זמני רינדור צפויים (הערכות — להחליף במדידה)

בסיס ההערכה: LTX 2B ב-BF16 על L4 מדווח כ-19 שניות ל-49 פריימים בלי offload
(מדידה של צד שלישי, ComfyUI). ה-T4 חלש משמעותית, רץ ב-fp16, ו-sequential CPU
offload מוסיף העברות PCIe בכל צעד — לכן הטווחים רחבים בכוונה:

| שלב | הערכה | הערות |
|---|---|---|
| `pip install` | 1–3 דקות | בכל סשן מחדש |
| הורדת מודל + טעינה (פעם ראשונה בסשן) | 5–15 דקות | כמה GB כולל מקודד הטקסט; תלוי ברשת Kaggle. הסשן ארעי — בלי מטמון ב-dataset, מורידים שוב בכל ריצה |
| `smoke` ‏49 פריימים / 20 צעדים | 1.5–5 דקות | אם חורג בהרבה או OOM — עוצרים לפני production |
| `production` ‏121 פריימים / 32 צעדים | 5–15 דקות לסצנה | שיא VRAM צפוי ~6–12GB עם offload; חובה למדוד |
| פרק עשן 3 סצנות (LTX בלבד על T4) | ~15–45 דקות + טעינה | |
| פרק מלא 18 סצנות | ~1.5–4.5 שעות + טעינה | בתוך סשן של עד 12 שעות; מכסת GPU שבועית של Kaggle היא כ-30 שעות "או יותר, לפי ביקוש" — לא מובטחת, לבדוק בחשבון לפני ריצה |
| CogVideoX-2B על Ampere (לא T4) | ~2–6 דקות לקליפ 49 פריימים / 30 צעדים עם INT8 + offload | הערכה בלבד; חסום על T4 ממילא |

הערות כנות: הסקריפט (כמו `animate_episode.py`) משתמש ב-GPU ‏0 בלבד. ב-Kaggle
‏"GPU T4 x2" ה-T4 השני יושב בטל, וזמן המכסה נספר לפי זמן סשן. פיצול סצנות בין
שני ה-GPU הוא אופטימיזציה עתידית שלא מומשה ולא נמדדה.

אם `production` נתקע ב-OOM: להוריד פריימים (97/81, תמיד 8k+1) או רזולוציה
(704×416); הורדת צעדים מקצרת זמן אבל כמעט לא חוסכת VRAM.

## מה חסר כדי להריץ בפועל (חסמים מדויקים)

בסביבה הנוכחית **אין גישה ל-Kaggle**: אין `kaggle` CLI, אין `~/.kaggle`, אין GPU
מקומי. לא הורץ שום דבר בחשבון. כדי להריץ צריך, לפי הסדר:

1. **אישור מתן** לצרוך מכסת GPU חינמית לריצת benchmark אחת (משוער: פחות משעה
   כולל טעינה). בלי אישור — לא מריצים.
2. **חשבון Kaggle מאומת טלפון** (Settings → Phone verification). בלי אימות אין
   GPU ואין אינטרנט ב-notebook, ובלי אינטרנט אי אפשר להוריד את המודל מ-Hugging Face.
3. **בדיקת מכסה** בחשבון (GPU hours שנותרו השבוע) לפני הריצה — לא להניח 30 שעות.
4. **Dataset פרטי** עם `world_kids_character_master.jpg` (התמונה מהריפו), מצורף
   ל-kernel. לא להפוך אותו לציבורי.
5. **קבצי kernel**: תיקייה עם `benchmark_ltx_i2v.py`, עותק של `app/video_routing.py`
   בשם `video_routing.py` לידו, ו-`kernel-metadata.json` לפי
   `kaggle/kernel-metadata.benchmark.example.json` (להחליף placeholders; ‏private,
   ‏GPU + internet מופעלים; ב-UI לבחור GPU T4 x2).
6. **הרצה**: ידנית מה-UI של Kaggle, או `kaggle kernels push -p <folder>` עם טוקן API
   של החשבון. הטוקן/מפתח הולך רק למקום מאובטח (למשל GitHub Secrets
   ‏`KAGGLE_USERNAME`/`KAGGLE_KEY` כמו ב-flow הקיים) — **לא לצ'אט ולא לריפו**.
7. **איסוף תוצאות**: להוריד את `/kaggle/working/benchmark/` (ה-JSON + שני ה-MP4)
   לפני שהסשן נגמר, ולצרף את ה-JSON למסמך הזה במקום ההערכות.

## קריטריוני קבלה ל-benchmark

- [ ] `benchmark_result.json` קיים, עם GPU=T4 ‏(7.5) ו-`routing_check_detected_gpu`
      שמראה `supports_cogvideox=false` וכל הניתובים ל-`ltx-i2v-0.9.5`.
- [ ] שני ה-MP4 קיימים, לא ריקים, 768×448, ‏24fps, מספר פריימים כמצופה.
- [ ] שיא VRAM מתחת ל-~15GB בלי OOM, וזמן `production` בתוך הטווח הצפוי
      (או עדכון המסמך עם המספר האמיתי והשלכותיו על זמן פרק).
- [ ] בדיקת עין: הדמות נשמרת מהרפרנס, תנועה עדינה בלי מורפינג/גפיים נוספות,
      אין טקסט/לוגו בפריים. כשל איכות = לא Ready גם אם הזמן טוב.
- [ ] רק אחרי כל אלה: לעדכן סטטוס ב-README/מפת הדרכים. עד אז — "ממתין ל-benchmark".

## מקורות

- כרטיס מודל ורישיון LTX: https://huggingface.co/Lightricks/LTX-Video-0.9.5 וקובץ
  הרישיון שלמעלה; סיכום ב-`THIRD_PARTY_NOTICES.md` וב-`docs/free-credit-only-media-policy.md`.
- כרטיס מודל CogVideoX-2B (Apache 2.0, דרישות VRAM, Ampere+):
  https://huggingface.co/zai-org/CogVideoX-2b/blob/main/README.md
- Kaggle notebooks/מכסות: https://www.kaggle.com/docs/notebooks (לבדוק מול החשבון בפועל).
