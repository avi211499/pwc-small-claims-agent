"""Run a scripted conversation through the REAL agent (real model) and save a transcript.

    uv run python scripts/run_scenario.py                 # the assignment's air-conditioner scenario
    uv run python scripts/run_scenario.py --dry           # PreviewLLM, no API calls

Output: outputs/runs/<timestamp>-transcript.md (+ the claim files in outputs/).
The user messages are fixed, so differences between runs come from the agent only.
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
load_dotenv(ROOT / ".env")

from agent.orchestrator import OPENING_MESSAGE, Orchestrator, Session  # noqa: E402
from agent.preview import SCRIPT_USER_MESSAGES, PreviewLLM  # noqa: E402
from agent.render import save  # noqa: E402
from agent.state import Phase  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry", action="store_true", help="use the scripted PreviewLLM (no API calls)")
    args = ap.parse_args()

    if args.dry:
        llm = PreviewLLM()
    else:
        from agent.llm import AnthropicLLM
        llm = AnthropicLLM()
    orch, s = Orchestrator(llm), Session()
    out: list[str] = [f"# Transcript ({'dry' if args.dry else llm.model})", "", f"🤖 {OPENING_MESSAGE}", ""]
    t0 = time.time()

    for msg in SCRIPT_USER_MESSAGES:
        out += [f"👤 {msg}", ""]
        r = orch.handle(s, msg)
        out += [f"🤖 {r.reply}", "", f"> planner: {[q.key for q in r.questions]}", f"> notes: {r.change_notes}", ""]
        if r.phase == Phase.DRAFT:
            d = orch.draft(s)
            paths = save(d, s.state)
            out += ["---", "## Claim", d.claim_md, "---", "## QA"]
            out += [f"- {h}" for h in s.qa.history]
            out += [f"- {i.code}: {i.message_he} ({i.where})" for i in s.qa.final_issues if i.severity != "info"]
            if s.qa.judge:
                out += [f"- judge {sc.criterion}: {sc.score} {[f.problem for f in sc.findings]}"
                        for sc in s.qa.judge.scores]
            out += [f"- assumptions: {s.content.assumptions}", f"- files: {paths['claim_docx'].name}"]
            break
        if r.phase == Phase.STOPPED:
            break

    calls = llm.usage.calls
    out += ["", "## Metrics",
            f"- cost: ${llm.usage.total_cost:.3f} | model time: {llm.usage.total_latency}s | wall: {time.time() - t0:.0f}s"
            f" | calls: {len(calls)}",
            f"- per purpose: { {p: round(sum(c.cost_usd for c in calls if c.purpose == p), 3) for p in sorted({c.purpose for c in calls})} }",
            f"- questions per turn: {s.state.questions_per_turn}",
            f"- final phase: {s.state.phase.value}"]
    runs = ROOT / "outputs" / "runs"
    runs.mkdir(parents=True, exist_ok=True)
    path = runs / f"{time.strftime('%Y%m%d-%H%M%S')}-transcript.md"
    path.write_text("\n".join(out), encoding="utf-8")
    print("\n".join(out))
    print(f"\n📝 {path}")


if __name__ == "__main__":
    main()
