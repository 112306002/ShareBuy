"""
系統操作紀錄：

1. 超級管理員看得到所有管理員的紀錄，可依管理員、角色篩選；其他角色只看得到自己的
2. 操作類型、操作對象都顯示中文；tasks_id 依操作類型標成撥款批次、退貨單等
3. 舊功能留下的紀錄標成「（舊）」並註記 Is_legacy_action
"""
from django.test import RequestFactory, TestCase

from api.models import KOC, Admins, AdminAuditLogs, User, Vendor
from api.views.platform import get_audit_logs


class AuditLogsTest(TestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.super_admin = Admins.objects.create(name='老闆', email='s@a.test', password='x', role='Super Admin',
                                                 status='active')
        self.reviewer = Admins.objects.create(name='審核員', email='r@a.test', password='x', role='reviewer',
                                              status='active')
        self.support = Admins.objects.create(name='客服', email='c@a.test', password='x', role='support', status='active')
        vendor = Vendor.objects.create(vendor_id='V00001', company_name='水壺廠', contact_name='王', email='v@a.test',
                                       password='x', tax_id='1', status='approved')
        koc_user = User.objects.create(role='koc', name='小美', email='k@a.test', password='x', phone='0900')
        koc = KOC.objects.create(user=koc_user, approval_status='approved')
        AdminAuditLogs.objects.create(admin_id=self.reviewer, action_type='approve_koc', koc=koc)
        AdminAuditLogs.objects.create(admin_id=self.support, action_type='return_refund', vendor=vendor,
                                      tasks_id='8f2c-return')
        AdminAuditLogs.objects.create(admin_id=self.super_admin, action_type='settle_vendor_earnings')

    def _get(self, admin, **params):
        res = get_audit_logs(self.factory.get('/', {'Admin_id': admin.admin_id, **params}))
        self.assertEqual(res.status_code, 200, res.data)
        return res.data

    def test_super_admin_sees_everyone_and_can_filter(self):
        self.assertEqual(len(self._get(self.super_admin)), 3)
        self.assertEqual(
            [log['Admin_name'] for log in self._get(self.super_admin, Operator_id=self.support.admin_id)], ['客服']
        )
        self.assertEqual(
            [log['Admin_name'] for log in self._get(self.super_admin, Operator_role='super_admin')], ['老闆']
        )

    def test_other_roles_only_see_their_own(self):
        self.assertEqual([log['Admin_name'] for log in self._get(self.reviewer)], ['審核員'])
        # Operator_id 對非超級管理員無效
        self.assertEqual(
            [log['Admin_name'] for log in self._get(self.reviewer, Operator_id=self.support.admin_id)], ['審核員']
        )

    def test_labels_and_targets(self):
        logs = {log['Action_type']: log for log in self._get(self.super_admin)}
        refund = logs['return_refund']
        self.assertEqual(refund['Action_label'], '確認退貨退款')
        self.assertEqual(refund['Admin_role_label'], '平台客服')
        self.assertEqual(refund['Targets'], [{'label': '廠商', 'value': '水壺廠'}, {'label': '退貨單', 'value': '8f2c-return'}])
        self.assertEqual(logs['approve_koc']['Targets'], [{'label': 'KOC', 'value': '小美'}])
        legacy = logs['settle_vendor_earnings']
        self.assertEqual(legacy['Action_label'], '結算廠商收入（舊）')
        self.assertTrue(legacy['Is_legacy_action'])
        self.assertEqual(legacy['Admin_role_label'], '超級管理員')
