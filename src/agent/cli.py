"""Terminal interface for the agent.

Run:  uv run claims-cli
Commands during the chat:  /state  (show what the agent knows)   /cost   /quit
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from dotenv import load_dotenv

from .orchestrator import OPENING_MESSAGE, Orchestrator, Session
from .render import save
from .state import FieldStatus, Phase


def _print_state(session: Session) -> None:
    s = session.state
    known = {k: v.value if v.status == FieldStatus.PROVIDED else f"<{v.status.value}>"
             for k, v in s.fields.items() if v.status != FieldStatus.MISSING}
    missing = [f.key for f in s.missing_fields()]
    print(json.dumps({"phase": s.phase.value, "claim_type": s.claim_type, "known": known,
                      "missing": missing, "damages_total": s.total_claimed(),
                      "flags": [f.code for f in s.flags], "questions_per_turn": s.questions_per_turn},
                     ensure_ascii=False, indent=1))


def main() -> None:
    load_dotenv(Path(__file__).resolve().parents[2] / ".env")
    from .llm import AnthropicLLM

    llm = AnthropicLLM()
    orch = Orchestrator(llm)
    session = Session()
    print(f"\n🤖 {OPENING_MESSAGE}\n")
    while True:
        try:
            msg = input("👤 ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if not msg:
            continue
        if msg == "/quit":
            break
        if msg == "/state":
            _print_state(session)
            continue
        if msg == "/cost":
            print(f"💰 ${llm.usage.total_cost:.4f} | ⏱ {llm.usage.total_latency}s | {len(llm.usage.calls)} calls")
            continue
        result = orch.handle(session, msg)
        print(f"\n🤖 {result.reply}\n")
        if result.phase == Phase.STOPPED:
            break
        if result.phase == Phase.DRAFT:
            print("⏳ מנסח/ת את כתב התביעה...\n")
            draft = orch.draft(session)
            paths = save(draft, session.state)
            print(draft.claim_md)
            print("\n" + "─" * 60)
            rep = session.qa
            if rep:
                rounds = " → ".join(
                    f"סבב {h.round}: {h.errors} שגיאות" + (f", שופט {h.judge_avg}" if h.judge_avg is not None else "")
                    for h in rep.history)
                print(f"🔍 בקרת איכות: {rounds} | {'✅ עבר' if rep.passed else '⚠️ יש הערות בדף ההנחיות'}")
            if draft.placeholders:
                print("📝 להשלמה: " + "; ".join(draft.placeholders))
            print(f"📄 כתב התביעה (Word, לעריכה): {paths['claim_docx']}")
            if "claim_pdf" in paths:
                print(f"📄 כתב התביעה (PDF):          {paths['claim_pdf']}")
            print(f"📋 דף הנחיות (Word):          {paths['guide_docx']}")
            break
    print(f"💰 עלות כוללת: ${llm.usage.total_cost:.4f}")
    sys.exit(0)


if __name__ == "__main__":
    main()
