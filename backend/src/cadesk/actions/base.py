"""What every action shares: the audited runner and the permission check.

_audited runs the action and its audit event in one transaction, so with the
SQL store an action's writes and its audit row commit or roll back together.
An ActionError keeps the writes the action chose to make before raising (for
example voiding a ticket) and is logged as outcome "error". Any other
exception rolls everything back, then is logged in a transaction of its own
and re-raised.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any, Protocol, TypeVar

from pydantic import BaseModel

from cadesk.domain.clock import Clock
from cadesk.domain.errors import ActionError, ErrorCode
from cadesk.domain.principal import Principal, PrincipalKind
from cadesk.domain.repository import Repository

T = TypeVar("T")


class AuditSink(Protocol):
    def append(self, *, principal: Principal, tool: str, args: dict[str, Any], outcome: str,
               result: dict[str, Any], at: Any) -> Any: ...


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:16]}"


def _dump(result: Any) -> dict[str, Any]:
    if isinstance(result, BaseModel):
        return result.model_dump(mode="json")
    if isinstance(result, dict):
        return result
    if isinstance(result, list):
        return {"items": [_dump(r) for r in result]}
    return {"value": result}


class ActionBase:
    # tool name -> principal kinds allowed to call it
    ALLOWED: dict[str, frozenset[PrincipalKind]] = {}

    def __init__(self, repo: Repository, audit: AuditSink, clock: Clock) -> None:
        self.repo = repo
        self.audit = audit
        self.clock = clock

    def _audited(self, tool: str, principal: Principal, args: dict[str, Any], fn: Callable[[], T],
                 summarize: Callable[[T], dict[str, Any]] | None = None) -> T:
        """summarize: for reads, what to log instead of the full result (e.g. a count)."""
        error: ActionError | None = None
        try:
            with self.repo.transaction():
                try:
                    result = fn()
                except ActionError as err:
                    error = err
                    self.audit.append(principal=principal, tool=tool, args=args, outcome="error",
                                      result=err.to_dict(), at=self.clock.now())
                else:
                    self.audit.append(principal=principal, tool=tool, args=args, outcome="ok",
                                      result=summarize(result) if summarize else _dump(result), at=self.clock.now())
        except Exception as exc:
            with self.repo.transaction():
                self.audit.append(principal=principal, tool=tool, args=args, outcome="error",
                                  result={"code": "INTERNAL", "message": type(exc).__name__}, at=self.clock.now())
            raise
        if error is not None:
            raise error
        return result

    def _authorize(self, tool: str, principal: Principal) -> None:
        if principal.kind not in self.ALLOWED[tool]:
            raise ActionError(ErrorCode.FORBIDDEN, f"{principal.kind.value} may not call {tool}.")
