"""
驗證「ShareBuy 依成本價月結撥款給廠商」的貨款計算（服務費制度已取消）：

1. 訂單完成時，貨款 = 件數 × 成本價，成本價快照寫進 OrderItem.unit_cost；
   不再建立任何服務費明細。
2. 商品沒有成本價時，貨款停在 cost_missing、不進月結；平台用 API 補上成本價後自動重算，
   並留下操作紀錄。
3. 之後調整成本價，不會改寫已經算好的貨款。
4. 單品項退貨扣「退貨件數 × 當時成本價」；整張退款歸零。
5. 成本價 API 只有 finance / super_admin 能用，列表會標出有幾筆貨款在等成本價。
"""
from datetime import timedelta
from decimal import Decimal

from django.test import TestCase, RequestFactory
from django.utils import timezone

from api.models import (
    Admins, AdminAuditLogs, Order, OrderItem, Product, ReturnRequest, User, Vendor,
    VendorReceivable, VendorSettlementItem,
)
from api.views.consumer import _complete_order_with_finance
from api.views.platform import (
    admin_list_product_costs,
    admin_update_product_cost,
    reverse_earning_and_vendor_income_for_return,
)


class VendorCostPayoutTest(TestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.finance = Admins.objects.create(
            name='財務', email='f@test.com', password='x', role='finance', status='active')
        self.reviewer = Admins.objects.create(
            name='審核', email='r@test.com', password='x', role='reviewer', status='active')
        self.vendor = Vendor.objects.create(
            vendor_id='V00001', company_name='測試廠商', contact_name='聯絡人',
            email='v1@test.com', password='x', tax_id='12345678', status='approved',
        )
        self.consumer = User.objects.create(
            role='consumer', name='消費者', email='c@test.com', password='x', phone='0900000000')
        self.sunscreen = Product.objects.create(
            vendor_id=self.vendor.vendor_id, product_name='防曬乳', price=680, stock=100,
            status='active', cost_price=Decimal('420.00'),
        )
        self.cleanser = Product.objects.create(
            vendor_id=self.vendor.vendor_id, product_name='卸妝油', price=400, stock=100, status='active',
        )

    def _order(self, lines, delivered_days_ago=10):
        total = sum(Decimal(str(p.price * q)) for p, q in lines)
        order = Order.objects.create(
            user=self.consumer, total_amount=total, order_status='processing',
            payment_status='paid', shipping_status='delivered',
            delivered_at=timezone.now() - timedelta(days=delivered_days_ago),
        )
        for product, quantity in lines:
            OrderItem.objects.create(
                order=order, product=product, quantity=quantity,
                unit_price=Decimal(str(product.price)), subtotal=Decimal(str(product.price * quantity)),
            )
        return order

    def _post(self, view, data):
        return view(self.factory.post('/', data, content_type='application/json'))

    def test_receivable_uses_cost_price_and_no_service_fee(self):
        order = self._order([(self.sunscreen, 3)])
        _complete_order_with_finance(order)

        receivable = VendorReceivable.objects.get(order=order)
        self.assertEqual(receivable.goods_amount, Decimal('1260.00'))  # 3 × 420，不是 3 × 680
        self.assertEqual(receivable.amount_due, Decimal('1260.00'))
        self.assertEqual(receivable.status, 'eligible')
        self.assertEqual(OrderItem.objects.get(order=order).unit_cost, Decimal('420.00'))
        self.assertFalse(VendorSettlementItem.objects.exists())

    def test_missing_cost_waits_then_recalculates(self):
        order = self._order([(self.sunscreen, 1), (self.cleanser, 2)])
        _complete_order_with_finance(order)

        receivable = VendorReceivable.objects.get(order=order)
        self.assertEqual(receivable.status, 'cost_missing')
        self.assertEqual(receivable.amount_due, Decimal('0.00'))

        res = admin_list_product_costs(self.factory.get('/', {
            'Admin_id': self.finance.admin_id, 'missing_only': '1'}))
        self.assertEqual(res.status_code, 200)
        self.assertEqual([p['Product_name'] for p in res.data['products']], ['卸妝油'])
        self.assertEqual(res.data['products'][0]['Waiting_receivable_count'], 1)

        res = self._post(admin_update_product_cost, {
            'Admin_id': self.finance.admin_id, 'product_id': self.cleanser.product_id, 'cost_price': '250'})
        self.assertEqual(res.status_code, 200, res.data)
        self.assertEqual(res.data['resolved_receivable_count'], 1)

        receivable.refresh_from_db()
        self.assertEqual(receivable.amount_due, Decimal('920.00'))  # 420 + 2 × 250
        self.assertEqual(receivable.status, 'eligible')
        self.assertTrue(AdminAuditLogs.objects.filter(action_type='update_product_cost').exists())

    def test_later_cost_change_does_not_rewrite_sold_orders(self):
        order = self._order([(self.sunscreen, 2)])
        _complete_order_with_finance(order)

        res = self._post(admin_update_product_cost, {
            'Admin_id': self.finance.admin_id, 'product_id': self.sunscreen.product_id, 'cost_price': '500'})
        self.assertEqual(res.status_code, 200)

        receivable = VendorReceivable.objects.get(order=order)
        self.assertEqual(receivable.amount_due, Decimal('840.00'))

    def test_partial_return_deducts_cost_and_full_refund_zeroes(self):
        order = self._order([(self.sunscreen, 3)])
        _complete_order_with_finance(order)
        item = OrderItem.objects.get(order=order)

        partial = ReturnRequest.objects.create(
            order=order, order_item=item, user=self.consumer, quantity=1, reason='other',
            requested_amount=Decimal('680'), refunded_amount=Decimal('680'), status='refunding',
        )
        reverse_earning_and_vendor_income_for_return(partial)
        receivable = VendorReceivable.objects.get(order=order)
        self.assertEqual(receivable.amount_due, Decimal('840.00'))  # 1260 − 1 × 420

        order2 = self._order([(self.sunscreen, 2)])
        _complete_order_with_finance(order2)
        full = ReturnRequest.objects.create(
            order=order2, user=self.consumer, reason='other',
            requested_amount=order2.total_amount, refunded_amount=order2.total_amount, status='refunding',
        )
        reverse_earning_and_vendor_income_for_return(full)
        receivable2 = VendorReceivable.objects.get(order=order2)
        self.assertEqual(receivable2.amount_due, Decimal('0.00'))
        self.assertEqual(receivable2.status, 'refunded')

    def test_refunded_items_are_excluded_when_cost_is_filled_later(self):
        order = self._order([(self.cleanser, 3)])
        _complete_order_with_finance(order)
        item = OrderItem.objects.get(order=order)
        ReturnRequest.objects.create(
            order=order, order_item=item, user=self.consumer, quantity=1, reason='other',
            requested_amount=Decimal('400'), refunded_amount=Decimal('400'), status='refunded',
        )

        self._post(admin_update_product_cost, {
            'Admin_id': self.finance.admin_id, 'product_id': self.cleanser.product_id, 'cost_price': '250'})
        receivable = VendorReceivable.objects.get(order=order)
        self.assertEqual(receivable.amount_due, Decimal('500.00'))  # (3 − 1) × 250

    def test_cost_api_permissions_and_validation(self):
        res = self._post(admin_update_product_cost, {
            'Admin_id': self.reviewer.admin_id, 'product_id': self.cleanser.product_id, 'cost_price': '250'})
        self.assertEqual(res.status_code, 403)

        for bad in ('-1', 'abc', '', 'NaN'):
            res = self._post(admin_update_product_cost, {
                'Admin_id': self.finance.admin_id, 'product_id': self.cleanser.product_id, 'cost_price': bad})
            self.assertEqual(res.status_code, 400, bad)

        res = self._post(admin_update_product_cost, {
            'Admin_id': self.finance.admin_id, 'product_id': self.cleanser.product_id, 'cost_price': '450'})
        self.assertEqual(res.status_code, 200)
        self.assertTrue(res.data['warning'])  # 成本價高於售價 400


class VendorSeesCostPriceTest(VendorCostPayoutTest):
    """廠商看得到自己商品的成本價與每筆貨款的計算明細，但不能自己改成本價。"""

    def test_vendor_product_list_shows_cost_price(self):
        from api.views.vendor import vendor_product_getlist
        res = vendor_product_getlist(self.factory.get('/', {'vendor_id': self.vendor.vendor_id}))
        costs = {row['product_name']: row['cost_price'] for row in res.data['products']}
        self.assertEqual(costs['防曬乳'], 420.0)
        self.assertIsNone(costs['卸妝油'])

    def test_vendor_cannot_change_cost_price(self):
        from api.views.vendor import vendor_product_update
        res = vendor_product_update(self.factory.post('/', {
            'vendor_id': self.vendor.vendor_id, 'product_id': self.sunscreen.product_id,
            'cost_price': '1',
        }, content_type='application/json'))
        self.assertEqual(res.status_code, 200, res.data)
        self.sunscreen.refresh_from_db()
        self.assertEqual(self.sunscreen.cost_price, Decimal('420.00'))

    def test_receivable_breakdown(self):
        from api.views.vendor import get_vendor_receivables
        order = self._order([(self.sunscreen, 3)])
        _complete_order_with_finance(order)
        item = OrderItem.objects.get(order=order)
        ReturnRequest.objects.create(
            order=order, order_item=item, user=self.consumer, quantity=1, reason='other',
            requested_amount=Decimal('680'), refunded_amount=Decimal('680'), status='refunded',
        )
        res = get_vendor_receivables(self.factory.get('/', {'vendor_id': self.vendor.vendor_id}))
        line = res.data['receivables'][0]['items'][0]
        self.assertEqual(line, {
            'product_name': '防曬乳', 'quantity': 3, 'refunded_quantity': 1,
            'unit_cost': 420.0, 'line_amount': 840.0,
        })
