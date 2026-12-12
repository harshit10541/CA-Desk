"""The MCP door (task 3): the voice tools over MCP (Streamable HTTP at /mcp).

The caller authenticates with a client session token (Authorization:
Bearer ...). The Principal comes from that verified token, never from tool
arguments. commit_promise takes only confirmation_id; the evidence is
attached from the gateway's transcript (Gateway.evidence_for), and the
guard re-checks it against the stored turns.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import date, datetime
from typing import Any

import anyio
from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.provider import AccessToken
from mcp.server.auth.settings import AuthSettings
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from cadesk.auth.tokens import CLIENT_SESSION
from cadesk.domain.errors import ActionError, ErrorCode
from cadesk.domain.principal import Principal

PrincipalResolver = Callable[[], Principal]


class ClientTokenVerifier:
    """Accepts only client session tokens (bound to one live call)."""

    def __init__(self, signer) -> None:
        self.signer = signer

    async def verify_token(self, token: str) -> AccessToken | None:
        try:
            claims = self.signer.verify(CLIENT_SESSION, token)
        except ActionError:
            return None
        return AccessToken(token=token, client_id="cadesk-voice", scopes=["client"], subject=claims["c"], claims=claims)


def principal_from_access_token() -> Principal:
    token = get_access_token()
    if token is None or not token.claims:
        raise ActionError(ErrorCode.FORBIDDEN, "Sign in first.")
    c = token.claims
    return Principal.client(c["f"], c["c"], c["k"])


def build_mcp_server(container, resolve_principal: PrincipalResolver | None = None,
                     with_auth: bool = True) -> MCPServer:
    resolve = resolve_principal or principal_from_access_token
    kwargs: dict[str, Any] = {}
    if with_auth:
        base = container.settings.public_base_url
        kwargs = {
            "token_verifier": ClientTokenVerifier(container.signer),
            "auth": AuthSettings(issuer_url=base, resource_server_url=f"{base}/mcp", required_scopes=["client"],
                                 # Our verifier accepts only our own purpose-scoped client session tokens.
                                 validate_token_resource=False),
        }
    server = MCPServer(
        "cadesk",
        instructions="CA Desk voice tools. Every call acts for the client of the authenticated call session.",
        **kwargs,
    )
    gw = container.gateway

    async def call(fn: Callable[[Principal], Any]) -> dict[str, Any]:
        principal = resolve()  # in the request's context, before leaving for a worker thread
        try:
            result = await anyio.to_thread.run_sync(fn, principal)
        except ActionError as err:
            raise ToolError(json.dumps(err.to_dict())) from None
        return result.model_dump(mode="json") if hasattr(result, "model_dump") else result

    @server.tool(description="List the documents this client still has to send, from the firm's tracker.")
    async def get_pending() -> dict:
        return await call(lambda p: container.promises.get_pending(p))

    @server.tool(description="Propose a date for one document. Returns a confirmation_id and the exact read-back "
                             "text, which must be said to the client before they answer.")
    async def propose_promise(requirement_id: str, promised_date: date) -> dict:
        return await call(lambda p: container.promises.propose_promise(p, requirement_id, promised_date))

    @server.tool(description="Record the promise after the client said yes to the read-back. Takes only the "
                             "confirmation_id; the gateway attaches the transcript evidence.")
    async def commit_promise(confirmation_id: str) -> dict:
        return await call(lambda p: container.promises.commit_promise(p, confirmation_id, gw.evidence_for(p)))

    @server.tool(description="Email the client an upload link for one pending document.")
    async def send_upload_link(requirement_id: str) -> dict:
        return await call(lambda p: container.voice.send_upload_link(p, requirement_id))

    @server.tool(description="Free times when a CA can call the client back.")
    async def list_callback_slots() -> dict:
        return await call(lambda p: container.voice.list_callback_slots(p))

    @server.tool(description="Book one slot returned by list_callback_slots (ISO start time).")
    async def book_callback(slot_start: datetime) -> dict:
        return await call(lambda p: container.voice.book_callback(p, slot_start))

    @server.tool(description="Hand over to a human CA. reason: TAX_ADVICE, DISPUTE, WRONG_DATA, UPSET_CLIENT or OTHER.")
    async def escalate(reason: str, summary: str) -> dict:
        return await call(lambda p: container.voice.escalate(p, reason, summary))

    return server
