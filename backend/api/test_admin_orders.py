"""
平台訂單管理（平台買進再賣，平台要看得到每一張訂單）：

1. 客服、財務看得到；審核員、上架人員不行。
2. 每筆訂單帶出消費者、收件人、廠商、品項、付款、出貨物流、發票與退貨狀況。
3. 分頁標籤（待出貨、退貨中、發票異常…）的篩選與筆數，搜尋訂單編號與消費者。
"""
from decimal import Decimal

from django.test import TestCase, RequestFactory

from api.models import Address, Admins, Order, OrderItem, Product, ReturnRequest, ShipmentInfo, User, Vendor
from api.views.platform import admin_list_orders
from payments.models import PaymentTransaction


class AdminOrderListTest(TestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.support = Admins.objects.create(name='客服', email='s@o.test', password='x', role='support', status='active')
        self.finance = Admins.objects.create(name='財務', email='f@o.test', password='x', role='finance', status='active')
        self.catalog = Admins.objects.create(name='上架', email='c@o.test', password='x', role='catalog', status='active')
        self.vendor = Vendor.objects.create(
            vendor_id='V00001', company_name='好物公司', contact_name='王', email='v@o.test',
            password='x', tax_id='12345678', status='approved')
        self.consumer = User.objects.create(role='consumer', name='林小美', email='may@o.test', password='x', phone='0911222333')
        self.address = Address.objects.create(
            user=self.consumer, recipient_name='林小美', phone='0911222333',
            city='台北市', district='信義區', detail_address='松仁路1號', postal_code='110')
        self.product = Product.objects.create(
            vendor_id=self.vendor.vendor_id, product_name='防曬乳', price=500, stock=10, status='active')

    def _order(self, payment_status='paid', shipping_status='unshipped', order_status='pending', **extra):
        order = Order.objects.create(
            user=self.consumer, address=self.address, total_amount=Decimal('1060'), shipping_fee=Decimal('60'),
            payment_status=payment_status, shipping_status=shipping_status, order_status=order_status, **extra)
        OrderItem.objects.create(order=order, product=self.product, quantity=2,
                                 unit_price=Decimal('500'), subtotal=Decimal('1000'))
        return order

    def _get(self, admin, **params):
        return admin_list_orders(self.factory.get('/', {'Admin_id': admin.admin_id, **params}))

    def test_roles(self):
        self.assertEqual(self._get(self.support).status_code, 200)
        self.assertEqual(self._get(self.finance).status_code, 200)
        self.assertEqual(self._get(self.catalog).status_code, 403)

    def test_order_detail_fields(self):
        order = self._order(invoice_number='AB12345678', invoice_status='issued')
        ShipmentInfo.objects.create(order=order, logistics_type='CVS', logistics_sub_type='UNIMARTC2C',
                                    store_name='建盛門市', ecpay_logistics_id='999', shipping_status='pending')
        PaymentTransaction.objects.create(order=order, merchant_trade_no='KOC0001', amount=order.total_amount,
                                          status=PaymentTransaction.STATUS_PAID, ecpay_trade_no='2610180000000001')
        res = self._get(self.support)
        row = res.data['orders'][0]
        self.assertEqual(row['consumer_name'], '林小美')
        self.assertEqual(row['vendors'], [{'vendor_id': 'V00001', 'name': '好物公司'}])
        self.assertEqual(row['items'][0]['quantity'], 2)
        self.assertEqual(row['payment_status_label'], '已付款')
        self.assertEqual(row['payment_trade_no'], '2610180000000001')
        self.assertEqual(row['shipping_method'], '7-ELEVEN 取貨')
        self.assertEqual(row['store_name'], '建盛門市')
        self.assertEqual(row['invoice_number'], 'AB12345678')
        self.assertIn('松仁路1號', row['recipient_address'])

    def test_tabs_and_counts(self):
        to_ship = self._order()
        self._order(payment_status='unpaid')
        self._order(shipping_status='delivered', order_status='completed')
        self._order(invoice_status='failed')
        returned = self._order(shipping_status='delivered')
        ReturnRequest.objects.create(order=returned, user=self.consumer, reason='other',
                                     requested_amount=Decimal('1060'), status='approved')

        res = self._get(self.support, tab='to_ship')
        self.assertEqual(res.data['counts']['all'], 5)
        self.assertEqual(res.data['counts']['to_ship'], 2)  # to_ship + invoice_failed 那張也還沒出貨
        self.assertEqual(res.data['counts']['unpaid'], 1)
        self.assertEqual(res.data['counts']['completed'], 1)
        self.assertEqual(res.data['counts']['returns'], 1)
        self.assertEqual(res.data['counts']['invoice_failed'], 1)
        self.assertIn(str(to_ship.order_id), [o['order_id'] for o in res.data['orders']])

        res = self._get(self.support, tab='returns')
        self.assertEqual(res.data['orders'][0]['returns'][0]['status'], 'approved')

        self.assertEqual(self._get(self.support, tab='nope').status_code, 400)

    def test_search(self):
        order = self._order()
        other_user = User.objects.create(role='consumer', name='陳大文', email='w@o.test', password='x', phone='0922000000')
        Order.objects.create(user=other_user, total_amount=Decimal('100'), payment_status='paid')

        self.assertEqual(self._get(self.support, q='小美').data['total'], 1)
        self.assertEqual(self._get(self.support, q='0922000000').data['total'], 1)
        prefix = str(order.order_id)[:8]
        res = self._get(self.support, q=prefix)
        self.assertEqual([o['order_id'] for o in res.data['orders']], [str(order.order_id)])
