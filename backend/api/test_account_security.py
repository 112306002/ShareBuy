import re
from datetime import timedelta

from django.contrib.auth.hashers import make_password
from django.core import mail
from django.core.cache import cache
from django.test import SimpleTestCase, TestCase
from django.utils import timezone

from api.account_security import email_changed
from api.auth_tokens import issue_user_token, issue_vendor_token
from api.emails import _mask_email
from api.models import KOC, EmailChangeRequest, User, Vendor

PASSWORD = 'correct-password'
OLD = 'old@test.com'
NEW = 'new@test.com'


class EmailChangedTests(SimpleTestCase):
    def test_different_email(self):
        self.assertTrue(email_changed(OLD, NEW))

    def test_same_email_ignores_case_and_spaces(self):
        self.assertFalse(email_changed(OLD, ' OLD@test.com '))

    def test_missing_or_blank_is_no_change(self):
        for value in (None, '', '   '):
            self.assertFalse(email_changed(OLD, value))

    def test_mask_email(self):
        self.assertEqual(_mask_email('hello@test.com'), 'he***@test.com')


class AccountEmailBase(TestCase):
    def setUp(self):
        cache.clear()
        self.user = User.objects.create(
            user_id='U_MAIL', role='koc', name='本名', email=OLD, phone='0912345678',
            password=make_password(PASSWORD), is_verified=True,
        )
        self.auth = {'HTTP_AUTHORIZATION': f'Bearer {issue_user_token(self.user)}'}

    def _email(self):
        return User.objects.get(pk='U_MAIL').email

    def _code(self):
        message = [item for item in mail.outbox if item.to == [NEW]][-1]
        return re.search(r'\b\d{6}\b', message.body).group()

    def _confirm(self, code, auth=None):
        return self.client.post(
            '/api/user/email/confirm', {'user_id': 'U_MAIL', 'code': code},
            content_type='application/json', **(auth or self.auth),
        )

    def _assert_notified(self):
        recipients = [message.to[0] for message in mail.outbox]
        self.assertIn(OLD, recipients)
        self.assertIn(NEW, recipients)
        old_notice = next(message for message in mail.outbox if message.to == [OLD])
        self.assertNotIn(NEW, old_notice.body)


class KocProfileEmailTests(AccountEmailBase):
    def setUp(self):
        super().setUp()
        self.koc = KOC.objects.create(koc_id='K_MAIL', user=self.user, bank_number='822', bank_account='00123456789012')

    def _update(self, **data):
        return self.client.post(
            '/api/koc/profile/updateProfile', {'user_id': 'U_MAIL', **data},
            content_type='application/json', **self.auth,
        )

    def test_change_without_password_is_rejected(self):
        response = self._update(email=NEW)
        self.assertEqual(response.status_code, 400)
        self.assertIn('Email', response.data['err'])
        self.assertEqual(self._email(), OLD)

    def test_change_with_wrong_password_saves_nothing(self):
        response = self._update(email=NEW, display_name='新暱稱', current_password='wrong')
        self.assertEqual(response.status_code, 401)
        self.assertEqual(self._email(), OLD)
        self.assertNotEqual(User.objects.get(pk='U_MAIL').display_name, '新暱稱')

    def test_correct_password_only_sends_code_to_new_email(self):
        response = self._update(email=NEW, display_name='新暱稱', current_password=PASSWORD)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['email_pending'], NEW)
        # 還沒驗證，Email 不變；其他欄位照常儲存
        self.assertEqual(self._email(), OLD)
        self.assertEqual(User.objects.get(pk='U_MAIL').display_name, '新暱稱')
        self.assertEqual([message.to for message in mail.outbox], [[NEW]])
        self.assertNotEqual(EmailChangeRequest.objects.get(user=self.user).code, self._code())

    def test_correct_code_changes_email_and_notifies_both(self):
        self._update(email=NEW, current_password=PASSWORD)
        response = self._confirm(self._code())
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(self._email(), NEW)
        self._assert_notified()

    def test_wrong_code_keeps_old_email(self):
        self._update(email=NEW, current_password=PASSWORD)
        self.assertEqual(self._confirm('000000' if self._code() != '000000' else '111111').status_code, 400)
        self.assertEqual(self._email(), OLD)

    def test_too_many_wrong_codes_invalidate_request(self):
        self._update(email=NEW, current_password=PASSWORD)
        code = self._code()
        wrong = '000000' if code != '000000' else '111111'
        for _ in range(5):
            self._confirm(wrong)
        self.assertEqual(self._confirm(code).status_code, 400)
        self.assertEqual(self._email(), OLD)

    def test_expired_code_is_rejected(self):
        self._update(email=NEW, current_password=PASSWORD)
        EmailChangeRequest.objects.update(expires_at=timezone.now() - timedelta(seconds=1))
        self.assertEqual(self._confirm(self._code()).status_code, 400)
        self.assertEqual(self._email(), OLD)

    def test_only_latest_request_counts(self):
        self._update(email=NEW, current_password=PASSWORD)
        first = self._code()
        self._update(email='newer@test.com', current_password=PASSWORD)
        self.assertEqual(self._confirm(first).status_code, 400)
        self.assertEqual(self._email(), OLD)

    def test_email_taken_before_confirming_is_rejected(self):
        self._update(email=NEW, current_password=PASSWORD)
        User.objects.create(user_id='U_OTHER', role='koc', name='別人', email=NEW, password='x', phone='09')
        self.assertEqual(self._confirm(self._code()).status_code, 400)
        self.assertEqual(self._email(), OLD)

    def test_mail_failure_saves_nothing(self):
        from unittest.mock import patch
        with patch('api.account_security.send_email_change_code_email', side_effect=RuntimeError('down')):
            response = self._update(email=NEW, display_name='新暱稱', current_password=PASSWORD)
        self.assertEqual(response.status_code, 502)
        self.assertNotEqual(User.objects.get(pk='U_MAIL').display_name, '新暱稱')
        self.assertFalse(EmailChangeRequest.objects.exists())

    def test_other_devices_are_logged_out_but_current_gets_new_token(self):
        other_device = {'HTTP_AUTHORIZATION': f'Bearer {issue_user_token(self.user)}'}
        self._update(email=NEW, current_password=PASSWORD)
        response = self._confirm(self._code())
        new_auth = {'HTTP_AUTHORIZATION': f"Bearer {response.data['token']}"}
        self.assertEqual(self._update(display_name='舊裝置').status_code, 401)
        self.client.defaults.clear()
        response = self.client.post(
            '/api/koc/profile/updateProfile', {'user_id': 'U_MAIL', 'display_name': '新裝置'},
            content_type='application/json', **new_auth,
        )
        self.assertEqual(response.status_code, 200)
        response = self.client.post(
            '/api/koc/profile/updateProfile', {'user_id': 'U_MAIL', 'display_name': '另一台'},
            content_type='application/json', **other_device,
        )
        self.assertEqual(response.status_code, 401)

    def test_new_email_can_log_in_after_confirming(self):
        self._update(email=NEW, current_password=PASSWORD)
        self._confirm(self._code())
        User.objects.filter(pk='U_MAIL').update(role='1')  # 登入 API 用數字代表身分（1 是 KOC）
        response = self.client.post('/api/user/login', {'email': NEW, 'password': PASSWORD}, content_type='application/json')
        self.assertEqual(response.status_code, 200, response.content)

    def test_unchanged_email_needs_no_password(self):
        self.assertEqual(self._update(email=OLD, display_name='新暱稱').status_code, 200)
        self.assertEqual(mail.outbox, [])

    def test_blank_email_does_not_clear_or_ask_password(self):
        self.assertEqual(self._update(display_name='新暱稱').status_code, 200)
        self.assertEqual(self._email(), OLD)

    def test_taken_email_is_rejected_after_password(self):
        User.objects.create(user_id='U_OTHER', role='koc', name='別人', email=NEW, password='x', phone='09')
        # 密碼錯時不能透露信箱有沒有人用
        self.assertEqual(self._update(email=NEW, current_password='wrong').status_code, 401)
        self.assertEqual(self._update(email=NEW, current_password=PASSWORD).status_code, 400)
        self.assertEqual(self._email(), OLD)

    def test_email_and_bank_change_share_one_password(self):
        response = self._update(email=NEW, bank_account='99988877766655', current_password=PASSWORD)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(KOC.objects.get(pk='K_MAIL').bank_account, '99988877766655')
        subjects = ' '.join(message.subject for message in mail.outbox)
        self.assertIn('驗證', subjects)
        self.assertIn('銀行', subjects)

    def test_too_many_attempts_are_blocked(self):
        for _ in range(10):
            self._update(email=NEW, current_password='wrong')
        self.assertEqual(self._update(email=NEW, current_password=PASSWORD).status_code, 429)
        self.assertEqual(self._email(), OLD)

    def test_requesting_change_does_not_log_out(self):
        self._update(email=NEW, current_password=PASSWORD)
        self.assertEqual(self._update(display_name='改名').status_code, 200)


class KocApplyEmailTests(AccountEmailBase):
    def _apply(self, **data):
        return self.client.post(
            '/api/koc/apply', {'user_id': 'U_MAIL', 'name': '暱稱', 'fb_account': 'fb', **data},
            content_type='application/json', **self.auth,
        )

    def test_apply_cannot_change_email_without_password(self):
        self.assertEqual(self._apply(email=NEW).status_code, 400)
        self.assertEqual(self._email(), OLD)
        self.assertFalse(KOC.objects.filter(user=self.user).exists())

    def test_apply_with_correct_password_sends_code(self):
        response = self._apply(email=NEW, current_password=PASSWORD)
        self.assertLess(response.status_code, 300, response.content)
        self.assertEqual(response.data['email_pending'], NEW)
        self.assertEqual(self._email(), OLD)
        self.assertTrue(KOC.objects.filter(user=self.user).exists())
        self.assertEqual(self._confirm(self._code()).status_code, 200)
        self.assertEqual(self._email(), NEW)
        self._assert_notified()

    def test_apply_with_same_email_needs_no_password(self):
        response = self._apply(email=OLD)
        self.assertLess(response.status_code, 300, response.content)
        self.assertTrue(KOC.objects.filter(user=self.user).exists())


class VendorEmailTests(TestCase):
    def setUp(self):
        cache.clear()
        self.vendor = Vendor.objects.create(
            vendor_id='V00044', company_name='廠商', contact_name='聯絡人', email=OLD,
            password=make_password(PASSWORD), tax_id='12345678', status='approved',
        )
        self.auth = {'HTTP_AUTHORIZATION': f'Bearer {issue_vendor_token(self.vendor)}'}

    def _update(self, **data):
        return self.client.post(
            '/api/vendor/profile/update', {'vendor_id': 'V00044', **data},
            content_type='application/json', **self.auth,
        )

    def _email(self):
        return Vendor.objects.get(pk='V00044').email

    def test_change_without_password_is_rejected(self):
        self.assertEqual(self._update(email=NEW).status_code, 400)
        self.assertEqual(self._email(), OLD)

    def test_wrong_password_is_rejected(self):
        self.assertEqual(self._update(email=NEW, current_password='wrong').status_code, 401)
        self.assertEqual(self._email(), OLD)

    def test_change_needs_code_then_logs_out_other_devices(self):
        response = self._update(email=NEW, contact_name='新聯絡人', current_password=PASSWORD)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['email_pending'], NEW)
        self.assertEqual(self._email(), OLD)
        self.assertEqual(Vendor.objects.get(pk='V00044').contact_name, '新聯絡人')

        code = re.search(r'\b\d{6}\b', mail.outbox[-1].body).group()
        response = self.client.post(
            '/api/vendor/email/confirm', {'vendor_id': 'V00044', 'code': code},
            content_type='application/json', **self.auth,
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(self._email(), NEW)
        recipients = [message.to[0] for message in mail.outbox]
        self.assertIn(OLD, recipients)
        self.assertEqual(self._update(contact_name='舊 token').status_code, 401)
        new_auth = {'HTTP_AUTHORIZATION': f"Bearer {response.data['token']}"}
        response = self.client.post(
            '/api/vendor/profile/update', {'vendor_id': 'V00044', 'contact_name': '新 token'},
            content_type='application/json', **new_auth,
        )
        self.assertEqual(response.status_code, 200)

    def test_other_fields_need_no_password(self):
        self.assertEqual(self._update(email=OLD, contact_name='新聯絡人').status_code, 200)
