"""
驗證碼信件要附上回到網站輸入驗證碼的連結（前端見 frontend/src/emailLink.js）：
信箱放在 # 後面（不進伺服器 log 和 GA），連結不帶驗證碼。
"""
from types import SimpleNamespace

from django.core import mail
from django.test import SimpleTestCase, override_settings

from api.emails import (
    send_admin_password_reset_email, send_email_change_code_email, send_email_verification_email,
    send_password_reset_email, send_vendor_email_verification_email, send_vendor_password_reset_email,
)

USER = SimpleNamespace(display_name='', name='小明', email='ming+1@example.com')
VENDOR = SimpleNamespace(contact_name='王經理', company_name='測試廠商', email='vendor@example.com')
ADMIN = SimpleNamespace(name='管理員', email='admin@example.com')


@override_settings(
    FRONTEND_BASE_URL='https://sharebuy.example/',
    EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend',
)
class EmailLinkTests(SimpleTestCase):

    def assertLink(self, send, expected_link):
        send()
        body = mail.outbox[-1].body
        self.assertIn(expected_link, body)
        self.assertNotIn('=123456', body)

    def test_signup_verification(self):
        self.assertLink(lambda: send_email_verification_email(USER, '123456'),
                        'https://sharebuy.example/login#verify=ming%2B1@example.com')
        self.assertLink(lambda: send_vendor_email_verification_email(VENDOR, '123456'),
                        'https://sharebuy.example/vendor-login#verify=vendor@example.com')

    def test_password_reset(self):
        self.assertLink(lambda: send_password_reset_email(USER, '123456'),
                        'https://sharebuy.example/login#reset=ming%2B1@example.com')
        self.assertLink(lambda: send_vendor_password_reset_email(VENDOR, '123456'),
                        'https://sharebuy.example/vendor-login#reset=vendor@example.com')
        self.assertLink(lambda: send_admin_password_reset_email(ADMIN, '123456'),
                        'https://sharebuy.example/admin-login#reset=admin@example.com')

    def test_email_change(self):
        self.assertLink(lambda: send_email_change_code_email('小明', 'new@example.com', '123456', '/profile'),
                        'https://sharebuy.example/profile#email-change=new@example.com')
        self.assertLink(lambda: send_email_change_code_email('王經理', 'new@example.com', '123456', '/vendor/settings'),
                        'https://sharebuy.example/vendor/settings#email-change=new@example.com')


@override_settings(
    FRONTEND_BASE_URL='https://sharebuy.example/',
    EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend',
)
class BrandedEmailTests(SimpleTestCase):
    """信件同時有純文字版和 HTML 版；HTML 版有 logo、驗證碼和按鈕，使用者輸入的內容要 escape。"""

    def test_html_version_has_logo_code_button_and_note(self):
        send_email_verification_email(USER, '123456')
        message = mail.outbox[-1]
        html = dict((mime, body) for body, mime in message.alternatives)['text/html']

        self.assertIn('https://sharebuy.example/email/logo.jpg', html)
        self.assertIn('123456', html)
        self.assertIn('href="https://sharebuy.example/login#verify=ming%2B1@example.com"', html)
        self.assertIn('如果您沒有註冊 ShareBuy 帳號', html)
        # 純文字版也有同樣的資訊
        self.assertIn('註冊驗證碼：123456', message.body)
        self.assertIn('如果您沒有註冊 ShareBuy 帳號', message.body)

    def test_user_content_is_escaped_in_html(self):
        user = SimpleNamespace(display_name='<script>alert(1)</script>', name='', email='x@example.com')

        send_password_reset_email(user, '123456')

        html = mail.outbox[-1].alternatives[0][0]
        self.assertNotIn('<script>', html)
        self.assertIn('&lt;script&gt;', html)
