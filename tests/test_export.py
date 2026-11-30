"""Export: RTL markup in DOCX (in schema order!), PDF generation, and mixed Hebrew/LTR text."""

import zipfile

from test_qa import clean_content
from test_render import ac_full_state

from agent.export import col_weights, inline_segments, parse_markdown, to_docx, to_pdf
from agent.render import render

MIXED = "ח.פ. 51-234567-8 | iPhone 15 | 3,200 ₪ | 03.07.2026 | סעיף 11 לחוק המכר, התשכ\"ח-1968"

# Children order required by the OOXML schema (subset we touch)
PPR_ORDER = ["w:pStyle", "w:keepNext", "w:keepLines", "w:widowControl", "w:bidi", "w:spacing", "w:ind", "w:jc", "w:rPr"]
RPR_ORDER = ["w:rStyle", "w:rFonts", "w:b", "w:bCs", "w:i", "w:iCs", "w:sz", "w:szCs", "w:rtl", "w:cs", "w:lang"]


def _claim_md():
    return render(ac_full_state(), clean_content()).claim_md


def _docx_xml(tmp_path, md):
    path = to_docx(md, tmp_path / "out.docx")
    with zipfile.ZipFile(path) as z:
        return z.read("word/document.xml").decode("utf-8")


def test_parse_markdown_blocks():
    kinds = [b.kind for b in parse_markdown(_claim_md())]
    assert kinds[0] == "h1"
    assert kinds.count("table") == 3          # parties, damages, annexes
    parties = next(b for b in parse_markdown(_claim_md()) if b.kind == "table")
    assert not parties.has_header and parties.rows[0][0].startswith("**התובע")


def test_inline_segments():
    assert inline_segments("ראו **נספח 1** ו*הערה*") == [("ראו ", False, False), ("נספח 1", True, False),
                                                         (" ו", False, False), ("הערה", False, True)]


def test_docx_is_rtl_everywhere(tmp_path):
    xml = _docx_xml(tmp_path, _claim_md())
    assert xml.count("<w:p>") + xml.count("<w:p ") <= xml.count("<w:bidi/>") + 5   # (empty cell paragraphs aside)
    assert "<w:rtl/>" in xml
    assert "<w:bidiVisual/>" not in xml       # ignored by TextEdit; columns are reversed instead
    assert "<w:szCs " in xml                  # complex-script size (Hebrew is "complex script" in Word)


def test_docx_paragraphs_are_justified_or_centered(tmp_path):
    """Found by opening the DOCX outside Word: with no jc, TextEdit/Quick Look show it LEFT-aligned
    (they ignore <w:bidi/>), and jc="right" would flip to the left in Word. "both" is right in both."""
    import re
    xml = _docx_xml(tmp_path, _claim_md())
    jcs = [re.search(r'<w:jc w:val="(\w+)"/>', ppr) for ppr in re.findall(r"<w:pPr>(.*?)</w:pPr>", xml, flags=re.S)]
    vals = [m.group(1) if m else None for m in jcs]
    assert vals and set(vals) <= {"both", "center"}, set(vals)
    assert vals.count("both") > vals.count("center")


def test_docx_table_first_column_is_on_the_right(tmp_path):
    import re
    xml = _docx_xml(tmp_path, _claim_md())
    first_row = re.search(r"<w:tr>(.*?)</w:tr>", xml, flags=re.S).group(1)
    cells = re.findall(r"<w:tc>(.*?)</w:tc>", first_row, flags=re.S)
    assert "התובע:" in cells[-1] and "התובע:" not in cells[0]     # label cell is last in XML = rightmost


def _check_order(xml: str, parent: str, order: list[str]):
    import re
    for block in re.findall(rf"<{parent}>(.*?)</{parent}>", xml, flags=re.S):
        tags = re.findall(r"<(w:[A-Za-z]+)[ />]", block)
        seen = [t for t in tags if t in order]
        positions = [order.index(t) for t in seen]
        assert positions == sorted(positions), f"{parent} children out of schema order: {seen}"


def test_docx_elements_in_schema_order(tmp_path):
    """Word reports a corrupt file when pPr/rPr children are out of order."""
    xml = _docx_xml(tmp_path, _claim_md())
    _check_order(xml, "w:pPr", PPR_ORDER)
    _check_order(xml, "w:rPr", RPR_ORDER)


def test_mixed_hebrew_ltr_text_is_preserved_in_logical_order(tmp_path):
    xml = _docx_xml(tmp_path, MIXED)
    for token in ("51-234567-8", "iPhone 15", "3,200 ₪", "03.07.2026", "התשכ\"ח-1968"):
        assert token in xml.replace("&quot;", '"')


def test_pdf_is_generated(tmp_path):
    path = to_pdf(_claim_md() + "\n\n" + MIXED, tmp_path / "out.pdf")
    data = path.read_bytes()
    assert data.startswith(b"%PDF") and len(data) > 10_000


def test_pdf_survives_emoji_and_symbols(tmp_path):
    """Glyphs the font lacks (emoji) are dropped/replaced instead of crashing the export."""
    guide = render(ac_full_state(), clean_content(), qa_notes=["בדיקה"]).guide_md
    assert "⚠️" in guide or "🔍" in guide
    assert to_pdf(guide, tmp_path / "guide.pdf").exists()


def test_col_weights_follow_content():
    w = col_weights([["נספח", "תיאור"], ["1", "קבלה על רכישת המזגן מיום 03.07.2026"]])
    assert w[0] < w[1] and abs(sum(w) - 1) < 1e-9
