"""
同一個消費者、同一個活動的優惠碼限用一次（換一位 KOC 的碼也算）：輸入優惠碼、下單時都要檢查，
建立付款前再檢查一次；直接打 API 也不能重複使用。取消、還沒付款成功的訂單不算用過。
"""
from datetime import timedelta
from unittest import mock

from django.test import TestCase
from django.utils import timezone

from api.models import (
    KOC, Application, CampaignProduct, Campaigns, CouponNew, KOCMissionNew, Order, Product, User, Vendor,
)
from api.test_auth_helpers import AuthClient


class CouponUsageLimitTest(TestCase):
    def setUp(self):
        vendor = Vendor.objects.create(vendor_id='V00001', company_name='枕頭廠', contact_name='王', email='v@c.test',
                                       password='x', tax_id='1', status='approved')
        self.product = Product.objects.create(vendor_id='V00001', product_name='枕頭', price=1000, stock=10,
                                              status='active')
        now = timezone.now()
        campaign = Campaigns.objects.create(vendor=vendor, name='枕頭推廣', budget=1000, reward_type='cash',
                                            start_date=now - timedelta(days=1), end_date=now + timedelta(days=10))
        CampaignProduct.objects.create(campaign=campaign, product=self.product, discount_type='percentage',
                                       discount_value=10)
        self._coupon(campaign, 'k1@c.test', 'KOC1')
        self._coupon(campaign, 'k2@c.test', 'KOC2')
        self.buyer = User.objects.create(role='consumer', name='買家', email='b@c.test', password='x', phone='0911')
        self.client = AuthClient(user=self.buyer)

    def _coupon(self, campaign, email, code):
        user = User.objects.create(role='koc', name=code, email=email, password='x', phone='0900')
        koc = KOC.objects.create(user=user, approval_status='approved')
        application = Application.objects.create(koc=koc, campaign=campaign, status='approved')
        mission = KOCMissionNew.objects.create(application=application, koc=koc, stage='publishing')
        CouponNew.objects.create(kocmission=mission, promotion_code=code, status='active')

    def _order(self, code='KOC1', client=None, buyer=None):
        return (client or self.client).post('/api/consumer/order/create', {
            'User_id': (buyer or self.buyer).user_id, 'Promotion_code': code, 'shipping_method': 'home',
            'items': [{'Product_id': self.product.product_id, 'Quantity': 1}],
            'recipient': '測試收件人', 'recipient_phone': '0912345678', 'recipient_address': '測試地址123號',
            'recipient_city': '台北市', 'recipient_district': '大安區', 'recipient_postal_code': '106',
        }, content_type='application/json')

    def _paid_order(self, code='KOC1'):
        res = self._order(code)
        self.assertEqual(res.status_code, 201, res.content)
        Order.objects.filter(order_id=res.json()['orderId']).update(payment_status='paid')
        return res.json()['orderId']

    def _verify(self, code='KOC1'):
        return self.client.post('/api/consumer/coupon/verify', {'Promotion_code': code, 'User_id': self.buyer.user_id},
                                content_type='application/json')

    def test_paid_order_blocks_reuse_without_side_effects(self):
        self._paid_order()
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock, 9)

        self.assertEqual(self._verify().status_code, 400)
        res = self._order()
        self.assertEqual(res.status_code, 400, res.content)
        self.assertIn('限用一次', res.json()['err'])
        self.assertEqual(Order.objects.filter(user=self.buyer).count(), 1)
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock, 9)

    def test_unpaid_order_does_not_count(self):
        # 刷卡失敗或中途離開，要能用同一組碼重新下單
        for payment_status in ('unpaid', 'pending', 'failed'):
            res = self._order()
            self.assertEqual(res.status_code, 201, res.content)
            Order.objects.filter(order_id=res.json()['orderId']).update(payment_status=payment_status)
            self.assertEqual(self._verify().status_code, 200)

    def test_refunded_order_still_counts(self):
        order_id = self._paid_order()
        Order.objects.filter(order_id=order_id).update(payment_status='refunded')
        self.assertEqual(self._order().status_code, 400)

    def test_cancelled_order_does_not_count(self):
        order_id = self._paid_order()
        Order.objects.filter(order_id=order_id).update(order_status='cancelled')
        self.assertEqual(self._order().status_code, 201)

    def test_other_koc_code_in_same_campaign_counts_as_used(self):
        self._paid_order()
        self.assertEqual(self._verify('KOC2').status_code, 400)
        res = self._order(code='KOC2')
        self.assertEqual(res.status_code, 400, res.content)
        self.assertIn('限用一次', res.json()['err'])

    def test_payment_rejected_when_other_koc_code_already_paid(self):
        unpaid = self._order(code='KOC2').json()['orderId']
        self._paid_order()
        self.assertEqual(self._pay(unpaid).status_code, 400)

    def test_other_buyer_and_other_campaign_still_work(self):
        self._paid_order()

        other = User.objects.create(role='consumer', name='別人', email='o@c.test', password='x', phone='0922')
        self.assertEqual(self._order(client=AuthClient(user=other), buyer=other).status_code, 201)

        vendor = Vendor.objects.get(vendor_id='V00001')
        now = timezone.now()
        campaign = Campaigns.objects.create(vendor=vendor, name='別的活動', budget=1000, reward_type='cash',
                                            start_date=now - timedelta(days=1), end_date=now + timedelta(days=10))
        self._coupon(campaign, 'k3@c.test', 'OTHER')
        self.assertEqual(self._order(code='OTHER').status_code, 201)

    def _pay(self, order_id):
        with mock.patch('payments.views.create_order_payment'), mock.patch(
            'payments.views.build_payment_form', return_value={'action': 'a', 'method': 'POST', 'fields': {}},
        ):
            return self.client.post('/api/payments/create/', {'Order_id': order_id}, content_type='application/json')

    def test_payment_rejected_when_code_paid_on_another_order(self):
        # 兩筆未付款訂單都用同一組碼：一筆付款成功後，另一筆不能再付
        first = self._order().json()['orderId']
        second = self._order().json()['orderId']
        self.assertEqual(self._pay(first).status_code, 200)
        self.assertEqual(self._pay(second).status_code, 200)

        Order.objects.filter(order_id=first).update(payment_status='paid')
        res = self._pay(second)
        self.assertEqual(res.status_code, 400, res.content)
        self.assertIn('限用一次', res.json()['err'])

    def test_orders_without_code_are_not_limited(self):
        for _ in range(2):
            res = self.client.post('/api/consumer/order/create', {
                'User_id': self.buyer.user_id, 'shipping_method': 'home',
                'items': [{'Product_id': self.product.product_id, 'Quantity': 1}],
                'recipient': '測試收件人', 'recipient_phone': '0912345678', 'recipient_address': '測試地址123號',
                'recipient_city': '台北市', 'recipient_district': '大安區', 'recipient_postal_code': '106',
            }, content_type='application/json')
            self.assertEqual(res.status_code, 201, res.content)
