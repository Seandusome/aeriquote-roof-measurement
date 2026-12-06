"""Read-only, business-scoped presentation of existing allowance records."""
from datetime import datetime, timezone
from account_credits import month_key


def _table(con, name):
    if con.postgres:
        return con.execute('SELECT to_regclass(?) AS present', (name,)).fetchone()['present'] is not None
    return con.execute("SELECT name FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone() is not None


def summary(con, did, account):
    cfg, usage = account['allowance'], account['subscription_usage']
    plan = str(account['plan_code'] or '').lower()
    phase, title, message = 'unverified', 'Existing account allowance', 'No verified paid activation is shown.'
    used = con.execute('SELECT property_lookups FROM dealer_usage WHERE dealer_id=?', (did,)).fetchone()
    lookups = int(used['property_lookups']) if used else 0
    estimates = int(con.execute('SELECT COUNT(*) AS n FROM estimates WHERE dealer_id=?', (did,)).fetchone()['n'])
    limits = [int(account['lookup_limit'] or 0), int(account['estimate_limit'] or 0)]
    period = None
    if cfg['complimentary']:
        row = con.execute('SELECT lookups,estimates FROM account_month_usage WHERE dealer_id=? AND period=?', (did, month_key())).fetchone()
        lookups, estimates = (int(row['lookups']), int(row['estimates'])) if row else (0, 0)
        limits = [200, 200]
        phase, title = 'complimentary', 'Complimentary access'
        message = 'Monthly allowance; this is not a paid subscription.'
    else:
        if usage:
            lookups, estimates = usage['lookups'], usage['estimates']
            limits = [min(v, usage['limit']) if v > 0 else usage['limit'] for v in limits]
            period = {'start': usage['start'], 'end': usage['end']}
        if plan == 'trial':
            phase, title, message = 'trial', 'Free trial', 'No paid subscription.'
        if _table(con, 'initial_checkout_intents'):
            intent = con.execute('SELECT status FROM initial_checkout_intents WHERE business_id=?', (did,)).fetchone()
            if intent:
                phase = 'review' if intent['status'] == 'review' else 'pending'
                message = 'Activation requires review. No paid activation is confirmed.' if phase == 'review' else 'Payment verification pending. No paid activation is confirmed.'
        verified = None
        if usage and usage['basis'] == 'stripe_verified_initial' and _table(con, 'initial_subscription_grants') and _table(con, 'initial_subscription_bindings'):
            verified = con.execute('''SELECT g.period_start,g.period_end,g.allowance,b.plan_code FROM initial_subscription_grants g
                JOIN initial_subscription_bindings b ON b.business_id=g.business_id
                AND b.account_scope=g.account_scope AND b.invoice_id=g.invoice_id
                AND b.subscription_id=g.subscription_id AND b.price_id=g.price_id
                WHERE g.business_id=?''', (did,)).fetchone()
        if verified:
            iso = lambda t: datetime.fromtimestamp(t, timezone.utc).isoformat()
            if (verified['plan_code'] == plan and verified['allowance'] == usage['limit']
                    and iso(verified['period_start']) == usage['start'] and iso(verified['period_end']) == usage['end']):
                phase, title, message = 'active', plan.title() + ' — active', 'Payment verified for this billing period.'
    label = 'Monthly' if period or cfg['complimentary'] else ('Trial' if plan == 'trial' else 'Account')
    return dict(phase=phase, title=title, message=message, period=period, allowance_label=label,
                measurements_remaining=max(0, limits[0] - lookups), estimates_remaining=max(0, limits[1] - estimates),
                extra_measurements_remaining=int(cfg['lookup_bonus']), extra_estimates_remaining=int(cfg['estimate_bonus']))
