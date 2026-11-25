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
    Admins, Campaigns, CampaignProduct, Cart, CartItem, Order, OrderItem, Product, ProductBundleItem,
    ProductOption, User, Vendor,
)
from api.test_auth_helpers import AuthClient
from api.views.constants import restore_order_stock


class ProductOptionsBase(TestCase):
    def setUp(self):
        self.vendor = Vendor.objects.create(
            vendor_id='V00001', company_name='水壺廠', contact_name='王', email='v@opt.test',
            password='x', tax_id='12345678', status='approved',
        )
        self.buyer = User.objects.create(role='consumer', name='買家', email='b@opt.test', password='x', phone='0911')
        # 售價（含選項售價）只有平台能設定，所以商品由平台上架人員建立
        self.catalog_admin = Admins.objects.create(name='上架員', email='lister@opt.test', password='x', role='catalog', status='active')
        self.client = AuthClient(user=self.buyer, vendor=self.vendor, admin=self.catalog_admin)

    def _create(self, **overrides):
        payload = {
            'vendor_id': 'V00001', 'product_name': '保溫水壺', 'price': 590, 'stock': 0,
            'image_urls': ['https://cdn.test/1.png', 'https://cdn.test/2.png'],
            'option_label': '顏色',
            'options': [{'name': '粉色', 'stock': 3}, {'name': '藍色', 'stock': 0, 'vendor_sku': 'BTL-BLU'},
                        {'name': '黑色', 'stock': 5}],
        }
        payload.update(overrides)
        return self._platform_product('create', payload)

    def _platform_product(self, action, payload):
        return self.client.post(f'/api/platform/product/{action}', {**payload, 'Admin_id': self.catalog_admin.pk},
                                content_type='application/json')

    def _option(self, product, name):
        return ProductOption.objects.get(product=product, name=name)

    def _put_on_sale(self, product):
        now = timezone.now()
        campaign = Campaigns.objects.create(vendor=self.vendor, name='活動', budget=1000, reward_type='cash',
                                            start_date=now - timedelta(days=1), end_date=now + timedelta(days=5))
        CampaignProduct.objects.create(campaign=campaign, product=product)


    def _order_payload(self, items):
        return {
            'User_id': self.buyer.user_id, 'items': items, 'shipping_method': 'home',
            'recipient': '測試收件人', 'recipient_phone': '0912345678', 'recipient_address': '測試地址123號',
            'recipient_city': '台北市', 'recipient_district': '大安區', 'recipient_postal_code': '106',
        }


class ProductOptionsTest(ProductOptionsBase):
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

    def test_cart_auto_option_picks_first_in_stock(self):
        """商品列表、我的最愛的「加入購物車」不開商品頁，Auto_option 自動挑第一個有貨的選項"""
        # 選項順序：粉色 3 件、藍色 0 件、黑色 5 件
        product = Product.objects.get(product_id=self._create().json()['product_id'])
        self._put_on_sale(product)
        cart = Cart.objects.create(user=self.buyer, status='active')
        add = lambda **extra: self.client.post('/api/consumer/cart/item/add', {  # noqa: E731
            'Cart_id': cart.cart_id, 'Product_id': product.product_id, 'Auto_option': True, **extra,
        }, content_type='application/json')

        res = add(Quantity=1)
        self.assertEqual(res.status_code, 201, res.content)
        self.assertEqual(res.json()['option_name'], '粉色')
        # 粉色庫存不夠 4 件：跳過，加入夠的黑色
        self.assertEqual(add(Quantity=4).json()['option_name'], '黑色')
        # 有指定選項就照指定的
        self.assertEqual(add(Quantity=1, Option_id=self._option(product, '黑色').option_id).json()['option_name'], '黑色')

        # 全部賣完：擋下
        ProductOption.objects.filter(product=product).update(stock=0)
        res = add(Quantity=1)
        self.assertEqual(res.status_code, 400)
        self.assertIn('已售完', res.json()['err'])

        # 沒有選項的商品帶 Auto_option 照常加入
        plain = Product.objects.create(vendor_id='V00001', product_name='杯墊', price=100, stock=5, status='active')
        self._put_on_sale(plain)
        res = self.client.post('/api/consumer/cart/item/add', {
            'Cart_id': cart.cart_id, 'Product_id': plain.product_id, 'Quantity': 1, 'Auto_option': True,
        }, content_type='application/json')
        self.assertEqual(res.status_code, 201, res.content)
        self.assertIsNone(res.json()['Option_id'])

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


class TwoLevelProductOptionsTest(ProductOptionsBase):
    """
    兩層選項（顏色 × 尺寸）：每一列是一種組合，各自記庫存與料號；名稱是「粉色 / M」，
    購物車、下單、訂單都用這個組合，跟一層選項走同一套流程。
    """

    def _create_two_level(self, **overrides):
        return self._create(
            option_label='顏色', option_label2='尺寸',
            options=[
                {'value1': '粉色', 'value2': 'S', 'stock': 2},
                {'value1': '粉色', 'value2': 'M', 'stock': 0, 'vendor_sku': 'TS-PK-M'},
                {'value1': '藍色', 'value2': 'S', 'stock': 4},
                {'value1': '藍色', 'value2': 'M', 'stock': 1},
            ],
            **overrides,
        )

    def test_create_two_level_combinations(self):
        res = self._create_two_level()
        self.assertEqual(res.status_code, 201, res.content)
        product = Product.objects.get(product_id=res.json()['product_id'])
        self.assertEqual((product.option_label, product.option_label2, product.stock), ('顏色', '尺寸', 7))
        pink_m = self._option(product, '粉色 / M')
        self.assertEqual((pink_m.value1, pink_m.value2, pink_m.vendor_sku), ('粉色', 'M', 'TS-PK-M'))

        detail = self.client.get('/api/vendor/product/getlist', {'vendor_id': 'V00001'}).json()
        listed = next(p for p in detail['products'] if p['product_id'] == product.product_id)
        self.assertEqual(listed['option_label2'], '尺寸')
        self.assertEqual({(o['value1'], o['value2']) for o in listed['options']},
                         {('粉色', 'S'), ('粉色', 'M'), ('藍色', 'S'), ('藍色', 'M')})

    def test_two_level_validation(self):
        # 第二層沒填值、組合重複、兩層名稱一樣都擋下
        bad_rows = [
            [{'value1': '粉色', 'stock': 1}],
            [{'value1': '粉色', 'value2': 'S', 'stock': 1}, {'value1': '粉色', 'value2': 'S', 'stock': 2}],
        ]
        for rows in bad_rows:
            self.assertEqual(self._create(option_label2='尺寸', options=rows).status_code, 400, rows)
        self.assertEqual(self._create(option_label2='顏色', options=[{'value1': 'A', 'value2': 'B', 'stock': 1}]).status_code, 400)
        long_value = '超' * 20
        res = self._create(option_label2='尺寸', options=[{'value1': long_value, 'value2': long_value, 'stock': 1}])
        self.assertEqual(res.status_code, 400)

    def test_switch_back_to_one_level_clears_second_label(self):
        product_id = self._create_two_level().json()['product_id']
        res = self.client.post('/api/vendor/product/update', {
            'vendor_id': 'V00001', 'product_id': product_id, 'option_label': '顏色', 'option_label2': '',
            'options': [{'value1': '粉色', 'stock': 3}, {'value1': '藍色', 'stock': 1}],
        }, content_type='application/json')
        self.assertIn(res.status_code, (200, 201), res.content)
        product = Product.objects.get(product_id=product_id)
        self.assertIsNone(product.option_label2)
        self.assertEqual(sorted(o.name for o in ProductOption.objects.filter(product=product, is_active=True)),
                         ['粉色', '藍色'])

    def test_order_uses_combination_stock_and_name(self):
        product = Product.objects.get(product_id=self._create_two_level().json()['product_id'])
        pink_m, blue_s = self._option(product, '粉色 / M'), self._option(product, '藍色 / S')

        res = self.client.post('/api/consumer/order/create', self._order_payload(
            [{'Product_id': product.product_id, 'Quantity': 1, 'Option_id': pink_m.option_id}]),
            content_type='application/json')
        self.assertEqual(res.status_code, 400)  # 粉色 M 沒庫存
        res = self.client.post('/api/consumer/order/create', self._order_payload(
            [{'Product_id': product.product_id, 'Quantity': 2, 'Option_id': blue_s.option_id}]),
            content_type='application/json')
        self.assertEqual(res.status_code, 201, res.content)
        item = OrderItem.objects.get(order_id=res.json()['orderId'])
        self.assertEqual(item.option_name, '藍色 / S')
        blue_s.refresh_from_db()
        self.assertEqual(blue_s.stock, 2)


class OptionImageTest(ProductOptionsBase):
    """
    選項照片：選到選項時商品頁跳到對應照片。照片跟著第一層選項走，只能選商品自己的照片，
    照片被刪掉後對應的選項照片會清掉。
    """
    PINK_IMG, BLUE_IMG = 'https://cdn.test/1.png', 'https://cdn.test/2.png'

    def _detail_options(self, product_id):
        # 商品頁只顯示上架中、有進行中活動的商品
        Product.objects.filter(product_id=product_id).update(status='active')
        product = Product.objects.get(product_id=product_id)
        if not CampaignProduct.objects.filter(product=product).exists():
            self._put_on_sale(product)
        res = self.client.get('/api/consumer/product/detail', {'Product_id': product_id})
        self.assertEqual(res.status_code, 200, res.content)
        return {o['name']: o['image_url'] for o in res.json()['options']}

    def test_options_store_and_show_their_image(self):
        res = self._create(options=[
            {'name': '粉色', 'stock': 3, 'image_url': self.PINK_IMG},
            {'name': '藍色', 'stock': 1, 'image_url': self.BLUE_IMG},
            {'name': '黑色', 'stock': 5},
        ])
        self.assertEqual(res.status_code, 201, res.content)
        product_id = res.json()['product_id']
        self.assertEqual(self._detail_options(product_id),
                         {'粉色': self.PINK_IMG, '藍色': self.BLUE_IMG, '黑色': None})

        listed = self.client.get('/api/vendor/product/getlist', {'vendor_id': 'V00001'}).json()['products'][0]
        self.assertEqual(listed['options'][0]['image_url'], self.PINK_IMG)

    def test_image_not_belonging_to_product_is_ignored(self):
        res = self._create(options=[{'name': '粉色', 'stock': 3, 'image_url': 'https://evil.test/x.png'}])
        self.assertEqual(res.status_code, 201, res.content)
        self.assertIsNone(self._option(Product.objects.get(product_id=res.json()['product_id']), '粉色').image_url)

    def test_removing_photo_clears_option_image(self):
        product_id = self._create(options=[
            {'name': '粉色', 'stock': 3, 'image_url': self.PINK_IMG},
            {'name': '藍色', 'stock': 1, 'image_url': self.BLUE_IMG},
        ]).json()['product_id']
        product = Product.objects.get(product_id=product_id)
        pink, blue = self._option(product, '粉色'), self._option(product, '藍色')

        # 只改照片、沒送選項：藍色那張被刪掉，輸出時就不帶
        res = self._platform_product('update', {
            'vendor_id': 'V00001', 'product_id': product_id, 'image_urls': [self.PINK_IMG],
        })
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(self._detail_options(product_id), {'粉色': self.PINK_IMG, '藍色': None})

        # 下次連選項一起存，資料庫裡也清掉
        res = self._platform_product('update', {
            'vendor_id': 'V00001', 'product_id': product_id, 'image_urls': [self.PINK_IMG], 'option_label': '顏色',
            'options': [{'option_id': pink.option_id, 'name': '粉色', 'stock': 3, 'image_url': self.PINK_IMG},
                        {'option_id': blue.option_id, 'name': '藍色', 'stock': 1, 'image_url': self.BLUE_IMG}],
        })
        self.assertEqual(res.status_code, 200, res.content)
        blue.refresh_from_db()
        self.assertIsNone(blue.image_url)

    def test_two_level_combinations_share_first_level_image(self):
        res = self._create(option_label2='尺寸', options=[
            {'value1': '粉色', 'value2': 'S', 'stock': 2, 'image_url': self.PINK_IMG},
            {'value1': '粉色', 'value2': 'M', 'stock': 1, 'image_url': self.PINK_IMG},
            {'value1': '藍色', 'value2': 'S', 'stock': 4},
        ])
        self.assertEqual(res.status_code, 201, res.content)
        self.assertEqual(self._detail_options(res.json()['product_id']),
                         {'粉色 / S': self.PINK_IMG, '粉色 / M': self.PINK_IMG, '藍色 / S': None})

        # 同一個顏色的組合用不同照片：擋下
        res = self._create(option_label2='尺寸', options=[
            {'value1': '粉色', 'value2': 'S', 'stock': 2, 'image_url': self.PINK_IMG},
            {'value1': '粉色', 'value2': 'M', 'stock': 1, 'image_url': self.BLUE_IMG},
        ])
        self.assertEqual(res.status_code, 400)
        self.assertIn('同一張照片', res.json()['err'])

    def test_cart_shows_option_image(self):
        product = Product.objects.get(product_id=self._create(options=[
            {'name': '粉色', 'stock': 3},
            {'name': '藍色', 'stock': 3, 'image_url': self.BLUE_IMG},
        ]).json()['product_id'])
        self._put_on_sale(product)
        cart = Cart.objects.create(user=self.buyer, status='active')
        for name in ('粉色', '藍色'):
            CartItem.objects.create(cart=cart, product=product, option=self._option(product, name),
                                    quantity=1, unit_price=590, subtotal=590)

        res = self.client.get('/api/consumer/cart/view', {'User_id': self.buyer.user_id})
        images = {i['option_name']: i['image_url'] for i in res.json()['items']}
        # 藍色有指定照片用它；粉色沒指定用封面
        self.assertEqual(images, {'粉色': self.PINK_IMG, '藍色': self.BLUE_IMG})

    def test_order_view_shows_option_image(self):
        product = Product.objects.get(product_id=self._create(options=[
            {'name': '粉色', 'stock': 3},
            {'name': '藍色', 'stock': 3, 'image_url': self.BLUE_IMG},
        ]).json()['product_id'])
        res = self.client.post('/api/consumer/order/create', self._order_payload([
            {'Product_id': product.product_id, 'Quantity': 1, 'Option_id': self._option(product, '粉色').option_id},
            {'Product_id': product.product_id, 'Quantity': 1, 'Option_id': self._option(product, '藍色').option_id},
        ]), content_type='application/json')
        self.assertEqual(res.status_code, 201, res.content)
        order_id = res.json()['orderId']

        # 訂單列表、訂單詳情、訂單聊天室都讀這支
        res = self.client.get('/api/consumer/order/view', {'Order_id': order_id})
        items = res.json()[0]['items']
        images = {i['option_name']: i['image_url'] for i in items}
        self.assertEqual(images, {'粉色': self.PINK_IMG, '藍色': self.BLUE_IMG})
        # 付款完成後前端用商品＋選項比對，從購物車拿掉已購品項
        self.assertEqual({i['option_name']: i['Option_id'] for i in items},
                         {'粉色': self._option(product, '粉色').option_id, '藍色': self._option(product, '藍色').option_id})


class OptionPriceTest(ProductOptionsBase):
    """
    選項售價（選填）：有填用選項的售價，沒填用商品售價；購物車、下單都照實際售價算，
    優惠碼（折固定金額）維持原本規則套在實際售價上；列表回傳價格範圍。
    """

    def _create_priced(self):
        res = self._create(
            price=590, option_label='尺寸',
            options=[{'value1': 'S', 'stock': 5}, {'value1': 'L', 'stock': 5, 'price': 690}],
        )
        self.assertEqual(res.status_code, 201, res.content)
        return Product.objects.get(product_id=res.json()['product_id'])

    def test_order_uses_option_price(self):
        product = self._create_priced()
        small, large = self._option(product, 'S'), self._option(product, 'L')
        self.assertEqual((small.price, large.price), (None, 690))

        res = self.client.post('/api/consumer/order/create', self._order_payload([
            {'Product_id': product.product_id, 'Quantity': 1, 'Option_id': small.option_id},
            {'Product_id': product.product_id, 'Quantity': 2, 'Option_id': large.option_id},
        ]), content_type='application/json')
        self.assertEqual(res.status_code, 201, res.content)
        items = {i.option_name: i for i in OrderItem.objects.filter(order_id=res.json()['orderId'])}
        self.assertEqual((items['S'].unit_price, items['L'].unit_price), (590, 690))
        self.assertEqual(items['L'].subtotal, 1380)

    def test_cart_uses_option_price(self):
        product = self._create_priced()
        self._put_on_sale(product)
        cart = Cart.objects.create(user=self.buyer, status='active')
        res = self.client.post('/api/consumer/cart/item/add', {
            'Cart_id': cart.cart_id, 'Product_id': product.product_id, 'Quantity': 1,
            'Option_id': self._option(product, 'L').option_id,
        }, content_type='application/json')
        self.assertEqual(res.status_code, 201, res.content)
        self.assertEqual(float(res.json()['Unit_price']), 690.0)

    def test_price_range_and_validation(self):
        product = self._create_priced()
        self._put_on_sale(product)
        listed = next(p for p in self.client.get('/api/consumer/products').json()
                      if p['Product_id'] == product.product_id)
        self.assertEqual((listed['price_min'], listed['price_max']), (590, 690))
        detail = self.client.get('/api/consumer/product/detail', {'Product_id': product.product_id}).json()
        self.assertEqual({o['name']: o['price'] for o in detail['options']}, {'S': 590, 'L': 690})

        for bad in ('0', '-10', 'abc'):
            res = self._create(option_label='尺寸', options=[{'value1': 'S', 'stock': 1, 'price': bad}])
            self.assertEqual(res.status_code, 400, bad)


class VariedPriceCampaignDiscountTest(ProductOptionsBase):
    """選項售價不同的商品，活動折扣只能用百分比；同價選項維持可以用固定金額。"""

    def _product(self, large_price=690):
        res = self._create(option_label='入數', options=[
            {'value1': '一入', 'stock': 5}, {'value1': '三入', 'stock': 5, 'price': large_price},
        ])
        self.assertEqual(res.status_code, 201, res.content)
        return Product.objects.get(product_id=res.json()['product_id'])

    def _campaign_payload(self, product, **overrides):
        start = timezone.localdate() + timedelta(days=1)
        payload = {
            'vendor_id': 'V00001', 'name': '活動', 'budget': '1000', 'promo_days': 7,
            'discount_type': 'fixed', 'discount_value': '100', 'status': 'active',
            'start_date': str(start), 'end_date': str(start + timedelta(days=30)),
            'product_id': product.product_id,
        }
        payload.update(overrides)
        return payload

    def _post(self, path, payload):
        return self.client.post(path, payload, content_type='application/json')

    def _platform_post(self, path, payload):
        # 優惠碼折扣只有平台能設定
        admin = Admins.objects.create(name='上架', email='catalog@opt.test', password='x', role='catalog', status='active')
        client = AuthClient(admin=admin)
        return client.post(path, {**payload, 'Admin_id': admin.pk}, content_type='application/json')

    def _bind(self, product, status='active', discount_type='fixed', discount_value=100):
        now = timezone.now()
        campaign = Campaigns.objects.create(vendor=self.vendor, name='綁定活動', budget=1000, reward_type='cash',
                                            status=status, start_date=now - timedelta(days=1),
                                            end_date=now + timedelta(days=5))
        CampaignProduct.objects.create(campaign=campaign, product=product, discount_type=discount_type,
                                       discount_value=discount_value)
        return campaign

    def _update_options(self, product, large_price):
        return self._platform_product('update', {
            'vendor_id': 'V00001', 'product_id': product.product_id, 'option_label': '入數',
            'options': [
                {'option_id': self._option(product, '一入').option_id, 'value1': '一入', 'stock': 5},
                {'option_id': self._option(product, '三入').option_id, 'value1': '三入', 'stock': 5,
                 'price': large_price},
            ],
        })

    def test_create_rejects_fixed_when_prices_differ(self):
        product = self._product()
        res = self._platform_post('/api/platform/campaign/create', self._campaign_payload(product))
        self.assertEqual(res.status_code, 400, res.content)
        self.assertFalse(CampaignProduct.objects.filter(product=product).exists())

        Admins.objects.all().delete()
        res = self._platform_post('/api/platform/campaign/create', self._campaign_payload(
            product, discount_type='percentage', discount_value='15'))
        self.assertIn(res.status_code, (200, 201), res.content)

    def test_create_allows_fixed_when_prices_same(self):
        product = self._product(large_price=590)
        res = self._platform_post('/api/platform/campaign/create', self._campaign_payload(product))
        self.assertIn(res.status_code, (200, 201), res.content)

    def test_publishing_draft_rejects_fixed(self):
        product = self._product()
        campaign = self._bind(product, status='draft')
        res = self._platform_post('/api/platform/campaign/update', self._campaign_payload(product, campaign_id=str(campaign.campaign_id)))
        self.assertEqual(res.status_code, 400, res.content)
        campaign.refresh_from_db()
        self.assertEqual(campaign.status, 'draft')

    def test_published_legacy_fixed_can_still_be_renamed_but_not_changed(self):
        product = self._product()
        campaign = self._bind(product)
        payload = self._campaign_payload(product, campaign_id=str(campaign.campaign_id), name='新名稱')
        res = self._platform_post('/api/platform/campaign/update', payload)
        self.assertEqual(res.status_code, 200, res.content)
        campaign.refresh_from_db()
        self.assertEqual(campaign.name, '新名稱')

        Admins.objects.all().delete()
        payload['discount_value'] = '50'
        res = self._platform_post('/api/platform/campaign/update', payload)
        self.assertEqual(res.status_code, 400, res.content)

    def test_product_update_rejects_new_price_gap_during_fixed_campaign(self):
        product = self._product(large_price=590)
        self._bind(product)
        res = self._update_options(product, 690)
        self.assertEqual(res.status_code, 400, res.content)
        self.assertEqual(self._option(product, '三入').price, 590)

    def test_product_update_allows_price_gap_with_percentage_or_draft(self):
        for kwargs in ({'discount_type': 'percentage', 'discount_value': 15}, {'status': 'draft'}):
            product = self._product(large_price=590)
            self._bind(product, **kwargs)
            res = self._update_options(product, 690)
            self.assertEqual(res.status_code, 200, res.content)
            self.assertEqual(self._option(product, '三入').price, 690)

    def test_legacy_varied_product_can_still_update(self):
        product = self._product()
        self._bind(product)
        res = self._update_options(product, 790)
        self.assertEqual(res.status_code, 200, res.content)
