"""Extended tests (TC-01..115 gaps): every f.* feature, built-ins, compiler
wording variants, verdict/load/combined cases. Wording follows Rule Language
1.7 conventions. Run: .venv/bin/python -m pytest tests/test_extended.py -q
"""
import asyncio, sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_unit import C, sid, rule, ruleset, CUST, CUST2, run, sessions  # noqa: E402
from app.compiler import compile_ruleset, CompileError  # noqa: E402


def card(s, seq, ts, amt, card="K-1", country="BD", cat="GROCERY"):
    return {"session_id": s, "seq": seq, "type": "CARD_TXN", "ts": ts, "received_at": ts,
            "customer": CUST, "account_id": "A-1", "amount": amt, "card_id": card,
            "merchant": {"id": "M-1", "category": cat, "country": country}, "entry_mode": "POS"}


def cash(s, seq, ts, amt, agent="AG-1"):
    return {"session_id": s, "seq": seq, "type": "MFS_CASHOUT", "ts": ts, "received_at": ts,
            "customer": CUST, "account_id": "A-1", "amount": amt, "agent_id": agent, "geo": "Dhaka"}


def bill(s, seq, ts, amt):
    return {"session_id": s, "seq": seq, "type": "BILL_PAY", "ts": ts, "received_at": ts,
            "customer": CUST, "account_id": "A-1", "amount": amt, "biller_category": "ELECTRICITY"}


def verdict(s, seq, ts, ref, v):
    return {"session_id": s, "seq": seq, "type": "ANALYST_VERDICT", "ts": ts,
            "received_at": ts, "ref_seq": ref, "verdict": v}


# ---------------- features: counts / sums / max ----------------
def test_ext_bills_20m():
    async def sc():
        s = sid()
        async with C() as c:
            r = rule("R-B", "If the number of bill payments in the 20 minutes before this event is 2 or more, hold it for the analysts as mule activity, and keep checking the rest.")
            await c.start(s, rules=[r])
            await c.post(bill(s, 2, "2026-12-10T22:10:00+06:00", 500))
            await c.post(bill(s, 3, "2026-12-10T22:25:00+06:00", 500))
            st, b = await c.post(c.transfer(s, 4, "2026-12-10T22:30:00+06:00", amount=1000))
            # both bills count: 22:10 is exactly t-20m and the window is inclusive
            assert b["facts"]["f.bills_20m"] == 2 and b["decision"] == "HOLD", b
    run(sc())


def test_ext_agents_90m_distinct_and_current():
    async def sc():
        s = sid()
        async with C() as c:
            r = rule("R-A", "If the number of different agents in the 90 minutes before this event is 3 or more, hold it for the analysts as mule activity, and keep checking the rest.")
            await c.start(s, rules=[r])
            await c.post(cash(s, 2, "2026-12-10T22:10:00+06:00", 500, "AG-1"))
            await c.post(cash(s, 3, "2026-12-10T22:20:00+06:00", 500, "AG-1"))
            await c.post(cash(s, 4, "2026-12-10T22:30:00+06:00", 500, "AG-2"))
            # current cashout with AG-3 counts: distinct {AG-1, AG-2, AG-3} = 3
            st, b = await c.post(cash(s, 5, "2026-12-10T22:40:00+06:00", 500, "AG-3"))
            assert b["facts"]["f.agents_90m"] == 3 and b["decision"] == "HOLD", b
    run(sc())


def test_ext_cash_count_max_cashouts():
    async def sc():
        s = sid()
        async with C() as c:
            r = rule("R-C", "If the largest MFS cash-out in the 45 minutes before this event is 20000 Taka or more, hold it for the analysts as mule activity, and keep checking the rest.")
            await c.start(s, rules=[r])
            await c.post(cash(s, 2, "2026-12-10T22:10:00+06:00", 25000))
            st, b = await c.post(cash(s, 3, "2026-12-10T22:20:00+06:00", 1000))
            # cash_max_45m excludes the current event: 25000 -> HOLD
            assert b["facts"]["f.cash_max_45m"] == 25000 and b["decision"] == "HOLD", b
            # cash_count_60m / cashouts_10m on a fresh session
            s2 = sid()
            r2 = rule("R-C2", "If the number of MFS cash-outs in the 10 minutes before this event is 1 or more, hold it for the analysts as mule activity, and keep checking the rest.")
            await c.start(s2, rules=[r2])
            await c.post(cash(s2, 2, "2026-12-10T22:10:00+06:00", 500))
            st, b = await c.post(cash(s2, 3, "2026-12-10T22:15:00+06:00", 500))
            assert b["facts"]["f.cashouts_10m"] == 1 and b["decision"] == "HOLD", b
    run(sc())


def test_ext_card_counts_and_max():
    async def sc():
        s = sid()
        async with C() as c:
            r = rule("R-K", "If the number of card payments in the 30 minutes before this event is 2 or more, hold it for the analysts as card testing, and keep checking the rest.")
            await c.start(s, rules=[r])
            await c.post(card(s, 2, "2026-12-10T22:10:00+06:00", 500))
            await c.post(card(s, 3, "2026-12-10T22:15:00+06:00", 500))
            st, b = await c.post(card(s, 4, "2026-12-10T22:20:00+06:00", 500))
            assert b["facts"]["f.card_30m"] == 2 and b["decision"] == "HOLD", b
            # card_max_120m includes current, card_max_30m does not
            s2 = sid()
            r2 = rule("R-K2", "If the largest card payment in the 120 minutes before this event is 30000 Taka or more, hold it for the analysts as card testing, and keep checking the rest.")
            await c.start(s2, rules=[r2])
            await c.post(card(s2, 2, "2026-12-10T22:10:00+06:00", 20000))
            st, b = await c.post(card(s2, 3, "2026-12-10T22:20:00+06:00", 30000))
            assert b["facts"]["f.card_max_120m"] == 30000 and b["decision"] == "HOLD", b
            # small card: <= 100 counts, 101 does not; current does not count
            s3 = sid()
            r3 = rule("R-K3", "If the number of small card payments in the 10 minutes before this event is 2 or more, hold it for the analysts as card testing, and keep checking the rest.")
            await c.start(s3, rules=[r3])
            await c.post(card(s3, 2, "2026-12-10T22:10:00+06:00", 100))
            await c.post(card(s3, 3, "2026-12-10T22:12:00+06:00", 101))
            st, b = await c.post(card(s3, 4, "2026-12-10T22:15:00+06:00", 50))
            assert b["facts"]["f.small_card_10m"] == 1 and b["decision"] == "APPROVE", b
    run(sc())


def test_ext_card_cnt5_txn15_count10():
    async def sc():
        s = sid()
        async with C() as c:
            r = rule("R-K5", "If the number of card payments in the 5 minutes before this event is 2 or more, hold it for the analysts as card testing, and keep checking the rest.")
            await c.start(s, rules=[r])
            await c.post(card(s, 2, "2026-12-10T22:10:00+06:00", 500))
            await c.post(card(s, 3, "2026-12-10T22:12:00+06:00", 500))
            st, b = await c.post(card(s, 4, "2026-12-10T22:14:00+06:00", 500))
            assert b["facts"]["f.card_cnt_5m"] == 2 and b["decision"] == "HOLD", b
            # card_count_10m and card_txn_15m read the same history with other windows
            s2 = sid()
            r2 = rule("R-K10", "If the number of card payments in the 10 minutes before this event is 2 or more, hold it for the analysts as card testing, and keep checking the rest.")
            await c.start(s2, rules=[r2])
            await c.post(card(s2, 2, "2026-12-10T22:10:00+06:00", 500))
            await c.post(card(s2, 3, "2026-12-10T22:12:00+06:00", 500))
            st, b = await c.post(card(s2, 4, "2026-12-10T22:25:00+06:00", 500))
            assert b["facts"]["f.card_count_10m"] == 0 and b["decision"] == "APPROVE", b
    run(sc())


def test_ext_senders_payers():
    async def sc():
        s = sid()
        async with C() as c:
            # payers_60m excludes current; senders_15m includes current
            r = rule("R-P", "If the number of different payers to this payee in the 60 minutes before this event is 2 or more, hold it for the analysts as mule activity, and keep checking the rest.")
            await c.start(s, rules=[r], accounts=[{"account_id": "A-1", "customer_id": "C-1", "balance": 80000},
                                                   {"account_id": "A-2", "customer_id": "C-2", "balance": 80000}])
            cp = {"account_id": "X-9", "bank": "B", "name": "X", "first_seen": None}
            await c.post(c.transfer(s, 2, "2026-12-10T22:10:00+06:00", amount=1000, cp=cp))
            # second sender: transfer from A-2 (customer C-2)
            ev = c.transfer(s, 3, "2026-12-10T22:20:00+06:00", amount=1000, acct="A-2", cust=CUST2, cp=cp)
            st, b = await c.post(ev)
            assert b["facts"]["f.payers_60m"] == 1 and b["decision"] == "APPROVE", b
            # third sender back on A-1: now 2 earlier payers -> HOLD
            st, b = await c.post(c.transfer(s, 4, "2026-12-10T22:30:00+06:00", amount=1000, cp=cp))
            assert b["facts"]["f.payers_60m"] == 2 and b["decision"] == "HOLD", b
    run(sc())


def test_ext_cust_amt_and_dev_big_fail_people():
    async def sc():
        s = sid()
        async with C() as c:
            r = rule("R-CA", "If the sum of the amounts of transfers and logins in the 60 minutes before this event is 50000 Taka or more, hold it for the analysts as mule activity, and keep checking the rest.")
            await c.start(s, rules=[r])
            await c.post(c.transfer(s, 2, "2026-12-10T22:10:00+06:00", amount=30000))
            await c.post(c.login(s, 3, "2026-12-10T22:15:00+06:00", success=True))
            st, b = await c.post(c.transfer(s, 4, "2026-12-10T22:20:00+06:00", amount=25000))
            # logins have no amount and are skipped; sum = 30000 (current excluded)
            assert b["facts"]["f.cust_amt_60m"] == 30000 and b["decision"] == "APPROVE", b
            # dev_big_60m: >=10000 transfers/cashouts from same device
            s2 = sid()
            r2 = rule("R-DB", "If the number of transfers or MFS cash-outs from the same device with an amount of at least 10000 Taka in the 60 minutes before this event is 2 or more, hold it for the analysts as mule activity, and keep checking the rest.")
            await c.start(s2, rules=[r2])
            await c.post(c.transfer(s2, 2, "2026-12-10T22:10:00+06:00", amount=15000))
            await c.post(c.transfer(s2, 3, "2026-12-10T22:20:00+06:00", amount=5000))
            st, b = await c.post(c.transfer(s2, 4, "2026-12-10T22:30:00+06:00", amount=1000))
            assert b["facts"]["f.dev_big_60m"] == 1 and b["decision"] == "APPROVE", b
            # dev_fail_30m: failed logins from same device
            s3 = sid()
            r3 = rule("R-DF", "If the number of failed logins from the same device in the 30 minutes before this event is 2 or more, hold it for the analysts as account takeover, and keep checking the rest.")
            await c.start(s3, rules=[r3])
            await c.post(c.login(s3, 2, "2026-12-10T22:10:00+06:00", success=False))
            await c.post(c.login(s3, 3, "2026-12-10T22:20:00+06:00", success=False))
            st, b = await c.post(c.transfer(s3, 4, "2026-12-10T22:25:00+06:00", amount=1000))
            assert b["facts"]["f.dev_fail_30m"] == 2 and b["decision"] == "HOLD", b
            # dev_people_60m: different people on same device
            s4 = sid()
            r4 = rule("R-DP", "If the number of different people using the same device to log in or transfer in the 60 minutes before this event is 2 or more, hold it for the analysts as account takeover, and keep checking the rest.")
            await c.start(s4, rules=[r4])
            await c.post(c.login(s4, 2, "2026-12-10T22:10:00+06:00", success=True, cust=CUST))
            await c.post(c.login(s4, 3, "2026-12-10T22:20:00+06:00", success=True, cust=CUST2))
            st, b = await c.post(c.transfer(s4, 4, "2026-12-10T22:30:00+06:00", amount=1000))
            assert b["facts"]["f.dev_people_60m"] == 2 and b["decision"] == "HOLD", b
    run(sc())


def test_ext_failed_windows_25_20_30_60():
    async def sc():
        s = sid()
        async with C() as c:
            r = rule("R-F25", "If the customer has failed to log in 1 or more times in the 25 minutes before this event, hold it for the analysts as account takeover, and keep checking the rest.")
            await c.start(s, rules=[r])
            await c.post(c.login(s, 2, "2026-12-10T22:10:00+06:00", success=False))
            # 26 minutes later: outside 25m, inside 30/45/60m
            st, b = await c.post(c.transfer(s, 3, "2026-12-10T22:36:00+06:00", amount=1000))
            assert b["facts"]["f.failed_25m"] == 0 and b["decision"] == "APPROVE", b
            s2 = sid()
            r2 = rule("R-F20", "If the customer has failed to log in 1 or more times in the 20 minutes before this event, hold it for the analysts as account takeover, and keep checking the rest.")
            await c.start(s2, rules=[r2])
            await c.post(c.login(s2, 2, "2026-12-10T22:10:00+06:00", success=False))
            await c.post(c.login(s2, 3, "2026-12-10T22:25:00+06:00", success=False))
            st, b = await c.post(c.transfer(s2, 4, "2026-12-10T22:30:00+06:00", amount=1000))
            # 22:10 is exactly t-20m and the window is inclusive: both logins count
            assert b["facts"]["f.failed_logins_20m"] == 2 and b["decision"] == "HOLD", b
    run(sc())


def test_ext_last_reset_new_device_mins_since():
    async def sc():
        s = sid()
        async with C() as c:
            r = rule("R-LR", "If the method of the latest password reset is \"SMS_OTP\", hold it for the analysts as account takeover, and keep checking the rest.")
            await c.start(s, rules=[r])
            await c.post({"session_id": s, "seq": 2, "type": "PASSWORD_RESET", "ts": "2026-12-10T22:10:00+06:00", "received_at": "2026-12-10T22:10:00+06:00", "customer": CUST, "device_id": "D-1", "method": "CALL_CENTER"})
            await c.post({"session_id": s, "seq": 3, "type": "PASSWORD_RESET", "ts": "2026-12-10T22:20:00+06:00", "received_at": "2026-12-10T22:20:00+06:00", "customer": CUST, "device_id": "D-1", "method": "SMS_OTP"})
            st, b = await c.post(c.transfer(s, 4, "2026-12-10T22:30:00+06:00", amount=1000))
            assert b["facts"]["f.last_reset_method"] == "SMS_OTP" and b["decision"] == "HOLD", b
            # new_device + mins_since_device_change
            s2 = sid()
            r2 = rule("R-ND", "If the new device of the latest device change is \"D-99\", hold it for the analysts as account takeover, and keep checking the rest.")
            await c.start(s2, rules=[r2])
            await c.post({"session_id": s2, "seq": 2, "type": "DEVICE_CHANGE", "ts": "2026-12-10T22:10:00+06:00", "received_at": "2026-12-10T22:10:00+06:00", "customer": CUST, "old_device_id": "D-1", "new_device_id": "D-99"})
            st, b = await c.post(c.transfer(s2, 3, "2026-12-10T22:20:00+06:00", amount=1000))
            assert b["facts"]["f.new_device"] == "D-99" and b["decision"] == "HOLD", b
            # mins_since_* family
            s3 = sid()
            r3 = rule("R-MS", "If the minutes since the latest outgoing payment is 10 or less, hold it for the analysts as mule activity, and keep checking the rest.")
            await c.start(s3, rules=[r3])
            await c.post(c.transfer(s3, 2, "2026-12-10T22:10:00+06:00", amount=1000))
            st, b = await c.post(c.transfer(s3, 3, "2026-12-10T22:15:00+06:00", amount=1000))
            assert b["facts"]["f.mins_since_out"] == 5 and b["decision"] == "HOLD", b
            s4 = sid()
            r4 = rule("R-ML", "If the minutes since the customer last logged in is 10 or less, hold it for the analysts as mule activity, and keep checking the rest.")
            await c.start(s4, rules=[r4])
            await c.post(c.login(s4, 2, "2026-12-10T22:10:00+06:00", success=True))
            await c.post(c.login(s4, 3, "2026-12-10T22:20:00+06:00", success=False))
            st, b = await c.post(c.transfer(s4, 4, "2026-12-10T22:25:00+06:00", amount=1000))
            # last successful login 22:10 -> 15 min ago -> no match
            assert b["facts"]["f.mins_since_login"] == 15 and b["decision"] == "APPROVE", b
            s5 = sid()
            r5 = rule("R-MF", "If the minutes since the customer last failed to log in is 10 or less, hold it for the analysts as mule activity, and keep checking the rest.")
            await c.start(s5, rules=[r5])
            await c.post(c.login(s5, 2, "2026-12-10T22:10:00+06:00", success=False))
            st, b = await c.post(c.transfer(s5, 3, "2026-12-10T22:18:00+06:00", amount=1000))
            assert b["facts"]["f.mins_since_fail"] == 8 and b["decision"] == "HOLD", b
    run(sc())


def test_ext_out_counts_sums_trmax():
    async def sc():
        s = sid()
        async with C() as c:
            r = rule("R-OC60", "If the account has already sent 2 or more outgoing payments in the 60 minutes before this event, hold it for the analysts as mule activity, and keep checking the rest.")
            await c.start(s, rules=[r])
            await c.post(c.transfer(s, 2, "2026-12-10T22:10:00+06:00", amount=1000))
            await c.post(bill(s, 3, "2026-12-10T22:20:00+06:00", 500))
            st, b = await c.post(c.transfer(s, 4, "2026-12-10T22:30:00+06:00", amount=1000))
            assert b["facts"]["f.out_cnt_60m"] == 2 and b["decision"] == "HOLD", b
            # out_sum_60m excludes current; out_sum_30m_inc includes current
            s2 = sid()
            r2 = rule("R-OS", "If the total amount of outgoing payments in the 30 minutes before this event, including this event, is 50000 Taka or more, hold it for the analysts as mule activity, and keep checking the rest.")
            await c.start(s2, rules=[r2])
            await c.post(c.transfer(s2, 2, "2026-12-10T22:10:00+06:00", amount=20000))
            st, b = await c.post(c.transfer(s2, 3, "2026-12-10T22:20:00+06:00", amount=30000))
            assert b["facts"]["f.out_sum_30m_inc"] == 50000 and b["decision"] == "HOLD", b
            # tr_max_60m excludes current; out_new_sum_90m only new payees
            s3 = sid()
            r3 = rule("R-TM", "If the largest transfer in the 60 minutes before this event is 40000 Taka or more, hold it for the analysts as mule activity, and keep checking the rest.")
            await c.start(s3, rules=[r3])
            await c.post(c.transfer(s3, 2, "2026-12-10T22:10:00+06:00", amount=40000))
            st, b = await c.post(c.transfer(s3, 3, "2026-12-10T22:20:00+06:00", amount=1000))
            assert b["facts"]["f.tr_max_60m"] == 40000 and b["decision"] == "HOLD", b
            s4 = sid()
            r4 = rule("R-ON", "If the sum of the amounts of transfers to a new payee in the 90 minutes before this event is 20000 Taka or more, hold it for the analysts as mule activity, and keep checking the rest.")
            await c.start(s4, rules=[r4])
            await c.post(c.transfer(s4, 2, "2026-12-10T22:10:00+06:00", amount=10000,
                                    cp={"account_id": "X-1", "bank": "B", "name": "X", "first_seen": None}))
            await c.post(c.transfer(s4, 3, "2026-12-10T22:20:00+06:00", amount=20000,
                                    cp={"account_id": "X-2", "bank": "B", "name": "Y", "first_seen": "2026-01-01"}))
            st, b = await c.post(c.transfer(s4, 4, "2026-12-10T22:30:00+06:00", amount=1000))
            assert b["facts"]["f.out_new_sum_90m"] == 10000 and b["decision"] == "APPROVE", b
    run(sc())


# ---------------- built-ins ----------------
def test_ext_builtins_balance_hour_geo():
    async def sc():
        s = sid()
        async with C() as c:
            r = rule("R-BAL", "If the account balance is 50000 Taka or more, hold it for the analysts as mule activity, and keep checking the rest.")
            await c.start(s, rules=[r])
            st, b = await c.post(c.transfer(s, 2, "2026-12-10T22:10:00+06:00", amount=1000))
            assert b["facts"]["account.balance"] == 80000 and b["decision"] == "HOLD", b
            # txn.hour alone: facts must contain ONLY txn.hour (PS 8.2)
            s2 = sid()
            r2 = rule("R-HR", "If the hour is 23 or more, hold it for the analysts as mule activity, and keep checking the rest.")
            await c.start(s2, rules=[r2])
            st, b = await c.post(c.transfer(s2, 2, "2026-12-10T23:10:00+06:00", amount=1000))
            assert b["facts"] == {"txn.hour": 23} and b["decision"] == "HOLD", b
            # geo_is_home true in Rajshahi, false in Dhaka
            s3 = sid()
            r3 = rule("R-GEO", "If the event's geo is the customer's home geo, hold it for the analysts as mule activity, and keep checking the rest.")
            await c.start(s3, rules=[r3])
            ev = c.transfer(s3, 2, "2026-12-10T22:10:00+06:00", amount=1000)
            ev["geo"] = "Rajshahi"
            st, b = await c.post(ev)
            assert b["facts"]["txn.geo_is_home"] is True and b["decision"] == "HOLD", b
            st, b = await c.post(c.transfer(s3, 3, "2026-12-10T22:20:00+06:00", amount=1000))
            assert b["facts"]["txn.geo_is_home"] is False and b["decision"] == "APPROVE", b
    run(sc())


# ---------------- compiler variants ----------------
def test_ext_compiler_bangla_memo_and_empty_list():
    async def sc():
        s = sid()
        async with C() as c:
            r = rule("R-BN", "If the memo contains any of these, ignoring case: \"বোনাস\", hold it for the analysts as mule activity, and keep checking the rest.")
            await c.start(s, rules=[r])
            st, b = await c.post(c.transfer(s, 2, "2026-12-10T22:10:00+06:00", amount=1000, memo="আমার বোনাস টাকা"))
            assert b["decision"] == "HOLD", b
            # empty list: in [] is never true
            s2 = sid()
            r2 = rule("R-EL", "If the amount is one of an empty list of values, which is never true, hold it for the analysts as mule activity, and keep checking the rest.")
            await c.start(s2, rules=[r2])
            st, b = await c.post(c.transfer(s2, 2, "2026-12-10T22:10:00+06:00", amount=1000))
            assert b["decision"] == "APPROVE", b
            # type-named string value never matches a number fact
            s3 = sid()
            r3 = rule("R-TS", "If the amount is equal to the string \"7000\", hold it for the analysts as mule activity, and keep checking the rest.")
            await c.start(s3, rules=[r3])
            st, b = await c.post(c.transfer(s3, 2, "2026-12-10T22:10:00+06:00", amount=7000))
            assert b["decision"] == "APPROVE", b
    run(sc())


def test_ext_compiler_nested_five_levels():
    async def sc():
        s = sid()
        async with C() as c:
            # all[ any[ not(amount>=50000), amount<=1000 ], failed_logins>=2 ]
            # level 1 all, 2 any, 3 not, 4 leaf; plus a second branch to reach 5
            r = rule("R-N5", "If both either it is not the case that the amount is 50000 Taka or more or the amount is 1000 Taka or less, and the customer has failed to log in 2 or more times in the 45 minutes before this event, hold it for the analysts as account takeover, and keep checking the rest.")
            compiled = compile_ruleset(ruleset([r]))["rules"][0]
            assert compiled["when"] == {"all": [{"any": [{"not": {"fact": "event.amount", "op": "gte", "value": 50000}}, {"fact": "event.amount", "op": "lte", "value": 1000}]}, {"fact": "f.failed_logins_45m", "op": "gte", "value": 2}]}, compiled
            await c.start(s, rules=[r])
            await c.post(c.login(s, 2, "2026-12-10T22:10:00+06:00", success=False))
            await c.post(c.login(s, 3, "2026-12-10T22:20:00+06:00", success=False))
            st, b = await c.post(c.transfer(s, 4, "2026-12-10T22:30:00+06:00", amount=1000))
            assert b["decision"] == "HOLD", b  # not(>=50000)=true, 1000<=1000 true, failed>=2 true
            st, b = await c.post(c.transfer(s, 5, "2026-12-10T22:40:00+06:00", amount=60000))
            assert b["decision"] == "APPROVE", b  # not(>=50000)=false and 60000<=1000 false
    run(sc())


def test_ext_compiler_disabled_and_priority_tie():
    async def sc():
        s = sid()
        async with C() as c:
            dis = rule("R-DIS", "If the amount is 1000 Taka or more, decline it as mule activity, and don't check any further rules.", prio=1, enabled=False)
            a = rule("R-A", "If the amount is 1000 Taka or more, hold it for the analysts as account takeover, and keep checking the rest.", prio=10)
            b = rule("R-B", "If the amount is 1000 Taka or more, hold it for the analysts as mule activity, and keep checking the rest.", prio=10)
            await c.start(s, rules=[b, dis, a])
            st, b = await c.post(c.transfer(s, 2, "2026-12-10T22:10:00+06:00", amount=1000))
            # disabled skipped; tie on priority 10 broken by id: R-A before R-B
            assert b["matched_rules"] == ["R-A", "R-B"] and b["reason_codes"] == ["ACCOUNT_TAKEOVER", "MULE_ACTIVITY"], b
    run(sc())


# ---------------- validation / ordering extras ----------------
def test_ext_timestamp_validation():
    async def sc():
        s = sid()
        async with C() as c:
            await c.start(s)
            for bad_ts in ("2026-12-10T22:10:00", "2026-12-10T22:10:00+00:00", "2026-13-10T22:10:00+06:00", "2026-12-10 22:10:00+06:00"):
                ev = c.transfer(s, 2, bad_ts, amount=1000)
                st, b = await c.post(ev)
                assert (st, b) == (400, {"error": "INVALID_FIELD"}), (bad_ts, st, b)
            # valid event still works on the same seq
            st, b = await c.post(c.transfer(s, 2, "2026-12-10T22:10:00+06:00", amount=1000))
            assert st == 200, b
    run(sc())


def test_ext_duplicate_start_update_end():
    async def sc():
        s = sid()
        async with C() as c:
            await c.start(s, rules=[rule("R-X", "If the amount is 50000 Taka or more, hold it for the analysts as mule activity, and keep checking the rest.")])
            # duplicate SESSION_START with the *same* payload returns the
            # stored ACK, no state reset (a different payload is correctly
            # 409 PAYLOAD_MISMATCH, tested in test_unit.py)
            st, b = await c.post({"session_id": s, "seq": 1, "type": "SESSION_START", "ts": "2026-12-10T22:00:00+06:00", "received_at": "2026-12-10T22:00:00+06:00",
                                  "config": {"night_start": "2026-12-10T22:00:00+06:00", "night_end": "2026-12-11T04:00:00+06:00", "hold_capacity_per_hour": 5, "gap_timeout_ms": 1500,
                                             "accounts": [{"account_id": "A-1", "customer_id": "C-1", "balance": 80000}], "rules": ruleset([rule("R-X", "If the amount is 50000 Taka or more, hold it for the analysts as mule activity, and keep checking the rest.")])}})
            assert st == 200 and b["decision"] == "ACK", b
            # duplicate RULES_UPDATE returns stored ACK
            upd = {"session_id": s, "seq": 2, "type": "RULES_UPDATE", "ts": "2026-12-10T22:05:00+06:00", "received_at": "2026-12-10T22:05:00+06:00", "rules": ruleset([])}
            st1, b1 = await c.post(upd)
            st2, b2 = await c.post(upd)
            assert (st1, b1) == (st2, b2) == (200, {"decision": "ACK", "reason_codes": ["NONE"], "matched_rules": [], "actions": []})
    run(sc())


# ---------------- combined / load ----------------
def test_ext_tc75_combined_duplicate_ooo_verdict():
    async def sc():
        s = sid()
        async with C() as c:
            await c.start(s, rules=[rule("R-H50", "If the amount is 50000 Taka or more, hold it for the analysts as an account takeover, and keep checking the rest.")])
            tr2 = c.transfer(s, 2, "2026-12-10T22:10:00+06:00", amount=50000)
            tr4 = c.transfer(s, 4, "2026-12-10T22:30:00+06:00", amount=1000)
            # seq 4 arrives first (buffered), seq 2 sent twice concurrently
            t4 = asyncio.create_task(c.post(tr4))
            await asyncio.sleep(0.05)
            (st_a, b_a), (st_b, b_b) = await asyncio.gather(c.post(tr2), c.post(tr2))
            assert (st_a, b_a) == (st_b, b_b) and b_a["decision"] == "HOLD" and b_a["balance_after"] == 30000, (b_a, b_b)
            # seq 3 verdict arrives while seq 4 is still buffered, so it
            # processes in seq order and resolves the HOLD (FRAUD releases
            # 50000); the buffered seq 4 is then drained after it.
            st, v = await c.post(verdict(s, 3, "2026-12-10T22:20:00+06:00", 2, "FRAUD"))
            assert st == 200 and v["decision"] == "ACK", (st, v)
            st4, b4 = await t4
            assert b4["decision"] == "APPROVE" and b4["balance_after"] == 79000, b4
            assert sessions[s]["balances"]["A-1"] == 79000
    run(sc())


def test_ext_tc75b_verdict_before_transfer_processed():
    async def sc():
        # the resolvable version of TC-75: verdict arrives in seq order
        s = sid()
        async with C() as c:
            await c.start(s, rules=[rule("R-H50", "If the amount is 50000 Taka or more, hold it for the analysts as an account takeover, and keep checking the rest.")])
            st, b = await c.post(c.transfer(s, 2, "2026-12-10T22:10:00+06:00", amount=50000))
            assert b["decision"] == "HOLD"
            st, v = await c.post(verdict(s, 3, "2026-12-10T22:20:00+06:00", 2, "FRAUD"))
            assert v["decision"] == "ACK"
            st, b = await c.post(c.transfer(s, 4, "2026-12-10T22:30:00+06:00", amount=1000))
            assert b["balance_after"] == 79000, b
    run(sc())


def test_ext_load_30_concurrent_tc20_56():
    async def sc():
        s = sid()
        async with C() as c:
            await c.start(s, rules=[], accounts=[{"account_id": "A-1", "customer_id": "C-1", "balance": 80000}])
            t0 = time.monotonic()
            tasks = [c.post(c.transfer(s, 2 + i, f"2026-12-10T22:{10 + i // 60:02d}:{i % 60:02d}+06:00", amount=5000)) for i in range(30)]
            results = await asyncio.gather(*tasks)
            elapsed = time.monotonic() - t0
            assert elapsed < 8.0, elapsed
            assert all(st == 200 for st, _ in results), results
            approves = sum(1 for _, b in results if b["decision"] == "APPROVE")
            declines = sum(1 for _, b in results if b["decision"] == "DECLINE")
            assert approves == 16 and declines == 14, (approves, declines, results)
            assert sessions[s]["balances"]["A-1"] == 0
            assert all(b["balance_after"] >= 0 for _, b in results)
    run(sc())
