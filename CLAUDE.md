# Engineering rules for CA Desk

- Every write and every permission decision lives in `backend/src/cadesk/actions` or `domain`. Doors (MCP, REST) and the voice gateway only translate and call in.
- A `Principal` comes from a verified token or session, never from model output or tool arguments.
- The voice model supplies only `confirmation_id` to `commit_promise`. The gateway attaches `CommitEvidence` from its own transcript, and `guard.check_commit` re-checks it against stored turns.
- Every action goes through `_audited`, including failures.
- Every repository method takes `firm_id` first and must never return another firm's rows.
- A new guard rule needs a test in `tests/test_guard_suite.py` that fails when the rule is removed.
- Run `cd backend && python -m pytest` before committing.
- Work on a branch per task; one task per review.
