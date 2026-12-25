"""real_run.py - B6: the 38 synthetic facts cards through the app's real report path (D167).

    cd backend
    uv run python ../ml/rag/real_run.py            # all 38 cards
    uv run python ../ml/rag/real_run.py --card c01 # one card (repeat --card for more)
    uv run python ../ml/rag/real_run.py --out ../ml/rag/real_run/gpu   # another output folder

Before the first card the model is loaded once, as the worker does at start-up (D168), so the
first card's time does not include loading the model; that time is recorded as `warm_seconds`.

Each card goes through exactly what the worker does: `make_writer(settings)` (REPORT_WRITER must be
rag-report-1) -> `build_report(writer, mock checker, facts, mask)`. Nothing of the prompt or the
rules is changed here; the script only watches:
  - the model's raw replies (a recording wrapper around the local Ollama client),
  - the writer's drop log ("report writer dropped: <kind>", kinds only),
  - the stored report: fallback reason, sentences, background with sources, check statuses.

Synthetic cards only (ml/rag/cards.json), no patient data. The cards are prompt cards without
`mask_file`; the facts-card contract needs one, so a 3D tumor card gets a placeholder name (the model
never sees it, D162) and a 2D or no-tumor card gets null (D155). The checker is the
mock checker, because these cards have no outline for the real one (D197); it compares each claim with the facts card.

Writes <out>/<card>.json (raw model output: git-ignored, it may echo paper text) and, for a run
of all cards, <out>/summary.json, which docs/b6_real_run.md is written from. <out> is
ml/rag/real_run unless --out names another folder; keep it inside ml/rag/real_run/ (git-ignored).
"""

import argparse
import json
import logging
import os
import re
import statistics
import sys
import time
import uuid
from collections import Counter
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent.parent / "backend"))

os.environ["REPORT_WRITER"] = "rag-report-1"

from app.core.config import Settings  # noqa: E402
from app.inference.contract import FactsCard  # noqa: E402
from app.rag.llm import LocalOllama  # noqa: E402
from app.rag.prompt import MAX_PROMPT_TOKENS, MODEL_OPTIONS, prompt_fingerprint  # noqa: E402
from app.reports.build import build_report  # noqa: E402
from app.reports.contract import SentenceStatus  # noqa: E402
from app.reports.llm_writer import LlmReportWriter, _sentences  # noqa: E402
from app.reports.mock import MockReportChecker  # noqa: E402
from app.reports.registry import make_writer  # noqa: E402

OUT = HERE / "real_run"
EXPECTED_CHUNKS = 614  # the rated library (D164, A7)
CITATION = re.compile(r"\s*\[[^\]]*\]")
PASSAGE_ID = re.compile(r"^\[(chunk_\d{4})\]", re.MULTILINE)


class Recording:
    """The local Ollama client, unchanged, with each chat reply and its time kept."""

    def __init__(self, client: LocalOllama) -> None:
        self.client = client
        self.replies: list[str] = []
        self.chat_seconds: list[float] = []
        self.prompt_counts: list[int] = []
        self.passage_ids: list[str] = []

    def chat_json(
        self, model: str, messages: Sequence[Mapping[str, str]], options: Mapping[str, Any]
    ) -> str:
        self.passage_ids = PASSAGE_ID.findall(messages[-1]["content"])  # as sent (D170)
        start = time.perf_counter()
        try:
            reply = self.client.chat_json(model, messages, options)
        finally:
            self.chat_seconds.append(round(time.perf_counter() - start, 1))
        self.replies.append(reply)
        return reply

    def embed(self, model: str, text: str) -> list[float]:
        return self.client.embed(model, text)

    def warm(self, model: str, options: Mapping[str, Any]) -> None:
        self.client.warm(model, options)

    def prompt_tokens(self, model: str, messages: Sequence[Mapping[str, str]]) -> int:
        count = self.client.prompt_tokens(model, messages)
        self.prompt_counts.append(count)
        return count


class Drops(logging.Handler):
    def __init__(self) -> None:
        super().__init__(logging.INFO)
        self.kinds: list[str] = []
        self.trimmed = 0

    def emit(self, record: logging.LogRecord) -> None:
        if record.msg == "report writer dropped: %s" and record.args:
            self.kinds.append(str(record.args[0]))  # type: ignore[index]
        elif str(record.msg).startswith("report writer prompt_trimmed"):
            self.trimmed += 1


def norm(sentence: str) -> str:
    return " ".join(CITATION.sub("", sentence).split()).rstrip(".").lower()


def facts_of(card: dict[str, Any]) -> FactsCard:
    card = dict(card)
    three_d_tumor = card["tumor_present"] and card["input_type"] == "3d_volume"
    card["mask_file"] = f"masks/{uuid.uuid4()}.nii.gz" if three_d_tumor else None
    return FactsCard.model_validate_json(json.dumps(card))


def model_sentences(reply: str | None) -> list[str]:
    try:
        raw = json.loads(reply or "")
    except ValueError:
        return []
    if not isinstance(raw, dict):
        return []
    items = [s for key in ("findings", "impression", "background")
             for s in (raw.get(key) or []) if isinstance(s, str)]  # fmt: skip
    return _sentences(items)


def run_card(entry: dict[str, Any], writer: LlmReportWriter, rec: Recording, drops: Drops) -> dict:  # type: ignore[type-arg]
    rec.replies.clear()
    rec.chat_seconds.clear()
    rec.prompt_counts.clear()
    rec.passage_ids = []
    drops.kinds.clear()
    drops.trimmed = 0
    facts = facts_of(entry["card"])
    start = time.perf_counter()
    stored = build_report(writer, MockReportChecker(), facts, None)
    seconds = round(time.perf_counter() - start, 1)
    report, checks = stored.report, stored.checks
    wrote = model_sentences(rec.replies[-1] if rec.replies else None)
    said = {norm(s) for s in wrote}
    final = [*report.findings, *report.impression, *(b.text for b in report.background)]
    kept = [s for s in final if norm(s) in said]
    statuses = [c.status for c in (*checks.findings, *checks.impression)]
    contradicted = [s for s, c in zip(report.sentences(), statuses, strict=True)
                    if c is SentenceStatus.CONTRADICTED]  # fmt: skip
    return {
        "id": entry["id"],
        "note": entry["note"],
        "written_by": "fallback" if stored.fallback else "model",
        "fallback_reason": stored.fallback.value if stored.fallback else None,
        "seconds": seconds,
        "chat_seconds": list(rec.chat_seconds),
        "retried": len(rec.replies) > 1,
        "prompt_tokens": rec.prompt_counts[-1] if rec.prompt_counts else None,  # as sent
        "prompt_trimmed": drops.trimmed,  # passages left out to fit (D169)
        "passage_ids": list(rec.passage_ids),  # for recheck_replies.py (D170)
        "model_sentences": len(wrote) if not stored.fallback else 0,
        "kept_sentences": len(kept) if not stored.fallback else 0,
        "added_by_app": len(final) - len(kept) if not stored.fallback else len(final),
        "dropped": [k.split(": ", 1)[1] if ": " in k else k for k in drops.kinds],
        "dropped_where": list(drops.kinds),
        "background": [
            {"text": b.text, "source": report.source_of(b).model_dump()} for b in report.background
        ],
        "contradicted": contradicted,
        "statuses": [s.value for s in statuses],
        "report": {"findings": report.findings, "impression": report.impression},
        "writer_details": stored.writer_details.model_dump() if stored.writer_details else None,
        "raw_replies": list(rec.replies),  # git-ignored folder only
    }


def summary(rows: list[dict]) -> dict:  # type: ignore[type-arg]
    seconds = [r["seconds"] for r in rows]
    return {
        "cards": len(rows),
        "model": sum(r["written_by"] == "model" for r in rows),
        "fallback": sum(r["written_by"] == "fallback" for r in rows),
        "fallback_reasons": dict(
            Counter(r["fallback_reason"] for r in rows if r["fallback_reason"])
        ),
        "retried": sum(r["retried"] for r in rows),
        "max_prompt_tokens": max((r["prompt_tokens"] or 0) for r in rows) if rows else None,
        "prompt_trimmed": sum(r["prompt_trimmed"] for r in rows),
        "median_seconds": statistics.median(seconds) if seconds else None,
        "max_seconds": max(seconds) if seconds else None,
        "model_sentences": sum(r["model_sentences"] for r in rows),
        "kept_sentences": sum(r["kept_sentences"] for r in rows),
        "added_by_app": sum(r["added_by_app"] for r in rows),
        "dropped_by_rule": dict(Counter(k for r in rows for k in r["dropped"]).most_common()),
        "background_kept": sum(len(r["background"]) for r in rows),
        "contradicted": sum(len(r["contradicted"]) for r in rows),
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--card", action="append", help="card id, e.g. c01; may be repeated")
    ap.add_argument("--out", type=Path, default=OUT, help="output folder (git-ignored)")
    args = ap.parse_args()
    out = args.out.resolve()
    if OUT.resolve() not in (out, *out.parents):
        sys.exit("--out must be ml/rag/real_run or a folder inside it (git-ignored: raw replies)")
    settings = Settings()  # .env is read, nothing of it is printed
    assert settings.report_writer == LlmReportWriter.name
    rec = Recording(LocalOllama(settings.ollama_host, timeout_s=settings.report_llm_timeout_s))
    writer = make_writer(settings, client=rec)
    assert isinstance(writer, LlmReportWriter)
    drops = Drops()
    logging.getLogger("app.reports.llm_writer").addHandler(drops)
    logging.getLogger("app.reports.llm_writer").setLevel(logging.INFO)

    # Her library must be the rated one (D164, A7): 614 chunks.
    chunks_file = settings.rag_index_dir / "chunks.jsonl"
    count = (
        sum(1 for line in chunks_file.read_text(encoding="utf-8").splitlines() if line.strip())
        if chunks_file.is_file()
        else 0
    )
    print(f"library: {count} chunks in {chunks_file}", flush=True)
    if count != EXPECTED_CHUNKS:
        sys.exit(
            f"STOP: the library has {count} chunks, not {EXPECTED_CHUNKS}. It must match the rated "
            "library: check that every PDF in sources_library.csv is in LIBRARY/ with the right file "
            "name, rebuild with build_index.py, and send the build_index.py output to the owner. "
            "Nothing was run."
        )
    cards = json.loads((HERE / "cards.json").read_text(encoding="utf-8"))
    if args.card:
        cards = [c for c in cards if c["id"] in set(args.card)]
    out.mkdir(parents=True, exist_ok=True)
    start = time.perf_counter()
    warmed = writer.warm()  # as the worker does at start-up (D168)
    warm_seconds = round(time.perf_counter() - start, 1)
    print(f"model loaded: {warmed} ({warm_seconds} s)", flush=True)
    rows = []
    for entry in cards:
        row = run_card(entry, writer, rec, drops)
        rows.append(row)
        (out / f"{row['id']}.json").write_text(json.dumps(row, indent=1), encoding="utf-8")
        print(f"{row['id']} {row['written_by']:8} {row['fallback_reason'] or '':18} {row['seconds']:6.1f}s "
              f"wrote {row['model_sentences']:2} kept {row['kept_sentences']:2} "
              f"dropped {len(row['dropped'])} bg {len(row['background'])} "
              f"contradicted {len(row['contradicted'])}", flush=True)  # fmt: skip
    result = {"summary": summary(rows), "settings": {
        "llm_model": settings.report_llm_model, "embed_model": settings.embed_model,
        "checker": MockReportChecker.name, "timeout_s": settings.report_llm_timeout_s,
        "num_ctx": MODEL_OPTIONS["num_ctx"], "prompt_fingerprint": prompt_fingerprint(),
        "warmed": warmed, "warm_seconds": warm_seconds, "library_chunks": count,
        "max_prompt_tokens_allowed": MAX_PROMPT_TOKENS}, "rows": [{k: v for k, v in r.items() if k != "raw_replies"}
                                             for r in rows]}  # fmt: skip
    if not args.card:
        (out / "summary.json").write_text(json.dumps(result, indent=1), encoding="utf-8")
    print(json.dumps({**result["settings"], **result["summary"]}, indent=1))


if __name__ == "__main__":
    main()
