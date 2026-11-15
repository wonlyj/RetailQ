"""Budget under-reservation or alias precedence bugs must change these results."""
import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from retailq.config import Settings
from retailq.errors import ServiceError


def test_demo_budget_derives_history_after_all_reservations():
    from retailq.conversation_context.tokens import calculate_budget
    settings = Settings(_env_file=None, context_window_tokens=18000)
    budget = calculate_budget(settings, static_prefix_tokens=2400)
    assert (budget.history_tokens, budget.layer1_tokens, budget.layer2_tokens) == (5650, 3954, 1695)
    assert budget.steady_turn_tokens == 5350
    assert calculate_budget(settings, static_prefix_tokens=2600).history_tokens == 5550
    assert calculate_budget(settings, static_prefix_tokens=2400, summary_tokens=700).history_tokens == 5450


def test_desired_turn_cap_and_large_window_do_not_force_compression():
    from retailq.conversation_context.tokens import calculate_budget, validate_context_budget
    budget = calculate_budget(Settings(_env_file=None), static_prefix_tokens=2400)
    validate_context_budget(budget)
    assert budget.window_tokens == 131072
    assert budget.history_tokens == 107000
    assert budget.layer1_tokens == 74899


def test_small_window_reports_insufficient_context_without_breaking_settings():
    from retailq.conversation_context.tokens import calculate_budget, validate_context_budget
    budget = calculate_budget(Settings(_env_file=None, context_window_tokens=8192), static_prefix_tokens=2400)
    with pytest.raises(ServiceError) as exc:
        validate_context_budget(budget)
    assert exc.value.code == 'context_budget_insufficient'
    assert '上下文预算不足' in exc.value.public_message


@pytest.mark.parametrize('new,old,field,value', [
    ('MODEL_CONTEXT_WINDOW', 'CONTEXT_WINDOW_TOKENS', 'context_window_tokens', 18000),
    ('MAX_AGENT_STEPS', 'WORKFLOW_MAX_TOOL_STEPS', 'workflow_max_tool_steps', 3),
    ('RERANK_TOP_K', 'KNOWLEDGE_TOP_K', 'knowledge_top_k', 5),
])
def test_new_environment_name_wins_in_same_source(monkeypatch, new, old, field, value):
    monkeypatch.setenv(old, str(value + 1))
    monkeypatch.setenv(new, str(value))
    assert getattr(Settings(_env_file=None), field) == value


@pytest.mark.parametrize('env_name,dotenv_name', [
    ('MODEL_CONTEXT_WINDOW', 'CONTEXT_WINDOW_TOKENS'),
    ('CONTEXT_WINDOW_TOKENS', 'MODEL_CONTEXT_WINDOW'),
])
def test_environment_overrides_dotenv_even_when_aliases_differ(tmp_path, monkeypatch, env_name, dotenv_name):
    path = tmp_path / 'config.env'
    path.write_text(f'{dotenv_name}=18000\n', encoding='utf-8')
    monkeypatch.setenv(env_name, '32000')
    assert Settings(_env_file=path).context_window_tokens == 32000
    assert Settings(_env_file=path, context_window_tokens=64000).context_window_tokens == 64000


def test_estimator_counts_mixed_text_protocol_fields_and_schemas():
    from retailq.conversation_context.tokens import TokenEstimator
    estimator = TokenEstimator(Settings(_env_file=None))
    assert estimator.text('中文ABC123') == 5
    assert estimator.messages([HumanMessage(content='中😀')]) == 14
    assert estimator.messages([]) == 0
    call = AIMessage(content='', tool_calls=[{'id':'c1', 'name':'query_order', 'args':{'order_id':'00123'}}])
    result = ToolMessage(content='成功', tool_call_id='c1', name='query_order')
    cost = estimator.messages([call, result])
    assert cost > estimator.messages([AIMessage(content=''), HumanMessage(content='成功')]) + 20
    assert estimator.messages([call, result], [{'type':'function','function':{'name':'查询','description':'中文'*100}}]) > cost + 300


def test_one_estimator_configuration_controls_trim_and_budget_input_cost():
    from retailq.context import estimate_tokens
    from retailq.conversation_context.tokens import TokenEstimator
    settings = Settings(_env_file=None, context_chinese_token_ratio=2)
    messages = [HumanMessage(content='中文')]
    assert estimate_tokens(messages, settings=settings) == 12
    assert estimate_tokens(messages, settings=settings) == TokenEstimator(settings).messages(messages)


@pytest.mark.anyio
async def test_calibration_without_provider_usage_stays_unverified():
    from retailq.gateway import OpenAIModelGateway
    from scripts.calibrate_context_tokens import calibrate_samples
    from tests.support.servers import run_server
    from tests.support.upstream import ControlledUpstream
    from tests.test_gateway import settings_for
    upstream = ControlledUpstream(text='OK')
    with run_server(upstream.app) as url:
        settings = settings_for(url)
        gateway = OpenAIModelGateway(settings)
        try:
            report = await calibrate_samples(gateway, [{'id':'synthetic', 'text':'虚构订单00123'}], settings)
        finally:
            await gateway.aclose()
    assert report['verified'] is False
    assert report['rows'][0]['provider_input_tokens'] is None
    assert report['rows'][0]['estimated_input_tokens'] > 0
    assert report['budget']['history_tokens'] == 107000
