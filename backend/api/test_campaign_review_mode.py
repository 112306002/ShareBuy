"""
活動的審核方式（Campaigns.review_mode，平台上架人員設定）：

1. vendor：KOC 申請後待廠商審核，廠商可以通過或拒絕
2. platform：KOC 一申請就自動通過（建立任務與優惠碼），廠商不能拒絕，平台仍可以
3. 改成 platform 時，還在等審核的申請一併自動通過；名額滿了的維持待審
"""
from datetime import timedelta
from decimal import Decimal

from django.test import TestCase
from django.utils import timezone

from api.models import (
    KOC, Admins, Application, CampaignProduct, Campaigns, CouponNew, KOCMissionNew, Order, OrderItem, Product,
    User, Vendor,
)
from api.test_auth_helpers import AuthClient
from api.views.platform import _set_campaign_review_mode


class CampaignReviewModeTest(TestCase):
    def setUp(self):
        self.vendor = Vendor.objects.create(vendor_id='V00001', company_name='水壺廠', contact_name='王', email='v@t.test',
                                            password='x', tax_id='1', status='approved')
        self.admin = Admins.objects.create(name='管理', email='a@t.test', password='x', role='super_admin', status='active')
        now = timezone.now()
        self.product = Product.objects.create(vendor_id='V00001', product_name='保溫水壺', price=590, stock=5, status='active')
        self.campaign = Campaigns.objects.create(vendor=self.vendor, name='保溫水壺推廣', budget=1000, reward_type='cash',
                                                 start_date=now - timedelta(days=3), end_date=now + timedelta(days=10))
        CampaignProduct.objects.create(campaign=self.campaign, product=self.product, discount_type='percent',
                                       discount_value=10)
        self.kocs = [self._koc(i) for i in range(3)]

    def _koc(self, index):
        user = User.objects.create(role='koc', name=f'KOC{index}', email=f'k{index}@t.test', password='x',
                                   phone=f'09{index}')
        koc = KOC.objects.create(user=user, approval_status='approved')
        order = Order.objects.create(user=user, total_amount=Decimal('590'), shipping_fee=Decimal('0'))
        OrderItem.objects.create(order=order, product=self.product, quantity=1, unit_price=590, subtotal=590)
        return koc, order

    def _apply(self, index):
        koc, order = self.kocs[index]
        client = AuthClient(user=koc.user)
        return client.post('/api/koc/application/applyMission', {
            'koc_id': koc.koc_id, 'order_id': str(order.order_id), 'campaign_id': str(self.campaign.campaign_id),
        }, content_type='application/json')

    def _review(self, application_id, result, platform=False):
        client = AuthClient(vendor=self.vendor, admin=self.admin)
        url = '/api/platform/application/review' if platform else '/api/vendor/application/review'
        return client.post(url, {
            'Admin_id': self.admin.admin_id, 'vendor_id': 'V00001', 'application_id': application_id,
            'status': result, 'reject_reason': '不符合',
        }, content_type='application/json')

    def test_vendor_mode_waits_for_vendor(self):
        res = self._apply(0)
        self.assertEqual(res.json()['status'], 'pending')
        application_id = res.json()['application_id']
        self.assertEqual(self._review(application_id, 'rejected').status_code, 200)

    def test_platform_mode_auto_approves_and_vendor_cannot_reject(self):
        self.campaign.review_mode = 'platform'
        self.campaign.save(update_fields=['review_mode'])

        res = self._apply(0)
        self.assertEqual(res.json()['status'], 'approved', res.content)
        application = Application.objects.get(pk=res.json()['application_id'])
        mission = KOCMissionNew.objects.get(application=application)
        self.assertEqual(mission.stage, 'publishing')
        self.assertTrue(CouponNew.objects.filter(kocmission=mission, status='active').exists())

        # 平台審核的活動，廠商不能拒絕；平台可以
        pending = Application.objects.create(koc=self.kocs[1][0], order=self.kocs[1][1], campaign=self.campaign)
        self.assertEqual(self._review(pending.application_id, 'rejected').status_code, 403)
        self.assertEqual(self._review(pending.application_id, 'rejected', platform=True).status_code, 200)

        res = AuthClient(vendor=self.vendor).get('/api/vendor/application/getlist', {'vendor_id': 'V00001'})
        self.assertEqual({a['review_mode'] for a in res.json()['applications']}, {'platform'})

    def test_switch_to_platform_approves_pending_within_limit(self):
        self.campaign.recruit_limit = 2
        self.campaign.save(update_fields=['recruit_limit'])
        for index in range(3):
            self.assertEqual(self._apply(index).json()['status'], 'pending')

        self.assertEqual(_set_campaign_review_mode(self.campaign.campaign_id, 'platform'), 2)
        statuses = sorted(Application.objects.filter(campaign=self.campaign).values_list('status', flat=True))
        self.assertEqual(statuses, ['approved', 'approved', 'pending'])
