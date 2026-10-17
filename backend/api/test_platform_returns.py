"""
平台處理退貨（平台買進再賣，商品在廠商那裡）。綠界的呼叫一律 mock：

1. 鑑賞期內申請退貨自動通過：宅配建立黑貓逆物流（收件人是廠商倉庫）、
   7-ELEVEN 開一張交貨便（寄件人是消費者、收件門市是廠商選的店）。
2. 兩種退貨都直接回到廠商手上，由廠商確認收貨並回報狀況。
3. 客服退款：
   - 沒開自動退款 → 待人工退款；回填綠界單號後完成，付款紀錄變成已退款
   - 開了自動退款（正式環境）→ 綠界退刷成功直接完成，並對銷售發票開折讓
   - 帳務：扣廠商貨款、記退貨運費與金流手續費
4. 已列入月結單的貨款退貨時建立扣回調整項，下一張月結單一併扣除，並開手續費發票。
5. 銷售發票：品項加總等於訂單金額；開立成功寫回訂單。
6. 權限與舊 API：退貨 API 只給客服；廠商舊的審核／退款 API 回 410。
"""
from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import MagicMock, patch
from urllib.parse import parse_qsl

from django.test import TestCase, RequestFactory, override_settings
from django.utils import timezone

from api.models import (
    Address, Admins, Order, OrderItem, Product, ReturnRequest, ShipmentInfo, User, Vendor,
    VendorFeeInvoice, VendorPayoutAdjustment, VendorPayoutBatch, VendorReceivable,
)
from api.views.consumer import _complete_order_with_finance, create_return_request
from api.views.platform import (
    _apply_pending_adjustments, admin_list_returns, admin_return_manual_refunded,
    admin_return_refund, admin_return_reject, admin_support_dashboard,
)
from api.views.vendor import (
    vendor_return_confirm_received, vendor_return_getlist, vendor_return_process_refund, vendor_return_review,
)
from payments.models import PaymentTransaction


def _urlopen_returning(body):
    response = MagicMock()
    response.read.return_value = body.encode('utf-8')
    context = MagicMock()
    context.__enter__.return_value = response
    return MagicMock(return_value=context)


@override_settings(
    ECPAY_LOGISTICS_RETURN_REPLY_URL='https://example.test/api/shipping/ecpay/return/callback/',
    ECPAY_LOGISTICS_REPLY_URL='https://example.test/api/shipping/ecpay/status/callback/',
    RETURN_SHIPPING_FEE_HOME=100, RETURN_SHIPPING_FEE_CVS=65, CREDIT_CARD_FEE_RATE_PERCENT='2.75',
)
class PlatformReturnFlowTest(TestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.support = Admins.objects.create(
            name='客服', email='support@ret.test', password='x', role='support', status='active')
        self.reviewer = Admins.objects.create(
            name='審核', email='reviewer@ret.test', password='x', role='reviewer', status='active')
        self.vendor = Vendor.objects.create(
            vendor_id='V00001', company_name='測試廠商', contact_name='王經理', email='v1@ret.test',
            password='x', tax_id='12345678', status='approved', bank_account='1234567890',
            sender_name='王經理', sender_phone='0912345678', sender_postal_code='106',
            sender_city='台北市', sender_district='大安區', sender_address='復興南路一段100號',
        )
        self.consumer = User.objects.create(
            role='consumer', name='林小美', email='c@ret.test', password='x', phone='0911222333')
        self.address = Address.objects.create(
            user=self.consumer, recipient_name='林小美', phone='0911222333',
            city='台北市', district='信義區', detail_address='松仁路1號', postal_code='110',
        )
        self.product = Product.objects.create(
            vendor_id=self.vendor.vendor_id, product_name='防曬乳', price=1000, stock=50,
            status='active', cost_price=Decimal('600'),
        )

    def _order(self, logistics='HOME'):
        order = Order.objects.create(
            user=self.consumer, address=self.address, total_amount=Decimal('2100'),
            shipping_fee=Decimal('100'), order_status='processing', payment_status='paid',
            shipping_status='delivered', delivered_at=timezone.now() - timedelta(days=2),
        )
        OrderItem.objects.create(
            order=order, product=self.product, quantity=2,
            unit_price=Decimal('1000'), subtotal=Decimal('2000'),
        )
        ShipmentInfo.objects.create(
            order=order, logistics_type=logistics,
            logistics_sub_type='TCAT' if logistics == 'HOME' else 'UNIMARTC2C',
            ecpay_logistics_id='1234567', shipping_status='delivered',
        )
        PaymentTransaction.objects.create(
            order=order, merchant_trade_no=f'KOC{str(order.order_id)[:12]}', amount=order.total_amount,
            status=PaymentTransaction.STATUS_PAID, ecpay_trade_no='2610180000000001',
        )
        _complete_order_with_finance(order)
        return order

    def _apply_return(self, order):
        request = self.factory.post('/', {
            'Order_id': str(order.order_id), 'User_id': self.consumer.user_id, 'reason': 'no_longer_needed',
        }, content_type='application/json')
        return create_return_request(request)

    def _post(self, view, data):
        return view(self.factory.post('/', data, content_type='application/json'))

    # ---- 1. 申請自動通過 + 逆物流 ----

    def test_home_return_is_auto_approved_and_ships_to_vendor_warehouse(self):
        order = self._order('HOME')
        fake_urlopen = _urlopen_returning('1|OK')
        with patch('api.views.shipping.urlopen', fake_urlopen):
            res = self._apply_return(order)
        self.assertEqual(res.status_code, 201, res.data)
        self.assertEqual(res.data['status'], 'approved')
        self.assertEqual(res.data['auto_return']['return_method'], 'home')

        sent = fake_urlopen.call_args[0][0].data.decode('utf-8')
        self.assertIn('LogisticsSubType=TCAT', sent)
        self.assertIn('AllPayLogisticsID=1234567', sent)
        # 收件人是廠商倉庫，不是平台
        self.assertIn('ReceiverZipCode=106', sent)

    C2C_OK = '1|AllPayLogisticsID=3300001&CVSPaymentNo=F0012345&CVSValidationNo=6789&RtnCode=300'

    def _set_return_store(self):
        self.vendor.return_store_id = '131386'
        self.vendor.return_store_name = '建盛門市'
        self.vendor.return_store_address = '台北市大安區復興南路一段1號'
        self.vendor.return_receiver_name = '王經理'
        self.vendor.return_receiver_phone = '0922333444'
        self.vendor.save()

    def test_cvs_return_ships_c2c_to_vendor_store(self):
        self._set_return_store()
        order = self._order('CVS')
        fake_urlopen = _urlopen_returning(self.C2C_OK)
        with patch('api.views.shipping.urlopen', fake_urlopen):
            res = self._apply_return(order)
        self.assertEqual(res.status_code, 201, res.data)
        self.assertEqual(res.data['auto_return']['ecpay_return_order_no'], 'F0012345')
        self.assertEqual(res.data['auto_return']['return_cvs_validation_no'], '6789')

        # 新開的交貨便：寄件人是消費者，收件門市與取件人是廠商
        sent = dict(parse_qsl(fake_urlopen.call_args[0][0].data.decode('utf-8')))
        self.assertEqual(sent['LogisticsSubType'], 'UNIMARTC2C')
        self.assertEqual(sent['ReceiverStoreID'], '131386')
        self.assertEqual(sent['ReceiverName'], '王經理')
        self.assertEqual(sent['ReceiverCellPhone'], '0922333444')
        self.assertEqual(sent['SenderName'], '林小美')
        self.assertEqual(sent['SenderCellPhone'], '0911222333')
        self.assertNotIn('AllPayLogisticsID', sent)

        return_request = ReturnRequest.objects.get(order=order)
        self.assertEqual(return_request.return_method, 'cvs')
        self.assertEqual(return_request.return_logistics_id, '3300001')
        self.assertIsNone(return_request.return_logistics_error)

    def test_cvs_return_without_vendor_store_records_error(self):
        order = self._order('CVS')
        fake_urlopen = _urlopen_returning(self.C2C_OK)
        with patch('api.views.shipping.urlopen', fake_urlopen):
            self._apply_return(order)
        fake_urlopen.assert_not_called()
        return_request = ReturnRequest.objects.get(order=order)
        self.assertIn('退貨門市', return_request.return_logistics_error)

    def test_return_callback_matches_c2c_logistics_id(self):
        from api.views.shipping import ecpay_return_logistics_status_callback, generate_ecpay_check_mac_value
        self._set_return_store()
        order = self._order('CVS')
        with patch('api.views.shipping.urlopen', _urlopen_returning(self.C2C_OK)):
            self._apply_return(order)
        payload = {'AllPayLogisticsID': '3300001', 'RtnCode': '2068', 'MerchantID': '2000132'}
        payload['CheckMacValue'] = generate_ecpay_check_mac_value(payload)
        res = ecpay_return_logistics_status_callback(self.factory.post('/', payload))
        self.assertEqual(res.content, b'1|OK')
        self.assertEqual(ReturnRequest.objects.get(order=order).status, 'returning')

    def test_logistics_failure_keeps_return_and_records_error(self):
        order = self._order('HOME')
        with patch('api.views.shipping.urlopen', _urlopen_returning('0|系統忙碌')):
            res = self._apply_return(order)
        self.assertEqual(res.status_code, 201)
        return_request = ReturnRequest.objects.get(order=order)
        self.assertEqual(return_request.status, 'approved')
        self.assertIn('系統忙碌', return_request.return_logistics_error)

        res = admin_support_dashboard(self.factory.get('/', {'Admin_id': self.support.admin_id}))
        self.assertEqual(res.data['counts']['logistics_errors'], 1)

    # ---- 2. 誰確認收貨 ----

    def _home_return(self):
        order = self._order('HOME')
        with patch('api.views.shipping.urlopen', _urlopen_returning('1|OK')):
            self._apply_return(order)
        return order, ReturnRequest.objects.get(order=order)

    def test_vendor_confirms_home_return(self):
        _order, return_request = self._home_return()
        res = self._post(vendor_return_confirm_received, {
            'vendor_id': self.vendor.vendor_id, 'return_id': str(return_request.return_id),
            'condition': 'problem', 'note': '外盒破損、少一瓶'})
        self.assertEqual(res.status_code, 200, res.data)
        return_request.refresh_from_db()
        self.assertEqual(return_request.status, 'received')
        self.assertEqual(return_request.received_by, 'vendor')
        self.assertEqual(return_request.received_condition, 'problem')

    def test_problem_report_requires_note(self):
        _order, return_request = self._home_return()
        res = self._post(vendor_return_confirm_received, {
            'vendor_id': self.vendor.vendor_id, 'return_id': str(return_request.return_id), 'condition': 'problem'})
        self.assertEqual(res.status_code, 400)

    def test_vendor_confirms_cvs_return_at_own_store(self):
        self._set_return_store()
        order = self._order('CVS')
        with patch('api.views.shipping.urlopen', _urlopen_returning(self.C2C_OK)):
            self._apply_return(order)
        return_request = ReturnRequest.objects.get(order=order)

        res = vendor_return_getlist(self.factory.get('/', {'vendor_id': self.vendor.vendor_id}))
        row = next(r for r in res.data if r['return_id'] == str(return_request.return_id))
        self.assertTrue(row['needs_vendor_confirmation'])

        res = self._post(vendor_return_confirm_received, {
            'vendor_id': self.vendor.vendor_id, 'return_id': str(return_request.return_id), 'condition': 'ok'})
        self.assertEqual(res.status_code, 200, res.data)
        return_request.refresh_from_db()
        self.assertEqual(return_request.received_by, 'vendor')

    # ---- 3. 退款 ----

    def _received_home_return(self):
        order, return_request = self._home_return()
        self._post(vendor_return_confirm_received, {
            'vendor_id': self.vendor.vendor_id, 'return_id': str(return_request.return_id), 'condition': 'ok'})
        return order, return_request

    def test_manual_refund_flow_and_accounting(self):
        order, return_request = self._received_home_return()
        res = self._post(admin_return_refund, {
            'Admin_id': self.support.admin_id, 'return_id': str(return_request.return_id)})
        self.assertEqual(res.status_code, 200, res.data)
        self.assertEqual(res.data['return']['status'], 'refunding')
        self.assertEqual(res.data['return']['refund_method'], 'manual')

        # 帳務：貨款還沒撥，直接扣成 0；退貨運費 100 + 金流手續費 2100 × 2.75% = 57.75
        receivable = VendorReceivable.objects.get(order=order)
        self.assertEqual(receivable.amount_due, Decimal('0.00'))
        fees = {a.adjustment_type: a.amount for a in VendorPayoutAdjustment.objects.filter(vendor=self.vendor)}
        self.assertEqual(fees, {'return_shipping_fee': Decimal('100.00'), 'payment_fee': Decimal('57.75')})
        payment = PaymentTransaction.objects.get(order=order)
        self.assertEqual(payment.status, PaymentTransaction.STATUS_REFUND_PENDING)

        res = self._post(admin_return_manual_refunded, {
            'Admin_id': self.support.admin_id, 'return_id': str(return_request.return_id),
            'ecpay_refund_trade_no': 'ECPAY-REFUND-01'})
        self.assertEqual(res.status_code, 200, res.data)
        self.assertEqual(res.data['return']['status'], 'refunded')
        payment.refresh_from_db()
        self.assertEqual(payment.status, PaymentTransaction.STATUS_REFUNDED)
        # 這張訂單沒有平台開的銷售發票，折讓會記下原因、不會讓退款失敗
        self.assertIn('沒有平台開立的銷售發票', res.data['return']['invoice_allowance_error'])

    @override_settings(ECPAY_AUTO_REFUND_ENABLED=True, ECPAY_ENV='production',
                       ECPAY_MERCHANT_ID='3000000', ECPAY_HASH_KEY='k' * 16, ECPAY_HASH_IV='i' * 16,
                       ECPAY_RETURN_URL='https://x', ECPAY_ORDER_RESULT_URL='https://x', ECPAY_CLIENT_BACK_URL='https://x')
    def test_auto_refund_and_invoice_allowance(self):
        order, return_request = self._received_home_return()
        Order.objects.filter(pk=order.pk).update(
            invoice_status='issued', invoice_number='AB12345678', invoice_date=timezone.now())
        with patch('payments.services._doaction', return_value=(True, '成功')), \
                patch('api.ecpay_invoice._call', return_value=(True, {'IA_Allow_No': '2026101800000001'}, 'OK')):
            res = self._post(admin_return_refund, {
                'Admin_id': self.support.admin_id, 'return_id': str(return_request.return_id)})
        self.assertEqual(res.status_code, 200, res.data)
        self.assertEqual(res.data['return']['status'], 'refunded')
        self.assertEqual(res.data['return']['refund_method'], 'auto')
        self.assertEqual(res.data['return']['invoice_allowance_no'], '2026101800000001')

    def test_reject_after_problem_report(self):
        _order, return_request = self._home_return()
        self._post(vendor_return_confirm_received, {
            'vendor_id': self.vendor.vendor_id, 'return_id': str(return_request.return_id),
            'condition': 'problem', 'note': '商品已使用過半'})
        res = self._post(admin_return_reject, {
            'Admin_id': self.support.admin_id, 'return_id': str(return_request.return_id), 'note': ''})
        self.assertEqual(res.status_code, 400)
        res = self._post(admin_return_reject, {
            'Admin_id': self.support.admin_id, 'return_id': str(return_request.return_id),
            'note': '商品已使用過半，不符合鑑賞期退貨'})
        self.assertEqual(res.status_code, 200, res.data)
        self.assertEqual(res.data['return']['status'], 'rejected')

    # ---- 4. 已列入月結單 → 下期扣回 + 手續費發票 ----

    def test_batched_receivable_is_clawed_back_next_period_with_fee_invoice(self):
        order, return_request = self._received_home_return()
        receivable = VendorReceivable.objects.get(order=order)
        old_batch = VendorPayoutBatch.objects.create(
            vendor=self.vendor, period_start=date(2026, 9, 1), period_end=date(2026, 9, 30),
            goods_amount=receivable.amount_due, amount_due=receivable.amount_due, status='paid',
        )
        VendorReceivable.objects.filter(pk=receivable.pk).update(payout_batch=old_batch, status='paid')

        self._post(admin_return_refund, {'Admin_id': self.support.admin_id, 'return_id': str(return_request.return_id)})
        clawback = VendorPayoutAdjustment.objects.get(adjustment_type='return_clawback')
        self.assertEqual(clawback.amount, Decimal('1200.00'))  # 2 件 × 成本價 600

        new_batch = VendorPayoutBatch.objects.create(
            vendor=self.vendor, period_start=date(2026, 10, 1), period_end=date(2026, 10, 31),
            goods_amount=Decimal('5000'), amount_due=Decimal('5000'), status='ready',
        )
        deducted = _apply_pending_adjustments(new_batch)
        self.assertEqual(deducted, Decimal('1357.75'))  # 1200 + 100 + 57.75
        new_batch.refresh_from_db()
        self.assertEqual(new_batch.amount_due, Decimal('3642.25'))

        from api.invoicing import issue_batch_fee_invoice
        with patch('api.ecpay_invoice._call', return_value=(True, {'InvoiceNumber': 'FE00000001'}, 'OK')) as call:
            fee_invoice = issue_batch_fee_invoice(new_batch)
        self.assertEqual(fee_invoice.status, 'issued')
        self.assertEqual(fee_invoice.total_amount, Decimal('157.75'))  # 只有手續費開發票，扣回貨款不算
        sent = call.call_args[0][1]
        self.assertEqual(sent['TotalAmount'], 158)
        self.assertEqual(sent['CustomerIdentifier'], '12345678')
        self.assertEqual(VendorFeeInvoice.objects.count(), 1)

    def test_adjustments_larger_than_payout_wait_for_next_period(self):
        VendorPayoutAdjustment.objects.create(vendor=self.vendor, adjustment_type='return_clawback', amount=Decimal('900'))
        batch = VendorPayoutBatch.objects.create(
            vendor=self.vendor, period_start=date(2026, 10, 1), period_end=date(2026, 10, 31),
            goods_amount=Decimal('500'), amount_due=Decimal('500'), status='ready',
        )
        self.assertEqual(_apply_pending_adjustments(batch), Decimal('0.00'))
        batch.refresh_from_db()
        self.assertEqual(batch.amount_due, Decimal('500.00'))
        self.assertIsNone(VendorPayoutAdjustment.objects.get().applied_batch)

    # ---- 5. 銷售發票 ----

    def test_sales_invoice_items_sum_to_order_total_and_issue(self):
        from api.ecpay_invoice import order_invoice_items
        from api.invoicing import issue_order_sales_invoice
        order = self._order('HOME')
        items = order_invoice_items(order)
        self.assertEqual(sum(row['amount'] for row in items), 2100)
        with patch('api.ecpay_invoice._call', return_value=(True, {'InvoiceNo': 'AB12345678', 'RandomNumber': '1234'}, 'OK')), \
                patch('api.emails.send_mail'):
            ok, _message = issue_order_sales_invoice(order.order_id)
        self.assertTrue(ok)
        order.refresh_from_db()
        self.assertEqual((order.invoice_status, order.invoice_number), ('issued', 'AB12345678'))

    # ---- 6. 權限與舊 API ----

    def test_permissions_and_retired_vendor_apis(self):
        _order, return_request = self._received_home_return()
        res = self._post(admin_return_refund, {
            'Admin_id': self.reviewer.admin_id, 'return_id': str(return_request.return_id)})
        self.assertEqual(res.status_code, 403)
        res = admin_list_returns(self.factory.get('/', {'Admin_id': self.support.admin_id}))
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.data['returns'][0]['vendor_name'], '測試廠商')

        for view in (vendor_return_review, vendor_return_process_refund):
            res = self._post(view, {'vendor_id': self.vendor.vendor_id, 'return_id': str(return_request.return_id)})
            self.assertEqual(res.status_code, 410)

    def test_vendor_sees_pending_and_applied_deductions(self):
        from api.views.vendor import get_vendor_receivables
        _order, return_request = self._received_home_return()
        self._post(admin_return_refund, {'Admin_id': self.support.admin_id, 'return_id': str(return_request.return_id)})

        res = get_vendor_receivables(self.factory.get('/', {'vendor_id': self.vendor.vendor_id}))
        pending = {row['type'] for row in res.data['pending_adjustments']}
        self.assertEqual(pending, {'return_shipping_fee', 'payment_fee'})

        batch = VendorPayoutBatch.objects.create(
            vendor=self.vendor, period_start=date(2026, 10, 1), period_end=date(2026, 10, 31),
            goods_amount=Decimal('5000'), amount_due=Decimal('5000'), status='ready',
        )
        _apply_pending_adjustments(batch)
        res = get_vendor_receivables(self.factory.get('/', {'vendor_id': self.vendor.vendor_id}))
        self.assertEqual(res.data['pending_adjustments'], [])
        self.assertEqual(len(res.data['batches'][0]['deductions']), 2)
