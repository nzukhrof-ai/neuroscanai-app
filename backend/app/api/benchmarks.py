"""GET /evaluations: the results and model cards of the Research page (D128, D219, D220).

Not under /research, which is the page; Caddy sends /evaluations to the API.
"""

from fastapi import APIRouter, HTTPException, status

from app.api.deps import CurrentSessionDep, SettingsDep
from app.core import permissions
from app.core.permissions import Action
from app.schemas.benchmarks import EvaluationsOut, evaluations_out
from app.services.benchmarks import BenchmarkFileError, load_benchmarks

router = APIRouter(prefix="/evaluations", tags=["research"])

FILE_BROKEN = "The evaluation results could not be read. The file failed its check."


@router.get("", response_model=EvaluationsOut, responses={403: {}, 500: {}})
def get_evaluations(current: CurrentSessionDep, settings: SettingsDep) -> EvaluationsOut:
    """The models the app runs and their offline results. For researchers and admins only."""
    permissions.require(current.user, Action.VIEW_EVALUATIONS)
    try:
        data = load_benchmarks(settings.benchmarks_file)
    except BenchmarkFileError:
        raise HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR, detail=FILE_BROKEN) from None
    return evaluations_out(data)
