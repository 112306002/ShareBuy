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
    KOC, Address, Admins, Application, CampaignProduct, Campaigns, CouponNew, Earnings, KOCMissionNew, KocWallet,
    Order, OrderItem, Product, ReturnRequest, ShipmentInfo, User, Vendor,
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
from api.test_auth_helpers import auth_header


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
        }, content_type='application/json', **auth_header(self.consumer))
        return create_return_request(request)

    def _post(self, view, data, as_user=None):
        # 消費者端 API 用登入 token 認人（直接呼叫 view 不經過 middleware，標頭由 current_user_id 解）
        return view(self.factory.post('/', data, content_type='application/json',
                                      **auth_header(as_user or self.consumer)))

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

    def _koc_mission_on(self, order, stage='promoting'):
        """消費者本人是 KOC，用這筆訂單申請了活動任務，任務已經帶來兩筆分潤。"""
        koc = KOC.objects.create(user=self.consumer, approval_status='approved')
        now = timezone.now()
        campaign = Campaigns.objects.create(
            vendor=self.vendor, name='防曬乳推廣', budget=1000, reward_type='cash',
            start_date=now - timedelta(days=5), end_date=now + timedelta(days=30),
        )
        CampaignProduct.objects.create(campaign=campaign, product=self.product)
        application = Application.objects.create(koc=koc, order=order, campaign=campaign, status='approved')
        mission = KOCMissionNew.objects.create(application=application, koc=koc, stage=stage)
        CouponNew.objects.create(kocmission=mission, promotion_code='SUN01', status='active')
        KocWallet.objects.create(koc=koc, balance_available=120)
        withdrawable = Earnings.objects.create(user=self.consumer, kocmission=mission, amount=120, status='withdrawable')
        transferred = Earnings.objects.create(user=self.consumer, kocmission=mission, amount=80, status='transferred')
        return koc, application, mission, withdrawable, transferred

    def test_koc_return_closes_mission_and_claws_back_commission(self):
        order, return_request = self._received_home_return()
        koc, application, mission, withdrawable, transferred = self._koc_mission_on(order)
        # 用同一筆訂單申請、還沒審核的另一個活動，也要一起關掉
        other_campaign = Campaigns.objects.create(
            vendor=self.vendor, name='第二檔', budget=1000, reward_type='cash',
            start_date=timezone.now(), end_date=timezone.now() + timedelta(days=30),
        )
        CampaignProduct.objects.create(campaign=other_campaign, product=self.product)
        pending_application = Application.objects.create(
            koc=koc, order=order, campaign=other_campaign, status='pending')

        res = self._post(admin_return_refund, {
            'Admin_id': self.support.admin_id, 'return_id': str(return_request.return_id)})
        self.assertEqual(res.status_code, 200, res.data)

        mission.refresh_from_db()
        self.assertEqual((mission.stage, mission.end_reason), ('completed', 'koc_returned'))
        self.assertEqual(CouponNew.objects.get(kocmission=mission).status, 'inactive')
        pending_application.refresh_from_db()
        self.assertEqual(pending_application.status, 'rejected')

        # 還沒轉帳的分潤取消並從錢包扣掉；已轉帳的不動，留給財務人工處理
        withdrawable.refresh_from_db()
        self.assertEqual(withdrawable.status, 'cancelled')
        self.assertEqual(withdrawable.cancelled_by_return_request_id, return_request.return_id)
        self.assertEqual(KocWallet.objects.get(koc=koc).balance_available, 0)
        transferred.refresh_from_db()
        self.assertEqual(transferred.status, 'transferred')

    def test_rejected_koc_return_keeps_mission(self):
        order, return_request = self._received_home_return()
        _koc, _application, mission, withdrawable, _transferred = self._koc_mission_on(order)

        res = self._post(admin_return_reject, {
            'Admin_id': self.support.admin_id, 'return_id': str(return_request.return_id), 'note': '超過鑑賞期'})
        self.assertEqual(res.status_code, 200, res.data)

        mission.refresh_from_db()
        self.assertEqual(mission.stage, 'promoting')
        withdrawable.refresh_from_db()
        self.assertEqual(withdrawable.status, 'withdrawable')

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
                patch('api.emails.send_branded_mail'):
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

    # ---- 7. 重複退款、重複退貨 ----

    def test_refund_interrupted_after_accounting_cannot_be_refunded_again(self):
        order, return_request = self._received_home_return()
        with patch('payments.services.refund_payment', side_effect=RuntimeError('連線中斷')):
            with self.assertRaises(RuntimeError):
                self._post(admin_return_refund, {
                    'Admin_id': self.support.admin_id, 'return_id': str(return_request.return_id)})

        # 帳務做完後就離開 received，中斷的這筆停在待人工退款
        return_request.refresh_from_db()
        self.assertEqual(return_request.status, 'refunding')
        self.assertEqual(return_request.refund_method, 'manual')
        fee_count = VendorPayoutAdjustment.objects.filter(vendor=self.vendor).count()

        res = self._post(admin_return_refund, {
            'Admin_id': self.support.admin_id, 'return_id': str(return_request.return_id)})
        self.assertEqual(res.status_code, 400)
        self.assertEqual(VendorPayoutAdjustment.objects.filter(vendor=self.vendor).count(), fee_count)

    def _apply_item_return(self, order, quantity):
        item = OrderItem.objects.get(order=order)
        with patch('api.views.shipping.urlopen', _urlopen_returning('1|OK')):
            return self._post(create_return_request, {
                'Order_id': str(order.order_id), 'User_id': self.consumer.user_id, 'reason': 'no_longer_needed',
                'Order_item_id': item.order_item_id, 'quantity': quantity,
            })

    def test_refunded_item_quantity_cannot_be_returned_again(self):
        order = self._order('HOME')
        res = self._apply_item_return(order, 1)
        self.assertEqual(res.status_code, 201, res.data)
        ReturnRequest.objects.filter(return_id=res.data['return_id']).update(status='refunded')

        # 買 2 件、已退 1 件：只能再退 1 件，也不能改成整張退貨
        res = self._apply_item_return(order, 2)
        self.assertEqual(res.status_code, 400)
        self.assertIn('1 到 1', res.data['err'])
        with patch('api.views.shipping.urlopen', _urlopen_returning('1|OK')):
            res = self._apply_return(order)
        self.assertEqual(res.status_code, 400)
        self.assertIn('無法整張退貨', res.data['err'])

        res = self._apply_item_return(order, 1)
        self.assertEqual(res.status_code, 201, res.data)
        ReturnRequest.objects.filter(return_id=res.data['return_id']).update(status='refunded')

        res = self._apply_item_return(order, 1)
        self.assertEqual(res.status_code, 400)
        self.assertIn('已全部退款完成', res.data['err'])

    def test_item_refund_uses_paid_subtotal_without_shipping(self):
        # 原價 1000 × 2，優惠碼折扣後實付 1800，加運費 100 = 2100
        order = self._order('HOME')
        OrderItem.objects.filter(order=order).update(subtotal=Decimal('1800'))
        Order.objects.filter(pk=order.pk).update(total_amount=Decimal('1900'))

        res = self._apply_item_return(order, 1)
        self.assertEqual(res.status_code, 201, res.data)
        self.assertEqual(Decimal(res.data['requested_amount']), Decimal('900.00'))

    def test_item_refund_last_unit_absorbs_rounding(self):
        order = self._order('HOME')
        OrderItem.objects.filter(order=order).update(quantity=3, subtotal=Decimal('1000'))

        amounts = []
        for _ in range(3):
            res = self._apply_item_return(order, 1)
            self.assertEqual(res.status_code, 201, res.data)
            amounts.append(Decimal(res.data['requested_amount']))
            ReturnRequest.objects.filter(return_id=res.data['return_id']).update(status='refunded')
        self.assertEqual(amounts, [Decimal('333.33'), Decimal('333.33'), Decimal('333.34')])
        self.assertEqual(sum(amounts), Decimal('1000'))

    # ---- 8. 取消退貨、逾期自動取消 ----

    def _cancel(self, return_request):
        from api.views.consumer import cancel_return_request
        return self._post(cancel_return_request, {
            'Return_id': str(return_request.return_id), 'User_id': self.consumer.user_id})

    def test_consumer_cancels_before_shipping_and_can_reapply(self):
        from api.views.constants import has_unresolved_return_request
        order, return_request = self._home_return()
        res = self._cancel(return_request)
        self.assertEqual(res.status_code, 200, res.data)
        return_request.refresh_from_db()
        self.assertEqual((return_request.status, return_request.cancelled_by), ('cancelled', 'consumer'))
        self.assertFalse(has_unresolved_return_request(order))

        res = vendor_return_getlist(self.factory.get('/', {'vendor_id': self.vendor.vendor_id}))
        self.assertFalse(res.data[0]['needs_vendor_confirmation'])

        with patch('api.views.shipping.urlopen', _urlopen_returning('1|OK')):
            res = self._apply_return(order)
        self.assertEqual(res.status_code, 201, res.data)

    def test_cannot_cancel_after_shipped_or_by_other_user(self):
        _order, return_request = self._home_return()
        other = User.objects.create(role='consumer', name='別人', email='o@ret.test', password='x')
        from api.views.consumer import cancel_return_request
        res = self._post(cancel_return_request, {'Return_id': str(return_request.return_id), 'User_id': other.user_id},
                         as_user=other)
        self.assertIn(res.status_code, (403, 404))

        ReturnRequest.objects.filter(pk=return_request.pk).update(status='returning')
        res = self._cancel(return_request)
        self.assertEqual(res.status_code, 400)
        return_request.refresh_from_db()
        self.assertEqual(return_request.status, 'returning')

    def test_expired_shipments_are_auto_cancelled(self):
        from django.core.management import call_command
        self._set_return_store()
        home_order, home_return = self._home_return()
        cvs_order = self._order('CVS')
        with patch('api.views.shipping.urlopen', _urlopen_returning(self.C2C_OK)):
            self._apply_return(cvs_order)
        cvs_return = ReturnRequest.objects.get(order=cvs_order)
        shipped_order = self._order('HOME')
        with patch('api.views.shipping.urlopen', _urlopen_returning('1|OK')):
            self._apply_return(shipped_order)
        shipped_return = ReturnRequest.objects.get(order=shipped_order)

        past = timezone.now() - timedelta(hours=1)
        ReturnRequest.objects.update(return_ship_deadline=past)
        ReturnRequest.objects.filter(pk=shipped_return.pk).update(status='returning')

        # 7-ELEVEN 退貨取消前會查綠界：這裡模擬查到還沒寄出（訂單處理中）
        with patch('api.views.shipping.query_ecpay_logistics_status_raw',
                   return_value={'LogisticsStatus': '300', 'LogisticsStatusName': '訂單處理中'}):
            call_command('expire_return_shipments', stdout=MagicMock())

        for r in (home_return, cvs_return):
            r.refresh_from_db()
            self.assertEqual((r.status, r.cancelled_by, r.return_ship_expired), ('cancelled', 'system', True))
        shipped_return.refresh_from_db()
        self.assertEqual(shipped_return.status, 'returning')

    # ---- 9. 廠商回報商品有問題 → 通知客服 ----

    def test_problem_report_emails_support_and_shows_on_dashboard(self):
        from django.core import mail
        _order, return_request = self._home_return()
        res = self._post(vendor_return_confirm_received, {
            'vendor_id': self.vendor.vendor_id, 'return_id': str(return_request.return_id),
            'condition': 'problem', 'note': '少一瓶', 'photo_urls': ['https://cdn.test/a.png']})
        self.assertEqual(res.status_code, 200, res.data)

        # 只寄給客服（support／super_admin），審核員不會收到
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ['support@ret.test'])
        self.assertIn('少一瓶', mail.outbox[0].body)

        res = admin_support_dashboard(self.factory.get('/', {'Admin_id': self.support.admin_id}))
        self.assertEqual(res.data['counts']['problem_reports'], 1)
        res = admin_list_returns(self.factory.get('/', {'Admin_id': self.support.admin_id, 'condition': 'problem'}))
        self.assertEqual([r['return_id'] for r in res.data['returns']], [str(return_request.return_id)])

    def test_ok_report_does_not_email_support(self):
        from django.core import mail
        self._received_home_return()
        self.assertEqual(len(mail.outbox), 0)

    # ---- 10. 部分退款不會把付款紀錄標成已全額退款 ----

    def _refund_item_return(self, order, quantity):
        res = self._apply_item_return(order, quantity)
        self.assertEqual(res.status_code, 201, res.data)
        return_id = res.data['return_id']
        self._post(vendor_return_confirm_received, {
            'vendor_id': self.vendor.vendor_id, 'return_id': return_id, 'condition': 'ok'})
        res = self._post(admin_return_refund, {'Admin_id': self.support.admin_id, 'return_id': return_id})
        self.assertEqual(res.data['return']['status'], 'refunding', res.data)
        res = self._post(admin_return_manual_refunded, {
            'Admin_id': self.support.admin_id, 'return_id': return_id, 'ecpay_refund_trade_no': f'R-{return_id[:8]}'})
        self.assertEqual(res.status_code, 200, res.data)

    def test_partial_refunds_accumulate_on_payment(self):
        order = self._order('HOME')  # 1000 × 2 + 運費 100 = 2100
        payment = PaymentTransaction.objects.get(order=order)

        self._refund_item_return(order, 1)
        payment.refresh_from_db()
        self.assertEqual(payment.status, PaymentTransaction.STATUS_PARTIALLY_REFUNDED)
        self.assertEqual(payment.refunded_amount, Decimal('1000.00'))

        # 單品項退貨不退運費，兩件都退完累計 2000 < 2100，仍是部分退款
        self._refund_item_return(order, 1)
        payment.refresh_from_db()
        self.assertEqual(payment.status, PaymentTransaction.STATUS_PARTIALLY_REFUNDED)
        self.assertEqual(payment.refunded_amount, Decimal('2000.00'))

    def test_full_refund_marks_payment_refunded(self):
        order, return_request = self._received_home_return()
        self._post(admin_return_refund, {'Admin_id': self.support.admin_id, 'return_id': str(return_request.return_id)})
        self._post(admin_return_manual_refunded, {
            'Admin_id': self.support.admin_id, 'return_id': str(return_request.return_id), 'ecpay_refund_trade_no': 'R-1'})
        payment = PaymentTransaction.objects.get(order=order)
        self.assertEqual((payment.status, payment.refunded_amount),
                         (PaymentTransaction.STATUS_REFUNDED, Decimal('2100.00')))

    def test_late_payment_callback_does_not_undo_refund(self):
        from payments.services import _apply_payment_result
        order = self._order('HOME')
        self._refund_item_return(order, 1)
        payment = PaymentTransaction.objects.get(order=order)
        _apply_payment_result(payment, ecpay_trade_no='x', raw_response={}, is_paid=True)
        payment.refresh_from_db()
        self.assertEqual(payment.status, PaymentTransaction.STATUS_PARTIALLY_REFUNDED)

    # ---- 11. 逆物流狀態代碼 ----

    def _return_callback(self, logistics_id, code, msg=''):
        from api.views.shipping import ecpay_return_logistics_status_callback, generate_ecpay_check_mac_value
        payload = {'AllPayLogisticsID': logistics_id, 'RtnCode': code, 'RtnMsg': msg, 'MerchantID': '2000132'}
        payload['CheckMacValue'] = generate_ecpay_check_mac_value(payload)
        res = ecpay_return_logistics_status_callback(self.factory.post('/', payload))
        self.assertEqual(res.content, b'1|OK')

    def test_home_return_callback_uses_status_codes(self):
        _order, return_request = self._home_return()
        # 退貨訂單處理中：還沒收件，不能當成已寄出
        self._return_callback('1234567', '325', '退貨訂單處理中')
        return_request.refresh_from_db()
        self.assertEqual(return_request.status, 'approved')
        # 黑貓到府沒收到件：記成逆物流異常
        self._return_callback('1234567', '7027', '無件可退')
        return_request.refresh_from_db()
        self.assertEqual(return_request.status, 'approved')
        self.assertIn('7027', return_request.return_logistics_error)
        res = admin_support_dashboard(self.factory.get('/', {'Admin_id': self.support.admin_id}))
        self.assertEqual(res.data['counts']['logistics_errors'], 1)
        # 轉運中（即集貨）：真的收件了
        self._return_callback('1234567', '3001', '轉運中(即集貨)')
        return_request.refresh_from_db()
        self.assertEqual((return_request.status, return_request.return_logistics_error), ('returning', None))
        self.assertEqual(return_request.return_logistics_status, '3001')

    def test_cvs_return_callback_records_lost_parcel_after_shipping(self):
        self._set_return_store()
        order = self._order('CVS')
        with patch('api.views.shipping.urlopen', _urlopen_returning(self.C2C_OK)):
            self._apply_return(order)
        self._return_callback('3300001', '2068', '賣家已到門市寄件')
        self._return_callback('3300001', '7018', '包裹遺失，進入賠償程序')
        return_request = ReturnRequest.objects.get(order=order)
        self.assertEqual(return_request.status, 'returning')
        self.assertIn('包裹遺失', return_request.return_logistics_error)

    def test_expire_queries_cvs_status_before_cancelling(self):
        from django.core.management import call_command
        self._set_return_store()
        order = self._order('CVS')
        with patch('api.views.shipping.urlopen', _urlopen_returning(self.C2C_OK)):
            self._apply_return(order)
        ReturnRequest.objects.update(return_ship_deadline=timezone.now() - timedelta(hours=1))

        # 消費者其實寄了、只是綠界通知沒送到：查到 2068 就改成退回中，不取消
        with patch('api.views.shipping.query_ecpay_logistics_status_raw',
                   return_value={'LogisticsStatus': '2068', 'LogisticsStatusName': '賣家已到門市寄件'}):
            call_command('expire_return_shipments', stdout=MagicMock())
        return_request = ReturnRequest.objects.get(order=order)
        self.assertEqual(return_request.status, 'returning')

    def test_vendor_can_confirm_after_wrong_auto_cancel(self):
        from django.core.management import call_command
        order, return_request = self._home_return()
        ReturnRequest.objects.update(return_ship_deadline=timezone.now() - timedelta(hours=1))
        call_command('expire_return_shipments', stdout=MagicMock())
        return_request.refresh_from_db()
        self.assertEqual((return_request.status, return_request.cancelled_by), ('cancelled', 'system'))

        res = vendor_return_getlist(self.factory.get('/', {'vendor_id': self.vendor.vendor_id}))
        self.assertTrue(res.data[0]['can_confirm_after_auto_cancel'])

        # 黑貓其實收件了：廠商收到後仍可確認收貨，退貨接著走退款
        res = self._post(vendor_return_confirm_received, {
            'vendor_id': self.vendor.vendor_id, 'return_id': str(return_request.return_id), 'condition': 'ok'})
        self.assertEqual(res.status_code, 200, res.data)
        return_request.refresh_from_db()
        self.assertEqual(return_request.status, 'received')

    def test_late_confirm_blocked_when_reapplied_or_too_old(self):
        from django.core.management import call_command
        order, return_request = self._home_return()
        ReturnRequest.objects.update(return_ship_deadline=timezone.now() - timedelta(hours=1))
        call_command('expire_return_shipments', stdout=MagicMock())

        # 消費者已重新申請：舊的那筆不能再確認
        with patch('api.views.shipping.urlopen', _urlopen_returning('1|OK')):
            self.assertEqual(self._apply_return(order).status_code, 201)
        res = self._post(vendor_return_confirm_received, {
            'vendor_id': self.vendor.vendor_id, 'return_id': str(return_request.return_id), 'condition': 'ok'})
        self.assertEqual(res.status_code, 400)

        ReturnRequest.objects.exclude(pk=return_request.pk).update(status='cancelled', cancelled_by='consumer')
        ReturnRequest.objects.filter(pk=return_request.pk).update(cancelled_at=timezone.now() - timedelta(days=8))
        res = self._post(vendor_return_confirm_received, {
            'vendor_id': self.vendor.vendor_id, 'return_id': str(return_request.return_id), 'condition': 'ok'})
        self.assertEqual(res.status_code, 400)

    # ---- 12. 廠商驗收期限（2 個工作天，逾期視為商品正常） ----

    def test_inspection_deadline_skips_weekends(self):
        from datetime import datetime
        from api.platform_returns import inspection_deadline_from
        tz = timezone.get_current_timezone()
        friday = timezone.make_aware(datetime(2026, 10, 16, 10, 0), tz)
        monday = timezone.make_aware(datetime(2026, 10, 19, 22, 0), tz)
        self.assertEqual(timezone.localtime(inspection_deadline_from(friday)).replace(tzinfo=None),
                         datetime(2026, 10, 20, 23, 59, 59))  # 週五送達 → 下週二
        self.assertEqual(timezone.localtime(inspection_deadline_from(monday)).replace(tzinfo=None),
                         datetime(2026, 10, 21, 23, 59, 59))  # 週一送達 → 週三

    def test_deadline_starts_when_delivered_and_overdue_is_auto_accepted(self):
        from django.core.management import call_command
        _order, return_request = self._home_return()
        self._return_callback('1234567', '3001', '轉運中(即集貨)')
        return_request.refresh_from_db()
        self.assertIsNone(return_request.vendor_inspection_deadline)  # 還在路上，不算

        self._return_callback('1234567', '3003', '配完')
        return_request.refresh_from_db()
        self.assertIsNotNone(return_request.vendor_inspection_deadline)
        res = vendor_return_getlist(self.factory.get('/', {'vendor_id': self.vendor.vendor_id}))
        self.assertIsNotNone(res.data[0]['vendor_inspection_deadline'])

        # 期限還沒到：排程不動
        call_command('expire_return_shipments', stdout=MagicMock())
        return_request.refresh_from_db()
        self.assertEqual(return_request.status, 'returning')

        ReturnRequest.objects.filter(pk=return_request.pk).update(
            vendor_inspection_deadline=timezone.now() - timedelta(minutes=1))
        call_command('expire_return_shipments', stdout=MagicMock())
        return_request.refresh_from_db()
        self.assertEqual((return_request.received_by, return_request.received_condition), ('system', 'ok'))
        # 直接進行退款：沒開綠界自動退款，停在待人工退款；帳務（扣貨款、手續費）已經做完
        self.assertEqual((return_request.status, return_request.refund_method), ('refunding', 'manual'))
        self.assertTrue(VendorPayoutAdjustment.objects.filter(return_request=return_request).exists())

    @override_settings(ECPAY_AUTO_REFUND_ENABLED=True, ECPAY_ENV='production',
                       ECPAY_MERCHANT_ID='3000000', ECPAY_HASH_KEY='k' * 16, ECPAY_HASH_IV='i' * 16,
                       ECPAY_RETURN_URL='https://x', ECPAY_ORDER_RESULT_URL='https://x', ECPAY_CLIENT_BACK_URL='https://x')
    def test_overdue_inspection_refunds_automatically_when_auto_refund_enabled(self):
        from django.core.management import call_command
        _order, return_request = self._home_return()
        self._return_callback('1234567', '3003', '配完')
        ReturnRequest.objects.filter(pk=return_request.pk).update(
            vendor_inspection_deadline=timezone.now() - timedelta(minutes=1))
        with patch('payments.services._doaction', return_value=(True, '成功')):
            call_command('expire_return_shipments', stdout=MagicMock())
        return_request.refresh_from_db()
        self.assertEqual((return_request.status, return_request.refund_method), ('refunded', 'auto'))

    def test_cvs_deadline_starts_when_vendor_picks_up(self):
        self._set_return_store()
        order = self._order('CVS')
        with patch('api.views.shipping.urlopen', _urlopen_returning(self.C2C_OK)):
            self._apply_return(order)
        self._return_callback('3300001', '2073', '包裹配達取件門市')
        return_request = ReturnRequest.objects.get(order=order)
        self.assertIsNone(return_request.vendor_inspection_deadline)  # 到門市但廠商還沒取件
        self._return_callback('3300001', '2067', '買家已到店取貨')
        return_request.refresh_from_db()
        self.assertIsNotNone(return_request.vendor_inspection_deadline)

    def test_vendor_confirming_before_deadline_is_not_overridden(self):
        from django.core.management import call_command
        _order, return_request = self._home_return()
        self._return_callback('1234567', '3003', '配完')
        self._post(vendor_return_confirm_received, {
            'vendor_id': self.vendor.vendor_id, 'return_id': str(return_request.return_id),
            'condition': 'problem', 'note': '缺件'})
        ReturnRequest.objects.filter(pk=return_request.pk).update(
            vendor_inspection_deadline=timezone.now() - timedelta(minutes=1))
        call_command('expire_return_shipments', stdout=MagicMock())
        return_request.refresh_from_db()
        self.assertEqual((return_request.received_by, return_request.received_condition), ('vendor', 'problem'))
