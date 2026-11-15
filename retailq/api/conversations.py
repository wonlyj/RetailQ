from typing import Annotated
from fastapi import APIRouter, Path, Query, Request
from retailq.api.conversation_schemas import ConversationHistory, ConversationList
from retailq.errors import ServiceError

router=APIRouter()
UserId=Annotated[str,Query(min_length=1,max_length=64)]


def queries(request):
    value=getattr(request.app.state,'conversation_queries',None)
    if value is None:raise ServiceError('database_not_configured',503,'数据库未配置。')
    return value


@router.get('/api/conversations',response_model=ConversationList)
def conversations(request:Request,user_id:UserId):
    return {'conversations':queries(request).list_conversations(user_id)}


@router.get('/api/conversations/{conversation_id}/messages',response_model=ConversationHistory)
def messages(request:Request,conversation_id:Annotated[int,Path(gt=0,le=18446744073709551615)],user_id:UserId):
    return {'conversation_id':str(conversation_id),'messages':queries(request).list_messages(conversation_id,user_id)}
