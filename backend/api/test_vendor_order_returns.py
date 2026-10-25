"""
廠商訂單列表／詳細資料要反映退貨：

1. 退款只會更新付款交易，不會改 Order.payment_status，廠商看到的付款狀態要以交易為準
2. 訂單詳細資料附上自家商品的退貨紀錄（不含金額），其他廠商商品的退貨不顯示
"""
from decimal import Decimal

from django.test import TestCase
from django.utils import timezone

from api.models import Order, OrderItem, Product, ReturnRequest, User, Vendor
from api.test_auth_helpers import AuthClient
from payments.models import PaymentTransaction


class VendorOrderReturnsTest(TestCase):
    def setUp(self):
        self.vendor = Vendor.objects.create(vendor_id='V00001', company_name='水壺廠', contact_name='王', email='v@t.test',
                                            password='x', tax_id='1', status='approved')
        Vendor.objects.create(vendor_id='V00002', company_name='杯子廠', contact_name='李', email='v2@t.test',
                              password='x', tax_id='2', status='approved')
        bottle = Product.objects.create(vendor_id='V00001', product_name='保溫水壺', price=590, stock=5, status='active')
        cup = Product.objects.create(vendor_id='V00002', product_name='馬克杯', price=300, stock=5, status='active')
        user = User.objects.create(role='consumer', name='買家', email='b@t.test', password='x', phone='0911')
        self.order = Order.objects.create(user=user, total_amount=Decimal('890'), shipping_fee=Decimal('0'),
                                          order_status='completed', payment_status='paid')
        bottle_item = OrderItem.objects.create(order=self.order, product=bottle, quantity=1, unit_price=590, subtotal=590)
        cup_item = OrderItem.objects.create(order=self.order, product=cup, quantity=1, unit_price=300, subtotal=300)
        PaymentTransaction.objects.create(order=self.order, merchant_trade_no='SB0000000001', amount=Decimal('890'),
                                          status=PaymentTransaction.STATUS_PARTIALLY_REFUNDED)
        ReturnRequest.objects.create(order=self.order, order_item=bottle_item, user=user, reason='defective',
                                     quantity=1, requested_amount=Decimal('590'), refunded_amount=Decimal('590'),
                                     status='refunded', refunded_at=timezone.now())
        ReturnRequest.objects.create(order=self.order, order_item=cup_item, user=user, reason='wrong_size',
                                     quantity=1, requested_amount=Decimal('300'), status='requested')
        self.client = AuthClient(vendor=self.vendor)

    def test_detail_shows_refund_status_and_own_returns(self):
        res = self.client.get('/api/vendor/order/getDetail', {'vendor_id': 'V00001', 'order_id': str(self.order.order_id)})
        self.assertEqual(res.status_code, 200, res.content)
        order = res.json()['order']
        self.assertEqual(order['payment_status'], 'partially_refunded')
        self.assertEqual(len(order['returns']), 1)
        returned = order['returns'][0]
        self.assertEqual(returned['status'], 'refunded')
        self.assertEqual(returned['product_name'], '保溫水壺')
        self.assertNotIn('refunded_amount', returned)

    def test_list_shows_refund_status(self):
        res = self.client.get('/api/vendor/order/getlist', {'vendor_id': 'V00001'})
        self.assertEqual(res.status_code, 200, res.content)
        order = next(o for o in res.json()['orders'] if o['order_id'] == str(self.order.order_id))
        self.assertEqual(order['payment_status'], 'partially_refunded')
