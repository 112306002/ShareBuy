from django.contrib.auth.hashers import make_password
from django.core import mail
from django.core.cache import cache
from django.test import TestCase
from django.utils import timezone

from api.auth_tokens import issue_user_token
from api.models import (
    KOC, AccountDeletionLog, Address, Application, Campaigns, CouponNew, Earnings, KocWallet, KOCMissionNew,
    LoginHistory, Notification, Order, Payouts, RemunerationForm, ReturnRequest, User, Vendor,
)

PASSWORD = 'correct-password'


class AccountDeletionBase(TestCase):
    def setUp(self):
        cache.clear()
        self.user = User.objects.create(
            user_id='U_DEL', role='koc', name='本名', display_name='暱稱', email='del@test.com',
            phone='0912345678', password=make_password(PASSWORD),
        )
        self.koc = KOC.objects.create(
            koc_id='K_DEL', user=self.user, fb_account='fb', ig_account='ig', threads_account='th',
            bank_number='822', bank_account='00123456789012', address='台北市',
        )
        self.auth = {'HTTP_AUTHORIZATION': f'Bearer {issue_user_token(self.user)}'}

    def _check(self):
        return self.client.get('/api/user/account/deletionCheck', {'user_id': 'U_DEL'}, **self.auth)

    def _delete(self, password=PASSWORD, confirm='刪除帳號'):
        return self.client.post(
            '/api/user/account/delete',
            {'user_id': 'U_DEL', 'password': password, 'confirm_text': confirm},
            content_type='application/json', **self.auth,
        )

    def _mission(self, stage='completed'):
        vendor = Vendor.objects.create(
            vendor_id='V00077', company_name='廠商', contact_name='聯絡人', email='vv@test.com',
            password='x', tax_id='12345678', status='approved',
        )
        now = timezone.now()
        campaign = Campaigns.objects.create(
            vendor=vendor, name='活動', budget=1000, reward_type='cash', start_date=now, end_date=now,
        )
        application = Application.objects.create(koc=self.koc, campaign=campaign, status='approved')
        return KOCMissionNew.objects.create(application=application, koc=self.koc, stage=stage)


class AccountDeletionTests(AccountDeletionBase):
    def test_clears_personal_data_and_keeps_orders(self):
        address = Address.objects.create(user=self.user, recipient_name='收件人', phone='0900', detail_address='某路')
        order = Order.objects.create(
            user=self.user, total_amount=100, address=address, order_status='completed', payment_status='paid',
        )
        LoginHistory.objects.create(user=self.user)
        Notification.objects.create(user=self.user, title='t', body='c')

        response = self._delete()
        self.assertEqual(response.status_code, 200, response.content)

        user = User.objects.get(pk='U_DEL')
        self.assertEqual(user.name, '已刪除帳號')
        self.assertEqual(user.display_name, '')
        self.assertEqual(user.phone, '')
        self.assertTrue(user.email.endswith('@deleted.invalid'))
        self.assertIsNotNone(user.deleted_at)
        self.assertFalse(Address.objects.filter(user=user).exists())
        self.assertFalse(LoginHistory.objects.filter(user=user).exists())
        self.assertFalse(Notification.objects.filter(user=user).exists())

        order.refresh_from_db()
        self.assertEqual(order.user_id, 'U_DEL')
        self.assertIsNone(order.address_id)

        koc = KOC.objects.get(pk='K_DEL')
        for field in ('fb_account', 'ig_account', 'threads_account', 'bank_number', 'bank_account'):
            self.assertEqual(getattr(koc, field), '', field)
        self.assertIsNone(koc.address)

    def test_cannot_login_and_old_token_stops_working(self):
        self._delete()
        response = self.client.post(
            '/api/user/login', {'email': 'del@test.com', 'password': PASSWORD}, content_type='application/json',
        )
        self.assertNotEqual(response.status_code, 200)
        self.assertEqual(self._check().status_code, 401)

    def test_original_email_can_register_again(self):
        self._delete()
        response = self.client.post('/api/user/signUp', {
            'email': 'del@test.com', 'password': 'a-good-password', 'name': '新用戶', 'phone': '0912345678', 'role': 2,
        }, content_type='application/json')
        self.assertIn(response.status_code, (200, 201), response.content)

    def test_sends_confirmation_to_original_email(self):
        self._delete()
        self.assertEqual(mail.outbox[-1].to, ['del@test.com'])

    def test_log_has_no_personal_data(self):
        self._delete()
        log = AccountDeletionLog.objects.get(user_id='U_DEL')
        self.assertFalse(log.financial_records_kept)
        self.assertEqual(log.role, 'koc')

    def test_wrong_password_or_confirm_text_changes_nothing(self):
        self.assertEqual(self._delete(password='wrong').status_code, 401)
        self.assertEqual(self._delete(confirm='刪除').status_code, 400)
        user = User.objects.get(pk='U_DEL')
        self.assertEqual(user.email, 'del@test.com')
        self.assertIsNone(user.deleted_at)

    def test_too_many_wrong_passwords_are_blocked(self):
        for _ in range(10):
            self._delete(password='wrong')
        self.assertEqual(self._delete().status_code, 429)
        self.assertIsNone(User.objects.get(pk='U_DEL').deleted_at)


class FinancialRecordTests(AccountDeletionBase):
    def test_koc_with_paid_records_keeps_name_form_and_payout(self):
        form = RemunerationForm.objects.create(
            koc=self.koc, amount=100, status='approved', submitted_at=timezone.now(),
            bank_code='822', bank_account='00123456789012',
        )
        payout = Payouts.objects.create(
            koc=self.user, amount=100, status='completed', payout_date='2026-11-01',
            bank_code='822', bank_account='00123456789012',
        )
        mission = self._mission()
        earning = Earnings.objects.create(user=self.user, kocmission=mission, amount=100, status='transferred')
        self.assertTrue(self._check().data['financial_records'])

        self.assertEqual(self._delete().status_code, 200)

        user = User.objects.get(pk='U_DEL')
        self.assertEqual(user.name, '本名')
        self.assertEqual(user.phone, '')
        self.assertTrue(AccountDeletionLog.objects.get(user_id='U_DEL').financial_records_kept)
        self.assertEqual(RemunerationForm.objects.get(pk=form.pk).bank_account, '00123456789012')
        self.assertEqual(Payouts.objects.get(pk=payout.pk).bank_account, '00123456789012')
        self.assertTrue(Earnings.objects.filter(pk=earning.pk).exists())
        self.assertEqual(KOC.objects.get(pk='K_DEL').bank_account, '')

    def test_coupons_are_disabled_and_pending_applications_cancelled(self):
        mission = self._mission()
        coupon = CouponNew.objects.create(kocmission=mission, promotion_code='DELCODE', status='active')
        pending = Application.objects.create(koc=self.koc, campaign=mission.application.campaign, status='pending')
        self.assertEqual(self._delete().status_code, 200)
        self.assertEqual(CouponNew.objects.get(pk=coupon.pk).status, 'disabled')
        self.assertEqual(Application.objects.get(pk=pending.pk).status, 'cancelled')


class BlockerTests(AccountDeletionBase):
    def _assert_blocked(self, text):
        check = self._check()
        self.assertTrue(any(text in item for item in check.data['blockers']), check.data)
        response = self._delete()
        self.assertEqual(response.status_code, 409, response.content)
        self.assertIsNone(User.objects.get(pk='U_DEL').deleted_at)
        self.assertEqual(User.objects.get(pk='U_DEL').email, 'del@test.com')

    def test_no_blockers_for_plain_account(self):
        self.assertEqual(self._check().data['blockers'], [])

    def test_paid_order_in_progress_blocks(self):
        Order.objects.create(user=self.user, total_amount=100, order_status='pending', payment_status='paid')
        self._assert_blocked('進行中的訂單')

    def test_unpaid_order_does_not_block(self):
        Order.objects.create(user=self.user, total_amount=100, order_status='pending', payment_status='unpaid')
        self.assertEqual(self._check().data['blockers'], [])

    def test_open_return_blocks(self):
        order = Order.objects.create(user=self.user, total_amount=100, order_status='completed', payment_status='paid')
        ReturnRequest.objects.create(order=order, user=self.user, status='requested', requested_amount=100)
        self._assert_blocked('退貨')

    def test_active_mission_blocks(self):
        self._mission(stage='promoting')
        self._assert_blocked('推廣任務')

    def test_unpaid_earning_blocks(self):
        Earnings.objects.create(user=self.user, kocmission=self._mission(), amount=100, status='withdrawable')
        self._assert_blocked('分潤')

    def test_pending_payout_blocks(self):
        Payouts.objects.create(koc=self.user, amount=100, status='pending', payout_date='2026-11-01')
        self._assert_blocked('撥款')

    def test_form_under_review_blocks(self):
        RemunerationForm.objects.create(koc=self.koc, amount=100, status='pending_review', submitted_at=timezone.now())
        self._assert_blocked('勞務報酬單')

    def test_wallet_balance_blocks(self):
        KocWallet.objects.create(koc=self.koc, balance_available=100)
        self._assert_blocked('錢包')
