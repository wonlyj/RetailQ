"""Mandatory retrieval and pre-generation score gate; no answer self-judge."""
import asyncio
from dataclasses import asdict
import json
from pathlib import Path
import re
import time
from functools import partial
from types import SimpleNamespace

from langchain_core.messages import HumanMessage,SystemMessage
from langchain_core.utils.function_calling import convert_to_openai_tool
from retailq.context import estimate_tokens,require_budget
from retailq.errors import ServiceError
from retailq.flywheel.confidence import EvidenceConfidencePolicy, confidence_runtime_identity
from retailq.flywheel.evidence import freeze_retrieved_chunks
from retailq.knowledge.answer import prepare_bundle, rag_answer_prompt
from retailq.knowledge.contracts import ChunkDraft
from retailq.knowledge.retrieval_contracts import EvidenceChunk
from retailq.observability.tracing import observe_step
from retailq.tools.runtime import ToolContext,build_registry
from retailq.workflow.agent import READ_TOOLS,stage_reserve
from retailq.workflow.budget import BudgetExceeded,BudgetLedger
from retailq.workflow.classification import LOW_CONFIDENCE_REPLY


def freeze_result(result):
    ids={c.id for c in result.candidates}
    sources=[]
    for source in result.snapshot.sources:
        if ids.intersection(source.chunk_ids):
            sources.append({'key':source.key,'digest':source.digest,'archive':source.archive,
                'chunk_ids':[i for i in source.chunk_ids if i in ids],
                'line_ranges':[list(row) for row in source.line_ranges if row[0] in ids]})
    return {'strategy':result.strategy,'question':result.understanding.raw_question,
            'rerank_query':getattr(result.understanding,'normalized_query',result.understanding.raw_question),
            'corpus_hash':result.snapshot.corpus_hash,'sources':sources,
            'approved_ids':[i for i in result.snapshot.approved_ids if i in ids],
            'candidates':[{'id':c.id,'rank':c.rank,'score':c.score,'draft':asdict(c.draft)} for c in result.candidates]}


def thaw_result(data):
    return SimpleNamespace(strategy=data['strategy'],understanding=SimpleNamespace(raw_question=data['question'],normalized_query=data.get('rerank_query',data['question'])),
        snapshot=SimpleNamespace(corpus_hash=data['corpus_hash'],sources=tuple(SimpleNamespace(**s) for s in data['sources']),
                                 approved_ids=tuple(data['approved_ids'])),
        candidates=tuple(EvidenceChunk(c['id'],ChunkDraft(**c['draft']),c['rank'],c['score']) for c in data['candidates']))


def validate_answer_references(answer,citations):
    refs=[int(x) for x in re.findall(r'\[(\d+)\]',answer)]
    if not refs or not set(refs)<={c.number for c in citations}:
        raise ServiceError('workflow_citation_invalid',502,'回复引用格式无效，本轮答复未完成。')


class EvidenceSteps:
    def __init__(self,retrieve,policy,settings,*,deadline=None,policy_retrieve=None):
        self.retriever,self.policy,self.settings=retrieve,policy,settings
        self.deadline=deadline
        self.policy_retriever=policy_retrieve
        self.pending=set()
        tools=build_registry(None,ToolContext(0,'schema'),settings).tools
        self.schema_cost=len(json.dumps([convert_to_openai_tool(t) for t in tools if t.name in READ_TOOLS],ensure_ascii=False).encode('utf-8'))

    def _freeze(self, result):
        patch = {'evidence': {'raw': freeze_result(result)}}
        if self.settings.flywheel_enabled:
            patch['retrieved_chunks'] = freeze_retrieved_chunks(result)
            if result.strategy == 'hybrid_rerank':
                patch['evidence']['raw']['confidence_identity'] = confidence_runtime_identity(self.settings, result.snapshot)
        return patch

    async def retrieve(self,state):
        if self.retriever is None: raise ServiceError('knowledge_not_configured',503,'知识查询服务未配置或未就绪。')
        deadline=min(time.monotonic()+self.settings.knowledge_query_timeout_seconds,
                     self.deadline if self.deadline is not None else float('inf'))
        if time.monotonic()>=deadline:raise ServiceError('knowledge_query_timeout',504,'本轮知识查询已超时。')
        prompt=(Path(__file__).resolve().parents[1]/'prompts/query_normalize.txt').read_text(encoding='utf-8')
        question=state.get('resolved_question',state['raw_question'])
        cost=estimate_tokens([SystemMessage(content=prompt),HumanMessage(content=question)])
        require_budget(cost,self.settings.input_budget)
        agent={**state.get('agent',{})}
        ledger=BudgetLedger(self.settings.workflow_max_total_tokens,agent.get('usage'))
        try: reservation=ledger.reserve(cost,256,stage='retrieval_query')
        except BudgetExceeded:
            raise ServiceError('workflow_budget_exceeded',422,'本轮知识查询预算不足。') from None
        retrieve=partial(self.retriever,question,deadline=deadline) if self.deadline is not None else partial(self.retriever,question)
        with observe_step('knowledge-retrieval', kind='retriever', input={'question': question}) as record:
            task=asyncio.create_task(asyncio.to_thread(retrieve))
            self.pending.add(task);task.add_done_callback(self.pending.discard)
            result=await asyncio.wait_for(asyncio.shield(task),max(0,deadline-time.monotonic()))
            patch = self._freeze(result)
            record(output=patch['evidence']['raw'])
        ledger.settle(reservation,None)
        agent['usage']=ledger.snapshot()
        return {'agent':agent, **patch}

    async def retrieve_policy(self,state):
        if self.policy_retriever is None:raise ServiceError('knowledge_not_configured',503,'政策检索未就绪。')
        deadline=min(time.monotonic()+self.settings.knowledge_query_timeout_seconds,self.deadline if self.deadline is not None else float('inf'))
        with observe_step('policy-retrieval', kind='retriever', input={'queries': state['queries']}) as record:
            task=asyncio.create_task(asyncio.to_thread(self.policy_retriever,state['resolved_question'],
                queries=tuple(state['queries']),mode=state['policy_mode'],deadline=deadline))
            self.pending.add(task);task.add_done_callback(self.pending.discard)
            result=await asyncio.wait_for(asyncio.shield(task),max(0,deadline-time.monotonic()))
            patch = self._freeze(result)
            record(output=patch['evidence']['raw'])
        return patch

    async def gate(self,state):
        if self.policy is None and not state.get('policy_mode') and not self.settings.flywheel_enabled:
            raise ServiceError('rag_policy_unavailable',503,'知识置信度配置不可用。')
        raw = state['evidence']['raw']
        result=thaw_result(raw)
        from retailq.knowledge.policy import DynamicConfidencePolicy,freeze_evaluation_policy
        policy_hash=None
        confidence = None
        if state.get('policy_mode'):
            from retailq.knowledge.workflow_policy import freeze_workflow_policy
            frozen,policy_hash=freeze_workflow_policy(self.settings,result.snapshot,state['policy_mode'])
            allowed=frozen.allows(result)
        elif self.settings.flywheel_enabled:
            path = Path(self.settings.flywheel_confidence_path)
            if not path.is_absolute():
                path = Path(__file__).resolve().parents[2] / path
            identity = raw.get('confidence_identity')
            if not identity:
                raise ServiceError('rag_policy_unavailable', 503, '本轮缺少第 9 章校准版本，请重新提问。')
            policy = EvidenceConfidencePolicy.load(path, runtime_identity=identity)
            confidence = asdict(policy.evaluate(result))
            allowed, policy_hash = confidence['allowed'], confidence['policy_hash']
        elif isinstance(self.policy,DynamicConfidencePolicy):
            frozen,policy_hash=freeze_evaluation_policy(self.policy.settings,result.snapshot)
            allowed=frozen.allows(result)
        else:allowed=self.policy.allows(result)
        gate={'allowed':allowed,'reason':'' if allowed else '检索证据为空或低于校准门槛',
              'strategy':result.strategy,'top_score':result.candidates[0].score if result.candidates else None,
              'rerank_query':result.understanding.normalized_query,
              'policy_hash':policy_hash}
        if confidence is not None:
            gate.update(evidence_confidence=confidence['score'], threshold=confidence['threshold'],
                        effective_count=confidence['effective_count'], margin=confidence['margin'])
        if not allowed:
            return {'gate':gate,'evidence':{},'answer':LOW_CONFIDENCE_REPLY,'actions':[],
                    'status':'fallback','finish_reason':'stop'}
        # The existing public/source schema permits at most ten citations.
        bounded=SimpleNamespace(**vars(result));bounded.candidates=result.candidates[:min(10,self.settings.knowledge_top_k)]
        use_structured_answer = self.settings.flywheel_enabled and not state.get('policy_mode')
        bundle=prepare_bundle(bounded,system_prompt=rag_answer_prompt() if use_structured_answer else '',
                              input_budget=self.settings.input_budget)
        citations=[asdict(c) for c in bundle.citations]
        evidence={'citations':citations,'bundle_hash':bundle.bundle_hash,'corpus_hash':result.snapshot.corpus_hash,
                  'strategy':result.strategy,'scores':[c.score for c in result.candidates],
                  'content_types':[c.draft.content_type for c in result.candidates]}
        patch = {'gate': gate, 'evidence': evidence}
        if use_structured_answer:
            patch['knowledge_bundle'] = asdict(bundle)
        return patch

    async def drain(self):
        if self.pending: await asyncio.gather(*list(self.pending),return_exceptions=True)
