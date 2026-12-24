"""recheck_replies.py - apply the app's current rules to stored model replies, without the LLM (D170).

    cd backend
    uv run python ../ml/rag/recheck_replies.py ../ml/rag/real_run/gpu

Reads the per-card files real_run.py wrote (<card>.json with `raw_replies`), and for every card the
model wrote, sends its stored reply through today's writer rules (`LlmReportWriter`, the same code
as the worker) instead of asking the model again. It reports per card what changes against the
stored report: sentences dropped (with the rule), sentences added by the app, background kept or
dropped, and contradicted sentences.

The passages are found again with the app's search (D161: the query depends only on the tumor
type), which needs the embedding model (nomic-embed-text) but not the language model. The library
must be the rated one (614 chunks), as in real_run.py. Synthetic cards only (cards.json).

Writes <run folder>/recheck.json (git-ignored with the run: it holds model text).
"""

import argparse
import json
import logging
import os
import re
import sys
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
from app.rag.search import Library  # noqa: E402
from app.reports.build import build_report  # noqa: E402
from app.reports.contract import SentenceStatus  # noqa: E402
from app.reports.llm_writer import LlmReportWriter  # noqa: E402
from app.reports.registry import CHECKERS, DEFAULT_CHECKER  # noqa: E402

RUNS = HERE / "real_run"
EXPECTED_CHUNKS = 614


class Replay:
    """Answers with the stored reply; counts nothing (the stored prompt was already sent)."""

    def __init__(self) -> None:
        self.reply = ""
        self.passage_ids: list[str] = []

    def chat_json(
        self, model: str, messages: Sequence[Mapping[str, str]], options: Mapping[str, Any]
    ) -> str:
        self.passage_ids = re.findall(r"^\[(chunk_\d{4})\]", messages[-1]["content"], re.M)
        return self.reply

    def prompt_tokens(self, model: str, messages: Sequence[Mapping[str, str]]) -> int:
        return 0


class Drops(logging.Handler):
    def __init__(self) -> None:
        super().__init__(logging.INFO)
        self.kinds: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        if record.msg == "report writer dropped: %s" and record.args:
            self.kinds.append(str(record.args[0]))  # type: ignore[index]


def facts_of(card: dict[str, Any]) -> FactsCard:
    card = dict(card)
    three_d_tumor = card["tumor_present"] and card["input_type"] == "3d_volume"
    card["mask_file"] = f"masks/{uuid.uuid4()}.nii.gz" if three_d_tumor else None
    return FactsCard.model_validate_json(json.dumps(card))


def norm(sentence: str) -> str:
    return " ".join(re.sub(r"\s*\[[^\]]*\]", "", sentence).split()).rstrip(".").lower()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("run", type=Path, help="folder with real_run.py's <card>.json files")
    args = ap.parse_args()
    run = args.run.resolve()
    if RUNS.resolve() not in (run, *run.parents):
        sys.exit("the run folder must be ml/rag/real_run or a folder inside it (git-ignored)")
    settings = Settings()
    chunks_file = settings.rag_index_dir / "chunks.jsonl"
    count = sum(1 for line in chunks_file.read_text(encoding="utf-8").splitlines() if line.strip())
    if count != EXPECTED_CHUNKS:
        sys.exit(f"STOP: the library has {count} chunks, not {EXPECTED_CHUNKS}.")
    ollama = LocalOllama(settings.ollama_host, timeout_s=settings.report_llm_timeout_s)
    library = Library.open(
        settings.rag_index_dir,
        settings.embed_model,
        lambda text: ollama.embed(settings.embed_model, text),
    )
    replay = Replay()
    writer = LlmReportWriter(
        replay, settings.report_llm_model, lambda: library, embed_model=settings.embed_model
    )
    drops = Drops()
    logging.getLogger("app.reports.llm_writer").addHandler(drops)
    logging.getLogger("app.reports.llm_writer").setLevel(logging.INFO)
    cards = {c["id"]: c for c in json.loads((HERE / "cards.json").read_text(encoding="utf-8"))}

    rows = []
    for path in sorted(run.glob("c[0-9][0-9].json")):
        stored = json.loads(path.read_text(encoding="utf-8"))
        cid = stored["id"]
        if stored.get("written_by") != "model" or not stored.get("raw_replies"):
            rows.append({"id": cid, "skipped": f"written by {stored.get('written_by')}"})
            continue
        replay.reply = stored["raw_replies"][-1]
        drops.kinds.clear()
        new = build_report(writer, CHECKERS[DEFAULT_CHECKER](), facts_of(cards[cid]["card"]), None)
        old_report = stored["report"]
        old = {"findings": old_report["findings"], "impression": old_report["impression"],
               "background": [b["text"] for b in stored.get("background", [])]}  # fmt: skip
        now = {"findings": new.report.findings, "impression": new.report.impression,
               "background": [b.text for b in new.report.background]}  # fmt: skip
        change: dict[str, Any] = {"id": cid, "note": cards[cid]["note"]}
        for part in ("findings", "impression", "background"):
            before = {norm(s): s for s in old[part]}
            after = {norm(s): s for s in now[part]}
            change[f"{part}_removed"] = [s for k, s in before.items() if k not in after]
            change[f"{part}_added"] = [s for k, s in after.items() if k not in before]
        statuses = [c.status for c in (*new.checks.findings, *new.checks.impression)]
        change["contradicted"] = [
            s for s, st in zip(new.report.sentences(), statuses, strict=True)
            if st is SentenceStatus.CONTRADICTED
        ]  # fmt: skip
        change["fallback"] = new.fallback.value if new.fallback else None
        # Runs since D170 store the passages they sent; they must be the ones found again.
        sent = stored.get("passage_ids")
        change["passages_match"] = None if sent is None else sent == replay.passage_ids
        if change["passages_match"] is False:
            print(f"   WARNING: passages differ from the run ({sent} vs {replay.passage_ids})")
        change["rules"] = list(drops.kinds)
        change["report"] = now
        rows.append(change)
        changed = any(change[k] for k in change if k.endswith(("_removed", "_added")))
        print(f"{cid} {cards[cid]['note']}: {'changed' if changed else 'unchanged'}"
              f"{' (fallback ' + change['fallback'] + ')' if change['fallback'] else ''}")  # fmt: skip
        for part in ("findings", "impression", "background"):
            for s in change[f"{part}_removed"]:
                print(f"   - {part}: {s}")
            for s in change[f"{part}_added"]:
                print(f"   + {part}: {s}")
        if change["rules"]:
            print(f"   rules: {'; '.join(change['rules'])}")
    checked = [r for r in rows if "skipped" not in r]
    summary = {
        "cards": len(rows),
        "rechecked": len(checked),
        "changed": sum(
            any(r[k] for k in r if k.endswith(("_removed", "_added"))) for r in checked
        ),
        "rules": dict(Counter(k for r in checked for k in r["rules"]).most_common()),
        "background_before": sum(
            len(json.loads((run / f"{r['id']}.json").read_text("utf-8")).get("background", []))
            for r in checked
        ),
        "background_after": sum(len(r["report"]["background"]) for r in checked),
        "contradicted": sum(len(r["contradicted"]) for r in checked),
        "fallback": sum(1 for r in checked if r["fallback"]),
    }
    (run / "recheck.json").write_text(
        json.dumps({"summary": summary, "rows": rows}, indent=1), encoding="utf-8"
    )
    print(json.dumps(summary, indent=1))


if __name__ == "__main__":
    main()
