# סוכן AI לכתבי תביעה קטנה – משימת בית PwC Tax Tech

סוכן שמראיין אדם פרטי בעברית, מזהה מה חסר, שואל בצורה ממוקדת, ומפיק טיוטת כתב תביעה לבית משפט לתביעות קטנות.

**עקרון הארכיטקטורה:** הקוד מחליט מה חסר, המודל מחליט איך לשאול.

## מסמכים
| מסמך | תוכן |
|---|---|
| [docs/01-חקר-שוק.md](docs/01-חקר-שוק.md) | רקע משפטי, מתחרים, רגולציה, הקשר PwC, עקרונות עיצוב |
| [docs/02-תוכנית-בנייה.md](docs/02-תוכנית-בנייה.md) | 14 שלבי בנייה + בנק שאלות לראיון |
| [docs/03-דוגמת-פלט-יעד.md](docs/03-דוגמת-פלט-יעד.md) | Golden Sample: תרחיש המזגן |
| [docs/learning-log.md](docs/learning-log.md) | מה נכשל בדרך ואיך תוקן (לראיון) |

## התקנה והרצה
```bash
# פעם אחת: uv (מנהל Python וחבילות)
curl -LsSf https://astral.sh/uv/install.sh | sh
uv sync
cp .env.example .env        # ולהדביק את ANTHROPIC_API_KEY
```
```bash
uv run claims-cli           # שיחה בטרמינל. פקודות: /state  /cost  /quit
uv run pytest               # בדיקות (לא צריך מפתח API)
```

## מבנה
```
knowledge/            ידע: שדות, playbooks לפי סוג תביעה, מאגר חקיקה סגור, כללי הליך
prompts/              prompts כקבצים (גרסאות + diff)
src/agent/
  state.py            ClaimState: מקור האמת (כל ערך עם ציטוט מקור)
  extractor.py        LLM → JSON: מה המשתמש מסר
  rules.py            כללי הליך בקוד (תקרה, התיישנות, מי רשאי לתבוע)
  planner.py          מה לשאול עכשיו (עד 3 שאלות, לפי נושא)
  interviewer.py      LLM: ניסוח טבעי של השאלות
  confirm.py          שער אישור אנושי לפני ניסוח
  orchestrator.py     state machine שמחבר הכל
  llm.py              עטיפת API: לוגים, עלויות, מיסוך PII, fallback
tests/                pytest עם FakeLLM
```

## סטטוס
- [x] שלבים 0–6: אפיון, ידע, State, ראיון, כללים, שער אישור
- [ ] שלב 7: ניסוח (Drafter)
- [ ] שלב 8: QA + לולאת תיקון
- [ ] שלב 9: ייצוא DOCX / PDF
- [ ] שלב 10: Streamlit
- [ ] שלבים 11–12: מקרי קצה + evals עם משתמש מדומה
