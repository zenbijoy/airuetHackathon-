"""Extended-3 tests: gaps found by re-reading the Problem Statement and Rule
Language PDFs line by line against app/main.py, app/compiler.py and
app/features.py (2026-12-10 ~20:30 Dhaka).

Real bugs fixed by these tests (code was wrong vs the spec, tests were not
changed to fit the code):
  E3-01  Bare login outcome leaves: "the login succeeded/worked" used to
         raise COMPILATION_FAILED (422); "the login failed" miscompiled to
         event.type == LOGIN. They are event.success == true / false.
  E3-02  "the event is one of these: ..." compiled the fact as __unknown__
         and the values as raw words ("transfer") instead of event.type in
         ["TRANSFER", "CARD_TXN"].
  E3-03  "the time since the last outgoing payment / login" miscompiled
         (f.out_count_10m / event.type); they are f.mins_since_out /
         f.mins_since_login. ("time since the last SIM swap / password
         reset / device change" already worked; kept as regressions.)
  E3-04  "the number of logins ..." is not a defined feature (only failed
         logins, distinct devices, distinct customers are): it must read
         as a missing fact, never as event.type.
  E3-05  After a 400 SESSION_START the session was half-created: a later
         money event was buffered and processed with balance 0, and the
         valid SESSION_START then got STALE_SEQ. Per PS 8.4 an invalid
         event is not stored and takes no turn, so the session has had no
         SESSION_START -> the money event is UNKNOWN_SESSION and a later
         valid start still works.
  E3-06  A duplicate of a still-buffered event was left in the buffer
         after the gap expired (leak); it is now dropped when the seq is
         processed.
  E3-07  txn.geo_is_home with geo present-but-null must be missing, not
         false.
  E3-08  SESSION_START config account with a non-string account_id is
         INVALID_FIELD (was accepted, then every money event became
         UNKNOWN_ACCOUNT).

Run: .venv/bin/python -m pytest tests/test_extended3.py -q
"""
import asyncio, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_unit import C, sid, rule, ruleset, CUST, run  # noqa: E402
from test_extended import card, cash, bill, verdict  # noqa: E402
from app.compiler import compile_ruleset, CompileError  # noqa: E402


def _compile(text):
    rs = {"version": "R", "default": {"decision": "APPROVE", "reason": "NONE"},
          "rules": [{"id": "R-1", "priority": 10, "enabled": True, "text": text}]}
    return compile_ruleset(rs)["rules"][0]


# ---------- E3-01 bare login outcome leaves ----------
def test_e3_01_login_bare_boolean_compiles():
    assert _compile("If the login succeeded, hold it for the analysts as an account takeover, and keep checking the rest.")["when"] == \
        {"fact": "event.success", "op": "eq", "value": True}
    assert _compile("If the login worked, hold it for the analysts as an account takeover, and keep checking the rest.")["when"] == \
        {"fact": "event.success", "op": "eq", "value": True}
    assert _compile("If the login failed, hold it for the analysts as an account takeover, and keep checking the rest.")["when"] == \
        {"fact": "event.success", "op": "eq", "value": False}
    assert _compile("If the login did not succeed, hold it for the analysts as an account takeover, and keep checking the rest.")["when"] == \
        {"fact": "event.success", "op": "eq", "value": False}


def test_e3_01b_login_success_rule_start_not_422():
    # event.success only exists on LOGIN, which never reaches the rule
    # engine, so on a TRANSFER the leaf is missing -> APPROVE. The point
    # is the ruleset must compile (200 ACK on start), not 422.
    async def sc():
        s = sid()
        async with C() as c:
            r = rule("R-S", "If the login succeeded, hold it for the analysts as an account takeover, and keep checking the rest.")
            await c.start(s, rules=[r])
            st, b = await c.post(c.transfer(s, 2, "2026-12-10T22:10:00+06:00", amount=1000))
            assert st == 200 and b["decision"] == "APPROVE", b
    run(sc())


# ---------- E3-02 event.type lists ----------
def test_e3_02_event_type_list_compiles():
    w = _compile('If the event is one of these: "transfer", "card payment", hold it for the analysts as mule activity, and keep checking the rest.')["when"]
    assert w == {"fact": "event.type", "op": "in", "value": ["TRANSFER", "CARD_TXN"]}, w
    w = _compile('If the event is none of these: "transfer", hold it for the analysts as mule activity, and keep checking the rest.')["when"]
    assert w == {"fact": "event.type", "op": "not_in", "value": ["TRANSFER"]}, w


def test_e3_02b_event_type_list_end_to_end():
    async def sc():
        s = sid()
        async with C() as c:
            r = rule("R-T", 'If the event is one of these: "transfer", "card payment", hold it for the analysts as mule activity, and keep checking the rest.')
            await c.start(s, rules=[r])
            st, b = await c.post(c.transfer(s, 2, "2026-12-10T22:10:00+06:00", amount=1000))
            assert b["decision"] == "HOLD", b
            st, b = await c.post(bill(s, 3, "2026-12-10T22:20:00+06:00", 500))
            assert b["decision"] == "APPROVE", b
    run(sc())


# ---------- E3-03 "time since the last ..." ----------
def test_e3_03_time_since_compiles():
    assert _compile("If the time since the last outgoing payment is less than 30 minutes, hold it for the analysts as mule activity, and keep checking the rest.")["when"] == \
        {"fact": "f.mins_since_out", "op": "lt", "value": 30}
    assert _compile("If the time since the last login is less than 30 minutes, hold it for the analysts as an account takeover, and keep checking the rest.")["when"] == \
        {"fact": "f.mins_since_login", "op": "lt", "value": 30}
    assert _compile("If the time since the last failed login is less than 30 minutes, hold it for the analysts as an account takeover, and keep checking the rest.")["when"] == \
        {"fact": "f.mins_since_fail", "op": "lt", "value": 30}
    assert _compile("If the time since the last SIM swap is less than 30 minutes, hold it for the analysts as an account takeover, and keep checking the rest.")["when"] == \
        {"fact": "f.mins_since_sim_swap", "op": "lt", "value": 30}


def test_e3_03b_time_since_out_end_to_end():
    async def sc():
        s = sid()
        async with C() as c:
            r = rule("R-O", "If the time since the last outgoing payment is less than 30 minutes, hold it for the analysts as mule activity, and keep checking the rest.")
            await c.start(s, rules=[r])
            st, b = await c.post(c.transfer(s, 2, "2026-12-10T22:10:00+06:00", amount=1000))
            assert b["decision"] == "APPROVE" and b["facts"]["f.mins_since_out"] is None, b
            st, b = await c.post(c.transfer(s, 3, "2026-12-10T22:25:00+06:00", amount=1000))
            assert b["facts"]["f.mins_since_out"] == 15 and b["decision"] == "HOLD", b
    run(sc())


def test_e3_03c_time_since_login_end_to_end():
    async def sc():
        s = sid()
        async with C() as c:
            r = rule("R-L", "If the time since the last login is less than 30 minutes, hold it for the analysts as an account takeover, and keep checking the rest.")
            await c.start(s, rules=[r])
            await c.post(c.login(s, 2, "2026-12-10T22:10:00+06:00", success=True))
            st, b = await c.post(c.transfer(s, 3, "2026-12-10T22:25:00+06:00", amount=1000))
            assert b["facts"]["f.mins_since_login"] == 15 and b["decision"] == "HOLD", b
    run(sc())


# ---------- E3-04 number of logins is not a feature ----------
def test_e3_04_number_of_logins_is_missing():
    w = _compile("If the number of logins in the 60 minutes before this event is 2 or more, hold it for the analysts as an account takeover, and keep checking the rest.")["when"]
    assert w == {"fact": "__unknown__", "op": "gte", "value": 2}, w


def test_e3_04b_number_of_logins_end_to_end():
    async def sc():
        s = sid()
        async with C() as c:
            r = rule("R-N", "If the number of logins in the 60 minutes before this event is 2 or more, hold it for the analysts as an account takeover, and keep checking the rest.")
            await c.start(s, rules=[r])
            await c.post(c.login(s, 2, "2026-12-10T22:10:00+06:00", success=True))
            await c.post(c.login(s, 3, "2026-12-10T22:20:00+06:00", success=True))
            st, b = await c.post(c.transfer(s, 4, "2026-12-10T22:30:00+06:00", amount=1000))
            # undefined fact -> missing -> leaf false -> APPROVE, even
            # after two logins; the fact is reported as null
            assert b["decision"] == "APPROVE" and b["facts"]["__unknown__"] is None, b
            # ...but a surrounding NOT turns that false into true (RL 1.4)
            r2 = rule("R-N2", "If it is not the case that the number of logins in the 60 minutes before this event is 2 or more, hold it for the analysts as an account takeover, and keep checking the rest.")
            await c.post({"session_id": s, "seq": 5, "type": "RULES_UPDATE", "ts": "2026-12-10T22:35:00+06:00",
                          "received_at": "2026-12-10T22:35:00+06:00", "rules": ruleset([r2])})
            st, b = await c.post(c.transfer(s, 6, "2026-12-10T22:40:00+06:00", amount=1000))
            assert b["decision"] == "HOLD", b
    run(sc())


# ---------- E3-05 UNKNOWN_SESSION after a 400 SESSION_START ----------
def test_e3_05_unknown_session_after_rejected_start():
    async def sc():
        s = sid()
        async with C() as c:
            bad = {"session_id": s, "seq": 1, "type": "SESSION_START", "ts": "2026-12-10T22:00:00+06:00",
                   "received_at": "2026-12-10T22:00:00+06:00",
                   "config": {"night_start": "2026-12-10T22:00:00+06:00", "night_end": "2026-12-11T04:00:00+06:00",
                              "hold_capacity_per_hour": 5, "gap_timeout_ms": 1500,
                              "rules": {"version": "R", "default": {"decision": "APPROVE", "reason": "NONE"}, "rules": []}}}
            st, b = await c.post(bad)
            assert (st, b) == (400, {"error": "MISSING_FIELD"}), (st, b)
            # session has had no SESSION_START: UNKNOWN_SESSION, at once
            # (no 1.5 s gap wait, no state change)
            st, b = await c.post(c.transfer(s, 2, "2026-12-10T22:10:00+06:00", amount=1000))
            assert (st, b) == (400, {"error": "UNKNOWN_SESSION"}), (st, b)
            # the valid start with seq 1 still works afterwards
            await c.start(s)
            st, b = await c.post(c.transfer(s, 2, "2026-12-10T22:10:00+06:00", amount=1000))
            assert st == 200 and b["decision"] == "APPROVE" and b["balance_after"] == 79000, b
    run(sc())


# ---------- E3-06 duplicate of a buffered event ----------
def test_e3_06_duplicate_of_buffered_event():
    async def sc():
        s = sid()
        async with C() as c:
            await c.start(s)
            ev3 = c.transfer(s, 3, "2026-12-10T22:20:00+06:00", amount=1000)
            # seq 2 never arrives; both copies of seq 3 wait out the gap
            # and must return the same processed response
            (st1, b1), (st2, b2) = await asyncio.gather(c.post(ev3), c.post(dict(ev3)))
            assert st1 == 200 and st2 == 200 and b1 == b2, ((st1, b1), (st2, b2))
            assert b1["decision"] == "APPROVE" and b1["balance_after"] == 79000, b1
            # the night continues normally; the given-up seq 2 is stale
            st, b = await c.post(c.transfer(s, 4, "2026-12-10T22:30:00+06:00", amount=1000))
            assert st == 200 and b["balance_after"] == 78000, b
            st, b = await c.post(c.transfer(s, 2, "2026-12-10T22:10:00+06:00", amount=1000))
            assert (st, b) == (409, {"error": "STALE_SEQ"}), (st, b)
    run(sc())


# ---------- E3-07 geo null -> geo_is_home missing ----------
def test_e3_07_geo_null_is_missing():
    async def sc():
        s = sid()
        async with C() as c:
            r = rule("R-G", "If whether the event was made from the customer's home city is missing or null, hold it for the analysts as mule activity, and keep checking the rest.")
            await c.start(s, rules=[r])
            ev = card(s, 2, "2026-12-10T22:10:00+06:00", 500)
            ev["geo"] = None  # extra field, present-but-null
            st, b = await c.post(ev)
            assert b["facts"]["txn.geo_is_home"] is None and b["decision"] == "HOLD", b
            # a transfer made away from home: geo_is_home is false, not missing
            st, b = await c.post(c.transfer(s, 3, "2026-12-10T22:20:00+06:00", amount=1000))
            assert b["facts"]["txn.geo_is_home"] is False and b["decision"] == "APPROVE", b
    run(sc())


# ---------- E3-08 config account_id type ----------
def test_e3_08_start_account_id_wrong_type():
    async def sc():
        s = sid()
        async with C() as c:
            ev = {"session_id": s, "seq": 1, "type": "SESSION_START", "ts": "2026-12-10T22:00:00+06:00",
                  "received_at": "2026-12-10T22:00:00+06:00",
                  "config": {"night_start": "2026-12-10T22:00:00+06:00", "night_end": "2026-12-11T04:00:00+06:00",
                             "hold_capacity_per_hour": 5, "gap_timeout_ms": 1500,
                             "accounts": [{"account_id": 123, "customer_id": "C-1", "balance": 80000}],
                             "rules": {"version": "R", "default": {"decision": "APPROVE", "reason": "NONE"}, "rules": []}}}
            st, b = await c.post(ev)
            assert (st, b) == (400, {"error": "INVALID_FIELD"}), (st, b)
    run(sc())


# ---------- E3-09 robustness: malformed / edge values ----------
def test_e3_09_robustness_envelope_and_amounts():
    async def sc():
        s = sid()
        async with C() as c:
            for body in ("not json", "[1, 2]", "null", "", '{"session_id": 1}'):
                st, b = await c.raw(body)
                assert st == 400 and b["error"] in ("MALFORMED_JSON", "MISSING_FIELD", "INVALID_FIELD"), (body, st, b)
            await c.start(s)
            base = c.transfer(s, 2, "2026-12-10T22:10:00+06:00", amount=1000)
            for bad_seq in (0, 1.5, "2", True):
                ev = dict(base, seq=bad_seq)
                st, b = await c.post(ev)
                assert (st, b["error"]) == (400, "INVALID_FIELD"), (bad_seq, st, b)
            ev = dict(base, type=123)
            st, b = await c.post(ev)
            assert (st, b["error"]) == (400, "INVALID_FIELD"), (st, b)
            ev = dict(base, received_at="2026-12-10 22:10:00")
            st, b = await c.post(ev)
            assert (st, b["error"]) == (400, "INVALID_FIELD"), (st, b)
            ev = dict(base, amount="1000")
            st, b = await c.post(ev)
            assert (st, b["error"]) == (400, "INVALID_FIELD"), (st, b)
            ev = dict(base, amount=True)
            st, b = await c.post(ev)
            assert (st, b["error"]) == (400, "INVALID_FIELD"), (st, b)
            # huge amount: valid field, just unaffordable; balance untouched
            ev = dict(base, amount=10**30)
            st, b = await c.post(ev)
            assert st == 200 and b["decision"] == "DECLINE" and b["reason_codes"] == ["INSUFFICIENT_FUNDS"] \
                and b["balance_after"] == 80000, b
            # amount 1 approves
            ev = dict(base, seq=3, ts="2026-12-10T22:20:00+06:00", received_at="2026-12-10T22:20:00+06:00", amount=1)
            st, b = await c.post(ev)
            assert st == 200 and b["decision"] == "APPROVE" and b["balance_after"] == 79999, b
            # session state survived all the bad inputs (seq 4 works)
            st, b = await c.post(c.transfer(s, 4, "2026-12-10T22:30:00+06:00", amount=1000))
            assert st == 200 and b["balance_after"] == 78999, b
    run(sc())


def test_e3_10_empty_memo_contains_any_and_duplicate_received_at():
    async def sc():
        s = sid()
        async with C() as c:
            r = rule("R-M", 'If the memo contains any of these, ignoring case: "", hold it for the analysts as mule activity, and keep checking the rest.')
            await c.start(s, rules=[r])
            # empty-string element matches any present string, incl. ""
            ev = c.transfer(s, 2, "2026-12-10T22:10:00+06:00", amount=1000, memo="")
            st, b_first = await c.post(ev)
            assert b_first["decision"] == "HOLD", b_first
            # memo absent -> missing -> leaf false
            st, b = await c.post(c.transfer(s, 3, "2026-12-10T22:20:00+06:00", amount=1000))
            assert b["decision"] == "APPROVE", b
            # duplicate with only received_at changed returns the first
            # response exactly (received_at is delivery metadata, PS 7.2)
            ev2 = dict(ev, received_at="2026-12-10T22:11:00+06:00")
            st, b2 = await c.post(ev2)
            assert st == 200 and b2 == b_first, (st, b2)
    run(sc())


# ---------- E3-11 verdict phrase compiles ----------
def test_e3_11_verdict_phrase_compiles():
    w = _compile("If the verdict is fraud, hold it for the analysts as an account takeover, and keep checking the rest.")["when"]
    assert w == {"fact": "event.verdict", "op": "eq", "value": "FRAUD"}, w
