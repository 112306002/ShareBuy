"""
商品多張照片與選項（api/product_options.py）：

1. 上架：最多 9 張照片、第一張是封面；選項各自記庫存，商品庫存 = 選項加總
2. 修改：改名／改庫存、拿掉的選項停用（舊訂單仍查得到名稱）；有選項的商品不能放進組合
3. 購物車與下單：有選項一定要選；庫存看選項自己的；下單扣選項庫存、取消加回
4. 訂單、ERP 帶選項名稱與選項料號
"""
from datetime import timedelta

from django.test import TestCase
from django.utils import timezone

from api.models import (
    Campaigns, CampaignProduct, Cart, CartItem, Order, OrderItem, Product, ProductBundleItem,
    ProductOption, User, Vendor,
)
from api.test_auth_helpers import AuthClient
from api.views.constants import restore_order_stock


class ProductOptionsTest(TestCase):
    def setUp(self):
        self.vendor = Vendor.objects.create(
            vendor_id='V00001', company_name='水壺廠', contact_name='王', email='v@opt.test',
            password='x', tax_id='12345678', status='approved',
        )
        self.buyer = User.objects.create(role='consumer', name='買家', email='b@opt.test', password='x', phone='0911')
        self.client = AuthClient(user=self.buyer, vendor=self.vendor)

    def _create(self, **overrides):
        payload = {
            'vendor_id': 'V00001', 'product_name': '保溫水壺', 'price': 590, 'stock': 0,
            'image_urls': ['https://cdn.test/1.png', 'https://cdn.test/2.png'],
            'option_label': '顏色',
            'options': [{'name': '粉色', 'stock': 3}, {'name': '藍色', 'stock': 0, 'vendor_sku': 'BTL-BLU'},
                        {'name': '黑色', 'stock': 5}],
        }
        payload.update(overrides)
        return self.client.post('/api/vendor/product/create', payload, content_type='application/json')

    def _option(self, product, name):
        return ProductOption.objects.get(product=product, name=name)

    def _put_on_sale(self, product):
        now = timezone.now()
        campaign = Campaigns.objects.create(vendor=self.vendor, name='活動', budget=1000, reward_type='cash',
                                            start_date=now - timedelta(days=1), end_date=now + timedelta(days=5))
        CampaignProduct.objects.create(campaign=campaign, product=product)

    # ---- 1. 上架 ----

    def test_create_with_images_and_options(self):
        res = self._create()
        self.assertEqual(res.status_code, 201, res.content)
        product = Product.objects.get(product_id=res.json()['product_id'])
        self.assertEqual(product.image_url, 'https://cdn.test/1.png')
        self.assertEqual(product.image_urls, ['https://cdn.test/1.png', 'https://cdn.test/2.png'])
        self.assertEqual((product.option_label, product.stock), ('顏色', 8))

        res = self.client.get('/api/vendor/product/getlist', {'vendor_id': 'V00001'})
        row = res.json()['products'][0]
        self.assertEqual([o['name'] for o in row['options']], ['粉色', '藍色', '黑色'])
        self.assertEqual(row['options'][1]['vendor_sku'], 'BTL-BLU')
        self.assertEqual(len(row['image_urls']), 2)

    def test_create_validation(self):
        too_many = [f'https://cdn.test/{i}.png' for i in range(10)]
        self.assertEqual(self._create(image_urls=too_many).status_code, 400)
        self.assertEqual(self._create(option_label='').status_code, 400)
        self.assertEqual(self._create(options=[{'name': '粉色', 'stock': 1}, {'name': '粉色', 'stock': 1}]).status_code, 400)
        self.assertEqual(self._create(options=[{'name': '粉+藍', 'stock': 1}]).status_code, 400)
        self.assertEqual(Product.objects.count(), 0)

    # ---- 2. 修改 ----

    def test_update_renames_and_deactivates_removed_options(self):
        product = Product.objects.get(product_id=self._create().json()['product_id'])
        pink, blue = self._option(product, '粉色'), self._option(product, '藍色')
        res = self.client.post('/api/vendor/product/update', {
            'vendor_id': 'V00001', 'product_id': product.product_id, 'option_label': '顏色',
            'options': [{'option_id': pink.option_id, 'name': '櫻花粉', 'stock': 10},
                        {'name': '綠色', 'stock': 2}],
        }, content_type='application/json')
        self.assertEqual(res.status_code, 200, res.content)
        pink.refresh_from_db()
        blue.refresh_from_db()
        product.refresh_from_db()
        self.assertEqual((pink.name, pink.stock, pink.is_active), ('櫻花粉', 10, True))
        self.assertFalse(blue.is_active)
        self.assertEqual(product.stock, 12)

        # 拿掉全部選項：改回單一庫存
        res = self.client.post('/api/vendor/product/update', {
            'vendor_id': 'V00001', 'product_id': product.product_id, 'options': [], 'stock': 7,
        }, content_type='application/json')
        product.refresh_from_db()
        self.assertEqual((product.option_label, product.stock), (None, 7))

    def test_products_with_options_cannot_be_bundle_components(self):
        product = Product.objects.get(product_id=self._create().json()['product_id'])
        plain = Product.objects.create(vendor_id='V00001', product_name='杯刷', price=100, stock=5, status='active')
        res = self.client.post('/api/vendor/bundle/create', {
            'vendor_id': 'V00001', 'product_name': '水壺組', 'price': 650,
            'items': [{'product_id': product.product_id, 'quantity': 1}, {'product_id': plain.product_id, 'quantity': 1}],
        }, content_type='application/json')
        self.assertEqual(res.status_code, 400)
        self.assertIn('有選項的商品不能放進組合', res.json()['err'])

        bundle = Product.objects.create(vendor_id='V00001', product_name='杯刷組', price=180, stock=2,
                                        status='active', is_bundle=True)
        ProductBundleItem.objects.create(bundle=bundle, component=plain, quantity=2)
        res = self.client.post('/api/vendor/product/update', {
            'vendor_id': 'V00001', 'product_id': plain.product_id, 'option_label': '顏色',
            'options': [{'name': '白', 'stock': 1}],
        }, content_type='application/json')
        self.assertEqual(res.status_code, 400)

    # ---- 3. 購物車與下單 ----

    def _order_payload(self, items):
        return {
            'User_id': self.buyer.user_id, 'items': items, 'shipping_method': 'home',
            'recipient': '測試收件人', 'recipient_phone': '0912345678', 'recipient_address': '測試地址123號',
            'recipient_city': '台北市', 'recipient_district': '大安區', 'recipient_postal_code': '106',
        }

    def test_cart_requires_valid_option(self):
        product = Product.objects.get(product_id=self._create().json()['product_id'])
        self._put_on_sale(product)
        cart = Cart.objects.create(user=self.buyer, status='active')
        add = lambda **extra: self.client.post('/api/consumer/cart/item/add', {  # noqa: E731
            'Cart_id': cart.cart_id, 'Product_id': product.product_id, 'Quantity': 1, **extra,
        }, content_type='application/json')

        self.assertEqual(add().status_code, 400)
        self.assertEqual(add(Option_id=999999).status_code, 400)
        pink, black = self._option(product, '粉色'), self._option(product, '黑色')
        self.assertEqual(add(Option_id=pink.option_id).status_code, 201)
        self.assertEqual(add(Option_id=black.option_id).status_code, 201)
        self.assertEqual(add(Option_id=pink.option_id).status_code, 201)
        # 同商品不同選項是不同品項，同選項會累加
        self.assertEqual(
            sorted((i.option.name, i.quantity) for i in CartItem.objects.filter(cart=cart)),
            [('粉色', 2), ('黑色', 1)],
        )
        res = self.client.get('/api/consumer/cart/view', {'User_id': self.buyer.user_id})
        self.assertEqual({i['option_name'] for i in res.json()['items']}, {'粉色', '黑色'})

    def test_order_checks_and_deducts_option_stock_and_cancel_restores(self):
        product = Product.objects.get(product_id=self._create().json()['product_id'])
        pink, blue = self._option(product, '粉色'), self._option(product, '藍色')

        res = self.client.post('/api/consumer/order/create', self._order_payload(
            [{'Product_id': product.product_id, 'Quantity': 1}]), content_type='application/json')
        self.assertEqual(res.status_code, 400)  # 沒選選項
        res = self.client.post('/api/consumer/order/create', self._order_payload(
            [{'Product_id': product.product_id, 'Quantity': 1, 'Option_id': blue.option_id}]),
            content_type='application/json')
        self.assertEqual(res.status_code, 400)  # 藍色庫存 0，就算商品總庫存還有 8
        self.assertIn('藍色', res.json()['err'])

        res = self.client.post('/api/consumer/order/create', self._order_payload(
            [{'Product_id': product.product_id, 'Quantity': 2, 'Option_id': pink.option_id}]),
            content_type='application/json')
        self.assertEqual(res.status_code, 201, res.content)
        order = Order.objects.get(order_id=res.json()['orderId'])
        item = OrderItem.objects.get(order=order)
        self.assertEqual((item.option_id, item.option_name), (pink.option_id, '粉色'))
        pink.refresh_from_db()
        product.refresh_from_db()
        self.assertEqual((pink.stock, product.stock), (1, 6))

        restore_order_stock(order)
        pink.refresh_from_db()
        product.refresh_from_db()
        self.assertEqual((pink.stock, product.stock), (3, 8))

    def test_order_views_and_erp_show_option(self):
        from api.models import VendorApiKey  # noqa: F401  # ERP 金鑰由 create_api_key 建立
        from api.erp_api import create_api_key

        product = Product.objects.get(product_id=self._create().json()['product_id'])
        blue = self._option(product, '藍色')
        blue.stock = 4
        blue.save()
        res = self.client.post('/api/consumer/order/create', self._order_payload(
            [{'Product_id': product.product_id, 'Quantity': 1, 'Option_id': blue.option_id}]),
            content_type='application/json')
        order_id = res.json()['orderId']
        Order.objects.filter(order_id=order_id).update(payment_status='paid')

        res = self.client.get('/api/consumer/order/view', {'Order_id': order_id})
        self.assertEqual(res.json()[0]['items'][0]['option_name'], '藍色')

        _api_key, raw_key = create_api_key(self.vendor, name='ERP')
        res = self.client.get(f'/api/erp/v1/orders/{order_id}', HTTP_AUTHORIZATION=f'Bearer {raw_key}')
        self.assertEqual(res.status_code, 200, res.content)
        erp_item = res.json()['order']['items'][0]
        self.assertEqual((erp_item['option_name'], erp_item['vendor_sku']), ('藍色', 'BTL-BLU'))
