"""Simulated user: an LLM role-plays a plaintiff holding 'hidden facts' and answers ONLY what
the agent asks. Because we know the hidden facts, we know exactly what the agent SHOULD
have asked, which lets us measure recall, not just "it looked fine".

    uv run python evals/simulate.py car_accident
    uv run python evals/simulate.py car_accident --max-turns 14

Writes outputs/runs/<timestamp>-<persona>-sim.md (transcript + metrics).
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import yaml
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
load_dotenv(ROOT / ".env")

from agent.llm import AnthropicLLM  # noqa: E402
from agent.orchestrator import OPENING_MESSAGE, Orchestrator, Session  # noqa: E402
from agent.render import save  # noqa: E402
from agent.state import FieldStatus, Phase  # noqa: E402

SIM_SYSTEM = """את/ה משחק/ת תובע/ת: אדם פרטי שמדבר עם עוזר ממוחשב לניסוח כתב תביעה קטנה.
יש לך עובדות (HIDDEN_FACTS). הכללים:
- ענה/עני **רק** על מה שנשאלת, בקצרה, כמו בצ'אט. אל תתנדב/י מידע שלא נשאל.
- אם שואלים על משהו שאינו ב-HIDDEN_FACTS: עני/ה "לא יודע/ת" (אל תמציא/י).
- כשמוצג לך סיכום לאישור: אם הוא נכון, ענה/עני "מאשר/ת". אם יש טעות, תקן/י אותה בקצרה.
- לעולם אל תצא/י מהדמות. אל תזכיר/י שאת/ה סימולציה.
- התנהגות: {behavior}
"""


def run(persona_id: str, max_turns: int) -> Path:
    persona = yaml.safe_load((ROOT / "evals" / "personas" / f"{persona_id}.yaml").read_text(encoding="utf-8"))
    agent_llm, user_llm = AnthropicLLM(), AnthropicLLM()
    orch, s = Orchestrator(agent_llm), Session()
    sim_system = SIM_SYSTEM.format(behavior=persona.get("behavior", ""))
    out = [f"# Simulation: {persona['title']}", "", f"🤖 {OPENING_MESSAGE}", ""]
    t0 = time.time()
    user_msg = persona["opening"]
    asked_keys: list[str] = []

    for _ in range(max_turns):
        out += [f"👤 {user_msg}", ""]
        r = orch.handle(s, user_msg)
        asked_keys += [q.key for q in r.questions]
        out += [f"🤖 {r.reply}", "", f"> planner: {[q.key for q in r.questions]}", f"> notes: {r.change_notes}", ""]
        if r.phase in (Phase.DRAFT, Phase.STOPPED):
            break
        transcript = "\n".join(f"{'עוזר' if role == 'assistant' else 'אני'}: {t}" for role, t in s.history[-6:])
        user_msg = user_llm.text(system=sim_system, purpose="sim_user", effort="low",
                                 user=json.dumps({"HIDDEN_FACTS": persona["hidden_facts"],
                                                  "CONVERSATION_SO_FAR": transcript,
                                                  "TASK": "כתוב/כתבי את התשובה הבאה שלך לעוזר."},
                                                 ensure_ascii=False, indent=1))

    if s.state.phase == Phase.DRAFT:
        d = orch.draft(s)
        paths = save(d, s.state)
        out += ["---", "## Claim", d.claim_md, "---", "## QA"]
        out += [f"- {h}" for h in s.qa.history]
        if s.qa.judge:
            out += [f"- judge {sc.criterion}: {sc.score} {[f.problem for f in sc.findings]}" for sc in s.qa.judge.scores]
        out += [f"- placeholders: {d.placeholders}", f"- assumptions: {s.content.assumptions}",
                f"- files: {paths['claim_docx'].name}"]

    must = persona.get("must_ask", [])
    covered = [k for k in must if k in asked_keys or s.state.field(k).status == FieldStatus.PROVIDED]
    out += ["", "## Metrics",
            f"- must-ask recall: {len(covered)}/{len(must)} (missed: {[k for k in must if k not in covered]})",
            f"- gap finder added: {[f.key for f in s.state.extra_specs]}",
            f"- questions per turn: {s.state.questions_per_turn} (max {max(s.state.questions_per_turn or [0])})",
            f"- turns: {s.state.turns} | final phase: {s.state.phase.value}",
            f"- agent cost: ${agent_llm.usage.total_cost:.3f} | sim-user cost: ${user_llm.usage.total_cost:.3f}"
            f" | wall: {time.time() - t0:.0f}s"]
    runs = ROOT / "outputs" / "runs"
    runs.mkdir(parents=True, exist_ok=True)
    path = runs / f"{time.strftime('%Y%m%d-%H%M%S')}-{persona_id}-sim.md"
    path.write_text("\n".join(out), encoding="utf-8")
    print("\n".join(out))
    print(f"\n📝 {path}")
    return path


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("persona")
    ap.add_argument("--max-turns", type=int, default=14)
    a = ap.parse_args()
    run(a.persona, a.max_turns)
