"""
complete_due_orders 排程指令：送達滿 7 天還沒確認收貨的訂單要自動完成
（建立 KOC 分潤與廠商貨款），未滿 7 天或有未結案退貨的訂單不能被動到。
"""
from datetime import timedelta
from decimal import Decimal
from io import StringIO

from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone

from api.models import (
    Vendor, User, Order, OrderItem, Product, ReturnRequest, VendorReceivable,
)


class CompleteDueOrdersTest(TestCase):
    def setUp(self):
        self.vendor = Vendor.objects.create(
            vendor_id='VCDO01', company_name='排程測試廠商', contact_name='x',
            email='vcdo@test.com', password='x', tax_id='77777777', status='approved',
        )
        self.buyer = User.objects.create(
            role='consumer', name='買家CDO', email='cdo@test.com', password='x', phone='0900000003',
        )
        self.product = Product.objects.create(
            vendor_id=self.vendor.vendor_id, product_name='排程測試商品', price=500, stock=50, status='active',
        )

    def _order(self, delivered_at, order_status='processing'):
        order = Order.objects.create(
            user=self.buyer, total_amount=Decimal('500'),
            order_status=order_status, payment_status='paid', shipping_status='delivered',
            delivered_at=delivered_at,
        )
        OrderItem.objects.create(order=order, product=self.product, quantity=1,
                                 unit_price=Decimal('500'), subtotal=Decimal('500'))
        return order

    def _run(self, *args):
        out = StringIO()
        call_command('complete_due_orders', *args, stdout=out)
        return out.getvalue()

    def test_completes_order_past_window(self):
        order = self._order(delivered_at=timezone.now() - timedelta(days=10))

        output = self._run()
        self.assertIn('已自動完成：1 筆', output)

        order.refresh_from_db()
        self.assertEqual(order.order_status, 'completed')
        self.assertIsNotNone(order.completed_at)
        self.assertTrue(VendorReceivable.objects.filter(order=order).exists())

    def test_does_not_touch_order_within_window(self):
        order = self._order(delivered_at=timezone.now() - timedelta(days=2))

        output = self._run()
        self.assertIn('共 0 筆', output)

        order.refresh_from_db()
        self.assertEqual(order.order_status, 'processing')

    def test_skips_order_with_unresolved_return_request(self):
        order = self._order(delivered_at=timezone.now() - timedelta(days=10))
        ReturnRequest.objects.create(order=order, user=self.buyer, reason='other', status='requested',
                                     requested_amount=order.total_amount)

        output = self._run()
        self.assertIn('共 0 筆', output)

        order.refresh_from_db()
        self.assertEqual(order.order_status, 'processing')

    def test_dry_run_does_not_complete(self):
        order = self._order(delivered_at=timezone.now() - timedelta(days=10))

        output = self._run('--dry-run')
        self.assertIn('共 1 筆', output)
        self.assertIn('DRY RUN', output)
        self.assertIn(str(order.order_id), output)

        order.refresh_from_db()
        self.assertEqual(order.order_status, 'processing')
