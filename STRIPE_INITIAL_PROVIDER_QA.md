# Isolated initial-subscription Stripe adapter

Parent: 98964bdb012743168887d97f0a738bcd8878f49c. Hosted 6f3e98a is unchanged. SDK stripe==17.1.0; API 2026-11-18.endive. This candidate is QA-only, test-key-only and default OFF. No actual Stripe access was performed.

## Reused path
Owner-authorized server intent -> StripeInitialProvider -> CanonicalVerifier -> trusted binding -> durable webhook inbox -> existing exactly-once allowance transaction. The reconciliation, inbox, cap/extras and legacy/complimentary algorithms are unchanged. Redirects cannot grant. Upgrades and adjusted invoices stay blocked.

## Adapter
Retrieve authenticated account identity, Customer, configured USD monthly Price, Checkout Session plus all line items, Subscription plus all items, Invoice plus all lines, all InvoicePayment allocations, PaymentIntent and Charge. Validate exact server business/customer/intent binding, 29/59/99 USD amounts, initial non-prorated billing reason, one item/allocation, matching price/product/period/anchor, paid state and unrefunded captured charge. Missing/conflicting fields and credits, tax, discounts or multi-item adjustments fail closed. Pending authentication does not grant.

Use StripeSdkTransport with an explicitly supplied sandbox credential, expected account ID, three approved test price IDs, server database intent lookup and trusted HTTPS return URLs. No environment key discovery. Both network and writes default OFF; actual sandbox installation additionally requires AERIQUOTE_INITIAL_SUBSCRIPTION_QA=1, AERIQUOTE_INITIAL_SUBSCRIPTION_SANDBOX_QA=1 and an isolated loopback database. No flags were enabled for real Stripe in this investigation. Initialize StripeCreationGuard only in the isolated QA schema, alongside existing QA tables; no hosted schema change was made. Durable guard records exact request hash before POST, uses the intent as idempotency key, recovers existing Sessions by customer/intent first, and refuses uncertain automatic POST retry after 23 hours or request changes. Do not discard pending intents or pay again after a timeout.

## Focused evidence
Ten adapter tests use actual SDK serialization with socket connections blocked. Eight selected app HTTP/worker checks use PostgreSQL16.15/TLS and the real adapter/SDK with synthetic HTTP responses. The adapter integration fixture corrected non-Stripe-shaped fictional customer IDs; provider validation was not relaxed. All synthetic provider results are MOCKED, never actual Stripe evidence. Prior application authorization/concurrency/inbox suites are reused, not rerun wholesale.

## Limits and next actual verification
No real Checkout, invoice, subscription, webhook delivery, payment, account permission or pinned-version compatibility has been proven against Stripe. Strict mappings require one actual existing-sandbox lifecycle before launch. An initial invoice first processed only after renewal/latest-invoice or item-period advancement fails closed for review; automatic historical reconciliation is not claimed. New-customer onboarding, real Checkout browser presentation, renewal fulfillment, tax/refund/dispute policy and full lifecycle launch approval remain separate. The existing app API/worker connection is not a payment-enabled customer UI.

For one initial sandbox E2E, reuse a disposable customer and three existing approved USD prices. Required application SDK operations: authenticated-account read; Checkout Sessions write/read/list/line-items; Customer/Price/Subscription/items/Invoice/lines/InvoicePayment/PaymentIntent/Charge read. No test-clock creation is required. Customer/Price write is conditional only if fixtures are missing. MCP OAuth scopes do not provide an SDK key or authenticated CLI session. Existing sandbox-only application credentials and a matching test webhook signing secret/delivery route must be separately available and approved. An already-authorized CLI listener can forward locally without creating a new Dashboard endpoint, but its delivered event API version must be checked. Exact restricted-key UI labels/dependencies and existing grants are not verified. Do not initiate authorization.

## Primary references checked Dec5
- https://docs.stripe.com/api/checkout/sessions/create
- https://docs.stripe.com/api/checkout/sessions/line_items
- https://docs.stripe.com/api/checkout/sessions/list
- https://docs.stripe.com/api/invoices/object
- https://docs.stripe.com/api/invoice-line-item/object
- https://docs.stripe.com/api/invoice-payment/object
- https://docs.stripe.com/api/invoice-payment/list
- https://docs.stripe.com/api/subscription_items/object
- https://docs.stripe.com/api/subscriptions/object
- https://docs.stripe.com/api/idempotent_requests
- https://docs.stripe.com/keys/restricted-api-keys
- https://docs.stripe.com/cli/listen
- Installed official SDK17.1.0 source: default API version, raw_request/StripeResponse, typed request/object definitions and Account.instance_url self-account endpoint /v1/account.


## Ordinary Billing correction Dec5
Managed Payments explicitly disabled per Checkout request; card-only restriction retained. No account-wide setting change. SDK permanent4xx errors become ReviewRequired; network/409/429/5xx failures become TransientProviderError. Application persists up to five transient failures before review; pending authentication is not a failure. Review blocks manual creation and automatic recovery; a newer bound Checkout is protected from stale failure bookkeeping. Six focused mocked/SQLite checks passed; actual sandbox payment remains pending. Old rejected request must not be reused with changed parameters.


## Actual paid sandbox recovery — 2026-12-05
The Basic USD29 Checkout completed and all three Stripe-origin CLI-forwarded signed deliveries returned HTTP200. The deliberately unavailable example.invalid return address is not payment authority. The adapter found a real schema mismatch: subscription_item does not define livemode in pinned SDK17.1.0/API2026-11-18.endive. The isolated correction requires the retrieved test-mode parent subscription and exact parent/item/price binding; an explicit live flag still rejects. Other provider objects still require livemode=false. Official reference: https://docs.stripe.com/api/subscription_items/object .
After authoritative validation, a scoped local QA review reset recovered the original paid intent; no new Checkout/payment. One Basic allowance grant25; extras17/13 preserved. Application owner HTTP status active; profile shows verified monthly period, zero usage. Fresh processing instances and locally re-signed HTTP duplicates of the retrieved real event retained one grant. These replays are not claimed as external Stripe redeliveries. Full service restart and real external duplicate redelivery remain unverified. Thirty focused contract/retry tests pass (four new schema tests, six retry cases and twenty imported provider checks discovered by unittest). This is one actual Basic test only: Pro/Business, taxes, renewal, failures/authentication and production readiness remain unverified; upgrades/adjusted invoices stay blocked.
