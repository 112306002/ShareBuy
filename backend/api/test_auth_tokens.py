"""
登入驗證（api/auth_tokens.py）：走完整的 middleware，所以用 Django test Client。

1. 登入回傳 token；沒帶 token 或 token 無效 → 401（login_required）
2. token 跟參數裡的 vendor_id 不是同一個廠商 → 403（query、JSON、表單都檢查）
3. 登入前要用的 API 不需要 token；/api/ 和根目錄兩種網址都會檢查
4. 通知 API 帶 vendor_id 才需要廠商 token，消費者照舊
5. 消費者的 token 不能當廠商 token 用；改密碼後舊 token 失效
"""
from unittest.mock import patch

from django.contrib.auth.hashers import make_password
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase

from api.models import Vendor
from api.auth_tokens import issue_vendor_token


class VendorTokenTest(TestCase):
    def setUp(self):
        common = dict(contact_name='王經理', password=make_password('Passw0rd!'), status='approved', is_verified=True)
        self.vendor = Vendor.objects.create(
            vendor_id='V00001', company_name='廠商一', email='v1@auth.test', tax_id='12345678', **common)
        self.other = Vendor.objects.create(
            vendor_id='V00002', company_name='廠商二', email='v2@auth.test', tax_id='87654321', **common)
        self.token = issue_vendor_token(self.vendor)

    def _auth(self, token=None):
        return {'HTTP_AUTHORIZATION': f'Bearer {token or self.token}'}

    def test_login_returns_token_that_works(self):
        res = self.client.post('/api/vendor/auth/login', {'email': 'v1@auth.test', 'password': 'Passw0rd!'},
                               content_type='application/json')
        self.assertEqual(res.status_code, 200, res.content)
        token = res.json()['token']
        res = self.client.get('/api/vendor/return/getlist', {'vendor_id': 'V00001'}, **self._auth(token))
        self.assertEqual(res.status_code, 200, res.content)

    def test_missing_or_invalid_token_is_401(self):
        res = self.client.get('/api/vendor/return/getlist', {'vendor_id': 'V00001'})
        self.assertEqual(res.status_code, 401)
        self.assertTrue(res.json()['login_required'])
        res = self.client.get('/api/vendor/return/getlist', {'vendor_id': 'V00001'}, **self._auth('not-a-token'))
        self.assertEqual(res.status_code, 401)
        # 沒加 /api 前綴的網址一樣要檢查
        res = self.client.get('/vendor/return/getlist', {'vendor_id': 'V00001'})
        self.assertEqual(res.status_code, 401)

    def test_other_vendors_id_is_403(self):
        res = self.client.get('/api/vendor/return/getlist', {'vendor_id': 'V00002'}, **self._auth())
        self.assertEqual(res.status_code, 403)
        res = self.client.post('/api/vendor/return/confirmReceived',
                               {'vendor_id': 'V00002', 'return_id': 'x', 'condition': 'ok'},
                               content_type='application/json', **self._auth())
        self.assertEqual(res.status_code, 403)
        res = self.client.post('/api/vendor/product/upload-image', {'vendor_id': 'V00002'}, **self._auth())
        self.assertEqual(res.status_code, 403)

    def test_multipart_still_reaches_view_after_middleware(self):
        image = SimpleUploadedFile('a.png', b'\x89PNG fake', content_type='image/png')
        res = self.client.post('/api/vendor/product/upload-image', {'image': image})
        self.assertEqual(res.status_code, 401)

        image = SimpleUploadedFile('a.png', b'\x89PNG fake', content_type='image/png')
        with patch('api.views.vendor.products.upload_image_to_r2', return_value='https://cdn.test/a.png') as upload:
            res = self.client.post('/api/vendor/product/upload-image',
                                   {'image': image, 'vendor_id': 'V00001'}, **self._auth())
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(res.json()['image_url'], 'https://cdn.test/a.png')
        upload.assert_called_once()

    def test_public_vendor_auth_paths_need_no_token(self):
        res = self.client.post('/api/vendor/auth/login', {'email': 'v1@auth.test', 'password': 'wrong'},
                               content_type='application/json')
        self.assertEqual(res.status_code, 401)
        self.assertNotIn('login_required', res.json())

    def test_notifications_need_vendor_token_only_with_vendor_id(self):
        res = self.client.get('/api/notifications/list', {'vendor_id': 'V00001'})
        self.assertEqual(res.status_code, 401)
        res = self.client.get('/api/notifications/list', {'vendor_id': 'V00001'}, **self._auth())
        self.assertEqual(res.status_code, 200, res.content)
        # 消費者的通知一樣要登入，但要的是消費者 token
        res = self.client.get('/api/notifications/list', {'user_id': '1'}, **self._auth())
        self.assertEqual(res.status_code, 401)

    def test_consumer_token_is_not_a_vendor_token(self):
        from rest_framework_simplejwt.tokens import AccessToken
        consumer_token = AccessToken()
        consumer_token['user_id'] = 1
        res = self.client.get('/api/vendor/return/getlist', {'vendor_id': 'V00001'}, **self._auth(str(consumer_token)))
        self.assertEqual(res.status_code, 401)

    def test_password_change_invalidates_old_token_and_returns_new_one(self):
        res = self.client.post('/api/vendor/auth/changePassword', {
            'vendor_id': 'V00001', 'current_password': 'Passw0rd!', 'new_password': 'NewPassw0rd!'},
            content_type='application/json', **self._auth())
        self.assertEqual(res.status_code, 200, res.content)
        new_token = res.json()['token']

        res = self.client.get('/api/vendor/return/getlist', {'vendor_id': 'V00001'}, **self._auth())
        self.assertEqual(res.status_code, 401)
        res = self.client.get('/api/vendor/return/getlist', {'vendor_id': 'V00001'}, **self._auth(new_token))
        self.assertEqual(res.status_code, 200)


class AdminAndUserTokenTest(TestCase):
    """平台管理員與消費者／KOC 的 token 檢查，以及只帶物件編號的 API 要確認資料是登入者的。"""

    def setUp(self):
        from decimal import Decimal
        from django.utils import timezone

        from api.models import Admins, Order, Product, User

        self.admin = Admins.objects.create(name='客服', email='a1@auth.test', password=make_password('x'),
                                           role='support', status='active')
        self.other_admin = Admins.objects.create(name='客服二', email='a2@auth.test', password='x',
                                                 role='support', status='active')
        self.buyer = User.objects.create(role='consumer', name='買家', email='b@auth.test', password='x', phone='0911')
        self.stranger = User.objects.create(role='consumer', name='路人', email='s@auth.test', password='x', phone='0922')
        self.product = Product.objects.create(vendor_id='V00001', product_name='商品', price=100, stock=5, status='active')
        self.order = Order.objects.create(
            user=self.buyer, total_amount=Decimal('100'), shipping_fee=Decimal('0'), order_status='processing',
            payment_status='unpaid', shipping_status='unshipped', delivered_at=timezone.now(),
        )

    def _auth(self, obj):
        from api.test_auth_helpers import auth_header
        return auth_header(obj)

    # ---- 平台管理員 ----

    def test_platform_api_requires_admin_token_matching_admin_id(self):
        res = self.client.get('/api/platform/returns', {'Admin_id': self.admin.admin_id})
        self.assertEqual(res.status_code, 401)
        self.assertEqual(res.json()['login_role'], 'admin')
        # 以前前端存的假 token
        res = self.client.get('/api/platform/returns', {'Admin_id': self.admin.admin_id},
                              HTTP_AUTHORIZATION=f'Bearer admin-session-{self.admin.admin_id}')
        self.assertEqual(res.status_code, 401)
        res = self.client.get('/api/platform/returns', {'Admin_id': self.other_admin.admin_id}, **self._auth(self.admin))
        self.assertEqual(res.status_code, 403)
        res = self.client.get('/api/platform/returns', {'Admin_id': self.admin.admin_id}, **self._auth(self.admin))
        self.assertEqual(res.status_code, 200, res.content)

    def test_admin_login_returns_token_and_disabled_admin_is_rejected(self):
        import re

        from django.core import mail

        # 管理員登入要兩步：密碼對了先寄驗證碼，輸入驗證碼才拿到 token（見 api/admin_mfa.py）
        res = self.client.post('/api/platform/login', {'Email': 'a1@auth.test', 'Password': 'x'},
                               content_type='application/json')
        self.assertEqual(res.status_code, 200, res.content)
        self.assertNotIn('token', res.json())
        code = re.search(r'\b\d{6}\b', mail.outbox[-1].body).group()
        res = self.client.post('/api/platform/login/verify', {'challenge': res.json()['challenge'], 'code': code},
                               content_type='application/json')
        self.assertEqual(res.status_code, 200, res.content)
        token = res.json()['token']
        self.admin.status = 'inactive'
        self.admin.save(update_fields=['status'])
        res = self.client.get('/api/platform/returns', {'Admin_id': self.admin.admin_id},
                              HTTP_AUTHORIZATION=f'Bearer {token}')
        self.assertEqual(res.status_code, 401)

    def test_vendor_token_cannot_call_platform_api(self):
        vendor = Vendor.objects.create(vendor_id='V00009', company_name='廠商', contact_name='x', email='v9@auth.test',
                                       password='x', tax_id='1', status='approved')
        res = self.client.get('/api/platform/returns', {'Admin_id': self.admin.admin_id}, **self._auth(vendor))
        self.assertEqual(res.status_code, 401)

    # ---- 消費者 ----

    def test_order_view_only_returns_own_orders(self):
        res = self.client.get('/api/consumer/order/view')
        self.assertEqual(res.status_code, 401)
        # 以前不帶 User_id 會回傳所有人的訂單
        res = self.client.get('/api/consumer/order/view', **self._auth(self.stranger))
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json(), [])
        res = self.client.get('/api/consumer/order/view', {'User_id': self.buyer.user_id}, **self._auth(self.stranger))
        self.assertEqual(res.status_code, 403)
        res = self.client.get('/api/consumer/order/view', **self._auth(self.buyer))
        self.assertEqual([o['Order_id'] for o in res.json()], [str(self.order.order_id)])

    def test_order_status_payment_and_cart_are_owner_only(self):
        from api.models import Cart, CartItem

        order_id = str(self.order.order_id)
        res = self.client.get('/api/payments/status/', {'order_id': order_id}, **self._auth(self.stranger))
        self.assertEqual(res.status_code, 404)
        res = self.client.patch('/api/consumer/order/update', {'Order_id': order_id, 'order_status': 'cancelled'},
                                content_type='application/json', **self._auth(self.stranger))
        self.assertEqual(res.status_code, 403)
        # 本人也只能「完成訂單」，不能改成任意狀態
        res = self.client.patch('/api/consumer/order/update', {'Order_id': order_id, 'order_status': 'cancelled'},
                                content_type='application/json', **self._auth(self.buyer))
        self.assertEqual(res.status_code, 400)

        cart = Cart.objects.create(user=self.buyer, status='active')
        item = CartItem.objects.create(cart=cart, product=self.product, quantity=1, unit_price=100, subtotal=100)
        res = self.client.delete('/api/consumer/cart/item/delete', {'Cart_item_id': item.cart_item_id},
                               content_type='application/json', **self._auth(self.stranger))
        self.assertEqual(res.status_code, 404)
        self.assertTrue(CartItem.objects.filter(pk=item.pk).exists())

    def test_client_cannot_mark_any_order_paid(self):
        # 付款結果只能由綠界通知更新；以前選轉帳／貨到付款就能自己把訂單標成已付款
        for path in ('/api/consumer/payments/result', '/api/consumer/payment/update'):
            res = self.client.post(path, {'Order_id': str(self.order.order_id), 'payment_status': 'paid',
                                          'payment_method': 'transfer'},
                                   content_type='application/json', **self._auth(self.buyer))
            self.assertEqual(res.status_code, 410)
        self.order.refresh_from_db()
        self.assertEqual(self.order.payment_status, 'unpaid')

    # ---- KOC ----

    def test_koc_mission_is_owner_only_and_mission_chat_is_gone(self):
        from django.utils import timezone

        from api.models import KOC, Application, Campaigns, ChatRoom, KOCMissionNew

        koc_user, other_user = self.buyer, self.stranger
        koc = KOC.objects.create(user=koc_user)
        KOC.objects.create(user=other_user)
        vendor = Vendor.objects.create(vendor_id='V00008', company_name='廠商', contact_name='x', email='v8@auth.test',
                                       password='x', tax_id='1', status='approved')
        now = timezone.now()
        campaign = Campaigns.objects.create(vendor=vendor, name='活動', budget=1000, reward_type='cash',
                                            start_date=now, end_date=now)
        application = Application.objects.create(koc=koc, campaign=campaign, status='approved')
        mission = KOCMissionNew.objects.create(application=application, koc=koc, stage='promoting')
        room = ChatRoom.objects.create(kocmission=mission)

        res = self.client.get('/api/koc/mission/getDetail', {'KOCMission_id': mission.pk}, **self._auth(other_user))
        self.assertEqual(res.status_code, 404)
        # 廠商-KOC 任務聊天室已停用（任務問題改找客服）
        res = self.client.get('/api/koc/chat/getHistory', {'room_id': room.pk}, **self._auth(koc_user))
        self.assertEqual(res.status_code, 410)

    def test_koc_id_must_belong_to_logged_in_user(self):
        from api.models import KOC

        KOC.objects.create(user=self.buyer)
        other_koc = KOC.objects.create(user=self.stranger)
        res = self.client.post('/api/koc/application/applyMission', {'koc_id': other_koc.koc_id, 'campaign_id': 1},
                               content_type='application/json', **self._auth(self.buyer))
        self.assertEqual(res.status_code, 403)

    # ---- 角色權限 ----

    def test_tax_forms_are_finance_only(self):
        from api.models import Admins

        reviewer = Admins.objects.create(name='審核', email='r@auth.test', password='x', role='reviewer', status='active')
        finance = Admins.objects.create(name='財務', email='f@auth.test', password='x', role='finance', status='active')
        res = self.client.get('/api/platform/taxForms/getlist', {'Admin_id': reviewer.admin_id}, **self._auth(reviewer))
        self.assertEqual(res.status_code, 403)
        res = self.client.post('/api/platform/taxForms/review',
                               {'Admin_id': reviewer.admin_id, 'form_id': 1, 'action': 'approve'},
                               content_type='application/json', **self._auth(reviewer))
        self.assertEqual(res.status_code, 403)
        res = self.client.get('/api/platform/taxForms/getlist', {'Admin_id': finance.admin_id}, **self._auth(finance))
        self.assertEqual(res.status_code, 200, res.content)

    def test_role_check_uses_token_when_admin_id_is_omitted(self):
        from api.models import Admins

        reviewer = Admins.objects.create(name='審核', email='r2@auth.test', password='x', role='reviewer', status='active')
        # 不帶 Admin_id 也不能繞過角色檢查：客服退貨列表只給客服
        res = self.client.get('/api/platform/returns', **self._auth(reviewer))
        self.assertEqual(res.status_code, 403)
        res = self.client.get('/api/platform/returns', **self._auth(self.admin))
        self.assertEqual(res.status_code, 200, res.content)


class AdminTokenLifetimeTest(TestCase):
    """平台管理員的登入最多 8 小時，廠商與消費者維持 7 天。"""

    def test_admin_token_expires_after_eight_hours(self):
        from datetime import timedelta
        from unittest.mock import patch

        from django.utils import timezone
        from rest_framework_simplejwt.tokens import AccessToken

        from api.auth_tokens import issue_admin_token, issue_user_token, verify_token
        from api.models import Admins, User

        admin = Admins.objects.create(name='財務', email='lifetime@t.test', password='x', role='finance', status='active')
        user = User.objects.create(role='koc', name='K', email='lifetime-u@t.test', password='x', phone='0900')
        admin_token, user_token = issue_admin_token(admin), issue_user_token(user)

        admin_life = AccessToken(admin_token)['exp'] - AccessToken(admin_token)['iat']
        user_life = AccessToken(user_token)['exp'] - AccessToken(user_token)['iat']
        self.assertEqual(admin_life, 8 * 3600)
        self.assertEqual(user_life, 7 * 24 * 3600)

        self.assertIsNotNone(verify_token(admin_token))
        later = timezone.now() + timedelta(hours=8, minutes=1)
        with patch('rest_framework_simplejwt.tokens.aware_utcnow', return_value=later):
            self.assertIsNone(verify_token(admin_token))
            self.assertIsNotNone(verify_token(user_token))
