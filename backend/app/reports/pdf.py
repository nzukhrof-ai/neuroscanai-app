"""The report as a PDF. It leaves the app, so it carries every notice itself: the disclaimer, the
"checking is simulated" banner and the test-model notice on every page, and at the top "uncertain"
and a warning about contradicted sentences, which stay in the report, marked (D112).

ReportLab reads its paragraphs as markup, in which an <img> tag would open a file or an address.
So text gets into a paragraph only through `_text`, which escapes it. Nothing is written to disk.
"""

import html
import threading
import uuid
from collections.abc import Iterator
from datetime import UTC, tzinfo
from io import BytesIO
from pathlib import Path
from typing import Any

from reportlab.lib.colors import HexColor
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas
from reportlab.platypus import (
    BaseDocTemplate,
    CondPageBreak,
    Flowable,
    Frame,
    PageTemplate,
    Paragraph,
    Spacer,
    Table,
    TableStyle,
)

from app.core.local_time import moment_text
from app.reports.contract import (
    Certainty,
    ClaimCheck,
    ClaimType,
    Polarity,
    SentenceCheck,
    SentenceStatus,
)
from app.schemas.reports import CONTRADICTED_HINT, ReportOut, source_line

_FONTS = Path(__file__).parent / "fonts"
REGULAR, BOLD = "IBMPlexSans", "IBMPlexSans-SemiBold"
_REGULAR_FONT = TTFont(REGULAR, str(_FONTS / "IBMPlexSans-Regular.ttf"))
pdfmetrics.registerFont(_REGULAR_FONT)
pdfmetrics.registerFont(TTFont(BOLD, str(_FONTS / "IBMPlexSans-SemiBold.ttf")))
_GLYPHS: frozenset[int] = frozenset(_REGULAR_FONT.face.charToGlyph)

# The light theme of frontend/app/globals.css: (text, background, border).
_INK, _MUTED, _LINE = "#0f172a", "#475569", "#e5e7eb"
_RED = ("#b91c1c", "#fef2f2", "#fecaca")
_AMBER = ("#a16207", "#fffbeb", "#fde68a")
_GREY = ("#475569", "#f1f5f9", "#e2e8f0")
_STATUS = {
    SentenceStatus.VERIFIED: ("Location verified", "#15803d"),
    SentenceStatus.CONTRADICTED: ("Location contradicted", _RED[0]),
    SentenceStatus.CANNOT_VERIFY: ("Cannot verify", _GREY[0]),
    SentenceStatus.NO_LOCATION_CLAIM: ("\N{EN DASH}", _INK),
}

_PAGE_WIDTH, _PAGE_HEIGHT = A4
_MARGIN = 56.0
_WIDTH = _PAGE_WIDTH - 2 * _MARGIN
_STATUS_WIDTH = 124.0


def _style(size: float, color: str = _INK, font: str = REGULAR) -> ParagraphStyle:
    return ParagraphStyle(
        f"{font}-{size}-{color}",
        fontName=font,
        fontSize=size,
        leading=size * 1.4,
        textColor=HexColor(color),
    )


_BODY = _style(10)
_SMALL = _style(8.5, _MUTED)


def _drawable(text: str) -> str:
    """A character the font lacks would print as an empty box, so its code is printed instead."""
    return "".join(c if ord(c) in _GLYPHS else f"[U+{ord(c):04X}]" for c in text)


def _text(text: str, style: ParagraphStyle = _BODY) -> Paragraph:
    """The only way text gets into the PDF."""
    return Paragraph(html.escape(_drawable(text)), style)


def _box(lines: list[str], colors: tuple[str, str, str]) -> list[Flowable]:
    """A notice: the first line in bold, the others normal."""
    color, background, border = colors
    content = [_text(lines[0], _style(10, color, BOLD)), *(_text(line) for line in lines[1:])]
    table = Table([[content]], colWidths=[_WIDTH])
    table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), HexColor(background)),
                ("BOX", (0, 0), (-1, -1), 0.75, HexColor(border)),
                ("LEFTPADDING", (0, 0), (-1, -1), 10),
                ("RIGHTPADDING", (0, 0), (-1, -1), 10),
                ("TOPPADDING", (0, 0), (-1, -1), 6),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
            ]
        )
    )
    return [table, Spacer(1, 8)]


def _heading(text: str) -> list[Flowable]:
    # Not at the very bottom of a page, apart from what follows it.
    return [CondPageBreak(90), Spacer(1, 10), _text(text, _style(12, _INK, BOLD)), Spacer(1, 4)]


def _number(value: float) -> str:
    """24.1 -> "24.1", 46.0 -> "46", as the page writes it."""
    return str(value).removesuffix(".0")


def claim_line(sentence: str, claim: ClaimCheck) -> str:
    """One claim under its sentence; the report page writes the same words (report-document.tsx):
    '"left insula": location left, insula, hedged. Location verified.'"""
    if claim.type is ClaimType.LOCATION:
        parts = [p for p in (claim.side, claim.region) if p is not None]
        what = "location " + ", ".join(parts)
    elif claim.type is ClaimType.VOLUME:
        what = f"volume {_number(claim.value_ml or 0)} ml"
    elif claim.type is ClaimType.SIZE:
        what = f"largest diameter {_number(claim.max_diameter_mm or 0)} mm"
    else:
        what = "crosses the midline"
    flags = [
        *(["negated"] if claim.polarity is Polarity.NEGATED else []),
        *(["hedged"] if claim.certainty is Certainty.HEDGED else []),
    ]
    flagged = "".join(f", {flag}" for flag in flags)
    return f'"{sentence[claim.start : claim.end]}": {what}{flagged}. {_STATUS[claim.status][0]}.'


def _sentences(sentences: list[str], checks: list[SentenceCheck]) -> Table:
    rows: list[list[object]] = []
    style: list[Any] = [
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LINEBELOW", (0, 0), (-1, -1), 0.5, HexColor(_LINE)),
        ("LEFTPADDING", (0, 0), (-1, -1), 6),
        ("RIGHTPADDING", (0, 0), (-1, -1), 6),
        ("TOPPADDING", (0, 0), (-1, -1), 4),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
    ]
    for row, (sentence, check) in enumerate(zip(sentences, checks, strict=True)):
        label, color = _STATUS[check.status]
        content = [_text(sentence)]
        # Without a claim nothing was checked; the dash is explained under the report.
        if check.status is not SentenceStatus.NO_LOCATION_CLAIM:
            content.append(_text(f"Check: {check.evidence}", _SMALL))
            content += [_text(f"Claim: {claim_line(sentence, c)}", _SMALL) for c in check.claims]
        rows.append([content, _text(label, _style(10, color, BOLD))])
        if check.status is SentenceStatus.CONTRADICTED:
            style.append(("BACKGROUND", (0, row), (-1, row), HexColor(_RED[1])))
    table = Table(rows, colWidths=[_WIDTH - _STATUS_WIDTH, _STATUS_WIDTH])
    table.setStyle(TableStyle(style))
    return table


def _story(out: ReportOut, scan_id: uuid.UUID, zone: tzinfo) -> Iterator[Flowable]:
    report, checks = out.report, out.checks
    if report is None or checks is None:
        raise ValueError("only a finished report can be made into a PDF")
    written = f"Written on {moment_text(out.finished_at, zone)}. " if out.finished_at else ""
    yield _text("Brain MRI analysis report", _style(16, _INK, BOLD))
    yield Spacer(1, 4)
    yield _text(f"{written}Scan reference: {scan_id}", _SMALL)
    yield Spacer(1, 10)

    # When the checks disagree, that is the headline (D191).
    disagree = out.checks_disagree
    notice = [
        *((disagree.headline, disagree.resembles) if disagree else ()),
        out.uncertain,
        out.uncertain_reason,
    ]
    if lines := [line for line in notice if line]:
        yield from _box(lines, _AMBER)
    if out.t2_warning:
        yield from _box([out.t2_warning], _AMBER)
    if out.contradicted:
        yield from _box([out.contradicted, CONTRADICTED_HINT], _RED)
    if out.test_fault:
        yield from _box(["Deliberate test mistake", out.test_fault], _GREY)
    if out.fallback:
        yield from _box(["Written without the language model", out.fallback], _GREY)
    if out.location_warning:
        yield from _box([out.location_warning], _GREY)

    yield from _heading("Clinical information")
    for line in out.clinical_information:
        yield _text(line)
    yield from _heading("Findings")
    yield _sentences(report.findings, checks.findings)
    yield from _heading("Impression")
    yield _sentences(report.impression, checks.impression)
    if report.background:
        yield from _heading(out.background_title)
        yield _text(out.background_note, _SMALL)
        for item in report.background:
            yield Spacer(1, 4)
            yield _text(item.text)
            yield _text(source_line(report.source_of(item)), _SMALL)
    yield Spacer(1, 8)
    yield _text(out.verified_note, _SMALL)
    listed = [s for s in report.sources if s not in {d.id for d in report.source_details}]
    if listed:
        yield from _heading("Sources")
        for source in listed:
            yield _text(source, _SMALL)


# ReportLab's embedded TrueType fonts keep shared state while a PDF is written, and two PDFs
# made at once in different threads can corrupt it (IndexError in ttfonts, seen in CI). So
# only one PDF is written at a time; one takes well under a second.
_RENDER_LOCK = threading.Lock()


def render_pdf(out: ReportOut, *, scan_id: uuid.UUID, zone: tzinfo = UTC) -> bytes:
    """Laid out twice: "Page 1 of 3" needs the number of pages, so a lost page is noticed."""
    with _RENDER_LOCK:
        _, page_count = _render(out, scan_id, zone, page_count=0)
        return _render(out, scan_id, zone, page_count=page_count)[0]


def _render(
    out: ReportOut, scan_id: uuid.UUID, zone: tzinfo, *, page_count: int
) -> tuple[bytes, int]:
    notices = [line for line in (out.test_banner, out.test_model) if line]
    top = [_text(" ".join(notices), _style(9, _AMBER[0], BOLD))] if notices else []
    bottom = _text(out.disclaimer, _style(9, _INK, BOLD))
    # Their heights depend on the text, and the space for them is kept free on every page.
    top_height = sum(p.wrap(_WIDTH, _PAGE_HEIGHT)[1] for p in top)
    bottom_height = bottom.wrap(_WIDTH, _PAGE_HEIGHT)[1]
    footer_top = 44 + bottom_height + 6

    def every_page(canvas: Canvas, _doc: BaseDocTemplate) -> None:
        canvas.saveState()
        canvas.setFont(BOLD, 9)
        canvas.setFillColor(HexColor(_INK))
        canvas.drawString(_MARGIN, _PAGE_HEIGHT - 40, "NeuroScanAI")
        for paragraph in top:
            paragraph.drawOn(canvas, _MARGIN, _PAGE_HEIGHT - 46 - top_height)
        canvas.setStrokeColor(HexColor(_LINE))
        canvas.setLineWidth(0.75)
        header_line = _PAGE_HEIGHT - 52 - top_height
        canvas.line(_MARGIN, header_line, _MARGIN + _WIDTH, header_line)
        canvas.line(_MARGIN, footer_top, _MARGIN + _WIDTH, footer_top)
        bottom.drawOn(canvas, _MARGIN, 44)
        canvas.setFont(REGULAR, 8.5)
        canvas.setFillColor(HexColor(_MUTED))
        canvas.drawString(_MARGIN, 30, f"Page {canvas.getPageNumber()} of {page_count}")
        canvas.drawRightString(_MARGIN + _WIDTH, 30, f"Scan reference: {scan_id}")
        canvas.restoreState()

    buffer = BytesIO()
    document = BaseDocTemplate(
        buffer, pagesize=A4, title="Brain MRI analysis report", author="NeuroScanAI", lang="en"
    )
    body_bottom = footer_top + 12
    body_height = _PAGE_HEIGHT - 52 - top_height - 14 - body_bottom
    frame = Frame(_MARGIN, body_bottom, _WIDTH, body_height, 0, 0, 0, 0)
    document.addPageTemplates([PageTemplate(frames=[frame], onPage=every_page)])
    document.build(list(_story(out, scan_id, zone)))
    return buffer.getvalue(), document.page
