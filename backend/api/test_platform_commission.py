"""
KOC 分潤由平台統一決定（累進制 3%／5%／7%），廠商不能自訂：
1. 廠商建立活動時就算帶了自訂分潤，存進去的還是平台設定。
2. 累進計算：第 1–10 件 3%、第 11–50 件 5%、第 51 件起 7%。
3. 活動列表回傳平台分潤規則給前端顯示。
"""
from datetime import date, timedelta
from decimal import Decimal

from django.test import TestCase, RequestFactory

from api.koc_commission import get_commission_plan, platform_commission_setting, progressive_amount
from api.models import Campaigns, Product, Vendor
from api.views.vendor import vendor_campaign_create, vendor_campaign_getlist, vendor_campaign_update
from api.views.constants import VENDOR_CAMPAIGN_TERMS_VERSION


class PlatformCommissionTest(TestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.vendor = Vendor.objects.create(
            vendor_id='V00001', company_name='測試廠商', contact_name='聯絡人',
            email='v1@test.com', password='x', tax_id='12345678', status='approved',
        )
        self.product = Product.objects.create(
            vendor_id=self.vendor.vendor_id, product_name='防曬乳', price=1000, stock=100, status='active',
        )

    def test_platform_setting_is_progressive_3_5_7(self):
        self.assertEqual(platform_commission_setting(), ('progressive', [[10, '3'], [50, '5'], [None, '7']]))

    def test_draft_without_commission_fields_uses_platform_setting(self):
        # 廠商端表單不送分潤欄位，新建、更新草稿都要存得起來
        res = vendor_campaign_create(self.factory.post('/', {
            'vendor_id': self.vendor.vendor_id, 'name': '草稿', 'status': 'draft',
            'discount_type': 'percentage', 'discount_value': None, 'product_id': self.product.product_id,
        }, content_type='application/json'))
        self.assertIn(res.status_code, (200, 201), res.data)

        campaign = Campaigns.objects.get(vendor=self.vendor)
        self.assertEqual(campaign.status, 'draft')
        self.assertEqual(campaign.commission_mode, 'progressive')
        self.assertEqual(campaign.commission_tiers, [[10, '3'], [50, '5'], [None, '7']])

        res = vendor_campaign_update(self.factory.post('/', {
            'campaign_id': str(campaign.campaign_id), 'vendor_id': self.vendor.vendor_id, 'name': '草稿改名',
            'status': 'draft', 'discount_type': 'percentage', 'discount_value': 10,
            'product_id': self.product.product_id,
        }, content_type='application/json'))
        self.assertEqual(res.status_code, 200, res.data)
        campaign.refresh_from_db()
        self.assertEqual((campaign.name, campaign.status), ('草稿改名', 'draft'))

    def test_vendor_cannot_customise_commission(self):
        start = date.today() + timedelta(days=1)
        res = vendor_campaign_create(self.factory.post('/', {
            'vendor_id': self.vendor.vendor_id, 'name': '活動', 'budget': '1000',
            'discount_type': 'percentage', 'discount_value': '10', 'promo_days': 7,
            'start_date': str(start), 'end_date': str(start + timedelta(days=30)), 'status': 'active',
            'product_id': self.product.product_id,
            # 舊前端或惡意請求帶的自訂分潤要被忽略
            'commission_mode': 'progressive', 'commission_tiers': [[5, '15'], [None, '15']],
            'koc_commission_rate': '15',
            'campaign_terms_version': VENDOR_CAMPAIGN_TERMS_VERSION,
        }, content_type='application/json'))
        self.assertIn(res.status_code, (200, 201), res.data)

        campaign = Campaigns.objects.get(vendor=self.vendor)
        self.assertEqual(campaign.commission_mode, 'progressive')
        self.assertEqual(campaign.commission_tiers, [[10, '3'], [50, '5'], [None, '7']])

        # 廠商端看不到任何 KOC 分潤資訊（平台的成本），平台端共用的 _impl 才有
        res = vendor_campaign_getlist(self.factory.get('/', {'vendor_id': self.vendor.vendor_id}))
        self.assertNotIn('platform_commission', res.data)
        self.assertNotIn('commission_limits', res.data)
        self.assertNotIn('commission', res.data['campaigns'][0])
        self.assertNotIn('commission', str(res.data['campaigns'][0].get('products', '')))

        from api.views.vendor import _vendor_campaign_getlist_impl
        res = _vendor_campaign_getlist_impl(self.factory.get('/', {'vendor_id': self.vendor.vendor_id}))
        self.assertEqual(res.data['platform_commission']['label'], '累進制 3%–7%')

    def test_campaign_without_setting_uses_platform_progressive(self):
        plan = get_commission_plan(None)
        self.assertEqual(plan['mode'], 'progressive')
        self.assertEqual([rate for _upper, rate in plan['tiers']], [Decimal('3'), Decimal('5'), Decimal('7')])

    def test_progressive_calculation(self):
        tiers = get_commission_plan(None)['tiers']
        # 本月第 1–12 件、每件 100 元：10 件 × 3% + 2 件 × 5% = 30 + 10
        self.assertEqual(progressive_amount(1200, 12, 0, tiers), 40)
        # 已賣 49 件、這筆 3 件（第 50–52 件）：1 件 × 5% + 2 件 × 7% = 5 + 14
        self.assertEqual(progressive_amount(300, 3, 49, tiers), 19)
