from typing import Annotated, Literal

from fastapi import APIRouter, Path, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, model_validator

from retailq.api.knowledge_access import ConsoleRoute
from retailq.errors import ServiceError
from retailq.flywheel.evaluation import evaluation_timeline


router = APIRouter(prefix='/api/flywheel', route_class=ConsoleRoute)
ReviewId = Annotated[int, Path(gt=0, le=18446744073709551615)]


class GapDecision(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    decision: Literal['approve', 'reject']
    approved_answer: str | None = Field(default=None, min_length=1, max_length=15000)
    category: str | None = Field(default=None, min_length=1, max_length=255)

    @model_validator(mode='after')
    def decision_fields(self):
        if self.decision == 'approve' and not (self.approved_answer and self.category):
            raise ValueError('approval requires answer and category')
        if self.decision == 'reject' and (self.approved_answer is not None or self.category is not None):
            raise ValueError('rejection cannot include approval fields')
        return self


def _repository(request):
    repository = getattr(request.app.state, 'flywheel_reviews', None)
    if repository is None:
        raise ServiceError('flywheel_unavailable', 503, '请启用第 9 章并完成数据库迁移。')
    return repository


def _view(data):
    return JSONResponse(data, headers={'Cache-Control': 'no-store'})


@router.get('/reviews')
def list_reviews(request: Request, status: Literal['pending', 'approved', 'rejected', 'all'] = 'pending',
                 offset: Annotated[int, Query(ge=0)] = 0, limit: Annotated[int, Query(ge=1, le=100)] = 20):
    return _view(_repository(request).list(status, offset, limit))


@router.get('/reviews/{review_id}')
def review_detail(request: Request, review_id: ReviewId):
    return _view(_repository(request).detail(review_id))


@router.post('/reviews/{review_id}/decision')
def review_decision(request: Request, review_id: ReviewId, body: GapDecision):
    repository = _repository(request)
    if body.decision == 'reject':
        repository.reject(review_id)
    else:
        repository.publish(review_id, body.approved_answer, body.category)
    return _view(repository.detail(review_id))


@router.get('/evaluations')
def evaluations(request: Request, limit: Annotated[int, Query(ge=1, le=100)] = 30):
    return _view({'runs': evaluation_timeline(_repository(request).database, limit=limit)})
