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
