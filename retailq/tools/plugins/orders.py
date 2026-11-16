import asyncio
from datetime import datetime
import random

from langchain_core.tools import tool

from retailq.errors import ServiceError
from retailq.tools.schemas import FAQInput, OrderInput, ProductInput, TicketInput


from retailq.tools.plugins import register_factory


def make_tool(repository, context):
    @tool(args_schema=OrderInput)
    async def query_order(order_id: str) -> dict:
        """用订单号查询固定演示订单；与聊天选单卡片共用目录，不是公司真实订单接口。"""
        from retailq.workflow.demo_orders import DemoOrderProvider
        return DemoOrderProvider().get_order(context.user_id,order_id)
    return query_order


def register(catalog):
    register_factory(catalog, make_tool, access='read', retry_safe=True)
