"""The MCP door (task 3): the tool schemas, identity from the session, and
the auth wall over HTTP."""

from __future__ import annotations

import json

import anyio
import pytest
from fastapi.testclient import TestClient
from mcp.client.client import Client

from cadesk.doors.mcp_server import build_mcp_server
from cadesk.doors.rest import create_app


def _run(app, principal, fn):
    server = build_mcp_server(app.c, resolve_principal=lambda: principal, with_auth=False)

    async def go():
        async with Client(server) as client:
            return await fn(client)

    return anyio.run(go)


def _data(result):
    assert not result.is_error, result.content[0].text
    return json.loads(result.content[0].text)


def test_tools_and_schemas(app):
    p, _ = app.open_call()
    tools = _run(app, p, lambda c: c.list_tools())
    by_name = {t.name: t for t in tools.tools}
    assert set(by_name) == {"get_pending", "propose_promise", "commit_promise", "send_upload_link",
                            "list_callback_slots", "book_callback", "escalate"}
    # The model can pass a ticket id and nothing else: no evidence, no client id, no call id.
    assert set(by_name["commit_promise"].input_schema["properties"]) == {"confirmation_id"}
    for t in by_name.values():
        assert not {"client_id", "firm_id", "call_id", "evidence"} & set(t.input_schema.get("properties", {}))


def test_full_promise_over_mcp_with_gateway_evidence(app):
    p, _ = app.open_call()

    async def flow(client):
        pending = _data(await client.call_tool("get_pending", {}))
        assert {i["requirement_id"] for i in pending["items"]} == {"req_anita_f16", "req_anita_gst"}
        ticket = _data(await client.call_tool("propose_promise", {"requirement_id": "req_anita_f16",
                                                                   "promised_date": "2026-11-19"}))
        # The gateway (not the model) records what was said.
        from cadesk.actions.calls import gateway_principal
        from cadesk.domain.models import Speaker, TurnLabel

        gp = gateway_principal(p.firm_id, p.call_id)
        app.c.calls.record_turn(gp, Speaker.AGENT, ticket["readback_text"], None)
        app.c.calls.record_turn(gp, Speaker.CLIENT, "haan", TurnLabel.YES)
        return _data(await client.call_tool("commit_promise", {"confirmation_id": ticket["confirmation_id"]}))

    result = _run(app, p, flow)
    # The evidence came from the gateway's transcript (Gateway.evidence_for) inside the door.
    assert result["promised_date"] == "2026-11-19"


def test_commit_over_mcp_without_a_readback_is_refused(app):
    p, _ = app.open_call()

    async def flow(client):
        ticket = _data(await client.call_tool("propose_promise", {"requirement_id": "req_anita_f16",
                                                                   "promised_date": "2026-11-19"}))
        return await client.call_tool("commit_promise", {"confirmation_id": ticket["confirmation_id"]})

    result = _run(app, p, flow)
    assert result.is_error and "CONFIRMATION_REJECTED" in result.content[0].text


def test_another_clients_document_is_not_found_over_mcp(app):
    p, _ = app.open_call()
    result = _run(app, p, lambda c: c.call_tool("send_upload_link", {"requirement_id": "req_ravi_f16"}))
    assert result.is_error and "NOT_FOUND" in result.content[0].text


@pytest.mark.parametrize("auth", [None, "Bearer nonsense", "staff"])
def test_http_mcp_needs_a_client_session_token(app, auth):
    rest = create_app(app.c, run_scheduler=False)
    headers = {"accept": "application/json, text/event-stream", "content-type": "application/json"}
    if auth == "staff":
        headers["authorization"] = "Bearer " + app.c.signer.staff_token(app.firm, "usr_meera", "STAFF")
    elif auth:
        headers["authorization"] = auth
    with TestClient(rest) as http:
        r = http.post("/mcp/", headers=headers, json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}})
    assert r.status_code == 401


def test_http_mcp_with_a_client_session_token(app):
    p, _ = app.open_call()
    token = app.c.signer.client_session_token(p.firm_id, p.subject_id, p.call_id)
    rest = create_app(app.c, run_scheduler=False)
    with TestClient(rest) as http:
        r = http.post("/mcp/", headers={"authorization": f"Bearer {token}", "accept": "application/json, text/event-stream",
                                        "content-type": "application/json", "mcp-protocol-version": "2025-06-18"},
                      json={"jsonrpc": "2.0", "id": 1, "method": "initialize",
                            "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                                       "clientInfo": {"name": "t", "version": "1"}}})
    assert r.status_code == 200, r.text
