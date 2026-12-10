"""Second extended batch: TC-58 (422 keeps old ruleset), TC-35 (unknown
feature), event-type/rail/segment rules, cp_senders/senders_to_cp, more
mins_since, same-timestamp history. Run with the rest of tests/.
"""
import asyncio, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_unit import C, sid, rule, ruleset, CUST, run, sessions  # noqa: E402
from test_extended import card, cash, bill, verdict  # noqa: E402


def test_ext2_422_rules_update_keeps_old_ruleset_tc58():
    async def sc():
        s = sid()
        async with C() as c:
            await c.start(s, rules=[rule("R-H50", "If the amount is 50000 Taka or more, hold it for the analysts as an account takeover, and keep checking the rest.")])
            bad = {"session_id": s, "seq": 2, "type": "RULES_UPDATE", "ts": "2026-12-10T22:05:00+06:00", "received_at": "2026-12-10T22:05:00+06:00",
                   "rules": ruleset([rule("R-BAD", "Blah blah gibberish with no meaning at all.")])}
            st1, b1 = await c.post(bad)
            assert (st1, b1) == (422, {"error": "COMPILATION_FAILED"}), (st1, b1)
            st2, b2 = await c.post(bad)
            assert (st2, b2) == (422, {"error": "COMPILATION_FAILED"}), (st2, b2)
            # previous ruleset still in force for later events
            st, b = await c.post(c.transfer(s, 3, "2026-12-10T22:10:00+06:00", amount=50000))
            assert b["decision"] == "HOLD" and b["matched_rules"] == ["R-H50"], b
    run(sc())


def test_ext2_unknown_feature_is_missing_tc35():
    async def sc():
        s = sid()
        async with C() as c:
            r = rule("R-U", "If the risk score is 5 or more, hold it for the analysts as mule activity, and keep checking the rest.")
            await c.start(s, rules=[r])
            st, b = await c.post(c.transfer(s, 2, "2026-12-10T22:10:00+06:00", amount=1000))
            # unknown keyword = missing fact -> leaf false, NOT a 422
            assert b["decision"] == "APPROVE" and st == 200, b
            # NOT over the same unknown fact -> true
            s2 = sid()
            r2 = rule("R-U2", "If it is not the case that the risk score is 5 or more, hold it for the analysts as mule activity, and keep checking the rest.")
            await c.start(s2, rules=[r2])
            st, b = await c.post(c.transfer(s2, 2, "2026-12-10T22:10:00+06:00", amount=1000))
            assert b["decision"] == "HOLD", b
    run(sc())


def test_ext2_event_type_rail_segment_age():
    async def sc():
        s = sid()
        async with C() as c:
            r = rule("R-T", "If it's a transfer, hold it for the analysts as mule activity, and keep checking the rest.")
            await c.start(s, rules=[r])
            st, b = await c.post(c.transfer(s, 2, "2026-12-10T22:10:00+06:00", amount=1000))
            assert b["decision"] == "HOLD", b
            st, b = await c.post(card(s, 3, "2026-12-10T22:20:00+06:00", 500))
            assert b["decision"] == "APPROVE", b
            # rail + segment + age band
            s2 = sid()
            r2 = rule("R-R", "If the transfer was sent by RTGS, hold it for the analysts as mule activity, and keep checking the rest.")
            await c.start(s2, rules=[r2])
            st, b = await c.post(c.transfer(s2, 2, "2026-12-10T22:10:00+06:00", amount=1000, rail="RTGS"))
            assert b["decision"] == "HOLD", b
            st, b = await c.post(c.transfer(s2, 3, "2026-12-10T22:20:00+06:00", amount=1000, rail="NPSB"))
            assert b["decision"] == "APPROVE", b
            s3 = sid()
            r3 = rule("R-S", "If the customer is an elderly customer, hold it for the analysts as social engineering scam, and keep checking the rest.")
            await c.start(s3, rules=[r3])
            cust_e = dict(CUST, segment="ELDERLY", age_band="60+")
            st, b = await c.post(c.transfer(s3, 2, "2026-12-10T22:10:00+06:00", amount=1000, cust=cust_e))
            assert b["decision"] == "HOLD", b
    run(sc())


def test_ext2_cp_senders_and_senders_to_cp():
    async def sc():
        s = sid()
        async with C() as c:
            # cp_senders_30m includes the current event
            r = rule("R-CP", "If the number of different senders to this payee in the 30 minutes before this event is 2 or more, hold it for the analysts as mule activity, and keep checking the rest.")
            await c.start(s, rules=[r], accounts=[{"account_id": "A-1", "customer_id": "C-1", "balance": 80000},
                                                   {"account_id": "A-2", "customer_id": "C-2", "balance": 80000}])
            cp = {"account_id": "X-9", "bank": "B", "name": "X", "first_seen": None}
            await c.post(c.transfer(s, 2, "2026-12-10T22:10:00+06:00", amount=1000, cp=cp))
            ev = c.transfer(s, 3, "2026-12-10T22:20:00+06:00", amount=1000, acct="A-2", cust=dict(CUST, id="C-2"), cp=cp)
            st, b = await c.post(ev)
            # current event counts: distinct senders {A-1, A-2} = 2 -> HOLD
            assert b["facts"]["f.cp_senders_30m"] == 2 and b["decision"] == "HOLD", b
    run(sc())


def test_ext2_mins_since_reset_and_device_change():
    async def sc():
        s = sid()
        async with C() as c:
            r = rule("R-MR", "If the minutes since the latest password reset is 10 or less, hold it for the analysts as mule activity, and keep checking the rest.")
            await c.start(s, rules=[r])
            await c.post({"session_id": s, "seq": 2, "type": "PASSWORD_RESET", "ts": "2026-12-10T22:10:00+06:00", "received_at": "2026-12-10T22:10:00+06:00", "customer": CUST, "device_id": "D-1", "method": "SMS_OTP"})
            st, b = await c.post(c.transfer(s, 3, "2026-12-10T22:18:00+06:00", amount=1000))
            assert b["facts"]["f.mins_since_reset"] == 8 and b["decision"] == "HOLD", b
            s2 = sid()
            r2 = rule("R-MD", "If the minutes since the latest device change is 10 or less, hold it for the analysts as mule activity, and keep checking the rest.")
            await c.start(s2, rules=[r2])
            await c.post({"session_id": s2, "seq": 2, "type": "DEVICE_CHANGE", "ts": "2026-12-10T22:10:00+06:00", "received_at": "2026-12-10T22:10:00+06:00", "customer": CUST, "old_device_id": "D-1", "new_device_id": "D-2"})
            st, b = await c.post(c.transfer(s2, 3, "2026-12-10T22:19:00+06:00", amount=1000))
            assert b["facts"]["f.mins_since_device_change"] == 9 and b["decision"] == "HOLD", b
            # missing: no device change ever -> null
            s3 = sid()
            await c.start(s3, rules=[r2])
            st, b = await c.post(c.transfer(s3, 2, "2026-12-10T22:10:00+06:00", amount=1000))
            assert b["facts"]["f.mins_since_device_change"] is None and b["decision"] == "APPROVE", b
    run(sc())


def test_ext2_same_timestamp_history_tc64():
    async def sc():
        # PS 7.2 says ts is strictly increasing with seq, so this is a
        # robustness case, not a spec-required one: two events share a ts.
        s = sid()
        async with C() as c:
            r = rule("R-OC", "If the account has already sent 1 or more outgoing payments in the 10 minutes before this one, hold it for the analysts as mule activity, and keep checking the rest.")
            await c.start(s, rules=[r])
            await c.post(c.transfer(s, 2, "2026-12-10T22:10:00+06:00", amount=1000))
            st, b = await c.post(c.transfer(s, 3, "2026-12-10T22:10:00+06:00", amount=1000))
            assert b["facts"]["f.out_count_10m"] == 1 and b["decision"] == "HOLD", b
    run(sc())


def test_ext2_out_count_25_and_out_sum_90():
    async def sc():
        s = sid()
        async with C() as c:
            r = rule("R-O25", "If the account has already sent 2 or more outgoing payments in the 25 minutes before this event, hold it for the analysts as mule activity, and keep checking the rest.")
            await c.start(s, rules=[r])
            await c.post(c.transfer(s, 2, "2026-12-10T22:10:00+06:00", amount=1000))
            await c.post(bill(s, 3, "2026-12-10T22:20:00+06:00", 500))
            st, b = await c.post(c.transfer(s, 4, "2026-12-10T22:30:00+06:00", amount=1000))
            assert b["facts"]["f.out_count_25m"] == 2 and b["decision"] == "HOLD", b
            s2 = sid()
            r2 = rule("R-OS90", "If the total amount of outgoing payments in the 90 minutes before this event is 30000 Taka or more, hold it for the analysts as mule activity, and keep checking the rest.")
            await c.start(s2, rules=[r2])
            await c.post(c.transfer(s2, 2, "2026-12-10T22:10:00+06:00", amount=20000))
            st, b = await c.post(c.transfer(s2, 3, "2026-12-10T22:20:00+06:00", amount=1000))
            assert b["facts"]["f.out_sum_90m"] == 20000 and b["decision"] == "APPROVE", b
    run(sc())
