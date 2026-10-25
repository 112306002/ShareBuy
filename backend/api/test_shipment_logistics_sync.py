"""
綠界出貨物流狀態同步到訂單（api/views/shipping.py）：

1. 綠界貨態通知：寄出 → 訂單「已出貨」、取貨／配完 → 「已送達」並寫入 delivered_at（鑑賞期起算），通知消費者
2. 狀態只進不退：晚到的舊通知不會讓訂單倒退；已取消的訂單不動
3. 綠界通知沒送到時，打開訂單列表會順便向綠界查（每張物流單 15 分鐘最多一次）
"""
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from django.test import TestCase
from django.utils import timezone

from api.models import Notification, Order, OrderItem, Product, ShipmentInfo, User, Vendor
from api.views.shipping import advance_order_shipping, generate_ecpay_check_mac_value, refresh_open_ecpay_shipments


class ShipmentLogisticsSyncTest(TestCase):
    def setUp(self):
        Vendor.objects.create(vendor_id='V00001', company_name='水壺廠', contact_name='王', email='v@t.test',
                              password='x', tax_id='1', status='approved')
        self.user = User.objects.create(role='consumer', name='小明', email='u@t.test', password='x', phone='0911')
        product = Product.objects.create(vendor_id='V00001', product_name='保溫水壺', price=590, stock=5, status='active')
        self.order = Order.objects.create(user=self.user, total_amount=Decimal('650'), shipping_fee=Decimal('60'),
                                          payment_status='paid', shipping_status='preparing')
        OrderItem.objects.create(order=self.order, product=product, quantity=1, unit_price=590, subtotal=590)
        self.shipment = ShipmentInfo.objects.create(order=self.order, logistics_type='CVS',
                                                    logistics_sub_type='UNIMARTC2C', ecpay_logistics_id='L123',
                                                    shipping_status='created')

    def _callback(self, code):
        data = {'AllPayLogisticsID': 'L123', 'MerchantTradeNo': 'T1', 'RtnCode': code, 'RtnMsg': 'msg'}
        data['CheckMacValue'] = generate_ecpay_check_mac_value(data)
        return self.client.post('/api/shipping/ecpay/status/callback/', data)

    def test_callback_moves_order_to_shipped_then_delivered(self):
        self.assertEqual(self._callback('2068').content, b'1|OK')
        self.order.refresh_from_db()
        self.assertEqual(self.order.shipping_status, 'shipped')
        self.assertTrue(Notification.objects.filter(user=self.user, title='訂單已出貨').exists())

        self._callback('2067')
        self.order.refresh_from_db()
        self.shipment.refresh_from_db()
        self.assertEqual((self.order.shipping_status, self.shipment.shipping_status), ('delivered', 'picked_up'))
        self.assertIsNotNone(self.order.delivered_at)
        self.assertIsNotNone(self.shipment.shipped_at)

        # 晚到的舊通知不會倒退
        self._callback('2068')
        self.order.refresh_from_db()
        self.assertEqual(self.order.shipping_status, 'delivered')

    def test_unknown_code_and_cancelled_order_are_ignored(self):
        self._callback('300')  # 訂單處理中
        self.order.refresh_from_db()
        self.assertEqual(self.order.shipping_status, 'preparing')

        self.order.order_status = 'cancelled'
        self.order.save(update_fields=['order_status'])
        self.assertFalse(advance_order_shipping(self.order, 'shipped'))

    def test_order_list_rechecks_stale_shipments(self):
        ShipmentInfo.objects.filter(pk=self.shipment.pk).update(updated_at=timezone.now() - timedelta(minutes=20))
        with patch('api.views.shipping.query_ecpay_logistics_status_raw', return_value={'LogisticsStatus': '2073'}) as query:
            self.assertEqual(refresh_open_ecpay_shipments(Order.objects.filter(user=self.user)), 1)
            # 剛查過，15 分鐘內不再查
            refresh_open_ecpay_shipments(Order.objects.filter(user=self.user))
        self.assertEqual(query.call_count, 1)
        self.order.refresh_from_db()
        self.shipment.refresh_from_db()
        self.assertEqual((self.order.shipping_status, self.shipment.shipping_status), ('shipped', 'arrived'))
