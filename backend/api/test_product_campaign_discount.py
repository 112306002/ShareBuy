"""
商品頁「推廣活動詳情」：優惠折扣接案成功（申請通過）後才看得到，不回傳活動描述。
"""
from datetime import timedelta
from decimal import Decimal

from django.test import TestCase
from django.utils import timezone

from api.models import KOC, Application, CampaignProduct, Campaigns, Product, User, Vendor
from api.test_auth_helpers import AuthClient


class ProductCampaignDiscountTest(TestCase):
    def setUp(self):
        vendor = Vendor.objects.create(vendor_id='V00001', company_name='防曬廠', contact_name='王', email='v@c.test',
                                       password='x', tax_id='1', status='approved')
        self.product = Product.objects.create(vendor_id='V00001', product_name='防曬乳', price=1000, stock=10,
                                              status='active')
        now = timezone.now()
        self.campaign = Campaigns.objects.create(vendor=vendor, name='防曬推廣', description='內部說明', budget=1000,
                                                 reward_type='cash', start_date=now, end_date=now + timedelta(days=30))
        CampaignProduct.objects.create(campaign=self.campaign, product=self.product, discount_type='percentage',
                                       discount_value=Decimal('15'))
        self.koc_user = User.objects.create(role='koc', name='KOC', email='k@c.test', password='x', phone='0900')
        self.koc = KOC.objects.create(user=self.koc_user, approval_status='approved')

    def _get(self, user=None):
        client = AuthClient(user=user) if user else AuthClient()
        res = client.get('/api/consumer/product/campaign', {'Product_id': self.product.product_id})
        self.assertEqual(res.status_code, 200, res.content)
        return res.json()

    def test_discount_hidden_until_application_approved(self):
        for data in [self._get(), self._get(self.koc_user)]:
            self.assertFalse(data['discount_unlocked'])
            self.assertNotIn('discount_value', data)
            self.assertNotIn('description', data)

        application = Application.objects.create(koc=self.koc, campaign=self.campaign, status='pending')
        self.assertFalse(self._get(self.koc_user)['discount_unlocked'])

        application.status = 'approved'
        application.save(update_fields=['status'])
        data = self._get(self.koc_user)
        self.assertTrue(data['discount_unlocked'])
        self.assertEqual((data['discount_type'], data['discount_value']), ('percentage', 15.0))
