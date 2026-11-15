"""Legal promise transitions. The repository enforces these on every save,
mirroring the database trigger planned for task 2."""

from __future__ import annotations

from .models import PromiseState

_ALLOWED: frozenset[tuple[PromiseState | None, PromiseState]] = frozenset(
    {
        (None, PromiseState.PROPOSED),
        (PromiseState.PROPOSED, PromiseState.CONFIRMED),
        (PromiseState.PROPOSED, PromiseState.VOID),
        (PromiseState.CONFIRMED, PromiseState.FULFILLED),
        (PromiseState.CONFIRMED, PromiseState.BROKEN),
    }
)


class IllegalTransition(Exception):
    """A programming error: code tried a move the state machine forbids."""


def check_transition(old: PromiseState | None, new: PromiseState) -> None:
    if old == new:
        return  # field update without a state change
    if (old, new) not in _ALLOWED:
        raise IllegalTransition(f"promise cannot move from {old} to {new}")
