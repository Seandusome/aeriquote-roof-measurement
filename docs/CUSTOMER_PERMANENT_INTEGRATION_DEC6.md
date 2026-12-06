# Customer-to-permanent sandbox integration — review candidate, December 6, 2026

## Finding and authority
Latest operational handoff and launch progress/checklist were read. Commercial hosted baseline is recorded as 6f3e98a41edbd41d3f5bccdca19c6641cd6dea8b; permanent receiver/worker run 54621b8e3fad8b56c4787c4d31c6048974e27fdb. No new customer-record query or payment was made.

| Stage | Existing authority | Gap |
|---|---|---|
| Commercial signup, login, usage and profile | app.py estimate_db / application DATABASE_URL | Separate from dedicated sandbox; no deployed initial-subscription installer |
| Permanent receiver | dedicated DB, aq_sandbox_billing.initial_subscription_inbox | Durable delivery only; does not create customer benefits |
| Permanent worker | same dedicated schema; checkout intents, bindings, grants, dealers and usage | Existing fictional dealer was copied/prepared, not created through hosted signup |
| Existing fixture | one fictional business with server-owned customer mapping and paid binding | Proves the dedicated worker grant, not benefits in the commercial app |

There is no demonstrated shared authoritative business/subscription/allowance record between the commercial customer app and permanent services. The common source modules do not make two databases one authority.

## Smallest isolated pilot prepared
Use the existing receiver service origin for `/sandbox/customer`, authenticating a NEW fictional sandbox signup in the same dedicated schema. Keep the commercial application and all existing records unchanged. The dispatcher retains exact receiver health/readiness/webhook paths; only signup/login/logout, initial Checkout and read-only profile are exposed. All other application routes, including QA webhook and administration, return 404. This is a sandbox onboarding/balance pilot, not a replacement estimating application or a live launch integration.

No schema/data copying, allowance mirroring or second grant service. The business UUID from ordinary app signup becomes the server-owned customer mapping, durable Checkout intent and worker binding/grant. The normal app account profile and consumption function read that same authority.

## Exact code changes
- app.py: opt-in managed database factory shared by all existing estimate_db references; skip the historical trial-reset startup migration in managed mode. Default configuration unchanged; no runtime DDL in managed mode.
- sandbox_customer_journey.py: default-off shared database identity check, dedicated schema/account/host allowlist, separate web role, server-owned new-customer setup. Reject combined DATABASE_URL, paid/complimentary/disabled businesses, cross-scope or replacement mappings.
- initial_subscription_application.py: optional customer setup and validated Checkout URL handoff; no-store, existing owner/Origin/CSRF boundaries; optional suppression of QA intake. Existing defaults retained.
- stripe_initial_provider.py: customer creation is an additional explicitly gated operation. Stable server UUID key and existing durable request hash/23-hour guard protect uncertain retries. No PII sent, metadata only. The trusted Checkout success URL receives the server intent query parameter. Worker remains read-only and requires no code change.
- sandbox_customer_gateway.py: prepared WSGI entrypoint, narrowly allowed routes and minimal fictional onboarding/status page. Invoice webhook still handled by original receiver with original role/secret. Customer-side API key is a new restricted capability on the receiver process, requiring explicit security/deployment approval.

## Schema and privileges — prepared, NOT applied
No new application tables are required. Reuse initial_checkout_customers, initial_checkout_intents and stripe_initial_creation_requests already in the dedicated schema. Add a distinct LOGIN web role through secure secret entry; no credentials in SQL/artifacts. Do not reuse/broaden receiver or worker roles.

Proposed role grant script is customer_web_role_grants.sql. It grants only the reads/writes used by the exposed signup/login/Checkout/profile paths. NO grants/results/bindings mutation, no allowance mutation, no DELETE/DDL or PUBLIC privileges. Column UPDATE on dealers.dealer_name is needed for PostgreSQL row locking, not plan/cap changes. Grant sufficiency and denial checks remain unverified on PostgreSQL; run them against a NEW disposable local database before deployment. Existing hosted role coverage from restore remains a separate evidence item.

## Configuration/deployment change needing approval
Receiver only, retaining its existing resource/URL, endpoint, signing secret, DB identity/schema, instance plan and Auto-Deploy OFF:
1. After local PostgreSQL restricted-role rehearsal and source review, prepare exact candidate publication/deployment approval. Current instruction explicitly prohibits push/deploy; none performed.
2. Create the narrowly restricted web role and configure AERIQUOTE_SANDBOX_WEB_DATABASE_URL securely, without rotating existing credentials. New role/credential creation needs separate approval.
3. Set AERIQUOTE_SANDBOX_CUSTOMER_APP=true, AERIQUOTE_SANDBOX_CHECKOUT_ENABLED=true, stable FLASK_SECRET_KEY, and AERIQUOTE_SANDBOX_CUSTOMER_API_KEY. The API key must be sandbox-only and scoped to canonical reads plus Customer/Checkout creation; existing worker read-only key remains unchanged. Permission availability is not proven.
4. Retain existing AERIQUOTE_SANDBOX_DATABASE_URL, schema/account/catalog/signing secret. DATABASE_URL must be absent on receiver. Keep external DB access restrictions unchanged.
5. Prepared start target: `gunicorn 'sandbox_customer_gateway:create_app()' --bind 0.0.0.0:$PORT` with the existing worker unchanged. Review sizing/boot/readiness before approving; no plan upgrade is authorized.
6. Approval to enable this pilot exposes fictional signup and permits sandbox Customer/Checkout creation; it DOES NOT authorize payment. Any real sandbox payment/customer journey needs a separately approved test. No completed payment/delivery/grant test should be repeated.

Rollback: restore receiver start target `sandbox_billing_service:create_app()` and exact 54621b8; disable customer flags. Preserve any created pilot mappings/intents for reconciliation; do not delete or replay paid objects. Existing worker remains operational. No recurring monitor, inbox retries or extra resources involved.

## New evidence and limits
Eight focused Python tests pass: actual app signup/auth/profile via Flask/Werkzeug HTTP test client; absent initial mapping; server customer creation; trusted Checkout handoff; browser return cannot grant; fictional signed event at original permanent receiver route; unchanged Worker seed/run processing; canonical contract validation; one Basic grant; profile active 25/25; ordinary app consumption leaves 24/25; duplicate fictional event preserves one grant and spent usage; upgrades blocked; lost customer acknowledgement preserves one mapping; CSRF/business scoping; unrelated routes denied; wrong database authority rejected; pinned Stripe SDK17.1.0 serialization; POST customer off by default/payment unsupported; durable stale/changed-request guard.

These are fictional LOCAL tests. No real provider request or payment, browser automation/UI rendering, hosted customer journey, PostgreSQL concurrency, role denial, migration, hosted resource or delivery test was performed in this session. SQLite adapter strips FOR UPDATE and simulates advisory locks; it is not PostgreSQL locking proof. Prior hosted fixture, restore and registered delivery evidence retain their original limits and do not become new customer integration evidence.

Customer-facing launch requirement remains pending. Next concrete blocker: rehearse the new web role and shared-authority startup in disposable PostgreSQL, then approve the receiver-only sandbox pilot deployment/configuration described above. Commercial launch still requires an explicitly approved integration into its own authority; this pilot does not silently connect customer records to the fictional sandbox. Upgrades remain deferred. Existing services and cost (~US$20.30/month plus tax/usage) unchanged.
