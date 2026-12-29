# /// script
# requires-python = ">=3.11"
# dependencies = ["mcp>=2.4,<3", "httpx>=0.28,<1", "pytest>=8", "anyio>=4"]
# ///
"""The MCP server on its own, against a pretend API. backend/tests/test_assistant.py tests the real limits.

    uv run mcp_server/test_server.py
"""

from __future__ import annotations

import json
import sys

import httpx
import pytest
from mcp import Client

from server import Clinx, build

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend():
    return "asyncio"


class Api:
    """Answers like Clinx and remembers what it was asked."""

    def __init__(self, role="assistant"):
        self.role, self.seen, self.expired = role, [], False

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.seen.append((request.method, request.url.raw_path.decode(), request.content.decode()))
        path = request.url.path
        if path == "/auth/login":
            self.expired = False
            return httpx.Response(200, json={"access_token": "t", "user": {"role": self.role}})
        if self.expired:
            return httpx.Response(401, json={"detail": "Token expired"})
        if path == "/assistant/codes/set":
            return httpx.Response(200, json={"version": "2.83", "notice": "LOINC notice"})
        if path.endswith("/proposals"):
            return httpx.Response(409, json={"detail": "A person has already decided this code"})
        return httpx.Response(200, json=[])


def server_for(api: Api):
    return build(Clinx(httpx.Client(base_url="http://clinx.test", transport=httpx.MockTransport(api)), "a", "b"))


async def test_there_are_four_tools_and_none_approves():
    async with Client(server_for(Api())) as client:
        tools = (await client.list_tools()).tools
    assert sorted(t.name for t in tools) == ["explain_mappings", "list_review_queue", "propose_mapping", "search_codes"]
    assert [t.name for t in tools if not t.annotations.read_only_hint] == ["propose_mapping"]


async def test_a_persons_login_is_refused():
    api = Api(role="admin")
    async with Client(server_for(api)) as client:
        r = await client.call_tool("list_review_queue", {})
    assert r.is_error and "belongs to a person" in r.content[0].text
    assert [p for _, p, _ in api.seen] == ["/auth/login"]


async def test_search_carries_the_notice():
    async with Client(server_for(Api())) as client:
        r = await client.call_tool("search_codes", {"query": "sodium", "unit": "mmol/L"})
    assert r.structured_content["notice"] == "LOINC notice"


async def test_an_expired_login_is_renewed_once():
    api = Api()
    async with Client(server_for(api)) as client:
        await client.call_tool("list_review_queue", {})
        api.expired = True
        r = await client.call_tool("list_review_queue", {})
    assert not r.is_error and [p for _, p, _ in api.seen].count("/auth/login") == 2


async def test_a_refusal_is_explained():
    async with Client(server_for(Api())) as client:
        r = await client.call_tool("propose_mapping", {"document_id": "d", "row_path": "labs[0]", "code": "1", "reason": "x"})
    assert r.is_error and "already decided" in r.content[0].text


async def test_a_document_id_cannot_reach_another_route():
    api = Api()
    async with Client(server_for(api)) as client:
        await client.call_tool("explain_mappings", {"document_id": "../../documents/x?y="})
    assert api.seen[-1][1] == "/assistant/documents/..%2F..%2Fdocuments%2Fx%3Fy%3D/codes"
    assert json.dumps(api.seen).count("/auth/login") == 1


if __name__ == "__main__":
    sys.exit(pytest.main(["-q", __file__, "-p", "no:cacheprovider"]))
