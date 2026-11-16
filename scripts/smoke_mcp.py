"""Call the two standalone MCP mocks over Streamable HTTP."""
import argparse
import asyncio
import json
from langchain_mcp_adapters.client import MultiServerMCPClient
from retailq.tools.mcp_transport import direct_mcp_http_client


async def smoke(logistics_url,after_sales_url):
    client=MultiServerMCPClient({'logistics':{'url':logistics_url,'transport':'streamable_http','httpx_client_factory':direct_mcp_http_client},
        'after_sales':{'url':after_sales_url,'transport':'streamable_http','httpx_client_factory':direct_mcp_http_client}},handle_tool_errors=False)
    tools={tool.name:tool for tool in await client.get_tools()}
    results={}
    for name,key in [('query_logistics','order_id'),('query_warranty','product_id'),('query_return_progress','order_id')]:
        result=await tools[name].ainvoke({'type':'tool_call','name':name,'id':'smoke-'+name,'args':{key:'001001'}})
        results[name]=result.artifact['structured_content']
    return results


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--logistics-url',default='http://127.0.0.1:8101/mcp')
    parser.add_argument('--after-sales-url',default='http://127.0.0.1:8102/mcp')
    args=parser.parse_args(argv)
    print(json.dumps(asyncio.run(smoke(args.logistics_url,args.after_sales_url)),ensure_ascii=False,indent=2))


if __name__=='__main__':main()
