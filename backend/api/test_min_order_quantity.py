"""
每筆訂單的最低購買數量（Product.min_order_quantity，見 api/min_order_quantity.py）：

1. 廠商和平台都可以設定，範圍 1～99，預設 1
2. 下單時同一個商品不同選項合併計算，沒達到就整筆擋下
3. 商品列表、商品頁、購物車都帶這個欄位給前端
"""
from datetime import timedelta

from django.test import TestCase
from django.utils import timezone

from api.models import Admins, Campaigns, CampaignProduct, Cart, CartItem, Order, Product, ProductOption, User, Vendor
from api.test_auth_helpers import AuthClient


class MinOrderQuantityTest(TestCase):
    def setUp(self):
        self.vendor = Vendor.objects.create(
            vendor_id='V00001', company_name='襪子廠', contact_name='王', email='v@moq.test',
            password='x', tax_id='12345678', status='approved',
        )
        self.admin = Admins.objects.create(name='上架', email='c@moq.test', password='x', role='catalog', status='active')
        self.buyer = User.objects.create(role='2', name='買家', email='b@moq.test', password='x', phone='0911')
        self.client = AuthClient(user=self.buyer, vendor=self.vendor, admin=self.admin)
        self.product = Product.objects.create(
            vendor_id='V00001', product_name='機能襪', price=150, stock=50, status='active', min_order_quantity=3,
        )
        now = timezone.now()
        campaign = Campaigns.objects.create(vendor=self.vendor, name='活動', budget=1000, reward_type='cash',
                                            start_date=now - timedelta(days=1), end_date=now + timedelta(days=5))
        CampaignProduct.objects.create(campaign=campaign, product=self.product)

    def _post(self, path, payload):
        return self.client.post(path, payload, content_type='application/json')

    def _order(self, items):
        return self._post('/api/consumer/order/create', {
            'User_id': self.buyer.user_id, 'items': items, 'shipping_method': 'home',
            'recipient': '測試收件人', 'recipient_phone': '0912345678', 'recipient_address': '測試地址123號',
            'recipient_city': '台北市', 'recipient_district': '大安區', 'recipient_postal_code': '106',
        })

    # ── 設定 ──

    def test_vendor_sets_on_create_and_update(self):
        res = self._post('/api/vendor/product/create', {
            'vendor_id': 'V00001', 'product_name': '毛巾', 'suggested_price': 300, 'stock': 10, 'min_order_quantity': 2,
        })
        self.assertEqual(res.status_code, 201, res.content)
        product = Product.objects.get(product_id=res.json()['product_id'])
        self.assertEqual(product.min_order_quantity, 2)

        res = self._post('/api/vendor/product/update', {
            'vendor_id': 'V00001', 'product_id': product.product_id, 'min_order_quantity': 5,
        })
        self.assertEqual(res.status_code, 200, res.content)
        product.refresh_from_db()
        self.assertEqual(product.min_order_quantity, 5)

    def test_defaults_to_one(self):
        res = self._post('/api/vendor/product/create', {
            'vendor_id': 'V00001', 'product_name': '毛巾', 'suggested_price': 300, 'stock': 10,
        })
        self.assertEqual(Product.objects.get(product_id=res.json()['product_id']).min_order_quantity, 1)

    def test_platform_can_change_it(self):
        res = self._post('/api/platform/product/update', {
            'Admin_id': self.admin.pk, 'vendor_id': 'V00001', 'product_id': self.product.product_id,
            'min_order_quantity': 6,
        })
        self.assertEqual(res.status_code, 200, res.content)
        self.product.refresh_from_db()
        self.assertEqual(self.product.min_order_quantity, 6)

    def test_out_of_range_rejected(self):
        for value in (0, 100):
            res = self._post('/api/vendor/product/update', {
                'vendor_id': 'V00001', 'product_id': self.product.product_id, 'min_order_quantity': value,
            })
            self.assertEqual(res.status_code, 400, value)
        self.product.refresh_from_db()
        self.assertEqual(self.product.min_order_quantity, 3)

    # ── 下單 ──

    def test_order_below_minimum_rejected(self):
        res = self._order([{'Product_id': self.product.product_id, 'Quantity': 2}])
        self.assertEqual(res.status_code, 400)
        self.assertEqual(res.json()['err'], '機能襪 每筆訂單至少要買 3 件')
        self.assertFalse(Order.objects.exists())
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock, 50)

    def test_order_at_minimum_succeeds(self):
        res = self._order([{'Product_id': self.product.product_id, 'Quantity': 3}])
        self.assertEqual(res.status_code, 201, res.content)

    def test_options_count_together(self):
        self.product.option_label = '顏色'
        self.product.save()
        black = ProductOption.objects.create(product=self.product, name='黑色', stock=10)
        white = ProductOption.objects.create(product=self.product, name='白色', stock=10)
        res = self._order([
            {'Product_id': self.product.product_id, 'Quantity': 2, 'Option_id': black.option_id},
            {'Product_id': self.product.product_id, 'Quantity': 1, 'Option_id': white.option_id},
        ])
        self.assertEqual(res.status_code, 201, res.content)

    # ── 前端拿得到 ──

    def test_exposed_to_shop_and_cart(self):
        listed = self.client.get('/api/consumer/products').json()
        self.assertEqual(listed[0]['min_order_quantity'], 3)
        detail = self.client.get(f'/api/consumer/product/detail?Product_id={self.product.product_id}').json()
        self.assertEqual(detail['min_order_quantity'], 3)

        cart = Cart.objects.create(user=self.buyer, status='active')
        CartItem.objects.create(cart=cart, product=self.product, quantity=1, unit_price=150, subtotal=150)
        viewed = self.client.get(f'/api/consumer/cart/view?User_id={self.buyer.user_id}').json()
        self.assertEqual(viewed['items'][0]['min_order_quantity'], 3)
