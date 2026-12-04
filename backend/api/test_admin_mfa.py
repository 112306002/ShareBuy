"""
平台管理員登入的兩步驟驗證（api/admin_mfa.py）。

1. 密碼正確只會寄驗證碼、不發 token；驗證碼正確才發 token
2. 驗證碼錯 5 次 challenge 作廢；過期、用過、亂填的 challenge 都不能用
3. 重新登入後舊的 challenge 作廢
4. 重寄：60 秒冷卻、最多 3 次、錯誤次數不歸零、舊驗證碼失效
5. 寄信失敗不留下 challenge；寄出後才被停用的帳號不能登入
6. 資料庫只存雜湊
7. 開關關閉（預設）時照舊：密碼正確直接發 token、不寄信
"""
import re
from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth.hashers import make_password
from django.core import mail
from django.test import TestCase, override_settings
from django.utils import timezone

from api.admin_mfa import LOGIN_CODE_MAX_ATTEMPTS, LOGIN_CODE_MAX_RESENDS
from api.models import AdminLoginChallenge, AdminLoginHistory, Admins

PASSWORD = 'correct-password'


def _latest_code():
    return re.search(r'\b\d{6}\b', mail.outbox[-1].body).group()


@override_settings(ADMIN_MFA_ENABLED=True)
class AdminMfaTests(TestCase):
    def setUp(self):
        self.admin = Admins.objects.create(
            name='客服', email='fin@mfa.test', password=make_password(PASSWORD), role='support', status='active',
        )

    def _login(self, password=PASSWORD):
        return self.client.post('/api/platform/login', {'Email': self.admin.email, 'Password': password},
                                content_type='application/json')

    def _verify(self, challenge, code):
        return self.client.post('/api/platform/login/verify', {'challenge': challenge, 'code': code},
                                content_type='application/json')

    def _resend(self, challenge):
        return self.client.post('/api/platform/login/resend', {'challenge': challenge},
                                content_type='application/json')

    def _wrong_code(self):
        code = _latest_code()
        return '000000' if code != '000000' else '111111'

    def _expire_cooldown(self):
        AdminLoginChallenge.objects.update(code_sent_at=timezone.now() - timedelta(minutes=2))

    # ---- 1. 正常流程 ----

    def test_password_only_sends_code_and_code_issues_token(self):
        res = self._login()
        self.assertEqual(res.status_code, 200, res.content)
        body = res.json()
        self.assertTrue(body['mfa_required'])
        self.assertNotIn('token', body)
        self.assertEqual(body['masked_email'], 'fi***@mfa.test')
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn('登入驗證碼', mail.outbox[0].subject)
        self.assertEqual(AdminLoginHistory.objects.count(), 0)

        res = self._verify(body['challenge'], _latest_code())
        self.assertEqual(res.status_code, 200, res.content)
        token = res.json()['token']
        self.assertEqual(res.json()['Admin_id'], self.admin.admin_id)
        self.assertEqual(AdminLoginHistory.objects.filter(admin=self.admin).count(), 1)

        # 拿到的 token 可以呼叫平台 API
        res = self.client.get('/api/platform/returns', {'Admin_id': self.admin.admin_id},
                              HTTP_AUTHORIZATION=f'Bearer {token}')
        self.assertEqual(res.status_code, 200, res.content)

    def test_wrong_password_sends_nothing(self):
        res = self._login(password='wrong')
        self.assertEqual(res.status_code, 401)
        self.assertEqual(len(mail.outbox), 0)
        self.assertFalse(AdminLoginChallenge.objects.exists())

    def test_challenge_cannot_be_reused(self):
        challenge = self._login().json()['challenge']
        code = _latest_code()
        self.assertEqual(self._verify(challenge, code).status_code, 200)
        res = self._verify(challenge, code)
        self.assertEqual(res.status_code, 400)
        self.assertTrue(res.json()['restart'])

    def test_stored_values_are_hashed(self):
        challenge = self._login().json()['challenge']
        row = AdminLoginChallenge.objects.get()
        self.assertNotEqual(row.code, _latest_code())
        self.assertNotIn(challenge, (row.token_hash, row.code))

    # ---- 2. 擋暴力嘗試 ----

    def test_too_many_wrong_codes_invalidates_challenge(self):
        challenge = self._login().json()['challenge']
        code, wrong = _latest_code(), self._wrong_code()
        for attempt in range(1, LOGIN_CODE_MAX_ATTEMPTS):
            res = self._verify(challenge, wrong)
            self.assertEqual(res.status_code, 400)
            self.assertIn(f'還可以再試 {LOGIN_CODE_MAX_ATTEMPTS - attempt} 次', res.json()['err'])
        res = self._verify(challenge, wrong)
        self.assertTrue(res.json()['restart'])
        # 作廢後就算輸入正確的驗證碼也沒用
        self.assertEqual(self._verify(challenge, code).status_code, 400)

    def test_expired_challenge_is_rejected(self):
        challenge = self._login().json()['challenge']
        AdminLoginChallenge.objects.update(expires_at=timezone.now() - timedelta(seconds=1))
        res = self._verify(challenge, _latest_code())
        self.assertEqual(res.status_code, 400)
        self.assertNotIn('token', res.json())

    def test_unknown_or_missing_challenge_is_rejected(self):
        self._login()
        code = _latest_code()
        for challenge in ('made-up', '', None):
            with self.subTest(challenge=challenge):
                self.assertEqual(self._verify(challenge, code).status_code, 400)

    def test_new_login_invalidates_previous_challenge(self):
        first = self._login().json()['challenge']
        first_code = _latest_code()
        self._login()
        self.assertEqual(self._verify(first, first_code).status_code, 400)

    # ---- 3. 重寄 ----

    def test_resend_has_cooldown(self):
        challenge = self._login().json()['challenge']
        self.assertEqual(self._resend(challenge).status_code, 429)
        self.assertEqual(len(mail.outbox), 1)

    def test_resend_replaces_code_and_keeps_failed_attempts(self):
        challenge = self._login().json()['challenge']
        old_code = _latest_code()
        self._verify(challenge, self._wrong_code())
        self._expire_cooldown()

        self.assertEqual(self._resend(challenge).status_code, 200)
        new_code = _latest_code()
        self.assertEqual(AdminLoginChallenge.objects.get().failed_attempts, 1)
        if new_code != old_code:
            self.assertEqual(self._verify(challenge, old_code).status_code, 400)
        self.assertEqual(self._verify(challenge, new_code).status_code, 200)

    def test_resend_limit(self):
        challenge = self._login().json()['challenge']
        for _ in range(LOGIN_CODE_MAX_RESENDS):
            self._expire_cooldown()
            self.assertEqual(self._resend(challenge).status_code, 200)
        self._expire_cooldown()
        res = self._resend(challenge)
        self.assertEqual(res.status_code, 400)
        self.assertTrue(res.json()['restart'])

    # ---- 4. 例外情況 ----

    def test_mail_failure_leaves_no_challenge(self):
        with patch('api.admin_mfa.send_admin_login_code_email', side_effect=RuntimeError('smtp down')), \
                self.assertLogs('api.admin_mfa', 'ERROR'):
            res = self._login()
        self.assertEqual(res.status_code, 503)
        self.assertFalse(AdminLoginChallenge.objects.exists())

    def test_admin_disabled_after_code_sent_cannot_log_in(self):
        challenge = self._login().json()['challenge']
        self.admin.status = 'inactive'
        self.admin.save(update_fields=['status'])
        res = self._verify(challenge, _latest_code())
        self.assertEqual(res.status_code, 403)
        self.assertNotIn('token', res.json())


@override_settings(ADMIN_MFA_ENABLED=False)
class AdminMfaDisabledTests(TestCase):
    def test_password_login_issues_token_directly(self):
        admin = Admins.objects.create(
            name='客服', email='off@mfa.test', password=make_password(PASSWORD), role='support', status='active',
        )
        res = self.client.post('/api/platform/login', {'Email': admin.email, 'Password': PASSWORD},
                               content_type='application/json')
        self.assertEqual(res.status_code, 200, res.content)
        self.assertIn('token', res.json())
        self.assertNotIn('mfa_required', res.json())
        self.assertEqual(len(mail.outbox), 0)
        self.assertFalse(AdminLoginChallenge.objects.exists())
        self.assertEqual(AdminLoginHistory.objects.filter(admin=admin).count(), 1)
