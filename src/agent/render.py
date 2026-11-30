"""Renders the statement of claim and the filing guide (Markdown) from State + DraftContent.

Everything that must be exactly right (parties' details, amounts, annex list,
jurisdiction) is filled here from the State, never by the LLM.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, StrictUndefined

from . import knowledge, rules
from .drafter import DraftContent, annexes, titles
from .state import ClaimState, FieldStatus

TEMPLATES_DIR = Path(__file__).resolve().parents[2] / "templates"
OUTPUTS_DIR = Path(__file__).resolve().parents[2] / "outputs"
HEBREW_LETTERS = "אבגדהוזחטי"
PLACEHOLDER_RE = re.compile(r"\[יש להשלים: ([^\]]+)\]")

_env = Environment(loader=FileSystemLoader(TEMPLATES_DIR), undefined=StrictUndefined,
                   trim_blocks=True, lstrip_blocks=True, keep_trailing_newline=True)


def placeholder(label: str) -> str:
    return f"[יש להשלים: {label}]"


def money(x: float) -> str:
    return f"{x:,.0f}" if float(x).is_integer() else f"{x:,.2f}"


def amount_display(state: ClaimState) -> str:
    """The claimed amount as printed (the template appends ' ₪'). Items whose amount the user doesn't
    know stay visible as a placeholder instead of silently dropping out of the total."""
    s = money(state.amount_in_claim())
    unknown = state.unknown_damages()
    if unknown:
        s += " + " + placeholder("סכום " + ", ".join(d.label for d in unknown))
    return s


def _v(state: ClaimState, key: str, label: str) -> str:
    fv = state.fields.get(key)
    if fv and fv.status == FieldStatus.PROVIDED and fv.value:
        return fv.value
    return placeholder(label)


@dataclass
class RenderedDraft:
    claim_md: str
    guide_md: str
    placeholders: list[str]
    unverified_sources: list[str]


def _context(state: ClaimState, content: DraftContent) -> dict:
    cfg = knowledge.procedure_config()
    t = titles(state)
    city = rules.suggest_court_city(state)
    court_city = city or placeholder("עיר בית המשפט")

    total = state.total_claimed()
    waived = state.ceiling_waived and total > cfg.small_claims_ceiling_ils

    defendant_name = state.value("defendant_legal_name") or _v(state, "defendant_name", "שם הנתבע")
    id_label = "ח.פ." if t.defendant_is_company else "ע.מ." if t.defendant_is_sole_trader else 'ת"ז'

    if city:
        where = (f"מנהלת את עסקה ב{city}" if t.defendant_is_company
                 else f"מנהל את עסקו ב{city}" if t.defendant_is_sole_trader else f"מתגורר ב{city}")
        jurisdiction_text = f"לבית משפט נכבד זה סמכות מקומית לדון בתביעה, שכן {t.defendant} {where}."
    else:
        jurisdiction_text = ("לבית משפט נכבד זה סמכות מקומית לדון בתביעה, שכן "
                             + placeholder("מקום המגורים או העסק של הנתבע, או מקום האירוע") + ".")

    # Section letters shift when the (optional) settlement section is absent
    sections = ["parties", "facts"] + (["settlement"] if content.settlement_attempts else []) \
        + ["grounds", "relief", "jurisdiction", "annexes"]
    letters = {name: HEBREW_LETTERS[i] for i, name in enumerate(sections)}

    return dict(
        court_city=court_city,
        t={
            "plaintiff": t.plaintiff,
            "plaintiff_short": t.plaintiff.removeprefix("ה"),          # "לשלם לתובע"
            "defendant": t.defendant,
            "defendant_obj": "ה" if t.defendant == "הנתבעת" else "ו",  # ולחייבה / ולחייבו
        },
        plaintiff={
            "name": _v(state, "plaintiff_full_name", "שם מלא"),
            "id": _v(state, "plaintiff_id_number", 'מספר ת"ז'),
            "address": _v(state, "plaintiff_address", "כתובת"),
            "phone": _v(state, "plaintiff_phone", "טלפון"),
            "email": _v(state, "plaintiff_email", 'דוא"ל'),
        },
        defendant={
            "name": defendant_name,
            "id": _v(state, "defendant_id_number", f"{id_label} של {t.defendant}"),
            "id_label": id_label,
            # "not relevant" (e.g. a private person, user said skip): don't print an ID placeholder
            "show_id": state.field("defendant_id_number").status != FieldStatus.NOT_APPLICABLE,
            "address": _v(state, "defendant_address", "כתובת הנתבע"),
            "phone": state.value("defendant_phone"),
        },
        content=content,
        amount_str=amount_display(state),
        damages=[{"label": d.label, "amount": money(d.amount_ils) + " ₪" if d.amount_ils is not None
                  else placeholder("סכום " + d.label)} for d in state.damages],
        waived=waived,
        waived_amount=money(total - cfg.small_claims_ceiling_ils) if waived else "0",
        jurisdiction_text=jurisdiction_text,
        annexes=annexes(state),
        letters=letters,
    )


def render(state: ClaimState, content: DraftContent, qa_notes: list[str] | None = None) -> RenderedDraft:
    cfg = knowledge.procedure_config()
    ctx = _context(state, content)
    claim_md = _env.get_template("claim.md.j2").render(**ctx)
    claim_md = re.sub(r"\n{3,}", "\n\n", claim_md)

    placeholders = list(dict.fromkeys(PLACEHOLDER_RE.findall(claim_md)))
    srcs = knowledge.legal_sources()
    unverified = [srcs[g.source_id].cite_he for g in content.legal_grounds
                  if g.source_id in srcs and not srcs[g.source_id].verified]
    flags = [f.message_he for f in state.flags if f.severity in ("warning", "info")]

    guide_md = _env.get_template("filing_guide.md.j2").render(
        placeholders=placeholders,
        assumptions=content.assumptions,
        court_city=ctx["court_city"],
        amount_str=ctx["amount_str"],
        fee_str=money(rules.fee_ils(state.amount_in_claim())),
        cfg=cfg,
        fee_percent_str=f"{cfg.fee_percent:g}",
        annexes=ctx["annexes"],
        flags=flags,
        unverified_sources=list(dict.fromkeys(unverified)),
        qa_notes=qa_notes or [],
    )
    guide_md = re.sub(r"\n{3,}", "\n\n", guide_md)
    return RenderedDraft(claim_md=claim_md, guide_md=guide_md, placeholders=placeholders,
                         unverified_sources=list(dict.fromkeys(unverified)))


def save(rendered: RenderedDraft, state: ClaimState, out_dir: Path = OUTPUTS_DIR) -> dict[str, Path]:
    out_dir.mkdir(exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    base = f"{stamp}-{state.claim_type or 'claim'}"
    paths = {
        "claim_md": out_dir / f"{base}-כתב-תביעה.md",
        "guide_md": out_dir / f"{base}-הנחיות-הגשה.md",
        "state_json": out_dir / f"{base}-state.json",
    }
    paths["claim_md"].write_text(rendered.claim_md, encoding="utf-8")
    paths["guide_md"].write_text(rendered.guide_md, encoding="utf-8")
    paths["state_json"].write_text(state.model_dump_json(indent=1), encoding="utf-8")

    from .export import to_docx, to_pdf
    paths["claim_docx"] = to_docx(rendered.claim_md, out_dir / f"{base}-כתב-תביעה.docx")
    paths["guide_docx"] = to_docx(rendered.guide_md, out_dir / f"{base}-הנחיות-הגשה.docx")
    try:
        paths["claim_pdf"] = to_pdf(rendered.claim_md, out_dir / f"{base}-כתב-תביעה.pdf")
    except FileNotFoundError as exc:      # no Hebrew TTF on this machine: DOCX is the main deliverable
        print(f"⚠️  PDF skipped: {exc}")
    return paths
