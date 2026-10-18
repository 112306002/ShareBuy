"""
沒有排程時的替代做法：

1. 月結、KOC 撥款前先把該自動完成的訂單完成（貨款與分潤是訂單完成時才建立的）
2. 打開退貨相關頁面時順便處理到期的退貨（寄件逾期自動取消）
"""
from datetime import timedelta
from decimal import Decimal

from django.test import TestCase
from django.utils import timezone

from api.models import Admins, Order, OrderItem, Product, ReturnRequest, User, Vendor, VendorReceivable
from api.test_auth_helpers import AuthClient


class LazyJobsTest(TestCase):
    def setUp(self):
        self.vendor = Vendor.objects.create(vendor_id='V00001', company_name='廠', contact_name='王', email='v@l.test',
                                            password='x', tax_id='1', status='approved')
        self.finance = Admins.objects.create(name='財務', email='f@l.test', password='x', role='finance', status='active')
        self.buyer = User.objects.create(role='consumer', name='買家', email='b@l.test', password='x', phone='0911')
        self.product = Product.objects.create(vendor_id='V00001', product_name='水壺', price=500, stock=5,
                                              status='active', cost_price=Decimal('300'))
        self.client = AuthClient(user=self.buyer, vendor=self.vendor, admin=self.finance)

    def _delivered_order(self, days_ago):
        order = Order.objects.create(
            user=self.buyer, total_amount=Decimal('630'), shipping_fee=Decimal('130'), order_status='processing',
            payment_status='paid', shipping_status='delivered', delivered_at=timezone.now() - timedelta(days=days_ago),
        )
        OrderItem.objects.create(order=order, product=self.product, quantity=1, unit_price=500, subtotal=500)
        return order

    def test_payout_page_completes_due_orders_nobody_opened(self):
        order = self._delivered_order(days_ago=8)
        self.assertFalse(VendorReceivable.objects.filter(order=order).exists())

        res = self.client.get('/api/platform/vendor/payout-batches/ready', {'Admin_id': self.finance.admin_id})
        self.assertEqual(res.status_code, 200, res.content)
        order.refresh_from_db()
        self.assertEqual(order.order_status, 'completed')
        self.assertTrue(VendorReceivable.objects.filter(order=order).exists())

    def test_opening_return_page_cancels_overdue_unshipped_return(self):
        order = self._delivered_order(days_ago=2)
        return_request = ReturnRequest.objects.create(
            order=order, user=self.buyer, reason='other', requested_amount=Decimal('500'), status='approved',
            return_method='home', return_ship_deadline=timezone.now() - timedelta(hours=1),
        )
        res = self.client.get('/api/vendor/return/getlist', {'vendor_id': 'V00001'})
        self.assertEqual(res.status_code, 200, res.content)
        return_request.refresh_from_db()
        self.assertEqual((return_request.status, return_request.cancelled_by), ('cancelled', 'system'))
