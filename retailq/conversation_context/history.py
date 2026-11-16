"""Recover original history; never use a model projection as durable history."""
import json

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from sqlalchemy import select

from retailq.conversation_context.contracts import ContextTurn
from retailq.models import Message
from retailq.repositories import ChatRepository, database_errors
from retailq.workflow.models import WorkflowAction, WorkflowTurn


def current_turn_messages(state):
    messages = state.get('messages',[])
    expected = f"message:{state.get('user_message_id')}"
    index = next((i for i,m in enumerate(messages) if m.id==expected),None)
    if index is None:
        questions = (state.get('raw_question'),state.get('resolved_question'))
        index = next((i for i in range(len(messages)-1,-1,-1) if messages[i].type=='human' and messages[i].content in questions),len(messages))
    return tuple(messages[index:])


def recover_messages(turns):
    return tuple(message for turn in turns for message in turn.messages)


class HistoryLoader:
    def __init__(self,workflow_repository,chat_repository):
        self.database = workflow_repository.database

    @database_errors
    def load(self,cid,user_id,*,before_message_id=None):
        with self.database.sessions() as session:
            ChatRepository._owned(session,cid,user_id)
            query = select(Message).where(Message.conversation_id==cid).order_by(Message.id)
            if before_message_id is not None:
                query = query.where(Message.id<before_message_id)
            rows = session.scalars(query).all()
            workflows = {t.user_message_id:t for t in session.scalars(select(WorkflowTurn).where(WorkflowTurn.conversation_id==cid)).all()}
            actions = session.scalars(select(WorkflowAction).join(WorkflowTurn).where(WorkflowTurn.conversation_id==cid)).all()
            action_requests = {a.request_message_id for a in actions if a.request_message_id is not None}
            action_calls = {a.tool_call_id for a in actions}
            receipts = {m.tool_call_id:m for m in rows if m.role=='tool' and m.tool_call_id not in action_calls}
            groups = []
            for row in rows:
                if row.id in action_requests or (row.role=='tool' and row.tool_call_id in action_calls):
                    continue
                if row.role=='user':
                    groups.append([row])
                elif groups:
                    groups[-1].append(row)
            turns = []
            for group in groups:
                user = group[0]
                workflow = workflows.get(user.id)
                turn_id = workflow.turn_id if workflow else f'legacy-{user.id}'
                messages = [HumanMessage(content=user.content or '',id=f'message:{user.id}')]
                payload = workflow.payload if workflow else {}
                events = payload.get('action_events',[])
                for event in events:
                    messages.append(AIMessage(content='已核查的用户动作事实：'+json.dumps(event,ensure_ascii=False),
                        id='event:'+event['event_id'],additional_kwargs={'context_action_event':True}))
                requests = payload.get('tool_requests',{})
                new_format = bool(requests) and all(isinstance(value,dict) for value in requests.values())
                if new_format:
                    for call_id in payload.get('tool_order',list(requests)):
                        request = requests[call_id]
                        call = request['call']
                        messages.append(AIMessage(content=request['content'],tool_calls=[call],id=f'turn:{turn_id}:call:{call_id}'))
                        if call_id in payload.get('tool_results',{}):
                            content = payload.get('tool_result_contents',{}).get(call_id)
                            if content is None:
                                content = json.dumps(payload['tool_results'][call_id],ensure_ascii=False)
                            messages.append(ToolMessage(content=content,tool_call_id=call_id,name=call['name'],id=f'turn:{turn_id}:result:{call_id}'))
                for row in group[1:]:
                    if row.role=='assistant' and row.tool_calls:
                        if new_format:
                            continue
                        calls = []
                        for raw in row.tool_calls:
                            try:
                                calls.append({'id':raw['id'],'name':raw['function']['name'],'args':json.loads(raw['function']['arguments'])})
                            except (KeyError,ValueError,TypeError):
                                continue
                        if calls:
                            call_id = calls[0]['id']
                            messages.append(AIMessage(content=row.content or '',tool_calls=calls,id=f'turn:{turn_id}:call:{call_id}'))
                            for call in calls:
                                if call['id'] in receipts:
                                    receipt = receipts[call['id']]
                                    messages.append(ToolMessage(content=receipt.content or '',tool_call_id=call['id'],
                                        name=call['name'],id=f'turn:{turn_id}:result:{call["id"]}'))
                    elif row.role=='assistant' and row.content:
                        messages.append(AIMessage(content=row.content,id=f'message:{row.id}'))
                for call_id,result in payload.get('chat_tool_results',{}).items():
                    if result.get('ok'):
                        messages.append(AIMessage(content='用户确认工单预览后的真实回执：'+json.dumps(result['data'],ensure_ascii=False),
                            id=f'chat-ticket:{turn_id}:{call_id}',additional_kwargs={'context_chat_ticket':True}))
                final_id = workflow.final_message_id if workflow else next((m.id for m in reversed(group) if m.role=='assistant' and m.content and not m.tool_calls),None)
                status = workflow.status if workflow else 'completed' if final_id else 'interrupted'
                turns.append(ContextTurn(turn_id,user.id,final_id,tuple(messages),status,tuple(e['event_id'] for e in events)))
            return tuple(turns)
