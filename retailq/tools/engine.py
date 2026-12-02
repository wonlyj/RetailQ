"""One invocation pipeline for builtin and MCP calls."""
import asyncio
from dataclasses import asdict, replace
import json
import logging
import time

import httpx
from pydantic import ValidationError

from retailq.tools.audit import ToolAuditRecord,ToolAuditWriter
from retailq.tools.catalog import ToolCatalog,schema_fingerprint
from retailq.tools.contracts import ConfirmationGrant,ToolContext,ToolDefinition,ToolKey,ToolOutcome,ToolPolicy,Preflight
from retailq.tools.permissions import verify_confirmation
from retailq.tools.results import error_payload,format_result
from retailq.tools.validation import validate_arguments

logger=logging.getLogger('retailq.tools')


def transient_failure(exc):
    if isinstance(exc, ExceptionGroup):
        return all(transient_failure(child) for child in exc.exceptions)
    return isinstance(exc, (ConnectionError, TimeoutError, httpx.NetworkError, httpx.TimeoutException))


def timeout_failure(exc):
    if isinstance(exc,ExceptionGroup):
        return all(timeout_failure(child) for child in exc.exceptions)
    return isinstance(exc,(TimeoutError,httpx.TimeoutException))


class ToolEngine:
    def __init__(self,settings,repository=None,context=None,*,snapshot=None,audit=None):
        self.settings,self.repository,self.context=settings,repository,context or ToolContext(0,'')
        self.snapshot=snapshot or ToolCatalog().snapshot()
        self.pending=set()
        self.audit=audit
        if audit is None and getattr(repository,'database',None) is not None:
            self.audit=ToolAuditWriter(repository.database)

    @property
    def tools(self):
        return [d.bind(self.repository,self.context) for d in self.snapshot.definitions if d.policy.access!='deny']

    @property
    def agent_tools(self):
        return [d.bind(self.repository,self.context) for d in self.snapshot.definitions
                if d.policy.access!='deny' and d.policy.agent_visible]

    def register(self,tool,*,retry_safe):
        schema=tool.args_schema if isinstance(tool.args_schema,dict) else tool.args_schema.model_json_schema()
        catalog=ToolCatalog()
        for d in self.snapshot.definitions:catalog.register(d)
        catalog.register(ToolDefinition(ToolKey('builtin',tool.name),tool.description,schema,
            lambda repository,context:tool,ToolPolicy('write' if tool.name=='create_ticket' else 'read',retry_safe)))
        self.snapshot=catalog.snapshot()

    def preflight(self,call):
        definition=next((d for d in self.snapshot.definitions if d.key.name==call.get('name')),None)
        if definition is None:return Preflight(None,None,(),'unknown_tool')
        issues=validate_arguments(definition.input_schema,call.get('args'))
        return Preflight(definition,call.get('args') if not issues else None,issues,
                         'permission_denied' if definition.policy.access=='deny' else None)

    async def _invoke(self,definition,arguments,context):
        tool=definition.bind(self.repository,context)
        try:
            data=await tool.ainvoke(arguments)
            if context.retrieval_result is not None:self.context.retrieval_result=context.retrieval_result
            return ToolOutcome(format_result(data,definition.policy),
                'persisted' if definition.policy.access=='write' else 'unrecorded')
        except Exception:
            if definition.policy.access!='write':raise
            outcome=ToolOutcome(error_payload('tool_execution_failed','工单创建结果未确认，请稍后核查。'))
            try:
                if context.confirmation_grant and context.confirmation_grant.source=='chat':
                    from retailq.workflow.ticket_receipts import ChatTicketReceipts
                    await asyncio.to_thread(ChatTicketReceipts(self.repository.database).record_failure,
                        context,context.tool_call_id,outcome.payload)
                else:
                    await asyncio.to_thread(self.repository.record_tool_failure,context.conversation_id,
                        context.user_id,context.tool_call_id,outcome.payload)
                return ToolOutcome(outcome.payload,'persisted')
            except Exception:return outcome

    async def execute(self,call,*,grant=None,denial_reason=None):
        from retailq.observability.tracing import observe_step
        with observe_step('tool-execution', kind='tool', input=call) as observation:
            return await self._execute(call, grant=grant, denial_reason=denial_reason, observation=observation)

    async def _execute(self, call, *, grant, denial_reason, observation):
        start=time.monotonic();retries=0;status='失败';definition=None;outcome=None
        try:
            preflight=self.preflight(call);definition=preflight.definition
            if denial_reason:
                status='权限拒绝'
                outcome=ToolOutcome(error_payload('permission_denied',denial_reason));return outcome
            if definition is None:
                outcome=ToolOutcome(error_payload('unknown_tool','未注册该工具，未执行操作。'));return outcome
            if preflight.issues:
                status='校验拦下'
                outcome=ToolOutcome(error_payload('invalid_arguments','工具参数不符合要求，未执行操作。',
                                                  details=[asdict(i) for i in preflight.issues]));return outcome
            write=definition.policy.access=='write'
            allowed=not preflight.denial and not denial_reason
            if write:
                allowed=allowed and definition.key.source=='builtin' and definition.key.name=='create_ticket'
                allowed=allowed and isinstance(grant,ConfirmationGrant) and grant.definition_hash==schema_fingerprint(definition)
                allowed=allowed and await verify_confirmation(self.repository,self.context,call,grant)
            if not allowed:
                status='权限拒绝'
                outcome=ToolOutcome(error_payload('permission_denied',denial_reason or '没有本地执行权限或用户尚未确认，未执行操作。'));return outcome
            context=replace(self.context,tool_call_id=call.get('id'),confirmation_grant=grant)
            attempts=1+(self.settings.tool_read_retries if definition.policy.retry_safe and not write else 0)
            for attempt in range(attempts):
                retain=write or definition.key.name=='query_faq'
                task=asyncio.create_task(self._invoke(definition,preflight.arguments,context))
                if retain:self.pending.add(task);task.add_done_callback(self.pending.discard)
                try:
                    timeout=definition.policy.timeout_seconds or (self.settings.knowledge_query_timeout_seconds
                        if definition.key.name=='query_faq' and getattr(self.repository,'rag_retrieve',None)
                        else self.settings.tool_timeout_seconds)
                    outcome=await asyncio.wait_for(asyncio.shield(task) if retain else task,timeout)
                    status='成功' if outcome.payload['ok'] else '失败'
                    return outcome
                except TimeoutError:
                    if not write and attempt+1<attempts:
                        retries+=1;await asyncio.sleep(.05);continue
                    status='超时'
                    outcome=ToolOutcome(error_payload('outcome_unknown' if write else 'tool_timeout',
                        '工单操作等待超时，结果尚未确认，请勿重复提交。' if write else '查询工具超时，请稍后重试。'),
                        'pending' if write else 'unrecorded');return outcome
                except ValidationError:
                    status='校验拦下'
                    outcome=ToolOutcome(error_payload('invalid_arguments','工具参数未通过业务约束，请核实参数。'));return outcome
                except asyncio.CancelledError:raise
                except Exception as exc:
                    transient=transient_failure(exc)
                    if not write and transient and attempt+1<attempts:
                        retries+=1;await asyncio.sleep(.05);continue
                    if timeout_failure(exc):
                        status='超时'
                        outcome=ToolOutcome(error_payload('tool_timeout','查询工具超时，请稍后重试。'))
                    else:
                        outcome=ToolOutcome(error_payload('tool_execution_failed','工具执行未成功，请稍后重试。'))
                    return outcome
        finally:
            observation(output=outcome.payload if outcome else None, metadata={
                'status': status, 'retries': retries, 'durationMs': max(0, int((time.monotonic() - start) * 1000)),
                'tool': str(call.get('name', 'unknown')),
            })
            if self.audit is not None:
                record=ToolAuditRecord(tool_name=str(call.get('name','unknown')),tool_source=definition.key.source if definition else 'builtin',
                    status=status,conversation_id=self.context.conversation_id or None,tool_call_id=call.get('id'),
                    mcp_server=definition.key.server if definition else None,arguments=call.get('args'),
                    result_summary=json.dumps(outcome.payload,ensure_ascii=False,default=str) if outcome else None,
                    error_message=outcome.payload.get('error',{}).get('message') if outcome else '调用已中断，结果请核查。',
                    retry_count=retries,duration_ms=max(0,int((time.monotonic()-start)*1000)))
                try:await self.audit.write(record)
                except Exception as exc:logger.warning('tool audit unavailable: %s',type(exc).__name__)

    async def drain(self):
        if self.pending:await asyncio.gather(*tuple(self.pending),return_exceptions=True)
