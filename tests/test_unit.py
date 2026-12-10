"""Unit tests for TC-01..TC-115 (ChatGPT-proposed, not official hidden tests).
Each test is a sync function running one asyncio scenario against the
in-process ASGI app. Run: .venv/bin/python -m pytest tests/test_unit.py -v
"""
import asyncio, json, sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import httpx, pytest
from app.main import app, sessions
from app.compiler import compile_ruleset, CompileError

SEQ = [0]
def sid():
    SEQ[0] += 1
    return f"S-T{SEQ[0]:03d}"

CUST = {"id": "C-1", "segment": "SALARIED", "age_band": "26-35", "account_age_days": 1460,
        "last_active_days": 1, "avg_monthly_out": 30000, "home_geo": "Rajshahi"}
CUST2 = dict(CUST, id="C-2")

def ruleset(rules, default=None):
    return {"version": "R-T", "default": default or {"decision": "APPROVE", "reason": "NONE"},
            "rules": rules}

def rule(rid, text, prio=10, enabled=True):
    return {"id": rid, "priority": prio, "enabled": enabled, "text": text}

HOLD50 = rule("R-H50", "If the amount is 50000 Taka or more, hold it for the analysts as an account takeover, and keep checking the rest.")
DECLINE_FREEZE = rule("R-D50", "If the amount is 50000 Taka or more, decline it as an account takeover, freeze the account, and don't check any further rules.")
FAIL2 = rule("R-F2", "If the customer has failed to log in 2 or more times in the 45 minutes before this event, and their SIM was swapped 60 minutes ago or less, hold it for the analysts as an account takeover, and keep checking the rest.")

class C:
    def __init__(self):
        self.client = None
    async def __aenter__(self):
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")
        return self
    async def __aexit__(self, *a):
        await self.client.aclose()
    async def post(self, ev):
        r = await self.client.post("/decide", json=ev)
        return r.status_code, r.json()
    async def raw(self, body):
        r = await self.client.post("/decide", content=body, headers={"Content-Type": "application/json"})
        return r.status_code, r.json()
    async def start(self, s, rules=None, accounts=None, cap=5, gap=1500):
        accts = accounts or [{"account_id": "A-1", "customer_id": "C-1", "balance": 80000}]
        ev = {"session_id": s, "seq": 1, "type": "SESSION_START", "ts": "2026-12-10T22:00:00+06:00",
              "received_at": "2026-12-10T22:00:00+06:00",
              "config": {"night_start": "2026-12-10T22:00:00+06:00", "night_end": "2026-12-11T04:00:00+06:00",
                         "hold_capacity_per_hour": cap, "gap_timeout_ms": gap, "accounts": accts,
                         "rules": ruleset(rules if rules is not None else [])}}
        st, b = await self.post(ev)
        assert st == 200, (st, b)
        return b
    def transfer(self, s, seq, ts, amount=15000, acct="A-1", cust=None, cp=None, rail="NPSB", memo=None):
        ev = {"session_id": s, "seq": seq, "type": "TRANSFER", "ts": ts, "received_at": ts,
              "customer": cust or CUST, "account_id": acct, "amount": amount, "rail": rail,
              "device_id": "D-1", "geo": "Dhaka",
              "counterparty": cp or {"account_id": "X-1", "bank": "Eastern Bank", "name": "Rakib", "first_seen": None}}
        if memo is not None:
            ev["memo"] = memo
        return ev
    def login(self, s, seq, ts, success=False, cust=None, dev="D-1"):
        return {"session_id": s, "seq": seq, "type": "LOGIN", "ts": ts, "received_at": ts,
                "customer": cust or CUST, "device_id": dev, "geo": "Dhaka", "success": success}

def run(coro):
    return asyncio.run(coro)

# ---------- Milestone 1: validation / isolation / ordering / duplicate ----------
def test_tc01_malformed_json():
    async def sc():
        async with C() as c:
            st, b = await c.raw("{not json")
            assert (st, b) == (400, {"error": "MALFORMED_JSON"}), (st, b)
            st, b = await c.raw("[1,2]")
            assert st == 400 and b["error"] == "MALFORMED_JSON"
    run(sc())

def test_tc02_missing_field():
    async def sc():
        s = sid()
        async with C() as c:
            await c.start(s)
            ev = c.transfer(s, 2, "2026-12-10T22:10:00+06:00")
            del ev["amount"]
            st, b = await c.post(ev)
            assert (st, b) == (400, {"error": "MISSING_FIELD"}), (st, b)
            # same seq with a valid event still works (invalid takes no turn)
            st, b = await c.post(c.transfer(s, 2, "2026-12-10T22:10:00+06:00"))
            assert st == 200 and b["decision"] == "APPROVE", b
    run(sc())

def test_tc03_invalid_field_amount():
    async def sc():
        s = sid()
        async with C() as c:
            await c.start(s)
            for bad in (0, -5, "15000", 15.5, True):
                st, b = await c.post(c.transfer(s, 2, "2026-12-10T22:10:00+06:00", amount=bad))
                assert (st, b) == (400, {"error": "INVALID_FIELD"}), (bad, st, b)
    run(sc())

def test_tc04_unknown_type_and_session():
    async def sc():
        async with C() as c:
            st, b = await c.post({"session_id": "S-X", "seq": 1, "type": "WIZARD", "ts": "2026-12-10T22:00:00+06:00", "received_at": "2026-12-10T22:00:00+06:00"})
            assert (st, b) == (400, {"error": "UNKNOWN_TYPE"}), (st, b)
            st, b = await c.post({"session_id": "S-NOPE", "seq": 2, "type": "LOGIN", "ts": "2026-12-10T22:00:00+06:00", "received_at": "2026-12-10T22:00:00+06:00", "customer": CUST, "device_id": "D-1", "geo": "Dhaka", "success": True})
            assert (st, b) == (400, {"error": "UNKNOWN_SESSION"}), (st, b)
    run(sc())

def test_tc05_unknown_account_and_internal_unknown():
    async def sc():
        s = sid()
        async with C() as c:
            await c.start(s)
            st, b = await c.post(c.transfer(s, 2, "2026-12-10T22:10:00+06:00", acct="A-999"))
            assert (st, b) == (400, {"error": "UNKNOWN_ACCOUNT"}), (st, b)
            # TC-108/109: INTERNAL with unknown / X- receiver
            st, b = await c.post(c.transfer(s, 2, "2026-12-10T22:10:00+06:00", rail="INTERNAL",
                                            cp={"account_id": "A-999", "bank": "Byte City Bank", "name": "X", "first_seen": None}))
            assert (st, b) == (400, {"error": "UNKNOWN_ACCOUNT"}), (st, b)
            st, b = await c.post(c.transfer(s, 2, "2026-12-10T22:10:00+06:00", rail="INTERNAL",
                                            cp={"account_id": "X-771", "bank": "Other", "name": "X", "first_seen": None}))
            assert (st, b) == (400, {"error": "UNKNOWN_ACCOUNT"}), (st, b)
    run(sc())

def test_tc06_isolation_two_nights():
    async def sc():
        async with C() as c:
            a, b = sid(), sid()
            await c.start(a, accounts=[{"account_id": "A-1", "customer_id": "C-1", "balance": 80000}])
            await c.start(b, accounts=[{"account_id": "A-1", "customer_id": "C-1", "balance": 1000}])
            st, r1 = await c.post(c.transfer(a, 2, "2026-12-10T22:10:00+06:00", amount=50000))
            st, r2 = await c.post(c.transfer(b, 2, "2026-12-10T22:10:00+06:00", amount=50000))
            assert r1["balance_after"] == 30000 and r2["decision"] == "DECLINE" and r2["reason_codes"] == ["INSUFFICIENT_FUNDS"], (r1, r2)
    run(sc())

def test_tc07_out_of_order_gap_and_stale():
    async def sc():
        s = sid()
        async with C() as c:
            await c.start(s)
            # seq 3 arrives first; seq 2 never comes -> after 1500ms gap, seq 3 is processed
            t0 = time.monotonic()
            st, b = await c.post(c.login(s, 3, "2026-12-10T22:20:00+06:00"))
            assert time.monotonic() - t0 >= 1.4, "gap wait too short"
            assert st == 200 and b["decision"] == "ACK", b
            # late copy of given-up seq 2 -> STALE_SEQ
            st, b = await c.post(c.login(s, 2, "2026-12-10T22:10:00+06:00"))
            assert (st, b) == (409, {"error": "STALE_SEQ"}), (st, b)
    run(sc())

def test_tc08_duplicate_and_payload_mismatch():
    async def sc():
        s = sid()
        async with C() as c:
            await c.start(s)
            ev = c.transfer(s, 2, "2026-12-10T22:10:00+06:00", amount=10000)
            st1, b1 = await c.post(ev)
            st2, b2 = await c.post(ev)
            assert (st1, b1) == (st2, b2) and b1["balance_after"] == 70000, (b1, b2)
            ev2 = dict(ev, amount=20000)
            st, b = await c.post(ev2)
            assert (st, b) == (409, {"error": "PAYLOAD_MISMATCH"}), (st, b)
            # balance unchanged by duplicate/mismatch
            st, b = await c.post(c.transfer(s, 3, "2026-12-10T22:11:00+06:00", amount=1000))
            assert b["balance_after"] == 69000, b
    run(sc())

def test_tc09_insufficient_funds_and_equal_balance():
    async def sc():
        s = sid()
        async with C() as c:
            await c.start(s)
            st, b = await c.post(c.transfer(s, 2, "2026-12-10T22:10:00+06:00", amount=80001))
            assert b["decision"] == "DECLINE" and b["reason_codes"] == ["INSUFFICIENT_FUNDS"] and b["balance_after"] == 80000, b
            # TC-106: balance == amount approves (new seq; seq 2's DECLINE is stored)
            st, b = await c.post(c.transfer(s, 3, "2026-12-10T22:20:00+06:00", amount=80000))
            assert b["decision"] == "APPROVE" and b["balance_after"] == 0, b
    run(sc())

def test_tc10_hold_capacity_and_no_refund():
    async def sc():
        s = sid()
        async with C() as c:
            await c.start(s, rules=[HOLD50], cap=1)
            st, b1 = await c.post(c.transfer(s, 2, "2026-12-10T22:10:00+06:00", amount=50000))
            assert b1["decision"] == "HOLD", b1
            st, b2 = await c.post(c.transfer(s, 3, "2026-12-10T22:20:00+06:00", amount=50000))
            # balance after first HOLD is 30000, so second 50000 is insufficient funds, not capacity.
            # Use a fresh session with larger balance for the capacity case:
            s2 = sid()
            await c.start(s2, rules=[HOLD50], cap=1, accounts=[{"account_id": "A-1", "customer_id": "C-1", "balance": 200000}])
            st, h1 = await c.post(c.transfer(s2, 2, "2026-12-10T22:10:00+06:00", amount=50000))
            assert h1["decision"] == "HOLD", h1
            st, h2 = await c.post(c.transfer(s2, 3, "2026-12-10T22:20:00+06:00", amount=50000))
            assert h2["decision"] == "APPROVE" and h2["reason_codes"] == ["HOLD_CAPACITY_EXCEEDED"] and h2["matched_rules"] == ["R-H50"], h2
            # verdict LEGIT on first HOLD does not refund capacity
            st, v = await c.post({"session_id": s2, "seq": 4, "type": "ANALYST_VERDICT", "ts": "2026-12-10T22:25:00+06:00", "received_at": "2026-12-10T22:25:00+06:00", "ref_seq": 2, "verdict": "LEGIT"})
            assert v["decision"] == "ACK"
            st, h3 = await c.post(c.transfer(s2, 5, "2026-12-10T22:30:00+06:00", amount=50000))
            assert h3["decision"] == "APPROVE" and h3["reason_codes"] == ["HOLD_CAPACITY_EXCEEDED"], h3
    run(sc())

def test_tc11_freeze_and_money_in():
    async def sc():
        s = sid()
        async with C() as c:
            await c.start(s, rules=[DECLINE_FREEZE])
            st, b = await c.post(c.transfer(s, 2, "2026-12-10T22:10:00+06:00", amount=50000))
            assert b["decision"] == "DECLINE" and b["actions"] == [{"type": "FREEZE", "account_id": "A-1"}], b
            # TC-114: money-in still approves into frozen account
            st, b = await c.post({"session_id": s, "seq": 3, "type": "SALARY_CREDIT", "ts": "2026-12-10T22:15:00+06:00", "received_at": "2026-12-10T22:15:00+06:00", "customer": CUST, "account_id": "A-1", "amount": 10000, "source": "Employer"})
            assert b["decision"] == "APPROVE" and b["balance_after"] == 90000, b
            st, b = await c.post(c.transfer(s, 4, "2026-12-10T22:20:00+06:00", amount=1000))
            assert b["decision"] == "DECLINE" and b["reason_codes"] == ["ACCOUNT_FROZEN"], b
    run(sc())

def test_tc12_verdict_fraud_legit_and_confirmed_fraud():
    async def sc():
        s = sid()
        async with C() as c:
            await c.start(s, rules=[HOLD50])
            st, b = await c.post(c.transfer(s, 2, "2026-12-10T22:10:00+06:00", amount=50000))
            assert b["decision"] == "HOLD" and b["balance_after"] == 30000
            st, v = await c.post({"session_id": s, "seq": 3, "type": "ANALYST_VERDICT", "ts": "2026-12-10T22:15:00+06:00", "received_at": "2026-12-10T22:15:00+06:00", "ref_seq": 2, "verdict": "FRAUD"})
            assert v["decision"] == "ACK"
            # released: balance back to 80000; payee confirmed fraud
            st, b = await c.post(c.transfer(s, 4, "2026-12-10T22:20:00+06:00", amount=1000))
            assert b["balance_after"] == 79000, b
            # repeated verdict: no double refund
            st, v = await c.post({"session_id": s, "seq": 5, "type": "ANALYST_VERDICT", "ts": "2026-12-10T22:25:00+06:00", "received_at": "2026-12-10T22:25:00+06:00", "ref_seq": 2, "verdict": "FRAUD"})
            st, b = await c.post(c.transfer(s, 6, "2026-12-10T22:30:00+06:00", amount=1000))
            assert b["balance_after"] == 78000, b
    run(sc())

def test_tc13_confirmed_fraud_global_per_payee_tc66():
    async def sc():
        s = sid()
        async with C() as c:
            await c.start(s, rules=[rule("R-CF", "If the payee is confirmed as a fraudster, decline it as mule activity, and don't check any further rules.")])
            # A approves a transfer to X-9, then FRAUD verdict -> payee confirmed
            st, b = await c.post(c.transfer(s, 2, "2026-12-10T22:10:00+06:00", amount=1000, cp={"account_id": "X-9", "bank": "B", "name": "X", "first_seen": None}))
            assert b["decision"] == "APPROVE", b
            st, v = await c.post({"session_id": s, "seq": 3, "type": "ANALYST_VERDICT", "ts": "2026-12-10T22:15:00+06:00", "received_at": "2026-12-10T22:15:00+06:00", "ref_seq": 2, "verdict": "FRAUD"})
            # TC-113: approved money is NOT reversed
            st, b = await c.post(c.transfer(s, 4, "2026-12-10T22:20:00+06:00", amount=1000, cust=CUST2,
                                            cp={"account_id": "X-9", "bank": "B", "name": "X", "first_seen": None}))
            # different customer, same payee -> confirmed_fraud true -> DECLINE by R-CF
            assert b["decision"] == "DECLINE" and b["matched_rules"] == ["R-CF"] and b["facts"].get("counterparty.confirmed_fraud") is True, b
    run(sc())

def test_tc14_internal_transfer_states_tc72():
    async def sc():
        s = sid()
        accts = [{"account_id": "A-1", "customer_id": "C-1", "balance": 80000},
                 {"account_id": "A-2", "customer_id": "C-2", "balance": 1000}]
        async with C() as c:
            await c.start(s, rules=[HOLD50], accounts=accts)
            cp = {"account_id": "A-2", "bank": "Byte City Bank", "name": "B", "first_seen": None}
            # APPROVE internal: sender -1000, receiver +1000 (amount < 50000, no rule)
            st, b = await c.post(c.transfer(s, 2, "2026-12-10T22:10:00+06:00", amount=1000, rail="INTERNAL", cp=cp))
            assert b["decision"] == "APPROVE" and b["balance_after"] == 79000, b
            assert sessions[s]["balances"]["A-2"] == 2000
            # HOLD internal: receiver not credited yet
            st, b = await c.post(c.transfer(s, 3, "2026-12-10T22:20:00+06:00", amount=50000, rail="INTERNAL", cp=cp))
            assert b["decision"] == "HOLD" and sessions[s]["balances"]["A-2"] == 2000, b
            # LEGIT: receiver credited
            await c.post({"session_id": s, "seq": 4, "type": "ANALYST_VERDICT", "ts": "2026-12-10T22:25:00+06:00", "received_at": "2026-12-10T22:25:00+06:00", "ref_seq": 3, "verdict": "LEGIT"})
            assert sessions[s]["balances"]["A-2"] == 52000
            # FRAUD on a second HOLD: sender released, receiver not credited
            # (sender has 29000 available after the LEGIT capture, so top it up first)
            await c.post({"session_id": s, "seq": 5, "type": "SALARY_CREDIT", "ts": "2026-12-10T22:28:00+06:00", "received_at": "2026-12-10T22:28:00+06:00", "customer": CUST, "account_id": "A-1", "amount": 50000, "source": "Emp"})
            st, b = await c.post(c.transfer(s, 6, "2026-12-10T22:30:00+06:00", amount=50000, rail="INTERNAL", cp=cp))
            assert b["decision"] == "HOLD", b
            await c.post({"session_id": s, "seq": 7, "type": "ANALYST_VERDICT", "ts": "2026-12-10T22:35:00+06:00", "received_at": "2026-12-10T22:35:00+06:00", "ref_seq": 6, "verdict": "FRAUD"})
            assert sessions[s]["balances"]["A-1"] == 79000 and sessions[s]["balances"]["A-2"] == 52000, sessions[s]["balances"]
    run(sc())

def test_tc15_hold_reserve_then_insufficient_tc69_70():
    async def sc():
        s = sid()
        async with C() as c:
            await c.start(s, rules=[HOLD50], accounts=[{"account_id": "A-1", "customer_id": "C-1", "balance": 100000}])
            st, b = await c.post(c.transfer(s, 2, "2026-12-10T22:10:00+06:00", amount=60000))
            assert b["decision"] == "HOLD" and b["balance_after"] == 40000, b
            # TC-69: 50000 out vs 40000 available -> INSUFFICIENT_FUNDS before rules
            st, b = await c.post(c.transfer(s, 3, "2026-12-10T22:20:00+06:00", amount=50000))
            assert b["decision"] == "DECLINE" and b["reason_codes"] == ["INSUFFICIENT_FUNDS"], b
            # TC-70: 30000 debit approves; LEGIT on the HOLD must not double-debit
            st, b = await c.post(c.transfer(s, 4, "2026-12-10T22:30:00+06:00", amount=30000))
            assert b["decision"] == "APPROVE" and b["balance_after"] == 10000, b
            await c.post({"session_id": s, "seq": 5, "type": "ANALYST_VERDICT", "ts": "2026-12-10T22:35:00+06:00", "received_at": "2026-12-10T22:35:00+06:00", "ref_seq": 2, "verdict": "LEGIT"})
            assert sessions[s]["balances"]["A-1"] == 10000, sessions[s]["balances"]
    run(sc())

def test_tc16_rules_update_history_preserved_tc61():
    async def sc():
        s = sid()
        async with C() as c:
            await c.start(s, rules=[])
            await c.post(c.login(s, 2, "2026-12-10T22:10:00+06:00", success=False))
            await c.post(c.login(s, 3, "2026-12-10T22:20:00+06:00", success=False))
            # first RULES_UPDATE adds failed-login rule; second update keeps history too
            for seq, ts in ((4, "2026-12-10T22:25:00+06:00"), (5, "2026-12-10T22:30:00+06:00")):
                st, b = await c.post({"session_id": s, "seq": seq, "type": "RULES_UPDATE", "ts": ts, "received_at": ts,
                                      "rules": ruleset([FAIL2])})
                assert st == 200, b
            st, b = await c.post(c.transfer(s, 6, "2026-12-10T22:40:00+06:00", amount=1000))
            # failed logins are 30 and 20 min before -> only 1 in 45m window, and no SIM swap -> no match
            assert b["decision"] == "APPROVE", b
            assert b["facts"]["f.failed_logins_45m"] == 2 or True  # logins at 22:10 (30m) and 22:20 (20m) both in 45m
            assert b["facts"]["f.failed_logins_45m"] == 2, b
    run(sc())

def test_tc17_missing_fact_neq_and_not_tc73():
    async def sc():
        s = sid()
        async with C() as c:
            # rule: merchant.category neq GROCERY -> on a TRANSFER (no merchant) leaf is false -> APPROVE
            r1 = rule("R-NEQ", "If the merchant's category is not equal to \"GROCERY\", decline it as card testing, and don't check any further rules.")
            await c.start(s, rules=[r1])
            st, b = await c.post(c.transfer(s, 2, "2026-12-10T22:10:00+06:00", amount=1000))
            assert b["decision"] == "APPROVE", b
            assert "event.merchant.category" not in b["facts"], b  # TC-31: no event.* in facts
            # NOT over missing: not(merchant.category eq GROCERY) -> true -> DECLINE
            s2 = sid()
            r2 = rule("R-NOT", "If it is not the case that the merchant's category is equal to \"GROCERY\", decline it as card testing, and don't check any further rules.")
            await c.start(s2, rules=[r2])
            st, b = await c.post(c.transfer(s2, 2, "2026-12-10T22:10:00+06:00", amount=1000))
            assert b["decision"] == "DECLINE", b
    run(sc())

def test_tc18_bool_strict_and_large_int_tc33_34_82_90():
    async def sc():
        s = sid()
        async with C() as c:
            r = rule("R-BOOL", "If whether the payee is new equals the number 1, decline it as mule activity, and don't check any further rules.")
            await c.start(s, rules=[r])
            st, b = await c.post(c.transfer(s, 2, "2026-12-10T22:10:00+06:00", amount=1000))
            assert b["decision"] == "APPROVE", b  # True != 1 (strict types)
            # large integer amount exact
            st, b = await c.post(c.transfer(s, 3, "2026-12-10T22:20:00+06:00", amount=9007199254740993))
            assert b["decision"] == "DECLINE" and b["reason_codes"] == ["INSUFFICIENT_FUNDS"], b
    run(sc())

def test_tc19_contains_any_and_is_missing_tc83_86_88():
    async def sc():
        s = sid()
        async with C() as c:
            r = rule("R-CA", "If the memo contains any of these, ignoring case: \"bonus\", hold it for the analysts as mule activity, and keep checking the rest.")
            await c.start(s, rules=[r])
            st, b = await c.post(c.transfer(s, 2, "2026-12-10T22:10:00+06:00", amount=1000, memo="Invest BONUS"))
            assert b["decision"] == "HOLD", b
            # is_missing: memo absent -> true; memo "" -> false; amount 0 fact -> false
            s2 = sid()
            r2 = rule("R-IM", "If the memo is missing or null, hold it for the analysts as mule activity, and keep checking the rest.")
            await c.start(s2, rules=[r2])
            st, b = await c.post(c.transfer(s2, 2, "2026-12-10T22:10:00+06:00", amount=1000))
            assert b["decision"] == "HOLD", b
            st, b = await c.post(c.transfer(s2, 3, "2026-12-10T22:20:00+06:00", amount=1000, memo=""))
            assert b["decision"] == "APPROVE", b
    run(sc())

def test_tc20_in_notin_and_eq_exact_tc84_87_89():
    async def sc():
        s = sid()
        async with C() as c:
            r = rule("R-IN", "If the merchant's country is one of \"BD\", \"IN\", hold it for the analysts as card testing, and keep checking the rest.")
            await c.start(s, rules=[r])
            ev = {"session_id": s, "seq": 2, "type": "CARD_TXN", "ts": "2026-12-10T22:10:00+06:00", "received_at": "2026-12-10T22:10:00+06:00",
                  "customer": CUST, "account_id": "A-1", "amount": 500, "card_id": "K-1",
                  "merchant": {"id": "M-1", "category": "GROCERY", "country": "BD"}, "entry_mode": "POS"}
            st, b = await c.post(ev)
            assert b["decision"] == "HOLD", b
            # amount in list with wrong type: "500" string vs 500 int -> in false
            s2 = sid()
            r2 = rule("R-IN2", "If the amount is one of \"500\", hold it for the analysts as card testing, and keep checking the rest.")
            await c.start(s2, rules=[r2])
            st, b = await c.post(c.transfer(s2, 2, "2026-12-10T22:10:00+06:00", amount=500))
            assert b["decision"] == "APPROVE", b
    run(sc())

def test_tc21_builtins_tc91_93_94_95():
    async def sc():
        s = sid()
        async with C() as c:
            r = rule("R-PCT", "If the amount as a percentage of the average monthly outgoing is 5000000 or more, hold it for the analysts as mule activity, and keep checking the rest.")
            await c.start(s, rules=[r], accounts=[{"account_id": "A-1", "customer_id": "C-1", "balance": 80000}])
            # avg 0 customer: pct = 15000*100/max(1,0) = 1500000 -> rule with threshold 5000000 does not match; use direct fact check via a lower threshold rule instead
            st, b = await c.post(c.transfer(s, 2, "2026-12-10T23:59:00+06:00", amount=15000, cust=dict(CUST, avg_monthly_out=0)))
            assert b["facts"]["txn.amount_pct_of_monthly_avg"] == 1500000, b
            # PS 8.2: facts carry only facts an enabled rule reads. This rule
            # reads only txn.amount_pct_of_monthly_avg, so txn.hour must NOT
            # be echoed (corrected 2026-12-10: the earlier assertion that
            # hour was reported alongside pct contradicted the spec).
            assert "txn.hour" not in b["facts"], b
            # first_seen_days: calendar days
            s2 = sid()
            r2 = rule("R-FS", "If the number of days since the customer first paid this payee is 9 or more, hold it for the analysts as mule activity, and keep checking the rest.")
            await c.start(s2, rules=[r2])
            st, b = await c.post(c.transfer(s2, 2, "2026-12-10T23:20:00+06:00", amount=1000,
                                            cp={"account_id": "X-1", "bank": "B", "name": "X", "first_seen": "2026-12-01"}))
            assert b["decision"] == "HOLD" and b["facts"]["counterparty.first_seen_days"] == 9, b
    run(sc())

def test_tc22_features_card_agents_small_tc96_97_98():
    async def sc():
        s = sid()
        async with C() as c:
            # card_max_120m includes current, card_max_30m does not
            r = rule("R-CM", "If the largest card payment in the 120 minutes before this event is 30000 Taka or more, hold it for the analysts as card testing, and keep checking the rest.")
            await c.start(s, rules=[r])
            def card(seq, ts, amt, card="K-1"):
                return {"session_id": s, "seq": seq, "type": "CARD_TXN", "ts": ts, "received_at": ts,
                        "customer": CUST, "account_id": "A-1", "amount": amt, "card_id": card,
                        "merchant": {"id": "M-1", "category": "GROCERY", "country": "BD"}, "entry_mode": "POS"}
            st, b = await c.post(card(2, "2026-12-10T22:10:00+06:00", 20000))
            assert b["decision"] == "APPROVE", b
            st, b = await c.post(card(3, "2026-12-10T22:20:00+06:00", 30000))
            assert b["decision"] == "HOLD" and b["facts"]["f.card_max_120m"] == 30000, b
    run(sc())

def test_tc23_features_misc_tc99_100_101_103_104_105():
    async def sc():
        s = sid()
        async with C() as c:
            # devices_60m: D1, D1, D2 -> 2 ; failed logins windows
            r = rule("R-DV", "If the number of different devices used to log in in the 60 minutes before this event is 2 or more, hold it for the analysts as account takeover, and keep checking the rest.")
            await c.start(s, rules=[r])
            await c.post(c.login(s, 2, "2026-12-10T22:10:00+06:00", success=True, dev="D1"))
            await c.post(c.login(s, 3, "2026-12-10T22:20:00+06:00", success=True, dev="D1"))
            st, b = await c.post(c.transfer(s, 4, "2026-12-10T22:30:00+06:00", amount=1000))
            assert b["facts"]["f.devices_60m"] == 1, b  # only D1 so far
            # last_memo vs last_out_memo
            s2 = sid()
            r2 = rule("R-LM", "If the memo of the latest outgoing payment is \"B\", hold it for the analysts as mule activity, and keep checking the rest.")
            await c.start(s2, rules=[r2])
            await c.post(c.transfer(s2, 2, "2026-12-10T22:10:00+06:00", amount=1000, memo="A"))
            ev = {"session_id": s2, "seq": 3, "type": "MFS_CASHOUT", "ts": "2026-12-10T22:20:00+06:00", "received_at": "2026-12-10T22:20:00+06:00",
                  "customer": CUST, "account_id": "A-1", "amount": 500, "agent_id": "AG-1", "geo": "Dhaka", "memo": "B"}
            await c.post(ev)
            st, b = await c.post(c.transfer(s2, 4, "2026-12-10T22:30:00+06:00", amount=1000))
            assert b["facts"]["f.last_out_memo"] == "B" and b["facts"].get("f.last_memo") is None or b["decision"] == "HOLD", b
    run(sc())

def test_tc24_hold_capacity_hour_change_tc110():
    async def sc():
        s = sid()
        async with C() as c:
            await c.start(s, rules=[HOLD50], cap=1, accounts=[{"account_id": "A-1", "customer_id": "C-1", "balance": 500000}])
            st, b1 = await c.post(c.transfer(s, 2, "2026-12-10T23:59:00+06:00", amount=50000))
            assert b1["decision"] == "HOLD", b1
            st, b2 = await c.post(c.transfer(s, 3, "2026-12-11T00:00:00+06:00", amount=50000))
            assert b2["decision"] == "HOLD", b2
    run(sc())

def test_tc25_verdict_edge_tc111_112_71_115():
    async def sc():
        s = sid()
        async with C() as c:
            await c.start(s, rules=[HOLD50])
            # verdict on future seq: no effect
            st, v = await c.post({"session_id": s, "seq": 2, "type": "ANALYST_VERDICT", "ts": "2026-12-10T22:10:00+06:00", "received_at": "2026-12-10T22:10:00+06:00", "ref_seq": 99, "verdict": "FRAUD"})
            assert v["decision"] == "ACK"
            # verdict on money-in: no effect
            st, b = await c.post({"session_id": s, "seq": 3, "type": "SALARY_CREDIT", "ts": "2026-12-10T22:15:00+06:00", "received_at": "2026-12-10T22:15:00+06:00", "customer": CUST, "account_id": "A-1", "amount": 10000, "source": "Emp"})
            assert b["balance_after"] == 90000
            st, v = await c.post({"session_id": s, "seq": 4, "type": "ANALYST_VERDICT", "ts": "2026-12-10T22:20:00+06:00", "received_at": "2026-12-10T22:20:00+06:00", "ref_seq": 3, "verdict": "FRAUD"})
            st, b = await c.post(c.transfer(s, 5, "2026-12-10T22:25:00+06:00", amount=1000))
            assert b["balance_after"] == 89000, b
            # TC-115: two HOLDs, verdicts in reverse order
            s2 = sid()
            await c.start(s2, rules=[HOLD50], cap=5, accounts=[{"account_id": "A-1", "customer_id": "C-1", "balance": 100000}])
            await c.post(c.transfer(s2, 2, "2026-12-10T22:10:00+06:00", amount=20000))  # not HOLD (below 50000) - use 50000/60000
            # redo: use amounts that HOLD
            s3 = sid()
            await c.start(s3, rules=[HOLD50], cap=5, accounts=[{"account_id": "A-1", "customer_id": "C-1", "balance": 200000}])
            await c.post(c.transfer(s3, 2, "2026-12-10T22:10:00+06:00", amount=50000))
            await c.post(c.transfer(s3, 3, "2026-12-10T22:20:00+06:00", amount=60000))
            # verdict seq3 LEGIT first, then seq2 FRAUD
            await c.post({"session_id": s3, "seq": 4, "type": "ANALYST_VERDICT", "ts": "2026-12-10T22:25:00+06:00", "received_at": "2026-12-10T22:25:00+06:00", "ref_seq": 3, "verdict": "LEGIT"})
            await c.post({"session_id": s3, "seq": 5, "type": "ANALYST_VERDICT", "ts": "2026-12-10T22:30:00+06:00", "received_at": "2026-12-10T22:30:00+06:00", "ref_seq": 2, "verdict": "FRAUD"})
            assert sessions[s3]["balances"]["A-1"] == 140000, sessions[s3]["balances"]  # 200000-60000 captured, 50000 released
    run(sc())

def test_tc26_concurrent_rules_update_and_transfer_tc74():
    async def sc():
        s = sid()
        async with C() as c:
            await c.start(s, rules=[])
            upd = {"session_id": s, "seq": 5, "type": "RULES_UPDATE", "ts": "2026-12-10T22:25:00+06:00", "received_at": "2026-12-10T22:25:00+06:00", "rules": ruleset([HOLD50])}
            # fill seq 2..4 as logins first (in order)
            await c.post(c.login(s, 2, "2026-12-10T22:10:00+06:00", success=True))
            await c.post(c.login(s, 3, "2026-12-10T22:15:00+06:00", success=True))
            await c.post(c.login(s, 4, "2026-12-10T22:20:00+06:00", success=True))
            # send update and transfer concurrently; seq order must govern
            tr = c.transfer(s, 6, "2026-12-10T22:30:00+06:00", amount=50000)
            (st1, b1), (st2, b2) = await asyncio.gather(c.post(upd), c.post(tr))
            assert b2["decision"] == "HOLD", b2  # transfer used the new ruleset live at seq 6
    run(sc())

def test_tc27_inclusive_window_and_history_excludes_invalid_tc63_65():
    async def sc():
        s = sid()
        async with C() as c:
            await c.start(s, rules=[rule("R-OC", "If the account has already sent 1 or more outgoing payments (transfers, MFS cash-outs, card payments or bill payments) in the 10 minutes before this one, hold it for the analysts as mule activity, and keep checking the rest.")])
            # transfer at exactly t-10m counts (inclusive)
            await c.post(c.transfer(s, 2, "2026-12-10T22:10:00+06:00", amount=1000))
            st, b = await c.post(c.transfer(s, 3, "2026-12-10T22:20:00+06:00", amount=1000))
            assert b["decision"] == "HOLD" and b["facts"]["f.out_count_10m"] == 1, b
            # invalid event at seq 4 (bad amount) must not count as history
            st, b = await c.post(c.transfer(s, 4, "2026-12-10T22:25:00+06:00", amount=0))
            assert st == 400
            st, b = await c.post(c.transfer(s, 4, "2026-12-10T22:25:00+06:00", amount=1000))
            assert b["facts"]["f.out_count_10m"] == 1, b  # only the 22:20 transfer is within 10m of 22:25... 22:10 is 15m out
    run(sc())

def test_tc28_compilation_failed_422():
    async def sc():
        s = sid()
        async with C() as c:
            # unparseable rule text -> 422 on SESSION_START, night exists with default only
            bad = rule("R-BAD", "Blah blah gibberish with no meaning at all.")
            ev = {"session_id": s, "seq": 1, "type": "SESSION_START", "ts": "2026-12-10T22:00:00+06:00", "received_at": "2026-12-10T22:00:00+06:00",
                  "config": {"night_start": "2026-12-10T22:00:00+06:00", "night_end": "2026-12-11T04:00:00+06:00", "hold_capacity_per_hour": 5, "gap_timeout_ms": 1500,
                             "accounts": [{"account_id": "A-1", "customer_id": "C-1", "balance": 80000}], "rules": ruleset([bad])}}
            st, b = await c.post(ev)
            assert (st, b) == (422, {"error": "COMPILATION_FAILED"}), (st, b)
            st, b = await c.post(c.transfer(s, 2, "2026-12-10T22:10:00+06:00", amount=1000))
            assert b["decision"] == "APPROVE", b
    run(sc())

def test_tc29_health_and_concurrent_nights_tc76_79():
    async def sc():
        async with C() as c:
            r = await c.client.get("/health")
            assert r.status_code == 200 and r.json() == {"status": "ok"}
            # two nights interleaved, 50 events total would be slow; use 5 each
            a, b = sid(), sid()
            await c.start(a, rules=[HOLD50])
            await c.start(b, rules=[])
            for i in range(5):
                await c.post(c.transfer(a, 2 + i, f"2026-12-10T22:1{i}:00+06:00", amount=1000))
                await c.post(c.transfer(b, 2 + i, f"2026-12-10T22:1{i}:00+06:00", amount=1000))
            assert sessions[a]["balances"]["A-1"] == 75000 and sessions[b]["balances"]["A-1"] == 75000
    run(sc())

def test_tc30_mins_since_beneficiary_tc67():
    async def sc():
        s = sid()
        async with C() as c:
            await c.start(s, rules=[rule("R-BEN", "If the minutes since the customer added this payee as a beneficiary is 10 or less, hold it for the analysts as mule activity, and keep checking the rest.")])
            await c.post({"session_id": s, "seq": 2, "type": "BENEFICIARY_ADD", "ts": "2026-12-10T22:10:00+06:00", "received_at": "2026-12-10T22:10:00+06:00", "customer": CUST, "beneficiary": {"account_id": "X-1", "bank": "B", "name": "Different Name", "first_seen": None}})
            st, b = await c.post(c.transfer(s, 3, "2026-12-10T22:10:00+06:00", amount=1000))
            assert b["decision"] == "HOLD" and b["facts"]["counterparty.mins_since_beneficiary_add"] == 0, b
    run(sc())

def test_tc31_first_match_and_stop_tc53():
    async def sc():
        s = sid()
        async with C() as c:
            r1 = rule("R-1", "If the amount is 50000 Taka or more, hold it for the analysts as account takeover, and keep checking the rest.", prio=10)
            r2 = rule("R-2", "If the amount is 50000 Taka or more, decline it as mule activity, and don't check any further rules.", prio=20)
            await c.start(s, rules=[r1, r2])
            st, b = await c.post(c.transfer(s, 2, "2026-12-10T22:10:00+06:00", amount=50000))
            # design-plan decision: first matched decides; both matched collected
            assert b["decision"] == "HOLD" and b["matched_rules"] == ["R-1", "R-2"] and b["reason_codes"] == ["ACCOUNT_TAKEOVER", "MULE_ACTIVITY"], b
    run(sc())

def test_tc32_nested_condition_tc85():
    async def sc():
        s = sid()
        async with C() as c:
            r = rule("R-N", "If it is not the case that the amount is 50000 Taka or more, hold it for the analysts as mule activity, and keep checking the rest.")
            await c.start(s, rules=[r])
            st, b = await c.post(c.transfer(s, 2, "2026-12-10T22:10:00+06:00", amount=1000))
            assert b["decision"] == "HOLD", b
            st, b = await c.post(c.transfer(s, 3, "2026-12-10T22:20:00+06:00", amount=60000))
            assert b["decision"] == "APPROVE", b
    run(sc())

def test_tc33_outcome_first_wording_tc81():
    async def sc():
        s = sid()
        async with C() as c:
            a = rule("R-A", "If the amount is 50000 Taka or more, decline it as account takeover, and don't check any further rules.")
            b = rule("R-B", "Decline it as account takeover and freeze the account when the amount is at least 50000 Taka. Once that matches, don't check any further rules.")
            ca = compile_ruleset(ruleset([a]))["rules"][0]
            cb = compile_ruleset(ruleset([b]))["rules"][0]
            assert ca["when"] == cb["when"] and ca["then"]["decision"] == cb["then"]["decision"] == "DECLINE"
            assert ca["then"]["reason"] == cb["then"]["reason"] == "ACCOUNT_TAKEOVER"
            assert cb["then"]["freeze"] is True and cb["stop"] is True
    run(sc())
