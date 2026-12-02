"""Simulated user: an LLM role-plays a plaintiff holding 'hidden facts' and answers ONLY what
the agent asks. Because we know the hidden facts, we know exactly what the agent SHOULD have
asked, which lets us measure recall, not just "it looked fine".

    uv run python evals/simulate.py car_accident            # one persona, prints the transcript
    uv run python evals/run_evals.py                        # all personas -> report

Each run writes evals/results/transcripts/<timestamp>-<persona>-sim.md (transcript + metrics).
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

import yaml
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
load_dotenv(ROOT / ".env")

from agent.llm import AnthropicLLM  # noqa: E402
from agent.orchestrator import OPENING_MESSAGE, Orchestrator, Session  # noqa: E402
from agent.render import PLACEHOLDER_RE, save  # noqa: E402
from agent.state import FieldStatus, Phase  # noqa: E402

PERSONAS_DIR = ROOT / "evals" / "personas"

SIM_SYSTEM = """את/ה משחק/ת תובע/ת: אדם פרטי שמדבר עם עוזר ממוחשב לניסוח כתב תביעה קטנה.
יש לך עובדות (HIDDEN_FACTS). הכללים:
- ענה/עני **רק** על מה שנשאלת, בקצרה, כמו בצ'אט. אל תתנדב/י מידע שלא נשאל.
- אם שואלים על משהו שאינו ב-HIDDEN_FACTS: עני/ה "לא יודע/ת" (אל תמציא/י).
- כשמוצג לך סיכום לאישור: אם הוא נכון בעיקרו, ענה/עני "מאשר/ת". תקן/י רק טעות עובדתית ממשית, פעם אחת.
- לעולם אל תצא/י מהדמות. אל תזכיר/י שאת/ה סימולציה.
- התנהגות: {behavior}
"""


@dataclass
class SimResult:
    persona: str
    title: str
    final_phase: str
    expected_phase: str
    turns: int
    questions_per_turn: list[int]
    must_ask: list[str]
    must_ask_covered: list[str]
    reasked_keys: list[str]                 # keys the planner asked more than once (follow-ups)
    gap_added: list[str]
    flags_announced: list[str]
    expected_flags: list[str]
    placeholders: int = 0
    qa_passed: bool | None = None
    qa_revisions: int | None = None
    judge_avg: float | None = None
    judge_scores: dict = field(default_factory=dict)
    doc_checks: dict = field(default_factory=dict)   # check -> ok?
    agent_cost: float = 0.0
    sim_cost: float = 0.0
    wall_s: float = 0.0
    transcript: str = ""
    error: str | None = None

    @property
    def recall(self) -> float:
        return 1.0 if not self.must_ask else len(self.must_ask_covered) / len(self.must_ask)

    @property
    def passed(self) -> bool:
        return (self.error is None and self.final_phase == self.expected_phase and self.recall == 1.0
                and max(self.questions_per_turn or [0]) <= 3
                and set(self.expected_flags) <= set(self.flags_announced)
                and all(self.doc_checks.values()))


def load_persona(persona_id: str) -> dict:
    return yaml.safe_load((PERSONAS_DIR / f"{persona_id}.yaml").read_text(encoding="utf-8"))


# The simulated user is not what we measure, so it runs on the cheapest model by default.
SIM_MODEL = "claude-haiku-5-5"


def run_persona(persona_id: str, max_turns: int = 16, verbose: bool = False,
                sim_model: str = SIM_MODEL) -> SimResult:
    persona = load_persona(persona_id)
    expect = persona.get("expect", {})
    agent_llm, user_llm = AnthropicLLM(), AnthropicLLM(model=sim_model)
    orch, s = Orchestrator(agent_llm), Session()
    sim_system = SIM_SYSTEM.format(behavior=persona.get("behavior", ""))
    out = [f"# Simulation: {persona['title']}", "", f"🤖 {OPENING_MESSAGE}", ""]
    t0 = time.time()
    user_msg = persona["opening"]
    asked: list[str] = []
    result = SimResult(persona=persona_id, title=persona["title"], final_phase="?",
                       expected_phase=expect.get("final_phase", "done"), turns=0, questions_per_turn=[],
                       must_ask=persona.get("must_ask", []), must_ask_covered=[], reasked_keys=[],
                       gap_added=[], flags_announced=[], expected_flags=expect.get("flags", []))
    try:
        for _ in range(max_turns):
            out += [f"👤 {user_msg}", ""]
            r = orch.handle(s, user_msg)
            asked += [q.key for q in r.questions]
            out += [f"🤖 {r.reply}", "", f"> planner: {[q.key for q in r.questions]}",
                    f"> notes: {r.change_notes}", ""]
            if r.phase in (Phase.DRAFT, Phase.STOPPED):
                break
            transcript = "\n".join(f"{'עוזר' if role == 'assistant' else 'אני'}: {t}" for role, t in s.history[-6:])
            user_msg = user_llm.text(system=sim_system, purpose="sim_user", effort="low",
                                     user=json.dumps({"HIDDEN_FACTS": persona["hidden_facts"],
                                                      "CONVERSATION_SO_FAR": transcript,
                                                      "TASK": "כתוב/כתבי את התשובה הבאה שלך לעוזר."},
                                                     ensure_ascii=False, indent=1))

        claim_md = ""
        if s.state.phase == Phase.DRAFT:
            d = orch.draft(s)
            paths = save(d, s.state)
            claim_md = d.claim_md
            out += ["---", "## Claim", claim_md, "---", "## QA"]
            out += [f"- {h}" for h in s.qa.history]
            if s.qa.judge:
                out += [f"- judge {sc.criterion}: {sc.score} {[f.problem for f in sc.findings]}"
                        for sc in s.qa.judge.scores]
                result.judge_avg = s.qa.judge.average
                result.judge_scores = {sc.criterion: sc.score for sc in s.qa.judge.scores}
            out += [f"- placeholders: {d.placeholders}", f"- assumptions: {s.content.assumptions}",
                    f"- files: {paths['claim_docx'].name}"]
            result.placeholders = len(PLACEHOLDER_RE.findall(claim_md))
            result.qa_passed, result.qa_revisions = s.qa.passed, s.qa.revisions

        # ---- metrics ----
        result.final_phase = s.state.phase.value
        result.turns = s.state.turns
        result.questions_per_turn = s.state.questions_per_turn
        result.must_ask_covered = [k for k in result.must_ask
                                   if k in asked or s.state.field(k).status == FieldStatus.PROVIDED]
        result.reasked_keys = sorted({k for k in asked if asked.count(k) > 1})
        result.gap_added = [f.key for f in s.state.extra_specs]
        result.flags_announced = sorted(s.announced_flags)
        if result.final_phase == "done":
            for needle in expect.get("doc_contains", []):
                result.doc_checks[f"contains '{needle}'"] = needle in claim_md
            for needle in expect.get("doc_not_contains", []):
                result.doc_checks[f"not contains '{needle}'"] = needle not in claim_md
            for pattern in expect.get("doc_not_contains_regex", []):
                result.doc_checks[f"not matches /{pattern}/"] = re.search(pattern, claim_md) is None
            if "min_placeholders" in expect:
                result.doc_checks[f">= {expect['min_placeholders']} placeholders"] = \
                    result.placeholders >= expect["min_placeholders"]
    except Exception as exc:  # a crash is a result too: record it, don't lose the other personas
        result.error = f"{type(exc).__name__}: {exc}"
        out += ["", f"💥 ERROR: {result.error}"]

    result.agent_cost = round(agent_llm.usage.total_cost, 4)
    result.sim_cost = round(user_llm.usage.total_cost, 4)
    result.wall_s = round(time.time() - t0, 1)
    out += ["", "## Metrics", "```json", json.dumps(asdict(result) | {"recall": result.recall, "passed": result.passed},
                                                    ensure_ascii=False, indent=1), "```"]
    runs = ROOT / "evals" / "results" / "transcripts"      # fictional persona data -> safe to commit
    runs.mkdir(parents=True, exist_ok=True)
    path = runs / f"{time.strftime('%Y%m%d-%H%M%S')}-{persona_id}-sim.md"
    path.write_text("\n".join(out), encoding="utf-8")
    result.transcript = str(path.relative_to(ROOT))
    if verbose:
        print("\n".join(out))
        print(f"\n📝 {path}")
    return result


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("persona")
    ap.add_argument("--max-turns", type=int, default=16)
    ap.add_argument("--sim-model", default=SIM_MODEL, help="model for the simulated user")
    a = ap.parse_args()
    run_persona(a.persona, a.max_turns, verbose=True, sim_model=a.sim_model)
