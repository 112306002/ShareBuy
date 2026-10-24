"""
平台退貨處理的搜尋（q）：跟訂單管理同一套比對（訂單編號、消費者、收件人），
再加上退貨商品名稱、逆物流單號。發票開立失敗分頁也能用同一個 q 搜尋。
"""
from decimal import Decimal

from django.test import RequestFactory, TestCase

from api.models import Admins, Order, OrderItem, Product, ReturnRequest, User, Vendor
from api.views.platform import admin_list_failed_invoices, admin_list_returns


class AdminReturnsSearchTest(TestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.support = Admins.objects.create(name='客服', email='s@r.test', password='x', role='support', status='active')
        Vendor.objects.create(vendor_id='V00001', company_name='水壺廠', contact_name='王', email='v@r.test',
                              password='x', tax_id='1', status='approved')
        self.amy = User.objects.create(role='consumer', name='王小美', email='amy@r.test', password='x', phone='0911111111')
        bob = User.objects.create(role='consumer', name='陳大明', email='bob@r.test', password='x', phone='0922222222')
        bottle = Product.objects.create(vendor_id='V00001', product_name='保溫水壺', price=590, stock=5, status='active')
        cup = Product.objects.create(vendor_id='V00001', product_name='馬克杯', price=300, stock=5, status='active')
        self.amy_return = self._return(self.amy, bottle, return_order_no='RT20261025001')
        self.bob_return = self._return(bob, cup)

    def _return(self, user, product, return_order_no=None):
        order = Order.objects.create(user=user, total_amount=Decimal(product.price), shipping_fee=Decimal('0'),
                                     payment_status='paid', invoice_status='failed')
        item = OrderItem.objects.create(order=order, product=product, quantity=1, unit_price=product.price,
                                        subtotal=product.price)
        return ReturnRequest.objects.create(order=order, order_item=item, user=user, reason='defective', quantity=1,
                                            requested_amount=Decimal(product.price), status='requested',
                                            ecpay_return_order_no=return_order_no)

    def _search(self, view, q):
        res = view(self.factory.get('/', {'Admin_id': self.support.admin_id, 'q': q}))
        self.assertEqual(res.status_code, 200, res.data)
        return res.data

    def _return_ids(self, q):
        return {r['return_id'] for r in self._search(admin_list_returns, q)['returns']}

    def test_search_returns(self):
        amy_id, bob_id = str(self.amy_return.return_id), str(self.bob_return.return_id)
        self.assertEqual(self._return_ids('王小美'), {amy_id})
        self.assertEqual(self._return_ids('bob@r'), {bob_id})
        self.assertEqual(self._return_ids('0911'), {amy_id})
        self.assertEqual(self._return_ids('馬克杯'), {bob_id})
        self.assertEqual(self._return_ids('RT20261025'), {amy_id})
        self.assertEqual(self._return_ids(str(self.bob_return.order_id)[:8]), {bob_id})
        self.assertEqual(self._return_ids(''), {amy_id, bob_id})

    def test_search_failed_invoices(self):
        orders = self._search(admin_list_failed_invoices, '王小美')['orders']
        self.assertEqual([o['order_id'] for o in orders], [str(self.amy_return.order_id)])
