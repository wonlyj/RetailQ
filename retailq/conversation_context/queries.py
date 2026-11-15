"""Read models for server history; never invoke a model or advance context."""
from collections import defaultdict
import json

from sqlalchemy import select

from retailq.api.source_schemas import CitationRecord
from retailq.api.sources import public_citation
from retailq.conversation_context.models import ConversationSummary
from retailq.models import Conversation, Message
from retailq.repositories import ChatRepository, database_errors
from retailq.workflow.models import WorkflowAction, WorkflowTurn
from retailq.workflow.repository import action_view, digest


class ConversationQueries:
    def __init__(self,database):self.database=database

    @database_errors
    def list_conversations(self,user_id):
        first=(select(Message.content).where(Message.conversation_id==Conversation.id,Message.role=='user')
               .order_by(Message.id).limit(1).scalar_subquery())
        summarized=select(ConversationSummary.id).where(ConversationSummary.conversation_id==Conversation.id).exists()
        with self.database.sessions() as session:
            rows=session.execute(select(Conversation,first,summarized).where(
                Conversation.user_id.collate('utf8mb4_0900_bin')==user_id).order_by(Conversation.created_at.desc(),Conversation.id.desc())).all()
            return tuple({'id':str(c.id),'preview':(text or '')[:20],'has_summary':bool(flag),'status':c.status,
                'created_at':c.created_at.isoformat(),'updated_at':c.updated_at.isoformat()} for c,text,flag in rows)

    @database_errors
    def list_messages(self,cid,user_id):
        with self.database.sessions() as session:
            ChatRepository._owned(session,cid,user_id)
            rows=session.scalars(select(Message).where(Message.conversation_id==cid,
                Message.role.in_(('user','assistant')),Message.content.is_not(None),Message.tool_calls.is_(None)).order_by(Message.id)).all()
            turns=session.scalars(select(WorkflowTurn).where(WorkflowTurn.conversation_id==cid)).all()
            by_message={m:t for t in turns for m in (t.user_message_id,t.final_message_id) if m is not None}
            actions=defaultdict(list)
            for action in session.scalars(select(WorkflowAction).join(WorkflowTurn).where(WorkflowTurn.conversation_id==cid).order_by(WorkflowAction.created_at,WorkflowAction.action_id)):
                actions[action.origin_assistant_message_id].append(action)
            raw_by_id={m.id:m for m in rows}
            legacy={}
            for tool in session.scalars(select(Message).where(Message.conversation_id==cid,Message.role=='tool').order_by(Message.id)):
                try:
                    payload=json.loads(tool.content)
                    final=payload.get('rag_finalization')
                    if not final:continue
                    mid=final['assistant_message_id']
                    if type(mid) is not int or mid not in raw_by_id or raw_by_id[mid].role!='assistant':continue
                    try:
                        entries=payload['rag_evidence']['citations']
                        if not isinstance(entries,list) or len(entries)>10 or not tool.tool_call_id:raise ValueError('legacy binding')
                        items=[CitationRecord.model_validate(c) for c in entries]
                        if [c.number for c in items]!=list(range(1,len(items)+1)):raise ValueError('legacy sequence')
                        value=([public_citation(c).model_dump() for c in items],tool.tool_call_id,False)
                    except (KeyError,TypeError,ValueError):value=([],None,True)
                    legacy[mid]=value if mid not in legacy else ([],None,True)
                except (ValueError,TypeError,KeyError,AttributeError):continue
            result=[]
            for row in rows:
                turn=by_message.get(row.id);status=turn.status if turn else 'complete';citations=[];views=[];tool_call_id=None
                if turn and row.role=='assistant':
                    try:
                        payload=turn.payload;final=payload['final']
                        if digest(final)!=payload['final_hash']:raise ValueError('snapshot hash')
                        evidence=final.get('evidence')
                        if evidence:
                            items=[CitationRecord.model_validate(c) for c in evidence['citations']]
                            if not 1<=len(items)<=10 or [c.number for c in items]!=list(range(1,len(items)+1)):raise ValueError('citation sequence')
                            citations=[public_citation(c).model_dump() for c in items]
                        views=[action_view(a,payload.get('ticket_bindings',{}).get(a.action_id)) for a in actions[row.id]]
                    except (ValueError,TypeError,KeyError,AttributeError):
                        status='metadata_invalid';citations=[];views=[]
                elif row.role=='assistant' and row.id in legacy:
                    citations,tool_call_id,invalid=legacy[row.id]
                    if invalid:status='metadata_invalid'
                result.append({'id':str(row.id),'role':row.role,'content':row.content,'created_at':row.created_at.isoformat(),
                    'turn_id':turn.turn_id if turn else None,'status':status,'citations':citations,'actions':views,'tool_call_id':tool_call_id})
            return tuple(result)
