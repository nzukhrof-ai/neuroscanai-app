"""Short excerpts of the passages a report writer was given, for the Report trail (D211).

At most about two lines of each passage are kept with the report, never the passage itself. A
passage that a background sentence came from is quoted where that sentence came from. No excerpt
names an image or language model: those names never appear on a clinical page.
"""

import logging
import re
from collections.abc import Mapping, Sequence
from typing import Any

from pydantic import ValidationError

from app.rag.checks import best_source_sentence, source_sentences
from app.reports.contract import MAX_EXCERPT, BackgroundSentence, RetrievedPassage

logger = logging.getLogger(__name__)

# Never on a clinical page (owner's rule); the audit log, admin and export may name them.
MODEL_NAMES = re.compile(
    r"res-?net|conv-?next|nn-?u-?net|\bu-?net|dense-?net|llama|ollama|chroma(?!t)|\bcgvm|"
    r"nomic-embed|\bcls4\b|seg2d|gate2",
    re.IGNORECASE,
)
_ELLIPSIS = "..."


def _shortened(text: str) -> str:
    if len(text) <= MAX_EXCERPT:
        return text
    return text[: MAX_EXCERPT - len(_ELLIPSIS)].rsplit(" ", 1)[0].rstrip(" ,;:") + _ELLIPSIS


def excerpt(text: str, used_for: str | None = None) -> str | None:
    """The sentence `used_for` came from, or the first whole sentence; None if none can be shown."""
    tidy = " ".join("".join(c if c.isprintable() else " " for c in text).split())
    sentences = source_sentences(tidy)
    if used_for is not None:
        sentences = [best_source_sentence(used_for, tidy), *sentences]
    else:
        # A passage is cut out of a page, so its first sentence often starts in the middle.
        sentences.sort(key=lambda s: not (s[:1].isupper() and len(s) > 40))
    return next((_shortened(s) for s in sentences if s and not MODEL_NAMES.search(s)), None)


def retrieved(
    passages: Sequence[Mapping[str, Any]], background: Sequence[BackgroundSentence]
) -> tuple[RetrievedPassage, ...]:
    used = {b.source: b.text for b in reversed(background)}
    out = []
    for passage in passages:
        try:
            out.append(
                RetrievedPassage(
                    id=str(passage["id"]),
                    title=" ".join(str(passage["title"]).split()),
                    year=int(passage["year"]),
                    page=int(passage["page"]),
                    excerpt=excerpt(str(passage["text"]), used.get(str(passage["id"]))),
                )
            )
        except (KeyError, ValueError, ValidationError):  # it must not cost the report
            logger.warning("a passage could not be recorded for the report trail")
    return tuple(out)
