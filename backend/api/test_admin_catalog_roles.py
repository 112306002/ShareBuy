"""
平台端代操廠商商品／活動（上架）API 只有 super_admin / catalog（上架人員）能用；
KOC 接案申請的審核只有 super_admin / reviewer（審核員）能用。其他角色呼叫要被 403 擋下來。
上架人員上架商品時可以一併設定收貨成本價。
"""
from django.test import TestCase, RequestFactory

from decimal import Decimal

from api.models import Admins, AdminAuditLogs, Product, Vendor
from api.views.platform import (
    admin_product_getlist,
    admin_product_create,
    admin_product_update,
    admin_product_update_status,
    admin_product_delete,
    admin_bundle_getlist,
    admin_bundle_create,
    admin_campaign_getlist,
    admin_campaign_create,
    admin_campaign_update,
    admin_campaign_delete,
)


class AdminCatalogRoleTest(TestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.finance = Admins.objects.create(
            name='財務', email='finance@test.com', password='x', role='finance', status='active')
        self.reviewer = Admins.objects.create(
            name='審核', email='reviewer@test.com', password='x', role='reviewer', status='active')
        self.catalog = Admins.objects.create(
            name='上架', email='catalog@test.com', password='x', role='catalog', status='active')
        self.vendor = Vendor.objects.create(
            vendor_id='V00001', company_name='測試廠商', contact_name='聯絡人',
            email='v1@test.com', password='x', tax_id='12345678', status='approved',
        )

    def _call(self, view, data, method='post'):
        if method == 'get':
            request = self.factory.get('/', data)
        else:
            request = getattr(self.factory, method)('/', data, content_type='application/json')
        return view(request)

    def test_finance_cannot_access_catalog_apis(self):
        write_cases = [
            (admin_product_create, {'Admin_id': self.finance.admin_id, 'vendor_id': self.vendor.vendor_id}),
            (admin_product_update, {'Admin_id': self.finance.admin_id, 'vendor_id': self.vendor.vendor_id}),
            (admin_product_update_status, {'Admin_id': self.finance.admin_id, 'vendor_id': self.vendor.vendor_id}),
            (admin_product_delete, {'Admin_id': self.finance.admin_id, 'vendor_id': self.vendor.vendor_id}),
            (admin_bundle_create, {'Admin_id': self.finance.admin_id, 'vendor_id': self.vendor.vendor_id}),
            (admin_campaign_create, {'Admin_id': self.finance.admin_id, 'vendor_id': self.vendor.vendor_id}),
            (admin_campaign_update, {'Admin_id': self.finance.admin_id, 'vendor_id': self.vendor.vendor_id}),
            (admin_campaign_delete, {'Admin_id': self.finance.admin_id, 'vendor_id': self.vendor.vendor_id}),
        ]
        for view, data in write_cases:
            res = self._call(view, data, 'post')
            self.assertEqual(res.status_code, 403, view.__name__)

        read_cases = [
            (admin_product_getlist, {'Admin_id': self.finance.admin_id, 'vendor_id': self.vendor.vendor_id}),
            (admin_bundle_getlist, {'Admin_id': self.finance.admin_id, 'vendor_id': self.vendor.vendor_id}),
            (admin_campaign_getlist, {'Admin_id': self.finance.admin_id, 'vendor_id': self.vendor.vendor_id}),
        ]
        for view, data in read_cases:
            res = self._call(view, data, 'get')
            self.assertEqual(res.status_code, 403, view.__name__)

    def test_reviewer_cannot_manage_catalog(self):
        for view, method in (
            (admin_product_getlist, 'get'), (admin_campaign_getlist, 'get'),
            (admin_product_create, 'post'), (admin_campaign_create, 'post'),
        ):
            res = self._call(view, {'Admin_id': self.reviewer.admin_id, 'vendor_id': self.vendor.vendor_id}, method)
            self.assertEqual(res.status_code, 403, view.__name__)

    def test_role_checks_pass_for_owners(self):
        # 只驗證角色檢查放行（不是 403），不深入驗證業務邏輯本身（那是 vendor.py 既有測試的責任）。
        for view, admin in (
            (admin_product_getlist, self.catalog),
            (admin_campaign_getlist, self.catalog),
        ):
            res = self._call(view, {'Admin_id': admin.admin_id, 'vendor_id': self.vendor.vendor_id}, 'get')
            self.assertNotEqual(res.status_code, 403, (view.__name__, res.data))

    def test_catalog_sets_cost_price_when_listing(self):
        res = self._call(admin_product_create, {
            'Admin_id': self.catalog.admin_id, 'vendor_id': self.vendor.vendor_id,
            'product_name': '防曬乳', 'price': 680, 'stock': 10, 'cost_price': '420',
        })
        self.assertEqual(res.status_code, 201, res.data)
        product = Product.objects.get(product_id=res.data['product_id'])
        self.assertEqual(product.cost_price, Decimal('420.00'))
        self.assertTrue(AdminAuditLogs.objects.filter(action_type='update_product_cost').exists())

        res = self._call(admin_product_update, {
            'Admin_id': self.catalog.admin_id, 'vendor_id': self.vendor.vendor_id,
            'product_id': product.product_id, 'cost_price': '450',
        })
        self.assertEqual(res.status_code, 200, res.data)
        product.refresh_from_db()
        self.assertEqual(product.cost_price, Decimal('450.00'))

        res = self._call(admin_product_getlist, {
            'Admin_id': self.catalog.admin_id, 'vendor_id': self.vendor.vendor_id}, 'get')
        self.assertEqual(res.data['products'][0]['cost_price'], 450.0)

    def test_invalid_cost_price_creates_nothing(self):
        res = self._call(admin_product_create, {
            'Admin_id': self.catalog.admin_id, 'vendor_id': self.vendor.vendor_id,
            'product_name': '防曬乳', 'price': 680, 'stock': 10, 'cost_price': '-5',
        })
        self.assertEqual(res.status_code, 400)
        self.assertFalse(Product.objects.exists())


class OptionCostPriceTest(TestCase):
    """各選項的成本價：只有平台上架人員能設定；沒設定用商品成本價；訂單完成時依選項成本價算貨款。"""

    def setUp(self):
        from api.models import Vendor

        self.factory = RequestFactory()
        self.catalog = Admins.objects.create(
            name='上架', email='catalog-cost@test.com', password='x', role='catalog', status='active')
        self.vendor = Vendor.objects.create(
            vendor_id='V00001', company_name='服飾廠', contact_name='王', email='v-cost@test.com',
            password='x', tax_id='1', status='approved')

    def _admin_create(self):
        request = self.factory.post('/', {
            'Admin_id': self.catalog.admin_id, 'vendor_id': 'V00001', 'product_name': '素T', 'price': 390,
            'stock': 0, 'cost_price': '200', 'option_label': '尺寸',
            'options': [
                {'value1': 'M', 'stock': 5},
                {'value1': 'XL', 'stock': 5, 'price': 450, 'cost_price': '260'},
            ],
        }, content_type='application/json')
        res = admin_product_create(request)
        self.assertEqual(res.status_code, 201, res.data)
        return Product.objects.get(product_id=res.data['product_id'])

    def test_admin_sets_option_cost_and_payout_uses_it(self):
        from api.erp_api import item_unit_cost
        from api.models import Order, OrderItem, ProductOption, User
        from api.views.platform import _vendor_goods_amount

        product = self._admin_create()
        medium = ProductOption.objects.get(product=product, name='M')
        large = ProductOption.objects.get(product=product, name='XL')
        self.assertEqual((medium.cost_price, large.cost_price), (None, Decimal('260.00')))

        buyer = User.objects.create(role='consumer', name='買家', email='b-cost@test.com', password='x', phone='0911')
        order = Order.objects.create(user=buyer, total_amount=Decimal('1290'), payment_status='paid')
        items = [
            OrderItem.objects.create(order=order, product=product, option=medium, option_name='M', quantity=1,
                                     unit_price=390, subtotal=390),
            OrderItem.objects.create(order=order, product=product, option=large, option_name='XL', quantity=2,
                                     unit_price=450, subtotal=900),
        ]
        # 還沒完成的訂單：沒設定的用商品成本價，有設定的用選項成本價
        self.assertEqual([item_unit_cost(i) for i in items], [Decimal('200.00'), Decimal('260.00')])
        goods_amount, cost_missing = _vendor_goods_amount(items)
        self.assertFalse(cost_missing)
        self.assertEqual(goods_amount, Decimal('720.00'))  # 200 × 1 + 260 × 2
        items[1].refresh_from_db()
        self.assertEqual(items[1].unit_cost, Decimal('260.00'))

    def test_vendor_cannot_set_option_cost(self):
        from api.models import ProductOption
        from api.test_auth_helpers import AuthClient
        from api.models import Vendor

        product = self._admin_create()
        client = AuthClient(vendor=Vendor.objects.get(vendor_id='V00001'))
        res = client.post('/api/vendor/product/update', {
            'vendor_id': 'V00001', 'product_id': product.product_id, 'option_label': '尺寸',
            'options': [
                {'option_id': ProductOption.objects.get(product=product, name='M').option_id, 'value1': 'M', 'stock': 5,
                 'cost_price': '1'},
                {'option_id': ProductOption.objects.get(product=product, name='XL').option_id, 'value1': 'XL',
                 'stock': 5, 'price': 450, 'cost_price': '1'},
            ],
        }, content_type='application/json')
        self.assertIn(res.status_code, (200, 201), res.content)
        costs = dict(ProductOption.objects.filter(product=product).values_list('name', 'cost_price'))
        self.assertEqual(costs, {'M': None, 'XL': Decimal('260.00')})
