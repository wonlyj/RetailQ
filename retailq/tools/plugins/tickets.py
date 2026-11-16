import asyncio
from datetime import datetime
import random

from langchain_core.tools import tool

from retailq.errors import ServiceError
from retailq.tools.schemas import FAQInput, OrderInput, ProductInput, TicketInput


from retailq.tools.plugins import register_factory


def make_tool(repository, context):
    @tool(args_schema=TicketInput)
    async def create_ticket(description: str, ticket_type: str) -> dict:
        """仅在用户前端独立确认后创建待处理工单；不改变会话转人工状态，不执行退款或即时接通人工。"""
        if not context.tool_call_id:
            raise ServiceError('missing_tool_request',409,'缺少工具申请。')
        if context.confirmation_grant and context.confirmation_grant.source=='chat':
            from retailq.workflow.ticket_receipts import ChatTicketReceipts
            return await asyncio.to_thread(ChatTicketReceipts(repository.database).create,context,
                {'id':context.tool_call_id,'name':'create_ticket','args':{'description':description,'ticket_type':ticket_type}},context.confirmation_grant)
        return await asyncio.to_thread(repository.create_ticket, context.conversation_id, context.user_id,
                                       description, ticket_type, context.tool_call_id)
    return create_ticket


def register(catalog):
    register_factory(catalog, make_tool, access='write', retry_safe=False)
