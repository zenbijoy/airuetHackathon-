"""Deterministic hand-written English rule compiler. No LLM, no memo use."""
import re

class CompileError(Exception):
    pass

REASONS = {
    "account takeover": "ACCOUNT_TAKEOVER",
    "mule activity": "MULE_ACTIVITY",
    "social engineering scam": "SOCIAL_ENGINEERING_SCAM",
    "card testing": "CARD_TESTING",
    "dormant reactivation": "DORMANT_REACTIVATION",
    "no fraud reason": "NONE",
}
EVENT_TYPE_WORDS = {
    "transfer": "TRANSFER", "card payment": "CARD_TXN", "bill payment": "BILL_PAY",
    "mfs cash-out": "MFS_CASHOUT", "mfs cashout": "MFS_CASHOUT", "login": "LOGIN",
    "log in": "LOGIN", "sim swap": "SIM_SWAP", "device change": "DEVICE_CHANGE",
    "password reset": "PASSWORD_RESET", "beneficiary add": "BENEFICIARY_ADD",
    "salary credit": "SALARY_CREDIT", "incoming remittance": "REMITTANCE_IN",
    "remittance": "REMITTANCE_IN", "analyst verdict": "ANALYST_VERDICT",
}
SEGMENTS = {"student": "STUDENT", "salaried": "SALARIED", "business": "BUSINESS",
            "elderly": "ELDERLY", "expat family": "EXPAT_FAMILY", "general": "GENERAL"}
RAILS = {"npsb": "NPSB", "beftn": "BEFTN", "rtgs": "RTGS", "internal": "INTERNAL"}

def _num(s):
    m = re.search(r"-?\d+", s or "")
    return int(m.group(0)) if m else None

def _window(s):
    """Minutes in 'in the N minutes before this event' / 'in the N minutes'."""
    m = re.search(r"in the (\d+) minutes", s or "")
    if m:
        return int(m.group(1))
    m = re.search(r"(\d+) minutes before", s or "")
    return int(m.group(1)) if m else None

def identify_fact(leaf):
    """Return keyword for a leaf fragment (lowercased, quoted tokens replaced)."""
    s = leaf.replace("'s", "")
    # --- built-in percentage first: "amount as a percentage of the average
    # monthly outgoing" must not fall into the "outgoing" feature branch ---
    if "percentage" in s or "percent" in s:
        return "txn.amount_pct_of_monthly_avg"
    # --- minutes-since features first (a "minutes since" leaf is not a count) ---
    if "minutes since" in s:
        if "failed" in s or "fail" in s:
            return "f.mins_since_fail"
        if "sim" in s:
            return "f.mins_since_sim_swap"
        if "device change" in s:
            return "f.mins_since_device_change"
        if "password reset" in s:
            return "f.mins_since_reset"
        if "log in" in s or "logged in" in s:
            return "f.mins_since_login"
        if "outgoing" in s:
            return "f.mins_since_out"
    # "the time since the last ..." means the same minutes-since feature,
    # said without the words "minutes since" (Rule Language 1.7: the wording
    # is free). Must come before the count branches: "time since the last
    # outgoing payment" is f.mins_since_out, not f.out_count_10m, and
    # "time since the last login" is f.mins_since_login, not event.type.
    if "since" in s and ("last" in s or "latest" in s):
        if "failed" in s or "fail" in s:
            return "f.mins_since_fail"
        if "sim" in s:
            return "f.mins_since_sim_swap"
        if "device change" in s:
            return "f.mins_since_device_change"
        if "password reset" in s:
            return "f.mins_since_reset"
        if "log in" in s or "logged in" in s or "login" in s:
            return "f.mins_since_login"
        if "outgoing" in s:
            return "f.mins_since_out"
    if "sum" in s and ("new payee" in s or "never paid" in s):
        return "f.out_new_sum_90m"
    if "payee is new" in s or "payee is a new" in s:
        return "counterparty.is_new"
    # --- features, most specific first ---
    if "failed to log in" in s or "failed logins" in s or "failed login" in s:
        if "device" in s:
            return "f.dev_fail_30m"
        w = _window(s)
        if w == 25:
            return "f.failed_25m"
        if w in (20, 30, 45, 60):
            return f"f.failed_logins_{w}m"
        if w is not None:
            return "__unknown__"
        return "f.failed_logins_45m"
    if "minutes since" in s and ("failed" in s or "fail" in s):
        return "f.mins_since_fail"
    if "sim swap" in s or "sim was swapped" in s:
        return "f.mins_since_sim_swap"
    if "device change" in s:
        if "new device" in s and "latest" in s:
            return "f.new_device"
        return "f.mins_since_device_change"
    if "password reset" in s:
        if "method" in s:
            return "f.last_reset_method"
        return "f.mins_since_reset"
    if "logged in" in s or "log in" in s:
        if "minutes since" in s or "ago" in s:
            return "f.mins_since_login"
    if "minutes since" in s and "outgoing" in s:
        return "f.mins_since_out"
    if "beneficiary" in s and ("minutes" in s or "ago" in s):
        return "counterparty.mins_since_beneficiary_add"
    if "never paid" in s or "never paid before" in s or "new payee" in s:
        return "counterparty.is_new"
    if "confirmed fraud" in s or "confirmed fraudster" in s or ("confirmed" in s and "fraud" in s):
        return "counterparty.confirmed_fraud"
    if "first paid" in s and "days" in s:
        return "counterparty.first_seen_days"
    if "latest" in s and "memo" in s:
        if "outgoing" in s or "mfs" in s or "cash-out" in s:
            return "f.last_out_memo"
        return "f.last_memo"
    if "memo" in s:
        return "event.memo"
    if "different" in s and ("agent" in s or "agents" in s):
        return "f.agents_90m"
    if "different" in s and ("sender" in s or "payer" in s or "payee" in s):
        w = _window(s)
        inc = ("including this" in s or "also counts" in s or "current event also" in s)
        if w == 15:
            return "f.senders_15m"
        if w == 30:
            return "f.cp_senders_30m"
        if w == 60:
            return "f.senders_to_cp_60m" if inc else "f.payers_60m"
        return "__unknown__" if w is not None else "f.payers_60m"
    if "different devices" in s:
        return "f.devices_60m"
    if "different customer" in s or "different people" in s:
        return "f.dev_people_60m"
    if "device" in s and ("10000" in s or "at least 10000" in s):
        return "f.dev_big_60m"
    if "outgoing" in s:
        w = _window(s)
        if "sum" in s or "total" in s or "amount of" in s:
            if w == 30 and ("including this" in s or "also counts" in s or "current event" in s):
                return "f.out_sum_30m_inc"
            if w in (15, 30, 60, 90):
                return f"f.out_sum_{w}m"
            return "__unknown__" if w is not None else "f.out_sum_30m"
        if "new payee" in s:
            return "f.out_new_sum_90m"
        if w == 60:
            return "f.out_cnt_60m"
        if w in (10, 15, 20, 25, 30):
            return f"f.out_count_{w}m"
        return "__unknown__" if w is not None else "f.out_count_10m"
    if "bill payment" in s:
        return "f.bills_20m"
    if "card payment" in s or "card payments" in s:
        if "largest" in s or "maximum" in s or "biggest" in s:
            w = _window(s)
            if w == 120:
                return "f.card_max_120m"
            if w == 30:
                return "f.card_max_30m"
            return "__unknown__" if w is not None else "f.card_max_30m"
        if "small" in s or "at most 100" in s:
            return "f.small_card_10m"
        w = _window(s)
        if w == 5:
            return "f.card_cnt_5m"
        if w == 10:
            return "f.card_count_10m"
        if w == 15:
            return "f.card_txn_15m"
        if w == 30:
            return "f.card_30m"
        return "__unknown__" if w is not None else "f.card_30m"
    if "cash-out" in s or "cash out" in s:
        if "largest" in s or "maximum" in s:
            return "f.cash_max_45m"
        w = _window(s)
        if w == 10:
            return "f.cashouts_10m"
        if w == 60:
            return "f.cash_count_60m"
        return "__unknown__" if w is not None else "f.cashouts_10m"
    if "transfer" in s and ("largest" in s or "maximum" in s):
        return "f.tr_max_60m"
    if ("transfer" in s or "transfers" in s) and "login" in s and "sum" in s:
        return "f.cust_amt_60m"
    if "new payee" in s and "sum" in s:
        return "f.out_new_sum_90m"
    # --- built-ins ---
    if "percentage" in s or "percent" in s:
        return "txn.amount_pct_of_monthly_avg"
    if "account balance" in s or "the balance" in s or "available balance" in s:
        return "account.balance"
    if "hour" in s:
        return "txn.hour"
    if "home" in s and ("geo" in s or "made" in s or "from" in s or "location" in s):
        return "txn.geo_is_home"
    # --- event fields ---
    if "merchant category" in s:
        return "event.merchant.category"
    if "merchant country" in s:
        return "event.merchant.country"
    if "merchant" in s:
        return "event.merchant.id"
    if "entry mode" in s or "point of sale" in s:
        return "event.entry_mode"
    if "biller" in s:
        return "event.biller_category"
    if "source country" in s or "remittance" in s and "country" in s:
        return "event.source_country"
    if "salary" in s and ("who" in s or "source" in s or "paid" in s):
        return "event.source"
    if "counterparty" in s or "payee" in s:
        if "bank" in s:
            return "event.counterparty.bank"
        if "name" in s:
            return "event.counterparty.name"
        if "first seen" in s:
            return "event.counterparty.first_seen"
        return "event.counterparty.account_id"
    if "beneficiary" in s:
        if "bank" in s:
            return "event.beneficiary.bank"
        if "name" in s:
            return "event.beneficiary.name"
        return "event.beneficiary.account_id"
    if "old device" in s:
        return "event.old_device_id"
    if "new device" in s:
        return "event.new_device_id"
    if "device" in s:
        return "event.device_id"
    if "method" in s:
        return "event.method"
    if "success" in s or "succeeded" in s or "worked" in s:
        return "event.success"
    if "geo" in s:
        return "event.geo"
    if "rail" in s or "sent by" in s:
        return "event.rail"
    if "account age" in s:
        return "event.customer.account_age_days"
    if "last active" in s:
        return "event.customer.last_active_days"
    if "average monthly" in s or "monthly outgoing" in s:
        return "event.customer.avg_monthly_out"
    if "home geo" in s or "usual city" in s or "home location" in s:
        return "event.customer.home_geo"
    if "age band" in s or "aged" in s:
        return "event.customer.age_band"
    if "segment" in s or any(k in s for k in SEGMENTS):
        return "event.customer.segment"
    if "customer" in s:
        return "event.customer.id"
    if "amount" in s:
        return "event.amount"
    if "account" in s:
        return "event.account_id"
    # "the event" / "the event type" on its own is event.type (e.g. in a
    # list: "the event is one of these: ...").
    if s.strip().rstrip(",") in ("the event", "event", "the event type", "event type"):
        return "event.type"
    # a verdict value on its own leaf: "the verdict is fraud"
    if "verdict is" in s or "verdict equals" in s or "verdict was" in s:
        return "event.verdict"
    # There is no "number of logins" feature in the table (only failed
    # logins, distinct devices, distinct customers). A plain count of
    # logins is an undefined fact -> missing, never event.type.
    # (NB: do NOT test `" or " not in s` here — the comparison tail itself
    # says "or more" / "or less". Only a joined "logins or transfers"
    # phrase is a different feature.)
    if re.search(r"number of (the )?logins?\b", s) and "logins or" not in s \
            and "login or" not in s and "different" not in s and "failed" not in s:
        return "__unknown__"
    for w, t in EVENT_TYPE_WORDS.items():
        if w in s:
            return "event.type"
    return "__unknown__"

def parse_value(text, fact):
    """Parse a value from the remainder text (original case, tokens resolved)."""
    s = (text or "").strip().rstrip(".").strip()
    if not s:
        raise CompileError("missing value")
    if s.startswith("«") and s.endswith("»"):
        return s  # placeholder resolved by caller via token map
    low = s.lower()
    if low.startswith("the number "):
        n = _num(low[11:])
        if n is None:
            raise CompileError("bad number value")
        return n
    if low.startswith("the string "):
        return parse_value(s[11:], fact)
    if low in ("true", "false"):
        return low == "true"
    if low == "null":
        return None
    if low.startswith("the boolean "):
        return low[12:].strip() == "true"
    m = re.match(r"^(-?\d+)\b", low)
    if m and (fact in ("event.amount", "account.balance", "txn.hour") or "minutes" in low or True):
        # only accept a bare leading number when the whole remainder is that number (+ unit)
        rest = low[m.end():].strip()
        if rest == "" or rest in ("taka", "minutes", "days", "times"):
            return int(m.group(1))
    # enum phrases
    if fact == "event.customer.segment":
        for k, v in SEGMENTS.items():
            if k in low:
                return v
    if fact == "event.customer.age_band":
        if "60 or more" in low or "60+" in low:
            return "60+"
        m = re.search(r"(18-25|26-35|36-45|46-59|60\+)", low)
        if m:
            return m.group(1)
    if fact == "event.rail":
        for k, v in RAILS.items():
            if k in low:
                return v
    if fact == "event.entry_mode":
        if "online" in low:
            return "ONLINE"
        if "pos" in low or "point of sale" in low:
            return "POS"
    if fact == "event.type":
        for w, t in EVENT_TYPE_WORDS.items():
            if w in low:
                return t
    if fact == "event.verdict":
        if "fraud" in low:
            return "FRAUD"
        if "legit" in low:
            return "LEGIT"
    # quoted token or quoted string
    m = re.search(r"«\d+»", s)
    if m:
        return m.group(0)
    m = re.search(r'"([^"]*)"', s)
    if m:
        return m.group(1)
    # bare word: keep original case
    w = s.split()[0].strip(",")
    return w

def _split_top(s, sep_pat):
    """Split s on sep_pat at parenthesis depth 0."""
    parts, depth, cur, i = [], 0, "", 0
    while i < len(s):
        if s[i] == "(":
            depth += 1
        elif s[i] == ")":
            depth = max(0, depth - 1)
        if depth == 0:
            m = re.match(sep_pat, s[i:])
            if m:
                parts.append(cur)
                cur = ""
                i += len(m.group(0))
                continue
        cur += s[i]
        i += 1
    parts.append(cur)
    return [p.strip() for p in parts if p.strip()]

def _split_list(s):
    if "; " in s:
        return [p.strip() for p in s.split("; ") if p.strip()]
    # split on ", and " then on remaining top-level ", " (depth 0; commas
    # inside parentheses belong to a leaf, e.g. the outgoing-payment list)
    out = _split_top(s, r",\s+and\s+")
    flat = []
    for p in out:
        flat.extend(_split_top(p, r",\s+"))
    return [p.strip() for p in flat if p.strip()]

def parse_leaf(s, tokens):
    s = s.strip().rstrip(".").strip()
    s = re.sub(r"^(and|either|on top of both of those|on top of those)\s+", "", s)
    low = s.lower()
    # special whole-leaf phrases
    if "never paid" in low:
        return {"fact": "counterparty.is_new", "op": "eq", "value": True}
    if "empty list" in low:
        fact = identify_fact(low)
        if "is one of" in low:
            return {"fact": fact, "op": "in", "value": []}
        if "is none of" in low:
            return {"fact": fact, "op": "not_in", "value": []}
        if "all of an empty list" in low:
            return {"all": []}
    if "is missing or null" in low:
        fact = identify_fact(low.split("is missing")[0])
        return {"fact": fact, "op": "is_missing", "value": None}
    if "contains any of these" in low:
        fact = identify_fact(low.split("contains any")[0])
        vals = [_resolve(v, tokens) for v in re.findall(r"«\d+»", s)]
        return {"fact": fact, "op": "contains_any", "value": vals}
    if "is one of" in low or "is none of" in low:
        op = "in" if "is one of" in low else "not_in"
        idx = low.find("is one of") if op == "in" else low.find("is none of")
        fact = identify_fact(low[:idx])
        rest = s[idx:]
        vals = [_resolve(v, tokens) for v in re.findall(r"«\d+»", rest)]
        # Quoted list elements naming enum values ("transfer", "RTGS",
        # "elderly") must be mapped to their codes, like a bare value is:
        # "the event is one of these: "transfer", "card payment"" means
        # event.type in ["TRANSFER", "CARD_TXN"], not in ["transfer", ...].
        if fact in ("event.type", "event.rail", "event.customer.segment",
                    "event.customer.age_band", "event.entry_mode", "event.verdict"):
            vals = [parse_value(v, fact) if isinstance(v, str) else v for v in vals]
        if not vals:
            # bare list: after colon or after phrase
            tail = re.sub(r".*?:", "", rest) if ":" in rest else rest
            tail = re.sub(r"is (one|none) of( these)?", "", tail, flags=re.I)
            for item in re.split(r",|\band\b", tail):
                item = item.strip().strip(".")
                if item:
                    vals.append(parse_value(item, fact))
        return {"fact": fact, "op": op, "value": vals}
    # Bare enum phrases (Rule Language 1.7): "sent by RTGS" means
    # event.rail == "RTGS"; "aged 60 or more" means age_band == "60+".
    # These have no "is"/operator word, so handle them before the
    # comparison branches (which would read "60 or more" as gte 60).
    _fact0 = identify_fact(low)
    if _fact0 == "event.customer.age_band" and ("60 or more" in low or "60+" in low):
        return {"fact": _fact0, "op": "eq", "value": "60+"}
    if "sent by" in low:
        for _k, _v in RAILS.items():
            if _k in low:
                return {"fact": "event.rail", "op": "eq", "value": _v}
    # comparisons with numbers / values
    # "X minutes ago or less/more" -> mins_since lte/gte X
    m = re.search(r"(-?\d+)\s+minutes ago or less", low)
    if m:
        fact = identify_fact(low)
        return {"fact": fact, "op": "lte", "value": int(m.group(1))}
    m = re.search(r"(-?\d+)\s+minutes ago or more", low)
    if m:
        fact = identify_fact(low)
        return {"fact": fact, "op": "gte", "value": int(m.group(1))}
    m = re.search(r"(-?\d+)\s+minutes ago\b", low)
    if m:
        fact = identify_fact(low[:m.start()])
        if fact.startswith("f.mins_since"):
            return {"fact": fact, "op": "lte", "value": int(m.group(1))}
    # neq
    m = re.search(r"is not equal to\s+(.+)$", low)
    if m:
        fact = identify_fact(low)
        return {"fact": fact, "op": "neq", "value": _resolve_value(m.group(1), s, m, tokens, fact)}
    m = re.search(r"is something other than\s+(.+)$", low)
    if m:
        fact = identify_fact(low)
        return {"fact": fact, "op": "neq", "value": _resolve_value(m.group(1), s, m, tokens, fact)}
    m = re.search(r"is equal to\s+(.+)$", low)
    if m:
        fact = identify_fact(low)
        return {"fact": fact, "op": "eq", "value": _resolve_value(m.group(1), s, m, tokens, fact)}
    # End-anchored comparison wins: a count leaf can carry two numbers, a
    # filter ("at least 10000 Taka") and the threshold ("is 2 or more").
    # The threshold is the comparison the leaf ends with.
    m = re.search(r"is\s+(?:at least\s+(-?\d+)|(-?\d+)(?:\s+(?:taka|minutes|days|times))?\s+or\s+(more|less)|no more than\s+(-?\d+))\s*\.?\s*$", low)
    if m:
        fact = identify_fact(low)
        if m.group(1) is not None:
            return {"fact": fact, "op": "gte", "value": int(m.group(1))}
        if m.group(2) is not None:
            return {"fact": fact, "op": "gte" if m.group(3) == "more" else "lte", "value": int(m.group(2))}
        if m.group(4) is not None:
            return {"fact": fact, "op": "lte", "value": int(m.group(4))}
    # gte: "at least X" or "X or more"
    # Use the LAST match: a count leaf can carry two numbers, e.g. a filter
    # ("at least 10000 Taka") and the threshold ("is 2 or more"); the
    # threshold is the last comparison in the leaf (f.dev_big_60m).
    def _last(pat):
        ms = list(re.finditer(pat, low))
        return ms[-1] if ms else None
    m = _last(r"at least\s+(-?\d+)")
    if m:
        fact = identify_fact(low)
        return {"fact": fact, "op": "gte", "value": int(m.group(1))}
    m = _last(r"(-?\d+)(?:\s+(?:taka|minutes|days|times))?\s+or more")
    if m:
        fact = identify_fact(low)
        return {"fact": fact, "op": "gte", "value": int(m.group(1))}
    m = _last(r"no more than\s+(-?\d+)")
    if m:
        fact = identify_fact(low)
        return {"fact": fact, "op": "lte", "value": int(m.group(1))}
    m = _last(r"(-?\d+)(?:\s+(?:taka|minutes|days|times))?\s+or less")
    if m:
        fact = identify_fact(low)
        return {"fact": fact, "op": "lte", "value": int(m.group(1))}
    m = _last(r"more than\s+(-?\d+)")
    if m:
        fact = identify_fact(low)
        return {"fact": fact, "op": "gt", "value": int(m.group(1))}
    m = _last(r"less than\s+(-?\d+)")
    if m:
        fact = identify_fact(low)
        return {"fact": fact, "op": "lt", "value": int(m.group(1))}
    # "is X" eq -- NB: "equals" is checked before this, so "whether the payee
    # is new equals the number 1" parses as eq 1, not as the bare "is new" leaf
    m = re.search(r"\bequals\s+(.+)$", low)
    if m:
        fact = identify_fact(low)
        return {"fact": fact, "op": "eq", "value": _resolve_value(m.group(1), s, m, tokens, fact)}
    m = re.search(r"\bis\s+(.+)$", low)
    if m:
        fact = identify_fact(low)
        val = _resolve_value(m.group(1), s, m, tokens, fact)
        # bare boolean fact: "the payee is confirmed as a fraudster" == true
        if fact in ("counterparty.is_new", "counterparty.confirmed_fraud", "txn.geo_is_home", "event.success") and not isinstance(val, bool):
            return {"fact": fact, "op": "eq", "value": True}
        return {"fact": fact, "op": "eq", "value": val}
    # bare boolean / type phrases
    # A bare login outcome is event.success: "the login succeeded/worked"
    # means success == true, "the login failed / did not succeed" means
    # success == false. Without this, "succeeded" raised 422 and "failed"
    # miscompiled to event.type == LOGIN.
    if "login failed" in low or "login did not succeed" in low \
            or "login did not work" in low or "login was not successful" in low:
        return {"fact": "event.success", "op": "eq", "value": False}
    if "login succeeded" in low or "login worked" in low \
            or "login was successful" in low or "login is successful" in low:
        return {"fact": "event.success", "op": "eq", "value": True}
    if "is new" in low:
        return {"fact": "counterparty.is_new", "op": "eq", "value": True}
    if "is not new" in low:
        return {"fact": "counterparty.is_new", "op": "eq", "value": False}
    for w, t in EVENT_TYPE_WORDS.items():
        if low.strip() in (f"it's a {w}", f"it is a {w}", f"a {w}", f"it's {w}"):
            return {"fact": "event.type", "op": "eq", "value": t}
    # bare enum phrase with no operator, e.g. "elderly customers"
    _fact1 = identify_fact(low)
    if _fact1 in ("event.customer.segment", "event.customer.age_band", "event.entry_mode", "event.type"):
        _val = parse_value(s, _fact1)
        if isinstance(_val, str):
            return {"fact": _fact1, "op": "eq", "value": _val}
    raise CompileError(f"cannot parse leaf: {s!r}")

def _resolve(tok, tokens):
    if tok.startswith("«") and tok.endswith("»"):
        try:
            return tokens[int(tok[1:-1])]
        except Exception:
            return tok
    return tok

def _resolve_value(val_text, orig_s, match, tokens, fact):
    # val_text is from lowercased string; slice original by same indices
    start = match.start(1)
    end = match.end(1)
    orig_val = orig_s[start:end]
    v = parse_value(orig_val, fact)
    if isinstance(v, str) and v.startswith("«"):
        return _resolve(v, tokens)
    return v

def parse_condition(s, tokens):
    s = s.strip().rstrip(".").strip()
    # case-insensitive: rule text starts with capital "If"/"When" (TC-85:
    # without re.I the "if" was never stripped, so "it is not the case that"
    # never matched and the negation was silently dropped)
    s = re.sub(r"^(if|when)\s+", "", s, flags=re.I)
    s = re.sub(r"^once that matches,?\s+", "", s, flags=re.I)
    s = re.sub(r"^on top of (both of )?those\s+", "", s, flags=re.I)
    low = s.lower()
    if "all of an empty list" in low:
        return {"all": []}
    if "one of an empty list" in low:
        # leaf context; handled in parse_leaf, but as a condition treat as any []
        return {"any": []}
    if low.startswith("it is not the case that"):
        return {"not": parse_condition(s[len("it is not the case that"):], tokens)}
    m = re.match(r"(all of these|any one of these|any of these|all of the following|any of the following)\s*:\s*(.+)$", low, re.S)
    if m:
        kind = "all" if m.group(1).startswith("all") else "any"
        rest = s[m.end(1) + 1:].strip() if False else s[s.lower().find(":") + 1:].strip()
        items = _split_list(rest)
        return {kind: [parse_condition(it, tokens) for it in items]}
    m = re.match(r"(two|three|four|five) things( come together)?\s*:\s*(.+)$", low, re.S)
    if m:
        rest = s[s.lower().find(":") + 1:].strip()
        items = _split_list(rest)
        return {"all": [parse_condition(it, tokens) for it in items]}
    if low.startswith("both "):
        rest = s[5:]
        parts = _split_top(rest, r"\s+and\s+")
        if len(parts) == 2:
            return {"all": [parse_condition(p, tokens) for p in parts]}
    if low.startswith("either "):
        rest = s[7:]
        parts = _split_top(rest, r"\s+or\s+(?!more\b|less\b)")
        if len(parts) >= 2:
            return {"any": [parse_condition(p, tokens) for p in parts]}
    # top-level ", and " split -> all
    parts = _split_top(s, r",\s+and\s+")
    if len(parts) > 1:
        return {"all": [parse_condition(p, tokens) for p in parts]}
    # top-level " and " split -> all (only if each side looks parseable; try, else fall through)
    parts = _split_top(s, r"\s+and\s+")
    if len(parts) > 1:
        try:
            return {"all": [parse_condition(p, tokens) for p in parts]}
        except CompileError:
            pass
    # top-level " or " split -> any (excluding 'or more/less'); never split
    # "is missing or null", which is a single leaf (TC-83/86/88)
    if "is missing or null" not in low:
        parts = _split_top(s, r"\s+or\s+(?!more\b|less\b)")
        if len(parts) > 1:
            try:
                return {"any": [parse_condition(p, tokens) for p in parts]}
            except CompileError:
                # The "or" may join event types inside one feature phrase,
                # e.g. "the number of transfers or MFS cash-outs from the
                # same device ..." (f.dev_big_60m) or "... log in or
                # transfer ..." (f.dev_people_60m). Only fall back to a
                # whole-string leaf when it identifies a feature; a genuine
                # logical OR whose parts parse never reaches here, and a
                # non-feature whole string re-raises the original error.
                if identify_fact(low).startswith("f."):
                    return parse_leaf(s, tokens)
                raise
    return parse_leaf(s, tokens)

def compile_rule(rule):
    text = rule.get("text", "")
    if not isinstance(text, str) or not text.strip():
        raise CompileError("empty rule text")
    # extract quoted strings -> tokens (preserve case)
    tokens = []
    def repl(m):
        tokens.append(m.group(1))
        return f"«{len(tokens)-1}»"
    t = re.sub(r'"([^"]*)"', repl, text)
    low = t.lower()
    m = re.search(r"\b(approve|hold|decline) it\b", low)
    if not m:
        raise CompileError("no decision in rule text")
    decision = m.group(1).upper()
    reason = None
    for phrase, code in REASONS.items():
        if phrase in low:
            reason = code
            break
    if reason is None:
        raise CompileError("no reason in rule text")
    freeze = "freeze the account" in low
    if "don't check any further rules" in low:
        stop = True
    elif "keep checking the rest" in low:
        stop = False
    else:
        raise CompileError("no stop/continue in rule text")
    # strip outcome fragments to leave the condition
    cond = t
    cond = re.sub(r"\b(approve|hold|decline) it\b", "", cond, flags=re.I)
    cond = re.sub(r"for the analysts", "", cond, flags=re.I)
    for phrase in REASONS:
        cond = re.sub(re.escape(phrase), "", cond, flags=re.I)
    cond = re.sub(r"\bas an?\s+", " ", cond, flags=re.I)
    cond = re.sub(r"with no fraud reason", "", cond, flags=re.I)
    cond = re.sub(r"and freeze the account", "", cond, flags=re.I)
    cond = re.sub(r"and don't check any further rules\.?", "", cond, flags=re.I)
    cond = re.sub(r"and keep checking the rest\.?", "", cond, flags=re.I)
    cond = re.sub(r"once that matches,?\s+don't check any further rules\.?", "", cond, flags=re.I)
    cond = re.sub(r"once that matches,?\s+", "", cond, flags=re.I)
    # "as <reason>" without an article leaves a dangling "as" once the
    # reason phrase is removed: "... is 2 or more, as , and keep ..." ->
    # "... is 2 or more, as ,". Strip ", as" before a comma or the end.
    cond = re.sub(r",\s*\bas\b\s*(?=,|$)", "", cond, flags=re.I)
    cond = re.sub(r",?\s*\bas\s*$", "", cond, flags=re.I)
    cond = cond.strip().strip(",").strip()
    cond = re.sub(r"^then\s+", "", cond, flags=re.I)
    cond = re.sub(r",\s*then\s*$", "", cond, flags=re.I)
    if not cond:
        raise CompileError("empty condition")
    when = parse_condition(cond, tokens)
    return {"id": rule["id"], "when": when,
            "then": {"decision": decision, "reason": reason, "freeze": freeze},
            "stop": stop}

def compile_ruleset(ruleset):
    if not isinstance(ruleset, dict):
        raise CompileError("ruleset not an object")
    default = ruleset.get("default") or {"decision": "APPROVE", "reason": "NONE"}
    rules = ruleset.get("rules")
    if not isinstance(rules, list):
        raise CompileError("rules not a list")
    compiled = []
    for r in rules:
        if not isinstance(r, dict) or "id" not in r or "text" not in r:
            raise CompileError("bad rule")
        if r.get("enabled") is False:
            continue
        compiled.append((r.get("priority", 0), r["id"], compile_rule(r)))
    compiled.sort(key=lambda x: (x[0], x[1]))
    return {"default": default, "rules": [c[2] for c in compiled]}

def collect_facts(cond, out):
    if "fact" in cond:
        f = cond["fact"]
        if not f.startswith("event.") and f not in out:
            out.append(f)
    for k in ("all", "any"):
        for c in cond.get(k, []):
            collect_facts(c, out)
    if "not" in cond:
        collect_facts(cond["not"], out)
    return out

def eval_condition(cond, get_fact):
    if "fact" in cond:
        return eval_leaf(cond, get_fact)
    if "all" in cond:
        return all(eval_condition(c, get_fact) for c in cond["all"])
    if "any" in cond:
        return any(eval_condition(c, get_fact) for c in cond["any"])
    if "not" in cond:
        return not eval_condition(cond["not"], get_fact)
    raise CompileError("bad condition")

_MISSING = object()

def eval_leaf(leaf, get_fact):
    fact, op, val = leaf["fact"], leaf["op"], leaf.get("value")
    v = get_fact(fact)
    if op == "is_missing":
        return v is _MISSING or v is None
    if v is _MISSING or v is None:
        return False
    if op == "eq":
        return type(v) is type(val) and v == val
    if op == "neq":
        # type mismatch -> leaf is false (spec 1.4), not true
        if type(v) is not type(val):
            return False
        return v != val
    if op in ("gt", "gte", "lt", "lte"):
        if isinstance(v, bool) or isinstance(val, bool) or not isinstance(v, int) or not isinstance(val, int):
            return False
        return {"gt": v > val, "gte": v >= val, "lt": v < val, "lte": v <= val}[op]
    if op == "in":
        if not isinstance(val, list):
            return False
        return any(type(v) is type(e) and v == e for e in val)
    if op == "not_in":
        if not isinstance(val, list):
            return False
        return not any(type(v) is type(e) and v == e for e in val)
    if op == "contains_any":
        if not isinstance(v, str) or not isinstance(val, list):
            return False
        import unicodedata
        nv = unicodedata.normalize("NFC", v).lower()
        for e in val:
            if not isinstance(e, str):
                continue
            if unicodedata.normalize("NFC", e).lower() in nv:
                return True
        return False
    return False
