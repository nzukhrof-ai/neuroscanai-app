"""GET /evaluations: the offline benchmark results for the Benchmarks page (D128).

Not under /benchmarks, which is the page; Caddy sends /evaluations to the API.
"""

from fastapi import APIRouter, HTTPException, status

from app.api.deps import CurrentSessionDep, SettingsDep
from app.schemas.benchmarks import EvaluationsOut, evaluations_out
from app.services.benchmarks import BenchmarkFileError, load_benchmarks

router = APIRouter(prefix="/evaluations", tags=["benchmarks"])

FILE_BROKEN = "The benchmark results could not be read. The file failed its check."


@router.get("", response_model=EvaluationsOut, responses={500: {}})
def get_evaluations(current: CurrentSessionDep, settings: SettingsDep) -> EvaluationsOut:
    """Offline results measured on Kaggle, each with its model, dataset, cases, date and label.
    Every signed-in account may read them; they hold nothing about anyone."""
    del current  # signed in is enough
    try:
        data = load_benchmarks(settings.benchmarks_file)
    except BenchmarkFileError:
        raise HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR, detail=FILE_BROKEN) from None
    return evaluations_out(data)
