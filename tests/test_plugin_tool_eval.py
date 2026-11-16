def test_evaluator_rejects_missing_receipts_and_accepts_correct_behavior():
    from scripts.evaluate_plugin_tools import score_case
    case={'id':'log','expected_tool':'query_logistics','expected_ticket_preview':False}
    assert not score_case(case,{'events':[]})['passed']
    events=[['tool_status',{'name':'query_logistics','status':'completed'}],['done',{}]]
    assert score_case(case,{'events':events})['passed']
