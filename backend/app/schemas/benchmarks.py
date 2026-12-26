"""The results file of the Research page (docs/benchmarks/*.json) and what GET /evaluations sends
(D128, D159, D220).

The file is checked strictly: unknown fields, unknown metrics, numbers out of range, a count that
does not fit its share or per-class counts that do not add up refuse the whole file, so the page
never shows a figure without its model, test data, number of cases, date and source.
"""

from datetime import date
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

LABEL = (
    "Measured outside the app, on the data named in each row. The figures describe those data, "
    "not any single result in the app."
)

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=600)]
Identifier = Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9-]{0,62}$")]
Count = Annotated[int, Field(ge=0, le=10_000_000)]
MetricName = Literal[
    "balanced_accuracy",
    "accuracy",
    "ece_before",
    "ece",
    "accept_rate",
    "reject_rate",
    "missed_tumor",
    "no_tumor_recall",
    "dice",
    "dice_glioma",
    "dice_meningioma",
    "dice_pituitary",
    "dice_whole_tumor",
    "dice_tumor_core",
    "precision",
    "recall",
    "f1",
    "mistakes_caught",
    "correct_flagged",
    "claims_contradicted",
    "claims_cannot_verify",
    "final_claims_flagged",
    "median_seconds",
]
# Every other metric is a share from 0 to 1.
SECONDS: frozenset[str] = frozenset({"median_seconds"})
SHARE_TOLERANCE = 0.0001  # the share is written with four decimals
Sha256 = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)


class ModelFileEntry(_Strict):
    file: Text
    sha256: Sha256


class Metric(_Strict):
    """A value; for a share of things that were counted, also `count` of `total`."""

    value: Annotated[float, Field(ge=0.0, allow_inf_nan=False)]
    count: Count | None = None
    total: Annotated[int, Field(gt=0, le=10_000_000)] | None = None

    @model_validator(mode="after")
    def _count_fits(self) -> Self:
        if (self.count is None) != (self.total is None):
            raise ValueError("a count needs its total, and the other way round")
        if (
            self.count is not None
            and self.total is not None
            and abs(self.count / self.total - self.value) > SHARE_TOLERANCE
        ):
            raise ValueError(f"{self.count} of {self.total} is not {self.value}")
        return self


class ModelCard(_Strict):
    """What one part of the app does, and with what."""

    id: Identifier
    name: Text  # what it does, e.g. "2D tumor outline"
    model: Text  # the technical name; this page is not a clinical page
    does: Text
    trained_on: Text
    used_for: Text
    temperature: Annotated[float, Field(gt=0.0, le=10.0)] | None = None
    # The files the app loads, in full. Empty for rules (code) and for the language model.
    model_files: list[ModelFileEntry] = Field(default_factory=list, max_length=20)


class BenchmarkResult(_Strict):
    id: Identifier
    card: Identifier  # the ModelCard it belongs to
    test: Text  # what was tested
    data: Text  # on which data, and under which condition
    n_cases: Annotated[int, Field(gt=0, le=10_000_000)]
    unit: Text  # images, scans, sentences, ...
    n_per_class: dict[Text, Count] | None = None
    metrics: dict[MetricName, Metric] = Field(min_length=1)
    evaluated_on: date | None  # null: the run did not record it
    source: Text  # the file the figures were taken from
    # False: measured for comparison, not how the app works.
    in_app: bool = True

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        if self.n_per_class is not None and sum(self.n_per_class.values()) != self.n_cases:
            raise ValueError(f"{self.id}: n_per_class does not add up to n_cases")
        for name, metric in self.metrics.items():
            if name not in SECONDS and metric.value > 1.0:
                raise ValueError(f"{self.id}: {name} is a share, from 0 to 1")
        return self


class BenchmarkFile(_Strict):
    schema_version: Literal[2]
    title: Text
    recorded_on: date
    metric_definitions: dict[MetricName, Text]
    cards: list[ModelCard] = Field(min_length=1, max_length=50)
    results: list[BenchmarkResult] = Field(min_length=1, max_length=200)

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        if self.recorded_on > date.today():
            raise ValueError("recorded_on is in the future")
        cards = {card.id for card in self.cards}
        if len(cards) != len(self.cards):
            raise ValueError("two model cards have the same id")
        if len({result.id for result in self.results}) != len(self.results):
            raise ValueError("two results have the same id")
        for result in self.results:
            if result.evaluated_on is not None and result.evaluated_on > self.recorded_on:
                raise ValueError(f"{result.id}: evaluated after the file was recorded")
            if result.card not in cards:
                raise ValueError(f"{result.id}: there is no model card {result.card}")
            unknown = set(result.metrics) - set(self.metric_definitions)
            if unknown:
                raise ValueError(f"{result.id}: metric without a definition: {sorted(unknown)}")
        without = cards - {result.card for result in self.results}
        if without:
            raise ValueError(f"model cards without a result: {sorted(without)}")
        return self


class EvaluationsOut(BaseModel):
    """`available` false: no file, and every other field is empty."""

    available: bool
    title: str | None
    label: str = LABEL
    recorded_on: date | None
    metric_definitions: dict[MetricName, str]
    cards: list[ModelCard]
    results: list[BenchmarkResult]


def evaluations_out(data: BenchmarkFile | None) -> EvaluationsOut:
    if data is None:
        return EvaluationsOut(
            available=False,
            title=None,
            recorded_on=None,
            metric_definitions={},
            cards=[],
            results=[],
        )
    return EvaluationsOut(
        available=True,
        title=data.title,
        recorded_on=data.recorded_on,
        metric_definitions=data.metric_definitions,
        cards=data.cards,
        results=data.results,
    )
