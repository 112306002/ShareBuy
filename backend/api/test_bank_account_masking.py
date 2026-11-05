import csv
from datetime import date
from decimal import Decimal
import io

from django.contrib.auth.hashers import make_password
from django.core.cache import cache
from django.test import TestCase

from api.auth_tokens import issue_admin_token, issue_user_token, issue_vendor_token
from api.bank_accounts import mask_bank_account
from api.models import KOC, AdminAuditLogs, Admins, Payouts, User, Vendor, VendorPayoutBatch

ACCOUNT = '00123456789012'
MASKED = '****89012'
NEW_ACCOUNT = '99988877766655'
PASSWORD = 'correct-password'


class MaskTests(TestCase):
    def test_keeps_last_five_digits(self):
        self.assertEqual(mask_bank_account(ACCOUNT), MASKED)

    def test_short_account_reveals_nothing(self):
        self.assertEqual(mask_bank_account('12345'), '****')

    def test_empty(self):
        self.assertEqual(mask_bank_account(''), '')


class VendorBankAccountTests(TestCase):
    def setUp(self):
        cache.clear()
        self.vendor = Vendor.objects.create(
            vendor_id='V00001', company_name='測試廠商', contact_name='聯絡人', email='v@test.com',
            password=make_password(PASSWORD), tax_id='12345678', status='approved',
            bank_code='822', bank_account=ACCOUNT, bank_account_name='測試戶名',
        )
        self.auth = {'HTTP_AUTHORIZATION': f'Bearer {issue_vendor_token(self.vendor)}'}

    def _update(self, **data):
        return self.client.post(
            '/api/vendor/profile/update', {'vendor_id': 'V00001', **data},
            content_type='application/json', **self.auth,
        )

    def _account(self):
        return Vendor.objects.get(pk='V00001').bank_account

    def test_profile_only_returns_masked_account(self):
        response = self.client.get('/api/vendor/profile/get', {'vendor_id': 'V00001'}, **self.auth)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['vendor']['bank_account_masked'], MASKED)
        self.assertNotIn(ACCOUNT, response.content.decode())

    def test_other_fields_save_without_password(self):
        response = self._update(contact_name='新聯絡人')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self._account(), ACCOUNT)

    def test_unchanged_bank_info_needs_no_password(self):
        self.assertEqual(self._update(bank_code='822', bank_account_name='測試戶名').status_code, 200)

    def test_change_without_password_is_rejected(self):
        self.assertEqual(self._update(bank_account=NEW_ACCOUNT).status_code, 400)
        self.assertEqual(self._account(), ACCOUNT)

    def test_change_with_wrong_password_is_rejected(self):
        self.assertEqual(self._update(bank_account=NEW_ACCOUNT, current_password='wrong').status_code, 401)
        self.assertEqual(self._account(), ACCOUNT)

    def test_change_with_correct_password_saves(self):
        self.assertEqual(self._update(bank_account=NEW_ACCOUNT, current_password=PASSWORD).status_code, 200)
        self.assertEqual(self._account(), NEW_ACCOUNT)

    def test_bank_code_and_name_changes_also_need_password(self):
        self.assertEqual(self._update(bank_code='013').status_code, 400)
        self.assertEqual(self._update(bank_account_name='別人').status_code, 400)

    def test_masked_text_cannot_be_saved_as_account(self):
        self.assertEqual(self._update(bank_account=MASKED, current_password=PASSWORD).status_code, 400)
        self.assertEqual(self._account(), ACCOUNT)

    def test_account_must_be_digits_only(self):
        self.assertEqual(self._update(bank_account='822-123456', current_password=PASSWORD).status_code, 400)
        self.assertEqual(self._account(), ACCOUNT)

    def test_bank_code_must_be_in_list(self):
        self.assertEqual(self._update(bank_code='999', current_password=PASSWORD).status_code, 400)
        self.assertEqual(Vendor.objects.get(pk='V00001').bank_code, '822')

    def test_listed_bank_code_saves(self):
        self.assertEqual(self._update(bank_code='824', current_password=PASSWORD).status_code, 200)
        self.assertEqual(Vendor.objects.get(pk='V00001').bank_code, '824')

    def test_stale_page_sending_blank_account_cannot_clear_it(self):
        self.assertEqual(self._update(bank_account='').status_code, 400)
        self.assertEqual(self._account(), ACCOUNT)

    def test_too_many_attempts_are_blocked_even_with_correct_password(self):
        for _ in range(10):
            self._update(bank_account=NEW_ACCOUNT, current_password='wrong')
        self.assertEqual(self._update(bank_account=NEW_ACCOUNT, current_password=PASSWORD).status_code, 429)
        self.assertEqual(self._account(), ACCOUNT)


class KocBankAccountTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user = User.objects.create(
            user_id='U_BANK', role='koc', name='本名', email='k@test.com', password=make_password(PASSWORD),
        )
        self.koc = KOC.objects.create(koc_id='K_BANK', user=self.user, bank_number='822', bank_account=ACCOUNT)
        self.auth = {'HTTP_AUTHORIZATION': f'Bearer {issue_user_token(self.user)}'}

    def _update(self, **data):
        return self.client.post(
            '/api/koc/profile/updateProfile', {'user_id': 'U_BANK', **data},
            content_type='application/json', **self.auth,
        )

    def test_profile_only_returns_masked_account(self):
        response = self.client.get('/api/koc/profile/getProfile', {'user_id': 'U_BANK'}, **self.auth)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['bank_account_masked'], MASKED)
        self.assertNotIn(ACCOUNT, response.content.decode())

    def test_other_fields_save_without_password(self):
        response = self._update(display_name='新暱稱')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(KOC.objects.get(pk='K_BANK').bank_account, ACCOUNT)

    def test_wrong_password_saves_nothing(self):
        response = self._update(display_name='新暱稱', bank_account=NEW_ACCOUNT, current_password='wrong')
        self.assertEqual(response.status_code, 401)
        self.assertEqual(KOC.objects.get(pk='K_BANK').bank_account, ACCOUNT)
        self.user.refresh_from_db()
        self.assertNotEqual(self.user.display_name, '新暱稱')

    def test_correct_password_saves(self):
        self.assertEqual(self._update(bank_account=NEW_ACCOUNT, current_password=PASSWORD).status_code, 200)
        self.assertEqual(KOC.objects.get(pk='K_BANK').bank_account, NEW_ACCOUNT)

    def test_bank_code_must_be_in_list(self):
        self.assertEqual(self._update(bank_number='999', current_password=PASSWORD).status_code, 400)
        self.assertEqual(KOC.objects.get(pk='K_BANK').bank_number, '822')

    def test_account_must_be_digits_only(self):
        self.assertEqual(self._update(bank_account='822-123456', current_password=PASSWORD).status_code, 400)
        self.assertEqual(KOC.objects.get(pk='K_BANK').bank_account, ACCOUNT)

    def test_bank_code_change_needs_password(self):
        self.assertEqual(self._update(bank_number='013').status_code, 400)


class PlatformPayoutBankAccountTests(TestCase):
    def setUp(self):
        user = User.objects.create(user_id='U_PAY', role='koc', name='本名', email='p@test.com')
        KOC.objects.create(koc_id='K_PAY', user=user, bank_number='822', bank_account=ACCOUNT)
        Payouts.objects.create(
            koc=user, amount=100, status='pending', payout_date='2026-11-01', bank_code='822', bank_account=ACCOUNT,
        )
        self.admin = Admins.objects.create(name='財務', email='f@test.com', password=make_password('x'), role='finance')
        self.auth = {'HTTP_AUTHORIZATION': f'Bearer {issue_admin_token(self.admin)}'}

    def test_list_is_masked(self):
        response = self.client.get('/api/platform/koc/payouts', {'status': 'pending', 'admin_id': self.admin.pk}, **self.auth)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.data[0]['Bank_display'], f'822 {MASKED}')
        self.assertNotIn(ACCOUNT, response.content.decode())

    def test_csv_has_full_account_and_leaves_audit_log(self):
        response = self.client.get(
            '/api/platform/payouts/export', {'type': 'koc', 'status': 'pending', 'admin_id': self.admin.pk}, **self.auth,
        )
        self.assertEqual(response.status_code, 200, response.content)
        rows = list(csv.DictReader(io.StringIO(response.content.decode('utf-8-sig'))))
        self.assertEqual(rows[0]['帳戶號碼'], ACCOUNT)
        log = AdminAuditLogs.objects.get(action_type='export_koc_payout_transfers')
        self.assertEqual(log.admin_id, self.admin)
        self.assertNotIn(ACCOUNT, log.action_reason)


class VendorPayoutExportTests(TestCase):
    def setUp(self):
        self.vendor = Vendor.objects.create(
            vendor_id='V00002', company_name='=惡意公式', contact_name='聯絡人', email='v2@test.com',
            password=make_password('x'), tax_id='87654321', status='approved',
            bank_code='822', bank_account=ACCOUNT, bank_account_name='測試戶名',
        )
        self.batch = VendorPayoutBatch.objects.create(
            vendor=self.vendor, period_start=date(2026, 9, 1), period_end=date(2026, 9, 30),
            goods_amount=Decimal('9800.00'), shipping_amount=Decimal('200.00'),
            amount_due=Decimal('10000.00'), status='ready',
            destination_bank_code='822', destination_account_last5=ACCOUNT[-5:],
            destination_account_name='測試戶名',
        )
        self.admin = Admins.objects.create(name='財務', email='f2@test.com', password=make_password('x'), role='finance')
        self.auth = {'HTTP_AUTHORIZATION': f'Bearer {issue_admin_token(self.admin)}'}

    def _export(self, **params):
        response = self.client.get(
            '/api/platform/payouts/export', {'type': 'vendor', 'admin_id': self.admin.pk, **params}, **self.auth,
        )
        self.assertEqual(response.status_code, 200, response.content)
        return list(csv.DictReader(io.StringIO(response.content.decode('utf-8-sig'))))

    def test_has_full_account_and_leaves_audit_log(self):
        rows = self._export()
        self.assertEqual(rows[0]['帳戶號碼'], ACCOUNT)
        self.assertEqual(rows[0]['金額'], '10000.00')
        self.assertEqual(rows[0]['帳戶檢核'], '一致')
        log = AdminAuditLogs.objects.get(action_type='export_vendor_payout_transfers')
        self.assertEqual(log.admin_id, self.admin)
        self.assertNotIn(ACCOUNT, log.action_reason)

    def test_only_ready_batches_by_default(self):
        VendorPayoutBatch.objects.filter(pk=self.batch.pk).update(status='paid')
        self.assertEqual(self._export(), [])

    def test_flags_account_changed_after_batch_created(self):
        self.vendor.bank_account = NEW_ACCOUNT
        self.vendor.save()
        rows = self._export()
        self.assertEqual(rows[0]['帳戶號碼'], NEW_ACCOUNT)
        self.assertIn('已變更', rows[0]['帳戶檢核'])

    def test_old_batch_with_four_digits_is_not_flagged(self):
        VendorPayoutBatch.objects.filter(pk=self.batch.pk).update(destination_account_last5=ACCOUNT[-4:])
        self.assertEqual(self._export()[0]['帳戶檢核'], '一致')

    def test_flags_missing_account(self):
        self.vendor.bank_account = ''
        self.vendor.save()
        self.assertEqual(self._export()[0]['帳戶檢核'], '未設定帳戶')

    def test_formula_in_name_is_neutralized(self):
        self.assertEqual(self._export()[0]['廠商名稱'], "'=惡意公式")

    def test_non_finance_admin_is_rejected(self):
        other = Admins.objects.create(name='客服', email='s2@test.com', password=make_password('x'), role='support')
        response = self.client.get(
            '/api/platform/payouts/export', {'type': 'vendor', 'admin_id': other.pk},
            HTTP_AUTHORIZATION=f'Bearer {issue_admin_token(other)}',
        )
        self.assertIn(response.status_code, (401, 403))
        self.assertFalse(AdminAuditLogs.objects.filter(action_type='export_vendor_payout_transfers').exists())
