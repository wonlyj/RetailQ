"""Independent after-sales MCP mock; no persistence or real warranty system."""
from datetime import date,timedelta
import os
import random
from typing import Annotated
from pydantic import Field
from mcp.server.fastmcp import FastMCP
from retailq.mcp_servers import server_arguments


def create_server(*,host='127.0.0.1',port=8102):
    server=FastMCP('RetailQ After Sales',host=host,port=port,json_response=True,stateless_http=True)

    @server.tool()
    def query_warranty(product_id: Annotated[str,Field(min_length=1,max_length=64)]) -> dict[str, object]:
        """按商品编号查询在保情况及演示保修截止日期。随机模拟，不代表真实保修资格。"""
        covered=random.choice([True,False])
        return {'source':'demo','product_id':product_id,'in_warranty':covered,
            'status':'保修期内' if covered else '已过保修期',
            'warranty_until':(date.today()+timedelta(days=random.randint(1,365)*(1 if covered else -1))).isoformat(),
            'server':'after_sales','server_pid':os.getpid()}

    @server.tool()
    def query_return_progress(order_id: Annotated[str,Field(min_length=1,max_length=64)]) -> dict[str, object]:
        """按订单号查询已申请退货的处理进度。随机演示，不创建退货或执行退款。"""
        return {'source':'demo','order_id':order_id,'status':random.choice(['等待寄回','退货运输中','仓库验收中','处理完成']),
            'updated_at':date.today().isoformat(),'server':'after_sales','server_pid':os.getpid()}

    return server


def main(argv=None):
    args=server_arguments(8102,argv)
    create_server(host=args.host,port=args.port).run(transport='streamable-http')


if __name__=='__main__':main()
