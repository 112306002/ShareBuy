"""
搶購不能超賣（api/views/constants.deduct_stock_for_lines）：

下單前的庫存檢查沒有上鎖，同時搶最後幾件時兩筆訂單可能都通過檢查（壓測重現過：
庫存 50 件被下了 52 筆）。扣庫存時鎖住商品再確認一次，不夠就整筆訂單不成立。
"""
from datetime import timedelta
from unittest import mock

from django.test import TestCase
from django.utils import timezone

from api.models import Campaigns, CampaignProduct, Order, Product, ProductOption, User, Vendor
from api.test_auth_helpers import AuthClient
from api.views import constants
from api.views.constants import StockShortageError, deduct_stock_for_lines


class StockOversellTest(TestCase):
    def setUp(self):
        self.vendor = Vendor.objects.create(
            vendor_id='V00001', company_name='搶購廠', contact_name='王', email='v@oversell.test',
            password='x', tax_id='12345678', status='approved',
        )
        self.buyer = User.objects.create(role='2', name='買家', email='b@oversell.test', password='x', phone='0911')
        self.product = Product.objects.create(
            vendor_id='V00001', product_name='限量商品', price=999, stock=1, status='active',
        )
        now = timezone.now()
        campaign = Campaigns.objects.create(vendor=self.vendor, name='活動', budget=1000, reward_type='cash',
                                            start_date=now - timedelta(days=1), end_date=now + timedelta(days=5))
        CampaignProduct.objects.create(campaign=campaign, product=self.product)
        self.client = AuthClient(user=self.buyer)

    def _order(self):
        return self.client.post('/api/consumer/order/create', {
            'User_id': self.buyer.user_id, 'items': [{'Product_id': self.product.product_id, 'Quantity': 1}],
            'shipping_method': 'home', 'recipient': '測試收件人', 'recipient_phone': '0912345678',
            'recipient_address': '測試地址123號', 'recipient_city': '台北市', 'recipient_district': '大安區',
            'recipient_postal_code': '106',
        }, content_type='application/json')

    def test_last_unit_taken_after_precheck_rejects_order(self):
        real_check = constants.find_stock_shortage

        def another_buyer_takes_it(lines):
            # 下單前的檢查通過之後、扣庫存之前，另一筆訂單把最後一件買走了
            shortages = real_check(lines)
            Product.objects.filter(pk=self.product.pk).update(stock=0)
            return shortages

        with mock.patch('api.views.consumer.checkout.find_stock_shortage', side_effect=another_buyer_takes_it):
            res = self._order()

        self.assertEqual(res.status_code, 400, res.content)
        self.assertIn('限量商品 庫存不足', res.json()['err'])
        self.assertFalse(Order.objects.exists())
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock, 0)

    def test_enough_stock_still_orders(self):
        res = self._order()
        self.assertEqual(res.status_code, 201, res.content)
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock, 0)
        self.assertEqual(self._order().status_code, 400)  # 賣完了

    def test_option_shortage_raises_without_deducting_anything(self):
        option = ProductOption.objects.create(product=self.product, name='粉色', stock=1)
        Product.objects.filter(pk=self.product.pk).update(stock=5)
        self.product.refresh_from_db()

        with self.assertRaises(StockShortageError) as ctx:
            deduct_stock_for_lines([(self.product, 2, option.option_id)])

        self.assertEqual(ctx.exception.shortages, ['限量商品（粉色）'])
        self.product.refresh_from_db()
        option.refresh_from_db()
        self.assertEqual((self.product.stock, option.stock), (5, 1))
