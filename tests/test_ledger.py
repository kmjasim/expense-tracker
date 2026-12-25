from datetime import date
import unittest
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.dialects.postgresql import JSONB
from app import create_app
from app.extensions import db
from app.models import (User, Account, TransactionKRW as K, TransactionBDT as B,
                        RecurringRule, RecurringExecution)
from app.services.finance.rules import spending
from app.services.recurring import run_due_rules_for_user


@compiles(JSONB, 'sqlite')
def as_json(*args, **kw):
    return 'JSON'


class Ledger(unittest.TestCase):
    def setUp(self):
        app = create_app(dict(TESTING=True, SQLALCHEMY_ENGINE_OPTIONS={}, SECRET_KEY='tests',
                              SQLALCHEMY_DATABASE_URI='sqlite://'))
        ctx = app.app_context()
        ctx.push()
        self.addCleanup(ctx.pop)
        db.create_all()
        db.session.add(User(id=1, email='test@example.org', name='Test', password_hash='x'))
        for i, name in enumerate(['Bank', 'BBL', 'External (BDT)', 'Cash'], 1):
            db.session.add(Account(id=i, name=name, user_id=1, type='bank',
                                   currency='KRW' if i == 1 else 'BDT', is_active=i != 3,
                                   initial_balance=50000))
        self.day = date.today()
        for model, key, account, amount, group, who in [
            (K,1,1,-10000,'a','Self'), (B,1,2,850,'a','Self'),
            (K,2,1,-20000,'b','Family'), (B,2,3,1700,'b','Family'),
            (B,3,2,-450,'c','Family'), (B,4,2,-120,'d',None), (B,5,4,120,'d',None)]:
            db.session.add(model(id=key, user_id=1, account_id=account, amount=amount,
                                 transfer_group_id=group, recipient_name=who, date=self.day,
                                 type='transfer_international' if group in 'ab' else 'transfer_domestic'))
        db.session.commit()
        self.c = app.test_client()
        with self.c.session_transaction() as s:
            s['_user_id'] = '1'
            s['_csrf'] = 'test'

    def post(self, url, **fields):
        return self.c.post(url, data=dict(csrf_token='test', **fields))

    def test_payment_amounts_and_balances(self):
        from decimal import Decimal
        fields = dict(account_id=2, date=self.day.isoformat(), type="expense")
        count = B.query.count()
        for bad in ("NaN", "Infinity", "0", "-1", "0.001", "50001"):
            response = self.post("/payments/new", amount=bad, **fields)
            self.assertIn("warning=", response.location)
        self.assertEqual(B.query.count(), count)
        self.assertEqual(db.session.get(Account, 2).initial_balance, 50000)
        self.post("/payments/new", amount="12.25", **fields)
        self.assertEqual(db.session.get(Account, 2).initial_balance, Decimal("49987.75"))
        self.assertEqual(B.query.filter_by(type="expense").one().amount, Decimal("-12.25"))
        self.assertEqual(db.session.get(Account, 1).initial_balance, 50000)

    def test_csv_text_and_amounts(self):
        import csv
        for code, model in [("KRW", K), ("BDT", B)]:
            tx = db.session.get(model, 2)
            tx.note = "=1+2"
            db.session.commit()
            response = self.c.get(f"/transactions/export/{code}.csv")
            rows = list(csv.reader(response.get_data(as_text=True).splitlines()))
            row = next(row for row in rows if "'=1+2" in row)
            self.assertEqual(float(row[5]), float(tx.amount))

    def test_local_assets(self):
        import re
        for path in ("/", "/transactions", "/payments", "/reports", "/budget",
                     "/transfers", "/salary", "/expense_analysis", "/investments"):
            page = self.c.get(path).get_data(as_text=True)
            urls = re.findall(r"""(?:src|href)=["'](/static/[^"']+\.(?:css|js))""", page)
            self.assertTrue(urls, path)
            for url in urls:
                with self.c.get(url) as response:
                    self.assertEqual(response.status_code, 200, (path, url))

    def test_lotto_batch(self):
        from app.main.lotto import Ticket
        path = '/lotto-analyzer'
        self.c.get(path)
        with self.c.session_transaction() as session:
            token = session['lotto_token']
        def save(rows):
            return self.post(path, action='save_generated', token=token, round='1256', pick=rows)
        picks = ['1,2,3,4,5,6', '7,8,9,10,11,12']
        save([picks[0], '1,1,2,3,4,5'])
        self.assertEqual(Ticket.query.count(), 0)
        self.assertTrue(save(picks).location.endswith('#generator'))
        save(picks + [picks[0]])
        self.assertEqual(Ticket.query.count(), 2)
        for ticket in Ticket.query.all():
            self.assertEqual((ticket.owner, ticket.round_no, ticket.cost, ticket.purchased),
                             (1, 1256, 0, None))

    def test_spending(self):
        self.assertEqual([r.id for r in K.query.filter(spending(K))], [1, 2])
        self.assertEqual([r.id for r in B.query.filter(spending(B))], [3])

    def test_edit_balance(self):
        self.post('/accounts/update', id=2, initial_balance='350', is_active='on')
        self.assertEqual(db.session.get(Account, 2).initial_balance, 350)

    def test_visibility(self):
        url = '/transactions/KRW/1/'
        self.assertEqual(self.c.post(url+'delete').status_code, 400)
        for action in ('delete', 'delete', 'restore'):
            self.post(url+action)
            deleted = action == 'delete'
            self.assertEqual(db.session.get(B,1).is_deleted, deleted)
            self.assertEqual(db.session.get(Account,2).initial_balance, 49150 if deleted else 50000)
            self.assertEqual(db.session.get(Account,1).initial_balance, 60000 if deleted else 50000)

    def test_recurring(self):
        rule = RecurringRule(user_id=1, account_id=2, type='expense', amount=100,
                             frequency='monthly', start_date=self.day, next_run=self.day)
        db.session.add(rule)
        db.session.commit()
        for _ in range(2):
            run_due_rules_for_user(1, self.day)
            rule.next_run = self.day
            db.session.commit()
        self.assertEqual(RecurringExecution.query.count(), 1)
        self.assertEqual(db.session.get(Account,2).initial_balance, 49900)

    def test_pages(self):
        for path in ('/', '/transactions', '/api/expense_breakdown', '/api/finance-score', '/api/send_overview', '/api/cashflow', '/api/krw_income_spent', '/expense_analysis', '/integrity', '/api/expense-analysis', '/reports', '/reports/explorer', '/payments',
                     '/transfers', '/budget', '/investments', '/lotto-analyzer', '/salary',
                     '/reports/explorer/export/pdf', '/reports/explorer/export/csv',
                     '/api/salary-analysis', '/api/expense-analysis/category-transactions?category_id=1',
                     '/reports/export/csv','/reports/export/pdf', '/transactions/export/BDT.pdf', '/transactions/export/KRW.pdf', '/transactions/export/BDT.csv'):
            with self.subTest(path=path):
                self.assertEqual(self.c.get(path).status_code, 200)

    def test_dashboard_and_analysis(self):
        from app.services.kpi import _totals_for_month
        from app.services.cashflow import monthly_cashflow
        db.session.add(K(user_id=1, account_id=1, amount=-3000, date=self.day,
                         type='expense', note='Credit card settlement → Card'))
        db.session.add(K(user_id=1, account_id=1, amount=-75, date=self.day, type='fee'))
        db.session.commit()
        period = self.day.strftime('%Y-%m')
        data = self.c.get('/api/v1/summary?period='+period).json['currencies']
        for code, model, expected, own in [('KRW', K, 30075, 10000), ('BDT', B, 450, 120)]:
            with self.subTest(currency=code):
                self.assertEqual(data[code]['spending'], f'{expected}.00')
                self.assertEqual(data[code]['own_abroad' if code == 'KRW' else 'own'], f'{own}.00')
                self.assertEqual(_totals_for_month(model,1,self.day.year,self.day.month)['expenses'], expected)
                self.assertEqual(monthly_cashflow(1,code,self.day.year)['expenses'][self.day.month-1], expected)
                response = self.c.get('/api/expense-analysis', query_string=dict(currency=code,
                    start_date=self.day.isoformat(), end_date=self.day.isoformat()))
                self.assertEqual(response.json['summary']['total_expense'], expected)

    def test_post_remittances(self):
        for own in (True,False):
            self.post('/transfers/international', date=self.day.isoformat(), from_account_id=1,
                      amount_sent_krw=1000, amount_received_bdt=80, to_account_id_bdt=2,
                      recipient_is_self='on' if own else '', recipient_name='Family')
        self.assertEqual(db.session.get(Account,1).initial_balance, 48000)
        self.assertEqual(db.session.get(Account,2).initial_balance, 50080)
        self.assertEqual(K.query.filter(spending(K)).count(), 4)
        self.assertEqual(B.query.filter(spending(B)).count(), 1)

    def test_private_and_missing_recipient(self):
        db.session.add(K(user_id=2,id=101,account_id=1,amount=-1,date=self.day,type='expense'))
        db.session.add(K(user_id=1,id=102,account_id=1,amount=-10,date=self.day,type='transfer_domestic'))
        db.session.commit()
        self.assertEqual(self.post('/transactions/KRW/101/delete').status_code, 404)
        data = self.c.get('/api/v1/summary?period='+self.day.strftime('%Y-%m')).json['currencies']
        self.assertEqual(data['KRW']['spending'], '30000.00')
        self.assertEqual([x['id'] for x in data['KRW']['issues']], [102])

    def test_partial_card_settlement(self):
        db.session.add(Account(id=5, user_id=1, name='Card', type='credit', currency='KRW', credit_limit=1000))
        db.session.commit()
        self.post('/payments/new', account_id=5, type='expense', amount=500, date=self.day.isoformat())
        self.post('/payments/settle', card_id=5, from_account_id=1, amount=300)
        self.assertEqual(db.session.get(Account,5).credit_limit, 800)
        self.assertEqual(K.query.filter_by(account_id=5, is_pending=True).one().amount, -200)
        paid = K.query.filter_by(account_id=5, amount=-300).one()
        self.post(f'/transactions/KRW/{paid.id}/delete')
        self.assertFalse(paid.is_deleted)
        self.assertEqual(sum(t.amount for t in K.query.filter(spending(K))), -30500)

    def test_migration_adoption(self):
        import importlib
        from alembic.migration import MigrationContext
        from alembic.operations import Operations
        migration = importlib.import_module('migrations.versions.8aa621be1079_ledger')
        with db.engine.begin() as conn:
            RecurringExecution.__table__.drop(conn)
            with Operations.context(MigrationContext.configure(conn)):
                migration.upgrade()
                migration.upgrade()
        self.assertEqual(RecurringExecution.query.count(), 0)
        self.assertEqual(K.query.count(), 2)
        self.assertEqual(B.query.count(), 5)

    def test_overview(self):
        from app.services.report_insights import filters, build_insights
        for currency, expected in [('KRW',30000),('BDT',450)]:
            f = filters(dict(mode='overview',currency=currency))
            self.assertEqual(build_insights(1,f)['totals']['gross'], expected)
            for fmt in ('csv','pdf'):
                result = self.c.get('/reports/export/'+fmt,query_string=dict(mode='overview',currency=currency))
                self.assertEqual(result.status_code,200)
                self.assertIn(fmt,result.content_type)

    def test_option_a(self):
        from app.services.report_explorer import parse_filters, build_report
        from app.services.report_insights import filters, build_insights
        from werkzeug.datastructures import MultiDict
        for m, amounts in [(K, [-500000, -300000]), (B, [40000, 24000, -10000, -5000, 5000])]:
            for i, amount in enumerate(amounts, 1):
                tx = db.session.get(m, i)
                tx.amount = amount
                if i <= 2:
                    tx.amount_sent_krw = [500000,300000][i-1]
                    tx.amount_received_bdt = [40000,24000][i-1]
                if i in (2,3):
                    tx.recipient_name = 'Wife' if i == 2 else 'Mother'
        for m, account, amount in [(K,1,-50000),(B,2,-2000)]:
            db.session.add(m(user_id=1, account_id=account, amount=amount, date=self.day,
                             type='expense', recipient_name='Shop'))
        db.session.commit()
        period = self.day.strftime('%Y-%m')
        data = self.c.get('/api/v1/summary?period='+period).json['currencies']
        self.assertEqual(data['KRW']['spending'], '850000.00')
        self.assertEqual(data['BDT']['spending'], '12000.00')
        self.assertEqual(data['BDT']['recipients'], dict(total='34000.00',local='10000.00',abroad='24000.00'))
        self.assertIn('34,000.00', self.c.get('/?currency=BDT').get_data(as_text=True))
        self.assertEqual(self.c.get('/api/send_overview').json['total_sent'], 34000)
        self.assertEqual(self.c.get('/api/expense_breakdown').json['total'], 850000)
        self.assertEqual(build_insights(1, filters(dict(mode='recipient')))['totals']['total_bdt'],34000)
        report = build_report(1, parse_filters(MultiDict(dict(view='remittances', currency='both'))))
        self.assertEqual(report['remittances']['count'], 1)
        self.assertEqual(report['remittances']['received'], 24000)
        self.assertEqual(report['remittances']['sent'], 300000)
        for source, expected in [('korea', 24000), ('local', 10000)]:
            result = self.c.get('/api/send_overview', query_string=dict(source=source, year=self.day.year))
            self.assertEqual(result.json['total_sent'], expected)
            self.assertEqual(sum(result.json['monthly'].values()), expected)
