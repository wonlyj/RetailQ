import asyncio
from datetime import datetime
import random

from langchain_core.tools import tool

from retailq.errors import ServiceError
from retailq.tools.schemas import FAQInput, OrderInput, ProductInput, TicketInput


from retailq.tools.plugins import register_factory


def make_tool(repository, context):
    @tool(args_schema=FAQInput)
    async def query_faq(keyword: str, category: str | None = None, category_prefix: str | None = None, content_type: str | None = None) -> dict:
        """根据用户原话查询退货政策、配送费用、商品FAQ和售后知识，支持相近问法。只依据返回内容回答。"""
        if getattr(repository, 'rag_retrieve', None) is not None:
            if not context.raw_question: raise ServiceError('rag_context_missing', 409, '缺少当前用户问题。')
            if (category and category not in context.raw_question) or (category_prefix and category_prefix not in context.raw_question):
                raise ServiceError('rag_filter_unconfirmed', 422, '品类过滤条件未由用户明确提供。')
            type_words={'faq':('faq','常见问题'), 'policy':('policy','政策'), 'manual':('manual','手册')}
            if content_type and not any(word in context.raw_question.lower() for word in type_words[content_type]):
                content_type = None
            retrieve = getattr(repository, 'retrieve_knowledge', repository.rag_retrieve)
            result = await asyncio.to_thread(retrieve, context.raw_question, category=category,
                                             category_prefix=category_prefix, content_type=content_type)
            context.retrieval_result = result
            items = [{'id':c.id, 'question':c.draft.questions, 'answer':c.draft.answer, 'category':c.draft.category}
                     for c in result.candidates]
        else:
            if getattr(repository, 'rag_required', False):
                raise ServiceError('knowledge_not_configured',503,'知识查询服务不可用。')
            items = await asyncio.to_thread(repository.search_faq, keyword)
        return {'found':bool(items), 'items':items}
    return query_faq


def register(catalog):
    register_factory(catalog, make_tool, access='read', retry_safe=False,agent_visible=False)
