"""Model-facing results: bounded useful data, explicit empty and error outcomes."""
import json
from retailq.tools.contracts import ToolPolicy


def error_payload(code, message, **extra):
    return {'ok':False,'error':{'code':code,'message':message,**extra}}


def format_result(value: object, policy: ToolPolicy) -> dict:
    if isinstance(value,dict) and value.get('isError'):
        return error_payload('tool_execution_failed','外部工具报告执行失败，请核查后重试。')
    empty = value is None or value == [] or (isinstance(value,dict) and value.get('found') is False)
    if isinstance(value,dict):
        data={k:v for k,v in value.items() if not policy.result_fields or k in policy.result_fields}
        for key,mapping in (policy.enum_labels or {}).items():
            if key in data and isinstance(data[key],str):data[key]=mapping.get(data[key],data[key])
    else:data=value
    encoded=json.dumps(data,ensure_ascii=False,allow_nan=False,default=str)
    if len(encoded)>12000:
        data={'summary':encoded[:11900],'truncated':True}
    if empty:
        return {**error_payload('not_found','没有查到匹配记录，请核实查询条件。'),'data':data}
    return {'ok':True,'data':data}
