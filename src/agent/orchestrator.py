"""Orchestrator: a small, explicit state machine over ClaimState.

Every user turn:
  (a) Extractor  (LLM -> JSON)   what did the user just tell us?
  (b) Rules      (code)          procedural checks -> flags
  (c) Planner    (code)          what is still missing, what to ask now
  (d) Interviewer(LLM -> text)   how to ask it naturally

Phases: INTERVIEW -> CONFIRM (human approval) -> DRAFT -> DONE  | STOPPED
"""

from __future__ import annotations

from dataclasses import dataclass, field

from . import planner, qa, rules
from .confirm import build_summary
from .drafter import DraftContent, Drafter, renumber_annexes
from .extractor import Extractor, apply_extraction
from .gap_finder import GapFinder
from .interviewer import Interviewer
from .judge import Judge
from .llm import LLM
from .render import RenderedDraft, render
from .state import LIST_FIELDS, ClaimState, FieldStatus, Phase

OPENING_MESSAGE = (
    "שלום! אני עוזר/ת לניסוח כתבי תביעה לבית משפט לתביעות קטנות.\n"
    "אשאל כמה שאלות ממוקדות, ובסוף תקבל/י טיוטה של כתב תביעה שאפשר לערוך ולהגיש.\n\n"
    "חשוב לדעת: אני לא עורך דין והטיוטה אינה ייעוץ משפטי. את הטיוטה תקרא/י ותאשר/י לפני ההגשה. "
    "המידע שתמסור/י משמש רק להכנת המסמך.\n\n"
    "ספר/י לי במילים שלך: מה קרה, ואת מי את/ה רוצה לתבוע?"
)

MAX_REVISIONS = 2

STOPPED_SUFFIX = "\n\nבמקרה כזה לא אוכל לנסח כתב תביעה לבית משפט לתביעות קטנות. אם תרצה/י לתאר מקרה אחר, אפשר להתחיל שיחה חדשה."


@dataclass
class TurnResult:
    reply: str
    phase: Phase
    questions: list[planner.PlannedQuestion] = field(default_factory=list)
    change_notes: list[str] = field(default_factory=list)
    new_flags: list[str] = field(default_factory=list)


@dataclass
class Session:
    state: ClaimState = field(default_factory=ClaimState)
    history: list[tuple[str, str]] = field(default_factory=lambda: [("assistant", OPENING_MESSAGE)])
    last_questions: list[str] = field(default_factory=list)
    last_question_keys: list[str] = field(default_factory=list)
    announced_flags: set[str] = field(default_factory=set)
    content: DraftContent | None = None
    draft: RenderedDraft | None = None
    qa: qa.QAReport | None = None


class Orchestrator:
    def __init__(self, llm: LLM):
        self.llm = llm
        self.extractor = Extractor(llm)
        self.interviewer = Interviewer(llm)
        self.drafter = Drafter(llm)
        self.judge = Judge(llm)
        self.gap_finder = GapFinder(llm)

    def draft(self, session: Session) -> RenderedDraft:
        """Phase DRAFT -> DONE. Only runs after the user approved the facts.

        Draft -> deterministic checks -> (only if they pass) LLM judge -> revise -> ...
        at most MAX_REVISIONS revisions, to bound cost and avoid oscillation. Whatever
        is still not fixed is shown to the user in the filing guide, never hidden.
        """
        state = session.state
        if state.phase != Phase.DRAFT:
            raise RuntimeError(f"draft() called in phase {state.phase}; facts must be confirmed first")

        content = renumber_annexes(state, self.drafter.draft(state))
        history: list[qa.QARound] = []
        for rnd in range(MAX_REVISIONS + 1):
            rendered = render(state, content)
            issues = qa.validate(state, content, rendered)
            problems = [{"where": i.where, "problem": i.message_he} for i in qa.fixable(issues)]
            report = None
            if not qa.errors(issues):            # the judge is only worth paying for on a clean draft
                report = self.judge.evaluate(state, rendered.claim_md)
                problems += [{"where": f"judge:{s.criterion}", "problem": f.problem,
                              "quote": f.quote, "suggestion": f.suggestion}
                             for s in report.failing() for f in s.findings]
            history.append(qa.QARound(
                round=rnd, errors=len(qa.errors(issues)),
                warnings=sum(i.severity == "warning" for i in issues),
                judge_avg=report.average if report else None,
                judge_failing=[s.criterion for s in report.failing()] if report else [],
                error_codes=[f"{i.code}@{i.where}" for i in qa.errors(issues)]))
            if not problems or rnd == MAX_REVISIONS:
                break
            content = renumber_annexes(state, self.drafter.revise(state, content, problems))

        session.qa = qa.QAReport(revisions=len(history) - 1, history=history,
                                 final_issues=issues, judge=report)
        session.content = content
        session.draft = render(state, content, qa_notes=session.qa.notes_he())
        state.phase = Phase.DONE
        return session.draft

    def handle(self, session: Session, user_message: str) -> TurnResult:
        state = session.state
        session.history.append(("user", user_message))

        if state.phase in (Phase.STOPPED, Phase.DONE):
            return self._reply(session, TurnResult(
                reply="השיחה הזו הסתיימה. כדי לנסח תביעה חדשה, אפשר להתחיל שיחה חדשה.", phase=state.phase))

        state.turns += 1

        # (a) understand
        extraction = self.extractor.extract(state, user_message, session.last_questions)
        notes = apply_extraction(state, extraction)
        notes += self._apply_implicit_skips(session, extraction)

        # (b) rules
        flags = rules.evaluate(state)
        state.flags = flags
        new_flags = [f for f in flags if f.code not in session.announced_flags]
        if rules.must_stop(flags):
            state.phase = Phase.STOPPED
            stop = next(f for f in flags if rules.must_stop([f]))
            session.announced_flags.add(stop.code)
            return self._reply(session, TurnResult(reply=stop.message_he + STOPPED_SUFFIX,
                                                   phase=state.phase, change_notes=notes,
                                                   new_flags=[stop.code]))

        # Blocking R1 is repeated until the user chooses; other flags are announced once.
        notices = [f.message_he for f in flags if f.severity == "blocking"]
        notices += [f.message_he for f in new_flags if f.severity != "blocking"]
        session.announced_flags.update(f.code for f in flags)

        # Confirmation phase: approve -> draft; correction -> show updated summary
        if state.phase == Phase.CONFIRM:
            if extraction.user_intent == "confirm" and not rules.is_blocked(flags):
                state.phase = Phase.DRAFT
                return self._reply(session, TurnResult(
                    reply="תודה! הפרטים אושרו. עובר/ת לניסוח טיוטת כתב התביעה.",
                    phase=state.phase, change_notes=notes))
            if state.missing_fields(("critical",)):
                state.phase = Phase.INTERVIEW      # a correction opened a new gap
            elif not notes and extraction.user_intent in ("correct", "provide_info"):
                # Nothing in the State changed: say so honestly instead of "updated" (found by the
                # simulated user: it asked 4 times to add a detail that had no field)
                return self._reply(session, TurnResult(
                    reply=("לא הצלחתי לשייך את התיקון הזה לאחד הפרטים בסיכום, ולכן לא שיניתי דבר. "
                           "אפשר לנסח אותו אחרת, או להוסיף אותו ידנית בקובץ ה-Word אחרי הניסוח. "
                           "אם שאר הפרטים נכונים, אפשר לאשר (\"מאשר/ת\")."),
                    phase=state.phase, change_notes=notes))
            else:
                prefix = ("\n".join(notices) + "\n\n") if notices else ""
                return self._reply(session, TurnResult(reply=prefix + "עדכנתי. " + build_summary(state),
                                                       phase=state.phase, change_notes=notes,
                                                       new_flags=[f.code for f in new_flags]))

        # (c) plan
        planner.retire_exhausted_fields(state)
        if not rules.is_blocked(flags) and not state.gap_check_done and not self._story_open(state):
            # Static interview done -> one bounded, case-specific completeness check
            state.gap_check_done = True
            added = self.gap_finder.find(state)
            state.extra_specs.extend(added)
            if added:
                notes.append(f"gap finder added: {[f.key for f in added]}")
        questions: list[planner.PlannedQuestion] = []
        if not rules.is_blocked(flags):
            budget = planner.MAX_QUESTIONS - min(len(extraction.conflicts), planner.MAX_QUESTIONS)
            questions = planner.plan_next_questions(state, max_questions=max(budget, 0)) if budget else []

        # Ready for the human-approval gate?
        if not questions and not extraction.conflicts and not rules.is_blocked(flags) \
                and state.is_ready_for_confirmation():
            state.phase = Phase.CONFIRM
            session.last_question_keys = []
            prefix = ("\n".join(notices) + "\n\n") if notices else ""
            return self._reply(session, TurnResult(reply=prefix + build_summary(state), phase=state.phase,
                                                   change_notes=notes,
                                                   new_flags=[f.code for f in new_flags]))

        # (d) ask
        planner.mark_asked(state, questions)
        state.questions_per_turn.append(planner.question_load(questions))
        reply = self.interviewer.compose(
            state, session.history, questions, notices,
            conflicts=extraction.conflicts,
            user_question=extraction.user_question if extraction.user_intent == "question" else None,
        )
        session.last_question_keys = [q.key for q in questions]
        session.last_questions = [q.text_he for q in questions] + \
            [f"הבהרה: {c.key} – {c.old_value} או {c.new_value}?" for c in extraction.conflicts]
        return self._reply(session, TurnResult(reply=reply, phase=state.phase, questions=questions,
                                               change_notes=notes, new_flags=[f.code for f in new_flags]))

    @staticmethod
    def _story_open(state: ClaimState) -> bool:
        """Are there still non-personal fields the Planner may ask about?"""
        return any(f.group != planner.PERSONAL_GROUP and state.field(f.key).asked_count < f.max_asks
                   for f in state.missing_fields())

    @staticmethod
    def _apply_implicit_skips(session: Session, extraction) -> list[str]:
        """The user answered SOME of last turn's questions and ignored others -> the ignored
        ones were skipped on purpose (the agent tells users they may skip). Mark them UNKNOWN
        (placeholder in the document) instead of asking again.
        Exception: a *critical* field gets one reminder (e.g. defendant's address: without it
        the court can't summon the defendant). If the user answered none of the questions
        (e.g. asked something else), nothing is treated as skipped."""
        asked = session.last_question_keys
        if not asked or extraction.injection_attempt:
            return []
        state = session.state
        answered = {u.key for u in extraction.field_updates}
        answered |= {name for name in LIST_FIELDS if getattr(extraction, name) is not None}
        if not answered & set(asked):
            return []
        notes = []
        for key in asked:
            spec = state.spec(key)
            fv = state.field(key)
            if key in answered or spec is None or fv.status != FieldStatus.MISSING:
                continue
            if spec.priority == "critical":
                continue
            fv.status = FieldStatus.UNKNOWN
            notes.append(f"{key}: skipped by user (answered other questions, not this one)")
        return notes

    @staticmethod
    def _reply(session: Session, result: TurnResult) -> TurnResult:
        session.history.append(("assistant", result.reply))
        return result
