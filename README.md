# Night Watch — Byte City, RUET CSE Fest 2K27 Mission 01

Real-time banking fraud rule engine. One HTTPS service:

- `GET /health` -> `{"status":"ok"}`
- `POST /decide` -> one decision per event, within 8 s

## Run locally (single worker, single process, in-memory state only)

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 1
```

## Tests

```bash
.venv/bin/python tests/test_night0_replay.py   # Night 0 replay, 7/7 expected
.venv/bin/python -m pytest tests/test_unit.py -v
```

## Design

See `DESIGN_PLAN.md`. Key decisions:

- Per-session isolated in-memory state, per-session `asyncio.Lock`, seq ordering
  with 1500 ms gap timeout, duplicate returns the exact first response,
  `PAYLOAD_MISMATCH` / `STALE_SEQ` 409, invalid events 400 with no state change.
- Deterministic hand-written English rule compiler (no LLM at runtime, memos
  are never used as prompts). Priority ascending, id ascending on ties,
  disabled rules skipped, first matched rule decides, all matched rules are
  collected until a stop rule matches.
- Facts/features exactly per the Rule Language keyword table: windows are
  inclusive `[t-W, t]` by `ts`, keys must match, current-event inclusion
  differs per feature (see `app/features.py`).
- Decision pipeline in spec order: money-in, frozen, insufficient funds,
  rule engine, hold capacity per Dhaka hour, freeze, apply/store.
- `confirmed_fraud` is a session-level set of payee account ids (global per
  session, not per customer).

## Known ambiguities (from the spec)

- Multiple matched rules: the spec does not state how the final decision is
  aggregated. Implemented as first matched rule decides (per the design plan).
- Duplicate payload comparison excludes `received_at` (delivery metadata;
  the spec says no rule or pipeline step uses it).
- No persistence: a server restart loses state. That is not an official
  grader requirement.
