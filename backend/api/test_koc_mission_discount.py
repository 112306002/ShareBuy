"""KOC 任務頁要看得到這組優惠碼的折扣內容（百分比或每筆訂單折固定金額）。"""
from datetime import timedelta
from decimal import Decimal

from django.test import TestCase
from django.utils import timezone

from api.models import KOC, Application, CampaignProduct, Campaigns, CouponNew, KOCMissionNew, Product, User, Vendor
from api.test_auth_helpers import AuthClient


class MissionCouponDiscountTest(TestCase):
    def setUp(self):
        vendor = Vendor.objects.create(vendor_id='V00001', company_name='枕頭廠', contact_name='王', email='v@c.test',
                                       password='x', tax_id='1', status='approved')
        product = Product.objects.create(vendor_id='V00001', product_name='枕頭', price=1000, stock=10, status='active')
        now = timezone.now()
        campaign = Campaigns.objects.create(vendor=vendor, name='枕頭推廣', reward_type='commission',
                                            start_date=now - timedelta(days=1), end_date=now + timedelta(days=10))
        self.rule = CampaignProduct.objects.create(campaign=campaign, product=product, discount_type='percentage',
                                                   discount_value=Decimal('12.5'))
        self.user = User.objects.create(role='koc', name='KOC', email='k@c.test', password='x', phone='0900')
        koc = KOC.objects.create(user=self.user, approval_status='approved')
        application = Application.objects.create(koc=koc, campaign=campaign, status='approved')
        self.mission = KOCMissionNew.objects.create(application=application, koc=koc, stage='publishing')
        CouponNew.objects.create(kocmission=self.mission, promotion_code='KOC1', status='active')

    def _detail(self):
        res = AuthClient(user=self.user).get('/api/koc/mission/getDetail', {'KOCMission_id': self.mission.pk})
        self.assertEqual(res.status_code, 200, res.content)
        return res.json()

    def test_detail_returns_percentage_discount(self):
        data = self._detail()
        self.assertEqual((data['discount_type'], data['discount_value']), ('percentage', 12.5))

    def test_detail_returns_fixed_discount(self):
        CampaignProduct.objects.filter(pk=self.rule.pk).update(discount_type='fixed', discount_value=150)
        data = self._detail()
        self.assertEqual((data['discount_type'], data['discount_value']), ('fixed', 150.0))
