"""Compare the claim extractor with a labelled file (format: README.md in this folder).

Run from the repository root:

    uv run --project backend python ml/evaluation/claims/eval_claims.py \
        ml/evaluation/claims/claims_dev.jsonl

Prints, per claim type, precision, recall and F1 for "detected" (a claim of that type was paired
with a labelled one) and "exact" (every field equal); per field (side, region, polarity, certainty)
precision, recall and F1; the sentences labelled with no claims that got a claim anyway (false
alarms); and every sentence where the extractor and the label disagree, with the span each claim
was read from.

Pairing, within one sentence: claims of the same type are paired greedily, most agreeing fields
first. A location pair needs the same region, or the same side when one of the two has no region.
Numbers count as equal within 0.05. Spans are not labelled, so they are printed, not scored.
"""

import argparse
import json
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "backend"))

from app.reports.claims import extract

TYPES = ("location", "volume", "size", "midline_crossing")
FIELDS = ("side", "region", "polarity", "certainty")
VALUE = {"volume": "value_ml", "size": "max_diameter_mm"}
TOLERANCE = 0.05


def _equal(a: Any, b: Any) -> bool:
    if isinstance(a, float | int) and isinstance(b, float | int):
        return abs(float(a) - float(b)) <= TOLERANCE
    return bool(a == b)


def _fields(claim: dict[str, Any]) -> list[str]:
    kind = claim["type"]
    names = ["polarity", "certainty"]
    if kind == "location":
        names += ["side", "region"]
    elif kind in VALUE:
        names.append(VALUE[kind])
    return names


def _agreement(gold: dict[str, Any], pred: dict[str, Any]) -> int:
    """How many fields agree; -1 when the two claims may not be paired."""
    if gold["type"] != pred["type"]:
        return -1
    if gold["type"] == "location":
        same_region = gold["region"] == pred["region"]  # both null counts too
        same_side = gold["side"] is not None and gold["side"] == pred["side"]
        one_without_region = gold["region"] is None or pred["region"] is None
        if not (same_region or (same_side and one_without_region)):
            return -1
    return sum(_equal(gold.get(f), pred.get(f)) for f in _fields(gold))


def pair(
    gold: list[dict[str, Any]], pred: list[dict[str, Any]]
) -> list[tuple[int, int]]:
    options = sorted(
        (
            (-_agreement(g, p), gi, pi)
            for gi, g in enumerate(gold)
            for pi, p in enumerate(pred)
            if _agreement(g, p) >= 0
        )
    )
    used_g: set[int] = set()
    used_p: set[int] = set()
    pairs = []
    for _, gi, pi in options:
        if gi not in used_g and pi not in used_p:
            used_g.add(gi)
            used_p.add(pi)
            pairs.append((gi, pi))
    return pairs


def exact(gold: dict[str, Any], pred: dict[str, Any]) -> bool:
    return gold["type"] == pred["type"] and all(
        _equal(gold.get(f), pred.get(f)) for f in _fields(gold)
    )


@dataclass
class Count:
    tp: int = 0
    n_pred: int = 0
    n_gold: int = 0

    def scores(self) -> tuple[float, float, float]:
        p = self.tp / self.n_pred if self.n_pred else (1.0 if not self.n_gold else 0.0)
        r = self.tp / self.n_gold if self.n_gold else (1.0 if not self.n_pred else 0.0)
        f = 2 * p * r / (p + r) if p + r else 0.0
        return p, r, f


@dataclass
class Result:
    sentences: int = 0
    detected: dict[str, Count] = field(
        default_factory=lambda: {t: Count() for t in TYPES}
    )
    exact: dict[str, Count] = field(default_factory=lambda: {t: Count() for t in TYPES})
    fields: dict[str, Count] = field(
        default_factory=lambda: {f: Count() for f in FIELDS}
    )
    no_claim_sentences: int = 0
    false_alarms: list[dict[str, Any]] = field(default_factory=list)
    mismatches: list[dict[str, Any]] = field(default_factory=list)

    def overall(self, table: str = "exact") -> tuple[float, float, float]:
        counts = self.exact if table == "exact" else self.detected
        total = Count(
            sum(c.tp for c in counts.values()),
            sum(c.n_pred for c in counts.values()),
            sum(c.n_gold for c in counts.values()),
        )
        return total.scores()


def predict(sentence: str) -> list[dict[str, Any]]:
    out = []
    for claim in extract(sentence):
        item = claim.model_dump(mode="json")
        item["span"] = sentence[claim.start : claim.end]
        out.append(item)
    return out


def evaluate(path: Path) -> Result:
    result = Result()
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        gold: list[dict[str, Any]] = row["claims"]
        pred = predict(row["sentence"])
        result.sentences += 1
        pairs = pair(gold, pred)
        for kind in TYPES:
            result.detected[kind].n_gold += sum(g["type"] == kind for g in gold)
            result.detected[kind].n_pred += sum(p["type"] == kind for p in pred)
            result.exact[kind].n_gold += sum(g["type"] == kind for g in gold)
            result.exact[kind].n_pred += sum(p["type"] == kind for p in pred)
        for name in FIELDS:
            result.fields[name].n_gold += sum(name in _fields(g) for g in gold)
            result.fields[name].n_pred += sum(name in _fields(p) for p in pred)
        for gi, pi in pairs:
            g, p = gold[gi], pred[pi]
            result.detected[g["type"]].tp += 1
            result.exact[g["type"]].tp += exact(g, p)
            for name in FIELDS:
                if name in _fields(g) and _equal(g.get(name), p.get(name)):
                    result.fields[name].tp += 1
        if not gold:
            result.no_claim_sentences += 1
            if pred:
                result.false_alarms.append(
                    {"id": row["id"], "sentence": row["sentence"], "got": pred}
                )
        all_exact = len(pairs) == len(gold) == len(pred) and all(
            exact(gold[gi], pred[pi]) for gi, pi in pairs
        )
        if not all_exact:
            result.mismatches.append(
                {
                    "id": row["id"],
                    "sentence": row["sentence"],
                    "expected": gold,
                    "got": pred,
                }
            )
    return result


def _describe(claim: dict[str, Any]) -> str:
    kind = claim["type"]
    if kind == "location":
        what = f"location side={claim['side']} region={claim['region']}"
    elif kind in VALUE:
        what = f"{kind} {claim[VALUE[kind]]}"
    else:
        what = kind
    flags = f"{claim['polarity']}, {claim['certainty']}"
    span = f'  "{claim["span"]}"' if "span" in claim else ""
    return f"{what} ({flags}){span}"


def _row(name: str, count: Count) -> str:
    p, r, f = count.scores()
    counts = f"(tp {count.tp}, pred {count.n_pred}, gold {count.n_gold})"
    return f"  {name:<18} P {p:6.1%}  R {r:6.1%}  F1 {f:6.1%}   {counts}"


def report(result: Result, path: Path) -> str:
    lines = [
        f"{path.name}: {result.sentences} sentences",
        "",
        "Per claim type, detected:",
    ]
    lines += [_row(t, result.detected[t]) for t in TYPES]
    lines += ["", "Per claim type, exact (every field right):"]
    lines += [_row(t, result.exact[t]) for t in TYPES]
    p, r, f = result.overall()
    lines.append(f"  {'all types':<18} P {p:6.1%}  R {r:6.1%}  F1 {f:6.1%}")
    lines += ["", "Per field:"]
    lines += [_row(n, result.fields[n]) for n in FIELDS]
    lines += [
        "",
        (
            f"No-claim sentences: {result.no_claim_sentences}; "
            f"with a claim found anyway (false alarms): {len(result.false_alarms)}"
        ),
    ]
    for alarm in result.false_alarms:
        lines.append(f"  {alarm['id']}: {alarm['sentence']}")
        lines += [f"      got: {_describe(c)}" for c in alarm["got"]]
    lines += ["", f"Mismatches: {len(result.mismatches)}"]
    for item in result.mismatches:
        lines.append(f"  {item['id']}: {item['sentence']}")
        lines += [f"      expected: {_describe(c)}" for c in item["expected"]] or [
            "      expected: none"
        ]
        lines += [f"      got:      {_describe(c)}" for c in item["got"]] or [
            "      got:      none"
        ]
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument(
        "labelled", type=Path, help="a .jsonl file in the format of README.md"
    )
    args = parser.parse_args()
    print(report(evaluate(args.labelled), args.labelled))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
