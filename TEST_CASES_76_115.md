# Night Watch — আরও ৪০টি সবচেয়ে Critical Test Case (TC-76 থেকে TC-115)

লক্ষ্য: contest থেকে বাদ পড়া ঠেকানো। শুধু HTTP 200 নয়, প্রতিটা test এ সঠিক `decision`, `reason_codes`, `matched_rules`, `actions`, `facts` আর `balance_after` মিলতে হবে। এগুলো আগের ৭৫টির (TC-01–75) সঙ্গে যোগ হবে। মোট ১১৫টি।

## A. Elimination / Deployment — TC-76 থেকে TC-80

### TC-76 — Health endpoint হুবহু
- Scenario: `GET /health` কল করো, সার্ভিস cold start এ থাকলেও।
- Expected: ৯০ সেকেন্ডের মধ্যে HTTP 200, body `{"status":"ok"}`।
- Bug ধরবে: Health এ extra logic, slow startup, ভুল status code। এটা fail করলে প্রথম night ই শুরু হবে না।

### TC-77 — একটাই worker, একটাই instance, জমার পর redeploy নয়
- Scenario: সার্ভিস চালু রেখে একাধিক worker বা instance চালানোর চেষ্টা, আর ১০টার পর redeploy।
- Expected: একটাই প্রসেস, একটাই worker। In-memory state এক জায়গায় থাকবে। ১০টার পর কোনো redeploy বা commit নয় — Rulebook অনুযায়ী deployment বদলালে score শূন্য হতে পারে।
- Bug ধরবে: Multi-worker এ session ভাগ হয়ে যাওয়া, redeploy এ state হারানো।

### TC-78 — ধীর rule compilation, তবু ৮ সেকেন্ডের মধ্যে
- Scenario: ১০০টা rule, ৫ level nested condition সহ একটা ruleset পাঠাও।
- Expected: `/decide` ৮ সেকেন্ডের মধ্যে উত্তর দেবে, stack overflow হবে না।
- Bug ধরবে: Recursive parser এ stack overflow, LLM call এ timeout।

### TC-79 — একসঙ্গে দুটো রাত, ৫০টা করে event
- Scenario: দুটো session একই সময়ে interleaved ভাবে চালাও।
- Expected: প্রতিটা রাতের balance, history, ruleset, hold capacity আলাদা থাকবে। কোনো cross-session leak নয়।
- Bug ধরবে: Global balance, global ruleset, global hold counter।

### TC-80 — Submission checklist, বাদ পড়ার সবচেয়ে সহজ রাস্তা
- Scenario: জমা দেওয়ার আগে যাচাই করো: public HTTPS base URL (localhost বা expiring tunnel নয়), GitHub repo public বা organizer এর সঙ্গে shared, README তে setup, stack আর AI tool এর উল্লেখ, explanation video, সার্ভিস ১২ ডিসেম্বর রাত ১০টা পর্যন্ত চালু।
- Expected: তিনটাই জমা হবে — URL, repo, video। একটাও বাদ গেলে বা URL down থাকলে বাকি নম্বর কোনো কাজে আসবে না।
- Bug ধরবে: ভুল URL, private repo, সার্ভিস বন্ধ হয়ে যাওয়া।

## B. Rule compiler — wording variant — TC-81 থেকে TC-85

### TC-81 — Outcome আগে, condition পরে
- Scenario: একই rule দুইভাবে বলা। A: `If the amount is 50000 Taka or more, decline it as account takeover, and don't check any further rules.` B: `Decline it as account takeover and freeze the account when the amount is at least 50000 Taka. Once that matches, don't check any further rules.`
- Expected: দুটোর compiled rule একই হবে — decision, reason, freeze, stop সহ।
- Bug ধরবে: শুধু একটা sentence template চেনা।

### TC-82 — সংখ্যা আর type নাম
- Scenario: Rule এ `the number 1`, `the string "70000"`, `-5` ব্যবহার করো।
- Expected: `counterparty.is_new eq 1` কখনো match করবে না (boolean সংখ্যা নয়)। `event.amount eq "70000"` ও match করবে না (string সংখ্যা নয়)।
- Bug ধরবে: Type না দেখে মান মেলানো, Python এ `True == 1` ধরা।

### TC-83 — Quoted string, case আর Bangla
- Scenario: Memo তে `"Cash"`, `"ক্যাশ"`, `"BONUS"` আছে। Rule `contains_any` দিয়ে খোঁজে, আরেকটা rule `eq` দিয়ে খোঁজে।
- Expected: `contains_any` এ NFC + lower-case হবে, তাই `cash` আর `Cash` মিলবে। `eq` এ exact, case-sensitive হবে, তাই `Cash` আর `cash` মিলবে না। Bangla অক্ষর হুবহু থাকবে।
- Bug ধরবে: সব জায়গায় lower-case করা, বা Bangla ভেঙে ফেলা।

### TC-84 — একটা element এর list, আর empty list
- Scenario: `is one of "BD"`, `is none of these: "BD"`, `one of an empty list of values, which is never true`।
- Expected: এক element এর `in`/`not_in` ও list হিসেবে কাজ করবে। Empty `in` false, empty `not_in` true।
- Bug ধরবে: এক element কে scalar ধরা, empty list কে error ধরা।

### TC-85 — ৫ level nested condition
- Scenario: `not(all(any(not(...), ...), ...))` ধরনের ৫ level গভীর condition।
- Expected: Nesting হুবহু evaluate হবে, parser depth এ ভাঙবে না।
- Bug ধরবে: Flat parser, bracket/group ভুল বোঝা।

## C. Operator ও type — TC-86 থেকে TC-90

### TC-86 — contains_any এ empty string element
- Scenario: `contains_any` এর list এ `""` আছে, memo present।
- Expected: Empty string যেকোনো present string এ match করবে, তাই true। Memo missing হলে false।
- Bug ধরবে: Empty string কে skip করা।

### TC-87 — in/not_in এ ভিন্ন type এর element
- Scenario: Fact `event.amount` = 50000, list এ `"50000"` আছে। আরেকটা list এ `true` আছে।
- Expected: ভিন্ন type এর element কখনো সমান নয়। `in` false, `not_in` true।
- Bug ধরবে: String কে number এ convert করে মেলানো।

### TC-88 — is_missing: absent বনাম null বনাম present
- Scenario: তিনটা event — memo অনুপস্থিত, memo null, memo `""`। আরেকটা fact এর মান `0`।
- Expected: অনুপস্থিত true, null true, `""` false, `0` false।
- Bug ধরবে: Falsy মানকে missing ধরা।

### TC-89 — eq string exact
- Scenario: `event.rail` = `"NPSB"`। পরীক্ষা করো `"NPSB"`, `"npsb"`, `" NPSB"`, `"NPSB "`।
- Expected: শুধু প্রথমটা true, বাকিগুলো false। Trim করা যাবে না।
- Bug ধরবে: Trim বা lower-case করে মেলানো।

### TC-90 — Boolean বনাম number বনাম string
- Scenario: `counterparty.is_new` = true। পরীক্ষা করো `eq true`, `eq 1`, `eq "true"`।
- Expected: শুধু `eq true` true। বাকি দুটো false।
- Bug ধরবে: Python এ `True == 1` হওয়ার ফাঁদ।

## D. Built-in fact — TC-91 থেকে TC-95

### TC-91 — txn.hour, Dhaka মধ্যরাত
- Scenario: Event ts ২৩:৫৯ আর পরের event ts ০০:০০, দুটোই Dhaka সময়।
- Expected: প্রথমটার `txn.hour` ২৩, পরেরটার ০। UTC দিয়ে হিসাব করলে ভুল হবে।
- Bug ধরবে: UTC hour ব্যবহার, timezone না ধরা।

### TC-92 — txn.geo_is_home exact
- Scenario: `home_geo` Rajshahi, event geo `Rajshahi`, `rajshahi`, `Rajshahi `।
- Expected: শুধু হুবহু মিললে true।
- Bug ধরবে: Case-insensitive বা trim করে মেলানো।

### TC-93 — txn.amount_pct_of_monthly_avg, avg 0
- Scenario: `avg_monthly_out` = 0, amount = 15000।
- Expected: `floor(15000 * 100 / max(1, 0))` = 1500000। Divide by zero হবে না।
- Bug ধরবে: avg 0 হলে crash বা 0 ধরা।

### TC-94 — counterparty.first_seen_days, calendar দিন
- Scenario: `first_seen` ২০২৬-১২-০১, event ২০২৬-১২-১০ ২৩:২০ Dhaka।
- Expected: ৯ দিন। ২৪ ঘণ্টা দিয়ে ভাগ করে হিসাব করলে সময়ের কারণে ৯ বা ১০ ভুল হতে পারে, calendar date দিয়ে হিসাব করতে হবে।
- Bug ধরবে: ২৪ ঘণ্টার ভাগ, UTC date ব্যবহার।

### TC-95 — account.balance, event এর ঠিক আগের balance
- Scenario: Opening ৮০,০০০, প্রথম event ১৫,০০০ HOLD, দ্বিতীয় event এ rule `account.balance` পড়ে।
- Expected: দ্বিতীয় event এর `account.balance` ৬৫,০০০, কারণ HOLD reserve হয়েছে।
- Bug ধরবে: Opening balance সবসময় দেখানো, HOLD কে balance থেকে বাদ না দেওয়া।

## E. Feature — আগে cover হয়নি এমনগুলো — TC-96 থেকে TC-105

### TC-96 — f.agents_90m, distinct agent, current গোনে
- Scenario: একই account এ ৯০ মিনিটে MFS cashout — agent A, agent A, agent B। বর্তমান event ও MFS cashout, agent C।
- Expected: Distinct agent ৩টা (A, B, C), current সহ।
- Bug ধরবে: Count করা (৩টা event) বনাম distinct গোনা, current বাদ দেওয়া।

### TC-97 — f.card_max_120m বনাম f.card_max_30m
- Scenario: একই card এ আগের card payment ২০,০০০, বর্তমান card payment ৩০,০০০।
- Expected: `f.card_max_120m` = ৩০,০০০ (current গোনে), `f.card_max_30m` = ২০,০০০ (current গোনে না)।
- Bug ধরবে: দুটোকে একইভাবে হিসাব করা।

### TC-98 — f.small_card_10m, amount ১০০ বা কম
- Scenario: একই card এ ১০০, ১০১, ৫০ টাকার card payment।
- Expected: Count ২টা (১০০ আর ৫০), ১০১ গোনায় না। বর্তমান event গোনায় না।
- Bug ধরবে: `< 100` ধরা, `<= 100` না ধরা।

### TC-99 — f.devices_60m, distinct device
- Scenario: একই customer ৬০ মিনিটে login — device D1, D1, D2।
- Expected: Distinct device ২টা।
- Bug ধরবে: Login count ৩ ধরা।

### TC-100 — f.dev_people_60m, এক device এ কয়জন
- Scenario: একই device থেকে login/transfer — customer C1, C1, C2।
- Expected: Distinct customer ২জন।
- Bug ধরবে: Account বা device দিয়ে key ভুল করা।

### TC-101 — f.failed_logins_20m বনাম 30m বনাম 60m
- Scenario: Failed login ২৫ মিনিট আগে, আরেকটা ৫ মিনিট আগে।
- Expected: ২০ মিনিটে ১টা, ৩০ মিনিটে ২টা, ৬০ মিনিটে ২টা।
- Bug ধরবে: সব window কে একই ধরা।

### TC-102 — f.mins_since_login বনাম mins_since_fail বনাম mins_since_reset
- Scenario: Successful login ১০ মিনিট আগে, failed login ৫ মিনিট আগে, password reset ২০ মিনিট আগে।
- Expected: তিনটা feature এর মান আলাদা — ১০, ৫, ২০।
- Bug ধরবে: সব login কে একসঙ্গে ধরা, success/fail না আলাদা করা।

### TC-103 — f.last_memo বনাম f.last_out_memo
- Scenario: Transfer memo `A`, তারপর MFS cashout memo `B`, তারপর বর্তমান event।
- Expected: `f.last_memo` = `A` (শুধু transfer), `f.last_out_memo` = `B` (transfer বা MFS)।
- Bug ধরবে: দুটোকে একই ধরা।

### TC-104 — f.out_new_sum_90m, শুধু নতুন payee
- Scenario: ৯০ মিনিটে transfer — নতুন payee ১০,০০০, পুরোনো payee ২০,০০০, নতুন payee ৫,০০০।
- Expected: Sum ১৫,০০০, পুরোনো payee এর ২০,০০০ গোনায় না। বর্তমান event গোনায় না।
- Bug ধরবে: সব transfer যোগ করা।

### TC-105 — f.cust_amt_60m, login এর amount নেই
- Scenario: একই customer ৬০ মিনিটে transfer ১০,০০০, login (কোনো amount নেই), transfer ৫,০০০।
- Expected: Sum ১৫,০০০। Login skip হবে, error হবে না।
- Bug ধরবে: Amount নেই বলে crash, বা login কে ০ ধরে ভুল করা।

## F. Banking / ledger edge — TC-106 থেকে TC-110

### TC-106 — Balance হুবহু amount এর সমান
- Scenario: Balance ১৫,০০০, transfer ১৫,০০০।
- Expected: `INSUFFICIENT_FUNDS` নয়। Balance amount এর চেয়ে কম হলেই শুধু decline। Rule পাস করলে APPROVE, `balance_after` ০।
- Bug ধরবে: `<=` দিয়ে চেক করা।

### TC-107 — Amount ১ আর খুব বড় amount
- Scenario: Amount ১ টাকা, আরেকটা event এ amount ৯০০৭১৯৯২৫৪৭৪০৯৯৩।
- Expected: দুটোই valid, exact integer precision থাকবে।
- Bug ধরবে: ১ কে invalid ধরা, বড় সংখ্যায় precision হারানো।

### TC-108 — INTERNAL transfer, অজানা receiver
- Scenario: INTERNAL transfer, `counterparty.account_id` config.accounts এ নেই।
- Expected: HTTP 400 `UNKNOWN_ACCOUNT`।
- Bug ধরবে: INTERNAL কে সবসময় valid ধরা।

### TC-109 — INTERNAL rail, কিন্তু payee বাইরের ব্যাংক
- Scenario: Rail INTERNAL, কিন্তু `counterparty.account_id` X-… (বাইরের ব্যাংক)।
- Expected: HTTP 400 `UNKNOWN_ACCOUNT`, কারণ INTERNAL এর payee config এ থাকা A-… হতে হবে।
- Bug ধরবে: Rail না দেখে শুধু account দেখা।

### TC-110 — Hold capacity, ঘণ্টা বদল
- Scenario: `hold_capacity_per_hour` = ১। ২৩:৫৯ এ একটা HOLD, ০০:০০ এ আরেকটা HOLD চায়।
- Expected: দুটোই HOLD হবে, কারণ Dhaka ঘণ্টা বদলে গেছে। Capacity প্রতি ঘণ্টায় আলাদা।
- Bug ধরবে: সারা রাতের জন্য একটাই counter রাখা।

## G. Analyst / freeze / verdict edge — TC-111 থেকে TC-115

### TC-111 — Verdict ভবিষ্যতের বা হারানো seq এর ওপর
- Scenario: `ref_seq` এমন একটা seq, যা এখনো process হয়নি, বা gap timeout এ ছেড়ে দেওয়া হয়েছে।
- Expected: কোনো money effect নয়। Verdict ACK দেবে, state বদলাবে না।
- Bug ধরবে: ভবিষ্যতের event কে resolve করার চেষ্টা, crash।

### TC-112 — Verdict money-in event এর ওপর
- Scenario: SALARY_CREDIT APPROVE হয়েছিল, তারপর তার ওপর FRAUD verdict।
- Expected: কোনো money effect নয়, কারণ সেটা HOLD ছিল না। Credit ফেরত যাবে না।
- Bug ধরবে: সব verdict এ টাকা ফেরত দেওয়া।

### TC-113 — Verdict APPROVE transfer এর ওপর FRAUD
- Scenario: Transfer APPROVE হয়েছিল, তারপর FRAUD verdict।
- Expected: Approved টাকা reverse হবে না। কিন্তু payee `confirmed_fraud` হয়ে যাবে, পরের transfer এ সেটা true থাকবে।
- Bug ধরবে: Approve করা টাকা ফেরত দেওয়া, বা payee কে mark না করা।

### TC-114 — Freeze এর পর money-in আর money-out
- Scenario: DECLINE + freeze এ account freeze হলো। তারপর SALARY_CREDIT, তারপর TRANSFER।
- Expected: Salary APPROVE হবে, balance বাড়বে। Transfer `ACCOUNT_FROZEN` এ DECLINE হবে।
- Bug ধরবে: Freeze হলে সব event বন্ধ করা।

### TC-115 — একাধিক HOLD, verdict উল্টো ক্রমে
- Scenario: Seq ২ এ ২০,০০০ HOLD, seq ৪ এ ৩০,০০০ HOLD। Verdict প্রথমে seq ৪ এর LEGIT, তারপর seq ২ এর FRAUD।
- Expected: Seq ৪ capture হবে, seq ২ release হবে। Final balance opening থেকে শুধু ৩০,০০০ কমবে। কোনো double effect নয়।
- Bug ধরবে: Verdict এর ক্রম ধরে নেওয়া, একটা resolve করলে আরেকটা ভুল হওয়া।

## Release-blocking

এই ৪০টার মধ্যে এগুলো fail করলে জমা দেওয়া যাবে না: TC-76, TC-77, TC-80, TC-95, TC-106, TC-110, TC-111, TC-113, TC-115। বাকিগুলোও গুরুত্বপূর্ণ, কিন্তু এগুলো fail করলে balance, freeze বা contest থেকেই বাদ পড়ার ঝুঁকি।
