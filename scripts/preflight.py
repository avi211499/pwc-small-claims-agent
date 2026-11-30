"""Pre-demo check: everything the live demo depends on, in one command.

    uv run python scripts/preflight.py            # full check (one tiny API call, well under $0.01)
    uv run python scripts/preflight.py --no-api   # offline checks only

Run it the day before and again ~30 minutes before the interview. Each line says what to do if it fails.
"""

from __future__ import annotations

import argparse
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dotenv import load_dotenv  # noqa: E402

load_dotenv(ROOT / ".env")

results: list[tuple[bool, str, str]] = []


def check(ok: bool, what: str, fix: str = "") -> bool:
    results.append((ok, what, fix))
    print(f"{'✅' if ok else '❌'} {what}" + ("" if ok or not fix else f"\n     → {fix}"))
    return ok


def api_key() -> None:
    key = os.getenv("ANTHROPIC_API_KEY", "")
    check(key.startswith("sk-ant-"), "ANTHROPIC_API_KEY ב-.env",
          "open -e .env  (ולא cp .env.example .env, שדורס את המפתח)")


def api_live() -> None:
    import anthropic
    from agent.llm import DEFAULT_MODEL

    model = os.getenv("CLAIMS_MODEL", DEFAULT_MODEL)
    try:
        t0 = time.time()
        anthropic.Anthropic(max_retries=1).messages.create(
            model=model, max_tokens=8, messages=[{"role": "user", "content": "ping"}])
        check(True, f"API עונה ({model}, {time.time() - t0:.1f} שניות): יש קרדיט והמפתח תקין")
    except anthropic.AuthenticationError:
        check(False, "API: המפתח נדחה", "ליצור מפתח חדש ב-console.anthropic.com → API Keys")
    except anthropic.BadRequestError as e:
        low = "credit balance" in str(e)
        check(False, "API: אין קרדיט" if low else f"API: {e}",
              "console.anthropic.com → Settings → Billing → להוסיף קרדיט" if low else "")
    except anthropic.APIConnectionError:
        check(False, "API: אין חיבור לאינטרנט", "להשתמש במצב תצוגה מקדימה: ‎?preview=1 (תוכנית ב' בתסריט)")


def pdf_font() -> None:
    from agent.export import pdf_fonts
    try:
        check(True, f"פונט עברי ל-PDF: {Path(pdf_fonts()[0]).name}")
    except FileNotFoundError as e:
        check(False, "פונט עברי ל-PDF", str(e))


def demo_files() -> None:
    ex = ROOT / "examples"
    docx = list(ex.glob("*/כתב-תביעה.docx"))
    check(len(docx) >= 2, f"דוגמאות גיבוי ב-examples/ ({len(docx)} כתבי תביעה)", "git pull")
    reports = sorted((ROOT / "evals" / "results").glob("*.md"))
    check(bool(reports), f"דוח eval: {reports[-1].name if reports else '—'}", "git pull")
    one_pager = ROOT / "docs" / "04-הסבר-התהליך.pdf"
    check(one_pager.exists(), "מסמך ההסבר בעמוד אחד", "git pull")


def port(p: int = 8501) -> None:
    with socket.socket() as s:
        busy = s.connect_ex(("127.0.0.1", p)) == 0
    check(True, f"פורט {p}: " + ("כבר רץ עליו שרת (אם זה שרת ישן: לסגור אותו ולהפעיל מחדש, כדי שירוץ הקוד העדכני)"
                                if busy else "פנוי"))


def tests() -> None:
    r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-x"], cwd=ROOT, capture_output=True, text=True)
    last = (r.stdout.strip().splitlines() or ["?"])[-1]
    check(r.returncode == 0, f"בדיקות: {last}", "לא להציג גרסה שבדיקות נכשלות בה: git stash / git log")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-api", action="store_true", help="skip the live API call")
    a = ap.parse_args()
    print("בדיקה לפני דמו\n")
    api_key()
    if not a.no_api:
        api_live()
    pdf_font()
    demo_files()
    port()
    tests()
    failed = [w for ok, w, _ in results if not ok]
    print("\n" + ("🎬 הכל מוכן לדמו." if not failed else f"⚠️ {len(failed)} בעיות. לתקן לפני הדמו, או לעבור לתוכנית ב'."))
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
