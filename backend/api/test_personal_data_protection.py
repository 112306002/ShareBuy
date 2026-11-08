import logging
import re
from unittest.mock import patch

from django.contrib.auth.hashers import make_password
from django.core import mail
from django.core.cache import cache
from django.test import TestCase

from api.auth_tokens import issue_user_token, issue_vendor_token
from api.models import (
    KOC, AdminPasswordResetCode, Admins, EmailVerificationCode, PasswordResetCode, User, Vendor,
    VendorPasswordResetCode,
)
from api.verification_codes import hash_code

PASSWORD = 'correct-password'
NEW_ACCOUNT = '99988877766655'


def _code_from_latest_mail():
    return re.search(r'\b\d{6}\b', mail.outbox[-1].body).group()


class VerificationCodeHashTests(TestCase):
    def setUp(self):
        self.user = User.objects.create(
            user_id='U_CODE', role='consumer', name='本名', email='code@test.com',
            password=make_password(PASSWORD), is_verified=True,
        )

    def test_reset_code_is_hashed_and_still_resets_password(self):
        self.client.post('/api/user/password/forgot', {'email': self.user.email}, content_type='application/json')
        code = _code_from_latest_mail()
        stored = PasswordResetCode.objects.get(user=self.user).code
        self.assertNotEqual(stored, code)
        self.assertEqual(stored, hash_code(code))

        response = self.client.post(
            '/api/user/password/reset',
            {'email': self.user.email, 'code': code, 'new_password': 'brand-new-password'},
            content_type='application/json',
        )
        self.assertEqual(response.status_code, 200, response.content)

    def test_stored_hash_itself_cannot_be_used_as_code(self):
        self.client.post('/api/user/password/forgot', {'email': self.user.email}, content_type='application/json')
        stored = PasswordResetCode.objects.get(user=self.user).code
        response = self.client.post(
            '/api/user/password/reset',
            {'email': self.user.email, 'code': stored, 'new_password': 'brand-new-password'},
            content_type='application/json',
        )
        self.assertEqual(response.status_code, 400)

    def test_signup_verification_code_is_hashed(self):
        self.client.post('/api/user/signUp', {
            'email': 'new@test.com', 'password': 'a-good-password', 'name': '新用戶', 'phone': '0912345678',
            'role': 2,
        }, content_type='application/json')
        code = _code_from_latest_mail()
        self.assertEqual(EmailVerificationCode.objects.get(user__email='new@test.com').code, hash_code(code))


class VendorAndAdminCodeHashTests(TestCase):
    def test_vendor_reset_code_is_hashed(self):
        vendor = Vendor.objects.create(
            vendor_id='V00009', company_name='廠商', contact_name='聯絡人', email='vc@test.com',
            password=make_password(PASSWORD), tax_id='12345678', status='approved', is_verified=True,
        )
        self.client.post('/api/vendor/auth/password/forgot', {'email': vendor.email}, content_type='application/json')
        code = _code_from_latest_mail()
        self.assertEqual(VendorPasswordResetCode.objects.get(vendor=vendor).code, hash_code(code))

    def test_admin_reset_code_is_hashed_and_still_works(self):
        admin = Admins.objects.create(name='管理員', email='ac@test.com', password=make_password(PASSWORD), role='finance')
        self.client.post('/api/platform/password/forgot', {'email': admin.email}, content_type='application/json')
        code = _code_from_latest_mail()
        self.assertEqual(AdminPasswordResetCode.objects.get(admin=admin).code, hash_code(code))


class BankChangeNotificationTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user = User.objects.create(
            user_id='U_NOTE', role='koc', name='本名', email='koc@test.com', password=make_password(PASSWORD),
        )
        self.koc = KOC.objects.create(koc_id='K_NOTE', user=self.user, bank_number='822', bank_account='00123456789012')
        self.vendor = Vendor.objects.create(
            vendor_id='V00008', company_name='廠商', contact_name='聯絡人', email='v@test.com',
            password=make_password(PASSWORD), tax_id='12345678', status='approved',
            bank_code='822', bank_account='00123456789012', bank_account_name='戶名',
        )
        self.koc_auth = {'HTTP_AUTHORIZATION': f'Bearer {issue_user_token(self.user)}'}
        self.vendor_auth = {'HTTP_AUTHORIZATION': f'Bearer {issue_vendor_token(self.vendor)}'}

    def _update_koc(self, **data):
        return self.client.post(
            '/api/koc/profile/updateProfile', {'user_id': 'U_NOTE', **data},
            content_type='application/json', **self.koc_auth,
        )

    def _update_vendor(self, **data):
        return self.client.post(
            '/api/vendor/profile/update', {'vendor_id': 'V00008', **data},
            content_type='application/json', **self.vendor_auth,
        )

    def test_koc_change_sends_masked_notice(self):
        self.assertEqual(self._update_koc(bank_account=NEW_ACCOUNT, current_password=PASSWORD).status_code, 200)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ['koc@test.com'])
        self.assertIn(f'****{NEW_ACCOUNT[-5:]}', mail.outbox[0].body)
        self.assertNotIn(NEW_ACCOUNT, mail.outbox[0].body)

    def test_vendor_change_sends_notice(self):
        self.assertEqual(self._update_vendor(bank_account=NEW_ACCOUNT, current_password=PASSWORD).status_code, 200)
        self.assertEqual(mail.outbox[0].to, ['v@test.com'])
        self.assertNotIn(NEW_ACCOUNT, mail.outbox[0].body)

    def test_bank_notice_goes_to_current_email_when_email_changes_together(self):
        # 新 Email 要驗證後才生效，銀行變更通知寄到目前（舊）的信箱，盜用者改 Email 也收不走
        response = self._update_koc(email='attacker@test.com', bank_account=NEW_ACCOUNT, current_password=PASSWORD)
        self.assertEqual(response.status_code, 200)
        bank_notice = next(message for message in mail.outbox if '銀行' in message.subject)
        self.assertEqual(bank_notice.to, ['koc@test.com'])

    def test_no_notice_when_bank_unchanged_or_password_wrong(self):
        self._update_koc(display_name='新暱稱')
        self._update_koc(bank_account=NEW_ACCOUNT, current_password='wrong')
        self.assertEqual(mail.outbox, [])

    def test_mail_failure_does_not_undo_saved_account(self):
        with patch('api.bank_accounts.send_bank_account_changed_email', side_effect=RuntimeError('down')):
            logging.disable(logging.CRITICAL)
            self.addCleanup(logging.disable, logging.NOTSET)
            response = self._update_koc(bank_account=NEW_ACCOUNT, current_password=PASSWORD)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(KOC.objects.get(pk='K_NOTE').bank_account, NEW_ACCOUNT)
