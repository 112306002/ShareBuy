"""
商品簡介附件（說明圖、型錄 PDF）：

1. 上傳只收 JPG / PNG / WEBP / PDF，並檢查檔頭；成功回傳 {url, name, kind, size}
2. 活動精靈送出時寫回活動綁定的商品；只接受我們自己 R2 公開網址底下的檔案
3. 商城商品頁看得到文字簡介與附件（KOC 任務頁不顯示商品簡介）
"""
from datetime import date, timedelta
from unittest.mock import patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import RequestFactory, TestCase

from api.models import KOC, Application, CampaignProduct, Campaigns, KOCMissionNew, Product, User, Vendor
from api.views.consumer import get_product_detail
from api.test_auth_helpers import AuthClient
from api.views.vendor import vendor_campaign_create, vendor_upload_description_file
from api.views.constants import VENDOR_CAMPAIGN_TERMS_VERSION

R2_ENV = {'R2_BUCKET_NAME': 'sharebuy', 'R2_PUBLIC_URL': 'https://files.sharebuy.test'}
PDF_URL = 'https://files.sharebuy.test/product-descriptions/abc.pdf'


def fake_upload(data, key, content_type):
    return f"https://files.sharebuy.test/{key}"


@patch.dict('os.environ', R2_ENV)
class ProductDescriptionFilesTest(TestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.vendor = Vendor.objects.create(vendor_id='V00001', company_name='防曬廠', contact_name='王', email='v@d.test',
                                            password='x', tax_id='1', status='approved')
        self.product = Product.objects.create(vendor_id='V00001', product_name='防曬乳', price=1000, stock=100,
                                              status='active', description='SPF50+')

    def _upload(self, name, content):
        request = self.factory.post('/', {'vendor_id': 'V00001', 'file': SimpleUploadedFile(name, content)})
        with patch('api.product_description_files.upload_public_bytes', side_effect=fake_upload):
            return vendor_upload_description_file(request)

    def _create_campaign(self, files):
        start = date.today() + timedelta(days=1)
        return vendor_campaign_create(self.factory.post('/', {
            'vendor_id': 'V00001', 'name': '防曬推廣', 'budget': '1000',
            'discount_type': 'percentage', 'discount_value': '10', 'promo_days': 7,
            'start_date': str(start), 'end_date': str(start + timedelta(days=30)), 'status': 'active',
            'product_id': self.product.product_id, 'product_description': '清爽不黏膩',
            'product_description_files': files,
            'campaign_terms_version': VENDOR_CAMPAIGN_TERMS_VERSION,
        }, content_type='application/json'))

    def test_upload_accepts_images_and_pdf(self):
        res = self._upload('catalog.pdf', b'%PDF-1.7 catalog')
        self.assertEqual(res.status_code, 200, res.data)
        file_info = res.data['file']
        self.assertEqual((file_info['name'], file_info['kind'], file_info['size']), ('catalog.pdf', 'pdf', 16))
        self.assertTrue(file_info['url'].startswith('https://files.sharebuy.test/product-descriptions/'))
        self.assertEqual(self._upload('photo.png', b'\x89PNG\r\n\x1a\nxxxx').data['file']['kind'], 'image')

    def test_upload_rejects_other_files(self):
        for name, content in [('page.html', b'<html>'), ('fake.pdf', b'<script>'), ('x.jpg', b'%PDF-1.4')]:
            self.assertEqual(self._upload(name, content).status_code, 400, name)

    def test_campaign_saves_files_to_product(self):
        files = [{'url': PDF_URL, 'name': '型錄.pdf', 'kind': 'pdf', 'size': 2048}]
        res = self._create_campaign(files)
        self.assertIn(res.status_code, (200, 201), res.data)
        self.product.refresh_from_db()
        self.assertEqual(self.product.description, '清爽不黏膩')
        self.assertEqual(self.product.description_files, files)

    def test_campaign_rejects_files_not_uploaded_by_us(self):
        res = self._create_campaign([{'url': 'https://evil.test/x.pdf', 'name': 'x.pdf', 'kind': 'pdf', 'size': 1}])
        self.assertEqual(res.status_code, 400)
        self.assertFalse(Campaigns.objects.exists())

    def test_store_page_shows_brief_but_koc_task_does_not(self):
        files = [{'url': PDF_URL, 'name': '型錄.pdf', 'kind': 'pdf', 'size': 2048}]
        self.product.description_files = files
        self.product.save(update_fields=['description_files'])

        user = User.objects.create(role='koc', name='KOC', email='k@d.test', password='x', phone='0900')
        koc = KOC.objects.create(user=user, approval_status='approved')
        start = date.today()
        campaign = Campaigns.objects.create(vendor=self.vendor, name='防曬推廣', budget=1000, reward_type='cash',
                                            start_date=start, end_date=start + timedelta(days=30))
        CampaignProduct.objects.create(campaign=campaign, product=self.product, discount_type='percent', discount_value=10)
        application = Application.objects.create(koc=koc, campaign=campaign, status='approved')
        mission = KOCMissionNew.objects.create(application=application, koc=koc, stage='publishing')
        res = get_product_detail(self.factory.get('/', {'Product_id': self.product.product_id}))
        self.assertEqual(res.status_code, 200, res.data)
        self.assertEqual(res.data['description_files'], files)

        res = AuthClient(user=user).get('/api/koc/mission/getDetail', {'KOCMission_id': mission.kocmission_id})
        self.assertEqual(res.status_code, 200, res.content)
        self.assertNotIn('product_briefs', res.json())

    def test_description_file_proxy_only_serves_our_files(self):
        from api.views.consumer import get_product_description_file

        good = 'https://files.sharebuy.test/product-descriptions/' + 'a' * 32 + '.pdf'
        with patch('api.product_description_files.download_public_bytes',
                   return_value=(b'%PDF-1.7 catalog', 'application/pdf')) as download:
            res = get_product_description_file(self.factory.get('/', {'url': good}))
            self.assertEqual(res.status_code, 200)
            self.assertEqual(res.content, b'%PDF-1.7 catalog')
            self.assertEqual(res['Content-Type'], 'application/pdf')
            download.assert_called_once_with('product-descriptions/' + 'a' * 32 + '.pdf')

            # 外部網址、別的資料夾（例如勞報單、簽名圖）、亂組的 key 都不轉送
            for url in ['https://evil.test/x.pdf',
                        'https://files.sharebuy.test/remuneration-forms/K1/abc.pdf',
                        'https://files.sharebuy.test/product-descriptions/../payout-signatures/x.png',
                        '']:
                self.assertEqual(get_product_description_file(self.factory.get('/', {'url': url})).status_code, 404, url)
            self.assertEqual(download.call_count, 1)

    def test_guest_can_load_description_file_without_login(self):
        # 訪客逛商品頁也會載入型錄 PDF，不能回「要登入」（前端會被導去登入頁）
        from django.test import Client

        good = 'https://files.sharebuy.test/product-descriptions/' + 'b' * 32 + '.pdf'
        with patch('api.product_description_files.download_public_bytes', return_value=(b'%PDF-1.7', 'application/pdf')):
            res = Client().get('/api/consumer/product/descriptionFile', {'url': good})
        self.assertEqual(res.status_code, 200)
