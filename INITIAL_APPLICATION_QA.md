# Initial subscription — connected local application QA

Base `42700408a3b4bf63e9714af189c5f917c6874d68`. Existing hosted baseline remains `6f3e98a41edbd41d3f5bccdca19c6641cd6dea8b`. Nothing is enabled by default; no real Stripe provider is implemented.

## Connected path
The actual AeriQuote Flask app now exposes an explicitly installed local QA path:
1. Normal owner login and the existing active-session/auth-version check.
2. GET `/api/subscriptions/initial` obtains a session CSRF token and own-business status.
3. POST the same route with only an approved plan, same-origin header and token. The business/customer/account/price/amount come from server-owned records/catalog, not the client. Employees, head office, disabled sessions and foreign tab contexts cannot purchase. Paid/complimentary accounts and plan changes on pending intents are refused.
4. Persist one checkout intent per business BEFORE the replaceable provider call. The intent ID is the stable provider idempotency key. The persisted fictional provider can simulate creation followed by a lost response and return the same checkout after restart.
5. Exact test-mode signature-authenticated webhook bytes enter the existing durable inbox. Only this configured hook bypasses app login. It does not apply benefits.
6. The separate app worker retrieves Checkout and canonical objects, verifies their links to the stored intent, persists a trusted binding, and invokes the existing reconciliation/allowance transaction. No browser or webhook snapshot supplies trusted paid facts.
7. The status and `/subscription/return` handlers only read own-business state. Redirect/query success flags never activate a plan. The verified status derives from the server grant.

The worker retries unfinished provider/binding/inbox work after process restart. Bounded checkout and receipt batches rotate by attempt count so old pending work cannot indefinitely starve newer work. Fulfilled checkouts are skipped; unsupported/conflicting checkout facts are held for explicit review. Only the receipt scheduler's ordering changed in the prior transaction module.

## Compatible reuse and scope
Reuses `payment_free_orders.owner`, existing app owner/session authorization, canonical complete-list/integer/require helpers from `stripe_fixture_boundary`, the existing signature inbox and exactly-once reconciler. Inspected earlier `durable_fixture_payments` and its binding/replay model; it is a separate psycopg2/JSON fictional journal, not an app Checkout implementation. The old `stripe_fixture_boundary.normalize()` is pinned to `2026-10-28.endive`; it is NOT called, repinned or represented as current API verification. The inbox's existing `2026-11-18.endive` test event contract remains unchanged.

Canonical verification uses an explicit **initial-canonical-v1 fictional adapter contract**, with linked customer/Checkout/subscription/initial invoice/price/line/payment allocation/PaymentIntent/charge facts. It checks exact USD amount/period, complete lists, succeeded settlement, captured non-refunded/non-disputed charge and no tax/discount/credit adjustments. It is replaceable, but it is NOT an implemented or verified real Stripe object parser. Unpaid/authentication-required fixtures remain pending without another checkout/payment.

`app.py` changes are limited to DBCompat.rollback, the guarded fixture installer and one exact installed-webhook exception before normal login checks. The installer requires `AERIQUOTE_INITIAL_SUBSCRIPTION_QA=1`, a loopback PostgreSQL host and an explicitly fictional provider. It has no default provider or automatic installation. Root dependencies/TLS and all existing account/extra protections are unchanged. The browser-facing public pricing/Checkout site remains purchasing-unavailable; this round connects the **local application API/worker path**, not live customer-facing Stripe Checkout.

## Running the focused QA
Only in existing musical doodle, use the retained stopped fictional PostgreSQL cluster and `python3 tests/test_initial_subscription_full_app.py`. The harness starts a loopback-only TLS database and the actual app in a separate child process, logs in fictional owners/employees over HTTP, runs separate worker processes, and stops its own servers/database while retaining fixtures. No browser UI, email, imagery or Stripe requests. The QA-only official Stripe SDK installed earlier validates locally signed test webhook bytes.

Actual server restart is tested. A lost provider-create acknowledgement is injected after a real fictional-provider database commit. Provider settlement/authentication/outage and canonical records are **simulated fixtures**. Actual local PostgreSQL16.15 and full-app HTTP are used; PostgreSQL18.6, physical browser/Stripe UI and real Stripe delivery remain unverified. Existing inbox and transaction suites are reused; only new integration/recovery interactions run.

## Before actual Stripe sandbox verification
- Implement a real server-side provider adapter: idempotent Checkout Session creation plus read-only canonical retrieval/complete pagination and normalization, using the actual pinned Stripe API contract. Verify account context and signing-secret binding. Do not expose provider credentials to the browser.
- Verify the existing authorized route supports Checkout/customer writes and all necessary price, subscription, invoice, invoice-payment, PaymentIntent, charge and event reads/delivery. The earlier connector write restrictions are still unresolved; this work did not retry authorization or change access.
- Review production schema installation, worker scheduling/retry monitoring, credentials and endpoint configuration separately. No hosted settings or health path changed here.
- In the existing sandbox only, once separately resumed, verify each USD plan: owner consent/Checkout, successful payment, signed delivery, canonical verification, one allowance; authentication/failed/abandoned payment; duplicate/out-of-order delivery, lost acknowledgement and restart; wrong account/business/price; unsupported adjusted invoices and no automatic upgrade.
- Reconfirm PostgreSQL18.6/full-app deployment integration and tax/refund/dispute/reversal policy before enabling collection. Live payments remain disabled. Upgrades remain deferred and unavailable.

Final source-review correction: mutable retry counters are excluded from immutable purchase identity comparisons. Forced metadata changes during canonical retrieval and concurrent worker processes are separately tested; explicit review holds remain protected.

Quota integration correction: the paid transaction replaces the eligible trial business lookup/estimate caps with the purchased 25/75/200 caps. Full-app profile and existing lookup consumption verify benefits beyond three trial uses while extras and consumed paid usage remain preserved. Two transaction checks are rerun because this SQL update changed.
