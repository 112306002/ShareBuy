from datetime import timedelta

from django.contrib.auth.hashers import make_password
from django.test import TestCase
from django.utils import timezone

from api.auth_tokens import issue_admin_token, issue_vendor_token
from api.models import (
    KOC, Admins, Application, CampaignEndRequest, CampaignProduct, Campaigns, CouponNew, Earnings, KOCMissionNew,
    Notification, Order, OrderItem, Product, User, Vendor,
)
from api.views.constants import MISSION_APPLY_TERMS, VENDOR_CAMPAIGN_TERMS_VERSION

REASON = '商品停產，無法繼續供貨，需要提前結束活動'


class CampaignEndBase(TestCase):
    def setUp(self):
        self.vendor = Vendor.objects.create(
            vendor_id='V00033', company_name='廠商', contact_name='聯絡人', email='end@test.com',
            password=make_password('x'), tax_id='12345678', status='approved',
        )
        self.product = Product.objects.create(
            vendor_id=self.vendor.vendor_id, product_name='商品', price=1000, stock=99, status='active',
        )
        now = timezone.now()
        self.campaign = Campaigns.objects.create(
            vendor=self.vendor, name='活動', reward_type='commission', budget=0, status='active',
            start_date=now - timedelta(days=5), end_date=now + timedelta(days=20), promo_days=7,
            commission_mode='progressive', commission_tiers=[[10, '3'], [50, '5'], [None, '7']],
        )
        CampaignProduct.objects.create(campaign=self.campaign, product=self.product, discount_type='percentage', discount_value=10)
        self.koc_user = User.objects.create(role='koc', name='KOC', email='kocend@test.com', password='x', phone='09')
        self.koc = KOC.objects.create(user=self.koc_user, approval_status='approved')
        application = Application.objects.create(koc=self.koc, campaign=self.campaign, status='approved')
        self.mission = KOCMissionNew.objects.create(application=application, koc=self.koc, stage='promoting')
        self.coupon = CouponNew.objects.create(kocmission=self.mission, promotion_code='ENDCODE', status='active')
        self.buyer = User.objects.create(role='consumer', name='買家', email='buyer@end.test', password='x', phone='09')
        self.admin = Admins.objects.create(name='上架', email='cat@test.com', password=make_password('x'), role='catalog')
        self.vendor_auth = {'HTTP_AUTHORIZATION': f'Bearer {issue_vendor_token(self.vendor)}'}
        self.admin_auth = {'HTTP_AUTHORIZATION': f'Bearer {issue_admin_token(self.admin)}'}

    def _request_end(self, reason=REASON):
        return self.client.post(
            '/api/vendor/campaign/endRequest',
            {'vendor_id': self.vendor.vendor_id, 'campaign_id': str(self.campaign.campaign_id), 'reason': reason},
            content_type='application/json', **self.vendor_auth,
        )

    def _review(self, request_id, action, note=''):
        return self.client.post(
            '/api/platform/campaign/endRequests/review',
            {'Admin_id': self.admin.pk, 'request_id': request_id, 'action': action, 'review_note': note},
            content_type='application/json', **self.admin_auth,
        )

    def _order(self):
        order = Order.objects.create(
            user=self.buyer, total_amount=900, promotion_code='ENDCODE', order_status='shipped', payment_status='paid',
        )
        OrderItem.objects.create(order=order, product=self.product, quantity=1, unit_price=1000, subtotal=900)
        return order

    def _complete(self, order):
        order.refresh_from_db()
        order.order_status = 'completed'
        order.completed_at = timezone.now()
        order.save(update_fields=['order_status', 'completed_at'])


class VendorCannotDelistTests(CampaignEndBase):
    def test_vendor_delist_and_relist_are_blocked(self):
        for action in ('delist', 'relist'):
            response = self.client.post(
                f'/api/vendor/campaign/{action}',
                {'vendor_id': self.vendor.vendor_id, 'campaign_id': str(self.campaign.campaign_id)},
                content_type='application/json', **self.vendor_auth,
            )
            self.assertEqual(response.status_code, 403, action)
        self.assertEqual(Campaigns.objects.get(pk=self.campaign.pk).status, 'active')


class EndRequestTests(CampaignEndBase):
    def test_request_needs_reason(self):
        self.assertEqual(self._request_end('太短').status_code, 400)

    def test_request_does_not_end_campaign_by_itself(self):
        response = self._request_end()
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(Campaigns.objects.get(pk=self.campaign.pk).status, 'active')
        self.assertEqual(CouponNew.objects.get(pk=self.coupon.pk).status, 'active')

    def test_only_one_pending_request(self):
        self._request_end()
        self.assertEqual(self._request_end().status_code, 400)

    def test_other_vendor_cannot_request(self):
        other = Vendor.objects.create(vendor_id='V00034', company_name='別家', contact_name='x', email='o@test.com',
                                      password='x', tax_id='87654321', status='approved')
        response = self.client.post(
            '/api/vendor/campaign/endRequest',
            {'vendor_id': other.vendor_id, 'campaign_id': str(self.campaign.campaign_id), 'reason': REASON},
            content_type='application/json', HTTP_AUTHORIZATION=f'Bearer {issue_vendor_token(other)}',
        )
        self.assertEqual(response.status_code, 404)

    def test_vendor_list_shows_request_status(self):
        self._request_end()
        response = self.client.get('/api/vendor/campaign/getlist', {'vendor_id': self.vendor.vendor_id}, **self.vendor_auth)
        item = next(c for c in response.json()['campaigns'] if c['campaign_id'] == str(self.campaign.campaign_id))
        self.assertEqual(item['end_request']['status'], 'pending')

    def test_platform_lists_pending_requests(self):
        self._request_end()
        response = self.client.get('/api/platform/campaign/endRequests', {'Admin_id': self.admin.pk}, **self.admin_auth)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()['pending_count'], 1)


class ReviewTests(CampaignEndBase):
    def test_approve_ends_campaign_and_notifies(self):
        request_id = self._request_end().json()['end_request']['request_id']
        response = self._review(request_id, 'approve')
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(Campaigns.objects.get(pk=self.campaign.pk).status, 'delisted')
        mission = KOCMissionNew.objects.get(pk=self.mission.pk)
        self.assertEqual((mission.stage, mission.end_reason), ('completed', 'campaign_delisted'))
        coupon = CouponNew.objects.get(pk=self.coupon.pk)
        self.assertEqual(coupon.status, 'inactive')
        self.assertIsNotNone(coupon.deactivated_at)
        self.assertTrue(Notification.objects.filter(user=self.koc_user, title='活動已提前結束').exists())
        self.assertTrue(Notification.objects.filter(vendor=self.vendor, title='活動提前結束申請已核准').exists())

    def test_reject_needs_note_and_keeps_campaign(self):
        request_id = self._request_end().json()['end_request']['request_id']
        self.assertEqual(self._review(request_id, 'reject').status_code, 400)
        self.assertEqual(self._review(request_id, 'reject', '活動期間尚未結束，請照原約定執行').status_code, 200)
        self.assertEqual(Campaigns.objects.get(pk=self.campaign.pk).status, 'active')
        self.assertEqual(CampaignEndRequest.objects.get(pk=request_id).status, 'rejected')

    def test_cannot_review_twice(self):
        request_id = self._request_end().json()['end_request']['request_id']
        self._review(request_id, 'approve')
        self.assertEqual(self._review(request_id, 'approve').status_code, 400)

    def test_order_before_end_gets_commission_after_does_not(self):
        before = self._order()
        request_id = self._request_end().json()['end_request']['request_id']
        self._review(request_id, 'approve')
        after = self._order()
        Order.objects.filter(pk=after.pk).update(created_at=timezone.now() + timedelta(minutes=1))
        self._complete(before)
        self._complete(after)
        self.assertTrue(Earnings.objects.filter(order=before).exists())
        self.assertFalse(Earnings.objects.filter(order=after).exists())

    def test_platform_relist_restores_coupon(self):
        request_id = self._request_end().json()['end_request']['request_id']
        self._review(request_id, 'approve')
        response = self.client.post(
            '/api/platform/campaign/relist',
            {'Admin_id': self.admin.pk, 'campaign_id': str(self.campaign.campaign_id)},
            content_type='application/json', **self.admin_auth,
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(KOCMissionNew.objects.get(pk=self.mission.pk).stage, 'promoting')
        self.assertEqual(CouponNew.objects.get(pk=self.coupon.pk).status, 'active')


class TermsTests(CampaignEndBase):
    def _create(self, **extra):
        # 商品已綁在 setUp 的活動上，新活動要用另一個商品
        product = Product.objects.create(
            vendor_id=self.vendor.vendor_id, product_name='新商品', price=500, stock=10, status='active',
        )
        start = timezone.localdate() + timedelta(days=1)
        return self.client.post('/api/vendor/campaign/create', {
            'vendor_id': self.vendor.vendor_id, 'name': '新活動', 'promo_days': 7, 'status': 'active',
            'start_date': str(start), 'end_date': str(start + timedelta(days=30)), 'product_id': product.product_id,
            **extra,
        }, content_type='application/json', **self.vendor_auth)

    def test_vendor_submit_requires_terms(self):
        response = self._create()
        self.assertEqual(response.status_code, 409)
        self.assertTrue(response.json()['need_campaign_terms'])

    def test_vendor_submit_records_agreed_version(self):
        response = self._create(campaign_terms_version=VENDOR_CAMPAIGN_TERMS_VERSION)
        self.assertIn(response.status_code, (200, 201), response.content)
        campaign = Campaigns.objects.get(campaign_id=response.json()['campaign_id'])
        self.assertEqual(campaign.vendor_terms_version, VENDOR_CAMPAIGN_TERMS_VERSION)
        self.assertIsNotNone(campaign.vendor_terms_agreed_at)

    def test_editing_already_published_campaign_does_not_need_terms(self):
        response = self.client.post('/api/vendor/campaign/update', {
            'vendor_id': self.vendor.vendor_id, 'campaign_id': str(self.campaign.campaign_id), 'name': '改名',
            'promo_days': 7, 'status': 'active', 'product_id': self.product.product_id,
            'start_date': str(self.campaign.start_date.date()), 'end_date': str(self.campaign.end_date.date()),
        }, content_type='application/json', **self.vendor_auth)
        self.assertNotEqual(response.status_code, 409, response.content)

    def test_saving_draft_does_not_need_terms(self):
        self.assertIn(self._create(status='draft').status_code, (200, 201))

    def test_terms_endpoint(self):
        response = self.client.get('/api/vendor/campaign/terms', {'vendor_id': self.vendor.vendor_id}, **self.vendor_auth)
        self.assertEqual(response.json()['version'], VENDOR_CAMPAIGN_TERMS_VERSION)
        self.assertTrue(any('提前結束' in item for item in response.json()['items']))

    def test_koc_terms_mention_early_end(self):
        self.assertTrue(any('提前結束' in section['title'] for section in MISSION_APPLY_TERMS))
