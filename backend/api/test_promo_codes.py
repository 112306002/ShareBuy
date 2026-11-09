"""KOC 專屬優惠碼格式 SB-<活動縮寫>-<推廣代號>-<隨機碼>、活動縮寫推薦、推廣代號設定、優惠碼不分大小寫。"""
import re
from datetime import timedelta

from django.test import TestCase
from django.utils import timezone

from api.models import KOC, Application, CampaignProduct, Campaigns, CouponNew, KOCMissionNew, Product, User, Vendor
from api.promo_codes import SAFE_ALPHABET, clean_handle, clean_prefix, suggest_prefixes
from api.test_auth_helpers import AuthClient
from api.views.vendor import _approve_application_records

RANDOM = f'[{SAFE_ALPHABET}]'


class PromoCodeBase(TestCase):
    def setUp(self):
        self.vendor = Vendor.objects.create(vendor_id='V00051', company_name='茶廠', contact_name='王', email='tea@c.test',
                                            password='x', tax_id='1', status='approved')
        self.product = Product.objects.create(vendor_id=self.vendor.vendor_id, product_name='紅茶', price=500, stock=10,
                                              status='active')
        now = timezone.now()
        self.campaign = Campaigns.objects.create(
            vendor=self.vendor, name='日月潭紅茶', budget=0, reward_type='commission', code_prefix='TEA',
            start_date=now - timedelta(days=1), end_date=now + timedelta(days=10),
        )
        CampaignProduct.objects.create(campaign=self.campaign, product=self.product, discount_type='percentage',
                                       discount_value=10)
        self.koc_user = User.objects.create(role='koc', name='Amy', email='amy@c.test', password='x', phone='09')
        self.koc = KOC.objects.create(user=self.koc_user, approval_status='approved')

    def _approve(self, campaign=None):
        application = Application.objects.create(koc=self.koc, campaign=campaign or self.campaign, status='pending')
        _mission, coupon, _created, _coupon_created = _approve_application_records(application)
        return coupon.promotion_code


class CodeFormatTests(PromoCodeBase):
    def test_prefix_and_handle(self):
        self.koc.promo_handle = 'AMY'
        self.koc.save()
        self.assertRegex(self._approve(), rf'^SB-TEA-AMY-{RANDOM}{{2}}$')

    def test_no_handle_uses_random(self):
        self.assertRegex(self._approve(), rf'^SB-TEA-{RANDOM}{{3}}-{RANDOM}{{2}}$')

    def test_no_prefix_is_skipped(self):
        self.campaign.code_prefix = ''
        self.campaign.save()
        self.koc.promo_handle = 'AMY'
        self.koc.save()
        self.assertRegex(self._approve(), rf'^SB-AMY-{RANDOM}{{2}}$')

    def test_random_part_avoids_confusing_characters(self):
        self.assertFalse(set('0O1IL') & set(SAFE_ALPHABET))


class ValidationTests(TestCase):
    def test_prefix_rules(self):
        self.assertEqual(clean_prefix('tea'), ('TEA', None))
        self.assertEqual(clean_prefix(''), ('', None))
        for bad in ('T', 'TOOLONGX', 'T3A', 'SB', '茶'):
            self.assertIsNotNone(clean_prefix(bad)[1], bad)

    def test_handle_rules(self):
        self.assertEqual(clean_handle(' amy88 '), ('AMY88', None))
        for bad in ('AB', 'ABCDEFGHIJK', '12345', 'AMY-1', 'ADMIN', 'xfuckx'):
            self.assertIsNotNone(clean_handle(bad)[1], bad)

    def test_suggestions_without_ai(self):
        self.assertEqual(suggest_prefixes('日月潭紅茶禮盒')[:2], ['TEA', 'GIFT'])
        self.assertEqual(suggest_prefixes('日月潭'), ['RYT'])
        self.assertIn('SONY', suggest_prefixes('SONY 降噪耳機'))
        self.assertIn('MILK', suggest_prefixes('日月潭', previous=['MILK']))


class HandleEndpointTests(PromoCodeBase):
    def _set(self, handle, user=None):
        user = user or self.koc_user
        return AuthClient(user=user).post('/api/koc/profile/promoHandle', {'user_id': user.user_id, 'promo_handle': handle},
                                          content_type='application/json')

    def test_set_and_read_back(self):
        response = self._set('amy')
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(KOC.objects.get(pk=self.koc.pk).promo_handle, 'AMY')
        profile = AuthClient(user=self.koc_user).get('/api/koc/profile/getProfile', {'user_id': self.koc_user.user_id})
        self.assertEqual(profile.json()['promo_handle'], 'AMY')

    def test_handle_must_be_unique(self):
        self._set('AMY')
        other_user = User.objects.create(role='koc', name='Amy2', email='amy2@c.test', password='x', phone='09')
        KOC.objects.create(user=other_user, approval_status='approved')
        self.assertEqual(self._set('amy', user=other_user).status_code, 400)

    def test_clear_handle(self):
        self._set('AMY')
        self.assertEqual(self._set('').status_code, 200)
        self.assertIsNone(KOC.objects.get(pk=self.koc.pk).promo_handle)

    def test_existing_codes_do_not_change(self):
        code = self._approve()
        self._set('AMY')
        self.assertTrue(CouponNew.objects.filter(promotion_code=code).exists())


class CampaignPrefixTests(PromoCodeBase):
    def test_suggest_endpoint(self):
        response = AuthClient(vendor=self.vendor).get(
            '/api/vendor/campaign/codePrefixSuggest', {'vendor_id': self.vendor.vendor_id, 'name': '手工牛軋糖'},
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()['suggestions'][0], 'NOUGAT')

    def test_draft_saves_prefix_uppercase(self):
        response = AuthClient(vendor=self.vendor).post('/api/vendor/campaign/create', {
            'vendor_id': self.vendor.vendor_id, 'name': '草稿', 'status': 'draft', 'code_prefix': 'tea',
        }, content_type='application/json')
        self.assertIn(response.status_code, (200, 201), response.content)
        self.assertEqual(Campaigns.objects.get(name='草稿').code_prefix, 'TEA')

    def test_bad_prefix_rejected(self):
        response = AuthClient(vendor=self.vendor).post('/api/vendor/campaign/create', {
            'vendor_id': self.vendor.vendor_id, 'name': '草稿', 'status': 'draft', 'code_prefix': 'T3',
        }, content_type='application/json')
        self.assertEqual(response.status_code, 400)


class CaseInsensitiveTests(PromoCodeBase):
    def setUp(self):
        super().setUp()
        self.koc.promo_handle = 'AMY'
        self.koc.save()
        self.code = self._approve()
        self.buyer = User.objects.create(role='consumer', name='買家', email='b@c.test', password='x', phone='09')

    def test_lowercase_code_verifies(self):
        response = AuthClient(user=self.buyer).post('/api/consumer/coupon/verify', {
            'Promotion_code': f'  {self.code.lower()} ', 'User_id': self.buyer.user_id,
        }, content_type='application/json')
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()['Promotion_code'], self.code)

    def test_lowercase_link_resolves(self):
        response = self.client.get(f'/api/link/{self.code.lower()}', HTTP_USER_AGENT='Mozilla/5.0')
        self.assertTrue(response.json()['path'].startswith(f'/product/{self.product.pk}?'))
        self.assertTrue(re.search(rf'ref={re.escape(self.code)}', response.json()['path']))
