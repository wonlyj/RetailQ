"""Run the entire receipt collector against a controlled local HTTP upstream."""
import json
from pathlib import Path
from fastapi.responses import JSONResponse
from fastapi import Request
from retailq.app import create_app
from retailq.config import Settings
from scripts.evaluate_context import run
from scripts.context_proof import verify_report
from tests.support.servers import run_server
from tests.support.workflow_upstream import WorkflowUpstream


class Peer(WorkflowUpstream):
    async def complete(self,request:Request):
        body=await request.json()
        if '[context_summary]' in body['messages'][0]['content']:
            return JSONResponse({'id':'summary','object':'chat.completion','model':'controlled',
              'choices':[{'index':0,'message':{'role':'assistant','content':json.dumps({'summary':'最初用户询问订单1001物流和延迟原因，未申请退款或建单，尚待核实。'},ensure_ascii=False)},'finish_reason':'stop'}],
              'usage':{'prompt_tokens':100,'completion_tokens':30,'total_tokens':130}})
        return await super().complete(request)


def main():
    import argparse
    parser=argparse.ArgumentParser();parser.add_argument('--output',required=True);args=parser.parse_args()
    peer=Peer('one');peer.answer_chunks=['订单1001物流仍待核实；以下是演示信息，不能保证真实运输结果。'*9]
    with run_server(peer.app) as upstream:
        settings=Settings(mysql_port=3308,mysql_database='retailq_test',openai_base_url=upstream+'/v1',openai_api_key='synthetic',
            openai_model='controlled',knowledge_enabled=False,context_window_tokens=18000,max_output_tokens=2000,token_safety_margin=300,
            workflow_checkpoint_path='artifacts/ch07-acceptance/controlled.sqlite')
        with run_server(create_app(settings)) as base:
            report=run('demo',base,args.output)
    proof=verify_report(report)
    print(json.dumps(proof));assert proof['status']=='pass',proof

if __name__=='__main__':main()
