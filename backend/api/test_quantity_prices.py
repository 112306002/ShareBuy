"""
買多優惠：買 N 件起每件 X 元，同一筆訂單同商品不同選項的件數合計；優惠碼再折在這個單價上。
只開放給選項同價的商品，改售價讓級距不成立時要擋下。
"""
from datetime import timedelta
from decimal import Decimal

from django.test import TestCase
from django.utils import timezone

from api.models import (
    Admins, KOC, Application, CampaignProduct, Campaigns, Cart, CouponNew, KOCMissionNew, Order, OrderItem, Product,
    ProductOption, User, Vendor,
)
from api.test_auth_helpers import AuthClient

TIERS = [{'min_quantity': 2, 'unit_price': 900}, {'min_quantity': 3, 'unit_price': 800}]


class QuantityPricesTest(TestCase):
    def setUp(self):
        self.vendor = Vendor.objects.create(vendor_id='V00001', company_name='枕頭廠', contact_name='王',
                                            email='v@c.test', password='x', tax_id='12345678', status='approved')
        self.buyer = User.objects.create(role='consumer', name='買家', email='b@c.test', password='x', phone='0911')
        # 售價與買多優惠只有平台能設定，所以商品由平台上架人員建立、改價
        self.catalog_admin = Admins.objects.create(name='上架員', email='lister@c.test', password='x', role='catalog', status='active')
        self.client = AuthClient(user=self.buyer, vendor=self.vendor, admin=self.catalog_admin)

    def _post(self, path, payload):
        return self.client.post(path, payload, content_type='application/json')

    def _create(self, **overrides):
        payload = {'vendor_id': 'V00001', 'product_name': '枕頭', 'price': 1000, 'stock': 20,
                   'image_urls': ['https://cdn.test/1.png'], 'quantity_prices': TIERS}
        payload.update(overrides)
        return self._platform_product('create', payload)

    def _platform_product(self, action, payload):
        return self._post(f'/api/platform/product/{action}', {**payload, 'Admin_id': self.catalog_admin.pk})

    def _product(self, **overrides):
        res = self._create(**overrides)
        self.assertEqual(res.status_code, 201, res.content)
        return Product.objects.get(product_id=res.json()['product_id'])

    def _with_colors(self):
        return self._product(option_label='顏色', options=[{'value1': '藍', 'stock': 10}, {'value1': '白', 'stock': 10}])

    def _order(self, items, code=None):
        res = self._post('/api/consumer/order/create', {
            'User_id': self.buyer.user_id, 'Promotion_code': code, 'shipping_method': 'home', 'items': items,
            'recipient': '測試收件人', 'recipient_phone': '0912345678', 'recipient_address': '測試地址123號',
            'recipient_city': '台北市', 'recipient_district': '大安區', 'recipient_postal_code': '106',
        })
        self.assertEqual(res.status_code, 201, res.content)
        order = Order.objects.get(order_id=res.json()['orderId'])
        return order, list(OrderItem.objects.filter(order=order))

    def _unit_price(self, product, quantity):
        _, items = self._order([{'Product_id': product.product_id, 'Quantity': quantity}])
        return items[0].unit_price, items[0].subtotal

    def test_price_follows_tiers_and_top_tier_applies_above(self):
        product = self._product()
        self.assertEqual(self._unit_price(product, 1), (1000, 1000))
        self.assertEqual(self._unit_price(product, 2), (900, 1800))
        self.assertEqual(self._unit_price(product, 3), (800, 2400))
        self.assertEqual(self._unit_price(product, 5), (800, 4000))

    def test_different_options_count_together(self):
        product = self._with_colors()
        blue = ProductOption.objects.get(product=product, name='藍')
        white = ProductOption.objects.get(product=product, name='白')
        _, items = self._order([
            {'Product_id': product.product_id, 'Quantity': 1, 'Option_id': blue.option_id},
            {'Product_id': product.product_id, 'Quantity': 1, 'Option_id': white.option_id},
        ])
        self.assertEqual([item.unit_price for item in items], [900, 900])

    def test_other_products_do_not_count(self):
        product = self._product()
        other = self._product(product_name='別的', quantity_prices=[])
        _, items = self._order([
            {'Product_id': product.product_id, 'Quantity': 1}, {'Product_id': other.product_id, 'Quantity': 1},
        ])
        self.assertEqual([item.unit_price for item in items], [1000, 1000])

    def test_coupon_applies_on_top_of_tier_price(self):
        product = self._product()
        now = timezone.now()
        campaign = Campaigns.objects.create(vendor=self.vendor, name='活動', budget=1000, reward_type='cash',
                                            start_date=now - timedelta(days=1), end_date=now + timedelta(days=5))
        CampaignProduct.objects.create(campaign=campaign, product=product, discount_type='percentage', discount_value=10)
        koc_user = User.objects.create(role='koc', name='KOC', email='k@c.test', password='x', phone='0900')
        koc = KOC.objects.create(user=koc_user, approval_status='approved')
        application = Application.objects.create(koc=koc, campaign=campaign, status='approved')
        mission = KOCMissionNew.objects.create(application=application, koc=koc, stage='publishing')
        CouponNew.objects.create(kocmission=mission, promotion_code='KOC1', status='active')

        order, items = self._order([{'Product_id': product.product_id, 'Quantity': 2}], code='KOC1')
        self.assertEqual(items[0].unit_price, 900)
        self.assertEqual(items[0].subtotal, Decimal('1620'))
        self.assertEqual(order.total_amount, Decimal('1620') + order.shipping_fee)

    def test_invalid_tiers_rejected(self):
        for tiers in (
            [{'min_quantity': 1, 'unit_price': 900}],
            [{'min_quantity': 2, 'unit_price': 0}],
            [{'min_quantity': 2, 'unit_price': 'x'}],
            [{'min_quantity': 2, 'unit_price': 900}, {'min_quantity': 2, 'unit_price': 800}],
            [{'min_quantity': 2, 'unit_price': 800}, {'min_quantity': 3, 'unit_price': 900}],
            [{'min_quantity': 2, 'unit_price': 1000}],
        ):
            res = self._create(quantity_prices=tiers)
            self.assertEqual(res.status_code, 400, tiers)
        self.assertFalse(Product.objects.exists())

    def test_tier_must_be_below_discounted_price(self):
        res = self._create(discounted_price=850)
        self.assertEqual(res.status_code, 400, res.content)

    def test_varied_option_prices_rejected(self):
        res = self._create(option_label='尺寸', options=[{'value1': 'S', 'stock': 5}, {'value1': 'L', 'stock': 5, 'price': 1200}])
        self.assertEqual(res.status_code, 400, res.content)
        self.assertFalse(Product.objects.exists())

    def test_update_saves_and_clears_tiers_and_keeps_them_when_absent(self):
        product = self._product()
        base = {'vendor_id': 'V00001', 'product_id': product.product_id}

        res = self._post('/api/vendor/product/update', {**base, 'status': 'inactive'})
        self.assertEqual(res.status_code, 200, res.content)
        product.refresh_from_db()
        self.assertEqual(product.quantity_prices, TIERS)

        res = self._platform_product('update', {**base, 'quantity_prices': []})
        self.assertEqual(res.status_code, 200, res.content)
        product.refresh_from_db()
        self.assertEqual(product.quantity_prices, [])

    def test_lowering_price_below_tier_rejected(self):
        product = self._product()
        res = self._platform_product('update', {'vendor_id': 'V00001', 'product_id': product.product_id, 'price': 850})
        self.assertEqual(res.status_code, 400, res.content)
        product.refresh_from_db()
        self.assertEqual(product.price, 1000)

    def test_apis_return_tiers(self):
        product = self._product()
        now = timezone.now()
        campaign = Campaigns.objects.create(vendor=self.vendor, name='活動', budget=1000, reward_type='cash',
                                            start_date=now - timedelta(days=1), end_date=now + timedelta(days=5))
        CampaignProduct.objects.create(campaign=campaign, product=product)

        res = self.client.get('/api/consumer/product/detail', {'Product_id': product.product_id})
        self.assertEqual(res.json()['quantity_prices'], TIERS)

        res = self.client.get('/api/vendor/product/getlist', {'vendor_id': 'V00001'})
        self.assertEqual(res.json()['products'][0]['quantity_prices'], TIERS)

        # 購物車存原本的單價，買多優惠由前端依勾選件數換算
        cart = Cart.objects.create(user=self.buyer, status='active')
        res = self._post('/api/consumer/cart/item/add', {'Cart_id': cart.cart_id, 'Product_id': product.product_id, 'Quantity': 2})
        self.assertEqual(res.status_code, 201, res.content)
        self.assertEqual(float(res.json()['Unit_price']), 1000.0)

        res = self.client.get('/api/consumer/cart/view', {'User_id': self.buyer.user_id})
        self.assertEqual(res.json()['items'][0]['quantity_prices'], TIERS)

    def test_price_range_shows_lowest_tier_price(self):
        product = self._product()
        plain = self._product(product_name='沒有優惠', quantity_prices=[])
        now = timezone.now()
        campaign = Campaigns.objects.create(vendor=self.vendor, name='活動', budget=1000, reward_type='cash',
                                            start_date=now - timedelta(days=1), end_date=now + timedelta(days=5))
        CampaignProduct.objects.create(campaign=campaign, product=product)
        CampaignProduct.objects.create(campaign=campaign, product=plain)

        listed = {p['Product_id']: p for p in self.client.get('/api/consumer/products').json()}
        self.assertEqual((listed[product.product_id]['price_min'], listed[product.product_id]['price_max']), (800, 1000))
        self.assertEqual((listed[plain.product_id]['price_min'], listed[plain.product_id]['price_max']), (1000, 1000))
        detail = self.client.get('/api/consumer/product/detail', {'Product_id': product.product_id}).json()
        self.assertEqual((detail['price_min'], detail['price_max']), (800, 1000))

