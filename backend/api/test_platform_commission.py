"""
KOC 分潤：廠商／平台建立活動時選「照平台預設」（累進制 3%／5%／7%）或「自行設定」（固定 %）：
1. 沒選或帶舊欄位（commission_mode 等）時用平台預設，舊欄位一律忽略。
2. 選自行設定存成 fixed；範圍外、超過兩位小數會被擋。
3. 有 KOC 接案後分潤設定鎖定；沒變更的存檔照常可以存。
4. 累進計算：第 1–10 件 3%、第 11–50 件 5%、第 51 件起 7%。
5. 活動列表回傳平台分潤規則給平台端顯示；廠商端只看得到自己的選擇。
"""
from datetime import date, timedelta
from decimal import Decimal

from django.test import TestCase, RequestFactory

from api.koc_commission import get_commission_plan, platform_commission_setting, progressive_amount
from api.models import Application, Campaigns, KOC, KOCMissionNew, Product, User, Vendor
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


class CommissionChoiceTest(TestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.vendor = Vendor.objects.create(
            vendor_id='V00002', company_name='測試廠商', contact_name='聯絡人',
            email='v2@test.com', password='x', tax_id='12345679', status='approved',
        )
        self.product = Product.objects.create(
            vendor_id=self.vendor.vendor_id, product_name='面膜', price=500, stock=100, status='active',
        )

    def _create(self, **extra):
        start = date.today() + timedelta(days=1)
        body = {
            'vendor_id': self.vendor.vendor_id, 'name': '活動',
            'discount_type': 'percentage', 'discount_value': '10', 'promo_days': 7,
            'start_date': str(start), 'end_date': str(start + timedelta(days=30)), 'status': 'active',
            'product_id': self.product.product_id,
            'campaign_terms_version': VENDOR_CAMPAIGN_TERMS_VERSION,
        }
        body.update(extra)
        return vendor_campaign_create(self.factory.post('/', body, content_type='application/json'))

    def _update(self, campaign, **extra):
        body = {
            'campaign_id': str(campaign.campaign_id), 'vendor_id': self.vendor.vendor_id, 'name': campaign.name,
            'discount_type': 'percentage', 'discount_value': '10', 'promo_days': 7,
            'start_date': str(campaign.start_date.date()), 'end_date': str(campaign.end_date.date()),
            'status': campaign.status, 'product_id': self.product.product_id,
        }
        body.update(extra)
        return vendor_campaign_update(self.factory.post('/', body, content_type='application/json'))

    def test_vendor_custom_rate_saved_as_fixed(self):
        res = self._create(commission_setting='custom', custom_commission_rate='8.5')
        self.assertIn(res.status_code, (200, 201), res.data)
        campaign = Campaigns.objects.get(vendor=self.vendor)
        self.assertEqual((campaign.commission_mode, campaign.commission_tiers), ('fixed', [[None, '8.5']]))
        plan = get_commission_plan(campaign)
        self.assertEqual(plan['tiers'], [(None, Decimal('8.5'))])

        # 廠商端看得到自己的選擇，但看不到平台級距
        res = vendor_campaign_getlist(self.factory.get('/', {'vendor_id': self.vendor.vendor_id}))
        row = res.data['campaigns'][0]
        self.assertEqual((row['commission_setting'], row['custom_commission_rate']), ('custom', '8.5'))
        self.assertFalse(row['commission_setting_locked'])
        self.assertNotIn('platform_commission', res.data)
        self.assertNotIn('commission', row)
        self.assertEqual(res.data['custom_commission_range'], {'min': '1', 'max': '50'})

    def test_explicit_platform_choice(self):
        res = self._create(commission_setting='platform', custom_commission_rate='30')
        self.assertIn(res.status_code, (200, 201), res.data)
        campaign = Campaigns.objects.get(vendor=self.vendor)
        self.assertEqual(campaign.commission_mode, 'progressive')
        self.assertEqual(campaign.commission_tiers, [[10, '3'], [50, '5'], [None, '7']])

    def test_invalid_custom_rate_rejected(self):
        for rate in ('', '0', '0.5', '51', 'abc', '5.555', 'NaN'):
            res = self._create(commission_setting='custom', custom_commission_rate=rate)
            self.assertEqual(res.status_code, 400, (rate, res.data))
        res = self._create(commission_setting='whatever')
        self.assertEqual(res.status_code, 400)
        self.assertFalse(Campaigns.objects.filter(vendor=self.vendor).exists())

    def test_draft_keeps_choice(self):
        res = vendor_campaign_create(self.factory.post('/', {
            'vendor_id': self.vendor.vendor_id, 'name': '草稿', 'status': 'draft',
            'product_id': self.product.product_id,
            'commission_setting': 'custom', 'custom_commission_rate': 12,
        }, content_type='application/json'))
        self.assertIn(res.status_code, (200, 201), res.data)
        campaign = Campaigns.objects.get(vendor=self.vendor)
        self.assertEqual(campaign.commission_tiers, [[None, '12']])

        # 草稿再存一次沒帶分潤選擇（舊前端）→ 沿用原本的自行設定
        res = vendor_campaign_update(self.factory.post('/', {
            'campaign_id': str(campaign.campaign_id), 'vendor_id': self.vendor.vendor_id,
            'name': '草稿2', 'status': 'draft', 'product_id': self.product.product_id,
        }, content_type='application/json'))
        self.assertEqual(res.status_code, 200, res.data)
        campaign.refresh_from_db()
        self.assertEqual(campaign.commission_tiers, [[None, '12']])

    def test_update_switches_until_koc_joins(self):
        self._create()
        campaign = Campaigns.objects.get(vendor=self.vendor)
        res = self._update(campaign, commission_setting='custom', custom_commission_rate='6')
        self.assertEqual(res.status_code, 200, res.data)
        campaign.refresh_from_db()
        self.assertEqual(campaign.commission_tiers, [[None, '6']])

        user = User.objects.create(role='koc', name='K', email='k@test.com', password='x', phone='09')
        koc = KOC.objects.create(user=user, approval_status='approved')
        application = Application.objects.create(campaign=campaign, koc=koc, status='approved')
        KOCMissionNew.objects.create(application=application, koc=koc, stage='promoting')

        res = self._update(campaign, commission_setting='platform')
        self.assertEqual(res.status_code, 400, res.data)
        res = self._update(campaign, commission_setting='custom', custom_commission_rate='9')
        self.assertEqual(res.status_code, 400, res.data)
        # 選擇沒變、或沒帶分潤欄位：照常可以存
        res = self._update(campaign, name='改名', commission_setting='custom', custom_commission_rate='6.00')
        self.assertEqual(res.status_code, 200, res.data)
        res = self._update(campaign, name='再改名')
        self.assertEqual(res.status_code, 200, res.data)
        campaign.refresh_from_db()
        self.assertEqual((campaign.name, campaign.commission_tiers), ('再改名', [[None, '6']]))

    def test_old_platform_tier_campaign_not_rewritten(self):
        self._create()
        campaign = Campaigns.objects.get(vendor=self.vendor)
        Campaigns.objects.filter(pk=campaign.pk).update(commission_mode='platform_tier', commission_tiers=[])
        campaign.refresh_from_db()
        res = self._update(campaign, commission_setting='platform')
        self.assertEqual(res.status_code, 200, res.data)
        campaign.refresh_from_db()
        self.assertEqual((campaign.commission_mode, campaign.commission_tiers), ('platform_tier', []))