"""Independent logistics MCP mock. No database or real carrier integration."""
from datetime import datetime,timedelta
import os
import random
from typing import Annotated
from pydantic import Field
from mcp.server.fastmcp import FastMCP
from retailq.mcp_servers import server_arguments


def create_server(*,host='127.0.0.1',port=8101):
    server=FastMCP('RetailQ Logistics',host=host,port=port,json_response=True,stateless_http=True)

    @server.tool()
    def query_logistics(order_id: Annotated[str,Field(min_length=1,max_length=64)]) -> dict[str, object]:
        """按订单号查询物流位置、配送进度和轨迹。返回随机演示数据，不是实际快递记录。"""
        now=datetime.now();status=random.choice(['运输中','派送中','已签收'])
        locations=['发货仓','上海转运中心',random.choice(['济南配送站','收件地址'])]
        return {'source':'demo','order_id':order_id,'status':status,'location':locations[-1],
            'updated_at':now.isoformat(timespec='seconds'),
            'events':[{'time':(now-timedelta(hours=12-i*4)).isoformat(timespec='seconds'),
                       'location':loc,'description':f'演示轨迹：到达{loc}'} for i,loc in enumerate(locations)],
            'server':'logistics','server_pid':os.getpid()}

    return server


def main(argv=None):
    args=server_arguments(8101,argv)
    create_server(host=args.host,port=args.port).run(transport='streamable-http')


if __name__=='__main__':main()
