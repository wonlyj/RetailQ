import pytest
from retailq.config import Settings


@pytest.mark.anyio
async def test_context_cost_override_is_request_local_and_counts_dynamic_schemas():
    from retailq.conversation_context.contracts import ContextSnapshot
    from retailq.conversation_context.manager import ContextManager
    from retailq.conversation_context.tokens import TokenEstimator
    from tests.test_context_layers import make_turn
    from langchain_core.messages import HumanMessage
    class Repository:
        def load_snapshot(self,cid,user):return ContextSnapshot(cid,user,None,None)
        def advance_layer1(self,*a,**k):return True
    class Loader:
        def load(self,*a):return ()
    settings=Settings(_env_file=None,context_window_tokens=20000)
    manager=ContextManager(Repository(),Loader(),TokenEstimator(settings),settings)
    state={'messages':[HumanMessage('当前问题',id='message:1')]}
    low=await manager.prepare(1,'alice',state=state,current_user_message_id=1,static_prefix_tokens=2600)
    high=await manager.prepare(2,'bob',state=state,current_user_message_id=1,static_prefix_tokens=3600)
    low2=await manager.prepare(1,'alice',state=state,current_user_message_id=1,static_prefix_tokens=2600)
    assert low.budget.history_tokens==7550 and high.budget.history_tokens==6550
    assert low2.budget==low.budget and manager.static_prefix_tokens==0
