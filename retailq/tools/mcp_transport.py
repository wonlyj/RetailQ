"""Explicit direct MCP transport; retries belong to the execution engine."""
import httpx


def direct_mcp_http_client(headers=None,timeout=None,auth=None):
    return httpx.AsyncClient(headers=headers,timeout=timeout or httpx.Timeout(5),auth=auth,
                             trust_env=False,transport=httpx.AsyncHTTPTransport(retries=0))
