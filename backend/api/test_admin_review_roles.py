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
