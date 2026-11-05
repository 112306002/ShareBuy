"""
驗證財務管理員（finance）撥款電子簽核：

1. 只有 finance / super_admin 能確認撥款；reviewer 會被 403 擋下。
2. 缺簽名、沒勾聲明、密碼錯誤都不能撥款，撥款狀態維持不變、不留簽核紀錄。
3. 簽核成功時撥款狀態跟 PayoutSignature 一起寫入，record_hash 驗證通過，
   操作紀錄（AdminAuditLogs）帶有簽核編號。
4. 直接改資料庫內容後 hash 驗證會失敗；紀錄本身不能透過 ORM 修改或刪除。
5. 簽名圖存在 R2（測試用記憶體假 R2），資料庫只有 key 跟 SHA-256；
   R2 上的圖被換掉會驗出來，R2 上傳失敗時撥款不會被改。
6. 簽核紀錄查詢 API；treasurer 角色已併入 finance，不能再建立。
"""
import base64
import io
from datetime import date
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth.hashers import make_password
from django.test import TestCase, RequestFactory
from PIL import Image

from api.models import (
    Admins, AdminAuditLogs, KOC, Payouts, PayoutSignature, User, Vendor, VendorPayoutBatch,
)
from api.payout_signature import load_signature_image, verify_payout_signature
from api.views.platform import (
    admin_confirm_koc_payout,
    admin_confirm_vendor_payout_batch,
    admin_create_account,
    admin_get_payout_signature,
    admin_list_payout_signatures,
)

PASSWORD = 'Finance#2026'


def _signature_png():
    buf = io.BytesIO()
    Image.new('RGBA', (40, 20), (0, 0, 0, 255)).save(buf, format='PNG')
    return 'data:image/png;base64,' + base64.b64encode(buf.getvalue()).decode()


class PayoutSignatureTest(TestCase):
    def setUp(self):
        self.factory = RequestFactory()

        # 假 R2：object key -> bytes
        self.r2 = {}

        def fake_upload(data, key, content_type):
            self.r2[key] = data
            return key

        for name, fake in (
            ('upload_private_bytes', fake_upload),
            ('download_private_bytes', lambda key: self.r2[key]),
        ):
            patcher = patch(f'api.payout_signature.{name}', side_effect=fake)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.finance = Admins.objects.create(
            name='財務小明', email='finance@test.com', password=make_password(PASSWORD),
            role='finance', status='active',
        )
        self.reviewer = Admins.objects.create(
            name='審核小華', email='reviewer@test.com', password=make_password(PASSWORD),
            role='reviewer', status='active',
        )
        self.super_admin = Admins.objects.create(
            name='超管', email='super@test.com', password=make_password(PASSWORD),
            role='super_admin', status='active',
        )
        self.koc_user = User.objects.create(
            role='1', name='王小美', display_name='小美', email='koc@test.com',
            password='x', phone='0911111111',
        )
        self.koc = KOC.objects.create(
            koc_id='KOC001', user=self.koc_user, bank_number='812', bank_account='1234567890',
        )
        self.payout = Payouts.objects.create(
            koc=self.koc_user, amount=1500, payout_date=date(2026, 10, 1), status='pending',
        )
        self.vendor = Vendor.objects.create(
            vendor_id='V00001', company_name='測試廠商', contact_name='聯絡人',
            email='v1@test.com', password='x', tax_id='12345678', status='approved',
        )
        self.batch = VendorPayoutBatch.objects.create(
            vendor=self.vendor, period_start=date(2026, 9, 1), period_end=date(2026, 9, 30),
            goods_amount=Decimal('9800.00'), shipping_amount=Decimal('200.00'),
            amount_due=Decimal('10000.00'), status='ready',
            destination_bank_code='004', destination_account_last5='45678',
            destination_account_name='測試廠商有限公司',
        )

    def _post(self, view, data):
        request = self.factory.post(
            '/', data, content_type='application/json',
            HTTP_USER_AGENT='pytest-agent', REMOTE_ADDR='10.0.0.8',
        )
        return view(request)

    def _get(self, view, params):
        return view(self.factory.get('/', params))

    def _signed(self, admin, **extra):
        return {
            'Admin_id': admin.admin_id,
            'Password': PASSWORD,
            'Agree': True,
            'Signature_image': _signature_png(),
            **extra,
        }

    # ---- 權限 ----

    def test_reviewer_cannot_confirm_payouts(self):
        res = self._post(admin_confirm_koc_payout, self._signed(
            self.reviewer, payout_id=self.payout.payout_id, status='completed'))
        self.assertEqual(res.status_code, 403)
        res = self._post(admin_confirm_vendor_payout_batch, self._signed(
            self.reviewer, batch_id=self.batch.batch_id, status='completed'))
        self.assertEqual(res.status_code, 403)

        self.payout.refresh_from_db()
        self.batch.refresh_from_db()
        self.assertEqual(self.payout.status, 'pending')
        self.assertEqual(self.batch.status, 'ready')
        self.assertFalse(PayoutSignature.objects.exists())

    def test_signature_inputs_are_required(self):
        base = {'payout_id': self.payout.payout_id, 'status': 'completed'}
        cases = [
            ({'Signature_image': ''}, 400),
            ({'Agree': False}, 400),
            ({'Password': ''}, 400),
            ({'Password': 'wrong-password'}, 403),
            ({'Signature_image': 'data:image/png;base64,bm90LWEtcG5n'}, 400),
        ]
        for override, expected in cases:
            data = {**self._signed(self.finance, **base), **override}
            res = self._post(admin_confirm_koc_payout, data)
            self.assertEqual(res.status_code, expected, override)

        self.payout.refresh_from_db()
        self.assertEqual(self.payout.status, 'pending')
        self.assertFalse(PayoutSignature.objects.exists())

    # ---- 簽核成功 ----

    def test_koc_payout_signature_records_payout_snapshot_account(self):
        # KOC 之後改個人資料，簽核要記的還是這筆撥款實際要匯的帳戶
        Payouts.objects.filter(pk=self.payout.pk).update(bank_code='013', bank_account='55544433322211')
        res = self._post(admin_confirm_koc_payout, self._signed(
            self.finance, payout_id=self.payout.payout_id, status='completed'))
        self.assertEqual(res.status_code, 200, res.data)
        sig = PayoutSignature.objects.get(signature_id=res.data['signature_id'])
        self.assertEqual(sig.payload['bank_number'], '013')
        self.assertEqual(sig.payload['bank_account_last5'], '22211')

    def test_finance_signs_koc_payout(self):
        res = self._post(admin_confirm_koc_payout, self._signed(
            self.finance, payout_id=self.payout.payout_id, status='completed'))
        self.assertEqual(res.status_code, 200, res.data)

        self.payout.refresh_from_db()
        self.assertEqual(self.payout.status, 'completed')

        sig = PayoutSignature.objects.get(signature_id=res.data['signature_id'])
        self.assertEqual(sig.payout_type, 'koc_payout')
        self.assertEqual(sig.payout_ref_id, str(self.payout.payout_id))
        self.assertEqual(sig.action, 'completed')
        self.assertEqual(sig.amount, Decimal('1500.00'))
        self.assertEqual(sig.signer_name, '財務小明')
        self.assertEqual(sig.signer_role, 'finance')
        self.assertEqual(sig.payload['bank_account_last5'], '67890')
        self.assertNotIn('bank_account', sig.payload)
        self.assertEqual(sig.ip_address, '10.0.0.8')
        self.assertEqual(sig.user_agent, 'pytest-agent')
        self.assertIn('NT$ 1500.00', sig.statement)
        self.assertIn('以財務管理員身分', sig.statement)
        self.assertTrue(verify_payout_signature(sig))

        # 圖檔在 R2，資料庫只存 key 跟 SHA-256
        self.assertTrue(sig.signature_image_key.startswith(
            f'payout-signatures/koc_payout/{self.payout.payout_id}/'))
        self.assertIn(sig.signature_image_key, self.r2)
        image, image_valid = load_signature_image(sig)
        self.assertTrue(image.startswith('data:image/png;base64,'))
        self.assertTrue(image_valid)

        log = AdminAuditLogs.objects.get(action_type='confirm_koc_payout_completed')
        self.assertIn(f'電子簽核 #{sig.signature_id}', log.action_reason)

        # 同一筆不能再簽第二次
        res = self._post(admin_confirm_koc_payout, self._signed(
            self.finance, payout_id=self.payout.payout_id, status='failed'))
        self.assertEqual(res.status_code, 400)
        self.assertEqual(PayoutSignature.objects.count(), 1)

    def test_super_admin_signs_with_own_role_in_statement(self):
        res = self._post(admin_confirm_koc_payout, self._signed(
            self.super_admin, payout_id=self.payout.payout_id, status='completed'))
        self.assertEqual(res.status_code, 200, res.data)
        sig = PayoutSignature.objects.get(signature_id=res.data['signature_id'])
        self.assertEqual(sig.signer_role, 'super_admin')
        self.assertIn('以超級管理員身分', sig.statement)

    def test_finance_signs_vendor_payout_batch(self):
        res = self._post(admin_confirm_vendor_payout_batch, self._signed(
            self.finance, batch_id=self.batch.batch_id, status='completed',
            transaction_reference='BANK-001'))
        self.assertEqual(res.status_code, 200, res.data)

        self.batch.refresh_from_db()
        self.assertEqual(self.batch.status, 'paid')
        self.assertEqual(self.batch.confirmed_by, self.finance)

        sig = PayoutSignature.objects.get(signature_id=res.data['signature_id'])
        self.assertEqual(sig.payout_type, 'vendor_payout_batch')
        self.assertEqual(sig.payee_name, '測試廠商')
        self.assertEqual(sig.payload['transaction_reference'], 'BANK-001')
        self.assertEqual(sig.payload['destination_account_last5'], '45678')
        self.assertEqual(sig.payload['previous_status'], 'ready')
        self.assertTrue(verify_payout_signature(sig))

    # ---- 防竄改 ----

    def test_tampering_is_detected_and_record_is_immutable(self):
        res = self._post(admin_confirm_koc_payout, self._signed(
            self.finance, payout_id=self.payout.payout_id, status='completed'))
        sig_id = res.data['signature_id']

        sig = PayoutSignature.objects.get(signature_id=sig_id)
        sig.amount = Decimal('99999.00')
        with self.assertRaises(ValueError):
            sig.save()
        with self.assertRaises(ValueError):
            sig.delete()

        # 繞過 ORM 直接改資料庫，hash 驗證要能抓出來
        PayoutSignature.objects.filter(signature_id=sig_id).update(amount=Decimal('99999.00'))
        self.assertFalse(verify_payout_signature(PayoutSignature.objects.get(signature_id=sig_id)))

    def test_swapped_image_in_r2_is_detected(self):
        res = self._post(admin_confirm_koc_payout, self._signed(
            self.finance, payout_id=self.payout.payout_id, status='completed'))
        sig = PayoutSignature.objects.get(signature_id=res.data['signature_id'])

        buf = io.BytesIO()
        Image.new('RGBA', (40, 20), (255, 0, 0, 255)).save(buf, format='PNG')
        self.r2[sig.signature_image_key] = buf.getvalue()

        res = self._get(admin_get_payout_signature, {
            'Admin_id': self.finance.admin_id, 'signature_id': sig.signature_id})
        self.assertFalse(res.data['signature']['Image_valid'])
        self.assertFalse(res.data['signature']['Is_valid'])

    def test_r2_upload_failure_leaves_payout_untouched(self):
        with patch('api.payout_signature.upload_private_bytes', side_effect=RuntimeError('R2 down')):
            res = self._post(admin_confirm_koc_payout, self._signed(
                self.finance, payout_id=self.payout.payout_id, status='completed'))
            self.assertEqual(res.status_code, 502)
            res = self._post(admin_confirm_vendor_payout_batch, self._signed(
                self.finance, batch_id=self.batch.batch_id, status='completed'))
            self.assertEqual(res.status_code, 502)

        self.payout.refresh_from_db()
        self.batch.refresh_from_db()
        self.assertEqual(self.payout.status, 'pending')
        self.assertEqual(self.batch.status, 'ready')
        self.assertFalse(PayoutSignature.objects.exists())

    # ---- 查詢 API ----

    def test_list_and_detail_endpoints(self):
        res = self._post(admin_confirm_koc_payout, self._signed(
            self.finance, payout_id=self.payout.payout_id, status='completed'))
        sig_id = res.data['signature_id']

        res = self._get(admin_list_payout_signatures, {'Admin_id': self.super_admin.admin_id})
        self.assertEqual(res.status_code, 200)
        self.assertEqual(len(res.data['signatures']), 1)
        row = res.data['signatures'][0]
        self.assertTrue(row['Is_valid'])
        self.assertNotIn('Signature_image', row)

        res = self._get(admin_get_payout_signature, {
            'Admin_id': self.finance.admin_id, 'signature_id': sig_id})
        self.assertEqual(res.status_code, 200)
        self.assertTrue(res.data['signature']['Signature_image'].startswith('data:image/png;base64,'))
        self.assertTrue(res.data['signature']['Image_valid'])
        self.assertTrue(res.data['signature']['Is_valid'])
        self.assertNotIn('Signature_image_key', res.data['signature'])

        res = self._get(admin_list_payout_signatures, {'Admin_id': self.reviewer.admin_id})
        self.assertEqual(res.status_code, 403)

    def test_treasurer_role_is_no_longer_accepted(self):
        res = self._post(admin_create_account, {
            'Admin_id': self.super_admin.admin_id, 'Name': '新金流', 'Email': 'new-t@test.com',
            'Password': 'abcd1234', 'Role': 'treasurer',
        })
        self.assertEqual(res.status_code, 400)
        self.assertFalse(Admins.objects.filter(email='new-t@test.com').exists())
