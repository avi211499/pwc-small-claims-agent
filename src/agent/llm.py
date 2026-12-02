"""Thin wrapper around the Anthropic API.

Every model call in the project goes through here, so that:
- the model / provider can be swapped in one place
- every call is logged (tokens, cost, latency), with PII masked
- refusals and truncation are handled consistently
- tests can inject a FakeLLM with no network access
"""

from __future__ import annotations

import json
import os
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol, TypeVar

from pydantic import BaseModel

T = TypeVar("T", bound=BaseModel)

DEFAULT_MODEL = "claude-opus-5-5"
FAST_MODEL = "claude-sonnet-5-5"

# Model per stage: the fast model only where a mistake is harmless and latency is felt
# (phrasing questions the code already chose). Stages whose output becomes facts or the
# document itself (extract, gap_finder, draft, revise, judge) stay on the strong model.
STAGE_MODELS = {
    "interview": FAST_MODEL,
}
LOG_DIR = Path(__file__).resolve().parents[2] / "logs"

# $ per 1M tokens: (input, output, cache_read, cache_write_5m)
PRICES = {
    "claude-opus-5-5": (4.00, 20.00, 0.20, 5.00),
    "claude-sonnet-5-5": (2.00, 10.00, 0.10, 2.50),
    "claude-haiku-5-5": (0.10, 0.50, 0.01, 0.125),
}

PROMPTS_DIR = Path(__file__).resolve().parents[2] / "prompts"


def load_prompt(name: str) -> str:
    return (PROMPTS_DIR / f"{name}.md").read_text(encoding="utf-8")


class LLMError(RuntimeError):
    pass


class LLMRefusal(LLMError):
    pass


@dataclass
class CallStats:
    purpose: str
    model: str
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    latency_s: float = 0.0

    @property
    def cost_usd(self) -> float:
        p_in, p_out, p_cr, p_cw = PRICES.get(self.model, PRICES[DEFAULT_MODEL])
        return (self.input_tokens * p_in + self.output_tokens * p_out
                + self.cache_read_tokens * p_cr + self.cache_write_tokens * p_cw) / 1_000_000


@dataclass
class UsageTracker:
    calls: list[CallStats] = field(default_factory=list)

    @property
    def total_cost(self) -> float:
        return round(sum(c.cost_usd for c in self.calls), 4)

    @property
    def total_latency(self) -> float:
        return round(sum(c.latency_s for c in self.calls), 1)


class LLM(Protocol):
    usage: UsageTracker

    def parse(self, *, system: str, user: str, output_model: type[T], effort: str,
              purpose: str) -> T: ...

    def text(self, *, system: str, user: str, effort: str, purpose: str) -> str: ...


# ---------------------------------------------------------------------------
# PII masking for logs (Amendment 13: don't keep IDs / phones / emails in logs)
_PII_PATTERNS = [
    (re.compile(r"\b\d{9}\b"), "<ID>"),                                   # ת"ז
    (re.compile(r"\b0\d{1,2}-?\d{7}\b"), "<PHONE>"),                      # טלפון
    (re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+"), "<EMAIL>"),
]


def mask_pii(text: str) -> str:
    for pattern, repl in _PII_PATTERNS:
        text = pattern.sub(repl, text)
    return text


class AnthropicLLM:
    """Claude via the official SDK. Uses server-side refusal fallbacks and prompt caching."""

    def __init__(self, model: str | None = None, log_dir: Path = LOG_DIR):
        import anthropic  # imported lazily so tests don't need credentials

        # CLAIMS_MODEL (or an explicit model) forces one model for every stage
        self.model = model or os.getenv("CLAIMS_MODEL", DEFAULT_MODEL)
        self.single_model = bool(model or os.getenv("CLAIMS_MODEL"))
        self.fast_model = os.getenv("CLAIMS_FAST_MODEL", FAST_MODEL)
        self.client = anthropic.Anthropic(max_retries=3)  # retries 429 / 5xx / network
        self.usage = UsageTracker()
        self.log_dir = log_dir
        self.log_dir.mkdir(exist_ok=True)
        self.log_file = self.log_dir / f"calls-{time.strftime('%Y%m%d')}.jsonl"

    def model_for(self, purpose: str) -> str:
        if self.single_model or purpose not in STAGE_MODELS:
            return self.model
        return self.fast_model

    def _common_kwargs(self, system: str, effort: str, purpose: str) -> dict:
        return dict(
            model=self.model_for(purpose),
            max_tokens=16000,
            system=system,
            output_config={"effort": effort},
            cache_control={"type": "ephemeral"},          # system prompts are static -> cache hits
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",                          # policy false-positive -> retried on fallback model
        )

    def _record(self, purpose: str, response, started: float, user: str, output: str) -> None:
        u = response.usage
        stats = CallStats(
            purpose=purpose,
            model=response.model,
            input_tokens=u.input_tokens or 0,
            output_tokens=u.output_tokens or 0,
            cache_read_tokens=getattr(u, "cache_read_input_tokens", 0) or 0,
            cache_write_tokens=getattr(u, "cache_creation_input_tokens", 0) or 0,
            latency_s=round(time.time() - started, 2),
        )
        self.usage.calls.append(stats)
        entry = {
            "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "purpose": purpose,
            "model": stats.model,
            "request_id": getattr(response, "_request_id", None),
            "stop_reason": response.stop_reason,
            "tokens": {"in": stats.input_tokens, "out": stats.output_tokens,
                       "cache_read": stats.cache_read_tokens, "cache_write": stats.cache_write_tokens},
            "cost_usd": round(stats.cost_usd, 5),
            "latency_s": stats.latency_s,
            "user": mask_pii(user)[:2000],
            "output": mask_pii(output)[:4000],
        }
        with self.log_file.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")

    @staticmethod
    def _check_stop(response, purpose: str) -> None:
        if response.stop_reason == "refusal":
            raise LLMRefusal(f"{purpose}: model declined the request")
        if response.stop_reason == "max_tokens":
            raise LLMError(f"{purpose}: output truncated (max_tokens)")

    def parse(self, *, system: str, user: str, output_model: type[T], effort: str,
              purpose: str) -> T:
        started = time.time()
        response = self.client.beta.messages.parse(
            messages=[{"role": "user", "content": user}],
            output_format=output_model,
            **self._common_kwargs(system, effort, purpose),
        )
        self._check_stop(response, purpose)
        parsed = response.parsed_output
        if parsed is None:
            raise LLMError(f"{purpose}: no structured output returned")
        self._record(purpose, response, started, user, parsed.model_dump_json())
        return parsed

    def text(self, *, system: str, user: str, effort: str, purpose: str) -> str:
        started = time.time()
        response = self.client.beta.messages.create(
            messages=[{"role": "user", "content": user}],
            **self._common_kwargs(system, effort, purpose),
        )
        self._check_stop(response, purpose)
        out = "".join(b.text for b in response.content if b.type == "text").strip()
        self._record(purpose, response, started, user, out)
        return out
