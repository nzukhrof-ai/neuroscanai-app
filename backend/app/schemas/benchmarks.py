"""The benchmark results file (docs/benchmarks/*.json) and what GET /evaluations sends (D128).

The file is checked strictly: unknown fields, unknown metrics, numbers out of range, a wrong label
or counts that do not add up refuse the whole file, so the page never shows a figure without its
model, dataset, number of cases, date and label.
"""

from datetime import date
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

# The owner's wording (D119). Every figure on the page carries it; the file must say it too.
OFFLINE_LABEL = "Offline evaluation on Kaggle, not the model running in this app"

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=400)]
Share = Annotated[float, Field(ge=0.0, le=1.0, allow_inf_nan=False)]
MetricName = Literal["balanced_accuracy", "macro_f1", "ece", "accept_rate", "reject_rate"]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)


class BenchmarkResult(_Strict):
    id: Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9-]{0,62}$")]
    task: Text
    model: Text
    # True: the model chosen for the app. False: one it was compared with.
    selected: bool
    dataset: Text
    n_cases: Annotated[int, Field(gt=0, le=10_000_000)]
    n_per_class: dict[Text, Annotated[int, Field(ge=0)]] | None = None
    metrics: dict[MetricName, Share] = Field(min_length=1)
    evaluated_in: Text
    note: Text | None = None

    @model_validator(mode="after")
    def _classes_add_up(self) -> Self:
        if self.n_per_class is not None and sum(self.n_per_class.values()) != self.n_cases:
            raise ValueError(f"{self.id}: n_per_class does not add up to n_cases")
        return self


class BenchmarkFile(_Strict):
    schema_version: Literal[1]
    title: Text
    label: Literal["Offline evaluation on Kaggle, not the model running in this app"]
    recorded_on: date
    # Where the figures were copied from. Kept in the file for whoever checks it, not sent out.
    source: Text
    metric_definitions: dict[MetricName, Text]
    results: list[BenchmarkResult] = Field(min_length=1, max_length=200)
    limitations: list[Text] = Field(min_length=1, max_length=50)

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        if self.recorded_on > date.today():
            raise ValueError("recorded_on is in the future")
        ids = [result.id for result in self.results]
        if len(set(ids)) != len(ids):
            raise ValueError("two results have the same id")
        for result in self.results:
            unknown = set(result.metrics) - set(self.metric_definitions)
            if unknown:
                raise ValueError(f"{result.id}: metric without a definition: {sorted(unknown)}")
        return self


class BenchmarkResultOut(BaseModel):
    id: str
    task: str
    model: str
    selected: bool
    dataset: str
    n_cases: int
    n_per_class: dict[str, int] | None
    metrics: dict[MetricName, float]
    evaluated_in: str
    note: str | None
    # Repeated on every result, so no figure can be shown without them.
    recorded_on: date
    label: str


class EvaluationsOut(BaseModel):
    """`available` false: no file yet, and every other field is empty."""

    available: bool
    title: str | None
    label: str
    recorded_on: date | None
    metric_definitions: dict[MetricName, str]
    results: list[BenchmarkResultOut]
    limitations: list[str]


def evaluations_out(data: BenchmarkFile | None) -> EvaluationsOut:
    if data is None:
        return EvaluationsOut(
            available=False,
            title=None,
            label=OFFLINE_LABEL,
            recorded_on=None,
            metric_definitions={},
            results=[],
            limitations=[],
        )
    return EvaluationsOut(
        available=True,
        title=data.title,
        label=data.label,
        recorded_on=data.recorded_on,
        metric_definitions=data.metric_definitions,
        results=[
            BenchmarkResultOut(
                **result.model_dump(), recorded_on=data.recorded_on, label=data.label
            )
            for result in data.results
        ],
        limitations=data.limitations,
    )
