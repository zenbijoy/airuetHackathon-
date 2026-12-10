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

## Tests (verified 2026-12-10 ~21:18 Dhaka, before the 22:00 deadline)

- Night 0 replay: **7/7 PASS** — `.venv/bin/python tests/test_night0_replay.py`
- Full pytest suite: **75/75 PASS** — `.venv/bin/python -m pytest tests/ -q`
  (33 unit + 19 extended + 7 extended-2 + 16 extended-3; extended-3 covers
  bare login-outcome leaves, event.type lists, "time since the last ..."
  phrasing, undefined "number of logins" as a missing fact,
  UNKNOWN_SESSION after a rejected SESSION_START, duplicate of a buffered
  event, geo-null, config account-type validation, and robustness:
  malformed JSON, huge amounts, empty memo, bad seq/timestamp/amount types)
- Real-server stress test: **PASS** — `.venv/bin/python tests/stress_real.py`
  (starts its own single-worker uvicorn on 127.0.0.1:8124, then over real
  HTTP: Night 0 replay 7/7, 30 concurrent transfers 16 APPROVE /
  14 DECLINE with final balance 0, and 3 concurrent mixed nights with
  out-of-order pairs, duplicates and HOLD + FRAUD/LEGIT verdicts; max
  per-request latency 0.05 s over 59 requests, limit 8 s)
- Real-server load test: **PASS** — single-worker uvicorn on port 8123,
  30 concurrent transfers to one account: 16 APPROVE / 14 DECLINE, final
  balance 0 (no overdraft), total 0.06 s, max per-request 0.05 s.
  Run it with: start the server, then
  `.venv/bin/python tests/test_load_real.py`

## Deployment

Not deployed yet. See `DEPLOY.md` — Route A is the Ubuntu VPS
(80.225.247.237, domain `ruetbytecitybank.duckdns.org`, nginx + Let's
Encrypt), Route B is a free Render web service from this repo. Note the
DuckDNS domain currently points to 103.126.36.23, not the VPS.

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
- A FRAUD verdict on a transfer that was never processed (given up, lost)
  does not mark its payee as confirmed fraud: the transfer is not in the
  night's history, so there is no processed payee to confirm (PS 10.4 says
  "whatever you decided about that transfer", which presupposes a decision).
  A FRAUD verdict on a processed transfer marks the payee whatever the
  decision was, including after a LEGIT verdict.
- No persistence: a server restart loses state. That is not an official
  grader requirement.
