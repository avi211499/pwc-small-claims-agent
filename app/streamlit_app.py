"""Streamlit UI: chat on one side, "what the agent knows" on the other.

The right-hand panel is the demo's key point: the interviewers SEE the agent's state live,
what was extracted, what is missing, which rules fired, and how many questions per turn.

Run:            uv run streamlit run app/streamlit_app.py
Preview mode:   http://localhost:8501/?preview=1   (scripted answers, no API key needed)
"""

from __future__ import annotations

import os
from pathlib import Path

import streamlit as st
from dotenv import load_dotenv

from agent import knowledge
from agent.judge import CRITERIA_HE
from agent.llm import LLMError, LLMRefusal
from agent.orchestrator import Orchestrator, Session
from agent.preview import PREVIEW_BANNER, SCRIPT_USER_MESSAGES, PreviewLLM
from agent.render import save
from agent.state import LIST_FIELDS, FieldStatus, Phase

# explicit path: find_dotenv() can't locate the file when Streamlit exec()s the script
load_dotenv(Path(__file__).resolve().parents[1] / ".env")
st.set_page_config(page_title="סוכן לניסוח כתבי תביעה קטנה", page_icon="⚖️", layout="wide")

st.markdown("""
<style>
.stApp, [data-testid="stSidebar"], [data-testid="stChatInput"] { direction: rtl; }
.stMarkdown, .stChatMessage, p, li, h1, h2, h3, h4, label, .stCaption { text-align: right; }
[data-testid="stJson"], pre, code, [data-testid="stDataFrame"] { direction: ltr; text-align: left; }
[data-testid="stChatMessage"] { gap: 0.6rem; }
.field-row { font-size: 0.92rem; line-height: 1.7; }
.phase { padding: 2px 8px; border-radius: 10px; margin-left: 4px; font-size: 0.85rem; }
.phase.on { background: #1f6feb; color: white; }
.phase.done { background: #2da44e33; }
.phase.off { background: #8881; color: #888; }
/* keep the "what the agent knows" panel in view while the chat scrolls */
div[data-testid="stHorizontalBlock"] > div[data-testid="stColumn"]:last-child {
  position: sticky; top: 3.5rem; align-self: flex-start; max-height: calc(100vh - 4.5rem); overflow-y: auto;
}
</style>
""", unsafe_allow_html=True)

STATUS_ICON = {FieldStatus.PROVIDED: "✅", FieldStatus.UNKNOWN: "❔", FieldStatus.NOT_APPLICABLE: "➖",
               FieldStatus.MISSING: "⏳"}
SEVERITY_ICON = {"blocking": "⛔", "warning": "⚠️", "info": "ℹ️"}
PHASES = [(Phase.INTERVIEW, "ראיון"), (Phase.CONFIRM, "אישור עובדות"), (Phase.DRAFT, "ניסוח ובקרה"),
          (Phase.DONE, "מסמך מוכן")]


# ---------------------------------------------------------------------------
def preview_mode() -> bool:
    return st.query_params.get("preview") == "1" or os.getenv("CLAIMS_PREVIEW") == "1"


def init_state() -> None:
    if "session" in st.session_state:
        return
    if "llm" not in st.session_state:                  # tests may inject their own LLM
        if preview_mode():
            st.session_state.llm = PreviewLLM()
        else:
            if not os.getenv("ANTHROPIC_API_KEY"):
                st.error("לא נמצא מפתח API. יש להעתיק את ‎.env.example‎ לקובץ ‎.env‎ ולהדביק בו את ANTHROPIC_API_KEY, "
                         "ולהפעיל מחדש. לתצוגה מקדימה בלי מפתח: ‎?preview=1‎ בכתובת.")
                st.stop()
            from agent.llm import AnthropicLLM
            st.session_state.llm = AnthropicLLM()
    st.session_state.orch = Orchestrator(st.session_state.llm)
    st.session_state.session = Session()
    st.session_state.last_result = None
    st.session_state.paths = None
    st.session_state.error = None


def reset() -> None:
    for key in ("session", "orch", "last_result", "paths", "error"):
        st.session_state.pop(key, None)
    if preview_mode():
        st.session_state.pop("llm", None)


def handle(message: str) -> None:
    orch: Orchestrator = st.session_state.orch
    session: Session = st.session_state.session
    st.session_state.error = None
    try:
        with st.spinner("חושב/ת..."):
            st.session_state.last_result = orch.handle(session, message)
        if session.state.phase == Phase.DRAFT:
            with st.spinner("מנסח/ת את כתב התביעה ובודק/ת איכות... (עשוי לקחת כדקה)"):
                draft = orch.draft(session)
                st.session_state.paths = save(draft, session.state)
    except LLMRefusal:
        st.session_state.error = "המודל סירב לעבד את ההודעה. אפשר לנסח אותה מחדש."
    except LLMError as exc:
        st.session_state.error = f"שגיאה בעיבוד: {exc}"
    except Exception as exc:  # network / API errors: keep the session alive, show a friendly message
        st.session_state.error = f"תקלה זמנית בתקשורת עם המודל ({type(exc).__name__}). אפשר לנסות שוב."


# ---------------------------------------------------------------------------
def render_phase_bar(phase: Phase) -> None:
    order = [p for p, _ in PHASES]
    idx = order.index(phase) if phase in order else -1
    chips = []
    for i, (p, label) in enumerate(PHASES):
        cls = "on" if i == idx else ("done" if i < idx else "off")
        chips.append(f'<span class="phase {cls}">{label}</span>')
    if phase == Phase.STOPPED:
        chips = ['<span class="phase on">הופסק: מחוץ לתחום</span>']
    st.markdown(" ".join(chips), unsafe_allow_html=True)


def render_state_panel(session: Session, llm) -> None:
    state = session.state
    st.subheader("🧠 מה הסוכן יודע")
    render_phase_bar(state.phase)
    pb = state.playbook
    st.caption(f"סוג תביעה: **{pb.title_he if state.claim_type else 'טרם זוהה'}**")

    for group in knowledge.group_order():
        specs = [f for f in state.all_specs() if f.group == group
                 and (f.ask or state.field(f.key).status == FieldStatus.PROVIDED)]
        if not specs:
            continue
        lines = []
        for f in specs:
            fv = state.field(f.key)
            if f.key in LIST_FIELDS:
                n = len(getattr(state, f.key))
                shown = f"{n} פריטים" if n else ""
            else:
                shown = fv.value or ""
            if f.key == "plaintiff_id_number" and shown:
                shown = "•••••" + shown[-3:]           # don't display IDs in full on screen
            asked = f" · נשאל ×{fv.asked_count}" if fv.asked_count and fv.status == FieldStatus.MISSING else ""
            lines.append(f"{STATUS_ICON[fv.status]} {f.label_he}"
                         + (f": <b>{shown}</b>" if shown else "")
                         + (" 🔴" if f.priority == "critical" and fv.status == FieldStatus.MISSING else "")
                         + f"<small>{asked}</small>")
        with st.expander(knowledge.group_title(group, pb), expanded=(group != "personal")):
            st.markdown('<div class="field-row">' + "<br>".join(lines) + "</div>", unsafe_allow_html=True)

    if state.damages:
        st.markdown(f"**סכום נתבע:** {state.amount_in_claim():,.0f} ₪")
    for f in state.flags:
        st.markdown(f"{SEVERITY_ICON.get(f.severity, '•')} {f.message_he}")

    qpt = state.questions_per_turn
    c1, c2, c3 = st.columns(3)
    c1.metric("תורות", state.turns)
    c2.metric("שאלות לתור (מקס')", max(qpt) if qpt else 0)
    c3.metric("עלות", f"${llm.usage.total_cost:.3f}")
    st.caption("⏳ חסר · ✅ נמסר · ❔ לא ידוע (יסומן להשלמה) · 🔴 קריטי")


def render_draft_outputs(session: Session) -> None:
    paths = st.session_state.paths
    if not paths or not session.draft:
        return
    st.success("✅ טיוטת כתב התביעה מוכנה")
    cols = st.columns(4)
    st.caption("הורדה: כתב התביעה (Word לעריכה / PDF), דף ההנחיות להגשה, Markdown")
    files = [("claim_docx", "📄 Word", "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
             ("claim_pdf", "📄 PDF", "application/pdf"),
             ("guide_docx", "📋 הנחיות", "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
             ("claim_md", "📝 MD", "text/markdown")]
    for col, (key, label, mime) in zip(cols, files):
        if key in paths:
            col.download_button(label, data=paths[key].read_bytes(), file_name=paths[key].name, mime=mime,
                                use_container_width=True, key=f"dl_{key}")

    rep = session.qa
    if rep:
        status = "✅ עבר" if rep.passed else "⚠️ יש הערות (מפורטות בדף ההנחיות)"
        st.markdown(f"**🔍 בקרת איכות:** {status} · סבבי תיקון: {rep.revisions}")
        if rep.judge:
            st.markdown(" · ".join(f"{CRITERIA_HE[s.criterion]}: **{s.score}/5**" for s in rep.judge.scores))
    if session.draft.placeholders:
        st.warning("📝 להשלמה לפני הגשה: " + "; ".join(session.draft.placeholders))
    with st.expander("📄 תצוגה מקדימה של כתב התביעה", expanded=True):
        st.markdown(session.draft.claim_md, unsafe_allow_html=True)
    with st.expander("📋 דף הנחיות להגשה"):
        st.markdown(session.draft.guide_md, unsafe_allow_html=True)


def render_dev_panel(session: Session, llm) -> None:
    with st.expander("🔧 מצב מפתח: State, קריאות למודל", expanded=False):
        res = st.session_state.last_result
        if res:
            st.markdown("**שינויים בתור האחרון:**")
            st.json(res.change_notes)
            st.markdown("**שאלות שה-Planner בחר:** " + (", ".join(q.key for q in res.questions) or "—"))
        st.markdown("**ClaimState:**")
        st.json(session.state.model_dump(mode="json"), expanded=False)
        if llm.usage.calls:
            st.markdown("**קריאות למודל:**")
            st.dataframe([{"purpose": c.purpose, "model": c.model, "in": c.input_tokens, "out": c.output_tokens,
                           "cache_read": c.cache_read_tokens, "cost_$": round(c.cost_usd, 4), "sec": c.latency_s}
                          for c in llm.usage.calls], use_container_width=True)


# ---------------------------------------------------------------------------
def main() -> None:
    init_state()
    session: Session = st.session_state.session
    llm = st.session_state.llm

    with st.sidebar:
        st.markdown("### ⚖️ סוכן לניסוח כתבי תביעה קטנה")
        st.caption("כלי עזר לניסוח. אינו ייעוץ משפטי. הטיוטה נבדקת ומאושרת על ידי המשתמש.")
        st.markdown(f"**מודל:** `{getattr(llm, 'model', '?')}`")
        st.markdown(f"**תקרה:** {knowledge.procedure_config().small_claims_ceiling_ils:,} ₪")
        dev = st.toggle("מצב מפתח", value=False)
        if st.button("🔄 שיחה חדשה", use_container_width=True):
            reset()
            st.rerun()

    if preview_mode():
        st.info(PREVIEW_BANNER)

    chat_col, panel_col = st.columns([3, 2], gap="large")

    with chat_col:
        st.markdown("## 💬 שיחה")
        for role, text in session.history:
            with st.chat_message("assistant" if role == "assistant" else "user",
                                 avatar="⚖️" if role == "assistant" else "👤"):
                st.markdown(text.replace("\n", "  \n"))
        if st.session_state.error:
            st.error(st.session_state.error)
        render_draft_outputs(session)

        pending = None
        active = session.state.phase in (Phase.INTERVIEW, Phase.CONFIRM)
        if active:
            user_turns = sum(1 for r, _ in session.history if r == "user")
            if preview_mode() and user_turns < len(SCRIPT_USER_MESSAGES):
                nxt = SCRIPT_USER_MESSAGES[user_turns]
                st.caption(f"ההודעה הבאה בתרחיש: “{nxt[:90]}{'…' if len(nxt) > 90 else ''}”")
                if st.button("↩️ שלח/י את ההודעה הבאה בתרחיש", key=f"script_{user_turns}"):
                    pending = nxt
            elif not preview_mode() and user_turns == 0:
                if st.button("▶️ פתיחה עם תרחיש המזגן (מהמשימה)"):
                    pending = SCRIPT_USER_MESSAGES[0]
        typed = st.chat_input("כתוב/כתבי כאן...", disabled=not active)
        pending = pending or typed
        if pending:
            handle(pending)
            st.rerun()

    with panel_col:
        render_state_panel(session, llm)
        if dev:
            render_dev_panel(session, llm)


main()
