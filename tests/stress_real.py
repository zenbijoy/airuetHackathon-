"""Real-server stress test (self-contained): starts a single-worker uvicorn
on 127.0.0.1:8124, then runs, over real HTTP:
  1. the full Night 0 replay (all 7 deliveries, field-by-field vs expected),
  2. 30 concurrent transfers to one account (16 APPROVE / 14 DECLINE,
     final balance 0, no overdraft),
  3. mixed traffic: 3 concurrent nights, each with an out-of-order pair,
     a duplicate, a HOLD + FRAUD verdict release + a later LEGIT verdict
     on the already-resolved hold (no further effect), checking balances.
Every response must arrive within 8 s (the grader timeout).
Usage: .venv/bin/python tests/stress_real.py
"""
import asyncio, json, subprocess, sys, time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import httpx  # noqa: E402

BASE = "http://127.0.0.1:8124"
PORT = 8124
NIGHT0 = Path.home() / "workspace" / "user" / "files" / "Night_Watch_Night_0_3_ir45.json"
CUST = {"id": "C-1", "segment": "SALARIED", "age_band": "26-35",
        "account_age_days": 1460, "last_active_days": 1,
        "avg_monthly_out": 30000, "home_geo": "Rajshahi"}
HOLD50 = {"id": "R-H50", "priority": 10, "enabled": True,
          "text": "If the amount is 50000 Taka or more, hold it for the analysts as an account takeover, and keep checking the rest."}
latencies = []


def timed(coro_fn):
    async def wrap(*a, **kw):
        t0 = time.monotonic()
        r = await coro_fn(*a, **kw)
        latencies.append(time.monotonic() - t0)
        return r
    return wrap


def compare(seq, got_status, got_body, exp_status, exp_body):
    errs = []
    if got_status != exp_status:
        errs.append(f"status {got_status} != {exp_status}")
    if isinstance(exp_body, dict):
        for k, v in exp_body.items():
            if k not in got_body:
                errs.append(f"missing field {k}")
            elif got_body[k] != v:
                errs.append(f"{k}: got {got_body[k]!r} != expected {v!r}")
        for k in got_body:
            if k not in exp_body:
                errs.append(f"unexpected field {k}={got_body[k]!r}")
    return errs


def start_ev(s, rules):
    return {"session_id": s, "seq": 1, "type": "SESSION_START",
            "ts": "2026-12-10T22:00:00+06:00", "received_at": "2026-12-10T22:00:00+06:00",
            "config": {"night_start": "2026-12-10T22:00:00+06:00",
                       "night_end": "2026-12-11T04:00:00+06:00",
                       "hold_capacity_per_hour": 5, "gap_timeout_ms": 1500,
                       "accounts": [{"account_id": "A-1", "customer_id": "C-1", "balance": 80000}],
                       "rules": {"version": "R-1", "default": {"decision": "APPROVE", "reason": "NONE"},
                                 "rules": rules}}}


def transfer(s, seq, ts, amount, memo=None):
    ev = {"session_id": s, "seq": seq, "type": "TRANSFER", "ts": ts, "received_at": ts,
          "customer": CUST, "account_id": "A-1", "amount": amount, "rail": "NPSB",
          "device_id": "D-1", "geo": "Dhaka",
          "counterparty": {"account_id": "X-1", "bank": "B", "name": "X", "first_seen": None}}
    if memo is not None:
        ev["memo"] = memo
    return ev


async def phase_night0(c):
    data = json.loads(NIGHT0.read_text())
    deliveries = data["deliveries"]
    by_seq = {d["event"]["seq"]: d for d in deliveries}
    order = [d["event"]["seq"] for d in deliveries if d.get("wave") != "ooo"]
    ooo = data["waves"][0]["order"]
    idx = order.index(5)
    order = order[:idx] + ooo + order[idx:]
    results = {}

    async def send(seq):
        t0 = time.monotonic()
        r = await c.post("/decide", json=by_seq[seq]["event"])
        latencies.append(time.monotonic() - t0)
        results[seq] = (r.status_code, r.json())

    i = 0
    while i < len(order):
        if order[i:i + 2] == ooo:
            await asyncio.gather(send(ooo[0]), send(ooo[1]))
            i += 2
        else:
            await send(order[i])
            i += 1
    passed = 0
    for d in deliveries:
        seq = d["event"]["seq"]
        errs = compare(seq, *results[seq], d["status"], d["body"])
        if errs:
            print(f"  Night0 seq {seq}: FAIL {errs} got={results[seq][1]}")
        else:
            passed += 1
    print(f"  Night 0 over HTTP: {passed}/{len(deliveries)} passed")
    return passed == len(deliveries)


async def phase_load(c):
    s = "S-STRESS-LOAD"
    r = await c.post("/decide", json=start_ev(s, []))
    assert r.status_code == 200, r.json()

    async def tr(i):
        t0 = time.monotonic()
        ts = "2026-12-10T22:%02d:%02d+06:00" % (10 + i // 60, i % 60)
        r = await c.post("/decide", json=transfer(s, 2 + i, ts, 5000))
        latencies.append(time.monotonic() - t0)
        return r.status_code, r.json()

    t0 = time.monotonic()
    res = await asyncio.gather(*[tr(i) for i in range(30)])
    el = time.monotonic() - t0
    approves = sum(1 for _, b in res if b.get("decision") == "APPROVE")
    declines = sum(1 for _, b in res if b.get("decision") == "DECLINE")
    print(f"  30 concurrent: total {el:.2f}s approve={approves} decline={declines}")
    assert approves == 16 and declines == 14, res
    t0 = time.monotonic()
    r = await c.post("/decide", json=transfer(s, 32, "2026-12-10T22:45:00+06:00", 1))
    latencies.append(time.monotonic() - t0)
    assert r.json()["balance_after"] == 0, r.json()
    print("  30 concurrent: PASS (final balance 0, no overdraft)")
    return True


async def one_mixed_night(c, s):
    r = await c.post("/decide", json=start_ev(s, [HOLD50]))
    assert r.status_code == 200, r.json()

    async def post(ev):
        t0 = time.monotonic()
        r = await c.post("/decide", json=ev)
        latencies.append(time.monotonic() - t0)
        return r.status_code, r.json()

    st, b = await post(transfer(s, 2, "2026-12-10T22:05:00+06:00", 60000))
    assert b["decision"] == "HOLD" and b["balance_after"] == 20000, b
    st, b = await post(transfer(s, 3, "2026-12-10T22:10:00+06:00", 1000))
    assert b["decision"] == "APPROVE" and b["balance_after"] == 19000, b
    # duplicate of seq 3 returns the exact first response
    st, b2 = await post(transfer(s, 3, "2026-12-10T22:10:00+06:00", 1000))
    assert b2 == b, (b, b2)
    # FRAUD verdict releases the hold
    v = {"session_id": s, "seq": 4, "type": "ANALYST_VERDICT", "ts": "2026-12-10T22:15:00+06:00",
         "received_at": "2026-12-10T22:15:00+06:00", "ref_seq": 2, "verdict": "FRAUD"}
    st, b = await post(v)
    assert b["decision"] == "ACK", b
    st, b = await post(transfer(s, 5, "2026-12-10T22:20:00+06:00", 1000))
    assert b["balance_after"] == 78000, b  # 80000 - 1000 - 1000, hold released
    # out-of-order pair: seq 7 (verdict) sent before seq 6 (transfer)
    ev6 = transfer(s, 6, "2026-12-10T22:25:00+06:00", 5000)
    v7 = {"session_id": s, "seq": 7, "type": "ANALYST_VERDICT", "ts": "2026-12-10T22:30:00+06:00",
          "received_at": "2026-12-10T22:30:00+06:00", "ref_seq": 2, "verdict": "LEGIT"}
    (st6, b6), (st7, b7) = await asyncio.gather(post(ev6), post(v7))
    assert b6["balance_after"] == 73000, b6
    assert b7["decision"] == "ACK", b7  # hold already resolved: no effect
    return True


async def phase_mixed(c):
    await asyncio.gather(*[one_mixed_night(c, f"S-STRESS-MIX{i}") for i in range(3)])
    print("  3 concurrent mixed nights (ooo + duplicate + verdict): PASS")
    return True


async def main():
    proc = subprocess.Popen(
        [str(ROOT / ".venv" / "bin" / "uvicorn"), "app.main:app",
         "--host", "127.0.0.1", "--port", str(PORT), "--workers", "1"],
        cwd=str(ROOT), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        async with httpx.AsyncClient(base_url=BASE, timeout=10, trust_env=False) as c:
            for _ in range(40):
                try:
                    r = await c.get("/health")
                    if r.status_code == 200:
                        break
                except Exception:
                    pass
                await asyncio.sleep(0.5)
            else:
                print("server did not start"); return 1
            print("health:", r.json())
            ok1 = await phase_night0(c)
            ok2 = await phase_load(c)
            ok3 = await phase_mixed(c)
            mx = max(latencies) if latencies else 0
            print(f"max per-request latency: {mx:.2f}s over {len(latencies)} requests "
                  f"(limit 8s)")
            ok = ok1 and ok2 and ok3 and mx < 8
            print("STRESS REAL:", "PASS" if ok else "FAIL")
            return 0 if ok else 1
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
