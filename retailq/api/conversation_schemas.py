from typing import Literal
from pydantic import BaseModel
from retailq.api.source_schemas import PublicCitation


class ConversationItem(BaseModel):
    id:str
    preview:str
    has_summary:bool
    status:str
    created_at:str
    updated_at:str


class ConversationList(BaseModel):
    conversations:list[ConversationItem]


class ConversationMessage(BaseModel):
    id:str
    role:Literal['user','assistant']
    content:str
    created_at:str
    turn_id:str|None
    status:str
    citations:list[PublicCitation]
    actions:list[dict]
    tool_call_id:str|None=None


class ConversationHistory(BaseModel):
    conversation_id:str
    messages:list[ConversationMessage]
