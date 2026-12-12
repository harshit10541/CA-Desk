# CA Desk

An AI voice assistant for Chartered Accountant firms in India. It calls clients in their own language, tells them what documents are pending from the firm's tracker, records promises only after the client confirms a read-back, and escalates anything that needs a human CA.

The design rule: the voice agent, the weekly sweep and the CA web app all act through one **action server**. That server enforces the confirmation rule in code and logs every action for audit.

![Client call](docs/screenshots/03-client-call.png)

## Run it locally (no accounts or keys needed)

Needs Python 3.12+ and Node 20+.

```bash
cd frontend && npm install && npm run build && cd ..
cd backend
pip install -e ".[dev]"
cp .env.example .env        # dummy values; the local stand-ins need none of them
python -m cadesk            # http://localhost:8000
```

Sign in as `rajesh@demo.cadesk` (approver), `meera@demo.cadesk` (staff) or `anil@demo.cadesk` (partner), password `demo1234`. On **Clients**, press **Start call** and open the link: that page is the client's side of the call (type, or use the mic in Chrome). Everything the assistant does shows up in the web app.

For frontend work, run `npm run dev` in `frontend/` (port 5173, proxies `/api` to 8000).

## What runs where

| Piece | Local default | Real service (set in `backend/.env`) |
|---|---|---|
| Database | SQLite file | Postgres with row-level security (`DATABASE_URL`, `alembic upgrade head`) |
| Tracker | `demo_data/*.csv` | Google Sheets, tabs `Clients` and `Tracker` (`TRACKER_BACKEND=google`) |
| Email | dev mailbox in the web app | SMTP (`MAIL_BACKEND=smtp`) |
| Callbacks | in-memory calendar | Google Calendar (`CALENDAR_BACKEND=google`) |
| Uploads | `uploads/` folder | Cloud Storage (`STORAGE_BACKEND=gcs`) |
| Voice brain, partner Q&A | rule-based | Gemini (`LLM_BACKEND=gemini`) |

The **System** page in the web app lists the active backends and any setting that still holds a dummy value.

### The tracker sheet

Two tabs, header rows exactly as below (a renamed or extra column fails the sync; nothing is half-applied):

- `Clients`: `client_id, name, phone, email, language` (language `hi` or `en`)
- `Tracker`: `requirement_id, client_id, doc_type, period, due_date, status`. `doc_type` is one of `FORM_16`, `GST_DATA`, `BANK_STATEMENT` or `OTHER`. `status` is one of `PENDING`, `RECEIVED` or `NOT_REQUIRED`. `due_date` is `YYYY-MM-DD` or `DD/MM/YYYY`.

## Layout

```
backend/src/cadesk/
  domain/      models, principals, state machine, the confirmation guard, repository (in-memory)
  db/          SQL repository and schema: Postgres RLS, promise trigger, append-only audit
  actions/     every write and permission check: promises, voice tools, calls, tracker sync,
               sweep/drafts/outbox, staff, partner Q&A
  gateway/     voice gateway: transcript, yes/no classifier, date parser, brains (rules, Gemini)
  doors/       REST (FastAPI) and MCP (Streamable HTTP at /mcp); translate only
  adapters/    Sheets, mail, calendar, storage, Gemini: a local stand-in and a real one each
  audit/       hash-chained audit log
backend/tests/ the guard suite and tests for every task
frontend/      React app: client call page (/c/...), upload page (/u/...), CA web app
infra/         Terraform for Cloud Run, Cloud SQL, Secret Manager, GCS, GitHub deploys
docs/          implementation plan, screenshots
```

## Tests

```bash
cd backend
python -m pytest                                    # memory and SQLite
CADESK_TEST_PG_ADMIN_URL=postgresql://postgres@localhost:5432/postgres python -m pytest   # adds Postgres + RLS
```

## Status

All 11 tasks of the [implementation plan](docs/implementation-plan.md) are built, with the limits listed there.
