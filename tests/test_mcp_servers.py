import json
import pytest
from langchain_mcp_adapters.client import MultiServerMCPClient
from tests.support.mcp_process import mcp_process
from retailq.tools.mcp_transport import direct_mcp_http_client


@pytest.mark.anyio
async def test_two_real_streamable_http_servers_publish_and_execute_business_tools(tmp_path):
    with mcp_process('retailq.mcp_servers.logistics',tmp_path) as (logistics,pid1),mcp_process('retailq.mcp_servers.after_sales',tmp_path) as (after,pid2):
        assert pid1!=pid2
        client=MultiServerMCPClient({'logistics':{'url':logistics,'transport':'streamable_http','httpx_client_factory':direct_mcp_http_client},
                                     'after_sales':{'url':after,'transport':'streamable_http','httpx_client_factory':direct_mcp_http_client}},handle_tool_errors=False)
        tools={t.name:t for t in await client.get_tools()}
        assert set(tools)=={'query_logistics','query_warranty','query_return_progress'}
        reported_pids={}
        for name,key in [('query_logistics','order_id'),('query_warranty','product_id'),('query_return_progress','order_id')]:
            tool=tools[name]
            assert tool.description and key in tool.args_schema['properties']
            result=await tool.ainvoke({'type':'tool_call','name':name,'id':'probe','args':{key:'001001'}})
            assert result.artifact is not None, repr(result)
            data=result.artifact['structured_content']
            assert data['source']=='demo' and data[key]=='001001'
            reported_pids[name]=data['server_pid']
            if name=='query_logistics':assert data['events'] and data['status'] in ('运输中','派送中','已签收')
        assert reported_pids['query_logistics']!=reported_pids['query_warranty']
        assert reported_pids['query_warranty']==reported_pids['query_return_progress']
