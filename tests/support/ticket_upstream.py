"""Controlled model peer for real HTTP/checkpoint/SQL ticket-flow tests."""
import json
from fastapi import Request
from fastapi.responses import JSONResponse,StreamingResponse
from tests.support.workflow_upstream import WorkflowUpstream


class TicketUpstream(WorkflowUpstream):
    async def complete(self,request: Request):
        body=await request.json();messages=body['messages'];marker=messages[0].get('content','')
        if not marker.startswith('[workflow_agent]'):return await super().complete(request)
        self.requests.append(body)
        index=next(i for i in range(len(messages)-1,-1,-1) if (messages[i].get('content') or '').startswith('[context_data]'))
        context=json.loads(messages[index]['content'].split('\n',1)[1])
        evidence=context['runtime'].get('ticket_request')
        ticket_calls={c['id'] for m in messages[index+1:] for c in m.get('tool_calls',[])
                      if c['function']['name']=='create_ticket'}
        receipts=[json.loads(m['content']) for m in messages[index+1:]
                  if m['role']=='tool' and m.get('tool_call_id') in ticket_calls]
        if body.get('stream'):
            if receipts and receipts[-1].get('ok'):
                text='已创建工单' if getattr(self,'omit_ticket_number',False) else '已创建工单，工单号：'+receipts[-1]['data']['ticket_no']
            elif receipts:text=receipts[-1]['error']['message']
            else:text='请描述需要处理的具体问题。'
            async def frames():
                for delta,reason in [({'content':text},None),({},'stop')]:
                    yield 'data: '+json.dumps({'id':'ticket','object':'chat.completion.chunk','model':'test',
                        'choices':[{'index':0,'delta':delta,'finish_reason':reason}]})+'\n\n'
                yield 'data: [DONE]\n\n'
            return StreamingResponse(frames(),media_type='text/event-stream')
        calls=[]
        if evidence and evidence.get('description') and not receipts:
            calls=[{'id':'ticket_'+context['runtime']['turn_id'][:12],'type':'function','function':{
                'name':'create_ticket','arguments':json.dumps({'description':evidence['description'],
                    'ticket_type':evidence['ticket_type']},ensure_ascii=False)}}]
        return JSONResponse({'id':'ticket','object':'chat.completion','model':'test','choices':[{'index':0,
            'message':{'role':'assistant','content':'' if calls else '{"actions":[]}','tool_calls':calls},
            'finish_reason':'tool_calls' if calls else 'stop'}],
            'usage':{'prompt_tokens':50,'completion_tokens':15,'total_tokens':65}})
