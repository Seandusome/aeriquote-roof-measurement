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

-- Additional rights for the actual estimating app. Still REVIEW ONLY.
BEGIN;
GRANT SELECT ON aq_sandbox_billing.allowance_writer_control,
 aq_sandbox_billing.account_activations, aq_sandbox_billing.estimate_revisions,
 aq_sandbox_billing.estimate_save_receipts, aq_sandbox_billing.property_sessions,
 aq_sandbox_billing.workspace_drafts, aq_sandbox_billing.extra_bank_openings,
 aq_sandbox_billing.extra_source_lots, aq_sandbox_billing.extra_movements,
 aq_sandbox_billing.extra_policies, aq_sandbox_billing.extra_simulated_orders,
 aq_sandbox_billing.extra_subscription_state TO aq_sandbox_customer_web;
GRANT UPDATE(profile_json,updated_at) ON aq_sandbox_billing.dealer_profiles TO aq_sandbox_customer_web;
GRANT INSERT ON aq_sandbox_billing.account_activations,
 aq_sandbox_billing.dealer_usage, aq_sandbox_billing.estimates,
 aq_sandbox_billing.estimate_revisions, aq_sandbox_billing.estimate_save_receipts,
 aq_sandbox_billing.property_sessions, aq_sandbox_billing.workspace_drafts,
 aq_sandbox_billing.account_subscription_usage, aq_sandbox_billing.account_billing_periods,
 aq_sandbox_billing.account_month_usage, aq_sandbox_billing.account_allowances,
 aq_sandbox_billing.extra_bank_openings, aq_sandbox_billing.extra_source_lots,
 aq_sandbox_billing.extra_movements TO aq_sandbox_customer_web;
GRANT UPDATE(property_lookups) ON aq_sandbox_billing.dealer_usage TO aq_sandbox_customer_web;
GRANT UPDATE(created_at,customer_name,customer_phone,customer_email,address,total_area,total_price,payload)
 ON aq_sandbox_billing.estimates TO aq_sandbox_customer_web;
GRANT UPDATE(expires_at,payload) ON aq_sandbox_billing.property_sessions TO aq_sandbox_customer_web;
GRANT UPDATE(version,expires_at,payload,property_metadata,closed,save_operation)
 ON aq_sandbox_billing.workspace_drafts TO aq_sandbox_customer_web;
GRANT UPDATE(lookups,estimates) ON aq_sandbox_billing.account_subscription_usage,
 aq_sandbox_billing.account_month_usage TO aq_sandbox_customer_web;
GRANT UPDATE(lookup_bonus,estimate_bonus) ON aq_sandbox_billing.account_allowances TO aq_sandbox_customer_web;
-- Existing expiry cleanup only. No estimate/account/financial-history deletion.
GRANT DELETE ON aq_sandbox_billing.property_sessions,aq_sandbox_billing.workspace_drafts TO aq_sandbox_customer_web;
COMMIT;
