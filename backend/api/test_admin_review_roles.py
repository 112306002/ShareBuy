"""
KOC / 廠商的核准、退回只有 super_admin / reviewer 能做；finance 帳號呼叫要被 403 擋下，
而且資料不能被改到。
"""
from django.test import TestCase, RequestFactory

from api.models import Admins, KOC, User, Vendor
from api.views.platform import admin_vendor_audit, admin_vendor_review, koc_approve, koc_reject


class AdminReviewRoleTest(TestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.finance = Admins.objects.create(
            name='財務', email='f@test.com', password='x', role='finance', status='active')
        self.reviewer = Admins.objects.create(
            name='審核', email='r@test.com', password='x', role='reviewer', status='active')
        self.vendor = Vendor.objects.create(
            vendor_id='V00001', company_name='測試廠商', contact_name='聯絡人',
            email='v1@test.com', password='x', tax_id='12345678', status='pending',
        )
        user = User.objects.create(
            role='0', name='申請人', email='koc@test.com', password='x', phone='0911111111')
        self.koc = KOC.objects.create(koc_id='KOC001', user=user)

    def _call(self, view, data, method='post'):
        request = getattr(self.factory, method)('/', data, content_type='application/json')
        return view(request)

    def test_finance_cannot_review(self):
        cases = [
            (koc_approve, {'koc_id': self.koc.koc_id, 'admin_id': self.finance.admin_id}, 'post'),
            (koc_reject, {'koc_id': self.koc.koc_id, 'admin_id': self.finance.admin_id,
                          'reject_reason': '資料不完整'}, 'post'),
            (admin_vendor_audit, {'Admin_id': self.finance.admin_id, 'Vendor_id': self.vendor.vendor_id,
                                  'Action_type': 'approve_vendor'}, 'post'),
            (admin_vendor_review, {'Admin_id': self.finance.admin_id, 'Vendor_id': self.vendor.vendor_id,
                                   'Status': 'approved'}, 'patch'),
        ]
        for view, data, method in cases:
            res = self._call(view, data, method)
            self.assertEqual(res.status_code, 403, view.__name__)

        self.vendor.refresh_from_db()
        self.assertEqual(self.vendor.status, 'pending')
        self.koc.user.refresh_from_db()
        self.assertEqual(self.koc.user.role, '0')

    def test_reviewer_can_review_vendor(self):
        res = self._call(admin_vendor_review, {
            'Admin_id': self.reviewer.admin_id, 'Vendor_id': self.vendor.vendor_id, 'Status': 'approved',
        }, 'patch')
        self.assertNotEqual(res.status_code, 403, res.data)


class ReviewerReadApiRoleTest(TestCase):
    """審核員頁面背後的查詢 API：只給 super_admin / reviewer；共用頁面所有管理員都能用。"""

    def setUp(self):
        from api.views import platform as views
        from api.views import support
        self.views = views
        self.support = support
        self.factory = RequestFactory()
        make = lambda role: Admins.objects.create(
            name=role, email=f'{role}@roles.test', password='x', role=role, status='active')
        self.reviewer = make('reviewer')
        self.finance = make('finance')
        self.catalog = make('catalog')

    def _get(self, view, admin=None, **params):
        if admin is not None:
            params['Admin_id'] = admin.admin_id
        return view(self.factory.get('/', params))

    def test_review_only_apis(self):
        v = self.views
        for view in (v.admin_vendor_detail, v.koc_get_pending_list, v.koc_get_list, v.koc_get_detail,
                     v.get_consumers, v.get_consumer_orders, v.get_all_missions, v.get_earnings_tracking):
            for admin in (self.finance, self.catalog):
                self.assertEqual(self._get(view, admin).status_code, 403, view.__name__)
            self.assertEqual(self._get(view).status_code, 400, view.__name__)  # 沒帶 Admin_id
            self.assertNotEqual(self._get(view, self.reviewer).status_code, 403, view.__name__)

    def test_support_chat_is_for_support_role(self):
        support_admin = Admins.objects.create(
            name='客服', email='support@roles.test', password='x', role='support', status='active')
        for admin in (self.reviewer, self.finance, self.catalog):
            self.assertEqual(self._get(self.support.admin_support_get_rooms, admin).status_code, 403)
        res = self._get(self.support.admin_support_get_rooms, support_admin, participant_type='vendor')
        self.assertEqual(res.status_code, 200)

    def test_vendor_list_allows_catalog(self):
        self.assertEqual(self._get(self.views.admin_vendor_list, self.catalog).status_code, 200)
        self.assertEqual(self._get(self.views.admin_vendor_list, self.finance).status_code, 403)

    def test_shared_pages_allow_every_admin_role(self):
        for admin in (self.reviewer, self.finance, self.catalog):
            self.assertEqual(self._get(self.views.get_audit_logs, admin).status_code, 200)
            self.assertEqual(self._get(self.views.admin_overview, admin).status_code, 200)
        self.assertEqual(self._get(self.views.get_audit_logs).status_code, 400)


class ReviewDashboardTest(TestCase):
    def setUp(self):
        from datetime import timedelta
        from django.utils import timezone
        from api.models import Application, Campaigns, KOCMissionNew, SupportChatRoom, SupportMessage

        self.factory = RequestFactory()
        self.reviewer = Admins.objects.create(
            name='審核', email='r@dash.test', password='x', role='reviewer', status='active')
        self.catalog = Admins.objects.create(
            name='上架', email='c@dash.test', password='x', role='catalog', status='active')

        Vendor.objects.create(
            vendor_id='V00009', company_name='待審廠商', contact_name='x',
            email='pending@dash.test', password='x', tax_id='87654321', status='pending')
        approved = Vendor.objects.create(
            vendor_id='V00010', company_name='已通過廠商', contact_name='x',
            email='ok@dash.test', password='x', tax_id='11223344', status='approved')

        user = User.objects.create(role='0', name='新KOC', email='k@dash.test', password='x', phone='0900')
        koc = KOC.objects.create(koc_id='KOC900', user=user, approval_status='pending')
        campaign = Campaigns.objects.create(
            vendor=approved, name='秋季活動', reward_type='commission',
            start_date=timezone.now(), end_date=timezone.now() + timedelta(days=30))
        Application.objects.create(koc=koc, campaign=campaign, status='pending')
        approved_app = Application.objects.create(koc=koc, campaign=campaign, status='approved')
        KOCMissionNew.objects.create(
            application=approved_app, koc=koc, stage='writing',
            submission_deadline_at=timezone.now() - timedelta(days=1))
        KOCMissionNew.objects.create(
            application=approved_app, koc=koc, stage='writing',
            submission_deadline_at=timezone.now() + timedelta(days=1))

        room = SupportChatRoom.objects.create(participant_type='vendor', participant_id=approved.vendor_id)
        SupportMessage.objects.create(room=room, sender_role='vendor', sender_id=approved.vendor_id, content='hi')
        SupportMessage.objects.create(room=room, sender_role='admin', sender_id='1', content='hello')

    def test_counts_and_previews(self):
        from api.views.platform import admin_review_dashboard
        res = admin_review_dashboard(self.factory.get('/', {'Admin_id': self.reviewer.admin_id}))
        self.assertEqual(res.status_code, 200, res.data)
        self.assertEqual(res.data['counts'], {
            'pending_vendors': 1,
            'pending_kocs': 1,
            'pending_applications': 1,
            'overdue_missions': 1,
            'pending_coupon_disables': 0,
        })
        self.assertEqual(res.data['pending_vendors'][0]['name'], '待審廠商')
        self.assertEqual(res.data['pending_applications'][0]['vendor_id'], 'V00010')

    def test_catalog_cannot_open_dashboard(self):
        from api.views.platform import admin_review_dashboard
        res = admin_review_dashboard(self.factory.get('/', {'Admin_id': self.catalog.admin_id}))
        self.assertEqual(res.status_code, 403)
