"""
買家超商包裹未取貨：

1. 綠界回報逾期未取（2074）→ 記一筆未取、物流明細標成逾期未取，同一張訂單只記一次
2. 刷卡：最後一筆往前 180 天內 3 次 → 暫停超商取貨 30 天；結帳選超商取貨會被擋，宅配不受影響
3. 貨到付款：最後一筆往前 60 天內 2 次 → 暫停貨到付款 30 天
4. 限制從最後一筆不成立日起算，30 天後自動恢復
"""
from datetime import timedelta
from decimal import ROUND_HALF_UP, Decimal

from django.test import TestCase
from django.utils import timezone

from api.models import Order, ShipmentInfo, UnclaimedPackage, User
from api.test_auth_helpers import AuthClient
from api.unclaimed_packages import buyer_restrictions, record_unclaimed
from api.views.shipping import apply_shipment_logistics_status


class UnclaimedPackageTest(TestCase):
    def setUp(self):
        self.buyer = User.objects.create(role='consumer', name='王小明', email='b@u.test', password='x',
                                         phone='0912345678')

    def _order(self, payment_method=None):
        order = Order.objects.create(user=self.buyer, total_amount=Decimal('500'), payment_status='paid',
                                     shipping_status='shipped')
        if payment_method:
            # 貨到付款還沒上線，Order 還沒有這個欄位；用屬性模擬之後的貨到付款訂單
            order.payment_method = payment_method
        return order

    def _unclaimed(self, days_ago, payment_method=None):
        return record_unclaimed(self._order(payment_method), when=timezone.now() - timedelta(days=days_ago))[0]

    def test_logistics_code_records_unclaimed_once(self):
        order = self._order()
        shipment = ShipmentInfo.objects.create(order=order, logistics_type='CVS', logistics_sub_type='UNIMARTC2C')
        apply_shipment_logistics_status(shipment, '2074')
        apply_shipment_logistics_status(shipment, '2074')

        shipment.refresh_from_db()
        order.refresh_from_db()
        self.assertEqual(shipment.shipping_status, 'unclaimed')
        self.assertEqual(order.shipping_status, 'shipped')
        record = UnclaimedPackage.objects.get()
        self.assertEqual((record.order_id, record.payment_method, record.logistics_code), (order.order_id, 'prepaid', '2074'))

    def test_prepaid_three_in_180_days_pauses_cvs_pickup(self):
        self._unclaimed(170)
        self._unclaimed(90)
        self.assertFalse(buyer_restrictions(self.buyer.user_id)['cvs_pickup']['restricted'])

        last = self._unclaimed(5)
        restriction = buyer_restrictions(self.buyer.user_id)['cvs_pickup']
        self.assertTrue(restriction['restricted'])
        self.assertEqual(restriction['count'], 3)
        self.assertEqual(restriction['until'], last.unclaimed_at + timedelta(days=30))
        # 刷卡未取不影響貨到付款
        self.assertFalse(buyer_restrictions(self.buyer.user_id)['cod']['restricted'])

    def test_prepaid_records_older_than_180_days_do_not_count(self):
        self._unclaimed(200)
        self._unclaimed(90)
        self._unclaimed(5)
        self.assertFalse(buyer_restrictions(self.buyer.user_id)['cvs_pickup']['restricted'])

    def test_cod_two_in_60_days_pauses_cod_and_recovers_after_30_days(self):
        self._unclaimed(50, payment_method='cod')
        last = self._unclaimed(10, payment_method='cod')
        restriction = buyer_restrictions(self.buyer.user_id)['cod']
        self.assertTrue(restriction['restricted'])
        self.assertEqual(restriction['until'], last.unclaimed_at + timedelta(days=30))

        # 最後一筆起算 30 天後自動恢復（兩筆仍在 60 天內也一樣）
        later = last.unclaimed_at + timedelta(days=30, minutes=1)
        self.assertFalse(buyer_restrictions(self.buyer.user_id, now=later)['cod']['restricted'])

    def test_checkout_blocks_cvs_pickup_but_not_home_delivery(self):
        for days in (100, 40, 3):
            self._unclaimed(days)
        client = AuthClient(user=self.buyer)

        res = client.get('/api/consumer/order/restrictions')
        self.assertTrue(res.json()['cvs_pickup']['restricted'])
        self.assertIn('超商取貨暫停使用至', res.json()['cvs_pickup']['message'])

        payload = {
            'User_id': self.buyer.user_id, 'items': [{'product_id': 1, 'quantity': 1}],
            'recipient': '王小明', 'recipient_phone': '0912345678',
            'shipping_method': 'cvs', 'store_id': '131386', 'store_name': '測試門市', 'store_address': '台北市',
        }
        res = client.post('/api/consumer/order/create', payload, content_type='application/json')
        self.assertEqual(res.status_code, 403, res.content)
        self.assertIn('超商取貨暫停使用至', res.json()['err'])


class UnclaimedRefundAndAdminTest(TestCase):
    """平台客服：手動登記／刪除未取紀錄、已付款未取訂單退款（扣去程運費；退回運費與退款金流手續費由廠商負擔）。"""

    def setUp(self):
        from api.models import Admins, OrderItem, Product, Vendor
        from payments.models import PaymentTransaction

        self.support = Admins.objects.create(name='客服', email='s@u.test', password='x', role='support', status='active')
        self.reviewer = Admins.objects.create(name='審核', email='r@u.test', password='x', role='reviewer', status='active')
        self.vendor = Vendor.objects.create(vendor_id='V00001', company_name='水壺廠', contact_name='王', email='v@u.test',
                                            password='x', tax_id='1', status='approved')
        product = Product.objects.create(vendor_id='V00001', product_name='保溫水壺', price=590, stock=5, status='active')
        self.buyer = User.objects.create(role='consumer', name='王小明', email='b2@u.test', password='x', phone='0922333444')
        self.order = Order.objects.create(user=self.buyer, total_amount=Decimal('655'), shipping_fee=Decimal('65'),
                                          payment_status='paid', shipping_status='shipped')
        OrderItem.objects.create(order=self.order, product=product, quantity=1, unit_price=590, subtotal=590)
        PaymentTransaction.objects.create(order=self.order, merchant_trade_no='SBU0000001', amount=Decimal('655'),
                                          status=PaymentTransaction.STATUS_PAID, ecpay_trade_no='26102700001')
        self.client = AuthClient(admin=self.support)

    def _post(self, path, data, client=None):
        return (client or self.client).post(f'/api/platform/unclaimed/{path}', data, content_type='application/json')

    def test_refund_deducts_shipping_and_charges_vendor_return_fee(self):
        from django.conf import settings
        from api.models import VendorPayoutAdjustment
        from payments.models import PaymentTransaction

        record, _ = record_unclaimed(self.order, logistics_code='2074')
        res = self._post('refund', {'record_id': record.record_id})
        self.assertEqual(res.status_code, 200, res.content)
        data = res.json()['record']
        # 測試環境沒開綠界自動退款 → 待人工退款
        self.assertEqual((data['refund_status'], data['refund_amount'], data['shipping_fee_deducted']),
                         ('refunding', 590.0, 65.0))

        self.order.refresh_from_db()
        self.assertEqual((self.order.order_status, self.order.shipping_status), ('cancelled', 'cancelled'))
        # 退回運費與退款金流手續費（退款金額 × 刷卡手續費率）都由廠商負擔
        adjustments = {a.adjustment_type: a for a in VendorPayoutAdjustment.objects.filter(unclaimed_package=record)}
        self.assertEqual(set(adjustments), {'return_shipping_fee', 'payment_fee'})
        self.assertTrue(all(a.vendor_id == 'V00001' for a in adjustments.values()))
        self.assertEqual(adjustments['return_shipping_fee'].amount, Decimal('65'))
        expected_fee = (Decimal('590') * Decimal(str(settings.CREDIT_CARD_FEE_RATE_PERCENT)) / 100).quantize(
            Decimal('0.01'), rounding=ROUND_HALF_UP
        )
        self.assertEqual(adjustments['payment_fee'].amount, expected_fee)

        # 重複按退款會被擋下，不會再扣一次廠商
        self.assertEqual(self._post('refund', {'record_id': record.record_id}).status_code, 400)
        self.assertEqual(VendorPayoutAdjustment.objects.filter(unclaimed_package=record).count(), 2)

        # 客服到綠界後台退完回填單號
        res = self._post('manual-refunded', {'record_id': record.record_id, 'ecpay_refund_trade_no': 'R123'})
        self.assertEqual(res.json()['record']['refund_status'], 'refunded')
        payment = PaymentTransaction.objects.get(order=self.order)
        self.assertEqual(payment.refunded_amount, Decimal('590.00'))
        self.assertEqual(payment.status, PaymentTransaction.STATUS_PARTIALLY_REFUNDED)

    def test_home_delivery_uses_black_cat_return_fee(self):
        from api.models import VendorPayoutAdjustment

        ShipmentInfo.objects.create(order=self.order, logistics_type='HOME', logistics_sub_type='TCAT')
        record, _ = record_unclaimed(self.order)
        self._post('refund', {'record_id': record.record_id})
        fee = VendorPayoutAdjustment.objects.get(unclaimed_package=record, adjustment_type='return_shipping_fee')
        self.assertEqual(fee.amount, Decimal('100'))

    def test_manual_add_and_delete_records(self):
        res = self._post('create', {'order_id': str(self.order.order_id), 'note': '門市回報包裹已退回'})
        self.assertEqual(res.status_code, 200, res.content)
        record = UnclaimedPackage.objects.get(order=self.order)
        self.assertEqual((record.source, record.recorded_by_id, record.note), ('admin', self.support.admin_id, '門市回報包裹已退回'))
        self.assertEqual(self._post('create', {'order_id': str(self.order.order_id), 'note': '重複'}).status_code, 400)

        listed = self.client.get('/api/platform/unclaimed', {'q': '0922333444'}).json()['records']
        self.assertEqual([r['order_id'] for r in listed], [str(self.order.order_id)])

        self.assertEqual(self._post('delete', {'record_id': record.record_id}).status_code, 400)  # 沒填原因
        res = self._post('delete', {'record_id': record.record_id, 'reason': '買家其實有取貨'})
        self.assertEqual(res.status_code, 200, res.content)
        self.assertFalse(UnclaimedPackage.objects.exists())

    def test_refunded_record_cannot_be_deleted_and_reviewer_has_no_access(self):
        record, _ = record_unclaimed(self.order)
        self._post('refund', {'record_id': record.record_id})
        self.assertEqual(self._post('delete', {'record_id': record.record_id, 'reason': '測試'}).status_code, 400)

        reviewer_client = AuthClient(admin=self.reviewer)
        self.assertEqual(reviewer_client.get('/api/platform/unclaimed').status_code, 403)
        self.assertEqual(self._post('refund', {'record_id': record.record_id}, client=reviewer_client).status_code, 403)
