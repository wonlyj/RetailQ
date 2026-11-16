import asyncio
from dataclasses import replace
import json
import logging

from retailq.conversation_context.history import current_turn_messages
from retailq.conversation_context.projection import project_layers,render_summaries
from retailq.conversation_context.tokens import calculate_budget,validate_context_budget
from retailq.errors import ServiceError

logger=logging.getLogger('retailq.context')


class ContextManager:
    def __init__(self,repository,history_loader,estimator,settings):
        self.repository,self.history_loader,self.estimator,self.settings=repository,history_loader,estimator,settings
        self.static_prefix_tokens=0
        self.schedule=None

    def set_summary_scheduler(self,schedule):
        self.schedule=schedule

    async def prepare(self,cid,user_id,*,state,current_user_message_id,static_prefix_tokens=None):
        static_cost=self.static_prefix_tokens if static_prefix_tokens is None else static_prefix_tokens
        snapshot=await asyncio.to_thread(self.repository.load_snapshot,cid,user_id)
        turns=await asyncio.to_thread(self.history_loader.load,cid,user_id)
        originals={m.id:m for m in state.get('messages',[])}
        turns=tuple(replace(t,messages=tuple(originals.get(m.id,m).model_copy() for m in t.messages)) for t in turns)
        snapshot=replace(snapshot,turns=turns)
        current=current_turn_messages({**state,'user_message_id':current_user_message_id})
        if not current:
            current=next(t.messages for t in turns if t.user_message_id==current_user_message_id)
        summary_text=render_summaries(snapshot.summaries)
        summary_tokens=self.estimator.text(summary_text)+8 if summary_text else 0
        budget=calculate_budget(self.settings,static_prefix_tokens=static_cost,summary_tokens=summary_tokens)
        validate_context_budget(budget)
        projection=project_layers(snapshot,budget,current=current,estimator=self.estimator)
        if snapshot.layer1_from_msg_id!=projection.layer1_from_msg_id:
            changed=await asyncio.to_thread(self.repository.advance_layer1,cid,user_id,
                expected_from=snapshot.layer1_from_msg_id,new_from=projection.layer1_from_msg_id)
            if not changed:
                fresh=await asyncio.to_thread(self.repository.load_snapshot,cid,user_id)
                fresh_text=render_summaries(fresh.summaries)
                budget=calculate_budget(self.settings,static_prefix_tokens=static_cost,
                    summary_tokens=self.estimator.text(fresh_text)+8 if fresh_text else 0)
                validate_context_budget(budget)
                projection=project_layers(replace(fresh,turns=turns),budget,current=current,estimator=self.estimator)
                if fresh.layer1_from_msg_id!=projection.layer1_from_msg_id:
                    raise ServiceError('context_boundary_conflict',409,'上下文边界已变化，请重试本轮。')
            elif snapshot.layer1_from_msg_id is not None or (turns and projection.layer1_from_msg_id>turns[0].user_message_id):
                logger.info(json.dumps({'event':'context demote','conversation_id':cid,'user_id':user_id,'from':snapshot.layer1_from_msg_id,
                    'to':projection.layer1_from_msg_id,'message':f'层1 降级 {snapshot.layer1_from_msg_id}→{projection.layer1_from_msg_id}'},ensure_ascii=False))
        if projection.summary_batch is not None and self.schedule is not None:
            self.schedule(projection.summary_batch)
        return projection

    async def after_turn(self,cid,user_id,*,state):
        return await self.prepare(cid,user_id,state=state,current_user_message_id=state['user_message_id'],
                                  static_prefix_tokens=state.get('static_prefix_tokens'))
