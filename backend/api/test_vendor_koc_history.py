"""
廠商審核時看 KOC 的過往接案紀錄：

1. 成效改看有效訂單數與件數：排除已取消、已退款的訂單，只算活動商品
2. 別家廠商的活動不給金額；自家活動顯示貨款（成本價 × 件數），不是售價
3. 審核列表的平均接案訂單跟接案紀錄同一個算法
"""
from datetime import timedelta
from decimal import Decimal

from django.test import TestCase
from django.utils import timezone

from api.models import (
    KOC, Application, CampaignProduct, Campaigns, CouponNew, KOCMissionNew, Order, OrderItem, Product, ReturnRequest,
    User, Vendor,
)
from api.test_auth_helpers import AuthClient


class VendorKocHistoryTest(TestCase):
    def setUp(self):
        self.vendor = Vendor.objects.create(vendor_id='V00001', company_name='水壺廠', contact_name='王', email='v@t.test',
                                            password='x', tax_id='1', status='approved')
        other_vendor = Vendor.objects.create(vendor_id='V00002', company_name='杯子廠', contact_name='李', email='v2@t.test',
                                             password='x', tax_id='2', status='approved')
        self.bottle = Product.objects.create(vendor_id='V00001', product_name='保溫水壺', price=590, cost_price=300,
                                             stock=50, status='active')
        self.cup = Product.objects.create(vendor_id='V00002', product_name='馬克杯', price=300, cost_price=100,
                                          stock=50, status='active')
        user = User.objects.create(role='koc', name='KOC', email='k@t.test', password='x', phone='0900')
        self.koc = KOC.objects.create(user=user, approval_status='approved')
        self.buyer = User.objects.create(role='consumer', name='買家', email='b@t.test', password='x', phone='0911')

        self.own_mission = self._mission(self.vendor, self.bottle, 'OWN001')
        self.other_mission = self._mission(other_vendor, self.cup, 'OTHER001')

        # 自家活動：2 筆有效（共 3 件）、1 筆取消、1 筆退款完成
        self._order('OWN001', self.bottle, 1)
        self._order('OWN001', self.bottle, 2)
        self._order('OWN001', self.bottle, 5, order_status='cancelled')
        refunded = self._order('OWN001', self.bottle, 4)
        ReturnRequest.objects.create(order=refunded, user=self.buyer, reason='defective', requested_amount=Decimal('590'),
                                     status='refunded')
        # 別家活動：1 筆有效
        self._order('OTHER001', self.cup, 1)

        # 這位 KOC 申請了自家另一個活動，廠商才看得到接案紀錄
        now = timezone.now()
        campaign = Campaigns.objects.create(vendor=self.vendor, name='新活動', budget=1000, reward_type='cash',
                                            start_date=now, end_date=now + timedelta(days=10))
        Application.objects.create(koc=self.koc, campaign=campaign, status='pending')
        self.client = AuthClient(vendor=self.vendor)

    def _mission(self, vendor, product, code):
        now = timezone.now()
        campaign = Campaigns.objects.create(vendor=vendor, name=f'{product.product_name}推廣', budget=1000,
                                            reward_type='cash', start_date=now - timedelta(days=30),
                                            end_date=now - timedelta(days=1))
        CampaignProduct.objects.create(campaign=campaign, product=product, discount_type='percent', discount_value=10)
        application = Application.objects.create(koc=self.koc, campaign=campaign, status='approved')
        mission = KOCMissionNew.objects.create(application=application, koc=self.koc, stage='completed')
        CouponNew.objects.create(kocmission=mission, promotion_code=code, status='active')
        return mission

    def _order(self, code, product, quantity, order_status='completed'):
        order = Order.objects.create(user=self.buyer, total_amount=Decimal(product.price * quantity),
                                     shipping_fee=Decimal('0'), promotion_code=code, payment_status='paid',
                                     order_status=order_status)
        OrderItem.objects.create(order=order, product=product, quantity=quantity, unit_price=product.price,
                                 subtotal=product.price * quantity)
        return order

    def test_history_counts_valid_orders_and_hides_other_vendor_amounts(self):
        res = self.client.get('/api/vendor/koc/history', {'vendor_id': 'V00001', 'koc_id': self.koc.koc_id})
        self.assertEqual(res.status_code, 200, res.content)
        data = res.json()
        rows = {row['kocmission_id']: row for row in data['missions']}

        own = rows[self.own_mission.kocmission_id]
        self.assertEqual((own['orders'], own['units']), (2, 3))
        self.assertEqual(own['cost_amount'], 900.0)  # 成本價 300 × 3 件

        other = rows[self.other_mission.kocmission_id]
        self.assertEqual((other['orders'], other['units']), (1, 1))
        self.assertIsNone(other['cost_amount'])
        self.assertEqual(other['campaign_name'], '其他廠商的活動')

        summary = data['summary']
        self.assertEqual((summary['total_orders'], summary['total_units']), (3, 4))
        self.assertEqual(summary['avg_orders'], 1.5)
        self.assertNotIn('total_sales_amount', summary)
        self.assertNotIn('avg_sales_amount', summary)

    def test_application_list_uses_average_orders(self):
        res = self.client.get('/api/vendor/application/getlist', {'vendor_id': 'V00001'})
        self.assertEqual(res.status_code, 200, res.content)
        application = next(a for a in res.json()['applications'] if a['koc_id'] == self.koc.koc_id)
        self.assertEqual(application['koc_avg_orders'], 1.5)
        self.assertNotIn('koc_avg_sales_amount', application)
