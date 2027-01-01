"""The report as a PDF. It leaves the app, so it carries every notice itself: the disclaimer, the
"checking is simulated" banner and the test-model notice on every page, and at the top "uncertain"
and a warning about contradicted sentences, which stay in the report, marked (D112). Until a
clinician approves it, it is marked as a draft on every page (D246).

ReportLab reads its paragraphs as markup, in which an <img> tag would open a file or an address.
So text gets into a paragraph only through `_text`, which escapes it. Nothing is written to disk.
The scan and its caption are optional. If placement fails, the PDF is made without them.
"""

import html
import logging
import math
import threading
import uuid
from collections.abc import Iterator
from io import BytesIO
from typing import Any

from reportlab.lib.colors import HexColor
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfgen.canvas import Canvas
from reportlab.platypus import (
    BaseDocTemplate,
    CondPageBreak,
    Flowable,
    Frame,
    Image,
    PageTemplate,
    Paragraph,
    Spacer,
    Table,
    TableStyle,
)

from app.reports.contract import SentenceStatus
from app.reports.layout import HeaderField, ShownSentence
from app.reports.picture import ReportPicture
from app.reports.printable import BOLD, REGULAR, drawable
from app.reports.review import DRAFT_BANNER, DRAFT_MARK, NOT_REVIEWED
from app.reports.wording import ShownCheck
from app.schemas.reports import CONTRADICTED_HINT, ReportOut

logger = logging.getLogger(__name__)

# The light theme of frontend/app/globals.css: (text, background, border).
_INK, _MUTED, _LINE = "#0f172a", "#475569", "#e5e7eb"
_RED = ("#b91c1c", "#fef2f2", "#fecaca")
_AMBER = ("#a16207", "#fffbeb", "#fde68a")
_GREY = ("#475569", "#f1f5f9", "#e2e8f0")
_GREEN = "#15803d"
_STATUS_COLOR = {
    SentenceStatus.VERIFIED: _GREEN,
    SentenceStatus.CONTRADICTED: _RED[0],
    SentenceStatus.CANNOT_VERIFY: _GREY[0],
    SentenceStatus.NO_LOCATION_CLAIM: _INK,
}
# Uncertainty is shown, not hidden (D202): these sentences stand out, verified ones stay plain.
_HIGHLIGHT = {SentenceStatus.CONTRADICTED: _RED[1], SentenceStatus.CANNOT_VERIFY: _GREY[1]}

_PAGE_WIDTH, _PAGE_HEIGHT = A4
_MARGIN = 56.0
_WIDTH = _PAGE_WIDTH - 2 * _MARGIN
_STATUS_WIDTH = 124.0
_LABEL_WIDTH = 110.0
_PICTURE_WIDTH = 35 * mm
_PICTURE_HEIGHT = 45 * mm
_PICTURE_GAP = 12.0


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
_LABEL = _style(10, _MUTED)


def _text(text: str, style: ParagraphStyle = _BODY) -> Paragraph:
    """The only way text gets into the PDF."""
    return Paragraph(html.escape(drawable(text)), style)


def _box(lines: list[str], colors: tuple[str, str, str], *, tight: bool = False) -> list[Flowable]:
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
                ("TOPPADDING", (0, 0), (-1, -1), 2 if tight else 6),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4 if tight else 8),
            ]
        )
    )
    return [table, Spacer(1, 4 if tight else 8)]


def _heading(text: str, *, tight: bool = False) -> list[Flowable]:
    # Not at the very bottom of a page, apart from what follows it. `tight`: a 2D report, which has
    # little to say and fits on one page (D236).
    above, below, together = (5, 2, 40) if tight else (10, 4, 90)
    title = _text(text, _style(12, _INK, BOLD))
    return [CondPageBreak(together), Spacer(1, above), title, Spacer(1, below)]


def _status_cell(shown: ShownCheck) -> Paragraph:
    tick = "\N{CHECK MARK} " if shown.status is SentenceStatus.VERIFIED else ""
    return _text(tick + shown.label, _style(10, _STATUS_COLOR[shown.status], BOLD))


def _header_table(fields: list[HeaderField], *, tight: bool, width: float = _WIDTH) -> Table:
    """Label and value side by side, like the head of a radiology report: one field a line, or two
    when the report has to fit on one page."""
    cells: list[list[Flowable]] = [
        [
            _text(f.label, _LABEL),
            _text(f.value, _style(10, _MUTED)) if f.missing else _text(f.value),
        ]
        for f in fields
    ]
    widths = [_LABEL_WIDTH, width - _LABEL_WIDTH]
    rows: list[list[Any]] = [*cells]
    if tight:
        half = width / 2
        widths = [92.0, half - 92.0, 92.0, half - 92.0]
        cells += [["", ""]] * (len(cells) % 2)  # type: ignore[list-item]
        rows = [[*cells[i], *cells[i + 1]] for i in range(0, len(cells), 2)]
    table = Table(rows, colWidths=widths)
    table.setStyle(
        TableStyle(
            [
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LINEABOVE", (0, 0), (-1, 0), 0.75, HexColor(_LINE)),
                ("LINEBELOW", (0, -1), (-1, -1), 0.75, HexColor(_LINE)),
                ("LEFTPADDING", (0, 0), (-1, -1), 6),
                ("RIGHTPADDING", (0, 0), (-1, -1), 6),
                ("TOPPADDING", (0, 0), (-1, -1), 2),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
            ]
        )
    )
    return table


def _has_mark(sentence: ShownSentence) -> bool:
    check = sentence.check
    return check is not None and check.status is not SentenceStatus.NO_LOCATION_CLAIM


def _sentences(sentences: list[ShownSentence], *, marks: bool, compact: bool) -> Table:
    """`marks`: some sentence of the report has one. Without any there is no column of dashes
    (D236)."""
    rows: list[list[object]] = []
    style: list[Any] = [
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LINEBELOW", (0, 0), (-1, -1), 0.5, HexColor(_LINE)),
        ("LEFTPADDING", (0, 0), (-1, -1), 6),
        ("RIGHTPADDING", (0, 0), (-1, -1), 6),
        ("TOPPADDING", (0, 0), (-1, -1), 1 if compact else 4),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 3 if compact else 7),
    ]
    for row, sentence in enumerate(sentences):
        content = [_text(sentence.text)]
        check = sentence.check
        if not marks:
            rows.append([content])
            continue
        if check is None:  # a fixed line of the app: not checked, no status
            rows.append([content, ""])
            continue
        if check.reason:
            content.append(_text(check.reason, _SMALL))
        content += [_text(f"Claim: {line}", _SMALL) for line in check.claims]
        rows.append([content, _status_cell(check)])
        if check.status in _HIGHLIGHT:
            style.append(("BACKGROUND", (0, row), (-1, row), HexColor(_HIGHLIGHT[check.status])))
    widths = [_WIDTH - _STATUS_WIDTH, _STATUS_WIDTH] if marks else [_WIDTH]
    table = Table(rows, colWidths=widths)
    table.setStyle(TableStyle(style))
    return table


def _approved(out: ReportOut) -> bool:
    """Whatever is not known to be approved is a draft."""
    return out.review is not None and out.review.approved


def _draw_draft_mark(canvas: Canvas, *, thumbnail: bool) -> None:
    """Across the whole page, over the text so no coloured box can hide it, and light enough to
    read through (D246)."""
    canvas.saveState()
    canvas.setFillColor(HexColor(_RED[0]), alpha=0.16)
    diagonal = math.hypot(_PAGE_WIDTH, _PAGE_HEIGHT)
    size = 0.8 * diagonal / stringWidth(DRAFT_MARK, BOLD, 1)
    canvas.setFont(BOLD, size)
    # Keep the full-size mark in the text column on a page with a scan.
    span = _MARGIN + _WIDTH - _PICTURE_WIDTH - _PICTURE_GAP if thumbnail else _PAGE_WIDTH
    canvas.translate(span / 2, _PAGE_HEIGHT / 2)
    canvas.rotate(math.degrees(math.atan2(_PAGE_HEIGHT, span)))
    canvas.drawCentredString(0, -size / 3, DRAFT_MARK)
    canvas.restoreState()


def _patient_header(
    fields: list[HeaderField], picture: ReportPicture | None, *, tight: bool
) -> Table:
    if picture is None:
        return _header_table(fields, tight=tight)
    image = Image(BytesIO(picture.png))
    scale = min(_PICTURE_WIDTH / image.imageWidth, _PICTURE_HEIGHT / image.imageHeight)
    image.drawWidth, image.drawHeight = image.imageWidth * scale, image.imageHeight * scale
    image.hAlign = "CENTER"
    caption = _style(8.5, _MUTED)
    caption.alignment = 1
    details_width = _WIDTH - _PICTURE_WIDTH - _PICTURE_GAP
    details = _header_table(fields, tight=False, width=details_width)
    thumbnail = [image, Spacer(1, 4), _text(picture.caption, caption)]
    return Table(
        [[details, "", thumbnail]],
        colWidths=[details_width, _PICTURE_GAP, _PICTURE_WIDTH],
        style=TableStyle(
            [
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                *[
                    (edge + "PADDING", (0, 0), (-1, -1), 0)
                    for edge in ("TOP", "BOTTOM", "LEFT", "RIGHT")
                ],
            ]
        ),
    )


def _story(out: ReportOut, scan_id: uuid.UUID, picture: ReportPicture | None) -> Iterator[Flowable]:
    document = out.document
    if document is None:
        raise ValueError("only a finished report can be made into a PDF")
    if not _approved(out):
        yield from _box([DRAFT_BANNER], _RED, tight=True)
    yield _text("Brain MRI analysis report", _style(16, _INK, BOLD))
    yield Spacer(1, 4)
    if out.review and out.review.approved:  # the clinician who stands behind this text (D213)
        yield _text(out.review.status, _style(10, _INK, BOLD))
        yield Spacer(1, 4)
    yield _text(f"Scan reference: {scan_id}", _SMALL)
    marks = any(_has_mark(s) for s in [*document.findings, *document.impression])
    compact = picture is not None
    yield Spacer(1, 5 if compact or not marks else 10)
    yield _patient_header(document.header, picture, tight=not marks)
    yield Spacer(1, 5 if compact else (10 if marks else 7))

    # When the checks disagree, that is the headline (D191).
    disagree = out.checks_disagree
    notice = [
        *((disagree.headline, disagree.resembles) if disagree else ()),
        # The type line ends with the same words as `uncertain` (D215).
        out.type_line or out.uncertain,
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

    def heading(text: str) -> list[Flowable]:
        return _heading(text, tight=compact or not marks)

    yield from heading("Examination")
    yield _text(document.examination)
    yield from heading("Technique")
    yield _text(" ".join(document.technique))
    yield from heading("Clinical indication")
    yield _text(document.indication)
    yield from heading("Findings")
    yield _sentences(document.findings, marks=marks, compact=compact)
    yield from heading("Impression")
    yield _sentences(document.impression, marks=marks, compact=compact)
    if marks or out.checker_notice:
        yield Spacer(1, 8)
    if marks:
        yield _text(out.verified_note, _SMALL)
    if out.checker_notice:
        yield _text(out.checker_notice, _SMALL)
    yield from heading("Limitations")
    for line in document.limitations:
        yield _text(line)
    yield from heading("Disclaimer")
    yield _text(out.disclaimer)


# ReportLab's embedded TrueType fonts keep shared state while a PDF is written, and two PDFs
# made at once in different threads can corrupt it (IndexError in ttfonts, seen in CI). So
# only one PDF is written at a time; one takes well under a second.
_RENDER_LOCK = threading.Lock()


def render_pdf(
    out: ReportOut, *, scan_id: uuid.UUID, picture: ReportPicture | None = None
) -> bytes:
    """`picture`: a PNG from picture.py. A picture that cannot be placed is left out."""
    if picture is not None:
        try:
            return _rendered(out, scan_id, picture)
        except Exception as exc:  # a fault that is not the picture's comes again below
            logger.warning("scan %s: picture left out of the PDF: %s", scan_id, type(exc).__name__)
    return _rendered(out, scan_id, None)


def _rendered(out: ReportOut, scan_id: uuid.UUID, picture: ReportPicture | None) -> bytes:
    """Laid out twice: "Page 1 of 3" needs the number of pages, so a lost page is noticed."""
    with _RENDER_LOCK:
        _, page_count = _render(out, scan_id, picture, page_count=0)
        return _render(out, scan_id, picture, page_count=page_count)[0]


def _render(
    out: ReportOut, scan_id: uuid.UUID, picture: ReportPicture | None, *, page_count: int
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
        if out.review:  # a loose page must say it too
            label = "Reviewed and approved" if out.review.approved else NOT_REVIEWED
            canvas.setFont(REGULAR, 8.5)
            canvas.drawRightString(_MARGIN + _WIDTH, _PAGE_HEIGHT - 40, label)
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
    template = PageTemplate(frames=[frame], onPage=every_page)
    if not _approved(out):

        def mark(canvas: Canvas, _doc: BaseDocTemplate) -> None:
            _draw_draft_mark(canvas, thumbnail=picture is not None and canvas.getPageNumber() == 1)

        template.onPageEnd = mark
    document.addPageTemplates([template])
    document.build(list(_story(out, scan_id, picture)))
    return buffer.getvalue(), document.page
