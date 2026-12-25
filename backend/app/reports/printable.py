"""The fonts of the PDF and which characters they can print. Apart from pdf.py, so a form can refuse
a name the PDF could not print without loading the page layout (D210)."""

from pathlib import Path

from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont

_FONTS = Path(__file__).parent / "fonts"
REGULAR, BOLD = "IBMPlexSans", "IBMPlexSans-SemiBold"
_REGULAR_FONT = TTFont(REGULAR, str(_FONTS / "IBMPlexSans-Regular.ttf"))
pdfmetrics.registerFont(_REGULAR_FONT)
pdfmetrics.registerFont(TTFont(BOLD, str(_FONTS / "IBMPlexSans-SemiBold.ttf")))
_GLYPHS: frozenset[int] = frozenset(_REGULAR_FONT.face.charToGlyph)


def can_print(text: str) -> bool:
    return all(ord(c) in _GLYPHS for c in text)


def drawable(text: str) -> str:
    """A character the font lacks would print as an empty box, so its code is printed instead."""
    return "".join(c if ord(c) in _GLYPHS else f"[U+{ord(c):04X}]" for c in text)
