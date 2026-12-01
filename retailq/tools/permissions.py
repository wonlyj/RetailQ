"""Only local policy and durable user confirmations can authorize tool writes."""
import asyncio
from dataclasses import fields
from hashlib import sha256
import json
import logging
from pathlib import Path

from retailq.tools.contracts import ConfirmationGrant, ToolKey, ToolPolicy

logger=logging.getLogger('retailq.tools')


def arguments_hash(arguments):
    return sha256(json.dumps(arguments,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()


class LocalToolPolicy:
    def __init__(self,entries=None):self.entries=entries or {}

    @classmethod
    def from_file(cls,path: Path):
        try:
            data=json.loads(path.read_text(encoding='utf-8'))
            if set(data)!={'version','tools'} or type(data['version']) is not int or data['version']!=1 or not isinstance(data['tools'],list):raise ValueError()
            entries={}
            for row in data['tools']:
                if not isinstance(row,dict):raise ValueError()
                row=dict(row);key=ToolKey(row.pop('source'),row.pop('name'),row.pop('server',None))
                if not isinstance(key.name,str) or not key.name or len(key.name)>128:raise ValueError()
                if key.server is not None and (not isinstance(key.server,str) or not key.server or len(key.server)>64):raise ValueError()
                if key.source not in ('builtin','mcp') or (key.source=='mcp')!=bool(key.server) or key in entries:raise ValueError()
                if set(row)-{f.name for f in fields(ToolPolicy)}:raise ValueError()
                if 'result_fields' in row:
                    if not isinstance(row['result_fields'],list) or not all(isinstance(x,str) and x for x in row['result_fields']):raise ValueError()
                    row['result_fields']=tuple(row['result_fields'])
                labels=row.get('enum_labels')
                if labels is not None and (not isinstance(labels,dict) or any(
                    not name or not isinstance(mapping,dict) or not all(isinstance(label,str) for label in mapping.values())
                    for name,mapping in labels.items())):raise ValueError()
                policy=ToolPolicy(**row)
                if policy.access not in ('read','write','deny') or type(policy.retry_safe) is not bool or type(policy.agent_visible) is not bool:raise ValueError()
                if policy.timeout_seconds is not None and (type(policy.timeout_seconds) not in (float,int) or not 0<policy.timeout_seconds<=120):raise ValueError()
                entries[key]=policy
            return cls(entries)
        except (OSError,ValueError,TypeError,KeyError):
            logger.warning('tool permission file invalid; MCP permissions denied')
            return cls()

    def for_key(self,key: ToolKey) -> ToolPolicy:
        return self.entries.get(key,ToolPolicy('deny'))


def _button_row(repository,context,call):
    from sqlalchemy import select
    from retailq.models import Conversation
    from retailq.workflow.models import WorkflowAction,WorkflowTurn
    with repository.database.sessions() as session:
        owner=session.get(Conversation,context.conversation_id)
        if owner is None or owner.user_id!=context.user_id:return None
        row=session.scalar(select(WorkflowAction).join(WorkflowTurn).where(
            WorkflowTurn.conversation_id==context.conversation_id,WorkflowAction.tool_call_id==call.get('id')))
        if row is None or row.kind!='ticket' or row.status not in ('executing','completed','unknown'):return None
        turn=session.get(WorkflowTurn,row.turn_id)
        if turn.payload.get('action_requests',{}).get(call['id'])!=call['args']:return None
        return row.turn_id


async def button_grant(repository,context,call,definition_hash):
    turn_id=await asyncio.to_thread(_button_row,repository,context,call)
    if turn_id is None:return None
    return ConfirmationGrant('button',context.conversation_id,context.user_id,turn_id,call['id'],
        arguments_hash(call['args']),definition_hash,None)


async def verify_confirmation(repository,context,call,grant: ConfirmationGrant) -> bool:
    if not isinstance(grant,ConfirmationGrant):return False
    if (grant.conversation_id!=context.conversation_id or grant.user_id!=context.user_id
            or grant.tool_call_id!=call.get('id') or grant.arguments_hash!=arguments_hash(call['args'])):return False
    try:
        if grant.source=='button':return await asyncio.to_thread(_button_row,repository,context,call)==grant.turn_id
        if grant.source=='chat':
            from retailq.workflow.ticket_receipts import ChatTicketReceipts
            return await asyncio.to_thread(ChatTicketReceipts(repository.database).verify,context,call,grant)
        return False
    except Exception as exc:
        logger.warning('tool confirmation unavailable: %s',type(exc).__name__)
        return False
