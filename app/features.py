"""Fact / feature computation per Rule Language keyword table.
History = already-processed valid non-duplicate events, seq order.
Windows are [t-W, t] by ts. Keys must match; missing key -> missing fact.
"""
from datetime import datetime, timedelta, date

MISSING = object()
OUT_TYPES = ("TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY")

def parse_ts(s):
    # "2026-12-10T23:20:00+06:00" or date "2026-12-10"
    if isinstance(s, datetime):
        return s
    return datetime.fromisoformat(str(s).replace("Z", "+00:00"))

def _get(ev, path):
    cur = ev
    for p in path.split("."):
        if not isinstance(cur, dict) or p not in cur:
            return MISSING
        cur = cur[p]
    return cur if cur is not None else MISSING

def _key(ev, kind):
    if kind == "account":
        return _get(ev, "account_id")
    if kind == "customer":
        return _get(ev, "customer.id")
    if kind == "card":
        return _get(ev, "card_id")
    if kind == "device":
        return _get(ev, "device_id")
    if kind == "payee":
        return _get(ev, "counterparty.account_id")
    return MISSING

def _in_window(ev_ts, t, w):
    return (t - timedelta(minutes=w)) <= ev_ts <= t

# spec: name -> (types, key_kind, window, include_current, agg, extra)
# agg: count, sum, max, distinct(field), last(field), since
SPECS = {
    "f.agents_90m": (("MFS_CASHOUT",), "account", 90, True, "distinct", "agent_id"),
    "f.bills_20m": (("BILL_PAY",), "account", 20, False, "count", None),
    "f.card_30m": (("CARD_TXN",), "card", 30, False, "count", None),
    "f.card_cnt_5m": (("CARD_TXN",), "card", 5, False, "count", None),
    "f.card_count_10m": (("CARD_TXN",), "card", 10, False, "count", None),
    "f.card_max_120m": (("CARD_TXN",), "card", 120, True, "max", None),
    "f.card_max_30m": (("CARD_TXN",), "card", 30, False, "max", None),
    "f.card_txn_15m": (("CARD_TXN",), "card", 15, False, "count", None),
    "f.cash_count_60m": (("MFS_CASHOUT",), "customer", 60, False, "count", None),
    "f.cash_max_45m": (("MFS_CASHOUT",), "account", 45, False, "max", None),
    "f.cashouts_10m": (("MFS_CASHOUT",), "account", 10, False, "count", None),
    "f.cp_senders_30m": (("TRANSFER",), "payee", 30, True, "distinct", "account_id"),
    "f.cust_amt_60m": (("TRANSFER", "LOGIN"), "customer", 60, False, "sum", None),
    "f.dev_big_60m": (("TRANSFER", "MFS_CASHOUT"), "device", 60, False, "count_amt_ge_10000", None),
    "f.dev_fail_30m": (("LOGIN",), "device", 30, False, "count_fail", None),
    "f.dev_people_60m": (("LOGIN", "TRANSFER"), "device", 60, False, "distinct", "customer.id"),
    "f.devices_60m": (("LOGIN",), "customer", 60, False, "distinct", "device_id"),
    "f.failed_25m": (("LOGIN",), "customer", 25, False, "count_fail", None),
    "f.failed_logins_20m": (("LOGIN",), "customer", 20, False, "count_fail", None),
    "f.failed_logins_30m": (("LOGIN",), "customer", 30, False, "count_fail", None),
    "f.failed_logins_45m": (("LOGIN",), "customer", 45, False, "count_fail", None),
    "f.failed_logins_60m": (("LOGIN",), "customer", 60, False, "count_fail", None),
    "f.last_memo": (("TRANSFER",), "account", None, False, "last", "memo"),
    "f.last_out_memo": (("TRANSFER", "MFS_CASHOUT"), "account", None, False, "last", "memo"),
    "f.last_reset_method": (("PASSWORD_RESET",), "customer", None, False, "last", "method"),
    "f.mins_since_device_change": (("DEVICE_CHANGE",), "customer", None, False, "since", None),
    "f.mins_since_fail": (("LOGIN",), "customer", None, False, "since_fail", None),
    "f.mins_since_login": (("LOGIN",), "customer", None, False, "since_success", None),
    "f.mins_since_out": (OUT_TYPES, "account", None, False, "since", None),
    "f.mins_since_reset": (("PASSWORD_RESET",), "customer", None, False, "since", None),
    "f.mins_since_sim_swap": (("SIM_SWAP",), "customer", None, False, "since", None),
    "f.new_device": (("DEVICE_CHANGE",), "customer", None, False, "last", "new_device_id"),
    "f.out_cnt_60m": (OUT_TYPES, "account", 60, False, "count", None),
    "f.out_count_10m": (OUT_TYPES, "account", 10, False, "count", None),
    "f.out_count_15m": (OUT_TYPES, "account", 15, False, "count", None),
    "f.out_count_20m": (OUT_TYPES, "account", 20, False, "count", None),
    "f.out_count_25m": (OUT_TYPES, "account", 25, False, "count", None),
    "f.out_count_30m": (OUT_TYPES, "account", 30, False, "count", None),
    "f.out_new_sum_90m": (("TRANSFER",), "account", 90, False, "sum_new", None),
    "f.out_sum_30m_inc": (OUT_TYPES, "account", 30, True, "sum", None),
    "f.out_sum_15m": (OUT_TYPES, "account", 15, False, "sum", None),
    "f.out_sum_30m": (OUT_TYPES, "account", 30, False, "sum", None),
    "f.out_sum_60m": (OUT_TYPES, "account", 60, False, "sum", None),
    "f.out_sum_90m": (OUT_TYPES, "account", 90, False, "sum", None),
    "f.payers_60m": (("TRANSFER",), "payee", 60, False, "distinct", "account_id"),
    "f.senders_15m": (("TRANSFER",), "payee", 15, True, "distinct", "account_id"),
    "f.senders_to_cp_60m": (("TRANSFER",), "payee", 60, True, "distinct", "account_id"),
    "f.small_card_10m": (("CARD_TXN",), "card", 10, False, "count_amt_le_100", None),
    "f.tr_max_60m": (("TRANSFER",), "account", 60, False, "max", None),
}

def compute_feature(name, event, history, t):
    spec = SPECS.get(name)
    if spec is None:
        return MISSING
    types, key_kind, window, include_current, agg, extra = spec
    key = _key(event, key_kind)
    if key is MISSING:
        return MISSING
    # candidates: history (earlier seq) + current if include_current
    cands = []
    for ev in history:
        if ev.get("type") not in types:
            continue
        if _key(ev, key_kind) != key:
            continue
        try:
            ets = parse_ts(ev["ts"])
        except Exception:
            continue
        cands.append((ets, ev))
    if include_current and event.get("type") in types and _key(event, key_kind) == key:
        cands.append((t, event))
    if agg in ("since", "since_fail", "since_success", "last"):
        # only earlier events, sorted by ts (seq order = ts order in valid nights, but use ts)
        earlier = [(ets, ev) for ets, ev in cands if ets < t or (ets == t and ev is not event)]
        # history events are earlier by seq; current excluded here by construction
        earlier = [(ets, ev) for ets, ev in history_cands(history, types, key_kind, key)]
        if agg == "since_fail":
            earlier = [(ets, ev) for ets, ev in earlier if ev.get("success") is False]
        elif agg == "since_success":
            earlier = [(ets, ev) for ets, ev in earlier if ev.get("success") is True]
        if not earlier:
            return MISSING
        if agg == "last":
            latest = max(earlier, key=lambda x: x[0])[1]
            v = _get(latest, extra)
            return v
        latest_ts = max(ets for ets, _ in earlier)
        return int((t - latest_ts).total_seconds() // 60)
    # windowed aggregates
    if window is not None:
        cands = [(ets, ev) for ets, ev in cands if _in_window(ets, t, window)]
    if agg == "count":
        return len(cands)
    if agg == "count_fail":
        return sum(1 for _, ev in cands if ev.get("success") is False)
    if agg == "count_amt_ge_10000":
        return sum(1 for _, ev in cands if isinstance(ev.get("amount"), int) and not isinstance(ev.get("amount"), bool) and ev["amount"] >= 10000)
    if agg == "count_amt_le_100":
        return sum(1 for _, ev in cands if isinstance(ev.get("amount"), int) and not isinstance(ev.get("amount"), bool) and ev["amount"] <= 100)
    if agg == "sum":
        total = 0
        for _, ev in cands:
            a = ev.get("amount")
            if isinstance(a, int) and not isinstance(a, bool):
                total += a
        return total
    if agg == "sum_new":
        total = 0
        for _, ev in cands:
            cp = ev.get("counterparty") or {}
            if cp.get("first_seen") is not None:
                continue
            a = ev.get("amount")
            if isinstance(a, int) and not isinstance(a, bool):
                total += a
        return total
    if agg == "max":
        vals = [ev["amount"] for _, ev in cands if isinstance(ev.get("amount"), int) and not isinstance(ev.get("amount"), bool)]
        return max(vals) if vals else MISSING
    if agg == "distinct":
        seen = set()
        for _, ev in cands:
            v = _get(ev, extra)
            if v is MISSING:
                continue
            seen.add((type(v).__name__, v))
        return len(seen)
    return MISSING

def history_cands(history, types, key_kind, key):
    out = []
    for ev in history:
        if ev.get("type") not in types:
            continue
        if _key(ev, key_kind) != key:
            continue
        try:
            out.append((parse_ts(ev["ts"]), ev))
        except Exception:
            continue
    return out

def get_fact(name, event, history, session):
    """session: dict with balances, confirmed_fraud set. Returns value or MISSING."""
    t = parse_ts(event["ts"])
    if name.startswith("event."):
        return _get(event, name[6:])
    if name.startswith("f."):
        return compute_feature(name, event, history, t)
    if name == "account.balance":
        if event.get("type") not in OUT_TYPES:
            return MISSING
        bal = session["balances"].get(event.get("account_id"), MISSING)
        return bal
    if name == "txn.hour":
        if event.get("type") not in OUT_TYPES:
            return MISSING
        return t.hour
    if name == "txn.geo_is_home":
        if event.get("type") not in OUT_TYPES or "geo" not in event \
                or event.get("geo") is None:
            return MISSING
        cust = event.get("customer") or {}
        if "home_geo" not in cust:
            return MISSING
        return event["geo"] == cust["home_geo"]
    if name == "txn.amount_pct_of_monthly_avg":
        if event.get("type") not in OUT_TYPES:
            return MISSING
        cust = event.get("customer") or {}
        avg = cust.get("avg_monthly_out")
        amt = event.get("amount")
        if not isinstance(avg, int) or isinstance(avg, bool) or not isinstance(amt, int) or isinstance(amt, bool):
            return MISSING
        return (amt * 100) // max(1, avg)
    if name == "counterparty.is_new":
        if event.get("type") != "TRANSFER":
            return MISSING
        cp = event.get("counterparty") or {}
        if "first_seen" not in cp:
            return MISSING
        return cp["first_seen"] is None
    if name == "counterparty.first_seen_days":
        if event.get("type") != "TRANSFER":
            return MISSING
        cp = event.get("counterparty") or {}
        fs = cp.get("first_seen")
        if fs is None:
            return MISSING
        try:
            d1 = date.fromisoformat(str(fs)[:10])
            d2 = t.date()
            return (d2 - d1).days
        except Exception:
            return MISSING
    if name == "counterparty.confirmed_fraud":
        if event.get("type") != "TRANSFER":
            return MISSING
        cp = event.get("counterparty") or {}
        return cp.get("account_id") in session["confirmed_fraud"]
    if name == "counterparty.mins_since_beneficiary_add":
        if event.get("type") != "TRANSFER":
            return MISSING
        cp = event.get("counterparty") or {}
        cust = event.get("customer") or {}
        cid = cust.get("id")
        target = cp.get("account_id")
        if cid is None or target is None:
            return MISSING
        latest = None
        for ev in history:
            if ev.get("type") != "BENEFICIARY_ADD":
                continue
            c2 = ev.get("customer") or {}
            if c2.get("id") != cid:
                continue
            b = ev.get("beneficiary") or {}
            if b.get("account_id") != target:
                continue
            try:
                ets = parse_ts(ev["ts"])
            except Exception:
                continue
            if latest is None or ets > latest:
                latest = ets
        if latest is None:
            return MISSING
        return int((t - latest).total_seconds() // 60)
    return MISSING
