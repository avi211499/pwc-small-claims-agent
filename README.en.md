# Small Claims AI Agent

[עברית](README.md)

A Hebrew-language AI agent that interviews a private individual, identifies what is missing from their case, asks focused follow-up questions, and drafts a statement of claim for Israel's Small Claims Court. Built as a PwC Tax Tech home assignment.

**Architecture principle:** deterministic code decides *what* is missing; the LLM decides *how* to ask.

📊 **Presentation:** [Small-claims AI agent (PDF, Hebrew)](docs/small-claims-agent-presentation.pdf)

## Key features

- Guided Hebrew interview with a live "what the agent knows" panel (Streamlit, full RTL)
- Deterministic rules engine for procedure (claim ceiling, limitation periods, standing) — no legal rules left to the model
- Human confirmation gate before drafting; every drafted paragraph traces back to source fields
- QA layer: deterministic validators plus an LLM judge with a 5-criterion rubric and a bounded revision loop
- Export to DOCX and PDF with full RTL support, plus a filing guide
- Eval harness with 11 simulated personas and a markdown report

## Stack

Python · Streamlit · Anthropic Claude API · Jinja2 · Pydantic · pytest · uv

## How to run

```bash
uv sync
cp .env.example .env   # add your ANTHROPIC_API_KEY
uv run streamlit run app/streamlit_app.py   # http://localhost:8501
uv run pytest                               # tests (no API key needed)
```

Preview without an API key: `http://localhost:8501/?preview=1`

## Status

11/11 eval personas passed (judge average 4.33/5). All 48 legal sources verified against the official text. See the [Hebrew README](README.md) for full architecture, design decisions, and measured results.
