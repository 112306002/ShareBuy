"""
推廣任務申請條款（constants.MISSION_TERMS）：

1. KOC 每次申請任務都要同意當下版本的條款，沒同意或版本不符就不能申請
2. 同意紀錄（MissionTermsConsent）和申請一起建立，一筆申請一筆紀錄，保留版本、IP 與瀏覽器資訊
"""
from datetime import timedelta
from decimal import Decimal

from django.test import TestCase
from django.utils import timezone

from api.models import (
    KOC, Application, CampaignProduct, Campaigns, MissionTermsConsent, Order, OrderItem, Product, User, Vendor,
)
from api.test_auth_helpers import AuthClient
from api.views.constants import MISSION_TERMS, MISSION_TERMS_VERSION


class MissionTermsConsentTest(TestCase):
    def setUp(self):
        self.vendor = Vendor.objects.create(vendor_id='V00001', company_name='水壺廠', contact_name='王', email='v@t.test',
                                            password='x', tax_id='1', status='approved')
        now = timezone.now()
        self.product = Product.objects.create(vendor_id='V00001', product_name='保溫水壺', price=590, stock=5, status='active')
        self.campaigns = []
        for name in ('保溫水壺推廣', '保溫水壺秋季推廣'):
            campaign = Campaigns.objects.create(vendor=self.vendor, name=name, budget=1000, reward_type='cash',
                                                start_date=now - timedelta(days=3), end_date=now + timedelta(days=10))
            CampaignProduct.objects.create(campaign=campaign, product=self.product, discount_type='percent',
                                           discount_value=10)
            self.campaigns.append(campaign)
        user = User.objects.create(role='koc', name='KOC', email='k@t.test', password='x', phone='0900')
        self.koc = KOC.objects.create(user=user, approval_status='approved')
        self.order = Order.objects.create(user=user, total_amount=Decimal('590'), shipping_fee=Decimal('0'))
        OrderItem.objects.create(order=self.order, product=self.product, quantity=1, unit_price=590, subtotal=590)
        self.client = AuthClient(user=user)

    def _apply(self, campaign, **extra):
        return self.client.post('/api/koc/application/applyMission', {
            'koc_id': self.koc.koc_id, 'order_id': str(self.order.order_id), 'campaign_id': str(campaign.campaign_id),
            **extra,
        }, content_type='application/json', HTTP_USER_AGENT='TestBrowser/1.0', REMOTE_ADDR='203.0.113.5')

    def test_terms_endpoint_returns_current_version(self):
        res = self.client.get('/api/koc/application/missionTerms')
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()['terms_version'], MISSION_TERMS_VERSION)
        self.assertEqual(len(res.json()['sections']), len(MISSION_TERMS))

    def test_apply_without_agreeing_is_rejected(self):
        res = self._apply(self.campaigns[0])
        self.assertEqual(res.status_code, 400)
        res = self._apply(self.campaigns[0], agree_terms='true', terms_version=MISSION_TERMS_VERSION)
        self.assertEqual(res.status_code, 400)
        self.assertFalse(Application.objects.exists())
        self.assertFalse(MissionTermsConsent.objects.exists())

    def test_apply_with_outdated_version_is_rejected(self):
        res = self._apply(self.campaigns[0], agree_terms=True, terms_version='0.9')
        self.assertEqual(res.status_code, 409)
        self.assertFalse(Application.objects.exists())

    def test_each_application_records_its_own_consent(self):
        for campaign in self.campaigns:
            res = self._apply(campaign, agree_terms=True, terms_version=MISSION_TERMS_VERSION)
            self.assertEqual(res.status_code, 200, res.content)
            consent = MissionTermsConsent.objects.get(application_id=res.json()['application_id'])
            self.assertEqual(consent.koc_id, self.koc.koc_id)
            self.assertEqual(consent.terms_version, MISSION_TERMS_VERSION)
            self.assertEqual(consent.ip_address, '203.0.113.5')
            self.assertEqual(consent.user_agent, 'TestBrowser/1.0')
        self.assertEqual(MissionTermsConsent.objects.count(), 2)
