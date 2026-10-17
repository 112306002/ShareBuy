"""
KOC 合作成效：平台端看 ROAS 與毛利（KOC 分潤是平台出的錢），廠商端只看銷售成效、看不到分潤。

情境：防曬乳售價 1000、成本價 600。KOC 優惠碼帶來 12 件（已完成），分潤累進制
10 件 × 3% + 2 件 × 5% = 300 + 100 = 400。
  淨營業額 12,000、商品成本 7,200、KOC 分潤 400
  平台毛利 = 12,000 − 7,200 − 400 = 4,400；ROAS = 12,000 ÷ 400 = 30
"""
from datetime import timedelta
from decimal import Decimal

from django.test import TestCase, RequestFactory
from django.utils import timezone

from api.koc_commission import platform_commission_setting
from api.models import (
    Admins, Application, CampaignProduct, Campaigns, CouponNew, KOC, KOCMissionNew,
    Order, OrderItem, Product, User, Vendor,
)
from api.views.consumer import _complete_order_with_finance
from api.views.platform import admin_koc_performance
from api.views.vendor import _vendor_koc_performance


class KocPerformanceTest(TestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.finance = Admins.objects.create(
            name='財務', email='f@test.com', password='x', role='finance', status='active')
        self.reviewer = Admins.objects.create(
            name='審核', email='r@test.com', password='x', role='reviewer', status='active')
        self.vendor = Vendor.objects.create(
            vendor_id='V00001', company_name='測試廠商', contact_name='聯絡人',
            email='v1@test.com', password='x', tax_id='12345678', status='approved',
        )
        self.consumer = User.objects.create(
            role='consumer', name='消費者', email='c@test.com', password='x', phone='0900000000')
        koc_user = User.objects.create(
            role='1', name='KOC', email='koc@test.com', password='x', phone='0911111111')
        koc = KOC.objects.create(koc_id='KOC001', user=koc_user)
        self.product = Product.objects.create(
            vendor_id=self.vendor.vendor_id, product_name='防曬乳', price=1000, stock=100,
            status='active', cost_price=Decimal('600'),
        )
        mode, tiers = platform_commission_setting()
        campaign = Campaigns.objects.create(
            vendor=self.vendor, name='夏日防曬', reward_type='commission',
            start_date=timezone.now() - timedelta(days=30), end_date=timezone.now() + timedelta(days=30),
            commission_mode=mode, commission_tiers=tiers,
        )
        CampaignProduct.objects.create(campaign=campaign, product=self.product, koc_commission_rate=Decimal('3'))
        application = Application.objects.create(koc=koc, campaign=campaign, status='approved')
        mission = KOCMissionNew.objects.create(application=application, koc=koc)
        CouponNew.objects.create(kocmission=mission, promotion_code='SUN12', status='active')

        order = Order.objects.create(
            user=self.consumer, total_amount=Decimal('12000'), promotion_code='SUN12',
            order_status='processing', payment_status='paid', shipping_status='delivered',
            delivered_at=timezone.now() - timedelta(days=10),
        )
        OrderItem.objects.create(
            order=order, product=self.product, quantity=12,
            unit_price=Decimal('1000'), subtotal=Decimal('12000'),
        )
        _complete_order_with_finance(order)

    def test_platform_sees_roas_and_gross_profit(self):
        res = admin_koc_performance(self.factory.get('/', {'Admin_id': self.finance.admin_id}))
        self.assertEqual(res.status_code, 200)
        total = res.data['total']
        self.assertEqual(total['net_sales'], 12000)
        self.assertEqual(total['commission'], 400)
        self.assertEqual(total['cost'], 7200)
        self.assertTrue(total['cost_complete'])
        self.assertEqual(total['gross_profit'], 4400)
        self.assertEqual(total['roas'], 30.0)
        self.assertEqual(res.data['campaigns'][0]['vendor_name'], '測試廠商')

    def test_missing_cost_is_flagged(self):
        Product.objects.filter(pk=self.product.pk).update(cost_price=None)
        OrderItem.objects.update(unit_cost=None)
        res = admin_koc_performance(self.factory.get('/', {'Admin_id': self.finance.admin_id}))
        self.assertFalse(res.data['total']['cost_complete'])

    def test_vendor_view_hides_platform_numbers(self):
        total, breakdown = _vendor_koc_performance(self.vendor.vendor_id)
        self.assertEqual(total['net_sales'], 12000)
        for key in ('commission', 'cost', 'gross_profit', 'roas'):
            self.assertNotIn(key, total)
            self.assertNotIn(key, breakdown[0])

    def test_reviewer_cannot_view(self):
        res = admin_koc_performance(self.factory.get('/', {'Admin_id': self.reviewer.admin_id}))
        self.assertEqual(res.status_code, 403)
