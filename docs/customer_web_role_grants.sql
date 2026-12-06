-- REVIEW ONLY. Execute only after approval and disposable PostgreSQL rehearsal.
-- Role must already exist, securely provisioned; no credential is embedded.
BEGIN;
GRANT USAGE ON SCHEMA aq_sandbox_billing TO aq_sandbox_customer_web;
GRANT SELECT ON aq_sandbox_billing.dealers,
 aq_sandbox_billing.dealer_profiles, aq_sandbox_billing.dealer_employees,
 aq_sandbox_billing.account_auth_versions, aq_sandbox_billing.account_admin_roles,
 aq_sandbox_billing.account_allowances, aq_sandbox_billing.account_month_usage,
 aq_sandbox_billing.account_billing_periods, aq_sandbox_billing.account_billing_migration,
 aq_sandbox_billing.account_subscription_usage, aq_sandbox_billing.dealer_usage,
 aq_sandbox_billing.estimates, aq_sandbox_billing.initial_checkout_customers,
 aq_sandbox_billing.initial_checkout_intents, aq_sandbox_billing.initial_subscription_grants,
 aq_sandbox_billing.initial_subscription_bindings,
 aq_sandbox_billing.stripe_initial_creation_requests TO aq_sandbox_customer_web;
GRANT SELECT,INSERT,UPDATE,DELETE ON aq_sandbox_billing.auth_request_limits TO aq_sandbox_customer_web;
GRANT INSERT(id,dealer_name,email,password_hash,state,status,lookup_limit,estimate_limit,created_at,plan_code,industry)
 ON aq_sandbox_billing.dealers TO aq_sandbox_customer_web;
GRANT UPDATE(dealer_name) ON aq_sandbox_billing.dealers TO aq_sandbox_customer_web;
GRANT INSERT(dealer_id,profile_json,updated_at) ON aq_sandbox_billing.dealer_profiles TO aq_sandbox_customer_web;
GRANT INSERT ON aq_sandbox_billing.initial_checkout_customers,
 aq_sandbox_billing.initial_checkout_intents,
 aq_sandbox_billing.stripe_initial_creation_requests TO aq_sandbox_customer_web;
GRANT UPDATE(checkout_id,status,attempts) ON aq_sandbox_billing.initial_checkout_intents TO aq_sandbox_customer_web;
COMMIT;
-- Do not grant UPDATE of dealer plan/caps or any write to bindings/grants/results.
-- Runtime reads and row-lock requirements still need local PostgreSQL validation.
