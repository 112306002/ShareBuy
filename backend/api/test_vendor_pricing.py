"""
售價由平台決定（api/vendor_pricing.py）：
1. 廠商新增商品／組合只能填建議售價，商品待定價，商城看不到、廠商不能自己上架。
2. 廠商改商品不能動售價、優惠價、選項售價、買多優惠，只能改建議售價。
3. 平台定價（platform/product/setPrice 或平台端編輯存檔）後商品上架。
4. 活動精靈裡廠商新建的商品一樣待定價；平台要先定價，活動才能上線。
5. 平台定價／改價後通知廠商；上架工作台列出所有廠商的待定價商品與待設定折扣的活動。
"""
from datetime import date, timedelta

from django.test import TestCase

from api.models import (
    AdminAuditLogs, Admins, CampaignProduct, Campaigns, Notification, Product, ProductOption, User, Vendor,
)
from api.test_auth_helpers import AuthClient
from api.views.constants import VENDOR_CAMPAIGN_TERMS_VERSION
from api.vendor_pricing import PENDING_PRICE

TIERS = [{'min_quantity': 2, 'unit_price': 900}]


class VendorPricingBase(TestCase):
    def setUp(self):
        self.vendor = Vendor.objects.create(vendor_id='V00001', company_name='枕頭廠', contact_name='王',
                                            email='v@price.test', password='x', tax_id='12345678', status='approved')
        self.admin = Admins.objects.create(name='上架', email='c@price.test', password='x', role='catalog', status='active')
        self.buyer = User.objects.create(role='consumer', name='買家', email='b@price.test', password='x', phone='09')
        self.client = AuthClient(user=self.buyer, vendor=self.vendor, admin=self.admin)

    def _post(self, path, payload):
        return self.client.post(path, payload, content_type='application/json')

    def _platform(self, path, payload):
        return self._post(path, {**payload, 'Admin_id': self.admin.pk})

    def _vendor_product(self, **overrides):
        payload = {'vendor_id': 'V00001', 'product_name': '枕頭', 'suggested_price': 1200, 'stock': 10}
        payload.update(overrides)
        res = self._post('/api/vendor/product/create', payload)
        self.assertEqual(res.status_code, 201, res.content)
        return Product.objects.get(product_id=res.json()['product_id'])

    def _set_price(self, product, **payload):
        return self._platform('/api/platform/product/setPrice', {'product_id': product.product_id, **payload})


class VendorCreateTests(VendorPricingBase):
    def test_new_product_waits_for_platform_price(self):
        product = self._vendor_product(discounted_price=900, quantity_prices=TIERS)
        self.assertEqual(product.status, PENDING_PRICE)
        self.assertEqual((product.suggested_price, product.price), (1200, 1200))
        self.assertIsNone(product.discounted_price)
        self.assertEqual(product.quantity_prices, [])
        listed = self.client.get('/api/consumer/products').json()
        self.assertFalse(any(p['Product_id'] == product.product_id for p in listed))

    def test_suggested_price_required(self):
        res = self._post('/api/vendor/product/create', {'vendor_id': 'V00001', 'product_name': '枕頭', 'stock': 1})
        self.assertEqual(res.status_code, 400)

    def test_old_frontend_price_becomes_suggestion(self):
        payload = {'vendor_id': 'V00001', 'product_name': '枕頭', 'price': 800, 'stock': 1}
        res = self._post('/api/vendor/product/create', payload)
        product = Product.objects.get(product_id=res.json()['product_id'])
        self.assertEqual((product.status, product.suggested_price), (PENDING_PRICE, 800))

    def test_option_prices_ignored(self):
        product = self._vendor_product(option_label='尺寸', options=[
            {'value1': 'S', 'stock': 1}, {'value1': 'L', 'stock': 1, 'price': 1500},
        ])
        self.assertEqual(set(ProductOption.objects.filter(product=product).values_list('price', flat=True)), {None})

    def test_vendor_cannot_put_pending_product_on_sale(self):
        product = self._vendor_product()
        res = self._post('/api/vendor/product/updateStatus',
                         {'vendor_id': 'V00001', 'product_id': product.product_id, 'status': 'active'})
        self.assertEqual(res.status_code, 400)
        res = self._post('/api/vendor/product/update',
                         {'vendor_id': 'V00001', 'product_id': product.product_id, 'status': 'active'})
        self.assertEqual(res.status_code, 200)
        product.refresh_from_db()
        self.assertEqual(product.status, PENDING_PRICE)


class VendorUpdateTests(VendorPricingBase):
    def setUp(self):
        super().setUp()
        self.product = self._vendor_product(option_label='尺寸', options=[{'value1': 'S', 'stock': 1}, {'value1': 'L', 'stock': 1}])
        large = ProductOption.objects.get(product=self.product, value1='L')
        self.assertEqual(self._set_price(self.product, price=1000).status_code, 200)
        large.price = 1300
        large.save()

    def test_vendor_cannot_change_prices(self):
        options = [
            {'option_id': option.option_id, 'value1': option.value1, 'stock': 5, 'price': 1}
            for option in ProductOption.objects.filter(product=self.product)
        ]
        res = self._post('/api/vendor/product/update', {
            'vendor_id': 'V00001', 'product_id': self.product.product_id, 'price': 10, 'discounted_price': 5,
            'quantity_prices': TIERS, 'option_label': '尺寸', 'options': options, 'suggested_price': 1100,
        })
        self.assertEqual(res.status_code, 200, res.content)
        self.product.refresh_from_db()
        self.assertEqual((self.product.price, self.product.discounted_price), (1000, None))
        self.assertEqual(self.product.suggested_price, 1100)
        self.assertEqual(self.product.quantity_prices, [])
        prices = dict(ProductOption.objects.filter(product=self.product).values_list('value1', 'price'))
        self.assertEqual(prices, {'S': None, 'L': 1300})

    def test_vendor_can_still_delist_and_relist_priced_product(self):
        for target in ('inactive', 'active'):
            res = self._post('/api/vendor/product/updateStatus',
                             {'vendor_id': 'V00001', 'product_id': self.product.product_id, 'status': target})
            self.assertEqual(res.status_code, 200, res.content)


class PlatformPricingTests(VendorPricingBase):
    def test_set_price_puts_product_on_sale(self):
        product = self._vendor_product()
        res = self._set_price(product, price=1100, discounted_price=990, cost_price='600')
        self.assertEqual(res.status_code, 200, res.content)
        product.refresh_from_db()
        self.assertEqual((product.status, product.price, product.discounted_price), ('active', 1100, 990))
        self.assertEqual(float(product.cost_price), 600.0)
        log = AdminAuditLogs.objects.get(action_type='set_product_price')
        self.assertIn('定價', log.action_reason)
        self.assertIn('1200', log.action_reason)

    def test_set_price_validation(self):
        product = self._vendor_product()
        for payload in ({}, {'price': 0}, {'price': 'abc'}, {'price': 100, 'discounted_price': 100}):
            self.assertEqual(self._set_price(product, **payload).status_code, 400, payload)
        product.refresh_from_db()
        self.assertEqual(product.status, PENDING_PRICE)

    def test_vendor_cannot_call_set_price(self):
        product = self._vendor_product()
        res = AuthClient(vendor=self.vendor).post('/api/platform/product/setPrice', {
            'product_id': product.product_id, 'price': 1, 'vendor_id': 'V00001',
        }, content_type='application/json')
        self.assertIn(res.status_code, (401, 403))

    def test_platform_edit_of_pending_product_puts_it_on_sale(self):
        product = self._vendor_product()
        res = self._platform('/api/platform/product/update', {
            'vendor_id': 'V00001', 'product_id': product.product_id, 'price': 1050,
        })
        self.assertEqual(res.status_code, 200, res.content)
        product.refresh_from_db()
        self.assertEqual((product.status, product.price), ('active', 1050))

    def test_platform_created_product_is_on_sale(self):
        res = self._platform('/api/platform/product/create',
                             {'vendor_id': 'V00001', 'product_name': '棉被', 'price': 2000, 'stock': 3})
        self.assertEqual(res.status_code, 201, res.content)
        self.assertEqual(Product.objects.get(product_id=res.json()['product_id']).status, 'active')


class BundleTests(VendorPricingBase):
    def setUp(self):
        super().setUp()
        self.component = Product.objects.create(vendor_id='V00001', product_name='枕套', price=300, stock=10, status='active')

    def _bundle_payload(self, **overrides):
        payload = {'vendor_id': 'V00001', 'product_name': '枕套組', 'suggested_price': 500,
                   'items': [{'product_id': self.component.product_id, 'quantity': 2}]}
        payload.update(overrides)
        return payload

    def test_vendor_bundle_waits_for_price_and_update_keeps_price(self):
        res = self._post('/api/vendor/bundle/create', self._bundle_payload())
        self.assertEqual(res.status_code, 201, res.content)
        bundle = Product.objects.get(product_id=res.json()['bundle_id'])
        self.assertEqual((bundle.status, bundle.suggested_price), (PENDING_PRICE, 500))

        self.assertEqual(self._set_price(bundle, price=550).status_code, 200)
        res = self._post('/api/vendor/bundle/update', self._bundle_payload(bundle_id=bundle.product_id, suggested_price=480))
        self.assertEqual(res.status_code, 200, res.content)
        bundle.refresh_from_db()
        self.assertEqual((bundle.price, bundle.suggested_price, bundle.status), (550, 480, 'active'))


class CampaignWizardTests(VendorPricingBase):
    def _campaign(self, **overrides):
        start = date.today() - timedelta(days=1)
        payload = {
            'vendor_id': 'V00001', 'name': '活動', 'promo_days': 7, 'status': 'active',
            'start_date': str(start), 'end_date': str(start + timedelta(days=30)),
            'campaign_terms_version': VENDOR_CAMPAIGN_TERMS_VERSION,
        }
        payload.update(overrides)
        return payload

    def test_new_product_in_wizard_waits_for_price_and_blocks_going_live(self):
        res = self._post('/api/vendor/campaign/create', self._campaign(product={
            'product_name': '新枕頭', 'price': 1500, 'discounted_price': 1200, 'stock': 5,
        }))
        self.assertIn(res.status_code, (200, 201), res.content)
        campaign = Campaigns.objects.get(campaign_id=res.json()['campaign_id'])
        product = CampaignProduct.objects.get(campaign=campaign).product
        self.assertEqual((product.status, product.suggested_price, product.discounted_price), (PENDING_PRICE, 1500, None))

        publish = self._campaign(campaign_id=str(campaign.campaign_id), product_id=product.product_id,
                                 discount_type='percentage', discount_value='10')
        res = self._platform('/api/platform/campaign/update', publish)
        self.assertEqual(res.status_code, 400, res.content)
        self.assertIn('還沒定價', res.json()['err'])

        self.assertEqual(self._set_price(product, price=1400).status_code, 200)
        res = self._platform('/api/platform/campaign/update', publish)
        self.assertEqual(res.status_code, 200, res.content)
        campaign.refresh_from_db()
        self.assertEqual(campaign.status, 'active')

    def test_binding_pending_product_does_not_put_it_on_sale(self):
        product = self._vendor_product()
        res = self._post('/api/vendor/campaign/create', self._campaign(product_id=product.product_id))
        self.assertIn(res.status_code, (200, 201), res.content)
        product.refresh_from_db()
        self.assertEqual(product.status, PENDING_PRICE)


class VendorNotificationTests(VendorPricingBase):
    def _notes(self):
        return list(Notification.objects.filter(vendor=self.vendor, category='product').order_by('notification_id'))

    def test_first_price_and_reprice_notify_vendor(self):
        product = self._vendor_product()
        self._set_price(product, price=1100)
        self._set_price(product, price=1100)  # 沒變不通知
        self._set_price(product, price=1000, discounted_price=900)
        notes = self._notes()
        self.assertEqual([n.title for n in notes], ['商品已定價上架', '商品售價已調整'])
        self.assertIn('NT$ 1100', notes[0].body)
        self.assertIn('優惠價 NT$ 900', notes[1].body)
        self.assertEqual((notes[0].reference_type, notes[0].reference_id), ('vendor_product', str(product.product_id)))

        listed = self.client.get('/api/notifications/list', {'vendor_id': 'V00001'}).json()
        self.assertEqual(len(listed['product_notifications']), 2)
        self.assertEqual(listed['unread_count'], 2)

    def test_platform_edit_of_pending_product_notifies(self):
        product = self._vendor_product()
        self._platform('/api/platform/product/update', {'vendor_id': 'V00001', 'product_id': product.product_id, 'price': 1050})
        self._platform('/api/platform/product/update', {'vendor_id': 'V00001', 'product_id': product.product_id, 'stock': 3})
        self.assertEqual([n.title for n in self._notes()], ['商品已定價上架'])


class CatalogDashboardTests(VendorPricingBase):
    def test_lists_pending_products_across_vendors(self):
        other = Vendor.objects.create(vendor_id='V00002', company_name='棉被廠', contact_name='李',
                                      email='o@price.test', password='x', tax_id='87654321', status='approved')
        mine = self._vendor_product()
        theirs = Product.objects.create(vendor_id=other.vendor_id, product_name='棉被', price=2000, suggested_price=2000,
                                        stock=1, status=PENDING_PRICE)
        Product.objects.create(vendor_id='V00001', product_name='已上架', price=500, stock=1, status='active')
        campaign = Campaigns.objects.create(vendor=self.vendor, name='待折扣活動', budget=0, reward_type='commission',
                                            status='pending_discount', start_date='2026-12-01T00:00:00Z',
                                            end_date='2026-12-31T00:00:00Z')
        CampaignProduct.objects.create(campaign=campaign, product=mine)

        res = self.client.get('/api/platform/catalog/dashboard')
        self.assertEqual(res.status_code, 200, res.content)
        data = res.json()
        self.assertEqual(data['counts'], {'pending_price': 2, 'pending_discount': 1})
        self.assertEqual({row['product_id'] for row in data['pending_price']}, {mine.product_id, theirs.product_id})
        self.assertEqual({row['vendor_name'] for row in data['pending_price']}, {'枕頭廠', '棉被廠'})
        self.assertTrue(data['pending_discount'][0]['product_pending_price'])

    def test_finance_cannot_open(self):
        finance = Admins.objects.create(name='財務', email='f@price.test', password='x', role='finance', status='active')
        res = AuthClient(admin=finance).get('/api/platform/catalog/dashboard')
        self.assertEqual(res.status_code, 403)
