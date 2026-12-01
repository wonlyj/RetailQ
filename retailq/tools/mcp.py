"""Per-turn MCP discovery merges into a locally authorized immutable snapshot."""
import asyncio
from dataclasses import replace
import json
import logging
from pathlib import Path
from urllib.parse import urlsplit

from langchain_core.tools import StructuredTool
from langchain_mcp_adapters.client import MultiServerMCPClient

from retailq.tools.catalog import ToolCatalog,scan_builtin_plugins
from retailq.tools.contracts import ToolDefinition,ToolKey
from retailq.tools.permissions import LocalToolPolicy
from retailq.tools.mcp_transport import direct_mcp_http_client

logger=logging.getLogger('retailq.tools')
ROOT=Path(__file__).resolve().parents[2]


def config_path(value):
    path=Path(value)
    return path if path.is_absolute() else ROOT/path


def mcp_definition(tool,server,policy):
    def bind(repository,context):
        async def invoke(**arguments):
            result=await tool.ainvoke({'type':'tool_call','name':tool.name,
                'id':context.tool_call_id or 'mcp-read','args':arguments})
            if getattr(result,'status',None)=='error':
                return {'isError':True}
            artifact=getattr(result,'artifact',None)
            if artifact and 'structured_content' in artifact:return artifact['structured_content']
            content=getattr(result,'content',result)
            if isinstance(content,list):
                text='\n'.join(item.get('text','') for item in content if isinstance(item,dict) and item.get('type')=='text')
                try:return json.loads(text)
                except (ValueError,TypeError):return {'text':text}
            return content
        return StructuredTool.from_function(coroutine=invoke,name=tool.name,
            description=tool.description,args_schema=tool.args_schema)
    schema=tool.args_schema if isinstance(tool.args_schema,dict) else tool.args_schema.model_json_schema()
    return ToolDefinition(ToolKey('mcp',tool.name,server),tool.description,schema,bind,policy)


class ToolSystem:
    def __init__(self,settings,catalog=None,audit=None):
        self.settings,self.audit=settings,audit
        self.catalog=catalog or ToolCatalog()
        if catalog is None:scan_builtin_plugins(self.catalog)
        raw=json.loads(config_path(settings.mcp_config_path).read_text(encoding='utf-8'))
        if set(raw)!={'version','servers'} or raw['version']!=1 or not isinstance(raw['servers'],dict):
            raise ValueError('invalid MCP connection configuration')
        connections={}
        for name,row in raw['servers'].items():
            url=row['url'];parsed=urlsplit(url)
            if (not name or len(name)>64 or parsed.scheme not in ('http','https') or not parsed.hostname
                    or parsed.username or parsed.password or parsed.query or parsed.fragment):
                raise ValueError('invalid MCP server URL')
            connections[name]={'url':url,'transport':'streamable_http','httpx_client_factory':direct_mcp_http_client,
                'timeout':settings.mcp_discovery_timeout_seconds,'sse_read_timeout':settings.tool_timeout_seconds}
        self.servers=tuple(connections)
        self.client=MultiServerMCPClient(connections,handle_tool_errors=False)

    async def discover(self,context):
        policy=LocalToolPolicy.from_file(config_path(self.settings.tool_permissions_path))
        catalog=ToolCatalog()
        for definition in self.catalog.snapshot().definitions:catalog.register(definition)
        diagnostics=[]
        async def one(server):
            try:
                async with asyncio.timeout(self.settings.mcp_discovery_timeout_seconds):
                    return server,await self.client.get_tools(server_name=server),None
            except Exception as exc:return server,[],type(exc).__name__
        discovered=await asyncio.gather(*(one(server) for server in self.servers))
        candidates={}
        for server,tools,error in discovered:
            if error:diagnostics.append({'server':server,'error':error})
            for tool in tools:candidates.setdefault(tool.name,[]).append((server,tool))
        names={d.key.name for d in catalog.snapshot().definitions}
        for name,entries in candidates.items():
            if name in names:
                diagnostics.append({'tool':name,'error':'name_collision'});continue
            if len(entries)>1:
                diagnostics.append({'tool':name,'error':'name_collision'})
                entries=[(server,tool) for server,tool in entries
                         if policy.for_key(ToolKey('mcp',name,server)).access=='read']
                if len(entries)!=1:continue
            server,tool=entries[0]
            try:catalog.register(mcp_definition(tool,server,policy.for_key(ToolKey('mcp',name,server))))
            except (ValueError,TypeError) as exc:diagnostics.append({'server':server,'tool':name,'error':'invalid_schema'})
        for item in diagnostics:logger.warning('MCP discovery diagnostic: %s',json.dumps(item,ensure_ascii=False))
        return replace(catalog.snapshot(),diagnostics=tuple(diagnostics))

    async def aclose(self):
        if self.audit is not None:await self.audit.drain()
