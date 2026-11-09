"""
推廣文案勾選「直接使用商品簡介」：KOC 任務頁的推廣文案改成活動商品當下的簡介文字與附件。
"""
from datetime import date, timedelta
from unittest.mock import patch

from django.test import RequestFactory, TestCase

from api.models import KOC, Application, Campaigns, KOCMissionNew, Product, User, Vendor
from api.test_auth_helpers import AuthClient
from api.views.vendor import vendor_campaign_create
from api.views.constants import VENDOR_CAMPAIGN_TERMS_VERSION

FILES = [{'url': 'https://files.sharebuy.test/product-descriptions/abc.pdf', 'name': '型錄.pdf', 'kind': 'pdf', 'size': 10}]


@patch.dict('os.environ', {'R2_BUCKET_NAME': 'sharebuy', 'R2_PUBLIC_URL': 'https://files.sharebuy.test'})
class PromoCopyFromDescriptionTest(TestCase):
    def setUp(self):
        Vendor.objects.create(vendor_id='V00001', company_name='防曬廠', contact_name='王', email='v@p.test',
                              password='x', tax_id='1', status='approved')
        self.product = Product.objects.create(vendor_id='V00001', product_name='防曬乳', price=1000, stock=100,
                                              status='active', description='SPF50+ 清爽不黏膩', description_files=FILES)
        self.koc_user = User.objects.create(role='koc', name='KOC', email='k@p.test', password='x', phone='0900')
        self.koc = KOC.objects.create(user=self.koc_user, approval_status='approved')

    def _create(self, **extra):
        start = date.today() + timedelta(days=1)
        res = vendor_campaign_create(RequestFactory().post('/', {
            'vendor_id': 'V00001', 'name': '防曬推廣', 'budget': '1000',
            'discount_type': 'percentage', 'discount_value': '10', 'promo_days': 7,
            'start_date': str(start), 'end_date': str(start + timedelta(days=30)), 'status': 'active',
            'product_id': self.product.product_id, 'campaign_terms_version': VENDOR_CAMPAIGN_TERMS_VERSION, **extra,
        }, content_type='application/json'))
        self.assertIn(res.status_code, (200, 201), res.data)
        return Campaigns.objects.get()

    def _koc_detail(self, campaign):
        application = Application.objects.create(koc=self.koc, campaign=campaign, status='approved')
        mission = KOCMissionNew.objects.create(application=application, koc=self.koc, stage='publishing')
        res = AuthClient(user=self.koc_user).get('/api/koc/mission/getDetail', {'KOCMission_id': mission.kocmission_id})
        self.assertEqual(res.status_code, 200, res.content)
        return res.json()

    def test_checked_uses_current_product_description(self):
        campaign = self._create(promo_copy='不會用到', promo_copy_from_description=True)
        self.assertTrue(campaign.promo_copy_from_description)

        # 商品簡介之後改了，KOC 看到的是改過的版本
        self.product.description = '新版簡介'
        self.product.save(update_fields=['description'])
        data = self._koc_detail(campaign)
        self.assertEqual((data['promo_copy'], data['promo_copy_source']), ('新版簡介', 'product_description'))
        self.assertEqual(data['promo_copy_files'], FILES)

    def test_unchecked_uses_campaign_promo_copy_and_its_files(self):
        promo_files = [{'url': 'https://files.sharebuy.test/product-descriptions/promo.jpg', 'name': '素材.jpg',
                        'kind': 'image', 'size': 20}]
        campaign = self._create(promo_copy='使用我們的防曬乳，輸入優惠碼享 9 折', promo_copy_files=promo_files)
        data = self._koc_detail(campaign)
        self.assertEqual(data['promo_copy'], '使用我們的防曬乳，輸入優惠碼享 9 折')
        self.assertEqual((data['promo_copy_files'], data['promo_copy_source']), (promo_files, 'campaign'))

    def test_promo_copy_files_must_be_our_uploads(self):
        start = date.today() + timedelta(days=1)
        res = vendor_campaign_create(RequestFactory().post('/', {
            'vendor_id': 'V00001', 'name': '防曬推廣', 'budget': '1000',
            'discount_type': 'percentage', 'discount_value': '10', 'promo_days': 7,
            'start_date': str(start), 'end_date': str(start + timedelta(days=30)), 'status': 'active',
            'product_id': self.product.product_id,
            'promo_copy_files': [{'url': 'https://evil.test/x.jpg', 'name': 'x.jpg', 'kind': 'image', 'size': 1}],
            'campaign_terms_version': VENDOR_CAMPAIGN_TERMS_VERSION,
        }, content_type='application/json'))
        self.assertEqual(res.status_code, 400)
