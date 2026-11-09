from datetime import timedelta

from django.conf import settings
from django.test import TestCase
from django.utils import timezone

from api.models import (
    KOC, Application, CampaignProduct, Campaigns, CouponNew, KOCMissionNew, KocLinkClickDaily, Product, User, Vendor,
)


class KocLinkTests(TestCase):
    def setUp(self):
        vendor = Vendor.objects.create(
            vendor_id='V00041', company_name='廠商', contact_name='聯絡人', email='link@test.com',
            password='x', tax_id='12345678', status='approved',
        )
        self.product = Product.objects.create(
            vendor_id=vendor.vendor_id, product_name='商品', price=1000, stock=99, status='active',
        )
        now = timezone.now()
        campaign = Campaigns.objects.create(
            vendor=vendor, name='活動', reward_type='commission', budget=0, status='active',
            start_date=now - timedelta(days=5), end_date=now + timedelta(days=20),
        )
        CampaignProduct.objects.create(campaign=campaign, product=self.product, discount_type='percentage', discount_value=10)
        user = User.objects.create(role='koc', name='KOC', email='koclink@test.com', password='x', phone='09')
        self.koc = KOC.objects.create(user=user, approval_status='approved')
        application = Application.objects.create(koc=self.koc, campaign=campaign, status='approved')
        mission = KOCMissionNew.objects.create(application=application, koc=self.koc, stage='promoting')
        self.coupon = CouponNew.objects.create(kocmission=mission, promotion_code='LINKCODE', status='active')

    def test_resolve_returns_frontend_product_path_and_counts_click(self):
        response = self.client.get('/api/link/LINKCODE', HTTP_USER_AGENT='Mozilla/5.0 (iPhone)')
        self.assertEqual(response.status_code, 200)
        path = response.json()['path']
        self.assertTrue(path.startswith(f'/product/{self.product.pk}?'), path)
        self.assertIn('ref=LINKCODE', path)
        self.assertEqual(CouponNew.objects.get(pk=self.coupon.pk).click_count, 1)
        self.assertEqual(KocLinkClickDaily.objects.get(coupon=self.coupon).click_count, 1)

    def test_resolve_unknown_code_goes_to_shop(self):
        response = self.client.get('/api/link/NOPE')
        self.assertEqual(response.json()['path'], '/shop')

    def test_bot_does_not_count(self):
        self.client.get('/api/link/LINKCODE', HTTP_USER_AGENT='facebookexternalhit/1.1')
        self.assertEqual(CouponNew.objects.get(pk=self.coupon.pk).click_count or 0, 0)

    def test_old_backend_link_still_redirects(self):
        response = self.client.get('/r/LINKCODE/', HTTP_USER_AGENT='Mozilla/5.0')
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response['Location'].startswith(f'{settings.FRONTEND_BASE_URL}/product/{self.product.pk}?'))
        self.assertEqual(CouponNew.objects.get(pk=self.coupon.pk).click_count, 1)
