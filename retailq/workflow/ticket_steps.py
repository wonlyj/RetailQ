"""Pause before any tool side effect, then consume a server-verified resume."""
import time
from langgraph.types import interrupt

from retailq.tools.catalog import schema_fingerprint
from retailq.tools.permissions import arguments_hash
from retailq.workflow.ticket_receipts import ChatTicketReceipts,resume_claim
from retailq.workflow.sql import write_sql


class TicketSteps:
    def __init__(self,registry,repository,turn,*,deadline,emit=None):
        self.registry,self.repository,self.turn=registry,repository,turn
        self.deadline,self.emit=deadline,emit
        self.denial_reason=None

    async def before_execute(self,state,call):
        self.denial_reason=None
        if call['name']!='create_ticket':return None
        preflight=self.registry.preflight(call)
        row=await write_sql(self.repository.get_turn,self.turn.turn_id,state['user_id'])
        saved=row['payload'].get('pending',{})
        is_saved=saved.get('kind')=='ticket_preview' and saved.get('tool_call_id')==call['id']
        if is_saved:
            value={k:v for k,v in saved.items() if k!='interrupt_id'}
        else:
            if preflight.issues or preflight.definition is None:return None
            if preflight.definition.policy.access!='write' or not preflight.definition.policy.agent_visible:
                self.denial_reason='当前工具未获授权，未创建工单。';return None
            request=state.get('ticket_request')
            if not request or not request.get('description'):
                self.denial_reason='客户未明确要求建单或尚未说明具体问题，请先追问，未创建工单。';return None
            if '退款' in (call['args'].get('ticket_type'),request.get('ticket_type')):
                self.denial_reason='退款工单须通过绑定订单和固定原因的专用申请入口，未创建工单。';return None
            if request.get('ticket_type') and call['args'].get('ticket_type')!=request['ticket_type']:
                self.denial_reason='工单类型与确认的请求不符，请重新核对工单类型。';return None
            if call['args'].get('description')!=request['description']:
                self.denial_reason='问题描述与已核查用户原文不符，请使用核查原文重新申请。';return None
            value={'kind':'ticket_preview','conversation_id':state['conversation_id'],'turn_id':state['turn_id'],
                'tool_call_id':call['id'],'arguments':call['args'],'ticket_type':call['args']['ticket_type'],
                'description':call['args']['description'],'arguments_hash':arguments_hash(call['args']),
                'definition_hash':schema_fingerprint(preflight.definition),'message':'请核对工单信息后确认提交。','can_cancel':True,
                'pause_budget':{'remaining_active_seconds':max(0,self.deadline-time.monotonic())}}
        # GraphInterrupt must propagate. On resume this deterministic call returns the selection.
        selection=interrupt(value)
        if not isinstance(selection,dict) or selection.get('interrupt_id')!=saved.get('interrupt_id'):
            self.denial_reason='工单确认已过期或不属于当前预览，未执行。';return None
        if selection.get('cancel') is True:
            self.denial_reason='用户取消本次工单预览，未创建工单。';return None
        if selection.get('confirm') is not True:
            self.denial_reason='尚未确认工单，未创建工单。';return None
        if (preflight.definition is None or preflight.definition.policy.access!='write'
                or preflight.definition.key.source!='builtin'
                or not preflight.definition.policy.agent_visible
                or schema_fingerprint(preflight.definition)!=saved.get('definition_hash')):
            self.denial_reason='工具定义或本地权限已变化，原确认失效，请重新申请。';return None
        claim=resume_claim(row['payload'],selection['interrupt_id'])
        return await write_sql(ChatTicketReceipts(self.repository.database).confirm,self.turn,state['user_id'],
            interrupt_id=selection['interrupt_id'],call=call,definition_hash=saved['definition_hash'],request_key=claim.get('request_key'))
