from datetime import timedelta
from io import StringIO

from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone

from api.models import (
    KOC, Application, CampaignProduct, Campaigns, CouponNew, Earnings, KocWallet, KOCMissionNew, Order, OrderItem,
    Product, ReturnRequest, User, Vendor,
)
from api.views.constants import sync_expired_promoting_missions
from api.views.platform import calculate_order_commission

CODE = 'EXPIRED1'


class ExpiredCouponBase(TestCase):
    def setUp(self):
        vendor = Vendor.objects.create(
            vendor_id='V00055', company_name='廠商', contact_name='聯絡人', email='ec@test.com',
            password='x', tax_id='12345678', status='approved',
        )
        self.product = Product.objects.create(
            vendor_id=vendor.vendor_id, product_name='商品', price=1000, stock=99, status='active',
        )
        now = timezone.now()
        self.campaign = Campaigns.objects.create(
            vendor=vendor, name='活動', reward_type='commission', budget=0,
            start_date=now - timedelta(days=30), end_date=now + timedelta(days=5), status='active',
            commission_mode='progressive', commission_tiers=[[10, '3'], [50, '5'], [None, '7']],
        )
        CampaignProduct.objects.create(
            campaign=self.campaign, product=self.product, discount_type='percentage', discount_value=10,
        )
        self.koc_user = User.objects.create(role='koc', name='KOC', email='koc@ec.test', password='x', phone='09')
        self.koc = KOC.objects.create(user=self.koc_user, approval_status='approved')
        application = Application.objects.create(koc=self.koc, campaign=self.campaign, status='approved')
        self.mission = KOCMissionNew.objects.create(application=application, koc=self.koc, stage='promoting')
        self.coupon = CouponNew.objects.create(kocmission=self.mission, promotion_code=CODE, status='active')
        self.buyer = User.objects.create(role='consumer', name='買家', email='b@ec.test', password='x', phone='09')

    def _order(self, quantity=1, subtotal=900, **fields):
        defaults = {
            'user': self.buyer, 'total_amount': subtotal, 'promotion_code': CODE,
            'order_status': 'shipped', 'payment_status': 'paid',
        }
        order = Order.objects.create(**{**defaults, **fields})
        OrderItem.objects.create(
            order=order, product=self.product, quantity=quantity, unit_price=1000, subtotal=subtotal,
        )
        return order

    def _end_campaign(self):
        # 推廣期（promo_days）也結束，優惠碼才會過期；已經建立的訂單是在推廣期內下的
        Campaigns.objects.filter(pk=self.campaign.pk).update(end_date=timezone.now() - timedelta(days=2), promo_days=0)
        Order.objects.filter(promotion_code=CODE).update(created_at=timezone.now() - timedelta(days=3))
        sync_expired_promoting_missions()
        self.coupon.refresh_from_db()
        self.assertEqual(self.coupon.status, 'expired')

    def _complete(self, order):
        order.refresh_from_db()
        order.order_status = 'completed'
        order.completed_at = timezone.now()
        order.save(update_fields=['order_status', 'completed_at'])

    def _balance(self):
        wallet = KocWallet.objects.filter(koc=self.koc).first()
        return wallet.balance_available if wallet else 0


class ExpiredCouponCommissionTests(ExpiredCouponBase):
    def test_order_placed_before_end_and_completed_after_gets_commission(self):
        order = self._order()
        self._end_campaign()
        self._complete(order)
        earning = Earnings.objects.get(order=order)
        self.assertEqual(earning.amount, 27)  # 折後 900 × 3%
        self.assertEqual(self._balance(), 27)

    def test_completing_twice_only_pays_once(self):
        order = self._order()
        self._end_campaign()
        self._complete(order)
        calculate_order_commission(order)
        self.assertEqual(Earnings.objects.filter(order=order).count(), 1)
        self.assertEqual(self._balance(), 27)

    def test_order_placed_after_promo_period_gets_nothing(self):
        Campaigns.objects.filter(pk=self.campaign.pk).update(promo_days=0)
        self._end_campaign()
        order = self._order()
        order.refresh_from_db()
        self._complete(order)
        self.assertFalse(Earnings.objects.filter(order=order).exists())

    def test_deliberately_stopped_coupons_still_get_nothing(self):
        for status in ('inactive', 'disabled'):
            CouponNew.objects.filter(pk=self.coupon.pk).update(status=status)
            order = self._order()
            self._complete(order)
            self.assertFalse(Earnings.objects.filter(order=order).exists(), status)

    def test_buying_with_own_code_still_gets_nothing(self):
        order = self._order(user=self.koc_user)
        self._end_campaign()
        self._complete(order)
        self.assertFalse(Earnings.objects.filter(order=order).exists())

    def test_fully_refunded_order_gets_nothing(self):
        order = self._order(payment_status='refunded')
        self._end_campaign()
        self._complete(order)
        self.assertFalse(Earnings.objects.filter(order=order).exists())

    def test_partially_refunded_item_only_counts_kept_quantity(self):
        order = self._order(quantity=2, subtotal=1800)
        item = order.items.get()
        ReturnRequest.objects.create(
            order=order, order_item=item, user=self.buyer, status='refunded', quantity=1, requested_amount=900,
        )
        self._end_campaign()
        self._complete(order)
        earning = Earnings.objects.get(order=order)
        self.assertEqual(earning.item_quantity, 1)
        self.assertEqual(earning.amount, 27)


class BackfillCommandTests(ExpiredCouponBase):
    def _old_missed_order(self, **fields):
        """模擬修正前的資料：訂單已完成但沒有分潤（用 update 繞過 signal）"""
        order = self._order(**fields)
        Order.objects.filter(pk=order.pk).update(order_status='completed', completed_at=timezone.now())
        return order

    def _run(self, *args):
        out = StringIO()
        call_command('backfill_expired_coupon_commissions', *args, stdout=out)
        return out.getvalue()

    def test_dry_run_reports_amount_without_paying(self):
        order = self._old_missed_order()
        self._end_campaign()
        output = self._run('--dry-run')
        self.assertIn('會補發 1 筆，共 NT$ 27', output)
        self.assertFalse(Earnings.objects.filter(order=order).exists())
        self.assertEqual(self._balance(), 0)

    def test_pays_and_running_twice_does_not_pay_again(self):
        order = self._old_missed_order()
        self._end_campaign()
        self.assertIn('已補發 1 筆', self._run())
        self.assertEqual(Earnings.objects.filter(order=order).count(), 1)
        self.assertEqual(self._balance(), 27)
        self.assertIn('已補發 0 筆', self._run())
        self.assertEqual(self._balance(), 27)

    def test_skips_stopped_coupons_and_active_ones(self):
        self._old_missed_order()
        self.assertIn('已補發 0 筆', self._run())
        CouponNew.objects.filter(pk=self.coupon.pk).update(status='disabled')
        self.assertIn('已補發 0 筆', self._run())
