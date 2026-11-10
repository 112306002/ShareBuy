"""
KOC 申請推廣任務前要同意《分享夥伴推廣任務申請暨內容責任確認條款》：

1. GET koc/application/applyTerms 回傳目前版本、重點、勾選項目與完整條款
2. 申請沒帶 terms_version / terms_agreed → 400，不建立申請
3. 帶的是舊版本 → 409，前端要重新讀條款
4. 同意後建立申請，同時寫一筆 MissionApplyTermsConsent（版本、雜湊、IP、UA）
5. 同一筆訂單重複申請只回傳既有申請，不重複寫同意紀錄
6. 退件申請被 KOC 移除後，同意紀錄仍保留（application 變 null，活動／訂單編號還在）
"""
from datetime import timedelta
from decimal import Decimal

from django.test import TestCase
from django.utils import timezone

from api.models import (
    KOC, Application, CampaignProduct, Campaigns, MissionApplyTermsConsent, Order, OrderItem, Product, User, Vendor,
)
from api.test_auth_helpers import AuthClient
from api.views.constants import (
    MISSION_APPLY_TERMS,
    MISSION_APPLY_TERMS_HASH,
    MISSION_APPLY_TERMS_VERSION,
)

APPLY_URL = '/api/koc/application/applyMission'
TERMS_URL = '/api/koc/application/applyTerms'


class MissionApplyTermsTest(TestCase):
    def setUp(self):
        self.vendor = Vendor.objects.create(vendor_id='V00001', company_name='水壺廠', contact_name='王', email='v@t.test',
                                            password='x', tax_id='1', status='approved')
        now = timezone.now()
        self.product = Product.objects.create(vendor_id='V00001', product_name='保溫水壺', price=590, stock=5,
                                              status='active')
        self.campaign = Campaigns.objects.create(vendor=self.vendor, name='保溫水壺推廣', budget=1000, reward_type='cash',
                                                 start_date=now - timedelta(days=3), end_date=now + timedelta(days=10))
        CampaignProduct.objects.create(campaign=self.campaign, product=self.product, discount_type='percent',
                                       discount_value=10)
        self.user = User.objects.create(role='koc', name='小美', email='k@t.test', password='x', phone='0900')
        self.koc = KOC.objects.create(user=self.user, approval_status='approved')
        self.order = Order.objects.create(user=self.user, total_amount=Decimal('590'), shipping_fee=Decimal('0'),
                                          order_status='completed')
        OrderItem.objects.create(order=self.order, product=self.product, quantity=1, unit_price=590, subtotal=590)
        self.client = AuthClient(user=self.user)

    def _apply(self, **extra):
        body = {
            'koc_id': self.koc.koc_id,
            'order_id': str(self.order.order_id),
            'campaign_id': str(self.campaign.campaign_id),
        }
        body.update(extra)
        return self.client.post(APPLY_URL, body, content_type='application/json',
                                HTTP_USER_AGENT='pytest-agent', HTTP_X_FORWARDED_FOR='203.0.113.9, 10.0.0.1')

    def test_terms_endpoint(self):
        res = self.client.get(TERMS_URL)
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertEqual(data['terms_version'], MISSION_APPLY_TERMS_VERSION)
        self.assertEqual(len(data['sections']), 8)
        self.assertEqual(data['sections'], MISSION_APPLY_TERMS)
        self.assertEqual(len(data['acks']), 2)
        self.assertTrue(data['summary'])

    def test_terms_endpoint_requires_login(self):
        res = AuthClient().get(TERMS_URL)
        self.assertEqual(res.status_code, 401)

    def test_apply_without_terms_is_rejected(self):
        res = self._apply()
        self.assertEqual(res.status_code, 400)
        self.assertTrue(res.json()['need_terms'])
        res = self._apply(terms_version=MISSION_APPLY_TERMS_VERSION, terms_agreed=False)
        self.assertEqual(res.status_code, 400)
        self.assertFalse(Application.objects.exists())
        self.assertFalse(MissionApplyTermsConsent.objects.exists())

    def test_apply_with_outdated_terms_is_conflict(self):
        res = self._apply(terms_version='0.9', terms_agreed=True)
        self.assertEqual(res.status_code, 409)
        self.assertEqual(res.json()['terms_version'], MISSION_APPLY_TERMS_VERSION)
        self.assertFalse(Application.objects.exists())

    def test_apply_records_consent(self):
        res = self._apply(terms_version=MISSION_APPLY_TERMS_VERSION, terms_agreed=True)
        self.assertEqual(res.status_code, 200, res.content)
        app = Application.objects.get()
        consent = MissionApplyTermsConsent.objects.get()
        self.assertEqual(consent.user_id, self.user.user_id)
        self.assertEqual(consent.application_id, app.application_id)
        self.assertEqual(consent.terms_version, MISSION_APPLY_TERMS_VERSION)
        self.assertEqual(consent.content_hash, MISSION_APPLY_TERMS_HASH)
        self.assertEqual(consent.campaign_id_snapshot, str(self.campaign.campaign_id))
        self.assertEqual(consent.order_id_snapshot, str(self.order.order_id))
        self.assertEqual(consent.ip_address, '203.0.113.9')
        self.assertEqual(consent.user_agent, 'pytest-agent')

    def test_string_true_is_accepted(self):
        res = self._apply(terms_version=MISSION_APPLY_TERMS_VERSION, terms_agreed='true')
        self.assertEqual(res.status_code, 200)

    def test_duplicate_apply_does_not_duplicate_consent(self):
        self._apply(terms_version=MISSION_APPLY_TERMS_VERSION, terms_agreed=True)
        res = self._apply(terms_version=MISSION_APPLY_TERMS_VERSION, terms_agreed=True)
        self.assertEqual(res.json()['err'], '此訂單已申請過該活動')
        self.assertEqual(MissionApplyTermsConsent.objects.count(), 1)

    def test_consent_survives_removed_application(self):
        self._apply(terms_version=MISSION_APPLY_TERMS_VERSION, terms_agreed=True)
        app = Application.objects.get()
        app.status = 'rejected'
        app.save()
        res = self.client.delete(f'/api/koc/application/remove/{app.application_id}',
                                 QUERY_STRING=f'user_id={self.user.user_id}')
        self.assertIn(res.status_code, (200, 204), res.content)
        self.assertFalse(Application.objects.exists())
        consent = MissionApplyTermsConsent.objects.get()
        self.assertIsNone(consent.application_id)
        self.assertEqual(consent.campaign_id_snapshot, str(self.campaign.campaign_id))

    def test_cannot_apply_with_someone_elses_order(self):
        other_user = User.objects.create(role='koc', name='路人', email='other@t.test', password='x', phone='0911')
        other_order = Order.objects.create(user=other_user, total_amount=Decimal('590'), shipping_fee=Decimal('0'),
                                           order_status='completed')
        OrderItem.objects.create(order=other_order, product=self.product, quantity=1, unit_price=590, subtotal=590)

        res = self._apply(order_id=str(other_order.order_id), terms_version=MISSION_APPLY_TERMS_VERSION,
                          terms_agreed=True)
        self.assertEqual(res.status_code, 400)
        self.assertFalse(Application.objects.exists())

    def test_cannot_apply_with_cancelled_order(self):
        self.order.order_status = 'cancelled'
        self.order.save(update_fields=['order_status'])

        res = self._apply(terms_version=MISSION_APPLY_TERMS_VERSION, terms_agreed=True)
        self.assertEqual(res.status_code, 400)
        self.assertFalse(Application.objects.exists())

    def test_terms_hash_is_stable(self):
        from api.views.constants import _mission_apply_terms_hash
        self.assertEqual(_mission_apply_terms_hash(), MISSION_APPLY_TERMS_HASH)
        self.assertEqual(len(MISSION_APPLY_TERMS_HASH), 64)