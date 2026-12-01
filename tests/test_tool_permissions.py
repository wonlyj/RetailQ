import json
import pytest


def test_policy_uses_local_identity_and_fails_closed_on_invalid_file(tmp_path):
    from retailq.tools.permissions import LocalToolPolicy
    from retailq.tools.contracts import ToolKey
    path=tmp_path/'policy.json'
    path.write_text(json.dumps({'version':1,'tools':[{'source':'mcp','server':'logistics','name':'query_logistics','access':'read','retry_safe':True}]}))
    policy=LocalToolPolicy.from_file(path)
    assert policy.for_key(ToolKey('mcp','query_logistics','logistics')).access=='read'
    assert policy.for_key(ToolKey('mcp','query_logistics','evil')).access=='deny'
    path.write_text('{broken')
    assert LocalToolPolicy.from_file(path).for_key(ToolKey('mcp','query_logistics','logistics')).access=='deny'


@pytest.mark.parametrize('extra',[{'agent_visible':'false'},{'result_fields':'status'},{'enum_labels':{'status':[]}}])
def test_malformed_policy_fields_fail_closed(tmp_path,extra):
    from retailq.tools.permissions import LocalToolPolicy
    from retailq.tools.contracts import ToolKey
    path=tmp_path/'policy.json'
    path.write_text(json.dumps({'version':1,'tools':[{'source':'mcp','server':'logistics',
        'name':'query_logistics','access':'read',**extra}]}))
    assert LocalToolPolicy.from_file(path).for_key(ToolKey('mcp','query_logistics','logistics')).access=='deny'
