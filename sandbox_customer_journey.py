"""Default-off sandbox customer authority and server-owned customer provisioning.

No migrations, account copying or credential discovery. Deploy only after review.
"""
import os
from account_credits import lock_account, settings
from payment_free_orders import owner
from initial_subscription_reconciliation import ReviewRequired
from sandbox_billing_service import ACCOUNT, configuration, database_factory, ConfigurationError

class CustomerSetup:
    def __init__(self,db,provider,scope):self.db,self.provider,self.scope=db,provider,scope
    def _eligible(self,con,business):
        lock_account(con,business);owner(con,business,business)
        row=con.execute('SELECT plan_code FROM dealers WHERE id=?',(business,)).fetchone()
        if row['plan_code'] not in ('trial','free') or settings(con,business)['complimentary']:
            raise ReviewRequired('New subscriptions only')
    def eligible(self,business):
        con=self.db()
        try:
            row=con.execute('SELECT status,plan_code FROM dealers WHERE id=?',(business,)).fetchone()
            return bool(row and row['status']=='active' and row['plan_code'] in ('trial','free') and not settings(con,business)['complimentary'])
        finally:con.close()
    def ensure(self,business):
        con=self.db()
        try:
            self._eligible(con,business)
            old=con.execute('SELECT * FROM initial_checkout_customers WHERE business_id=?',(business,)).fetchone()
            if old:
                if old['account_scope']!=self.scope:raise ReviewRequired('Customer scope mismatch')
                return dict(old)
            con.commit()
        finally:con.close()
        # Provider persists fingerprint + first-attempt time before network access.
        # One stable key survives lost acknowledgement; after 23h manual review.
        customer=self.provider.create_customer(business,idempotency_key='aq_customer_'+business)
        if customer.get('business_id')!=business or customer.get('account_scope')!=self.scope or customer.get('livemode') is not False:
            raise ReviewRequired('Server customer mismatch')
        identifier=customer.get('id')
        from stripe_initial_provider import ref
        ref(identifier,'cus_')
        con=self.db()
        try:
            self._eligible(con,business)
            con.execute('INSERT INTO initial_checkout_customers VALUES(?,?,?) ON CONFLICT(business_id) DO NOTHING',(business,self.scope,identifier))
            row=con.execute('SELECT * FROM initial_checkout_customers WHERE business_id=?',(business,)).fetchone()
            if row['account_scope']!=self.scope or row['customer_id']!=identifier:raise ReviewRequired('Existing mapping protected')
            con.commit();return dict(row)
        except Exception:con.rollback();raise
        finally:con.close()


def managed_factory(env=None):
    env=os.environ if env is None else env
    if env.get('AERIQUOTE_SANDBOX_CUSTOMER_APP')!='true':return None
    # Explicit shared database identity; separate restricted role for customer web.
    from psycopg.conninfo import conninfo_to_dict
    cfg=configuration(env)
    try:
        if env.get('DATABASE_URL'):raise ValueError('Do not combine application databases')
        web=env['AERIQUOTE_SANDBOX_WEB_DATABASE_URL']
        a,b=conninfo_to_dict(cfg['url']),conninfo_to_dict(web)
        identity=lambda x:(x.get('host'),x.get('port','5432'),x.get('dbname'))
        if identity(a)!=identity(b):raise ValueError('Different authorities')
        if a.get('host') not in ('dpg-dcasjne7bikc73dkim3g-a','dpg-dcasjne7bikc73dkim3g-a.ohio-postgres.render.com') or a.get('dbname')!='aeriquote_sandbox_billing_db' or cfg['schema']!='aq_sandbox_billing':raise ValueError('Dedicated sandbox required')
        if b.get('user')!='aq_sandbox_customer_web' or b.get('user')==a.get('user'):raise ValueError('Restricted web role required')
        if env.get('AERIQUOTE_STRIPE_SANDBOX_ACCOUNT')!=ACCOUNT:raise ValueError()
        return database_factory(dict(cfg,url=web))
    except Exception:raise ConfigurationError('Customer and billing authority configuration rejected') from None
