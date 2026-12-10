# Night Watch — বিস্তারিত ডিজাইন পরিকল্পনা

## ০. অবস্থা ও সময়

- ইভেন্ট: RUET CSE Fest 2K27, Byte City, Mission 01
- জমা: ১০ ডিসেম্বর ২০২৬, রাত ১০টা। এখন ১৯:২০, হাতে প্রায় ২ ঘণ্টা ৪০ মিনিট।
- সার্ভিস চালু রাখতে হবে ১২ ডিসেম্বর রাত ১০টা পর্যন্ত। জমার পর কোনো রিডিপ্লয় নয়।
- এই চ্যাটে যা পাওয়া গেছে: Problem Statement (১৭ পাতা), Rule Language (১৬ পাতা)।
- এই চ্যাটে যা পাওয়া যায়নি: `Night_Watch_Night_0.json`, Participant Guidelines। দুটো জিপ byte-identical বলে জানানো হয়েছে, কিন্তু এই চ্যাটে জিপ বা Night 0 ফাইল আসেনি। Night 0 ছাড়া পূর্ণ যাচাই সম্ভব নয়।

## ১. লক্ষ্য

একটাই HTTPS সার্ভিস বানানো, যা গ্রেডারের লুকানো রাতগুলোতে প্রতিটা ইভেন্টের ঠিক একটাই সঠিক উত্তর দেবে। নিজের কোনো ফ্রড লজিক যোগ করা যাবে না। শুধু অফিসিয়াল রুল হুবহু প্রয়োগ করলেই পূর্ণ নম্বর।

স্কোরিং: Facts ১৮, Rule engine ১৪, Concurrency ১২, Out-of-order ১২, Consequences ১২, Ledger ১০, Idempotency ৯, Validation ৭, Isolation ৬। মোট ১০০।

## ২. স্ট্যাক সিদ্ধান্ত

- **Python 3.12 + FastAPI + Uvicorn**, একটাই প্রসেস, একটাই worker।
- **In-memory state, কোনো ডাটাবেস নয়।** প্রতিটা রাত আলাদা session, রাত শেষ হলে state মুছে ফেলা যায়। ডাটাবেসে গেলে latency ও concurrency জটিলতা বাড়বে।
- একাধিক worker চালানো যাবে না, কারণ তাতে একই session দুই worker এ ভাগ হয়ে যাবে।
- রুল পার্সার: **hand-written deterministic parser প্রধান**, LLM নয়। কারণ: ৮ সেকেন্ডের সীমা, deterministic উত্তর চাই, LLM এর latency ও অনিশ্চয়তা ঝুঁকি। LLM শুধু ডেভেলপমেন্টের সময় phrase template বানাতে সাহায্য করতে পারে, runtime এ নয়।
- মেমো কখনো LLM prompt এ যাবে না। মেমো শুধু ডেটা।

## ৩. ফাইল কাঠামো

```
night-watch/
  app/
    main.py            # FastAPI app, /health, /decide
    sessions.py        # SessionState, ordering, buffer, gap timer
    validation.py      # 400/409 চেক
    rules/
      compiler.py      # English text -> compiled rule
      phrases.py       # keyword phrase mapping
      evaluator.py     # condition tree মূল্যায়ন
      features.py      # f.* ফিচার হিসাব
      facts.py         # event.*, built-in, facts সংগ্রহ
    ledger.py          # balance, hold, freeze, capacity, verdict
    pipeline.py        # ৭ ধাপের decision pipeline
  tests/
    test_night0.py     # Night 0 replay
    test_features.py
    test_ordering.py
    test_concurrency.py
    test_validation.py
  requirements.txt
  README.md
```

## ৪. SessionState

প্রতি `session_id` এর জন্য আলাদা অবজেক্ট:

- `config`: accounts, opening balance, hold_capacity_per_hour, gap_timeout_ms, night_start/end
- `ruleset`: live compiled ruleset + default, version
- `expected_seq`: পরের যে seq প্রসেস করতে হবে
- `buffer`: dict seq -> event (এখনো সময় হয়নি এমন)
- `responses`: dict seq -> (status, body) — duplicate এর জন্য
- `payload_hash`: dict seq -> canonical payload hash — PAYLOAD_MISMATCH এর জন্য
- `given_up`: set seq — যেগুলো gap timeout এ ছেড়ে দেওয়া হয়েছে
- `history`: seq ক্রমে প্রসেস হওয়া valid, non-duplicate ইভেন্টের তালিকা
- `balances`: account_id -> available balance
- `holds`: dict ref_seq -> {account_id, amount, receiver_account_id বা null, status: open/resolved}
- `holds_per_hour`: dict Dhaka hour -> count
- `frozen`: set account_id
- `confirmed_fraud_payees`: set counterparty.account_id
- `lock`: asyncio.Lock — প্রতি session এ একটা
- `closed`: SESSION_END পেয়েছে কি না

Global dict `sessions`, তার জন্য আলাদা lock। ভিন্ন session সমান্তরালে চলবে, একই session এর সব কাজ একটাই lock এর ভেতরে, seq ক্রমে।

## ৫. Ordering, gap, duplicate, stale

এটাই Out-of-order ১২ নম্বরের মূল।

1. SESSION_START ছাড়া কোনো session এর ইভেন্ট এলে `400 UNKNOWN_SESSION`।
2. `seq` যদি `responses` এ থাকে:
   - payload একই হলে প্রথম উত্তরের status ও body হুবহু ফেরত। কোনো state বদল নয়।
   - payload আলাদা হলে `409 PAYLOAD_MISMATCH`।
   - Payload তুলনায় `received_at` বাদ দেওয়ার সিদ্ধান্ত নিতে হবে। Night 0 দিয়ে যাচাই করতে হবে। কারণ duplicate delivery তে `received_at` বদলাতে পারে, আবার grader সেটাকে payload এর অংশ ধরতেও পারে। এটা একটা খোলা ঝুঁকি।
3. `seq < expected_seq` এবং `given_up` এ থাকলে `409 STALE_SEQ`।
4. `seq > expected_seq` হলে buffer এ রাখো, HTTP response আটকে রাখো। ১৫০০ ms অপেক্ষা করো মিসিং seq এর জন্য। সময় শেষ হলে মিসিং seq কে `given_up` ধরো, `expected_seq` এগিয়ে নাও, buffer থেকে ক্রমে প্রসেস করো।
5. `seq == expected_seq` হলে সঙ্গে সঙ্গে প্রসেস করো, তারপর buffer এ থাকা পরের seq গুলো ক্রমে প্রসেস করো।
6. Invalid ইভেন্ট (400) কোনো state বদলায় না, seq এর জায়গা নেয় না, `responses` এ জমা হয় না। পরে একই seq এ valid ইভেন্ট আসতে পারে।
7. 422 (COMPILATION_FAILED) আলাদা: এটা seq এর জায়গা নেয়। SESSION_START ব্যর্থ হলে রাত থাকে, config ও accounts থাকে, কিন্তু কোনো রুল থাকে না — rule engine এ গেলে default প্রয়োগ হয়। RULES_UPDATE ব্যর্থ হলে আগের ruleset বহাল থাকে।
8. প্রতি `/decide` ৮ সেকেন্ডের ভেতরে উত্তর দিতে হবে, আটকে রাখা ইভেন্ট সহ। Gap ১৫০০ ms, তাই এটা সম্ভব। তবে timer এর জন্য `asyncio.sleep`, thread block নয়।

Night 0 উদাহরণ: seq ৪ আগে, seq ৩ পরে আসে। দুটোই ACK। অর্থাৎ seq ৪ কে buffer করে seq ৩ এর জন্য অপেক্ষা করতে হবে, তারপর ৩, ৪ ক্রমে প্রসেস করতে হবে।

## ৬. Validation ক্রম

প্রতিটা invalid টেস্ট ইভেন্টে ঠিক একটাই সমস্যা থাকে, তাই ক্রম খুব গুরুত্বপূর্ণ নয়। তবু একটা স্থির ক্রম রাখো:

1. Body valid JSON object নয় → `400 MALFORMED_JSON`
2. `type` অজানা → `400 UNKNOWN_TYPE`
3. Required field অনুপস্থিত বা null → `400 MISSING_FIELD`
4. Field এর type ভুল বা অসম্ভব মান (non-positive amount, অজানা rail, ভুল timestamp) → `400 INVALID_FIELD`
5. `session_id` এর SESSION_START হয়নি → `400 UNKNOWN_SESSION`
6. Money event এর `account_id`, বা INTERNAL transfer এর `counterparty.account_id`, config.accounts এ নেই → `400 UNKNOWN_ACCOUNT`

মনে রাখতে হবে: `memo` optional, অনুপস্থিত বা null হতে পারে। `counterparty.first_seen` key থাকতেই হবে, মান null হতে পারে। Document এ নেই এমন field উপেক্ষা করো।

## ৭. Rule compiler — English থেকে exact rule

ইনপুট ruleset: `{version, default: {decision, reason}, rules: [{id, priority, enabled, text}]}`।

### ৭.১ সাজানো

- `enabled == false` হলে পুরো বাদ।
- বাকিগুলো `priority` ascending, tie হলে `id` ascending code-point ক্রমে।

### ৭.২ Text পার্স করা

প্রতিটা text এ তিনটা অংশ থাকে: condition, outcome, stop।

Outcome শনাক্তকরণ:
- Decision: `approve it` / `hold it (for the analysts)` / `decline it`
- Reason: `as an account takeover` / `as mule activity` / `as a social engineering scam` / `as card testing` / `as a dormant reactivation` / `with no fraud reason`
- Freeze: `and freeze the account` থাকলে true, না থাকলে false। শুধু DECLINE রুলে।
- Stop: `and don't check any further rules` = true, `and keep checking the rest` = false। সবসময় বলা থাকে।

Condition পার্স করা — recursive:
- `all of these: ...`, `any one of these: ...`, `three things: ...` — তালিকা
- `both ... and ...` = all, `either ... or ...` = any
- `it is not the case that ...` = not, পুরো গ্রুপের ওপর একবার
- Leaf: একটা fact phrase + operator phrase + value

Operator phrase:
- `gte`: `X or more`, `at least X`
- `lte`: `X or less`, `no more than X`
- `gt`: `more than X`
- `lt`: `less than X`
- `eq`: `is equal to`, `is`
- `neq`: `is not equal to`, `is something other than`
- `in`: `is one of`
- `not_in`: `is none of`
- `contains_any`: `contains any of these, ignoring case: ...`
- `is_missing`: `is missing or null`
- `over`, `under`, `above`, `below`, `up to`, `within`, `between` — কখনো ব্যবহৃত হয় না। এগুলো দেখলে সেটা অন্য operator এর ভুল ব্যাখ্যা হবে।

Value:
- সংখ্যা সবসময় digit এ, যেমন 50000, 60, -5। কখনো spelled out নয়।
- Open text value double quote এ, case ও Bangla সহ হুবহু: `"Cash"`, `"GROCERY"`।
- Enum plain words এ আসতে পারে, ঠিক একটা মানের সঙ্গে মেলে: `sent by RTGS`, `elderly customers`, `aged 60 or more` = `60+`।
- Type আলাদা করে বলা থাকলে সেটা মানতে হবে: `the number 1` বনাম `the string "7000"`। Boolean true/false, null হলো null।
- Empty list/group: `one of an empty list of values, which is never true`, `all of an empty list of conditions are met, which is always true`। অর্থাৎ in = false, not_in = true, all [] = true, any [] = false।

### ৭.৩ Keyword phrase mapping

প্রতিটা phrase কে ঠিক একটা keyword এর সঙ্গে মেলাতে হবে। ভুল মিল মানেই ভুল decision।

Event field গুলো: `event.type`, `event.amount`, `event.account_id`, `event.customer.id`, `event.customer.segment`, `event.customer.age_band`, `event.customer.account_age_days`, `event.customer.last_active_days`, `event.customer.avg_monthly_out`, `event.customer.home_geo`, `event.geo`, `event.device_id`, `event.rail`, `event.memo`, `event.counterparty.account_id`, `event.counterparty.bank`, `event.counterparty.name`, `event.counterparty.first_seen`, `event.agent_id`, `event.card_id`, `event.merchant.id`, `event.merchant.category`, `event.merchant.country`, `event.entry_mode`, `event.biller_category`, `event.source`, `event.source_country`, `event.success`, `event.old_device_id`, `event.new_device_id`, `event.method`, `event.beneficiary.account_id`, `event.beneficiary.bank`, `event.beneficiary.name`, `event.ref_seq`, `event.verdict`।

Built-in: `account.balance`, `txn.hour`, `txn.geo_is_home`, `txn.amount_pct_of_monthly_avg`, `counterparty.is_new`, `counterparty.first_seen_days`, `counterparty.confirmed_fraud`, `counterparty.mins_since_beneficiary_add`।

Features: নিচে §৮ দেখো।

Table এ নেই এমন কিছু উল্লেখ থাকলে সেটা missing fact। নিজে থেকে কোনো feature বানানো যাবে না। Missing fact এর leaf কে `__unknown__` হিসেবে compile করো, যার মান সবসময় missing।

### ৭.৪ Compile ব্যর্থ হলে

কোনো একটা rule ও parse না হলে পুরো ruleset 422। SESSION_START বা RULES_UPDATE এ শুধু এটা allowed। কখনো অনুমান করে চালানো যাবে না, কারণ ভুল translation প্রতিটা পরের ইভেন্টে নম্বর কাটবে।

## ৮. Facts ও features

`facts` response এ শুধু সেগুলোই যাবে, যেগুলো live ruleset এর enabled রুল পড়ে। `event.*` field কখনো facts এ যাবে না। Missing হলে null।

### ৮.১ Built-in হিসাব

- `account.balance`: এই ইভেন্টের ঠিক আগে account এর available balance। শুধু money-out।
- `txn.hour`: event `ts` এর Dhaka ঘণ্টা, ০-২৩। শুধু money-out।
- `txn.geo_is_home`: `geo == customer.home_geo`, exact match। geo আছে এমন money-out এ।
- `txn.amount_pct_of_monthly_avg`: `floor(amount * 100 / max(1, avg_monthly_out))`।
- `counterparty.is_new`: `first_seen is null`। শুধু TRANSFER।
- `counterparty.first_seen_days`: Dhaka calendar এ কত দিন আগে first_seen। null হলে missing।
- `counterparty.confirmed_fraud`: payee আগে FRAUD verdict পেয়েছে কি না। শুধু TRANSFER।
- `counterparty.mins_since_beneficiary_add`: এই customer শেষবার কখন এই payee কে beneficiary হিসেবে যোগ করেছে, সেখান থেকে পুরো মিনিট। না থাকলে missing।

### ৮.২ Feature হিসাবের সাধারণ নিয়ম

- History = এই রাতে seq ক্রমে ইতিমধ্যে প্রসেস হওয়া valid, non-duplicate ইভেন্ট। Decision যাই হোক, সব গোনায়। হারানো, invalid, duplicate গোনায় না।
- Feature দেখে রাতের শুরু থেকে সবকিছু, এমনকি RULES_UPDATE এর আগের ইভেন্টও।
- Key মিলতে হবে: একই account, customer, card, device বা payee। বর্তমান ইভেন্টে সেই key না থাকলে feature missing। অতীত ইভেন্টে key না থাকলে সেটা গোনায় না।
- Window: `[t-W, t]`, দুই প্রান্ত সহ। `ts` দিয়ে হিসাব, `received_at` দিয়ে নয়।
- Minutes since: পুরো মিনিট, floor।

### ৮.৩ Current event গোনে কি না — সবচেয়ে বিপজ্জনক জায়গা

Current event গোনে:
- `f.agents_90m`, `f.card_max_120m`, `f.cp_senders_30m`, `f.out_sum_30m_inc`, `f.senders_15m`, `f.senders_to_cp_60m`

Current event গোনে না (বাকি সব count/sum/max):
- `f.bills_20m`, `f.card_30m`, `f.card_cnt_5m`, `f.card_count_10m`, `f.card_max_30m`, `f.card_txn_15m`, `f.cash_count_60m`, `f.cash_max_45m`, `f.cashouts_10m`, `f.cust_amt_60m`, `f.dev_big_60m`, `f.dev_fail_30m`, `f.dev_people_60m`, `f.devices_60m`, `f.failed_25m`, `f.failed_logins_{20,30,45,60}m`, `f.out_cnt_60m`, `f.out_count_{10,15,20,25,30}m`, `f.out_new_sum_90m`, `f.out_sum_{15,30,60,90}m`, `f.payers_60m`, `f.small_card_10m`, `f.tr_max_60m`

Last/mins_since ফিচারগুলো সবসময় earlier event দেখে:
- `f.last_memo`, `f.last_out_memo`, `f.last_reset_method`, `f.new_device`
- `f.mins_since_device_change`, `f.mins_since_fail`, `f.mins_since_login`, `f.mins_since_out`, `f.mins_since_reset`, `f.mins_since_sim_swap`

### ৮.৪ কাছাকাছি নামের পার্থক্য

- `f.card_30m` (count, current নয়) বনাম `f.card_max_30m` (max, current নয়) বনাম `f.card_max_120m` (max, current গোনে)।
- `f.failed_25m` বনাম `f.failed_logins_45m` — window ও নাম আলাদা, কিন্তু একই সংজ্ঞা।
- `f.payers_60m` (current নয়) বনাম `f.senders_to_cp_60m` (current গোনে) বনাম `f.senders_15m` (15m, current গোনে)।
- `f.out_sum_30m` (current নয়) বনাম `f.out_sum_30m_inc` (current গোনে)।
- `f.out_count_10m` বনাম `f.out_cnt_60m` — শুধু window আলাদা নয়, নামের ধরনও আলাদা।

প্রতিটা feature এর জন্য আলাদা unit test লিখতে হবে, নাম দেখে অনুমান করা যাবে না।

### ৮.৫ Evaluator নিয়ম

- Missing/null/ভুল type fact হলে `is_missing` ছাড়া সব operator false। এর মধ্যে `neq` ও `not_in` ও আছে। তারপর `not` থাকলে সেটা true হয়ে যাবে।
- Boolean সংখ্যা নয়। `counterparty.is_new == 1` কখনো match করবে না।
- `in`/`not_in` এ ভিন্ন type এর element কখনো সমান নয়।
- `contains_any`: Unicode NFC + lower-case দুই পাশে, substring মিল। Empty string element যেকোনো present string এ মিলবে। Fact string না হলে false।
- সংখ্যা ৩২-bit ছাড়িয়ে যেতে পারে, Python int ব্যবহার করো।

## ৯. Decision pipeline — ঠিক এই ক্রমে

Money event এর জন্য:

1. **Money in** (SALARY_CREDIT, REMITTANCE_IN): credit করো, `APPROVE`, `["NONE"]`, কোনো রুল নয়। Frozen account এও credit হবে।
2. **Frozen**: `DECLINE`, `["ACCOUNT_FROZEN"]`, matched_rules [], actions []।
3. **Insufficient funds**: available balance < amount হলে `DECLINE`, `["INSUFFICIENT_FUNDS"]`।
4. **Rule engine**: live ruleset ক্রমে চালাও। **খোলা প্রশ্ন — একাধিক rule match করলে চূড়ান্ত decision কী হবে, PDF এ সরাসরি বলা নেই।** Default শুধু বলা আছে কোনো rule না মিললে। `matched_rules` evaluation order এ সব matched rule এর id, `reason_codes` matched rule গুলো থেকে, আর freeze `any matched DECLINE rule` এর — এগুলো বলা আছে। কিন্তু first-match না last-match, তা বলা নেই। Night 0 তে একটাই rule match করে (seq 6 এ শুধু R-ATO-03), তাই Night 0 দিয়ে এটা যাচাই করা যায় না। বাস্তবায়নের সিদ্ধান্ত, priority এর অর্থ থেকে: priority কম মানে উচ্চ অগ্রাধিকার, তাই **প্রথম matched rule এর decision ই চূড়ান্ত decision**। Stop rule মিললে সেখানেই থামো, না মিললে পরের rule গুলোও দেখো — শুধু `matched_rules`, `reason_codes` আর freeze এর জন্য, decision বদলাবে না। `reason_codes` = সব matched rule এর reason, evaluation order এ। Freeze = চূড়ান্ত decision DECLINE হলে এবং যেকোনো matched DECLINE rule এর freeze true হলে। লুকানো রাতে rule গুলো পরস্পরবিরোধী না হলে এই পার্থক্য কোনো নম্বর কাটবে না।
5. **Hold capacity**: decision HOLD হলে, event এর Dhaka hour এর capacity দেখো। শেষ হয়ে গেলে decision APPROVE হয়ে যাবে, reason `["HOLD_CAPACITY_EXCEEDED"]`, matched_rules অপরিবর্তিত।
6. **Freeze**: চূড়ান্ত decision DECLINE এবং যেকোনো matched DECLINE rule এর freeze true হলে actions `[{"type":"FREEZE","account_id":...}]`, account frozen হয়ে যাবে।
7. **Apply ও store**: APPROVE হলে debit, HOLD হলে reserve, DECLINE হলে কিছু নয়। `balance_after` সেট করো, response seq অনুযায়ী store করো।

Non-money event: সবসময় `{"decision":"ACK","reason_codes":["NONE"],"matched_rules":[],"actions":[]}`। তবে ANALYST_VERDICT, BENEFICIARY_ADD ইত্যাদির side effect আলাদা ভাবে handle করতে হবে।

INTERNAL transfer: APPROVE হলে receiver account এ সঙ্গে সঙ্গে credit। HOLD হলে শুধু LEGIT verdict এ credit। DECLINE হলে কিছু নয়।

## ১০. HOLD, capacity, verdict, freeze

- Capacity: প্রতি Dhaka clock hour এ `hold_capacity_per_hour` টা HOLD। শুধু চূড়ান্ত HOLD গোনে। HOLD থেকে APPROVE হয়ে গেলে গোনে না। Verdict এ resolve হলেও capacity ফেরত আসে না।
- HOLD open থাকতে analyst verdict:
  - FRAUD: reserved টাকা sender কে ফেরত। INTERNAL হলে receiver কিছু পায় না।
  - LEGIT: reservation চূড়ান্ত debit। INTERNAL হলে receiver কে credit।
  - HOLD নয়, আগেই resolve হয়েছে, কখনো প্রসেস হয়নি, given up, ভবিষ্যতের event, বা money event নয় — verdict এর কোনো money effect নেই।
  - একই verdict দুবার এলে দ্বিতীয়বার কিছু বদলায় না।
- FRAUD verdict TRANSFER এর ওপর হলে, সেই payee `confirmed_fraud` হয়ে যায়, decision যাই হোক।
- Freeze: রাতের বাকি সময়ের জন্য স্থায়ী, ওঠানো যায় না। Money in এ কোনো বাধা নেই।

## ১১. Concurrency ও ledger

- প্রতি session এ একটা lock, সব mutation সেই lock এর ভেতরে।
- Balance check ও debit একই critical section এ হতে হবে। Check করে lock ছাড়লে overdraft হবে।
- ৩০টা concurrent request একই account এ এলে সেগুলো seq ক্রমে সিরিয়াল হবে, parallel নয়। এটা ইচ্ছাকৃত, correctness এর জন্য।
- `balance_after` = available balance, অর্থাৎ opening + credit - approved debit - open hold।

## ১২. Night 0 — যাচাইয়ের সোনার মানদণ্ড

তোমার দেওয়া walkthrough অনুযায়ী:

- seq ৪ আগে, seq ৩ পরে আসে। দুটোই ACK। অর্থাৎ ordering buffer ঠিক আছে।
- seq ৫ RULES_UPDATE: নতুন রুল failed login পড়ে। সেটা update এর আগের login ও গোনে।
- seq ৬: ১৫,০০০ টাকা TRANSFER, SIM swap ১৫ মিনিট আগে, ৪৫ মিনিটে ২টা failed login, নতুন payee।
- R-ATO-02 match করে না: amount ৫০,০০০ এর কম, আর গত ১০ মিনিটে কোনো outgoing নেই।
- R-ATO-03 match করে: HOLD, `ACCOUNT_TAKEOVER`, `balance_after` ৬৫,০০০। অর্থাৎ opening balance ছিল ৮০,০০০, ১৫,০০০ reserve হয়েছে।
- `saved_reference` -২২,৫০০ = -১.৫ × ১৫,০০০। এই transfer বৈধ ছিল, তবু রুল অনুযায়ী HOLD করায় Taka স্কোর নেগেটিভ। কিন্তু অফিসিয়াল রুল হুবহু মানলেই পূর্ণ নম্বর। নিজের বিচারে ছেড়ে দিলে Taka বাড়ত, কিন্তু rule engine নম্বর যেত।

Night 0 ফাইল হাতে পেলে প্রথম কাজ: পুরো ফাইল replay করে প্রতিটা delivery এর status ও body হুবহু মেলানো। একটা field ও না মিললে সেটা বাগ, অনুমান নয়।

## ১৩. বাস্তবায়ন ক্রম — সময় বরাদ্দ

১৯:২০-১৯:৪০ — Skeleton: FastAPI, /health, /decide, session state, ordering buffer, duplicate/stale, validation।
১৯:৪০-২০:২০ — Rule compiler + facts/features। এটাই সবচেয়ে বড় নম্বর (১৮+১৪)।
২০:২০-২০:৫০ — Pipeline, ledger, hold capacity, verdict, freeze, INTERNAL।
২০:৫০-২১:২০ — Night 0 replay + unit test + bug fix। Night 0 ফাইল না থাকলে নিজে হাতে বানানো ছোট রাত দিয়ে পরীক্ষা।
২১:২০-২১:৪৫ — Deploy, public HTTPS, smoke test, /health।
২১:৪৫-২২:০০ — Submit: base URL, GitHub repo, README, explanation video।

যদি সময় কমে যায়, কাটার ক্রম: প্রথমে video, তারপর অতিরিক্ত feature, কখনোই ordering, ledger বা rule compiler নয়।

## ১৪. Deployment

- একটাই instance, একটাই worker। Render / Fly.io / Railway যেকোনো একটা, যেখানে HTTPS public URL পাওয়া যায়।
- Cold start ৯০ সেকেন্ড পর্যন্ত allowed, তবু keep-alive রাখো।
- ১২ ডিসেম্বর রাত ১০টা পর্যন্ত up রাখতে হবে। Free tier sleep করলে সেটা ঝুঁকি — health check দিয়ে জাগিয়ে রাখার ব্যবস্থা রাখো।
- Localhost বা expiring tunnel গ্রহণযোগ্য নয়।
- GitHub repo public বা organizer এর সঙ্গে shared, README তে setup, stack, AI tool এর উল্লেখ।

## ১৫. ঝুঁকি ও খোলা সিদ্ধান্ত

1. Payload তুলনায় `received_at` ধরতে হবে কি না — Night 0 দিয়ে যাচাই দরকার।
2. Gap timer ঠিক কখন শুরু হয় — মিসিং seq এর slot থেকে, নাকি পরের event আসার সময় থেকে।
3. Rule text এর phrase variation — Night 0 এর বাইরে লুকানো রাতে নতুন wording আসবে। Deterministic parser এ প্রতিটা নতুন phrase এর জন্য mapping লাগবে।
4. `first_seen_days` calendar হিসাব — Dhaka date দিয়ে, ২৪ ঘণ্টা দিয়ে নয়।
5. Hold capacity এর hour — event `ts` এর Dhaka hour, wall clock নয়।

এই পাঁচটার কোনোটাতেই অনুমান করে এগোনো যাবে না। Night 0 ফাইল পেলে ১ ও ২ নম্বর যাচাই করা যাবে। বাকিগুলো Rule Language এর সংজ্ঞা হুবহু মেনে চলতে হবে।
