# CA Desk

An AI voice assistant for Chartered Accountant firms in India. It calls clients in their own language, tells them what documents are pending from the firm's tracker, records promises only after the client confirms a read-back, and escalates anything that needs a human CA.

The design rule: the voice agent, the weekly sweep and the CA web app all act through one **action server**. That server enforces the confirmation rule in code and logs every action for audit.

## Layout

```
backend/                Python action server
  src/cadesk/
    domain/             models, principals, state machine, the confirmation guard, repository
    actions/            get_pending, propose_promise, commit_promise (what the MCP and REST doors call)
    audit/              append-only, hash-chained audit log
  tests/                guard suite and unit tests
docs/
  implementation-plan.md
```

## Run the tests

Needs Python 3.12+ with `pydantic` and `pytest`.

```bash
cd backend
python -m pytest
```

## Status

Task 1 of the [implementation plan](docs/implementation-plan.md): the domain core and confirmation guard, with an in-memory store. No database, network door or voice yet.
