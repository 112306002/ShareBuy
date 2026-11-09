from datetime import timedelta
from io import StringIO

from django.contrib.auth.hashers import make_password
from django.core.management import call_command
from django.utils import timezone

from api.auth_tokens import issue_admin_token
from api.models import AdminAuditLogs, Admins, Campaigns, CouponNew, Earnings, KOCMissionNew, Order
from api.test_expired_coupon_commission import CODE, ExpiredCouponBase
from api.views.constants import sync_expired_promoting_missions


class PromoDaysTests(ExpiredCouponBase):
    """end_date 是申請截止日，推廣期要到 end_date + promo_days 才結束"""

    def _set_end(self, days_ago, promo_days):
        Campaigns.objects.filter(pk=self.campaign.pk).update(
            end_date=timezone.now() - timedelta(days=days_ago), promo_days=promo_days,
        )
        sync_expired_promoting_missions()
        self.mission.refresh_from_db()
        self.coupon.refresh_from_db()

    def test_still_promoting_within_promo_days(self):
        self._set_end(days_ago=2, promo_days=7)
        self.assertEqual(self.mission.stage, 'promoting')
        self.assertEqual(self.coupon.status, 'active')
        # 申請截止後活動本身關閉報名
        self.assertEqual(Campaigns.objects.get(pk=self.campaign.pk).status, 'closed')

    def test_ends_after_promo_days(self):
        self._set_end(days_ago=9, promo_days=7)
        self.assertEqual(self.mission.stage, 'completed')
        self.assertIsNone(self.mission.end_reason)
        self.assertEqual(self.coupon.status, 'expired')

    def test_order_during_promo_days_can_use_code_and_earn(self):
        self._set_end(days_ago=2, promo_days=7)
        order = self._order()
        self._complete(order)
        self.assertTrue(Earnings.objects.filter(order=order).exists())


class AdminCloseCommissionTests(ExpiredCouponBase):
    def setUp(self):
        super().setUp()
        self.admin = Admins.objects.create(name='營運', email='ops@test.com', password=make_password('x'), role='super_admin')

    def _close(self):
        response = self.client.post(
            '/api/platform/kocmission/forceClose',
            {'Admin_id': self.admin.pk, 'KOCMission_id': self.mission.pk, 'Reason': '違反合作規範，強制終止'},
            content_type='application/json', HTTP_AUTHORIZATION=f'Bearer {issue_admin_token(self.admin)}',
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.coupon.refresh_from_db()

    def test_order_placed_before_close_gets_commission(self):
        order = self._order()
        self._close()
        self.assertEqual(self.coupon.status, 'inactive')
        self.assertIsNotNone(self.coupon.deactivated_at)
        self._complete(order)
        self.assertEqual(Earnings.objects.get(order=order).amount, 27)

    def test_order_placed_after_close_gets_nothing(self):
        self._close()
        order = self._order()
        Order.objects.filter(pk=order.pk).update(created_at=timezone.now() + timedelta(minutes=1))
        order.refresh_from_db()
        self._complete(order)
        self.assertFalse(Earnings.objects.filter(order=order).exists())

    def test_other_stops_still_get_nothing(self):
        order = self._order()
        KOCMissionNew.objects.filter(pk=self.mission.pk).update(stage='completed', end_reason='koc_returned')
        CouponNew.objects.filter(pk=self.coupon.pk).update(status='inactive', deactivated_at=timezone.now())
        self._complete(order)
        self.assertFalse(Earnings.objects.filter(order=order).exists())


class BackfillAdminCloseTests(ExpiredCouponBase):
    def test_uses_audit_log_time_for_old_closures(self):
        admin = Admins.objects.create(name='營運', email='ops2@test.com', password='x', role='super_admin')
        order = self._order()
        Order.objects.filter(pk=order.pk).update(order_status='completed', completed_at=timezone.now())
        KOCMissionNew.objects.filter(pk=self.mission.pk).update(stage='completed', end_reason='admin_closed')
        CouponNew.objects.filter(pk=self.coupon.pk).update(status='inactive', deactivated_at=None)
        log = AdminAuditLogs.objects.create(admin_id=admin, action_type='admin_close_mission', tasks_id=str(self.mission.pk))
        AdminAuditLogs.objects.filter(pk=log.pk).update(created_at=timezone.now() + timedelta(minutes=5))

        out = StringIO()
        call_command('backfill_expired_coupon_commissions', stdout=out)
        self.assertIn('已補發 1 筆', out.getvalue())
        self.assertTrue(Earnings.objects.filter(order=order).exists())
        self.assertIsNotNone(CouponNew.objects.get(promotion_code=CODE).deactivated_at)
