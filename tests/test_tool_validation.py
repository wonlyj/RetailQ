import pytest


@pytest.mark.parametrize('arguments,constraints',[
    ({'count':'2'}, {'type'}), ({'count':7}, {'maximum','required'}),
    ({'count':2,'choice':'bad'}, {'enum'}),
    ({'count':2,'choice':'a','extra':1}, {'additionalProperties'}),
])
def test_json_schema_reports_constraints_without_coercion(arguments,constraints):
    from retailq.tools.validation import validate_arguments
    schema={'type':'object','properties':{'count':{'type':'integer','maximum':5},
        'choice':{'enum':['a','b']}},'required':['count','choice'],'additionalProperties':False}
    issues=validate_arguments(schema,arguments)
    assert constraints <= {i.constraint for i in issues}
    assert all(i.path.startswith('$') and i.message for i in issues)


def test_local_refs_combinations_and_draft7_supported():
    from retailq.tools.validation import validate_arguments,check_schema
    schema={'type':'object','$defs':{'id':{'type':'string','minLength':2}},
            'properties':{'id':{'$ref':'#/$defs/id'}},'required':['id']}
    assert validate_arguments(schema,{'id':'01'}) == ()
    assert validate_arguments(schema,{'id':'1'})[0].path == '$.id'
    assert validate_arguments({'anyOf':[{'type':'integer'},{'type':'null'}]},'x')[0].constraint=='anyOf'
    check_schema({'$schema':'http://json-schema.org/draft-07/schema#','type':'object'})


@pytest.mark.parametrize('schema',[
    {'$schema':'https://example.com/unknown','type':'object'},
    {'properties':{'x':{'$ref':'file:///secret'}}},
    {'properties':{'x':{'$ref':'https://example.com/schema'}}},
])
def test_untrusted_schema_cannot_fetch_external_resource(schema):
    from retailq.tools.validation import check_schema
    with pytest.raises(ValueError):check_schema(schema)
