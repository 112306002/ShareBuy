"""
出貨運費由誰付（Vendor.shipping_fee_payer，見 api/shipping_fee.py）：

1. 預設消費者付：宅配 130、超商 65 加進訂單金額
2. 廠商付：消費者免運，訂單記下 shipping_fee_payer=vendor；之後廠商改設定不影響已成立的訂單
3. 廠商付的訂單不能用平台的綠界物流開單，要廠商自己出貨填單號
4. 廠商在個人資料、平台在廠商管理都能設定；平台只有能看廠商列表的角色能改，會留操作紀錄
5. 商品列表、商品頁、購物車帶 vendor_pays_shipping 給前端顯示免運
"""
from datetime import timedelta

from django.test import TestCase
from django.utils import timezone

from api.models import (
    Admins, AdminAuditLogs, Campaigns, CampaignProduct, Cart, CartItem, Order, Product, User, Vendor,
)
from api.test_auth_helpers import AuthClient


class ShippingFeePayerTest(TestCase):
    def setUp(self):
        self.vendor = Vendor.objects.create(
            vendor_id='V00001', company_name='免運廠', contact_name='王', email='v@ship.test',
            password='x', tax_id='12345678', status='approved',
        )
        self.admin = Admins.objects.create(name='上架', email='c@ship.test', password='x', role='catalog', status='active')
        self.buyer = User.objects.create(role='2', name='買家', email='b@ship.test', password='x', phone='0911')
        self.client = AuthClient(user=self.buyer, vendor=self.vendor, admin=self.admin)
        self.product = Product.objects.create(vendor_id='V00001', product_name='毛巾', price=500, stock=50, status='active')
        now = timezone.now()
        campaign = Campaigns.objects.create(vendor=self.vendor, name='活動', budget=1000, reward_type='cash',
                                            start_date=now - timedelta(days=1), end_date=now + timedelta(days=5))
        CampaignProduct.objects.create(campaign=campaign, product=self.product)

    def _post(self, path, payload):
        return self.client.post(path, payload, content_type='application/json')

    def _order(self, shipping_method='home'):
        res = self._post('/api/consumer/order/create', {
            'User_id': self.buyer.user_id, 'items': [{'Product_id': self.product.product_id, 'Quantity': 1}],
            'shipping_method': shipping_method, 'recipient': '測試收件人', 'recipient_phone': '0912345678',
            'recipient_address': '測試地址123號', 'recipient_city': '台北市', 'recipient_district': '大安區',
            'recipient_postal_code': '106', 'store_id': '12345', 'store_name': '測試門市', 'store_address': '門市地址',
        })
        self.assertEqual(res.status_code, 201, res.content)
        return Order.objects.get(order_id=res.json()['orderId'])

    def _vendor_pays(self):
        self.vendor.shipping_fee_payer = 'vendor'
        self.vendor.save()

    # ── 結帳金額 ──

    def test_consumer_pays_by_default(self):
        self.assertEqual(Vendor.objects.get(pk='V00001').shipping_fee_payer, 'consumer')
        home, cvs = self._order('home'), self._order('cvs')
        self.assertEqual((home.shipping_fee, home.total_amount, home.shipping_fee_payer), (130, 630, 'consumer'))
        self.assertEqual((cvs.shipping_fee, cvs.total_amount), (65, 565))

    def test_vendor_pays_means_free_shipping(self):
        self._vendor_pays()
        for method in ('home', 'cvs'):
            order = self._order(method)
            self.assertEqual((order.shipping_fee, order.total_amount, order.shipping_fee_payer), (0, 500, 'vendor'))

    def test_existing_order_keeps_its_payer(self):
        self._vendor_pays()
        order = self._order()
        self.vendor.shipping_fee_payer = 'consumer'
        self.vendor.save()
        order.refresh_from_db()
        self.assertEqual((order.shipping_fee_payer, order.total_amount), ('vendor', 500))

    # ── 出貨 ──

    def test_vendor_paid_order_cannot_use_platform_logistics(self):
        self._vendor_pays()
        order = self._order()
        Order.objects.filter(pk=order.pk).update(payment_status='paid')
        res = self._post('/api/vendor/order/createLogistics', {'vendor_id': 'V00001', 'order_id': str(order.order_id)})
        self.assertEqual(res.status_code, 400)
        self.assertIn('自行安排物流', res.json()['err'])

        detail = self.client.get(f'/api/vendor/order/getDetail?vendor_id=V00001&order_id={order.order_id}').json()
        self.assertEqual(detail['order']['shipping_fee_payer'], 'vendor')

    # ── 設定 ──

    def test_vendor_sets_it_in_profile(self):
        res = self._post('/api/vendor/profile/update', {'vendor_id': 'V00001', 'shipping_fee_payer': 'vendor'})
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(Vendor.objects.get(pk='V00001').shipping_fee_payer, 'vendor')
        profile = self.client.get('/api/vendor/profile/get?vendor_id=V00001').json()
        self.assertEqual(profile['vendor']['shipping_fee_payer'], 'vendor')

        res = self._post('/api/vendor/profile/update', {'vendor_id': 'V00001', 'shipping_fee_payer': 'platform'})
        self.assertEqual(res.status_code, 400)

    def test_platform_sets_it_with_audit_log(self):
        res = self._post('/api/platform/vendor/shippingFeePayer', {
            'Admin_id': self.admin.pk, 'Vendor_id': 'V00001', 'shipping_fee_payer': 'vendor',
        })
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(Vendor.objects.get(pk='V00001').shipping_fee_payer, 'vendor')
        log = AdminAuditLogs.objects.get(action_type='update_vendor_shipping_fee_payer')
        self.assertIn('消費者付運費 → 廠商付運費', log.action_reason)

        res = self._post('/api/platform/vendor/shippingFeePayer', {
            'Admin_id': self.admin.pk, 'Vendor_id': 'V00001', 'shipping_fee_payer': 'nobody',
        })
        self.assertEqual(res.status_code, 400)

    def test_platform_role_without_permission_rejected(self):
        support = Admins.objects.create(name='客服', email='s@ship.test', password='x', role='support', status='active')
        client = AuthClient(admin=support)
        res = client.post('/api/platform/vendor/shippingFeePayer', {
            'Admin_id': support.pk, 'Vendor_id': 'V00001', 'shipping_fee_payer': 'vendor',
        }, content_type='application/json')
        self.assertEqual(res.status_code, 403)
        self.assertEqual(Vendor.objects.get(pk='V00001').shipping_fee_payer, 'consumer')

    # ── 前端拿得到 ──

    def test_exposed_to_shop_and_cart(self):
        self._vendor_pays()
        self.assertTrue(self.client.get('/api/consumer/products').json()[0]['vendor_pays_shipping'])
        detail = self.client.get(f'/api/consumer/product/detail?Product_id={self.product.product_id}').json()
        self.assertTrue(detail['vendor_pays_shipping'])

        cart = Cart.objects.create(user=self.buyer, status='active')
        CartItem.objects.create(cart=cart, product=self.product, quantity=1, unit_price=500, subtotal=500)
        viewed = self.client.get(f'/api/consumer/cart/view?User_id={self.buyer.user_id}').json()
        self.assertTrue(viewed['items'][0]['vendor_pays_shipping'])
