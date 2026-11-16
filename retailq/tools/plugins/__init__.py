"""Trusted builtin plugins register factories, never request-bound instances."""
from retailq.tools.contracts import ToolDefinition, ToolKey, ToolPolicy


def register_factory(catalog, factory, *, access='read', retry_safe=True,agent_visible=True):
    from retailq.tools.runtime import ToolContext
    template = factory(None, ToolContext(0, 'registration'))
    schema = template.args_schema
    catalog.register(ToolDefinition(ToolKey('builtin', template.name), template.description,
        schema if isinstance(schema, dict) else schema.model_json_schema(),
        factory, ToolPolicy(access, retry_safe,agent_visible=agent_visible)))
