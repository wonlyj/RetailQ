from pathlib import Path
from retailq.conversation_context.tokens import TokenEstimator
from retailq.conversation_context.composition import projection_for_state,compose_invocation
from retailq.conversation_context.logging import invocation_scope
from langchain_core.messages import SystemMessage
from retailq.errors import ServiceError
from retailq.workflow.router_contracts import parse_intent
from retailq.workflow.query_processing import run_stage

ROUTES={'物流':'business','订单':'business','售后':'core','商品咨询':'knowledge',
        '退款退货':'core','投诉':'complaint','闲聊':'smalltalk','其他':'other','工具办理':'business'}
COMPLAINT_REPLY='很抱歉给您带来不好的体验，您可以选择转人工客服，或创建工单记录问题。'
SMALLTALK_REPLY='您好，我是 RetailQ 购物助手，可以帮您咨询商品、订单、物流及售后问题。'
LOW_CONFIDENCE_REPLY='知识库没有足够可靠的依据，暂时无法回答这个问题。您可以补充说明或查看官方规则。'


def resolve_reference(question):
    # Historical import compatibility only; the live resolve node uses QuerySteps.
    return question


def route_intent(intent):
    if intent not in ROUTES: raise ServiceError('intent_output_invalid',502,'无法分流未知意图。')
    return ROUTES[intent]


class IntentClassifier:
    def __init__(self,gateway,settings,*,observer=None,deadline=None):
        self.gateway,self.settings,self.observer,self.deadline=gateway,settings,observer,deadline
        self.prompt=(Path(__file__).resolve().parents[1]/'prompts/workflow_intent.txt').read_text(encoding='utf-8')

    async def classify(self,state):
        estimator=TokenEstimator(self.settings)
        projection=projection_for_state(state,self.settings,estimator)
        invocation=compose_invocation(projection,stage='intent',static_prompt=self.prompt,raw_question=state['raw_question'],
            resolved_question=state.get('resolved_question',state['raw_question']),evidence={},dynamic_data={'stage':'intent',
                'available_tools':state.get('tool_capabilities',[]),'ticket_request':state.get('ticket_request')},
            current_messages=projection.current_messages,tool_schemas=(),estimator=estimator)
        with invocation_scope(invocation,conversation_id=state.get('conversation_id'),turn_id=state.get('turn_id'),event='history_ctx',user_id=state.get('user_id')):
            value,patch=await run_stage(self.gateway,self.settings,state,'intent',list(invocation.messages),256,observer=self.observer,deadline=self.deadline)
        request=state.get('ticket_request')
        intent=('退款退货' if request.get('ticket_type')=='退款' else '工具办理') if request else value.intent
        return {**patch,'intent':intent,'confidence':value.confidence,'route':route_intent(intent)}
