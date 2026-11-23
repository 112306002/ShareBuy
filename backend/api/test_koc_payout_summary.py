"""
財務頁 KOC 分潤：摘要（可產生撥款／勞報單審核中／被退回／尚未申報）與「產生本期 KOC 撥款」按鈕。
"""
from datetime import timedelta
from decimal import Decimal

from django.test import TestCase
from django.utils import timezone

from api.models import KOC, Admins, Earnings, KocWallet, Order, Payouts, RemunerationForm, User
from api.test_auth_helpers import AuthClient


class KocPayoutSummaryTest(TestCase):
    def setUp(self):
        self.finance = Admins.objects.create(name='財務', email='f@p.test', password='x', role='finance', status='active')
        self.client = AuthClient(admin=self.finance)

    def _koc(self, name, balance, form_status=None, undeclared=0):
        user = User.objects.create(role='koc', name=name, email=f'{name}@p.test', password='x', phone='0911')
        koc = KOC.objects.create(user=user, approval_status='approved')
        KocWallet.objects.create(koc=koc, balance_available=balance)
        if form_status:
            form = RemunerationForm.objects.create(koc=koc, amount=balance - undeclared, status=form_status,
                                                   cloud_link_url='https://drive.google.com/x', submitted_at=timezone.now())
            Earnings.objects.create(user=user, amount=balance - undeclared, status='withdrawable', remuneration_form=form)
        if undeclared:
            # 要掛一筆送達超過 7 天的訂單，不然會被當成還在鑑賞期內（pending_inspection），
            # 不會算進「未申報」，見 api/views/koc/tax_forms.py 的 _declarable_earnings_qs。
            order = Order.objects.create(
                user=user, total_amount=Decimal(str(undeclared)), order_status='completed',
                payment_status='paid', shipping_status='delivered',
                delivered_at=timezone.now() - timedelta(days=10),
            )
            Earnings.objects.create(user=user, order=order, amount=undeclared, status='withdrawable')
        return koc

    def test_summary_and_generate(self):
        ready = self._koc('核准', 500, 'approved')
        self._koc('審核中', 300, 'pending_review')
        self._koc('退回', 200, 'rejected')
        self._koc('沒申報', 100, undeclared=100)
        self._koc('太少', 10, 'approved')

        res = self.client.get('/api/platform/koc/payouts/summary', {'Admin_id': self.finance.admin_id})
        self.assertEqual(res.status_code, 200, res.content)
        body = res.json()
        self.assertEqual(body['ready'], {'amount': 500, 'count': 1})
        self.assertEqual(body['reviewing'], {'amount': 300, 'count': 1})
        self.assertEqual(body['rejected'], {'amount': 200, 'count': 1})
        self.assertEqual(body['undeclared'], {'amount': 100, 'count': 1})
        self.assertEqual(body['too_small'], {'amount': 10, 'count': 1})

        res = self.client.post('/api/platform/koc/payouts/generate', {'Admin_id': self.finance.admin_id},
                               content_type='application/json')
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(res.json()['generated_count'], 1)
        self.assertEqual({s['reason'][:6] for s in res.json()['skipped']}, {'勞報單還沒審', '還有分潤沒申', '確定撥款金額'})
        self.assertTrue(Payouts.objects.filter(koc=ready.user, amount=500, status='pending').exists())

        # 產生後就不再算「可產生撥款」
        res = self.client.get('/api/platform/koc/payouts/summary', {'Admin_id': self.finance.admin_id})
        self.assertEqual(res.json()['ready'], {'amount': 0, 'count': 0})
