"""Capture the serialized outbound body at the HTTP boundary, before sending."""
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import replace
from datetime import datetime,timezone
import json
import logging
from pathlib import Path

from langchain_core.messages import convert_to_openai_messages

from retailq.errors import ServiceError

_invocation=ContextVar('retailq_context_invocation',default=None)
logger=logging.getLogger('retailq.context')


class ContextFormatter(logging.Formatter):
    def format(self,record):
        try:value=json.loads(record.getMessage())
        except (ValueError,TypeError):value={'message':record.getMessage()}
        value.setdefault('timestamp',datetime.now(timezone.utc).isoformat())
        return json.dumps(value,ensure_ascii=False,separators=(',',':'))


def configure_context_logging(path=Path('log/app.log')):
    path=Path(path).resolve()
    path.parent.mkdir(parents=True,exist_ok=True)
    parent=logging.getLogger('retailq')
    for handler in list(parent.handlers):
        if getattr(handler,'_retailq_context_handler',False):
            if handler.baseFilename==str(path):return
            parent.removeHandler(handler);handler.close()
    handler=logging.FileHandler(path,encoding='utf-8')
    handler._retailq_context_handler=True
    handler.setFormatter(ContextFormatter())
    parent.addHandler(handler);parent.setLevel(logging.INFO)


def _log(event,invocation,*,conversation_id,turn_id,messages,tools,cost):
    logger.info(json.dumps({**invocation.metadata,'event':event,'conversation_id':conversation_id,'turn_id':turn_id,
        'stage':invocation.stage,'snapshot_id':invocation.snapshot_id,'messages':messages,'tools':tools,
        'window_message_count':len(messages),'input_tokens_estimate':cost},ensure_ascii=False))


def log_history_ctx(invocation,*,conversation_id,turn_id):
    _log('history_ctx',invocation,conversation_id=conversation_id,turn_id=turn_id,
         messages=convert_to_openai_messages(invocation.messages),tools=list(invocation.tool_schemas),cost=invocation.input_tokens_estimate)


def log_model_ctx(invocation,*,conversation_id,turn_id):
    _log('model_ctx',invocation,conversation_id=conversation_id,turn_id=turn_id,
         messages=convert_to_openai_messages(invocation.messages),tools=list(invocation.tool_schemas),cost=invocation.input_tokens_estimate)


@contextmanager
def invocation_scope(invocation,*,conversation_id,turn_id,event,user_id=None):
    if user_id is not None:invocation=replace(invocation,metadata={**invocation.metadata,'user_id':user_id})
    token=_invocation.set((invocation,conversation_id,turn_id,event))
    try:yield
    finally:_invocation.reset(token)


async def capture_context_request(request):
    context=_invocation.get()
    if context is None:return
    invocation,cid,turn_id,event=context
    body=json.loads(request.content)
    messages,tools=body.get('messages',[]),body.get('tools',[])
    from retailq.conversation_context.tokens import TokenEstimator
    # The estimator is attached to the scope metadata only as plain calibration values.
    from retailq.config import Settings
    policy=invocation.metadata.get('estimator',{})
    estimator=TokenEstimator(Settings(_env_file=None,**policy))
    cost=estimator.wire(messages,tools)
    output=body.get('max_tokens',body.get('max_completion_tokens',0)) or 0
    budget=invocation.metadata['budget']
    if cost+output+budget['breakdown']['safety']>budget['window_tokens']:
        raise ServiceError('input_budget_exceeded',422,'实际模型上下文超出窗口预算。')
    _log(event,invocation,conversation_id=cid,turn_id=turn_id,messages=messages,tools=tools,cost=cost)


def log_control_result(response):
    context=_invocation.get()
    invocation,cid,turn_id,_=context if context is not None else (None,None,None,None)
    logger.info(json.dumps({'event':'model_control_result','conversation_id':cid,'turn_id':turn_id,
        'user_id':invocation.metadata.get('user_id') if invocation else None,'content':response.content,'tool_calls':response.tool_calls,
        'finish_reason':response.response_metadata.get('finish_reason'),'usage':response.usage_metadata},ensure_ascii=False))
