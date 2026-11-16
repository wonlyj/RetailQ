import asyncio
from datetime import datetime
import random

from langchain_core.tools import tool

from retailq.errors import ServiceError
from retailq.tools.schemas import FAQInput, OrderInput, ProductInput, TicketInput


from retailq.tools.plugins import register_factory


def make_tool(repository, context):
    @tool(args_schema=ProductInput)
    async def query_product(product_id: str) -> dict:
        """用商品编号查询商品名称、价格和库存。内部随机生成演示数据，不是真实商品接口。"""
        return {'source':'demo', 'product_id':product_id, 'name':random.choice(['日常双肩包','运动鞋','保温杯']),
                'price':round(random.uniform(30,300),2), 'stock':random.randint(0,80)}
    return query_product


def register(catalog):
    register_factory(catalog, make_tool, access='read', retry_safe=True)
