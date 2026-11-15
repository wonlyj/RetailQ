import json
from pathlib import Path

from langchain_core.messages import HumanMessage,SystemMessage,convert_to_openai_messages

from retailq.errors import ServiceError
from retailq.workflow.contracts import strict_object


def parse_summary_output(text):
    value=strict_object(text,'summary_output_invalid')
    if set(value)!={'summary'} or not isinstance(value['summary'],str) or len(value['summary'])>200:
        raise ServiceError('summary_output_invalid',502,'摘要必须是至多200字的summary字符串。')
    return value['summary'].strip()


def build_summary_messages(batch):
    prompt=(Path(__file__).resolve().parents[1]/'prompts/conversation_summary.txt').read_text(encoding='utf-8')
    data={'background':[s.content for s in batch.prior_summaries if s.content],
          'batch':convert_to_openai_messages(list(batch.messages))}
    return [SystemMessage(content=prompt),HumanMessage(content=json.dumps(data,ensure_ascii=False,separators=(',',':')))]
