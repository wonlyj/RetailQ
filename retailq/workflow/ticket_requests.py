"""Conservative request evidence extracted only from original user messages."""
from dataclasses import dataclass
import re

REQUEST=re.compile(r'(?:帮我|给我|替我|麻烦|请|我要|我想|需要|希望|想要).{0,8}?(?:建|开|提交|登记).{0,5}?工单|^(?:创建|建个|建一个|开个|开一张)工单')
REVOKE=re.compile(r'(?:别|不要|不必|不用|取消|暂不|先不|不想|不需要).{0,12}(?:工单|建单)|^(?:取消|算了|不建了)[。！!\s]*$')
FACT=re.compile(r'问题|订单|商品|物流|配送|延迟|损坏|破损|坏了|没收到|收到|催|售后|质量|商家|客服|包裹|发错|少.{0,3}件')
IDENTIFIER_ONLY=re.compile(r'(?:订单|商品)(?:号|编号)?\s*[:：]?\s*[A-Za-z0-9_-]+[。！!\s]*')


def describes_problem(text):
    return len(text)>=4 and FACT.search(text) is not None and IDENTIFIER_ONLY.fullmatch(text) is None


@dataclass(frozen=True)
class TicketRequestEvidence:
    request_message_id: int
    description_message_ids: tuple[int,...]
    description: str
    ticket_type: str


def resolve_ticket_request(user_messages: tuple[dict,...]) -> TicketRequestEvidence | None:
    pending=None;facts=[];prior=None;explicit_type=None
    for item in user_messages:
        raw=item['content'];message_id=item['id']
        # Quoted instructions do not express the current user's consent.
        text=re.sub(r'“[^”]*”|「[^」]*」|"[^"]*"','',raw).strip()
        if REVOKE.search(text):pending=None;facts=[];continue
        request=REQUEST.search(text)
        if request:
            pending=message_id;facts=[]
            kind=re.search(r'(投诉|退款|售后|咨询)工单$',request.group())
            explicit_type=kind.group(1) if kind else None
            remainder=(text[:request.start()]+text[request.end():]).strip(' ，,。！!：:；;')
            if describes_problem(remainder):facts=[(message_id,remainder)]
            elif prior:facts=[prior]
        elif pending is not None and describes_problem(text):
            facts.append((message_id,raw.strip()))
        if not request and describes_problem(text):prior=(message_id,raw.strip())
    if pending is None:return None
    description='；'.join(text for _,text in facts)
    ticket_type=explicit_type or ('投诉' if '投诉' in description else '售后' if re.search('破损|损坏|坏了|售后|质量',description) else '咨询')
    return TicketRequestEvidence(pending,tuple(i for i,_ in facts),description,ticket_type)


def request_messages(messages):
    """Discard consumed requests using real tool receipts, never an AI success claim."""
    users=[];calls={}
    for message in messages:
        if message.type=='human' and str(message.id or '').startswith('message:'):
            users.append({'id':int(message.id.split(':',1)[1]),'content':message.content})
        elif message.type=='ai':
            if message.additional_kwargs.get('context_chat_ticket'):users=[]
            for call in message.tool_calls:calls[call['id']]=call['name']
        elif message.type=='tool' and calls.get(message.tool_call_id)=='create_ticket':
            import json
            try:result=json.loads(message.content)
            except (ValueError,TypeError):continue
            if result.get('ok') or result.get('error',{}).get('code')=='permission_denied':users=[]
    return tuple(users)
