"""
任務逾期與 KOC 退貨：

1. 申請任務用的訂單正在退貨中，活動到期也不算逾期、不記違規
2. 退貨被拒絕或取消後，任務照常算逾期並記違規
3. 退的是訂單裡其他（不屬於這個活動的）商品，照常算逾期
"""
from datetime import timedelta
from decimal import Decimal

from django.test import TestCase
from django.utils import timezone

from api.models import (
    KOC, Application, CampaignProduct, Campaigns, KOCMissionNew, Order, OrderItem, Product, ReturnRequest, User,
    Vendor,
)
from api.views.constants import sync_expired_promoting_missions


class ReturnViolationTest(TestCase):
    def setUp(self):
        vendor = Vendor.objects.create(vendor_id='V00001', company_name='水壺廠', contact_name='王', email='v@t.test',
                                       password='x', tax_id='1', status='approved')
        self.bottle = Product.objects.create(vendor_id='V00001', product_name='保溫水壺', price=590, stock=5, status='active')
        self.cup = Product.objects.create(vendor_id='V00001', product_name='馬克杯', price=300, stock=5, status='active')
        now = timezone.now()
        campaign = Campaigns.objects.create(vendor=vendor, name='保溫水壺推廣', budget=1000, reward_type='cash', promo_days=0,
                                            start_date=now - timedelta(days=30), end_date=now - timedelta(days=3))
        CampaignProduct.objects.create(campaign=campaign, product=self.bottle, discount_type='percent', discount_value=10)
        self.user = User.objects.create(role='koc', name='KOC', email='k@t.test', password='x', phone='0900')
        self.koc = KOC.objects.create(user=self.user, approval_status='approved')
        self.order = Order.objects.create(user=self.user, total_amount=Decimal('890'), shipping_fee=Decimal('0'))
        self.bottle_item = OrderItem.objects.create(order=self.order, product=self.bottle, quantity=1, unit_price=590,
                                                    subtotal=590)
        self.cup_item = OrderItem.objects.create(order=self.order, product=self.cup, quantity=1, unit_price=300, subtotal=300)
        application = Application.objects.create(koc=self.koc, order=self.order, campaign=campaign, status='approved')
        self.mission = KOCMissionNew.objects.create(application=application, koc=self.koc, stage='publishing')

    def _return(self, order_item, status):
        return ReturnRequest.objects.create(order=self.order, order_item=order_item, user=self.user, reason='defective',
                                            quantity=1, requested_amount=Decimal('590'), status=status)

    def _assert_expired(self, expired):
        sync_expired_promoting_missions()
        self.mission.refresh_from_db()
        self.koc.refresh_from_db()
        self.assertEqual(self.mission.stage, 'completed' if expired else 'publishing')
        self.assertEqual(self.koc.total_violation_count, 1 if expired else 0)

    def test_active_return_skips_violation(self):
        for status in ('requested', 'returning', 'refunding'):
            ReturnRequest.objects.all().delete()
            self._return(self.bottle_item, status)
            self._assert_expired(False)

    def test_whole_order_return_skips_violation(self):
        self._return(None, 'approved')
        self._assert_expired(False)

    def test_rejected_return_counts_as_overdue(self):
        return_request = self._return(self.bottle_item, 'requested')
        self._assert_expired(False)
        return_request.status = 'rejected'
        return_request.save(update_fields=['status'])
        self._assert_expired(True)

    def test_returning_other_product_still_counts(self):
        self._return(self.cup_item, 'requested')
        self._assert_expired(True)
