# סוכן AI לכתבי תביעה קטנה – משימת בית PwC Tax Tech

סוכן שמראיין אדם פרטי בעברית, מזהה מה חסר, שואל בצורה ממוקדת, ומפיק טיוטת כתב תביעה לבית משפט לתביעות קטנות.

**עקרון הארכיטקטורה:** הקוד מחליט מה חסר, המודל מחליט איך לשאול.

📊 **מצגת:** [סוכן AI לתביעות קטנות (PDF)](docs/small-claims-agent-presentation.pdf)

## מסמכים
| מסמך | תוכן |
|---|---|
| [docs/01-חקר-שוק.md](docs/01-חקר-שוק.md) | רקע משפטי, מתחרים, רגולציה, הקשר PwC, עקרונות עיצוב |
| [docs/02-תוכנית-בנייה.md](docs/02-תוכנית-בנייה.md) | 14 שלבי בנייה + בנק שאלות לראיון |
| [docs/03-דוגמת-פלט-יעד.md](docs/03-דוגמת-פלט-יעד.md) | Golden Sample: תרחיש המזגן |
| [docs/04-הסבר-התהליך.md](docs/04-הסבר-התהליך.md) | **תוצר:** תהליך האפיון והבנייה בעמוד אחד, עם יעד מול תוצאה (גם [PDF](docs/04-הסבר-התהליך.pdf) / Word) |
| [examples/](examples/README.md) | **תוצר:** דוגמאות פלט שהסוכן יצר (מזגן, תאונת רכב) עם תמלילים |
| [docs/05-תסריט-דמו.md](docs/05-תסריט-דמו.md) | תסריט הדמו, תוכנית ב', צ'קליסט לפני הראיון |
| [docs/learning-log.md](docs/learning-log.md) | מה נכשל בדרך ואיך תוקן (לראיון) |

## התקנה והרצה
```bash
# פעם אחת: uv (מנהל Python וחבילות)
curl -LsSf https://astral.sh/uv/install.sh | sh
uv sync
cp .env.example .env        # ולהדביק את ANTHROPIC_API_KEY
```
```bash
uv run streamlit run app/streamlit_app.py   # ממשק: http://localhost:8501
                                            # תצוגה מקדימה בלי מפתח: http://localhost:8501/?preview=1
uv run claims-cli           # שיחה בטרמינל. פקודות: /state  /cost  /quit
uv run pytest               # בדיקות (לא צריך מפתח API)
uv run python evals/simulate.py car_accident   # משתמש מדומה מול המודל האמיתי (~1.2$)
uv run python scripts/run_scenario.py          # תרחיש המזגן המתוסרט מול המודל האמיתי
uv run python evals/run_evals.py               # כל 11 הפרסונות → evals/results/<ts>.md (~10$)
uv run python scripts/preflight.py             # בדיקה לפני דמו: מפתח, קרדיט, פונט, גיבויים, tests
```

## מבנה
```
knowledge/            ידע: שדות, 6 playbooks (מוצר פגום, שירות, פיקדון, טיסה, נזק לרכב, אחר), מאגר חקיקה סגור, כללי הליך
prompts/              prompts כקבצים (גרסאות + diff)
templates/            תבניות כתב התביעה ודף ההנחיות (משפטן יכול לערוך בלי קוד)
src/agent/
  state.py            ClaimState: מקור האמת (כל ערך עם ציטוט מקור)
  extractor.py        LLM → JSON: מה המשתמש מסר
  rules.py            כללי הליך בקוד (תקרה, התיישנות, מי רשאי לתבוע)
  planner.py          מה לשאול עכשיו (עד 3 שאלות, לפי נושא)
  interviewer.py      LLM: ניסוח טבעי של השאלות
  gap_finder.py       שכבה דינמית תחומה: עד 3 שאלות ספציפיות למקרה, פעם אחת
  confirm.py          שער אישור אנושי לפני ניסוח
  drafter.py          LLM כותב רק את הנרטיב, כל פסקה עם source_fields
  render.py           תבנית: צדדים, סכומים, נספחים, סמכות (מה-State, לא מה-LLM)
  qa.py               בדיקות בקוד: סכומים, נספחים, חקיקה, תאריכים, מגדר, עקיבות
  judge.py            שופט LLM: רובריקה של 5 קריטריונים, ממצאים עם ציטוט
  export.py           Markdown → DOCX / PDF עם RTL (סדר אלמנטים לפי הסכמה של Word)
  orchestrator.py     state machine שמחבר הכל + לולאת QA
  llm.py              עטיפת API: לוגים, עלויות, מיסוך PII, fallback
  preview.py          מצב תצוגה מקדימה: תשובות מודל מדומות (מסומן בבירור), גיבוי לדמו
app/streamlit_app.py  ממשק המשתמש
tests/                pytest עם FakeLLM + AppTest לממשק
```

## סטטוס
- [x] שלבים 0–6: אפיון, ידע, State, ראיון, כללים, שער אישור
- [x] שלב 7: ניסוח (Drafter + תבניות Jinja2 + דף הנחיות הגשה)
- [x] שלב 8: QA: בדיקות דטרמיניסטיות V1–V9 + שופט LLM עם רובריקה + לולאת תיקון (עד 2 סבבים)
- [x] שלב 9: ייצוא DOCX (לעריכה, RTL מלא) + PDF (fpdf2 + HarfBuzz, בלי תלויות מערכת)
- [x] שלב 10: Streamlit: צ'אט RTL + פאנל "מה הסוכן יודע" חי + הורדות + מצב מפתח + מצב תצוגה מקדימה
- [x] שלבים 11–12: משתמש מדומה + 11 פרסונות + runner מקבילי עם דוח: **11/11, recall של 100%, שופט 4.33, 0.97$ לתביעה** ([דוח](evals/results/20261130-121145.md))
- [x] שלב 13: [הסבר התהליך בעמוד אחד](docs/04-הסבר-התהליך.pdf) + [דוגמאות פלט](examples/README.md) (מזגן, תאונת רכב)
- [x] שלב 14: [תסריט דמו + תוכנית ב'](docs/05-תסריט-דמו.md) + `scripts/preflight.py`
- [x] אימות ידני של מקורות החקיקה: 48 מקורות אומתו מול הנוסח הרשמי (ויקיטקסט / נבו), `allow_unverified_legal_sources: false`
