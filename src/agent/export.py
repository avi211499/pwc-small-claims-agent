"""Export the Markdown drafts to DOCX (the editable deliverable) and PDF (for viewing).

Markdown stays the single source of truth. We only need our own small subset
(headings, **bold**, *italic*, pipe tables, `<br>`, bullets, checkboxes, quotes),
so a tiny parser feeds both writers.

Hebrew/RTL is the classic trap here:
- DOCX: every paragraph needs <w:bidi/>, every run <w:rtl/>, complex-script size/bold
  (szCs/bCs), table columns written right-to-left, and an RTL section. Element ORDER matters:
  Word reports a "corrupt file" if children are out of schema order.
  Alignment: every non-centered paragraph is jc="both" (justified). It is the only value that
  lands on the right everywhere: Word reads left/right on a bidi paragraph as start/end (so
  "right" shows LEFT), while TextEdit/Quick Look ignore <w:bidi/> (so no jc shows LEFT).
  With "both", Word justifies and puts short lines at the start (right), and TextEdit does too.
- PDF: fpdf2 + HarfBuzz shaping with the Unicode bidi algorithm, a TTF font that has
  Hebrew glyphs and ₪, right alignment, and table columns reversed (first column on the right).
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

# ---------------------------------------------------------------------------
# Markdown subset -> blocks


@dataclass
class Block:
    kind: str                    # h1 | h2 | h3 | p | bullet | check | quote | table | spacer
    text: str = ""
    rows: list[list[str]] = field(default_factory=list)
    has_header: bool = False
    checked: bool = False


_TABLE_SEP = re.compile(r"^\|?\s*:?-{3,}")


def _clean_inline(text: str) -> str:
    return text.replace("&nbsp;", " ").strip()


def parse_markdown(md: str) -> list[Block]:
    blocks: list[Block] = []
    lines = md.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i].rstrip()
        stripped = line.strip()
        if stripped.startswith("|"):
            rows_raw = []
            while i < len(lines) and lines[i].strip().startswith("|"):
                rows_raw.append(lines[i].strip())
                i += 1
            rows: list[list[str]] = []
            has_header = False
            for r_i, raw in enumerate(rows_raw):
                if _TABLE_SEP.match(raw.strip("|").strip()) and r_i == 1:
                    has_header = True
                    continue
                cells = [_clean_inline(c) for c in raw.strip("|").split("|")]
                rows.append(cells)
            # a header row whose cells are all empty is a layout table (parties block)
            if has_header and rows and all(not c for c in rows[0]):
                rows = rows[1:]
                has_header = False
            blocks.append(Block("table", rows=rows, has_header=has_header))
            continue
        if not stripped or stripped == "&nbsp;":
            if blocks and blocks[-1].kind != "spacer":
                blocks.append(Block("spacer"))
        elif stripped == "---":
            blocks.append(Block("spacer"))
        elif m := re.match(r"^(#{1,3})\s+(.*)", stripped):
            blocks.append(Block(f"h{len(m.group(1))}", _clean_inline(m.group(2))))
        elif m := re.match(r"^-\s+\[([ xX])\]\s+(.*)", stripped):
            blocks.append(Block("check", _clean_inline(m.group(2)), checked=m.group(1) != " "))
        elif m := re.match(r"^[-•]\s+(.*)", stripped):
            blocks.append(Block("bullet", _clean_inline(m.group(1))))
        elif m := re.match(r"^>\s*(.*)", stripped):
            blocks.append(Block("quote", _clean_inline(m.group(1))))
        else:
            blocks.append(Block("p", _clean_inline(stripped)))
        i += 1
    return blocks


def inline_segments(text: str) -> list[tuple[str, bool, bool]]:
    """Split '**bold** and *italic*' into (text, bold, italic) segments."""
    out: list[tuple[str, bool, bool]] = []
    for part in re.split(r"(\*\*[^*]+\*\*|\*[^*]+\*)", text):
        if not part:
            continue
        if part.startswith("**") and part.endswith("**"):
            out.append((part[2:-2], True, False))
        elif part.startswith("*") and part.endswith("*") and len(part) > 2:
            out.append((part[1:-1], False, True))
        else:
            out.append((part, False, False))
    return out


def _split_br(text: str) -> list[str]:
    return re.split(r"<br\s*/?>", text)


# ---------------------------------------------------------------------------
# DOCX

# Arial: has Hebrew on Windows and Mac and matches the PDF. ("David" is customary in Israeli
# legal documents but missing on Mac; set CLAIMS_DOCX_FONT=David to use it.)
DOCX_FONT = os.getenv("CLAIMS_DOCX_FONT", "Arial")
TEXT_WIDTH_CM = 16.0


def col_weights(rows: list[list[str]]) -> list[float]:
    """Column widths proportional to content length (shared by DOCX and PDF)."""
    ncols = max(len(r) for r in rows)
    lengths = [max((len(re.sub(r"<br\s*/?>|\*", "", r[c])) if c < len(r) else 0) for r in rows) for c in range(ncols)]
    lengths = [max(n, 4) for n in lengths]
    total = sum(lengths)
    return [n / total for n in lengths]


def _docx_helpers():
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    pPr_after_bidi = ("w:adjustRightInd", "w:snapToGrid", "w:spacing", "w:ind", "w:contextualSpacing",
                      "w:mirrorIndents", "w:suppressOverlap", "w:jc", "w:textDirection", "w:textAlignment",
                      "w:textboxTightWrap", "w:outlineLvl", "w:divId", "w:cnfStyle", "w:rPr", "w:sectPr",
                      "w:pPrChange")
    rPr_after_szCs = ("w:highlight", "w:u", "w:effect", "w:bdr", "w:shd", "w:fitText", "w:vertAlign",
                      "w:rtl", "w:cs", "w:em", "w:lang", "w:eastAsianLayout", "w:specVanish", "w:oMath")

    def set_par_rtl(paragraph):
        pPr = paragraph._p.get_or_add_pPr()
        if pPr.find(qn("w:bidi")) is None:
            bidi = OxmlElement("w:bidi")
            pPr.insert_element_before(bidi, *pPr_after_bidi)

    def set_cs_size(run, half_points: int):
        rPr = run._r.get_or_add_rPr()
        el = rPr.find(qn("w:szCs"))
        if el is None:
            el = OxmlElement("w:szCs")
            rPr.insert_element_before(el, *rPr_after_szCs)
        el.set(qn("w:val"), str(half_points))

    def set_fonts(rPr, name: str):
        rFonts = rPr.get_or_add_rFonts()
        for attr in ("w:ascii", "w:hAnsi", "w:cs"):
            rFonts.set(qn(attr), name)

    def set_table_borders(table):
        tblPr = table._tbl.tblPr
        borders = OxmlElement("w:tblBorders")
        for edge in ("top", "left", "bottom", "right", "insideH", "insideV"):
            el = OxmlElement(f"w:{edge}")
            el.set(qn("w:val"), "single")
            el.set(qn("w:sz"), "4")
            el.set(qn("w:space"), "0")
            el.set(qn("w:color"), "000000")
            borders.append(el)
        tblPr.insert_element_before(borders, "w:shd", "w:tblLayout", "w:tblCellMar", "w:tblLook",
                                    "w:tblCaption", "w:tblDescription", "w:tblPrChange")

    def set_section_rtl(section):
        sectPr = section._sectPr
        if sectPr.find(qn("w:bidi")) is None:
            sectPr.insert_element_before(OxmlElement("w:bidi"), "w:rtlGutter", "w:docGrid", "w:printerSettings",
                                         "w:sectPrChange")

    return set_par_rtl, set_cs_size, set_fonts, set_section_rtl, set_table_borders


def to_docx(md: str, path: Path) -> Path:
    from docx import Document
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import Cm, Pt

    set_par_rtl, set_cs_size, set_fonts, set_section_rtl, set_table_borders = _docx_helpers()
    doc = Document()
    section = doc.sections[0]
    section.left_margin = section.right_margin = Cm(2.5)
    section.top_margin = section.bottom_margin = Cm(2.2)
    set_section_rtl(section)

    normal = doc.styles["Normal"]
    normal.font.size = Pt(12)
    set_fonts(normal.element.get_or_add_rPr(), DOCX_FONT)
    normal.paragraph_format.space_after = Pt(4)
    normal.paragraph_format.line_spacing = 1.3

    sizes = {"h1": 16, "h2": 15, "h3": 13}

    def add_runs(paragraph, text: str, size: float, bold_all=False, italic_all=False):
        for seg_i, line in enumerate(_split_br(text)):
            if seg_i:
                paragraph.add_run().add_break()
            for seg, bold, italic in inline_segments(line):
                run = paragraph.add_run(seg)
                f = run.font
                f.size = Pt(size)
                f.rtl = True
                f.bold = f.cs_bold = bold or bold_all
                f.italic = f.cs_italic = italic or italic_all
                set_cs_size(run, int(size * 2))

    def new_par(container=None):
        p = (container or doc).add_paragraph()
        set_par_rtl(p)
        p.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY       # see the alignment note in the module docstring
        return p

    for b in parse_markdown(md):
        if b.kind == "spacer":
            continue
        if b.kind in sizes:
            p = new_par()
            add_runs(p, b.text, sizes[b.kind], bold_all=True)
            if b.kind in ("h1", "h2"):
                p.alignment = WD_ALIGN_PARAGRAPH.CENTER
            p.paragraph_format.space_before = Pt(10 if b.kind != "h1" else 0)
            p.paragraph_format.keep_with_next = True
        elif b.kind == "table":
            ncols = max(len(r) for r in b.rows)
            table = doc.add_table(rows=len(b.rows), cols=ncols)
            # No bidiVisual: columns are written in reverse instead (as in the PDF), because
            # TextEdit/Quick Look ignore bidiVisual. This looks the same in Word and everywhere else.
            table.autofit = False
            if b.has_header:
                set_table_borders(table)
            widths = [Cm(TEXT_WIDTH_CM * w) for w in col_weights(b.rows)]
            if not b.has_header and ncols == 2:          # parties block: narrow label column
                widths = [Cm(3.0), Cm(TEXT_WIDTH_CM - 3.0)]
            widths = widths[::-1]
            for col_i, width in enumerate(widths):
                table.columns[col_i].width = width          # gridCol (used by most renderers)
                for cell in table.columns[col_i].cells:
                    cell.width = width                      # tcW (used by Word)
            for r_i, row in enumerate(b.rows):
                for c_i in range(ncols):
                    cell = table.cell(r_i, ncols - 1 - c_i)
                    p = cell.paragraphs[0]
                    set_par_rtl(p)
                    text = row[c_i] if c_i < len(row) else ""
                    p.alignment = (WD_ALIGN_PARAGRAPH.CENTER if "נגד" in text and not b.has_header
                                   else WD_ALIGN_PARAGRAPH.JUSTIFY)
                    add_runs(p, text, 12, bold_all=b.has_header and r_i == 0)
            new_par()  # breathing space after a table
        elif b.kind in ("bullet", "check"):
            p = new_par()
            mark = "•" if b.kind == "bullet" else ("☑" if b.checked else "☐")
            add_runs(p, f"{mark} {b.text}", 12)
            p.paragraph_format.right_indent = Cm(0.6)
        elif b.kind == "quote":
            p = new_par()
            add_runs(p, b.text, 11, italic_all=True)
        else:
            p = new_par()
            if b.text.startswith('**ת"ק') or b.text.startswith("*("):
                p.alignment = WD_ALIGN_PARAGRAPH.CENTER
            add_runs(p, b.text, 12)

    path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(path)
    return path


# ---------------------------------------------------------------------------
# PDF

PDF_FONT_CANDIDATES = [
    # (regular, bold) – macOS, Windows, Linux
    ("/System/Library/Fonts/Supplemental/Arial.ttf", "/System/Library/Fonts/Supplemental/Arial Bold.ttf"),
    ("/System/Library/Fonts/Supplemental/Tahoma.ttf", "/System/Library/Fonts/Supplemental/Tahoma Bold.ttf"),
    ("C:/Windows/Fonts/arial.ttf", "C:/Windows/Fonts/arialbd.ttf"),
    ("/usr/share/fonts/truetype/noto/NotoSansHebrew-Regular.ttf", "/usr/share/fonts/truetype/noto/NotoSansHebrew-Bold.ttf"),
    ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
]
GLYPH_FALLBACKS = {"☐": "□", "☑": "■", "□": "-", "■": "+", "–": "-", "⟨": "<", "⟩": ">"}


@lru_cache
def pdf_fonts() -> tuple[str, str]:
    env = os.getenv("CLAIMS_PDF_FONT")
    candidates = ([(env, os.getenv("CLAIMS_PDF_FONT_BOLD", env))] if env else []) + PDF_FONT_CANDIDATES
    for regular, bold in candidates:
        if regular and Path(regular).exists():
            return regular, bold if bold and Path(bold).exists() else regular
    raise FileNotFoundError("No TTF font with Hebrew glyphs found. Set CLAIMS_PDF_FONT=/path/to/font.ttf")


@lru_cache
def _font_charset(font_path: str) -> frozenset[int]:
    from fontTools.ttLib import TTFont
    return frozenset(TTFont(font_path).getBestCmap())


def _pdf_safe(text: str, charset: frozenset[int]) -> str:
    """Replace characters the font cannot draw (emoji, some symbols) instead of failing."""
    out = []
    for ch in text:
        while ch and ord(ch[0]) not in charset and ch in GLYPH_FALLBACKS:
            ch = GLYPH_FALLBACKS[ch]
        if all(ord(c) in charset or c in "\n" for c in ch):
            out.append(ch)
    return re.sub(r"[ \t]{2,}", " ", "".join(out))


def to_pdf(md: str, path: Path) -> Path:
    from fpdf import FPDF
    from fpdf.enums import XPos, YPos

    regular, bold = pdf_fonts()
    charset = _font_charset(regular)
    pdf = FPDF(format="A4")
    pdf.set_margins(22, 20, 22)
    pdf.set_auto_page_break(auto=True, margin=18)
    pdf.add_page()
    pdf.add_font("heb", "", regular)
    pdf.add_font("heb", "B", bold)
    pdf.add_font("heb", "I", regular)
    pdf.add_font("heb", "BI", bold)
    pdf.set_text_shaping(use_shaping_engine=True)      # HarfBuzz + Unicode bidi algorithm
    sizes = {"h1": 15, "h2": 14, "h3": 12.5}

    def write(text: str, size: float, align: str, style: str = "", h: float = 6.5):
        pdf.set_font("heb", style, size)
        for line in _split_br(text):
            pdf.multi_cell(0, h, _pdf_safe(line, charset), align=align, markdown=True,
                           new_x=XPos.LMARGIN, new_y=YPos.NEXT)

    for b in parse_markdown(md):
        if b.kind == "spacer":
            pdf.ln(2.5)
        elif b.kind in sizes:
            pdf.ln(2 if b.kind == "h3" else 0)
            write(b.text, sizes[b.kind], "C" if b.kind in ("h1", "h2") else "R", "B", h=8)
        elif b.kind == "table":
            pdf.set_font("heb", "", 11)
            ncols = max(len(r) for r in b.rows)
            layout = "ALL" if b.has_header else "NONE"
            widths = (1, 4) if ncols == 2 and not b.has_header else tuple(col_weights(b.rows))
            with pdf.table(borders_layout=layout, text_align="RIGHT", markdown=True,
                           first_row_as_headings=b.has_header, line_height=6.5,
                           col_widths=tuple(reversed(widths))) as table:
                for row in b.rows:
                    r = table.row()
                    cells = row + [""] * (ncols - len(row))
                    for cell in reversed(cells):            # RTL: first column goes on the right
                        r.cell(_pdf_safe("\n".join(_split_br(cell)), charset))
            pdf.ln(3)
        elif b.kind in ("bullet", "check"):
            mark = "•" if b.kind == "bullet" else ("☑" if b.checked else "☐")
            write(f"{mark} {b.text}", 11, "R")
        elif b.kind == "quote":
            write(b.text, 10, "R", "I")
        else:
            centered = b.text.startswith('**ת"ק') or b.text.startswith("*(")
            write(b.text, 11.5, "C" if centered else "R")

    path.parent.mkdir(parents=True, exist_ok=True)
    pdf.output(str(path))
    return path


def export_all(claim_md: str, guide_md: str, base: Path) -> dict[str, Path]:
    """base: path without extension, e.g. outputs/20261129-defective_product"""
    return {
        "claim_docx": to_docx(claim_md, base.with_name(base.name + "-כתב-תביעה.docx")),
        "claim_pdf": to_pdf(claim_md, base.with_name(base.name + "-כתב-תביעה.pdf")),
        "guide_docx": to_docx(guide_md, base.with_name(base.name + "-הנחיות-הגשה.docx")),
    }
