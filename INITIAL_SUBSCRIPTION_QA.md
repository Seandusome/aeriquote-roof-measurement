# Initial-subscription webhook inbox — isolated QA only

Base: hosted `6f3e98a41edbd41d3f5bccdca19c6641cd6dea8b`. Sean approved prioritizing new subscriptions on December 5, 2026; upgrades remain deferred. Stripe access is paused and payments remain disabled.

This component authenticates raw snapshot-event delivery with the official Stripe Python SDK and commits minimal immutable event references before acknowledging receipt. It does not collect money, create Checkout sessions, fetch canonical Stripe objects, apply plans, or grant allowances. `app.py` and the normal requirements remain unchanged; the route is not registered in AeriQuote. `requirements.subscription-qa.txt` pins a separate QA-only SDK.

Only explicitly enabled test-mode snapshot events of API version `2026-11-18.endive` are accepted. Live events fail closed. The configured signing secret/account binding requires actual Stripe verification before promotion. Thin events and other versions are unsupported. Distinct events for the same invoice are separate hints, not entitlement authority.

Run focused tests with the QA SDK installed into a task-only path:

```sh
PYTHONPATH=/tmp/aq-stripe-sdk-dec5:$PWD AERIQUOTE_INBOX_QA_DIR=/path/to/fictional-fixtures DATABASE_URL= python3 -m unittest discover -s tests -p test_subscription_webhook_inbox.py -v
```

Tests use actual loopback HTTP, locally signed fictional events and SQLite. They are not actual Stripe sandbox delivery. The separate PostgreSQL evidence uses a minimal injected qmark adapter, not full-app billing wiring. Database initialization is explicit fixture preparation, never performed by the HTTP handler.

Before any integration: implement canonical account/customer/session/invoice/price/currency validation and durable invoice/period entitlement idempotency; bind Checkout server-side to the authenticated business; verify initial collection, authentication, failures, refunds/disputes and renewals in the existing sandbox; settle unresolved tax/reversal policy; confirm actual account API/event versions and signature-secret binding. Never grant from a Checkout return page or event receipt alone. SDK/version choice here does not alter any previously pinned upgrade contract.

Official sources reviewed December 5, 2026:
- https://docs.stripe.com/webhooks
- https://docs.stripe.com/events/manage-webhook-endpoints
- https://docs.stripe.com/billing/subscriptions/webhooks
- https://docs.stripe.com/api/checkout/sessions/create

The remaining reconciliation worker is the next executable local billing task. No upgrade implementation is included.
