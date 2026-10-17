"""
Admin 代操廠商商品／活動管理 API 只有 super_admin / reviewer 能用；finance 帳號呼叫要被
403 擋下來，不能碰到底下 vendor.py 的商品／活動邏輯。
"""
from django.test import TestCase, RequestFactory

from api.models import Admins, Vendor
from api.views.platform import (
    admin_product_getlist,
    admin_product_create,
    admin_product_update,
    admin_product_update_status,
    admin_product_delete,
    admin_bundle_getlist,
    admin_bundle_create,
    admin_campaign_getlist,
    admin_campaign_create,
    admin_campaign_update,
    admin_campaign_delete,
    admin_application_getlist,
    admin_application_review,
    admin_vendor_koc_history,
)


class AdminCatalogRoleTest(TestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.finance = Admins.objects.create(
            name='財務', email='finance@test.com', password='x', role='finance', status='active')
        self.reviewer = Admins.objects.create(
            name='審核', email='reviewer@test.com', password='x', role='reviewer', status='active')
        self.vendor = Vendor.objects.create(
            vendor_id='V00001', company_name='測試廠商', contact_name='聯絡人',
            email='v1@test.com', password='x', tax_id='12345678', status='approved',
        )

    def _call(self, view, data, method='post'):
        if method == 'get':
            request = self.factory.get('/', data)
        else:
            request = getattr(self.factory, method)('/', data, content_type='application/json')
        return view(request)

    def test_finance_cannot_access_catalog_apis(self):
        write_cases = [
            (admin_product_create, {'Admin_id': self.finance.admin_id, 'vendor_id': self.vendor.vendor_id}),
            (admin_product_update, {'Admin_id': self.finance.admin_id, 'vendor_id': self.vendor.vendor_id}),
            (admin_product_update_status, {'Admin_id': self.finance.admin_id, 'vendor_id': self.vendor.vendor_id}),
            (admin_product_delete, {'Admin_id': self.finance.admin_id, 'vendor_id': self.vendor.vendor_id}),
            (admin_bundle_create, {'Admin_id': self.finance.admin_id, 'vendor_id': self.vendor.vendor_id}),
            (admin_campaign_create, {'Admin_id': self.finance.admin_id, 'vendor_id': self.vendor.vendor_id}),
            (admin_campaign_update, {'Admin_id': self.finance.admin_id, 'vendor_id': self.vendor.vendor_id}),
            (admin_campaign_delete, {'Admin_id': self.finance.admin_id, 'vendor_id': self.vendor.vendor_id}),
            (admin_application_review, {'Admin_id': self.finance.admin_id, 'vendor_id': self.vendor.vendor_id}),
        ]
        for view, data in write_cases:
            res = self._call(view, data, 'post')
            self.assertEqual(res.status_code, 403, view.__name__)

        read_cases = [
            (admin_product_getlist, {'Admin_id': self.finance.admin_id, 'vendor_id': self.vendor.vendor_id}),
            (admin_bundle_getlist, {'Admin_id': self.finance.admin_id, 'vendor_id': self.vendor.vendor_id}),
            (admin_campaign_getlist, {'Admin_id': self.finance.admin_id, 'vendor_id': self.vendor.vendor_id}),
            (admin_application_getlist, {'Admin_id': self.finance.admin_id, 'vendor_id': self.vendor.vendor_id}),
            (admin_vendor_koc_history, {'Admin_id': self.finance.admin_id, 'vendor_id': self.vendor.vendor_id}),
        ]
        for view, data in read_cases:
            res = self._call(view, data, 'get')
            self.assertEqual(res.status_code, 403, view.__name__)

    def test_reviewer_passes_role_check(self):
        # 只驗證角色檢查放行（不是 403），不深入驗證業務邏輯本身（那是 vendor.py 既有測試的責任）。
        res = self._call(
            admin_product_getlist,
            {'Admin_id': self.reviewer.admin_id, 'vendor_id': self.vendor.vendor_id},
            'get',
        )
        self.assertNotEqual(res.status_code, 403, res.data)

        res = self._call(
            admin_campaign_getlist,
            {'Admin_id': self.reviewer.admin_id, 'vendor_id': self.vendor.vendor_id},
            'get',
        )
        self.assertNotEqual(res.status_code, 403, res.data)
