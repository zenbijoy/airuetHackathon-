"""Night Watch service: GET /health, POST /decide. Single worker, in-memory."""
import asyncio, copy, hashlib, json, re
from datetime import datetime
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from .compiler import compile_ruleset, compile_rule, collect_facts, eval_condition, CompileError, _MISSING
from .features import get_fact, parse_ts, MISSING, OUT_TYPES

app = FastAPI()
MONEY_IN = ("SALARY_CREDIT", "REMITTANCE_IN")
MONEY_OUT = OUT_TYPES
ALL_TYPES = {"ANALYST_VERDICT","BENEFICIARY_ADD","BILL_PAY","CARD_TXN","DEVICE_CHANGE",
             "LOGIN","MFS_CASHOUT","PASSWORD_RESET","REMITTANCE_IN","RULES_UPDATE",
             "SALARY_CREDIT","SESSION_END","SESSION_START","SIM_SWAP","TRANSFER"}
SEGMENTS = {"STUDENT","SALARIED","BUSINESS","ELDERLY","EXPAT_FAMILY","GENERAL"}
AGE_BANDS = {"18-25","26-35","36-45","46-59","60+"}
RAILS = {"NPSB","BEFTN","RTGS","INTERNAL"}

sessions = {}          # session_id -> state dict
sessions_lock = asyncio.Lock()

def err(status, code):
    return JSONResponse(status_code=status, content={"error": code})

def ack():
    return {"decision": "ACK", "reason_codes": ["NONE"], "matched_rules": [], "actions": []}

def canon(payload):
    p = {k: v for k, v in payload.items() if k != "received_at"}
    return json.dumps(p, sort_keys=True, separators=(",", ":"), ensure_ascii=False)

def payload_hash(payload):
    return hashlib.sha256(canon(payload).encode()).hexdigest()

def new_session():
    return {
        "config": None, "accounts": {}, "balances": {}, "ruleset": None,
        "default": {"decision": "APPROVE", "reason": "NONE"},
        "expected_seq": 1, "buffer": {}, "responses": {}, "hashes": {},
        "given_up": set(), "history": [], "holds": {}, "holds_per_hour": {},
        "frozen": set(), "confirmed_fraud": set(), "closed": False,
        "lock": asyncio.Lock(), "advance": asyncio.Event(),
        "gap_deadline": None,
    }

# ---------------- validation ----------------
def _is_int(v):
    return isinstance(v, int) and not isinstance(v, bool)

def _valid_ts(v):
    # PS 7.2: timestamps are always YYYY-MM-DDTHH:MM:SS+06:00 (whole seconds,
    # Bangladesh time). A naive timestamp or a different offset is
    # INVALID_FIELD (TC-05), not "use the server time".
    if not isinstance(v, str):
        return False
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\+06:00", v):
        return False
    try:
        datetime.fromisoformat(v)
        return True
    except Exception:
        return False

def _check_customer(c):
    if not isinstance(c, dict):
        return "INVALID_FIELD"
    req = {"id": str, "segment": str, "age_band": str, "account_age_days": int,
           "last_active_days": int, "avg_monthly_out": int, "home_geo": str}
    for k, t in req.items():
        if k not in c or c[k] is None:
            return "MISSING_FIELD"
        if t is int and not _is_int(c[k]):
            return "INVALID_FIELD"
        if t is str and not isinstance(c[k], str):
            return "INVALID_FIELD"
    if c["segment"] not in SEGMENTS or c["age_band"] not in AGE_BANDS:
        return "INVALID_FIELD"
    if c["account_age_days"] < 0 or c["last_active_days"] < 0 or c["avg_monthly_out"] < 0:
        return "INVALID_FIELD"
    return None

def _check_block(b, fields):
    if not isinstance(b, dict):
        return "INVALID_FIELD"
    for k in fields:
        if k not in b:
            return "MISSING_FIELD"
        if b[k] is None and k != "first_seen":
            return "MISSING_FIELD"
    return None

def validate_event(ev, session):
    """Return error code string or None. session may be None (SESSION_START)."""
    t = ev.get("type")
    # per-type required fields
    if t == "SESSION_START":
        cfg = ev.get("config")
        if cfg is None:
            return "MISSING_FIELD"
        if not isinstance(cfg, dict):
            return "INVALID_FIELD"
        for k in ("night_start","night_end","hold_capacity_per_hour","gap_timeout_ms","accounts","rules"):
            if k not in cfg or cfg[k] is None:
                return "MISSING_FIELD"
        if not _valid_ts(cfg["night_start"]) or not _valid_ts(cfg["night_end"]):
            return "INVALID_FIELD"
        if not _is_int(cfg["hold_capacity_per_hour"]) or cfg["hold_capacity_per_hour"] < 0:
            return "INVALID_FIELD"
        if not _is_int(cfg["gap_timeout_ms"]) or cfg["gap_timeout_ms"] <= 0:
            return "INVALID_FIELD"
        if not isinstance(cfg["accounts"], list) or not cfg["accounts"]:
            return "INVALID_FIELD"
        for a in cfg["accounts"]:
            if not isinstance(a, dict):
                return "INVALID_FIELD"
            for k in ("account_id","customer_id","balance"):
                if k not in a or a[k] is None:
                    return "MISSING_FIELD"
            if not isinstance(a["account_id"], str) or not isinstance(a["customer_id"], str):
                return "INVALID_FIELD"
            if not _is_int(a["balance"]) or a["balance"] < 0:
                return "INVALID_FIELD"
        r = cfg["rules"]
        if not isinstance(r, dict):
            return "INVALID_FIELD"
        for k in ("version","default","rules"):
            if k not in r or r[k] is None:
                return "MISSING_FIELD"
        if not isinstance(r["rules"], list):
            return "INVALID_FIELD"
        for rule in r["rules"]:
            if not isinstance(rule, dict):
                return "INVALID_FIELD"
            for k in ("id","priority","enabled","text"):
                if k not in rule or (rule[k] is None and k != "text"):
                    return "MISSING_FIELD"
            if not _is_int(rule["priority"]) or not isinstance(rule["enabled"], bool) or not isinstance(rule["text"], str):
                return "INVALID_FIELD"
        return None
    if t == "RULES_UPDATE":
        if "rules" not in ev or ev["rules"] is None:
            return "MISSING_FIELD"
        if not isinstance(ev["rules"], dict):
            return "INVALID_FIELD"
        return validate_event({"type": "SESSION_START", "config": {"night_start": "2026-12-10T00:00:00+06:00",
            "night_end": "2026-12-10T01:00:00+06:00", "hold_capacity_per_hour": 0, "gap_timeout_ms": 1500,
            "accounts": [{"account_id": "A-X", "customer_id": "C-X", "balance": 0}], "rules": ev["rules"]}}, session) if False else _validate_ruleset(ev["rules"])
    if t in ("SESSION_END",):
        return None
    # types needing customer
    need_customer = {"BENEFICIARY_ADD","BILL_PAY","CARD_TXN","DEVICE_CHANGE",
                     "LOGIN","MFS_CASHOUT","PASSWORD_RESET","REMITTANCE_IN","SALARY_CREDIT",
                     "SIM_SWAP","TRANSFER"}
    if t in need_customer:
        if "customer" not in ev or ev["customer"] is None:
            return "MISSING_FIELD"
        e = _check_customer(ev["customer"])
        if e:
            return e
    # amount-bearing
    if t in ("BILL_PAY","CARD_TXN","MFS_CASHOUT","REMITTANCE_IN","SALARY_CREDIT","TRANSFER"):
        for k in ("account_id","amount"):
            if k not in ev or ev[k] is None:
                return "MISSING_FIELD"
        if not isinstance(ev["account_id"], str):
            return "INVALID_FIELD"
        if not _is_int(ev["amount"]) or ev["amount"] <= 0:
            return "INVALID_FIELD"
    if t == "TRANSFER":
        for k in ("rail","device_id","geo","counterparty"):
            if k not in ev or ev[k] is None:
                return "MISSING_FIELD"
        if ev["rail"] not in RAILS:
            return "INVALID_FIELD"
        e = _check_block(ev["counterparty"], ("account_id","bank","name","first_seen"))
        if e:
            return e
        fs = ev["counterparty"].get("first_seen")
        if fs is not None:
            if not isinstance(fs, str):
                return "INVALID_FIELD"
            try:
                datetime.strptime(fs, "%Y-%m-%d")
            except Exception:
                return "INVALID_FIELD"
    if t == "CARD_TXN":
        for k in ("card_id","merchant","entry_mode"):
            if k not in ev or ev[k] is None:
                return "MISSING_FIELD"
        if ev["entry_mode"] not in ("ONLINE","POS"):
            return "INVALID_FIELD"
        e = _check_block(ev["merchant"], ("id","category","country"))
        if e:
            return e
    if t == "BILL_PAY":
        if "biller_category" not in ev or ev["biller_category"] is None:
            return "MISSING_FIELD"
    if t == "MFS_CASHOUT":
        for k in ("agent_id","geo"):
            if k not in ev or ev[k] is None:
                return "MISSING_FIELD"
    if t == "LOGIN":
        for k in ("device_id","geo","success"):
            if k not in ev or ev[k] is None:
                return "MISSING_FIELD"
        if not isinstance(ev["success"], bool):
            return "INVALID_FIELD"
    if t == "DEVICE_CHANGE":
        for k in ("old_device_id","new_device_id"):
            if k not in ev or ev[k] is None:
                return "MISSING_FIELD"
    if t == "PASSWORD_RESET":
        for k in ("device_id","method"):
            if k not in ev or ev[k] is None:
                return "MISSING_FIELD"
    if t == "BENEFICIARY_ADD":
        if "beneficiary" not in ev or ev["beneficiary"] is None:
            return "MISSING_FIELD"
        e = _check_block(ev["beneficiary"], ("account_id","bank","name"))
        if e:
            return e
    if t == "REMITTANCE_IN":
        if "source_country" not in ev or ev["source_country"] is None:
            return "MISSING_FIELD"
    if t == "SALARY_CREDIT":
        if "source" not in ev or ev["source"] is None:
            return "MISSING_FIELD"
    if t == "ANALYST_VERDICT":
        for k in ("ref_seq","verdict"):
            if k not in ev or ev[k] is None:
                return "MISSING_FIELD"
        if not _is_int(ev["ref_seq"]) or ev["verdict"] not in ("FRAUD","LEGIT"):
            return "INVALID_FIELD"
    # unknown account (only if session known)
    if session is not None and t in ("BILL_PAY","CARD_TXN","MFS_CASHOUT","REMITTANCE_IN","SALARY_CREDIT","TRANSFER"):
        if ev.get("account_id") not in session["accounts"]:
            return "UNKNOWN_ACCOUNT"
        if t == "TRANSFER" and ev.get("rail") == "INTERNAL":
            cp = (ev.get("counterparty") or {}).get("account_id")
            if cp not in session["accounts"]:
                return "UNKNOWN_ACCOUNT"
    return None

def _validate_ruleset(r):
    if not isinstance(r, dict):
        return "INVALID_FIELD"
    for k in ("version","default","rules"):
        if k not in r or r[k] is None:
            return "MISSING_FIELD"
    if not isinstance(r["rules"], list):
        return "INVALID_FIELD"
    for rule in r["rules"]:
        if not isinstance(rule, dict):
            return "INVALID_FIELD"
        for k in ("id","priority","enabled","text"):
            if k not in rule or rule[k] is None:
                return "MISSING_FIELD"
        if not _is_int(rule["priority"]) or not isinstance(rule["enabled"], bool) or not isinstance(rule["text"], str):
            return "INVALID_FIELD"
    d = r.get("default") or {}
    if d.get("decision") not in ("APPROVE","HOLD","DECLINE") or d.get("reason") not in ("ACCOUNT_TAKEOVER","MULE_ACTIVITY","SOCIAL_ENGINEERING_SCAM","CARD_TESTING","DORMANT_REACTIVATION","NONE"):
        return "INVALID_FIELD"
    return None

# ---------------- processing (under session lock, in seq order) ----------------
def process_event(state, ev):
    """Process one event whose seq == expected_seq. Returns (status, body). Stores response, advances."""
    seq = ev["seq"]
    t = ev["type"]
    body = None
    status = 200
    if t == "SESSION_START":
        cfg = ev["config"]
        state["config"] = cfg
        state["accounts"] = {a["account_id"]: a for a in cfg["accounts"]}
        state["balances"] = {a["account_id"]: a["balance"] for a in cfg["accounts"]}
        state["gap_timeout_ms"] = cfg.get("gap_timeout_ms", 1500)
        try:
            compiled = compile_ruleset(cfg["rules"])
            state["ruleset"] = compiled
            state["default"] = compiled["default"]
            body = ack()
        except CompileError:
            state["ruleset"] = {"default": (cfg["rules"].get("default") or {"decision": "APPROVE", "reason": "NONE"}), "rules": []}
            state["default"] = state["ruleset"]["default"]
            status, body = 422, {"error": "COMPILATION_FAILED"}
        _store(state, ev, status, body)
        return status, body
    if t == "RULES_UPDATE":
        try:
            compiled = compile_ruleset(ev["rules"])
            state["ruleset"] = compiled
            state["default"] = compiled["default"]
            body = ack()
        except CompileError:
            status, body = 422, {"error": "COMPILATION_FAILED"}
        _store(state, ev, status, body)
        return status, body
    if t == "SESSION_END":
        state["closed"] = True
        body = ack()
        _store(state, ev, status, body)
        return status, body
    if t == "ANALYST_VERDICT":
        _apply_verdict(state, ev)
        body = ack()
        _store(state, ev, status, body)
        return status, body
    if t in MONEY_IN:
        acct = ev["account_id"]
        state["balances"][acct] = state["balances"].get(acct, 0) + ev["amount"]
        body = {"decision": "APPROVE", "reason_codes": ["NONE"], "matched_rules": [],
                "actions": [], "balance_after": state["balances"][acct], "facts": {},
                "explanation": "Money in credited."}
        _store(state, ev, status, body)
        return status, body
    if t in MONEY_OUT:
        body = _money_pipeline(state, ev)
        _store(state, ev, status, body)
        return status, body
    # other non-money events
    body = ack()
    _store(state, ev, status, body)
    return status, body

def _store(state, ev, status, body):
    seq = ev["seq"]
    state["responses"][seq] = (status, copy.deepcopy(body))
    state["hashes"][seq] = payload_hash(ev)
    state["history"].append(copy.deepcopy(ev))
    state["expected_seq"] = seq + 1
    state["gap_deadline"] = None
    state["advance"].set()
    state["advance"].clear()

def _apply_verdict(state, ev):
    ref = ev.get("ref_seq")
    verdict = ev.get("verdict")
    # find ref event in history
    ref_ev = None
    for h in state["history"]:
        if h.get("seq") == ref:
            ref_ev = h
            break
    if verdict == "FRAUD" and ref_ev is not None and ref_ev.get("type") == "TRANSFER":
        cp = (ref_ev.get("counterparty") or {}).get("account_id")
        if cp:
            state["confirmed_fraud"].add(cp)
    hold = state["holds"].get(ref)
    if hold is None or hold.get("status") != "open":
        return
    if verdict == "FRAUD":
        state["balances"][hold["account_id"]] = state["balances"].get(hold["account_id"], 0) + hold["amount"]
        hold["status"] = "resolved_fraud"
    elif verdict == "LEGIT":
        hold["status"] = "resolved_legit"
        if hold.get("receiver"):
            state["balances"][hold["receiver"]] = state["balances"].get(hold["receiver"], 0) + hold["amount"]

def _money_pipeline(state, ev):
    acct = ev["account_id"]
    amount = ev["amount"]
    # step 2 frozen
    if acct in state["frozen"]:
        return {"decision": "DECLINE", "reason_codes": ["ACCOUNT_FROZEN"], "matched_rules": [],
                "actions": [], "balance_after": state["balances"].get(acct, 0), "facts": {},
                "explanation": "Account is frozen."}
    # step 3 funds
    if state["balances"].get(acct, 0) < amount:
        return {"decision": "DECLINE", "reason_codes": ["INSUFFICIENT_FUNDS"], "matched_rules": [],
                "actions": [], "balance_after": state["balances"].get(acct, 0), "facts": {},
                "explanation": "Insufficient funds."}
    # step 4 rule engine
    ruleset = state["ruleset"] or {"default": state["default"], "rules": []}
    fact_names = []
    for r in ruleset["rules"]:
        collect_facts(r["when"], fact_names)
    facts = {}
    def getf(name):
        v = get_fact(name, ev, state["history"], state)
        return _MISSING if v is MISSING else v
    for name in fact_names:
        v = getf(name)
        facts[name] = None if v is _MISSING else v
    # PS 8.2: facts carry only the facts an enabled rule reads. Reporting
    # un-read txn.* facts as a "family" would violate "Do not echo ...
    # features no rule reads", so no extra facts are added here.
    matched = []
    decision = None
    for r in ruleset["rules"]:
        if eval_condition(r["when"], getf):
            matched.append(r)
            if decision is None:
                decision = r["then"]["decision"]
            if r.get("stop"):
                break
    if not matched:
        decision = ruleset["default"]["decision"]
        reason_codes = [ruleset["default"]["reason"]]
    else:
        reason_codes = [r["then"]["reason"] for r in matched]
    matched_ids = [r["id"] for r in matched]
    # step 5 hold capacity
    ts = parse_ts(ev["ts"])
    hour_key = (ts.date(), ts.hour)
    if decision == "HOLD":
        cap = (state["config"] or {}).get("hold_capacity_per_hour", 0)
        used = state["holds_per_hour"].get(hour_key, 0)
        if used >= cap:
            decision = "APPROVE"
            reason_codes = ["HOLD_CAPACITY_EXCEEDED"]
        else:
            state["holds_per_hour"][hour_key] = used + 1
    # step 6 freeze
    actions = []
    if decision == "DECLINE" and any(r["then"]["decision"] == "DECLINE" and r["then"].get("freeze") for r in matched):
        actions = [{"type": "FREEZE", "account_id": acct}]
        state["frozen"].add(acct)
    # step 7 apply
    receiver = None
    if ev["type"] == "TRANSFER" and ev.get("rail") == "INTERNAL":
        receiver = (ev.get("counterparty") or {}).get("account_id")
    if decision == "APPROVE":
        state["balances"][acct] = state["balances"].get(acct, 0) - amount
        if receiver:
            state["balances"][receiver] = state["balances"].get(receiver, 0) + amount
    elif decision == "HOLD":
        state["balances"][acct] = state["balances"].get(acct, 0) - amount
        state["holds"][ev["seq"]] = {"account_id": acct, "amount": amount,
                                      "receiver": receiver, "status": "open"}
    def _fmt(v):
        if v is True:
            return "true"
        if v is False:
            return "false"
        if v is None:
            return "null"
        return str(v)
    expl = f"{decision} by {matched_ids[0] if matched_ids else 'default'} ({reason_codes[0] if reason_codes else 'NONE'}); facts: " + \
           ", ".join(f"{k}={_fmt(facts[k])}" for k in facts) + "."
    return {"decision": decision, "reason_codes": reason_codes, "matched_rules": matched_ids,
            "actions": actions, "balance_after": state["balances"].get(acct, 0),
            "facts": facts, "explanation": expl}

# ---------------- HTTP ----------------
@app.get("/health")
async def health():
    return {"status": "ok"}

@app.post("/decide")
async def decide(request: Request):
    raw = await request.body()
    try:
        ev = json.loads(raw)
    except Exception:
        return err(400, "MALFORMED_JSON")
    if not isinstance(ev, dict):
        return err(400, "MALFORMED_JSON")
    # envelope presence
    for k in ("session_id", "seq", "type", "ts", "received_at"):
        if k not in ev or ev[k] is None:
            return err(400, "MISSING_FIELD")
    if not isinstance(ev["session_id"], str) or not _is_int(ev["seq"]) or ev["seq"] < 1 or not isinstance(ev["type"], str):
        return err(400, "INVALID_FIELD")
    if not _valid_ts(ev["ts"]) or not _valid_ts(ev["received_at"]):
        return err(400, "INVALID_FIELD")
    if ev["type"] not in ALL_TYPES:
        return err(400, "UNKNOWN_TYPE")
    sid = ev["session_id"]
    seq = ev["seq"]
    is_start = ev["type"] == "SESSION_START"
    async with sessions_lock:
        state = sessions.get(sid)
        if state is None:
            if not is_start:
                return err(400, "UNKNOWN_SESSION")
            state = new_session()
            sessions[sid] = state
    # A session whose SESSION_START was rejected with 400 has had no
    # SESSION_START (PS 8.4: an invalid event is not stored, takes no turn):
    # any non-start event for it is UNKNOWN_SESSION, and a later valid
    # SESSION_START with seq 1 must still work. (A 422 start is different:
    # its config IS stored, so this branch does not trigger for it.)
    if not is_start and state.get("config") is None:
        return err(400, "UNKNOWN_SESSION")
    # validation (needs session for UNKNOWN_ACCOUNT; for start, session is fresh)
    v = validate_event(ev, state)
    if v:
        return err(400, v)
    # ordering / duplicate / stale / buffer loop
    while True:
        async with state["lock"]:
            if seq in state["responses"]:
                if state["hashes"].get(seq) != payload_hash(ev):
                    return err(409, "PAYLOAD_MISMATCH")
                st, body = state["responses"][seq]
                return JSONResponse(status_code=st, content=copy.deepcopy(body))
            if seq in state["buffer"]:
                if state["buffer"][seq][1] != payload_hash(ev):
                    return err(409, "PAYLOAD_MISMATCH")
                # same payload buffered: fall through to wait
            elif seq < state["expected_seq"] or seq in state["given_up"]:
                return err(409, "STALE_SEQ")
            if seq == state["expected_seq"]:
                status, body = process_event(state, ev)
                # drain buffer in order
                while state["expected_seq"] in state["buffer"]:
                    bev, _h = state["buffer"].pop(state["expected_seq"])
                    process_event(state, bev)
                return JSONResponse(status_code=status, content=copy.deepcopy(body))
            # seq > expected: buffer it
            if seq not in state["buffer"]:
                state["buffer"][seq] = (copy.deepcopy(ev), payload_hash(ev))
                if state["gap_deadline"] is None:
                    gap = (state["config"] or {}).get("gap_timeout_ms", 1500) if state.get("config") else 1500
                    import time as _time
                    state["gap_deadline"] = _time.monotonic() + gap / 1000.0
            deadline = state["gap_deadline"]
        # wait outside lock
        import time as _time
        remaining = deadline - _time.monotonic() if deadline else 1.5
        if remaining <= 0:
            async with state["lock"]:
                if seq in state["responses"]:
                    continue
                # give up on all missing seqs below this one
                for s in range(state["expected_seq"], seq):
                    state["given_up"].add(s)
                state["expected_seq"] = seq
                state["gap_deadline"] = None
                # a duplicate of this event may still sit in the buffer;
                # drop it now that this seq has been processed, or it would
                # leak and could confuse a later drain
                state["buffer"].pop(seq, None)
                status, body = process_event(state, ev)
                while state["expected_seq"] in state["buffer"]:
                    bev, _h = state["buffer"].pop(state["expected_seq"])
                    process_event(state, bev)
                return JSONResponse(status_code=status, content=copy.deepcopy(body))
        try:
            await asyncio.wait_for(state["advance"].wait(), timeout=remaining)
        except asyncio.TimeoutError:
            pass
        # loop re-checks under lock; on timeout the next iteration's remaining<=0 branch gives up
