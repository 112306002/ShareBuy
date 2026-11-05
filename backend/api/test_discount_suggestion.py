from decimal import Decimal

from django.contrib.auth.hashers import make_password
from django.test import SimpleTestCase, TestCase

from api.auth_tokens import issue_admin_token
from api.discount_suggestion import max_discount, suggest_discount
from api.models import Admins, Product, ProductOption, Vendor


def _d(value):
    return Decimal(str(value))


class MaxDiscountFormulaTests(SimpleTestCase):
    def test_margin_uses_twenty_percent_of_cost(self):
        # 毛利 120，要實收 (600 + 120) / 0.9 = 800
        rate, amount = max_discount(_d(1000), _d(600), [(1, _d(1000))])
        self.assertEqual(rate, _d('0.2'))
        self.assertEqual(amount, _d(200))

    def test_margin_has_a_floor_of_thirty(self):
        # 成本 90 的兩成只有 18，用下限 30：要實收 120 / 0.9
        rate, amount = max_discount(_d(200), _d(90), [(1, _d(200))])
        self.assertAlmostEqual(float(amount), 200 - 120 / 0.9, places=6)
        self.assertAlmostEqual(float(rate), 1 - (120 / 0.9) / 200, places=6)

    def test_percentage_is_limited_by_lowest_bulk_price(self):
        rate, _ = max_discount(_d(1000), _d(600), [(1, _d(1000)), (2, _d(900))])
        self.assertAlmostEqual(float(rate), 1 - 800 / 900, places=6)

    def test_fixed_amount_checks_every_tier(self):
        # 第 1 層可折 200；買 3 件單價 850 只多賺 3 × 50 = 150，折多了會賠
        _, amount = max_discount(_d(1000), _d(600), [(1, _d(1000)), (3, _d(850))])
        self.assertEqual(amount, _d(150))

    def test_no_room_returns_zero_not_negative(self):
        self.assertEqual(max_discount(_d(700), _d(600), [(1, _d(700))]), (Decimal('0'), Decimal('0')))


class SuggestDiscountTests(TestCase):
    def setUp(self):
        self.vendor = Vendor.objects.create(
            vendor_id='V00066', company_name='廠商', contact_name='聯絡人', email='ds@test.com',
            password='x', tax_id='12345678', status='approved',
        )

    def _product(self, **fields):
        defaults = {
            'vendor_id': self.vendor.vendor_id, 'product_name': '商品', 'price': 1000, 'stock': 100,
            'status': 'active', 'cost_price': 600,
        }
        return Product.objects.create(**{**defaults, **fields})

    def test_rounds_down_to_whole_numbers(self):
        # 上限約 7.9% 要給 7，不能四捨五入成 8
        product = self._product(price=1000, cost_price=691)
        suggestion = suggest_discount(product)
        self.assertEqual(suggestion['percentage'], 7)
        self.assertEqual(suggestion['fixed'], 78)

    def test_exact_percentage_is_not_lost_to_rounding(self):
        self.assertEqual(suggest_discount(self._product())['percentage'], 20)

    def test_missing_cost_gives_reason_instead_of_number(self):
        suggestion = suggest_discount(self._product(cost_price=None))
        self.assertIsNone(suggestion['percentage'])
        self.assertIn('成本價', suggestion['reason'])

    def test_bulk_prices_lower_the_suggestion(self):
        product = self._product(quantity_prices=[{'min_quantity': 2, 'unit_price': 900}])
        self.assertEqual(suggest_discount(product)['percentage'], 11)

    def test_varied_option_prices_use_worst_option_and_no_fixed(self):
        product = self._product()
        ProductOption.objects.create(product=product, name='大', value1='大', price=1000, cost_price=600, stock=10)
        ProductOption.objects.create(product=product, name='小', value1='小', price=500, cost_price=320, stock=10)
        suggestion = suggest_discount(product)
        # 小：毛利 64，要實收 384 / 0.9 ≈ 426.67，上限約 14.67%，比大的 20% 低
        self.assertEqual(suggestion['percentage'], 14)
        self.assertIsNone(suggestion['fixed'])

    def test_same_price_options_with_higher_cost_use_worst_option(self):
        product = self._product()
        ProductOption.objects.create(product=product, name='甲', value1='甲', price=1000, cost_price=600, stock=10)
        ProductOption.objects.create(product=product, name='乙', value1='乙', price=1000, cost_price=660, stock=10)
        suggestion = suggest_discount(product)
        # 乙：毛利 132，要實收 880
        self.assertEqual(suggestion['percentage'], 12)
        self.assertEqual(suggestion['fixed'], 120)

    def test_inactive_option_is_ignored(self):
        product = self._product()
        ProductOption.objects.create(product=product, name='甲', value1='甲', price=1000, cost_price=600, stock=10)
        ProductOption.objects.create(product=product, name='舊', value1='舊', price=1000, cost_price=990, stock=0, is_active=False)
        self.assertEqual(suggest_discount(product)['percentage'], 20)


class DiscountSuggestionApiTests(TestCase):
    def setUp(self):
        vendor = Vendor.objects.create(
            vendor_id='V00067', company_name='廠商', contact_name='聯絡人', email='dsa@test.com',
            password='x', tax_id='12345678', status='approved',
        )
        self.product = Product.objects.create(
            vendor_id=vendor.vendor_id, product_name='商品', price=1000, stock=100, status='active', cost_price=600,
        )

    def _get(self, role):
        admin = Admins.objects.create(name=role, email=f'{role}@test.com', password=make_password('x'), role=role)
        return self.client.get(
            '/api/platform/product/discount-suggestion',
            {'Admin_id': admin.pk, 'product_id': self.product.product_id},
            HTTP_AUTHORIZATION=f'Bearer {issue_admin_token(admin)}',
        )

    def test_catalog_admin_gets_suggestion(self):
        response = self._get('catalog')
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual((response.data['percentage'], response.data['fixed']), (20, 200))

    def test_other_roles_are_rejected(self):
        self.assertIn(self._get('finance').status_code, (401, 403))
