"""
固定金額的活動折扣每筆訂單只折一次，跟買幾件、拆成幾行（選項）無關；
折扣按小計比例攤到各行，加總要剛好等於折扣金額。百分比折扣照舊每行各自打折。
"""
from datetime import timedelta
from decimal import Decimal

from django.test import TestCase
from django.utils import timezone

from api.models import (
    KOC, Application, CampaignProduct, Campaigns, CouponNew, KOCMissionNew, Order, OrderItem, Product, ProductOption,
    User, Vendor,
)
from api.test_auth_helpers import AuthClient


class FixedDiscountPerOrderTest(TestCase):
    def setUp(self):
        vendor = Vendor.objects.create(vendor_id='V00001', company_name='枕頭廠', contact_name='王', email='v@c.test',
                                       password='x', tax_id='1', status='approved')
        self.product = Product.objects.create(vendor_id='V00001', product_name='枕頭', price=1000, stock=30,
                                              status='active', option_label='顏色')
        self.options = [
            ProductOption.objects.create(product=self.product, name=name, value1=name, stock=10)
            for name in ('藍', '白', '灰')
        ]
        self.other_product = Product.objects.create(vendor_id='V00001', product_name='不在活動', price=500, stock=10,
                                                    status='active')
        now = timezone.now()
        campaign = Campaigns.objects.create(vendor=vendor, name='枕頭推廣', budget=1000, reward_type='cash',
                                            start_date=now - timedelta(days=1), end_date=now + timedelta(days=10))
        self.campaign_product = CampaignProduct.objects.create(campaign=campaign, product=self.product,
                                                               discount_type='fixed', discount_value=100)
        koc_user = User.objects.create(role='koc', name='KOC', email='k@c.test', password='x', phone='0900')
        koc = KOC.objects.create(user=koc_user, approval_status='approved')
        application = Application.objects.create(koc=koc, campaign=campaign, status='approved')
        mission = KOCMissionNew.objects.create(application=application, koc=koc, stage='publishing')
        CouponNew.objects.create(kocmission=mission, promotion_code='KOC1', status='active')
        self.buyer = User.objects.create(role='consumer', name='買家', email='b@c.test', password='x', phone='0911')
        self.client = AuthClient(user=self.buyer)

    def _order(self, items):
        res = self.client.post('/api/consumer/order/create', {
            'User_id': self.buyer.user_id, 'Promotion_code': 'KOC1', 'shipping_method': 'cvs', 'store_id': '123',
            'store_name': '門市', 'store_address': '地址', 'items': items,
            'recipient': '測試收件人', 'recipient_phone': '0912345678',
        }, content_type='application/json')
        self.assertEqual(res.status_code, 201, res.content)
        order = Order.objects.get(order_id=res.json()['orderId'])
        return order, sorted(OrderItem.objects.filter(order=order), key=lambda item: item.option_name or '')

    def _line(self, option, quantity=1):
        return {'Product_id': self.product.product_id, 'Quantity': quantity, 'Option_id': option.option_id}

    def test_same_total_whether_one_line_or_many(self):
        order, _ = self._order([self._line(self.options[0], 3)])
        self.assertEqual(order.total_amount, Decimal('2900') + order.shipping_fee)

        Order.objects.filter(pk=order.pk).update(order_status='cancelled')
        order, items = self._order([self._line(option) for option in self.options])
        self.assertEqual(order.total_amount, Decimal('2900') + order.shipping_fee)
        # 100 攤到三行除不盡，加總還是剛好 100；金額取整到元（綠界 TotalAmount 僅接受整數）
        self.assertEqual(sum(item.subtotal for item in items), Decimal('2900'))
        self.assertEqual(sorted(item.subtotal for item in items),
                         [Decimal('966'), Decimal('967'), Decimal('967')])

    def test_split_is_proportional_and_other_products_untouched(self):
        order, items = self._order([
            self._line(self.options[0], 3), self._line(self.options[1], 1),
            {'Product_id': self.other_product.product_id, 'Quantity': 1},
        ])
        by_option = {item.option_name: item.subtotal for item in items}
        self.assertEqual(by_option['藍'], Decimal('2925'))
        self.assertEqual(by_option['白'], Decimal('975'))
        self.assertEqual(by_option[None], Decimal('500'))
        self.assertEqual(order.total_amount, Decimal('4400') + order.shipping_fee)

    def test_discount_capped_at_product_total(self):
        CampaignProduct.objects.filter(pk=self.campaign_product.pk).update(discount_value=5000)
        order, items = self._order([self._line(self.options[0]), self._line(self.options[1])])
        self.assertEqual([item.subtotal for item in items], [Decimal('0'), Decimal('0')])
        self.assertEqual(order.total_amount, order.shipping_fee)

    def test_percentage_still_per_line(self):
        CampaignProduct.objects.filter(pk=self.campaign_product.pk).update(discount_type='percentage',
                                                                           discount_value=10)
        order, items = self._order([self._line(option) for option in self.options])
        self.assertEqual([item.subtotal for item in items], [Decimal('900')] * 3)
