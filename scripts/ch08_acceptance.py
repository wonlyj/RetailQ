"""Collect chapter-eight HTTP, MySQL, and process evidence on the 3308 acceptance database."""
import argparse
import asyncio
from contextlib import ExitStack
from dataclasses import replace
from hashlib import sha256
import json
import os
from pathlib import Path
import time
from urllib.parse import urlsplit
from uuid import uuid4

from fastapi import Request
from fastapi.responses import JSONResponse, StreamingResponse
import httpx
from langchain_core.tools import tool
from sqlalchemy import select

from retailq.app import create_app
from retailq.config import Settings
from retailq.db import Database
from retailq.models import Ticket
from retailq.tools.catalog import ToolCatalog
from retailq.tools.contracts import ToolDefinition, ToolKey, ToolPolicy
from retailq.tools.models import ToolAuditLog
from retailq.workflow.ticket_receipts import ChatTicketReceipts
from scripts.ch08_proof import CASES, read_events, verify_run
from scripts.demo_tool_registration import register_hours
from scripts.migrate_tools import migrate_tools
from scripts.migrate_workflow import validate_scope
from scripts.smoke_mcp import smoke
from tests.support.mcp_process import mcp_process
from tests.support.servers import run_server
from tests.support.ticket_upstream import TicketUpstream


QUESTIONS = {
    'A1': '门店几点开门？请查询门店营业时间。',
    'A2-logistics': '订单1001的物流轨迹在哪里？',
    'A2-warranty': '商品P001现在还在保修期内吗？',
    'A2-return': '订单1002已提交退货，现在处理到哪了？',
    'A3': '帮我查物流客服的营业时间。',
    'A6-read': '请查询本章超时演示结果。',
}


class AcceptanceUpstream(TicketUpstream):
    async def complete(self, request: Request):
        body = await request.json()
        messages = body['messages']
        if not messages[0]['content'].startswith('[workflow_agent]'):
            return await super().complete(request)
        index = next(i for i in range(len(messages)-1,-1,-1)
                     if (messages[i].get('content') or '').startswith('[context_data]'))
        data = json.loads(messages[index]['content'].split('\n',1)[1])
        question = messages[data['current_question_index']]['content']
        case = next((key for key,value in QUESTIONS.items() if value == question), None)
        if not case:
            return await super().complete(request)
        receipts = [json.loads(m['content']) for m in messages[index+1:] if m['role']=='tool']
        if body.get('stream'):
            if not receipts:
                text = '本轮没有可用的查询结果。'
            elif receipts[-1].get('ok'):
                text = '查询到以下演示结果：'+json.dumps(receipts[-1]['data'],ensure_ascii=False)
            else:
                text = receipts[-1]['error']['message']

            async def frames():
                for delta, reason in (({'content':text},None),({},'stop')):
                    value={'id':'demo','object':'chat.completion.chunk','model':'test','choices':[
                        {'index':0,'delta':delta,'finish_reason':reason}]}
                    yield 'data: '+json.dumps(value)+'\n\n'
                yield 'data: [DONE]\n\n'

            return StreamingResponse(frames(),media_type='text/event-stream')
        name = CASES[case][0]
        offered = {t['function']['name'] for t in body.get('tools', [])}
        calls = []
        if name in offered and not receipts:
            arguments = {'order_id':'1001'} if case=='A2-logistics' else {'order_id':'1002'} if case=='A2-return' else {'product_id':'P001'} if case=='A2-warranty' else {}
            calls.append({'id':'demo_'+data['runtime']['turn_id'][:20],'type':'function','function':{
                'name':name,'arguments':json.dumps(arguments)}})
        return JSONResponse({'id':'demo','object':'chat.completion','model':'test','choices':[{'index':0,
            'message':{'role':'assistant','content':'' if calls else '{"actions":[]}','tool_calls':calls},
            'finish_reason':'tool_calls' if calls else 'stop'}],
            'usage':{'prompt_tokens':50,'completion_tokens':15,'total_tokens':65}})


def save(root, filename, value):
    (root / filename).write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')


def save_sql(database, root, case, cid, files):
    with database.sessions() as session:
        audits = session.scalars(select(ToolAuditLog).where(ToolAuditLog.conversation_id==cid)).all()
        tickets = session.scalars(select(Ticket).where(Ticket.conversation_id==cid)).all()
        columns = ('conversation_id','tool_call_id','tool_name','tool_source','mcp_server','status',
                   'retry_count','duration_ms','arguments','result_summary','error_message')
        save(root,case+'.json',{'conversation_id':cid,'event_files':files,
            'audits':[{column:getattr(a,column) for column in columns} for a in audits],
            'tickets':[{'conversation_id':row.conversation_id,'ticket_no':row.ticket_no} for row in tickets]})


def execute(root,mode):
    root = root.resolve()
    root.mkdir(parents=True,exist_ok=False)
    settings = Settings(mysql_host='127.0.0.1',mysql_port=3308,mysql_database='retailq_test',
        context_window_tokens=131072,workflow_checkpoint_path=str(root/'chat.sqlite'),knowledge_enabled=False,
        mcp_config_path=str(root/'mcp.json'),tool_permissions_path=str(root/'permissions.json'))
    validate_scope(settings,'acceptance')
    database = Database(settings)
    read_attempts = []
    write_attempts = []
    case_users = {case:'ch08-'+case.lower()+'-'+uuid4().hex[:16] for case in CASES}
    original_create = ChatTicketReceipts.create

    def slow_write(self, context, call, grant):
        if context.user_id == case_users['A6-write']:
            write_attempts.append(call['id']);time.sleep(.35)
        return original_create(self,context,call,grant)

    def bind_slow_read(repository, context):
        @tool
        async def chapter_timeout_read():
            """查询本章超时演示结果，只读，用于测试暂时性查询超时。"""
            read_attempts.append(context.tool_call_id)
            await asyncio.sleep(.5)
            return {'source':'demo'}
        return chapter_timeout_read

    def post(client, path, body, file):
        response = client.post(path,json=body)
        (root/file).write_text(response.text,encoding='utf-8')
        response.raise_for_status()
        return dict(read_events(root/file))

    def turn(client,case,question):
        file = case+'.sse'
        frames = post(client,'/api/chat/stream',{'user_id':case_users[case],'message':question},file)
        return frames['meta']['conversation_id'],[file]

    def ticket(client,case,message,*,cancel=False,clarify=False):
        user = case_users[case]
        body = {'user_id':user,'message':message}
        if clarify:
            first = post(client,'/api/chat/stream',{'user_id':user,'message':'帮我建个工单'},'A4-clarify.sse')
            body['conversation_id'] = first['meta']['conversation_id']
        files = [case+'-preview.sse',case+'-resume.sse']
        frames = post(client,'/api/chat/stream',body,files[0])
        card = frames['ticket_preview']
        cid, turn_id = card['conversation_id'], card['turn_id']
        decision = {'user_id':user,'request_key':uuid4().hex,'interrupt_id':card['interrupt_id'],
                    **({'cancel':True} if cancel else {'confirm':True})}
        save(root,case+'.resume.json',decision)
        post(client,f'/api/conversations/{cid}/turns/{turn_id}/resume',decision,files[1])
        return cid,files

    try:
        migrate_tools(database,Path('db/init/08-tool-audit.sql'))
        sources=sorted([*Path('retailq').rglob('*.py'),*Path('retailq/prompts').glob('*.txt'),
                        Path(__file__).relative_to(Path.cwd()),Path('scripts/ch08_proof.py'),
                        Path('config/tool-permissions.json'),Path('requirements.lock'),Path('db/init/08-tool-audit.sql')])
        save(root,'manifest.json',{'mode':mode,'source_hashes':{p.as_posix():sha256(p.read_bytes()).hexdigest() for p in sources}})
        with ExitStack() as stack:
            logs = root/'process-logs'
            sales,_ = stack.enter_context(mcp_process('retailq.mcp_servers.after_sales',logs))
            logistics_stack = stack.enter_context(ExitStack())
            logistics,_ = logistics_stack.enter_context(mcp_process('retailq.mcp_servers.logistics',logs))
            before = asyncio.run(smoke(logistics,sales))
            save(root,'mcp-before.json',before)
            save(root,'mcp.json',{'version':1,'servers':{'logistics':{'url':logistics},'after_sales':{'url':sales}}})
            permissions = json.loads(Path('config/tool-permissions.json').read_text(encoding='utf-8'))
            save(root,'permissions.json',permissions)
            if mode=='controlled':
                peer_url = stack.enter_context(run_server(AcceptanceUpstream('zero').app))
                settings = settings.model_copy(update={'openai_base_url':peer_url,'openai_model':'test',
                    'openai_api_key':Settings(_env_file=None,openai_api_key='test').openai_api_key})
            app = create_app(settings)
            app_url = stack.enter_context(run_server(app))
            client = stack.enter_context(httpx.Client(base_url=app_url,timeout=150,trust_env=False))
            system = app.state.tool_system
            app_pid = os.getpid()
            register_hours(system.catalog)
            for case in ('A1','A2-logistics','A2-warranty','A2-return'):
                cid,files = turn(client,case,QUESTIONS[case]);save_sql(database,root,case,cid,files)
            port = urlsplit(logistics).port
            logistics_stack.close()
            logistics,_ = logistics_stack.enter_context(mcp_process('retailq.mcp_servers.logistics',logs,port=port,extra_args=('--demo-extension',)))
            after = asyncio.run(smoke(logistics,sales))
            save(root,'mcp-after.json',after)
            save(root,'processes.json',{'app_before':app_pid,'app_after':os.getpid(),
                'logistics_before':before['query_logistics']['server_pid'],
                'logistics_after':after['query_logistics']['server_pid'],'after_sales':after['query_warranty']['server_pid']})
            permissions['tools'].append({'source':'mcp','server':'logistics','name':'query_delivery_service_hours',
                'access':'read','result_fields':['source','hours']})
            save(root,'permissions.json',permissions)
            cid,files = turn(client,'A3',QUESTIONS['A3']);save_sql(database,root,'A3',cid,files)
            cid,files = ticket(client,'A4','订单1001的杯子收到时已经破损，请售后处理',clarify=True)
            save_sql(database,root,'A4',cid,files)
            cid,files = ticket(client,'A5','订单1002物流延迟，帮我建个投诉工单',cancel=True)
            save_sql(database,root,'A5',cid,files)
            catalog = ToolCatalog()
            for entry in system.catalog.snapshot().definitions:
                if entry.key.name=='create_ticket':
                    entry = replace(entry,policy=replace(entry.policy,timeout_seconds=.12))
                catalog.register(entry)
            catalog.register(ToolDefinition(ToolKey('builtin','chapter_timeout_read'),
                '查询本章超时演示结果。',{'type':'object','properties':{},'additionalProperties':False},
                bind_slow_read,ToolPolicy('read',retry_safe=True,timeout_seconds=.10)))
            system.catalog = catalog
            cid,files = turn(client,'A6-read',QUESTIONS['A6-read']);save_sql(database,root,'A6-read',cid,files)
            ChatTicketReceipts.create = slow_write
            cid,files = ticket(client,'A6-write','订单1001配送延迟，帮我建个投诉工单')
            for _ in range(30):
                save_sql(database,root,'A6-write',cid,files)
                if json.loads((root/'A6-write.json').read_text(encoding='utf-8'))['tickets']:break
                time.sleep(.1)
            save(root,'counters.json',{'read_attempts':len(read_attempts),'write_attempts':len(write_attempts)})
        errors = verify_run(root)
        save(root,'report.json',{'passed':not errors,'errors':errors})
        print(json.dumps({'mode':mode,'errors':errors,'run_dir':str(root)},ensure_ascii=False))
        return int(bool(errors))
    finally:
        ChatTicketReceipts.create = original_create
        database.close()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-dir',type=Path,required=True)
    parser.add_argument('--mode',choices=('controlled','live'),default='controlled')
    args = parser.parse_args(argv)
    return execute(args.run_dir,args.mode)


if __name__=='__main__':
    raise SystemExit(main())
