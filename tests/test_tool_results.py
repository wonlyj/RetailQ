from retailq.tools.contracts import ToolPolicy


def test_result_projection_translates_status_without_leaking_private_fields():
    from retailq.tools.results import format_result
    policy=ToolPolicy('read',result_fields=('status','location'),enum_labels={'status':{'IN_TRANSIT':'运输中'}})
    result=format_result({'status':'IN_TRANSIT','location':'上海','secret':'private'},policy)
    assert result=={'ok':True,'data':{'status':'运输中','location':'上海'}}


def test_mcp_error_envelope_is_not_reported_as_success():
    from retailq.tools.results import format_result
    result=format_result({'isError':True,'content':[{'type':'text','text':'失败'}]},ToolPolicy('read'))
    assert result['ok'] is False


def test_empty_result_is_projected_before_it_reaches_model():
    from retailq.tools.results import format_result
    value={'found':False,'items':[],'diagnostic':'private data'}
    result=format_result(value,ToolPolicy('read',result_fields=('found','items')))
    assert result['error']['code']=='not_found'
    assert result['data']=={'found':False,'items':[]}
