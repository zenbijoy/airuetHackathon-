"""Night 0 replay: sends deliveries in grader send order and compares
every status and body field-by-field with the expected answers.
Run: .venv/bin/python tests/test_night0_replay.py
"""
import asyncio, json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import httpx
from app.main import app

NIGHT0 = Path(__file__).resolve().parents[1].parent / "user" / "files" / "Night_Watch_Night_0_3_ir45.json"
# fallback: workspace/user/files/...
if not NIGHT0.exists():
    NIGHT0 = Path.home() / "workspace" / "user" / "files" / "Night_Watch_Night_0_3_ir45.json"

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

async def main():
    data = json.loads(NIGHT0.read_text())
    deliveries = data["deliveries"]
    by_seq = {d["event"]["seq"]: d for d in deliveries}
    # grader send order: seq waves in order, ooo wave in its listed order [4,3]
    order = []
    for d in deliveries:
        if d.get("wave") == "ooo":
            continue
        order.append(d["event"]["seq"])
    # insert ooo block where seq 3 would have been (after seq 2, before seq 5)
    ooo = data["waves"][0]["order"]  # [4, 3]
    idx = order.index(5)
    order = order[:idx] + ooo + order[idx:]
    print("send order:", order)
    transport = httpx.ASGITransport(app=app)
    results = {}
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        async def send(seq):
            d = by_seq[seq]
            r = await client.post("/decide", json=d["event"])
            results[seq] = (r.status_code, r.json())
        # send sequentially except the ooo pair, which must be concurrent
        i = 0
        while i < len(order):
            if order[i:i+2] == ooo:
                await asyncio.gather(send(ooo[0]), send(ooo[1]))
                i += 2
            else:
                await send(order[i])
                i += 1
    passed = 0
    for d in deliveries:
        seq = d["event"]["seq"]
        st, body = results[seq]
        errs = compare(seq, st, body, d["status"], d["body"])
        if errs:
            print(f"seq {seq}: FAIL")
            for e in errs:
                print("   ", e)
            print("    got:", body)
        else:
            print(f"seq {seq}: PASS")
            passed += 1
    print(f"\nNight 0 replay: {passed}/{len(deliveries)} passed")
    return 0 if passed == len(deliveries) else 1

if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
