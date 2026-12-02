"""Quality control, layer 1: deterministic validators.

Rule of thumb: whatever can be checked in code is NOT checked by an LLM.
These checks are free, instant and 100% reliable. The LLM judge (judge.py) only
handles what truly needs judgement: clarity, tone, Hebrew quality.

V1  structure       required sections exist and are non-empty
V2  amounts         header == table == relief; every ₪ amount in the text exists in the facts
V3  annexes         every "נספח N" exists; every annex is referenced
V4  legislation     only laws/sections from the allowlist; no case law at all
V5  traceability    every factual paragraph cites real fact keys; every date exists in the facts
V6  placeholders    listed for the user (info)
V7  chronology      dates in the facts section go forward
V8  language        no Markdown leftovers, no English sentences
V9  gender          party titles are consistent with the State
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import date

from . import knowledge
from .drafter import DraftContent, allowed_sources, annexes, facts_payload, titles
from .render import PLACEHOLDER_RE, RenderedDraft, amount_display
from .state import ClaimState

HEB_MONTHS = {"ינואר": 1, "פברואר": 2, "מרץ": 3, "מרס": 3, "אפריל": 4, "מאי": 5, "יוני": 6,
              "יולי": 7, "אוגוסט": 8, "ספטמבר": 9, "אוקטובר": 10, "נובמבר": 11, "דצמבר": 12}
_MONTH_ALT = "|".join(HEB_MONTHS)

CASE_LAW_RE = re.compile(r'(?<![א-ת])[ובלמכש]?(ע"א|רע"א|בג"ץ|בג"צ|ע"פ|רע"פ|דנ"א|ת"א|תא"מ|ת"ק|רת"ק|ע"ע|עע"מ)\s*\d')
LAW_WORD_RE = re.compile(r"(?<![א-ת])([לבו]?)(חוק|תקנות|פקודת)\s+(?=[א-ת(])")
SECTION_RE = re.compile(r"(?:סעיף|סעיפים|תקנה|תקנות)\s+(\d+[א-ת]{0,2})(?:\([^)]*\))?(?:\s*(?:[-–]|ו-?)\s*(\d+[א-ת]{0,2})(?:\([^)]*\))?)?\s+[לב](חוק|תקנות|פקודת)")
FULL_DATE_RE = re.compile(r"\b(\d{1,2})\.(\d{1,2})\.(\d{4})\b")
NUM_DATE_RE = re.compile(r"(?<![\d,])(\d{1,2})[./](\d{1,2})(?:[./](\d{2,4}))?(?![\d,])")
HEB_DATE_RE = re.compile(rf"(\d{{1,2}})\s*(?:[בל]-?)?\s*({_MONTH_ALT})")
AMOUNT_RE = re.compile(r'(\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?\s*(?:₪|ש"ח|שקלים|שקל)')
ANNEX_RE = re.compile(r"נספח\s+(\d+)")
NARRATIVE_SECTIONS = ("parties", "facts", "settlement_attempts", "damages_explanation")


@dataclass
class Issue:
    code: str
    severity: str           # error | warning | info
    message_he: str
    where: str = ""         # e.g. "facts[2]"
    fixable: bool = True    # can the Reviser (LLM) fix it?


def _norm(text: str) -> str:
    """Normalize Hebrew gershayim/geresh to ASCII quotes so regexes match both."""
    return text.replace("״", '"').replace("׳", "'").replace("“", '"').replace("”", '"')


def _narrative(content: DraftContent) -> list[tuple[str, str]]:
    """(location, text) for every LLM-written paragraph."""
    out = [("summary_line", content.summary_line)]
    for sec in NARRATIVE_SECTIONS:
        for i, p in enumerate(getattr(content, sec)):
            out.append((f"{sec}[{i}]", p.text))
    for i, g in enumerate(content.legal_grounds):
        out.append((f"legal_grounds[{i}]", g.text))
    return [(loc, _norm(t)) for loc, t in out]


# ---- V1 -------------------------------------------------------------------
def check_structure(content: DraftContent, rendered: RenderedDraft) -> list[Issue]:
    issues = []
    if not content.summary_line.strip():
        issues.append(Issue("V1_NO_SUMMARY", "error", "חסרה שורת 'מהות התביעה'.", "summary_line"))
    if not content.facts:
        issues.append(Issue("V1_NO_FACTS", "error", "חסר פרק רקע עובדתי.", "facts"))
    if not content.legal_grounds:
        issues.append(Issue("V1_NO_GROUNDS", "warning", "לא נוסחה עילת תביעה. מומלץ לפחות עילה אחת מתוך המקורות המותרים.",
                            "legal_grounds"))
    for heading in ("כתב תביעה", "רקע עובדתי", "עילות התביעה", "הנזק והסעד המבוקש", "סמכות מקומית"):
        if heading not in rendered.claim_md:
            issues.append(Issue("V1_MISSING_SECTION", "error", f"חסר פרק: {heading}", heading, fixable=False))
    return issues


# ---- V2 -------------------------------------------------------------------
def _known_numbers(state: ClaimState) -> set[int]:
    blob = json.dumps(facts_payload(state), ensure_ascii=False).replace(",", "")
    nums = {int(n) for n in re.findall(r"\d+", blob)}
    nums |= {int(round(d.amount_ils)) for d in state.damages if d.amount_ils is not None}
    nums |= {int(round(state.total_claimed())), int(round(state.amount_in_claim())),
             knowledge.procedure_config().small_claims_ceiling_ils}
    return nums


def check_amounts(state: ClaimState, content: DraftContent, rendered: RenderedDraft) -> list[Issue]:
    issues = []
    amount = amount_display(state)
    md = rendered.claim_md
    for label, needle in (("שורת סכום התביעה", f"**סכום התביעה:** {amount} ₪"),
                          ("סה\"כ בטבלה", f"**{amount} ₪**"),
                          ("סעיף הסעד", f"סך של {amount} ₪")):
        if needle not in md:
            issues.append(Issue("V2_AMOUNT_MISMATCH", "error", f"הסכום ב{label} אינו {amount} ₪.", label, fixable=False))
    cfg = knowledge.procedure_config()
    if state.amount_in_claim() > cfg.small_claims_ceiling_ils:
        issues.append(Issue("V2_OVER_CEILING", "error", "הסכום הנתבע גבוה מתקרת התביעות הקטנות.", fixable=False))

    known = _known_numbers(state)
    for loc, text in _narrative(content):
        for raw in AMOUNT_RE.findall(text):
            n = int(raw.replace(",", ""))
            if n not in known:
                issues.append(Issue("V2_UNKNOWN_AMOUNT", "error",
                                    f"הסכום {raw} ₪ אינו מופיע בעובדות שאושרו. יש להסיר אותו או להשתמש בסכום מהעובדות.",
                                    loc))
    return issues


# ---- V3 -------------------------------------------------------------------
def check_annexes(state: ClaimState, content: DraftContent) -> list[Issue]:
    issues = []
    valid = {a["n"] for a in annexes(state)}
    referenced: set[int] = set()
    for loc, text in _narrative(content):
        for raw in ANNEX_RE.findall(text):
            n = int(raw)
            referenced.add(n)
            if n not in valid:
                issues.append(Issue("V3_UNKNOWN_ANNEX", "error",
                                    f"הפניה לנספח {n}, שאינו קיים ברשימת הנספחים (קיימים: {sorted(valid) or 'אין'}).", loc))
    for a in annexes(state):
        if a["n"] not in referenced:
            issues.append(Issue("V3_UNREFERENCED_ANNEX", "warning",
                                f"נספח {a['n']} ({a['label']}) אינו מוזכר בגוף הטקסט. יש להפנות אליו במקום הרלוונטי.",
                                "facts"))
    return issues


# ---- V4 -------------------------------------------------------------------
def _law_name(cite: str) -> str:
    cite = _norm(cite)
    cite = re.sub(r"^(?:סעיף|סעיפים|תקנה|תקנות)\s+\d[\d\-–,\sא-ת()]*?\s*ל(?=חוק|תקנות|פקודת)", "", cite)
    return cite.split(",")[0].strip()


def _allowed_laws(state: ClaimState) -> dict[str, set[str]]:
    """law name -> allowed section numbers ('*' = whole law cited, any section is OK)."""
    laws: dict[str, set[str]] = {}
    for src in allowed_sources(state):
        cite = _norm(src.cite_he)
        name = _law_name(cite)
        short = re.sub(r"\s*\[[^\]]+\]\s*$", "", name)      # "פקודת הנזיקין [נוסח חדש]" -> also "פקודת הנזיקין"
        # "סעיף 11 ל..." / "סעיפים 14-15 ל..." / "סעיפים 7 ו-9 ל..." / "סעיפים 2, 3 ו-7 ל..."
        m = re.match(r"(?:סעיף|סעיפים|תקנה|תקנות)\s+(\d.*?)\s+ל(?=\S)", cite)
        secs = laws.setdefault(name, set())
        if short != name:
            secs = laws.setdefault(short, secs)
        if m:
            for part in re.split(r"\s*,\s*|\s+ו-?", m.group(1)):
                r = re.fullmatch(r"(\d+[א-ת]{0,2})(?:\([^)]*\))?(?:\s*[-–]\s*(\d+[א-ת]{0,2}))?", part.strip())   # "11(ב)" -> 11
                if not r:
                    continue
                a, b = r.group(1), r.group(2)
                if b and a.isdigit() and b.isdigit():
                    secs |= {str(x) for x in range(int(a), int(b) + 1)}
                else:
                    secs.add(a)
        else:
            secs.add("*")
    return laws


def check_legislation(state: ClaimState, content: DraftContent) -> list[Issue]:
    issues = []
    laws = _allowed_laws(state)
    names = sorted(laws, key=len, reverse=True)
    for loc, text in _narrative(content):
        if CASE_LAW_RE.search(text) or "פסק דין" in text or 'פס"ד' in text:
            issues.append(Issue("V4_CASE_LAW", "error", "אסור לאזכר פסיקה. יש להסיר את ההפניה לפסק הדין.", loc))
        for m in LAW_WORD_RE.finditer(text):
            rest = text[m.start(2):]
            match = next((n for n in names if rest.startswith(n)), None)
            if match is None:
                snippet = " ".join(rest.split()[:5])
                issues.append(Issue("V4_UNKNOWN_LAW", "error",
                                    f"אזכור חקיקה שאינו במאגר המאושר: \"{snippet}...\". מותר לאזכר רק: {', '.join(names)}.",
                                    loc))
        for m in SECTION_RE.finditer(text):
            rest = text[m.start(3):]
            match = next((n for n in names if rest.startswith(n)), None)
            if match is None:
                continue  # already reported as unknown law
            allowed = laws[match]
            secs = [m.group(1)] + ([m.group(2)] if m.group(2) else [])
            if "*" not in allowed and any(s not in allowed for s in secs):
                issues.append(Issue("V4_UNKNOWN_SECTION", "error",
                                    f"סעיף {'-'.join(secs)} ל{match} אינו במאגר המאושר (מותר: {', '.join(sorted(allowed))}).",
                                    loc))
    return issues


# ---- V5 -------------------------------------------------------------------
def _day_months(text: str) -> set[tuple[int, int]]:
    text = _norm(text)
    pairs = {(int(d), int(mo)) for d, mo, _ in NUM_DATE_RE.findall(text) if 1 <= int(mo) <= 12 and 1 <= int(d) <= 31}
    pairs |= {(int(d), HEB_MONTHS[mo]) for d, mo in HEB_DATE_RE.findall(text)}
    return pairs


def check_traceability(state: ClaimState, content: DraftContent) -> list[Issue]:
    issues = []
    facts = facts_payload(state)
    valid_keys = set(facts) | {"contacts", "damages", "evidence", "events"}
    for sec in ("facts", "settlement_attempts", "damages_explanation"):
        for i, p in enumerate(getattr(content, sec)):
            loc = f"{sec}[{i}]"
            if not p.source_fields:
                issues.append(Issue("V5_NO_SOURCE", "error", "פסקה עובדתית ללא מקור בעובדות שאושרו.", loc))
            bad = [k for k in p.source_fields if k not in valid_keys]
            if bad:
                issues.append(Issue("V5_BAD_SOURCE", "error",
                                    f"הפסקה מפנה לעובדות שאינן קיימות: {', '.join(bad)}.", loc))
    known_dates = _day_months(json.dumps(facts, ensure_ascii=False))
    for loc, text in _narrative(content):
        for d, mo, y in FULL_DATE_RE.findall(text):
            if (int(d), int(mo)) not in known_dates:
                issues.append(Issue("V5_UNKNOWN_DATE", "error",
                                    f"התאריך {d}.{mo}.{y} אינו מופיע בעובדות שאושרו.", loc))
    return issues


# ---- V7 -------------------------------------------------------------------
def check_chronology(content: DraftContent) -> list[Issue]:
    seq: list[tuple[date, str]] = []
    for sec in ("facts", "settlement_attempts"):
        for i, p in enumerate(getattr(content, sec)):
            dates = FULL_DATE_RE.findall(_norm(p.text))
            if dates:
                d, mo, y = dates[0]
                try:
                    seq.append((date(int(y), int(mo), int(d)), f"{sec}[{i}]"))
                except ValueError:
                    pass
    issues = []
    for (prev, _), (cur, loc) in zip(seq, seq[1:]):
        if cur < prev:
            issues.append(Issue("V7_CHRONOLOGY", "warning", "הפסקאות אינן בסדר כרונולוגי.", loc))
    return issues


# ---- V8 -------------------------------------------------------------------
def check_language(content: DraftContent) -> list[Issue]:
    issues = []
    for loc, text in _narrative(content):
        stripped = re.sub(r"\*\*נספח\s+\d+\*\*", "", text)
        if re.search(r"[#`]|\*", stripped):
            issues.append(Issue("V8_MARKDOWN", "warning", "שאריות עיצוב (Markdown) בטקסט.", loc))
        if re.search(r"[A-Za-z]{2,}(?:\s+[A-Za-z]{2,}){3,}", text):
            issues.append(Issue("V8_ENGLISH", "warning", "משפט באנגלית בתוך המסמך העברי.", loc))
    return issues


# ---- V9 -------------------------------------------------------------------
def check_gender(state: ClaimState, content: DraftContent) -> list[Issue]:
    t = titles(state)
    # word start + optional prefix letters (ו/ל/ב/מ, optionally + ה): התובע, לתובע, והתובע, מהנתבעת...
    pre = r"(?<![א-ת])(?:[ולבמ]?ה|[ולבמ])?"
    wrong = []
    if t.plaintiff == "התובע":
        wrong.append((pre + "תובעת", "התובעת", "התובע"))
    else:
        wrong.append((pre + "תובע(?![תי])", "התובע", "התובעת"))       # (?!י): plural "תובעים" is fine
    if t.defendant == "הנתבעת":
        wrong.append((pre + "נתבע(?![תי])", "הנתבע", "הנתבעת"))
    else:
        wrong.append((pre + "נתבעת", "הנתבעת", "הנתבע"))
    issues = []
    for loc, text in _narrative(content):
        for pattern, found, expected in wrong:
            if re.search(pattern, text):
                issues.append(Issue("V9_GENDER", "error",
                                    f"נמצא \"{found}\" במקום \"{expected}\". יש להתאים את כל ההטיות.", loc))
    return issues


# ---- runner ----------------------------------------------------------------
def validate(state: ClaimState, content: DraftContent, rendered: RenderedDraft) -> list[Issue]:
    issues: list[Issue] = []
    issues += check_structure(content, rendered)
    issues += check_amounts(state, content, rendered)
    issues += check_annexes(state, content)
    issues += check_legislation(state, content)
    issues += check_traceability(state, content)
    issues += check_chronology(content)
    issues += check_language(content)
    issues += check_gender(state, content)
    for ph in PLACEHOLDER_RE.findall(rendered.claim_md):
        issues.append(Issue("V6_PLACEHOLDER", "info", f"להשלמה: {ph}", fixable=False))
    return issues


def errors(issues: list[Issue]) -> list[Issue]:
    return [i for i in issues if i.severity == "error"]


def fixable(issues: list[Issue]) -> list[Issue]:
    return [i for i in issues if i.fixable and i.severity in ("error", "warning")]


# ---- report ------------------------------------------------------------------
@dataclass
class QARound:
    round: int
    errors: int
    warnings: int
    judge_avg: float | None
    judge_failing: list[str]
    error_codes: list[str] = field(default_factory=list)   # e.g. ["V5_UNKNOWN_DATE@facts[3]"], for debugging runs


@dataclass
class QAReport:
    revisions: int
    history: list[QARound]
    final_issues: list[Issue]
    judge: object | None            # judge.JudgeReport (kept loose to avoid a circular import)

    @property
    def passed(self) -> bool:
        judge_ok = self.judge is not None and not self.judge.failing()
        return not errors(self.final_issues) and judge_ok

    def notes_he(self) -> list[str]:
        """What the user should know about remaining quality issues (goes into the filing guide)."""
        notes = [f"{i.message_he} ({i.where})" if i.where else i.message_he
                 for i in self.final_issues if i.severity in ("error", "warning")]
        if self.judge is not None:
            from .judge import CRITERIA_HE
            for s in self.judge.failing():
                for f in s.findings:
                    q = f" – \"{f.quote}\"" if f.quote else ""
                    notes.append(f"{CRITERIA_HE[s.criterion]} ({s.score}/5): {f.problem}{q}")
        return notes
