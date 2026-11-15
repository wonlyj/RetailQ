from sqlalchemy import select
import pytest

from retailq.config import Settings
from retailq.conversation_context.tokens import TokenEstimator
from retailq.repositories import ChatRepository
from retailq.schemas import ChatRequest
from retailq.workflow.repository import WorkflowRepository
from retailq.models import Message


@pytest.mark.anyio
async def test_manager_changes_only_anchor_and_never_waits_for_summary(test_database):
    from retailq.conversation_context.repository import ContextRepository
    from retailq.conversation_context.history import HistoryLoader,recover_messages
    from retailq.conversation_context.manager import ContextManager
    settings=Settings(_env_file=None,context_window_tokens=18000)
    workflow=WorkflowRepository(test_database)
    first=workflow.start_turn(ChatRequest(user_id='layer-owner',message='订单1001的物流'))
    workflow.finalize(first,{'user_id':'layer-owner','answer':'很长的客服原始答复'*1000,'status':'completed','actions':[]})
    current=workflow.start_turn(ChatRequest(user_id='layer-owner',conversation_id=first.conversation_id,message='继续问'))
    loader=HistoryLoader(workflow,ChatRepository(test_database))
    history=loader.load(first.conversation_id,'layer-owner')
    manager=ContextManager(ContextRepository(test_database),loader,TokenEstimator(settings),settings)
    projection=await manager.prepare(first.conversation_id,'layer-owner',state={'messages':list(recover_messages(history))},current_user_message_id=current.user_message_id)
    assert projection.layer1_from_msg_id == current.user_message_id
    with test_database.sessions() as session:
        assert len(session.scalars(select(Message).where(Message.conversation_id==first.conversation_id)).all())==3
        assert session.get(Message,first.user_message_id+1).content == '很长的客服原始答复'*1000


def test_ended_orphan_does_not_permanently_block_future_layer_boundary(test_database):
    from retailq.conversation_context.repository import ContextRepository
    workflow=WorkflowRepository(test_database)
    first=workflow.start_turn(ChatRequest(user_id='layer-owner',message='进程退出前的原始问题'))
    workflow.mark_terminal(first,'interrupted','synthetic-exit')
    current=workflow.start_turn(ChatRequest(user_id='layer-owner',conversation_id=first.conversation_id,message='后续问题'))
    assert ContextRepository(test_database).advance_layer1(first.conversation_id,'layer-owner',
        expected_from=None,new_from=current.user_message_id)


@pytest.mark.anyio
async def test_cas_reload_recalculates_actual_summary_reservation():
    from retailq.conversation_context.contracts import ContextSnapshot,SummarySegment
    from retailq.conversation_context.manager import ContextManager
    from tests.test_context_layers import make_turn
    from langchain_core.messages import HumanMessage
    turns=tuple(make_turn(n) for n in range(3))
    class Repository:
        reads=0
        def load_snapshot(self,cid,user_id):
            self.reads+=1
            if self.reads==1:return ContextSnapshot(cid,user_id,None,None)
            return ContextSnapshot(cid,user_id,12,21,(
                SummarySegment(1,1,2,'旧'*200,10,10),SummarySegment(2,11,12,'旧'*200,10,10)))
        def advance_layer1(self,*args,**kwargs):return False
    class Loader:
        def load(self,*args):return turns
    settings=Settings(_env_file=None,context_window_tokens=18000)
    manager=ContextManager(Repository(),Loader(),TokenEstimator(settings),settings)
    projection=await manager.prepare(1,'owner',state={'messages':[HumanMessage('当前问题',id='message:31')]},current_user_message_id=31)
    assert projection.budget.history_tokens==5532
    assert projection.layer1_from_msg_id==21
