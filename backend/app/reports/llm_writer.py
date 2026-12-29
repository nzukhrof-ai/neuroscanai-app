"""The real report writer: the local LLM with passages from the reference library (D161-D165).

1. Search the library with the query of the tumor type (D161; never a side or region). A report
   without a tumor gets no passages and no background.
2. Ask the local model (Ollama on this machine only, app/rag/llm.py) with the frozen prompt (D162).
   It sees the facts card without the mask file name, and the passages; nothing else. The prompt is
   counted first: over MAX_PROMPT_TOKENS the lowest-ranked passage is left out ("prompt_trimmed");
   a prompt that does not fit or cannot be counted is never sent (D169).
3. Parse its JSON. Invalid JSON: ask once more with the next seed; invalid again: fallback.
4. Apply the app's rules, whatever the model wrote:
   - every side, region and volume comes from the facts card: a sentence with a claim the card does
     not confirm is dropped, and a fact the kept sentences do not state is added in the app's words;
   - imaging details the card does not hold, the disclaimer, and the prompt's own wording of the
     "uncertain" and "cannot be determined" lines are dropped; the app adds its own (D162);
   - a report without a tumor ends with the app's fixed sentences (D163);
   - background: at most 2 sentences that pass the checks of PR #19 and name no place at all
     (D165); each keeps the details (title, year, page) of the passage it came from. At least 60%
     of its content words must be in the passage it cites, or it is dropped as
     "unsupported_background" (D168);
   - every kept sentence ends with a period (D168);
   - an uncertain result: no model sentence may name the tumor type as a fact; the app's "The
     appearance suggests ... (model confidence N%)." and "The result suggests ..." are used (D170);
   - "pituitary" alone becomes "pituitary tumor"; on a 2D image the model's volume sentences give
     way to the app's; duplicate or near-duplicate sentences in a section are dropped, the app's
     own sentence kept (D170);
   - every dropped sentence is logged with its rule, also background in a report without a tumor;
   - a 3D result's volume is the tumor core volume (D171, D178): every model sentence that states
     or mentions a volume gives way to the app's "The tumor core volume is N ml.", so a reader does
     not take it for the whole lesion. The prompt is unchanged (fingerprint 52d919ef151c).
   A tumor that is suspected but could not be outlined (label "cannot_determine", D186) never
   reaches the model: its report is fixed sentences, so no type can be invented.
5. Fallback (D163, D165): when the model is not available, times out, answers invalid JSON twice,
   the library cannot be opened, or the result breaks the report format, the mock writer writes the
   report, labelled as a fallback, and never with its deliberate wrong side.

6. The raw draft (every sentence as the model wrote it, and what became of it) goes with the report
   into its encrypted file (D200).

Report text, prompts and passages are never logged; only the kind of a drop or a failure.
"""

import logging
import math
import re
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

from pydantic import ValidationError

from app.inference.contract import FactsCard, Hemisphere
from app.models import InputType
from app.rag import checks as rag_checks
from app.rag.llm import LlmUnavailableError, ModelFailedError, NotLocalError
from app.rag.prompt import (
    MAX_PROMPT_TOKENS,
    MODEL_OPTIONS,
    UNCERTAIN_LINE,
    messages_for,
    prompt_fingerprint,
)
from app.rag.search import IndexMismatchError, Library, search_card
from app.reports import claims
from app.reports.contract import (
    MAX_BACKGROUND,
    MAX_RAW_SENTENCE,
    MAX_RAW_SENTENCES,
    MAX_REPLY,
    BackgroundSentence,
    ClaimType,
    FallbackReason,
    Fate,
    Polarity,
    RawDraft,
    RawSentence,
    Report,
    SourceDetail,
    WriterDetails,
)
from app.reports.excerpts import retrieved
from app.reports.interfaces import ReportWriter, WrittenReport
from app.reports.mock import (
    SPECIALIST,
    SUSPECTED_FINDINGS,
    SUSPECTED_IMPRESSION,
    MockReportWriter,
)
from app.reports.review import one_full_stop
from app.schemas.scans import UNCERTAIN_NOTICE

logger = logging.getLogger(__name__)

# The app's own sentences (D162, D163). The 2D and orientation lines are the mock writer's.
NO_LOCATION_SENTENCE = "The side and region of the tumor cannot be verified for this scan."
NO_TUMOR_FINDING = "No tumor detected by the model."
NO_TUMOR_IMPRESSION = (
    "A normal result does not rule out small lesions or lesions visible only on other sequences.",
    "Specialist review is required.",
)
# The frozen prompt calls every card without a location "a single 2D image" (app/rag/prompt.py).
_CALLS_IT_2D = re.compile(r"\b(?:2D|two-dimensional|single (?:image|slice))\b", re.IGNORECASE)
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+(?=[\"'(\[]*[A-Z])")
_CITATION = re.compile(r"\s*\[(?:chunk_\d{4}(?:\s*,\s*)?)+\]")
_TYPES = {"glioma": "a glioma", "meningioma": "a meningioma", "pituitary": "a pituitary tumor"}


RETRY_AFTER_S = 2.0  # after making room, before the one more try


class ChatModel(Protocol):
    """What the writer needs from the model client (app.rag.llm.LocalOllama; a fake in tests)."""

    def chat_json(
        self, model: str, messages: Sequence[Mapping[str, str]], options: Mapping[str, Any]
    ) -> str: ...

    def prompt_tokens(self, model: str, messages: Sequence[Mapping[str, str]]) -> int: ...


class PromptTooLongError(LlmUnavailableError):
    """The prompt does not fit even without passages: nothing is sent (D169)."""


@dataclass
class _Written:
    """One sentence of the model and what became of it (RawSentence)."""

    section: Literal["findings", "impression", "background"]
    text: str
    final: str | None = None
    reason: str | None = None  # set: removed


NOT_USED = "the whole draft was not used (fixed sentences instead)"


@dataclass
class Draft:
    """Everything about one report, for the writer and for the 38-card run (B6)."""

    passages: list[dict[str, Any]]
    raw_text: str | None = None
    raw: dict[str, Any] | None = None
    retried: bool = False
    seed: int = int(MODEL_OPTIONS["seed"])
    report: Report | None = None
    dropped: list[str] = field(default_factory=list)  # kinds of drops, never text
    prompt_tokens: int | None = None  # of the prompt that was sent
    trimmed: list[int] = field(default_factory=list)  # token counts that were too long (D169)
    written: list[_Written] = field(default_factory=list)  # the model's sentences, in order (D200)

    def drop(self, item: _Written, reason: str) -> None:
        """The kind goes to the log; the sentence only into the encrypted report file."""
        self.dropped.append(f"{item.section}: {reason}")
        item.final, item.reason = None, reason

    def record(self) -> RawDraft | None:
        """The model's answer as it is stored: None when it gave none."""
        if self.raw_text is None:
            return None
        sentences = [
            RawSentence(
                section=item.section,
                text=_storable(item.text, MAX_RAW_SENTENCE),
                fate=_fate(item),
                reason=item.reason or (None if item.final else NOT_USED),
                final=None if item.reason else item.final,
            )
            for item in self.written[:MAX_RAW_SENTENCES]
        ]
        return RawDraft(
            reply=_storable(self.raw_text, MAX_REPLY),
            usable=self.raw is not None,
            retried=self.retried,
            sentences=sentences,
            sentences_left_out=max(0, len(self.written) - MAX_RAW_SENTENCES),
        )


def _storable(text: str, limit: int) -> str:
    """JSON from a model may hold half a character pair, which cannot be written to a file."""
    return text.encode("utf-8", "replace").decode("utf-8")[:limit]


def _fate(item: _Written) -> Fate:
    if item.reason or item.final is None:
        return Fate.REMOVED
    text = " ".join(
        _CITATION.sub("", item.text).split()
    )  # the period and the passage id do not count
    same = text.rstrip(" .!;:,") == item.final.rstrip(".")
    return Fate.KEPT if same else Fate.REWORDED


def _card_for_prompt(facts: FactsCard) -> dict[str, Any]:
    """The facts card without the mask file name: the model never sees anything of the mask."""
    return facts.model_dump(mode="json", exclude={"mask_file"})


def _sentences(items: list[str]) -> list[str]:
    """One sentence per item, as the report format wants; whitespace tidied."""
    out: list[str] = []
    for item in items:
        for part in _SENTENCE_END.split(" ".join(item.split())):
            if part:
                out.append(part)
    return out


def _with_period(sentence: str) -> str | None:
    """The sentence ending with a period (D168); None for a question, which a report never asks."""
    text = one_full_stop(sentence.rstrip())  # "glioma.." (D236)
    if text.endswith("?"):
        return None
    return text if text.endswith(".") else text.rstrip(" !;:,") + "."


_PITUITARY_ALONE = re.compile(
    r"\bpituitary\b(?!\s+(?:tumou?rs?|adenomas?|macroadenomas?|microadenomas?|glands?|region|"
    r"fossa|stalk|lesions?|mass(?:es)?|apoplexy|carcinomas?|neoplasms?)\b)",
    re.IGNORECASE,
)
_VOLUME_WORD = re.compile(r"\bvolumes?\b", re.IGNORECASE)
# D171-RAG: a kept sentence that opens with "It" or "This" after a dropped sentence would point at
# the dropped one: it is written about "The tumor" instead. "This" + another noun ("This finding")
# cannot be rewritten safely and is dropped.
_POINTS_BACK = re.compile(r"^(?:it|this)\b", re.IGNORECASE)
_TO_THE_TUMOR = re.compile(
    r"^(?:it|this(?:\s+(?:tumou?r|mass|lesion|neoplasm))?)(?=\s+(?:is|was|has|appears|may|could|"
    r"can|might|seems|suggests|indicates|represents|shows|involves|measures|lies|extends|occupies|"
    r"demonstrates|does|would)\b|\s+(?=[a-z]))",
    re.IGNORECASE,
)
# Words that do not change what a sentence says, for finding duplicates (D170).
_FILLER_WORDS = (
    "a an the is are was were be been there this that it seen present identified detected noted "
    "visible observed evident found shown located by model on in of"
)
_FILLER = frozenset(_FILLER_WORDS.split())
NEAR_DUPLICATE = 0.75  # share of words two sentences have in common (Jaccard) to count as one


def _pituitary_tumor(sentence: str) -> str:
    """Always "pituitary tumor": "The tumor is a pituitary." -> "... a pituitary tumor." (D170)."""
    return _PITUITARY_ALONE.sub(lambda m: f"{m.group(0)} tumor", sentence)


def _the_tumor(sentence: str) -> str | None:
    """ "It is in the left hemisphere." -> "The tumor is in the left hemisphere." (D171-RAG); None
    when the sentence cannot be rewritten ("This finding is ..."). "It"/"This tumor" before any
    word; "This" alone only before a verb."""
    words = sentence.split(maxsplit=2)
    if words[0].lower() == "it" or (
        len(words) > 1 and words[1].lower() in {"tumor", "tumour", "mass", "lesion", "neoplasm"}
    ):
        rewritten = _TO_THE_TUMOR.sub("The tumor", sentence, count=1)
    elif re.match(r"^this\s+(?:is|was|has|appears|may|could|can|might|seems|suggests|indicates|"
                  r"represents|shows|involves|measures|lies|extends|occupies|demonstrates)\b",
                  sentence, re.IGNORECASE):  # fmt: skip
        rewritten = re.sub(r"^this", "The tumor", sentence, count=1, flags=re.IGNORECASE)
    else:
        return None
    return rewritten if rewritten != sentence else None


def _signature(sentence: str) -> frozenset[str]:
    words = (w.strip(".") for w in re.findall(r"[a-z0-9.%]+", sentence.lower()))
    return frozenset(w for w in words if w and w not in _FILLER)


def _same(a: frozenset[str], b: frozenset[str]) -> bool:
    """Exact or near duplicates ("No tumor is seen." / "No tumor is present."); a different
    number never is."""
    if a == b:
        return True
    numbers = {w for w in a | b if any(c.isdigit() for c in w)}
    if numbers - (a & b) or min(len(a), len(b)) < 3:
        return False
    return len(a & b) / len(a | b) >= NEAR_DUPLICATE


def _dedupe(sentences: list[str], from_model: set[str], where: str, draft: Draft) -> list[str]:
    """Drops a model sentence that repeats an app sentence or an earlier sentence of the same
    section; the app's own sentences are always kept (D170)."""
    app = [_signature(s) for s in sentences if s not in from_model]
    out: list[str] = []
    seen: list[frozenset[str]] = []
    for sentence in sentences:
        sig = _signature(sentence)
        if sentence in from_model and any(_same(sig, other) for other in [*app, *seen]):
            used = [w for w in draft.written if w.section == where and w.final == sentence]
            if used:
                draft.drop(used[-1], "duplicate")
            else:  # an app sentence that the model also wrote in the other section
                draft.dropped.append(f"{where}: duplicate")
            continue
        out.append(sentence)
        seen.append(sig)
    return out


def _percent(confidence: float) -> int:
    return math.floor(confidence * 100 + 1e-6)


def _volume_text(volume_ml: float) -> str:
    return "less than 0.1 ml" if volume_ml < 0.1 else f"{volume_ml:.1f} ml"


class _Facts:
    """What a sentence may say about place and size, from the facts card only."""

    def __init__(self, facts: FactsCard) -> None:
        self.facts = facts
        side = facts.hemisphere
        self.location_known = facts.tumor_present is True and side not in (
            None,
            Hemisphere.CANNOT_VERIFY,
        )

    @staticmethod
    def states_volume(sentence: str) -> bool:
        """A volume in the sentence ("44 ml"), with or without the word."""
        return any(claim.type is ClaimType.VOLUME for claim in claims.extract(sentence))

    def confirms(self, sentence: str) -> tuple[bool, set[str]]:
        """(the card confirms every claim, which facts the sentence states)."""
        stated: set[str] = set()
        if not self.location_known and claims.names_place_word(sentence):
            return False, stated  # no side or region may be named (2D, unknown orientation)
        for claim in claims.extract(sentence):
            if claim.polarity is Polarity.NEGATED:
                return False, stated  # the outline cannot confirm an absence
            if claim.type in (ClaimType.SIZE, ClaimType.MIDLINE_CROSSING):
                return False, stated  # not on the card
            if claim.type is ClaimType.VOLUME:
                volume = self.facts.volume_ml
                if volume is None or claim.value_ml is None:
                    return False, stated
                if abs(claim.value_ml - volume) > max(0.1, 0.05 * volume) + 1e-9:
                    return False, stated
                stated.add("volume")
                continue
            if not self.location_known:
                return False, stated
            if claim.side is not None:
                if claim.side is not self.facts.hemisphere:
                    return False, stated
                stated.add("side")
            if claim.region is not None:
                if claim.region not in (self.facts.regions or []):
                    return False, stated
                stated.add(f"region:{claim.region.value}")
        return True, stated


class LlmReportWriter(ReportWriter):
    name = "rag-report-1"

    def __init__(
        self,
        client: ChatModel,
        model: str,
        library: Callable[[], Library],
        *,
        embed_model: str,
    ) -> None:
        self._client = client
        self._model = model
        self._library = library  # opened on first use, so a missing index means a fallback
        self._embed_model = embed_model
        # Set by the worker: frees memory when the model could not be loaded (D238).
        self.make_room: Callable[[], None] | None = None

    def warm(self) -> bool:
        """Load the model once, with the reports' num_ctx (D168). Called by the worker at start-up,
        in the background; a failure only means the first report waits for the model to load."""
        load = getattr(self._client, "warm", None)
        if load is None:
            return False
        try:
            load(self._model, {"num_ctx": MODEL_OPTIONS["num_ctx"]})
        except (LlmUnavailableError, NotLocalError) as exc:
            logger.warning("report model not loaded at start-up: %s", exc)
            return False
        logger.info("report model loaded: %s", self._model)
        return True

    def release(self) -> None:
        """Take the model out of memory (D196): a 3D study does not fit beside it on a 16 GB
        computer. The next report loads it again. A failure changes nothing for the study."""
        unload = getattr(self._client, "release", None)
        if unload is None:
            return
        try:
            unload(self._model)
        except (LlmUnavailableError, NotLocalError) as exc:
            logger.warning("report model not released: %s", exc)
            return
        logger.info("report model released: %s", self._model)

    def runtime(self) -> dict[str, Any]:
        """What the local Ollama says about the models it has just used. Never costs the report."""
        ask = getattr(self._client, "loaded", None)
        if ask is None:
            return {}
        try:
            found = ask([self._model, self._embed_model])
        except (LlmUnavailableError, NotLocalError) as exc:
            logger.warning("report model details not recorded: %s", exc)
            return {}
        device = next((m.device for m in found if m.name == self._model), None)
        return {
            "device": device,
            "files": [{"model": m.name, "sha256": m.sha256} for m in found],
        }

    # ------------------------------------------------------------------ writing
    def write(self, facts: FactsCard) -> WrittenReport:
        if facts.tumor_type is None:
            raise ValueError("no result to write about")
        if facts.tumor_type.confidence is None:
            return WrittenReport(
                Report(
                    findings=[*SUSPECTED_FINDINGS],
                    impression=[UNCERTAIN_NOTICE, SUSPECTED_IMPRESSION, SPECIALIST],
                    sources=[],
                    model=self.name,
                )
            )
        try:
            draft = self._draft_with_room(facts)
        except LlmUnavailableError as exc:
            logger.warning("report model not available: %s", exc)
            return self._fallback(facts, FallbackReason.MODEL_UNAVAILABLE)
        except (FileNotFoundError, IndexMismatchError):
            return self._fallback(facts, FallbackReason.LIBRARY_UNAVAILABLE)
        if draft.raw is None:
            return self._fallback(facts, FallbackReason.INVALID_REPLY, draft)
        if draft.report is None:
            return self._fallback(facts, FallbackReason.INVALID_REPORT, draft)
        for kind in draft.dropped:
            logger.info("report writer dropped: %s", kind)
        return WrittenReport(
            draft.report,
            details=self._details(draft.seed),
            raw_draft=draft.record(),
            passages=retrieved(draft.passages, draft.report.background),
        )

    def _draft_with_room(self, facts: FactsCard) -> Draft:
        """A model that failed on the server's side is asked once more after making room: Ollama
        cannot load it while the 3D models fill the memory (D238)."""
        try:
            return self.draft(facts)
        except ModelFailedError as exc:
            logger.warning("report model failed, one more try with free memory: %s", exc)
            if self.make_room is not None:
                self.make_room()
            time.sleep(RETRY_AFTER_S)
            return self.draft(facts)

    def draft(self, facts: FactsCard) -> Draft:
        """Search, ask the model (one retry on invalid JSON), apply the app's rules."""
        card = _card_for_prompt(facts)
        passages = search_card(self._library(), card) if facts.tumor_present else []
        draft = Draft(passages=passages)
        messages = self._fit(card, draft)
        for attempt in range(2):
            options = dict(MODEL_OPTIONS, seed=int(MODEL_OPTIONS["seed"]) + attempt)
            draft.raw_text = self._client.chat_json(self._model, messages, options)
            draft.raw, ok = rag_checks.parse_report(draft.raw_text)
            draft.retried, draft.seed = attempt > 0, int(options["seed"])
            if ok:
                break
        if draft.raw is not None:
            try:
                draft.report = self._final(facts, draft)
            except ValidationError:
                draft.report = None
        return draft

    def _fit(self, card: dict[str, Any], draft: Draft) -> list[dict[str, str]]:
        """The prompt, counted before it is sent (D169): over MAX_PROMPT_TOKENS, the lowest-ranked
        passage is left out and the prompt counted again. Never sent too long; a prompt that cannot
        be counted is not sent either (both fall back)."""
        while True:
            messages = messages_for(card, draft.passages)
            draft.prompt_tokens = self._client.prompt_tokens(self._model, messages)
            if draft.prompt_tokens <= MAX_PROMPT_TOKENS:
                return messages
            if not draft.passages:
                raise PromptTooLongError("the prompt does not fit the model's context")
            draft.trimmed.append(draft.prompt_tokens)
            logger.info(
                "report writer prompt_trimmed: %d tokens (limit %d); %d passages left",
                draft.prompt_tokens,
                MAX_PROMPT_TOKENS,
                len(draft.passages) - 1,
            )
            draft.passages = draft.passages[:-1]  # passages come best first

    def _fallback(
        self, facts: FactsCard, reason: FallbackReason, draft: Draft | None = None
    ) -> WrittenReport:
        logger.warning("report writer fell back to fixed sentences: %s", reason.value)
        written = MockReportWriter(deliberate_faults=False).write(facts)
        raw = None
        if draft is not None:
            for item in draft.written:  # nothing of the model is in a fallback report
                item.reason = item.reason or NOT_USED
            raw = draft.record()
        return WrittenReport(
            written.report,
            fallback=reason,
            details=self._details(None),
            raw_draft=raw,
            passages=retrieved(draft.passages, []) if draft is not None else (),
        )

    def _details(self, seed: int | None) -> WriterDetails:
        return WriterDetails(
            llm_model=self._model,
            embed_model=self._embed_model,
            prompt_fingerprint=prompt_fingerprint(),
            seed=seed,
        )

    # ------------------------------------------------------------------ the app's rules
    def _final(self, facts: FactsCard, draft: Draft) -> Report:
        raw = draft.raw or {}
        rules = _Facts(facts)
        kind = facts.tumor_type
        if kind is None or kind.confidence is None:
            raise ValueError("no result to write about")
        confidence = _percent(kind.confidence)
        stated: set[str] = set()

        def keep(items: list[str], where: Literal["findings", "impression"]) -> list[str]:
            kept: list[str] = []
            # The disclaimer is three sentences: take it out before splitting (the app adds it).
            disclaimer = re.compile(re.escape(rag_checks.DISCLAIMER), re.IGNORECASE)
            cleaned = []
            for item in items:
                without = disclaimer.sub(" ", " ".join(item.split()))
                if without != " ".join(item.split()):
                    draft.written.append(_Written(where, rag_checks.DISCLAIMER))
                    draft.drop(draft.written[-1], "disclaimer")
                cleaned.append(without)
            after_drop = False  # the sentence before this one was dropped (D171-RAG)
            for original in _sentences(cleaned):
                written = _Written(where, original)
                draft.written.append(written)
                keep_one(_pituitary_tumor(original), written, after_drop, kept)
                after_drop = written.reason is not None
            from_model.update(kept)
            return kept

        def keep_one(sentence: str, written: _Written, after_drop: bool, kept: list[str]) -> None:
            def drop(reason: str) -> None:
                draft.drop(written, reason)

            if after_drop and _POINTS_BACK.match(sentence):
                rewritten = _the_tumor(sentence) if facts.tumor_present else None
                if rewritten is None:
                    drop("points to a dropped sentence")
                    return
                sentence = rewritten
            lowered = sentence.lower()
            if rag_checks.DISCLAIMER.lower() in lowered:
                drop("disclaimer")
            elif rag_checks.IMAGING_TERMS.search(sentence):
                drop("imaging detail")
            elif "cannot be determined" in lowered or lowered.startswith(
                UNCERTAIN_LINE.lower().rstrip(".")
            ):
                drop("prompt wording replaced")
            elif facts.input_type is not InputType.IMAGE_2D and _CALLS_IT_2D.search(sentence):
                drop("calls a 3D scan a 2D image")
            elif facts.tumor_present and kind.uncertain and claims.names_tumor_type(sentence):
                # Low confidence is never shown as final (CLAUDE.md, D170)
                drop("tumor type stated as fact (uncertain)")
            elif (
                facts.tumor_present
                and facts.input_type is InputType.IMAGE_2D
                and _VOLUME_WORD.search(sentence)
            ):
                drop("volume on a 2D image (the app's sentence)")
            elif facts.volume_ml is not None and (
                _VOLUME_WORD.search(sentence) or rules.states_volume(sentence)
            ):
                drop("volume (the app's tumor core sentence)")
            elif not facts.tumor_present and (
                claims.extract(sentence) or claims.names_place_word(sentence)
            ):
                drop("place or size without a tumor")
            else:
                ok, said = rules.confirms(sentence)
                if not ok:
                    drop("claim not on the facts card")
                    return
                ended = _with_period(sentence)
                if ended is None or len(ended) > 500 or not ended.isprintable():
                    drop("not a valid sentence")
                    return
                stated.update(said)
                kept.append(ended)
                written.final = ended

        from_model: set[str] = set()

        findings = keep(list(raw["findings"]), "findings")
        impression = keep(list(raw["impression"]), "impression")

        if not facts.tumor_present:
            # No background without a tumor (D165); each sentence is logged with what else is wrong
            # with it, e.g. a passage id the model was never given (B6, c20).
            for sentence in raw.get("background", []):
                problems = rag_checks.background_problems(sentence, [])
                draft.written.append(_Written("background", sentence))
                draft.drop(draft.written[-1], ", ".join(["no tumor", *problems]))
            findings.append(NO_TUMOR_FINDING)
            impression += [*NO_TUMOR_IMPRESSION]
            if kind.uncertain:
                impression.insert(0, UNCERTAIN_NOTICE)
            findings = _dedupe(findings, from_model, "findings", draft)
            impression = _dedupe(impression, from_model, "impression", draft)
            return Report(findings=findings, impression=impression, sources=[], model=self.name)

        # Facts of the card that no kept sentence states, in the app's words.
        side = facts.hemisphere
        if rules.location_known and side is not None:
            if "side" not in stated:
                place = {
                    Hemisphere.LEFT: "in the left hemisphere",
                    Hemisphere.RIGHT: "in the right hemisphere",
                    Hemisphere.BILATERAL: "in both hemispheres",
                    Hemisphere.MIDLINE: "in the midline",
                }[side]
                findings.append(f"A tumor is outlined {place}.")
            missing = [r.value for r in (facts.regions or []) if f"region:{r.value}" not in stated]
            if missing:
                names = missing[0] if len(missing) == 1 else (
                    f"{', '.join(missing[:-1])} and {missing[-1]}")  # fmt: skip
                findings.append(f"It involves the {names}.")
        else:
            findings.append(NO_LOCATION_SENTENCE)
        if facts.volume_ml is not None:  # always the app's words (D178)
            findings.append(f"The tumor core volume is {_volume_text(facts.volume_ml)}.")
        elif facts.input_type is InputType.IMAGE_2D:
            findings.append("The volume cannot be measured on a 2D image.")
        if not any(claims.names_tumor_type(s) for s in findings):
            findings.append(
                f"The appearance suggests {_TYPES[kind.label.value]} "
                f"(model confidence {confidence}%)."
            )
        if kind.uncertain:
            if not any(claims.names_tumor_type(s) for s in impression):
                impression.insert(0, f"The result suggests {_TYPES[kind.label.value]}.")
            impression.insert(0, UNCERTAIN_NOTICE)
        if SPECIALIST not in impression:
            impression.append(SPECIALIST)
        findings = _dedupe(findings, from_model, "findings", draft)
        impression = _dedupe(impression, from_model, "impression", draft)

        background, details = self._background(raw, draft)
        return Report(
            findings=findings,
            impression=impression,
            sources=[d.id for d in details],
            model=self.name,
            background=background,
            source_details=details,
        )

    def _background(
        self, raw: Mapping[str, Any], draft: Draft
    ) -> tuple[list[BackgroundSentence], list[SourceDetail]]:
        ids = [p["id"] for p in draft.passages]
        texts = {p["id"]: p["text"] for p in draft.passages}
        by_id = {p["id"]: p for p in draft.passages}
        kept: list[BackgroundSentence] = []
        for sentence in raw.get("background", []):
            written = _Written("background", sentence)
            draft.written.append(written)
            if len(kept) >= MAX_BACKGROUND:
                draft.drop(written, "more than two")
                continue
            problems = rag_checks.background_problems(sentence, ids, texts)
            if problems:
                draft.drop(written, ", ".join(problems))
                continue
            text = _with_period(" ".join(_CITATION.sub("", sentence).split())) or ""
            if claims.names_place_word(text):
                draft.drop(written, "place word")  # D165: logged, never shown
                continue
            if (
                not text
                or len(_sentences([text])) != 1
                or len(text) > 500
                or not text.isprintable()
            ):
                draft.drop(written, "not one valid sentence")
                continue
            written.final = text
            source = rag_checks.CHUNK_ID.findall(sentence)[0]
            kept.append(BackgroundSentence(text=text, source=source))
        details: list[SourceDetail] = []
        for item in kept:
            if item.source in {d.id for d in details}:
                continue
            passage = by_id[item.source]
            details.append(
                SourceDetail(
                    id=item.source,
                    title=" ".join(str(passage["title"]).split()),
                    year=int(passage["year"]),
                    page=int(passage["page"]),
                )
            )
        return kept, details
