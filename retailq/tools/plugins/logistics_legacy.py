import asyncio
from datetime import datetime
import random

from langchain_core.tools import tool

from retailq.errors import ServiceError
from retailq.tools.schemas import FAQInput, OrderInput, ProductInput, TicketInput


from retailq.tools.plugins import register_factory


def make_tool(repository, context):
    @tool(args_schema=OrderInput)
    async def query_logistics(order_id: str) -> dict:
        """用订单号查询物流到哪里、配送进展。内部随机生成演示数据，不是真实物流接口。"""
        return {'source':'demo', 'order_id':order_id, 'status':random.choice(['运输中','派送中','已签收']),
                'location':random.choice(['上海转运中心','济南配送站','收件地址']),
                'updated_at':datetime.now().isoformat(timespec='seconds')}
    return query_logistics


def register(catalog):
    register_factory(catalog, make_tool, access='read', retry_safe=True)
