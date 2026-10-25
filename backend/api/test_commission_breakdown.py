"""
分潤詳情的分潤比例：顯示這筆實際套用的級距（累進制跨層時拆開），不再顯示「金額 ÷ 基礎」倒推的比例。

1. 新分潤記下建立當下的件數位置，跨層訂單顯示 3% × 2 件、5% × 2 件
2. 整筆在同一層時顯示該層分潤率（不會因四捨五入出現 3.03%）
3. 舊資料沒記件數位置時重建；重建結果跟實際金額對不上就回 None，前端改顯示原本的分潤率
"""
from datetime import timedelta
from decimal import Decimal

from django.test import TestCase
from django.utils import timezone

from api.koc_commission import earnings_rate_breakdown
from api.models import (
    KOC, Application, CampaignProduct, Campaigns, CouponNew, Earnings, KOCMissionNew, Order, OrderItem, Product, User,
    Vendor,
)
from api.test_auth_helpers import AuthClient
from api.views.platform import calculate_order_commission


class CommissionBreakdownTest(TestCase):
    def setUp(self):
        vendor = Vendor.objects.create(vendor_id='V00001', company_name='防曬廠', contact_name='王', email='v@b.test',
                                       password='x', tax_id='1', status='approved')
        # 單價 330：每件 3% = 9.9 元，四捨五入後倒推的比例不會剛好是 3%
        self.product = Product.objects.create(vendor_id='V00001', product_name='防曬乳', price=330, stock=500,
                                              status='active')
        now = timezone.now()
        campaign = Campaigns.objects.create(
            vendor=vendor, name='防曬推廣', budget=1000, reward_type='commission',
            start_date=now - timedelta(days=30), end_date=now + timedelta(days=30),
            commission_mode='progressive', commission_tiers=[[10, '3'], [50, '5'], [None, '7']],
        )
        CampaignProduct.objects.create(campaign=campaign, product=self.product, discount_type='percentage',
                                       discount_value=10)
        self.koc_user = User.objects.create(role='koc', name='KOC', email='k@b.test', password='x', phone='0900')
        koc = KOC.objects.create(user=self.koc_user, approval_status='approved')
        application = Application.objects.create(koc=koc, campaign=campaign, status='approved')
        self.mission = KOCMissionNew.objects.create(application=application, koc=koc, stage='promoting')
        CouponNew.objects.create(kocmission=self.mission, promotion_code='SUN01', status='active')
        self.buyer = User.objects.create(role='consumer', name='買家', email='b@b.test', password='x', phone='0911')

    def _complete_order(self, quantity):
        order = Order.objects.create(
            user=self.buyer, total_amount=Decimal(330 * quantity), promotion_code='SUN01',
            order_status='completed', payment_status='paid', shipping_status='delivered',
            delivered_at=timezone.now(), completed_at=timezone.now(),
        )
        OrderItem.objects.create(order=order, product=self.product, quantity=quantity, unit_price=330,
                                 subtotal=330 * quantity)
        calculate_order_commission(order)
        return Earnings.objects.get(order=order)

    def _breakdown(self, earning):
        earning = Earnings.objects.select_related('kocmission__application__campaign').get(pk=earning.pk)
        return earnings_rate_breakdown([earning])[earning.pk]

    def test_new_earnings_show_tier_segments(self):
        first = self._complete_order(8)
        second = self._complete_order(4)

        self.assertEqual(first.commission_start_quantity, 0)
        self.assertEqual(self._breakdown(first), {
            'segments': [{'rate': '3', 'quantity': 8}], 'first_unit': 1, 'last_unit': 8,
        })
        # 第 9–12 件：2 件 3%、2 件 5%
        self.assertEqual(self._breakdown(second), {
            'segments': [{'rate': '3', 'quantity': 2}, {'rate': '5', 'quantity': 2}], 'first_unit': 9, 'last_unit': 12,
        })
        # 存的分潤率是倒推的數字（不是 3 也不是 5），所以才要改顯示級距
        self.assertNotIn(Decimal(second.commission_rate), (Decimal('3'), Decimal('5')))

        res = AuthClient(user=self.koc_user).get('/api/koc/revenue/getHistory', {'user_id': self.koc_user.user_id})
        history = {row['commission_breakdown']['first_unit']: row for row in res.json()['history']}
        self.assertEqual(history[9]['commission_breakdown']['segments'][1], {'rate': '5', 'quantity': 2})

    def test_old_earnings_are_rebuilt_or_fall_back(self):
        first = self._complete_order(8)
        second = self._complete_order(4)
        Earnings.objects.filter(pk__in=[first.pk, second.pk]).update(commission_start_quantity=None)

        # 重建出來的位置跟實際金額吻合
        self.assertEqual(self._breakdown(second)['first_unit'], 9)

        # 前面那筆後來取消了：重建會變成第 1–4 件，跟當初發放的金額對不上，改回 None
        Earnings.objects.filter(pk=first.pk).update(status='cancelled')
        self.assertIsNone(self._breakdown(second))
