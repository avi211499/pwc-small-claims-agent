"""UI smoke tests: run the Streamlit app headlessly (AppTest) in preview mode."""

from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from agent.preview import SCRIPT_USER_MESSAGES

APP = str(Path(__file__).resolve().parents[1] / "app" / "streamlit_app.py")


@pytest.fixture
def app(monkeypatch, tmp_path):
    monkeypatch.setenv("CLAIMS_PREVIEW", "1")
    monkeypatch.setattr("agent.render.OUTPUTS_DIR", tmp_path)       # don't write into outputs/
    at = AppTest.from_file(APP, default_timeout=60)
    at.run()
    return at


def _texts(at) -> str:
    return "\n".join(m.value for m in at.markdown) + "\n".join(c.value for c in at.caption)


def test_opening_screen(app):
    assert not app.exception
    assert any("מצב תצוגה מקדימה" in i.value for i in app.info)      # preview is clearly labeled
    assert "ספר/י לי במילים שלך" in _texts(app)
    assert "מה הסוכן יודע" in "\n".join(h.value for h in app.subheader)


def test_full_scripted_flow_reaches_downloads(app):
    for msg in SCRIPT_USER_MESSAGES:
        app.chat_input[0].set_value(msg).run()
        assert not app.exception, app.exception
    assert any("טיוטת כתב התביעה מוכנה" in s.value for s in app.success)
    labels = [b.label for b in app.get("download_button")]
    assert any("Word" in label for label in labels) and any("PDF" in label for label in labels)
    assert len(labels) == 4
    assert "4,450" in _texts(app)


def test_missing_key_shows_instructions(monkeypatch):
    monkeypatch.delenv("CLAIMS_PREVIEW", raising=False)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setattr("dotenv.load_dotenv", lambda *a, **k: False)
    at = AppTest.from_file(APP, default_timeout=30)
    at.run()
    assert any("לא נמצא מפתח API" in e.value for e in at.error)
