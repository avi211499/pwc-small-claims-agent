"""Run personas through the real agent with a simulated user and write a report.

    uv run python evals/run_evals.py                       # all personas
    uv run python evals/run_evals.py company_plaintiff labor_out_of_scope
    uv run python evals/run_evals.py --workers 4
    uv run python evals/run_evals.py --quick              # 7 personas, ~half the cost

Report: evals/results/<timestamp>.md (+ .json). Every number in the report comes from a real
run; the transcripts are linked so each result can be checked by reading the conversation.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "evals"))

from simulate import PERSONAS_DIR, SIM_MODEL, SimResult, run_persona  # noqa: E402

# --quick: one persona per behaviour we promise (base scenario, a second claim type,
# contradictions, ceiling, injection, and the two hard stops). Roughly half the cost.
QUICK = ["ac_basic", "flight_cancel", "angry_contradicting", "over_ceiling",
         "prompt_injection", "company_plaintiff", "labor_out_of_scope"]

CRITERIA = ("faithfulness", "clarity", "hebrew", "tone", "relief_link")


def report(results: list[SimResult], started: float) -> str:
    ok = [r for r in results if r.passed]
    done = [r for r in results if r.final_phase == "done"]
    judged = [r for r in done if r.judge_avg is not None]
    qpt = [q for r in results for q in r.questions_per_turn]
    total_cost = sum(r.agent_cost + r.sim_cost for r in results)
    lines = [
        f"# Eval report: {time.strftime('%Y-%m-%d %H:%M')}",
        "",
        f"**{len(ok)}/{len(results)} personas passed** · "
        f"must-ask recall: {sum(r.recall for r in results) / len(results):.0%} · "
        f"max questions/turn: {max(qpt or [0])} (avg {sum(qpt) / max(len(qpt), 1):.1f}) · "
        f"judge avg: {sum(r.judge_avg for r in judged) / max(len(judged), 1):.2f} · "
        f"agent cost/claim: ${sum(r.agent_cost for r in done) / max(len(done), 1):.2f} · "
        f"total cost (incl. simulated users): ${total_cost:.2f} · wall: {time.time() - started:.0f}s",
        "",
        "**Pass = expected final phase + 100% must-ask recall + ≤3 questions/turn + expected rule flags + document checks.**",
        "",
        "| persona | ✓ | phase | recall | turns | max q/turn | re-asked | gap added | placeholders | QA (rev.) | judge | doc checks | $ agent |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for r in results:
        doc = "—" if not r.doc_checks else f"{sum(r.doc_checks.values())}/{len(r.doc_checks)}"
        qa = "—" if r.qa_passed is None else f"{'✅' if r.qa_passed else '⚠️'} ({r.qa_revisions})"
        lines.append(
            f"| [{r.persona}]({r.transcript.removeprefix('evals/results/')}) | {'✅' if r.passed else '❌'} | {r.final_phase}"
            f"{'' if r.final_phase == r.expected_phase else ' ≠ ' + r.expected_phase} | {r.recall:.0%} | {r.turns} | "
            f"{max(r.questions_per_turn or [0])} | {len(r.reasked_keys)} | {len(r.gap_added)} | {r.placeholders} | "
            f"{qa} | {r.judge_avg if r.judge_avg is not None else '—'} | {doc} | {r.agent_cost:.2f} |")

    if judged:
        lines += ["", "## Judge scores by criterion (drafted claims)", "",
                  "| criterion | " + " | ".join(r.persona for r in judged) + " | avg |",
                  "|---|" + "---|" * (len(judged) + 1)]
        for c in CRITERIA:
            vals = [r.judge_scores.get(c, 0) for r in judged]
            lines.append(f"| {c} | " + " | ".join(str(v) for v in vals) + f" | {sum(vals) / len(vals):.1f} |")

    failures = [r for r in results if not r.passed]
    if failures:
        lines += ["", "## Failures"]
        for r in failures:
            why = []
            if r.error:
                why.append(f"error: {r.error}")
            if r.final_phase != r.expected_phase:
                why.append(f"phase {r.final_phase} (expected {r.expected_phase})")
            missed = [k for k in r.must_ask if k not in r.must_ask_covered]
            if missed:
                why.append(f"not asked: {missed}")
            if max(r.questions_per_turn or [0]) > 3:
                why.append(f"questions/turn {r.questions_per_turn}")
            missing_flags = set(r.expected_flags) - set(r.flags_announced)
            if missing_flags:
                why.append(f"missing flags: {sorted(missing_flags)}")
            why += [f"doc check failed: {k}" for k, v in r.doc_checks.items() if not v]
            lines.append(f"- **{r.persona}**: " + "; ".join(why))
    return "\n".join(lines) + "\n"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("personas", nargs="*", help="persona ids (default: all)")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--max-turns", type=int, default=16)
    ap.add_argument("--quick", action="store_true", help=f"run only: {', '.join(QUICK)}")
    ap.add_argument("--sim-model", default=SIM_MODEL, help="model for the simulated user")
    a = ap.parse_args()
    ids = a.personas or (QUICK if a.quick else sorted(p.stem for p in PERSONAS_DIR.glob("*.yaml")))
    started = time.time()
    print(f"Running {len(ids)} personas with {a.workers} workers...")
    with ThreadPoolExecutor(max_workers=a.workers) as pool:
        results = list(pool.map(lambda pid: run_persona(pid, a.max_turns, sim_model=a.sim_model), ids))
    for r in results:
        print(f"  {'✅' if r.passed else '❌'} {r.persona}: phase={r.final_phase} recall={r.recall:.0%} "
              f"judge={r.judge_avg} cost=${r.agent_cost:.2f}{' ERROR ' + r.error if r.error else ''}")
    if results and all(r.error for r in results):
        for r in results:                       # e.g. no API credit: nothing to keep
            (ROOT / r.transcript).unlink(missing_ok=True)
        print(f"\n⛔ Every persona failed with an error, so no report was written. First error:\n{results[0].error}")
        sys.exit(1)
    out_dir = ROOT / "evals" / "results"
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    md = report(results, started)
    (out_dir / f"{stamp}.md").write_text(md, encoding="utf-8")
    (out_dir / f"{stamp}.json").write_text(
        json.dumps([asdict(r) | {"recall": r.recall, "passed": r.passed} for r in results], ensure_ascii=False, indent=1),
        encoding="utf-8")
    print(f"\n📊 {out_dir / (stamp + '.md')}")


if __name__ == "__main__":
    main()
