"""Real-server load test (TC-20/56): start uvicorn single worker on 8123,
then run this script. 30 concurrent transfers to one account: exactly 16
APPROVE / 14 DECLINE, final balance 0, every response < 8 s.
Usage: .venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8123 --workers 1
       .venv/bin/python tests/test_load_real.py
"""
import asyncio
import time

import httpx

BASE = "http://127.0.0.1:8123"
CUST = {"id": "C-1", "segment": "SALARIED", "age_band": "26-35",
        "account_age_days": 1460, "last_active_days": 1,
        "avg_monthly_out": 30000, "home_geo": "Rajshahi"}


async def main():
    # trust_env=False: the sandbox's proxy env vars break httpx's URLPattern
    # parsing for localhost; we connect directly to the local server.
    async with httpx.AsyncClient(base_url=BASE, timeout=10, trust_env=False) as c:
        r = await c.get("/health")
        print("health", r.status_code, r.json())
        assert r.status_code == 200
        s = "S-LOAD"
        ev = {"session_id": s, "seq": 1, "type": "SESSION_START",
              "ts": "2026-12-10T22:00:00+06:00", "received_at": "2026-12-10T22:00:00+06:00",
              "config": {"night_start": "2026-12-10T22:00:00+06:00",
                         "night_end": "2026-12-11T04:00:00+06:00",
                         "hold_capacity_per_hour": 5, "gap_timeout_ms": 1500,
                         "accounts": [{"account_id": "A-1", "customer_id": "C-1", "balance": 80000}],
                         "rules": {"version": "R-1",
                                   "default": {"decision": "APPROVE", "reason": "NONE"},
                                   "rules": []}}}
        r = await c.post("/decide", json=ev)
        print("start", r.status_code, r.json())
        assert r.status_code == 200

        async def tr(i):
            t0 = time.monotonic()
            ts = "2026-12-10T22:%02d:%02d+06:00" % (10 + i // 60, i % 60)
            e = {"session_id": s, "seq": 2 + i, "type": "TRANSFER", "ts": ts,
                 "received_at": ts, "customer": CUST, "account_id": "A-1",
                 "amount": 5000, "rail": "NPSB", "device_id": "D-1", "geo": "Dhaka",
                 "counterparty": {"account_id": "X-1", "bank": "B", "name": "X",
                                  "first_seen": None}}
            r = await c.post("/decide", json=e)
            return r.status_code, r.json(), time.monotonic() - t0

        t0 = time.monotonic()
        res = await asyncio.gather(*[tr(i) for i in range(30)])
        el = time.monotonic() - t0
        approves = sum(1 for _, b, _ in res if b.get("decision") == "APPROVE")
        declines = sum(1 for _, b, _ in res if b.get("decision") == "DECLINE")
        mx = max(t for _, _, t in res)
        print("30 concurrent: total %.2fs max-per-request %.2fs approve=%d decline=%d statuses=%s"
              % (el, mx, approves, declines, sorted({st for st, _, _ in res})))
        assert el < 8 and mx < 8 and approves == 16 and declines == 14
        e = {"session_id": s, "seq": 32, "type": "TRANSFER",
             "ts": "2026-12-10T22:45:00+06:00", "received_at": "2026-12-10T22:45:00+06:00",
             "customer": CUST, "account_id": "A-1", "amount": 1, "rail": "NPSB",
             "device_id": "D-1", "geo": "Dhaka",
             "counterparty": {"account_id": "X-1", "bank": "B", "name": "X", "first_seen": None}}
        r = await c.post("/decide", json=e)
        print("final check", r.json())
        assert r.json()["balance_after"] == 0
        print("LOAD TEST PASS")


if __name__ == "__main__":
    asyncio.run(main())
