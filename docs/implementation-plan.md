# Implementation plan

Each task is small, testable on its own, and reviewed before the next starts. Specs: the PRD and the Technical Architecture docs (Claude Docs).

| # | Task | Done when | Needs |
|---|---|---|---|
| 1 | Domain core: `get_pending`, `propose_promise`, `commit_promise`, confirmation guard, hash-chained audit log, in-memory repository | Guard suite passes, and breaking any guard rule fails a named test | pydantic, pytest |
| 2 | Postgres persistence: SQLAlchemy + Alembic schema, row-level security per firm, `SELECT ... FOR UPDATE` on commit, audit insert in the same transaction, DB trigger for promise transitions | The same suite passes against Postgres; cross-firm reads blocked by RLS | SQLAlchemy, Alembic, Postgres |
| 3 | MCP door (mcp 2.x `MCPServer`, Streamable HTTP): the 3 tools; principal from auth context; the model sees only `confirmation_id` on commit | In-process MCP client tests; tool schemas reviewed | mcp |
| 4 | Sheets adapter and sync into `document_requirement`; strict column check; staleness limit | Tests with a fake Sheet, including malformed sheets | Google API client |
| 5 | Remaining voice tools: `send_upload_link`, `list_callback_slots`, `book_callback`, `escalate` | Unit tests with fake Gmail, Calendar and Storage | — |
| 6 | Voice gateway: ADK streaming to the Live API, transcript store, yes/no/unclear classifier, evidence attached on commit | Scripted audio and text sessions; the classifier eval set | Google ADK, Vertex AI |
| 7 | Client page (React): signed link exchange, mic, playback | Manual test on a low-end Android phone | Node |
| 8 | Weekly sweep, drafts, approval REST (FastAPI), email outbox | Approval-only sending proven by tests | FastAPI |
| 9 | CA web app: approvals, escalations, callbacks, audit search | UI tests on the main flows | Node |
| 10 | Partner Q&A via Gemini Enterprise, plus the fallback worker | Cited answers on the synthetic firm | GCP |
| 11 | Terraform and CI (GitHub Actions to Cloud Run) | Staging deploys from main | GCP |

## Status (December 2026)

All tasks are built and tested; see the README to run locally. What is still short of the plan:

- **Task 6, audio.** The gateway is text-first: the browser does speech-to-text and text-to-speech (Web Speech API), and the gateway talks to Gemini over its REST function-calling API. Streaming audio through ADK and the Live API is not wired yet. The gateway's turn contract (`Gateway.hear`) is where it plugs in.
- **Task 6, per-call state** (the rules brain's dialogue position and Gemini's history) is kept in process memory. Run one instance, or sticky sessions, until it moves to the database.
- **Task 10** uses the Gemini API with the firm's records as context, not Gemini Enterprise. The rules-based fallback answers when Gemini is off, fails, or cites a record that does not exist.
- **Task 11** Terraform passes `terraform validate` but has not been applied to a real project. The deploy workflow runs only once the repository variables are set.
- **Real Google, SMTP and Gemini adapters** are written against the public APIs and tested with fakes only. They need real credentials to be proven.
