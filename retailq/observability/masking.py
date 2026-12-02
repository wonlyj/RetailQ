"""Apply the same redaction to SDK callbacks and manual observations."""
import json
import re


REDACTED = '[已遮盖]'
_KEYS = {
    'authorization', 'proxyauthorization', 'apikey', 'openaiapikey', 'secretkey', 'password',
    'accesstoken', 'refreshtoken', 'phonenumber', 'phone', 'mobile', 'idnumber', 'idcard',
    'email', 'emailaddress', '电子邮箱', '邮箱',
    'address', 'shippingaddress', 'deliveryaddress', 'receiveraddress', '地址', '收货地址', '收件地址', '手机号', '身份证号',
}
_INLINE = re.compile(
    r'(?i)(["\x27]?(?:authorization|api[_ -]?key|password|secret[_ -]?key|'
    r'(?:(?:shipping|receiver|delivery)[_ -]?)?address|id[_ -]?number|身份证号)["\x27]?\s*[:：=]\s*)'
    r'(?:"(?:\\.|[^"\\])*"|\x27[^\x27]*\x27|[^\n,，;}]+)'
)
_ADDRESS_VALUE = r'(?:"(?:\\.|[^"\\])*"|\x27[^\x27]*\x27|[^\n。；;！？!?}]+)'
_ADDRESS = re.compile(r'((?:(?:快递|收件|收货|配送|详细)?地址)["\x27]?\s*(?:[:：=]|是|在|为)\s*)'
                      + _ADDRESS_VALUE)
_DELIVERY = re.compile(r'((?:邮寄至|寄到|寄往|寄至|送到|送往|配送至)\s*)'
                       r'(?=[^\n。；;！？!?}]*\d+\s*(?:弄|号|栋|室))' + _ADDRESS_VALUE)
_EMAIL = re.compile(r'(?i)(?<![a-z0-9._%+-])[a-z0-9._%+-]+@(?:[a-z0-9-]+\.)+[a-z]{2,63}(?![a-z0-9-])')
_PHONE = re.compile(r'(?<![a-zA-Z0-9])(?:\+?86[- ]?)?1[3-9]\d{9}(?![a-zA-Z0-9])')
_ID = re.compile(r'(?<![a-zA-Z0-9])\d{6}(?:19|20)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])\d{3}[\dXx](?![a-zA-Z0-9])')
_BEARER = re.compile(r'(?i)\bBearer\s+[A-Za-z0-9._~+/-]+=*')
_SECRET = re.compile(r'\b(?:sk-lf-|sk-)[A-Za-z0-9_-]{12,}\b')


def _sensitive_key(key) -> bool:
    labels = [re.sub(r'[^a-z0-9\u4e00-\u9fff]', '', value.lower()) for value in str(key).split('.')]
    return bool(_KEYS.intersection(labels))


def _redact_text(value: str) -> str:
    for pattern in (_INLINE, _ADDRESS, _DELIVERY):
        value = pattern.sub(lambda match: match[1] + REDACTED, value)
    for pattern in (_PHONE, _ID, _EMAIL, _BEARER, _SECRET):
        value = pattern.sub(REDACTED, value)
    return value


def mask_trace(*, data):
    if isinstance(data, dict):
        return {key: REDACTED if _sensitive_key(key) else mask_trace(data=value) for key, value in data.items()}
    if isinstance(data, (list, tuple)):
        return [mask_trace(data=value) for value in data]
    if isinstance(data, str):
        if data.lstrip().startswith(('{', '[')):
            try:
                decoded = json.loads(data)
            except (ValueError, RecursionError):
                pass
            else:
                masked = mask_trace(data=decoded)
                return data if decoded == masked else json.dumps(masked, ensure_ascii=False)
        return _redact_text(data)
    return data


def mask_export(*, params):
    from langfuse.types import MaskOtelSpansResult, OtelSpanPatch

    patches = {}
    for identifier, span in params.spans.items():
        updates = {}
        for key, value in span.attributes.items():
            if _sensitive_key(key):
                updates[key] = REDACTED
            elif isinstance(value, str):
                try:
                    decoded = json.loads(value)
                except (TypeError, ValueError):
                    decoded = value
                    masked = _redact_text(decoded)
                    if masked != value:
                        updates[key] = masked
                else:
                    masked = mask_trace(data=decoded)
                    if masked != decoded:
                        updates[key] = json.dumps(masked, ensure_ascii=False)
        if updates:
            patches[identifier] = OtelSpanPatch(set_attributes=updates)
    return MaskOtelSpansResult(span_patches=patches)
