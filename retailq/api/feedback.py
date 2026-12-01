from typing import Annotated, Literal

from fastapi import APIRouter, Path, Request
from pydantic import BaseModel, ConfigDict, Field

from retailq.errors import ServiceError


router = APIRouter()
MessageId = Annotated[int, Path(gt=0, le=18446744073709551615)]


class Downvote(BaseModel):
    model_config = ConfigDict(extra='forbid')
    user_id: Annotated[str, Field(min_length=1, max_length=64)]
    value: Literal['down']


@router.post('/api/conversations/{conversation_id}/messages/{message_id}/feedback')
def downvote(request: Request, conversation_id: MessageId, message_id: MessageId, body: Downvote):
    repository = getattr(request.app.state, 'feedback_repository', None)
    if repository is None:
        raise ServiceError('feedback_unavailable', 503, '客服反馈未启用，请检查第 9 章服务配置。')
    return {'pool_id': str(repository.downvote(conversation_id, message_id, body.user_id))}
