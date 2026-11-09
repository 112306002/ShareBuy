"""
優惠碼折扣由平台出，只有平台能設定：
1. 廠商建立、發佈活動一律不吃折扣欄位，活動停在「待平台設定折扣」，KOC、消費者都看不到也不能申請。
2. 平台設定折扣後才上線；平台不能把折扣留空就上線。
3. 廠商修改活動不能動到平台設定的折扣；已上線的活動不能自己換商品。
"""
from datetime import date, timedelta
from decimal import Decimal

from django.test import TestCase

from api.models import KOC, Admins, CampaignProduct, Campaigns, Order, OrderItem, Product, User, Vendor
from api.test_auth_helpers import AuthClient
from api.views.constants import sync_expired_promoting_missions
from api.views.constants import VENDOR_CAMPAIGN_TERMS_VERSION


class VendorCampaignDiscountTest(TestCase):
    def setUp(self):
        self.vendor = Vendor.objects.create(vendor_id='V00001', company_name='枕頭廠', contact_name='王',
                                            email='v@c.test', password='x', tax_id='12345678', status='approved')
        self.product = Product.objects.create(vendor_id='V00001', product_name='枕頭', price=1000, stock=10,
                                              status='active')
        self.other_product = Product.objects.create(vendor_id='V00001', product_name='棉被', price=2000, stock=10,
                                                    status='active')
        self.admin = Admins.objects.create(name='上架', email='c@c.test', password='x', role='catalog', status='active')
        self.vendor_client = AuthClient(vendor=self.vendor)
        self.admin_client = AuthClient(admin=self.admin)

    def _payload(self, **overrides):
        start = date.today() - timedelta(days=1)
        payload = {
            'vendor_id': 'V00001', 'name': '活動', 'promo_days': 7, 'status': 'active',
            'start_date': str(start), 'end_date': str(start + timedelta(days=30)),
            'product_id': self.product.product_id,
            'campaign_terms_version': VENDOR_CAMPAIGN_TERMS_VERSION,
        }
        payload.update(overrides)
        return payload

    def _vendor(self, action, **overrides):
        return self.vendor_client.post(f'/api/vendor/campaign/{action}', self._payload(**overrides),
                                       content_type='application/json')

    def _platform(self, action, **overrides):
        return self.admin_client.post(f'/api/platform/campaign/{action}',
                                      self._payload(Admin_id=self.admin.pk, **overrides),
                                      content_type='application/json')

    def _submit(self, **overrides):
        res = self._vendor('create', **overrides)
        self.assertIn(res.status_code, (200, 201), res.content)
        return Campaigns.objects.get(campaign_id=res.json()['campaign_id'])

    def _rule(self, campaign):
        rule = CampaignProduct.objects.get(campaign=campaign)
        return rule.discount_type, rule.discount_value

    def _publish(self, campaign, **overrides):
        res = self._platform('update', campaign_id=str(campaign.campaign_id), discount_type='percentage',
                             discount_value='15', **overrides)
        self.assertEqual(res.status_code, 200, res.content)
        campaign.refresh_from_db()

    def test_vendor_submit_ignores_discount_and_waits_for_platform(self):
        campaign = self._submit(discount_type='fixed', discount_value='500')
        self.assertEqual(campaign.status, 'pending_discount')
        self.assertEqual(self._rule(campaign), ('percentage', Decimal('0')))

    def test_vendor_draft_ignores_discount_and_publishes_to_pending(self):
        res = self._vendor('create', status='draft', discount_type='fixed', discount_value='500')
        self.assertIn(res.status_code, (200, 201), res.content)
        campaign = Campaigns.objects.get(campaign_id=res.json()['campaign_id'])
        self.assertEqual(self._rule(campaign), ('percentage', Decimal('0')))

        res = self._vendor('update', campaign_id=str(campaign.campaign_id))
        self.assertEqual(res.status_code, 200, res.content)
        campaign.refresh_from_db()
        self.assertEqual(campaign.status, 'pending_discount')

    def test_platform_sets_discount_and_goes_live(self):
        campaign = self._submit()
        res = self._platform('update', campaign_id=str(campaign.campaign_id), discount_type='percentage',
                             discount_value='0', status='pending_discount')
        self.assertEqual(res.status_code, 400, res.content)
        campaign.refresh_from_db()
        self.assertEqual(campaign.status, 'pending_discount')

        self._publish(campaign, status='pending_discount')
        self.assertEqual(campaign.status, 'active')
        self.assertEqual(self._rule(campaign), ('percentage', Decimal('15')))

    def test_platform_can_create_live_campaign_directly(self):
        res = self._platform('create', discount_type='percentage', discount_value='15')
        self.assertIn(res.status_code, (200, 201), res.content)
        campaign = Campaigns.objects.get(campaign_id=res.json()['campaign_id'])
        self.assertEqual(campaign.status, 'active')

    def test_vendor_edit_keeps_platform_discount(self):
        campaign = self._submit()
        self._publish(campaign)

        res = self._vendor('update', campaign_id=str(campaign.campaign_id), name='新名稱', discount_type='fixed',
                           discount_value='999')
        self.assertEqual(res.status_code, 200, res.content)
        campaign.refresh_from_db()
        self.assertEqual((campaign.name, campaign.status), ('新名稱', 'active'))
        self.assertEqual(self._rule(campaign), ('percentage', Decimal('15')))

    def test_vendor_edit_pending_stays_pending(self):
        campaign = self._submit()
        res = self._vendor('update', campaign_id=str(campaign.campaign_id), name='新名稱', status='pending_discount')
        self.assertEqual(res.status_code, 200, res.content)
        campaign.refresh_from_db()
        self.assertEqual((campaign.name, campaign.status), ('新名稱', 'pending_discount'))

    def test_vendor_cannot_change_product_after_live(self):
        campaign = self._submit()
        self._publish(campaign)
        res = self._vendor('update', campaign_id=str(campaign.campaign_id), product_id=self.other_product.product_id)
        self.assertEqual(res.status_code, 400, res.content)
        self.assertEqual(CampaignProduct.objects.get(campaign=campaign).product, self.product)

    def test_pending_campaign_hidden_from_shop_but_occupies_product(self):
        campaign = self._submit()
        res = AuthClient().get('/api/consumer/product/detail', {'Product_id': self.product.product_id})
        self.assertEqual(res.status_code, 404)

        res = self._vendor('create', name='第二個活動')
        self.assertEqual(res.status_code, 400, res.content)

        self._publish(campaign)
        res = AuthClient().get('/api/consumer/product/detail', {'Product_id': self.product.product_id})
        self.assertEqual(res.status_code, 200)

    def test_koc_cannot_apply_to_pending_campaign(self):
        campaign = self._submit()
        user = User.objects.create(role='koc', name='KOC', email='k@c.test', password='x', phone='0900')
        koc = KOC.objects.create(user=user, approval_status='approved')
        order = Order.objects.create(user=user, total_amount=1000, shipping_fee=0, payment_status='paid',
                                     order_status='completed')
        OrderItem.objects.create(order=order, product=self.product, quantity=1, unit_price=1000, subtotal=1000)
        res = AuthClient(user=user).post('/api/koc/application/applyMission', {
            'koc_id': koc.pk, 'order_id': str(order.order_id), 'campaign_id': str(campaign.campaign_id),
        }, content_type='application/json')
        self.assertEqual(res.status_code, 400, res.content)
        self.assertEqual(res.json()['err'], '此活動尚未開放申請')

    def test_expired_pending_campaign_closes(self):
        campaign = self._submit()
        Campaigns.objects.filter(pk=campaign.pk).update(end_date=campaign.end_date - timedelta(days=60))
        sync_expired_promoting_missions()
        campaign.refresh_from_db()
        self.assertEqual(campaign.status, 'closed')

    def test_vendor_can_withdraw_pending_campaign(self):
        campaign = self._submit()
        res = self.vendor_client.post('/api/vendor/campaign/delete', {
            'vendor_id': 'V00001', 'campaign_id': str(campaign.campaign_id),
        }, content_type='application/json')
        self.assertEqual(res.status_code, 200, res.content)
        self.assertFalse(Campaigns.objects.filter(pk=campaign.pk).exists())

    def test_platform_lists_pending_across_vendors(self):
        campaign = self._submit()
        other_vendor = Vendor.objects.create(vendor_id='V00002', company_name='別家', contact_name='李',
                                             email='v2@c.test', password='x', tax_id='87654321', status='approved')
        Campaigns.objects.create(vendor=other_vendor, name='草稿', budget=0, reward_type='cash', status='draft',
                                 start_date=campaign.start_date, end_date=campaign.end_date)

        res = self.admin_client.get('/api/platform/campaign/pending-discount', {'Admin_id': self.admin.pk})
        self.assertEqual(res.status_code, 200, res.content)
        rows = res.json()['campaigns']
        self.assertEqual([row['campaign_id'] for row in rows], [str(campaign.campaign_id)])
        self.assertEqual(rows[0]['vendor_name'], '枕頭廠')
        self.assertEqual(rows[0]['product_names'], ['枕頭'])

        self._publish(campaign)
        res = self.admin_client.get('/api/platform/campaign/pending-discount', {'Admin_id': self.admin.pk})
        self.assertEqual(res.json()['campaigns'], [])

    def test_pending_list_requires_catalog_admin(self):
        reviewer = Admins.objects.create(name='審核', email='r@c.test', password='x', role='reviewer', status='active')
        res = AuthClient(admin=reviewer).get('/api/platform/campaign/pending-discount', {'Admin_id': reviewer.pk})
        self.assertEqual(res.status_code, 403, res.content)

