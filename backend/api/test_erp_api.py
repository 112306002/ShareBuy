"""
廠商 ERP 串接 API（api/erp_api.py）：

1. 金鑰：產生時只回傳一次完整金鑰、資料庫只存雜湊；撤銷後失效；別家廠商的金鑰看不到這家的訂單。
2. 欄位：給成本價 × 件數、廠商料號、組合拆單品、退貨件數；不給售價、優惠碼、Email、發票號碼。
3. 增量同步：物流或退貨有變動時訂單的 updated_at 會跟著更新，updated_since 只拿到之後有變動的訂單。
4. 個資：訂單完成後收件人遮罩。
5. 廠商網頁的訂單 API 與 CSV 也改成成本價。
"""
import csv
import io
from datetime import timedelta
from decimal import Decimal

from django.core.cache import cache
from django.test import TestCase, RequestFactory
from django.utils import timezone

from api.erp_api import (
    erp_get_order, erp_list_orders, hash_api_key, vendor_api_key_create, vendor_api_key_list, vendor_api_key_revoke,
)
from api.models import (
    Address, Order, OrderItem, Product, ProductBundleItem, ReturnRequest, ShipmentInfo, User, Vendor, VendorApiKey,
)
from api.views.vendor import vendor_order_get_detail, vendor_order_getlist
from api.views.vendor_reports import vendor_report_export


class ErpApiTest(TestCase):
    def setUp(self):
        cache.clear()
        self.factory = RequestFactory()
        self.vendor = Vendor.objects.create(
            vendor_id='V00001', company_name='好物公司', contact_name='王', email='v@erp.test',
            password='x', tax_id='12345678', status='approved')
        self.other_vendor = Vendor.objects.create(
            vendor_id='V00002', company_name='別家', contact_name='陳', email='o@erp.test',
            password='x', tax_id='87654321', status='approved')
        self.consumer = User.objects.create(role='consumer', name='林小美', email='may@erp.test', password='x', phone='0911222333')
        self.address = Address.objects.create(
            user=self.consumer, recipient_name='林小美', phone='0911222333',
            city='台北市', district='信義區', detail_address='松仁路1號', postal_code='110')
        self.sunscreen = Product.objects.create(
            vendor_id='V00001', product_name='防曬乳', price=500, stock=10, status='active',
            cost_price=Decimal('300'), vendor_sku='SUN-001')
        self.cleanser = Product.objects.create(
            vendor_id='V00001', product_name='卸妝油', price=400, stock=10, status='active',
            cost_price=Decimal('200'), vendor_sku='CLN-002')
        self.bundle = Product.objects.create(
            vendor_id='V00001', product_name='保養組', price=800, stock=5, status='active',
            cost_price=Decimal('450'), vendor_sku='SET-100', is_bundle=True)
        ProductBundleItem.objects.create(bundle=self.bundle, component=self.sunscreen, quantity=1)
        ProductBundleItem.objects.create(bundle=self.bundle, component=self.cleanser, quantity=1)
        self.raw_key = self._create_key()

    def _create_key(self, vendor=None):
        res = vendor_api_key_create(self.factory.post(
            '/', {'vendor_id': (vendor or self.vendor).vendor_id, 'name': 'ERP 正式'}, content_type='application/json'))
        self.assertEqual(res.status_code, 201, res.data)
        return res.data['api_key']

    def _order(self, **extra):
        fields = {'payment_status': 'paid', **extra}
        order = Order.objects.create(
            user=self.consumer, address=self.address, total_amount=Decimal('1860'), shipping_fee=Decimal('60'),
            promotion_code='KOC123', invoice_number='AB12345678', **fields)
        OrderItem.objects.create(order=order, product=self.sunscreen, quantity=2,
                                 unit_price=Decimal('500'), subtotal=Decimal('1000'))
        OrderItem.objects.create(order=order, product=self.bundle, quantity=1,
                                 unit_price=Decimal('800'), subtotal=Decimal('800'))
        ShipmentInfo.objects.create(order=order, logistics_type='HOME', logistics_sub_type='TCAT',
                                    shipping_status='pending')
        return order

    def _erp_get(self, view, key=None, **kwargs):
        params = kwargs.pop('params', {})
        request = self.factory.get('/', params, HTTP_AUTHORIZATION=f'Bearer {key or self.raw_key}')
        return view(request, **kwargs)

    # ---- 1. 金鑰 ----

    def test_key_is_hashed_and_shown_once(self):
        stored = VendorApiKey.objects.get(vendor=self.vendor)
        self.assertEqual(stored.key_hash, hash_api_key(self.raw_key))
        self.assertTrue(self.raw_key.startswith(stored.prefix))
        listed = vendor_api_key_list(self.factory.get('/', {'vendor_id': 'V00001'})).data['keys']
        self.assertNotIn('api_key', listed[0])
        self.assertEqual(listed[0]['prefix'], stored.prefix)

    def test_missing_wrong_and_revoked_keys_are_rejected(self):
        self.assertEqual(erp_list_orders(self.factory.get('/')).status_code, 401)
        self.assertEqual(self._erp_get(erp_list_orders, key='sbk_wrong').status_code, 401)
        key_id = VendorApiKey.objects.get(vendor=self.vendor).key_id
        vendor_api_key_revoke(self.factory.post(
            '/', {'vendor_id': 'V00001', 'key_id': key_id}, content_type='application/json'))
        self.assertEqual(self._erp_get(erp_list_orders).status_code, 401)

    def test_other_vendor_cannot_see_orders(self):
        order = self._order()
        other_key = self._create_key(self.other_vendor)
        res = self._erp_get(erp_list_orders, key=other_key)
        self.assertEqual(res.data['total'], 0)
        res = self._erp_get(erp_get_order, key=other_key, order_id=str(order.order_id))
        self.assertEqual(res.status_code, 404)

    # ---- 2. 欄位 ----

    def test_order_fields_use_cost_and_hide_sales_info(self):
        order = self._order()
        res = self._erp_get(erp_get_order, order_id=str(order.order_id))
        self.assertEqual(res.status_code, 200, res.data)
        data = res.data['order']
        self.assertEqual(data['status'], 'to_ship')
        self.assertEqual(data['cost_amount'], 1050.0)  # 2 × 300 + 1 × 450
        # 品項順序依 order_item_id（UUID，隨機）排，不能假設第幾個是哪個商品，用 SKU 找
        items = {item['vendor_sku']: item for item in data['items']}
        sunscreen = items['SUN-001']
        self.assertEqual((sunscreen['unit_cost'], sunscreen['cost_amount']), (300.0, 600.0))
        bundle = next(item for item in data['items'] if item['bundle_items'])
        self.assertEqual([c['vendor_sku'] for c in bundle['bundle_items']], ['SUN-001', 'CLN-002'])
        self.assertEqual(data['shipping']['recipient_name'], '林小美')
        self.assertEqual(data['shipping']['address'], '台北市信義區松仁路1號')

        text = str(res.data)
        for hidden in ('KOC123', 'AB12345678', 'may@erp.test', "'unit_price'", "'subtotal'", "'total_amount'"):
            self.assertNotIn(hidden, text)

    def test_unpaid_orders_are_not_sent(self):
        self._order(payment_status='unpaid')
        self.assertEqual(self._erp_get(erp_list_orders).data['total'], 0)

    def test_refunded_quantity(self):
        order = self._order()
        item = order.items.get(product=self.sunscreen)
        ReturnRequest.objects.create(order=order, order_item=item, user=self.consumer, quantity=1, reason='other',
                                     requested_amount=Decimal('500'), status='refunded')
        data = self._erp_get(erp_get_order, order_id=str(order.order_id)).data['order']
        returned = {i['order_item_id']: i['returned_quantity'] for i in data['items']}
        self.assertEqual(returned.pop(str(item.order_item_id)), 1)
        self.assertEqual(set(returned.values()), {0})
        self.assertEqual(data['returns'][0]['status'], 'refunded')

    # ---- 3. 增量同步 ----

    def test_updated_since_picks_up_shipment_changes(self):
        old = self._order()
        Order.objects.filter(order_id=old.order_id).update(updated_at=timezone.now() - timedelta(days=2))
        recent = self._order()
        since = (timezone.now() - timedelta(hours=1)).isoformat()

        res = self._erp_get(erp_list_orders, params={'updated_since': since})
        self.assertEqual([o['order_id'] for o in res.data['orders']], [str(recent.order_id)])

        shipment = ShipmentInfo.objects.get(order=old)
        shipment.tracking_number = '900000001'
        shipment.save()
        res = self._erp_get(erp_list_orders, params={'updated_since': since})
        self.assertIn(str(old.order_id), [o['order_id'] for o in res.data['orders']])

        self.assertEqual(self._erp_get(erp_list_orders, params={'updated_since': 'nope'}).status_code, 400)

    def test_status_filter_and_paging(self):
        for _ in range(3):
            self._order()
        self._order(shipping_status='shipped')
        res = self._erp_get(erp_list_orders, params={'status': 'to_ship', 'page_size': 2})
        self.assertEqual(res.data['total'], 3)
        self.assertEqual(len(res.data['orders']), 2)
        self.assertEqual(res.data['next_page'], 2)
        self.assertEqual(self._erp_get(erp_list_orders, params={'status': 'bad'}).status_code, 400)

    # ---- 4. 個資 ----

    def test_recipient_masked_after_completion(self):
        order = self._order(order_status='completed', shipping_status='delivered')
        shipping = self._erp_get(erp_get_order, order_id=str(order.order_id)).data['order']['shipping']
        self.assertTrue(shipping['recipient_masked'])
        self.assertEqual(shipping['recipient_name'], '林*美')
        self.assertEqual(shipping['recipient_phone'], '0911***333')
        self.assertNotIn('松仁路', shipping['address'])

    # ---- 5. 廠商網頁與 CSV ----

    def test_vendor_web_order_api_uses_cost(self):
        order = self._order()
        listed = vendor_order_getlist(self.factory.get('/', {'vendor_id': 'V00001'})).data['orders'][0]
        self.assertEqual(listed['vendor_cost_amount'], '1050.00')
        self.assertNotIn('total_amount', listed)
        self.assertNotIn('promotion_code', listed)
        self.assertEqual(listed['items'][0]['unit_cost'], '300.00')
        self.assertNotIn('unit_price', listed['items'][0])

        detail = vendor_order_get_detail(self.factory.get(
            '/', {'vendor_id': 'V00001', 'order_id': str(order.order_id)})).data['order']
        self.assertEqual(detail['vendor_cost_amount'], '1050.00')
        self.assertNotIn('invoice_number', detail)

    def test_vendor_csv_uses_cost(self):
        self._order()
        res = vendor_report_export(self.factory.get('/', {'vendor_id': 'V00001', 'type': 'orders'}))
        rows = list(csv.reader(io.StringIO(res.content.decode('utf-8-sig'))))
        header = rows[0]
        self.assertIn('成本價', header)
        self.assertIn('廠商料號', header)
        self.assertNotIn('單價', header)
        self.assertNotIn('優惠碼', header)
        first = dict(zip(header, rows[1]))
        self.assertEqual(first['廠商料號'], 'SUN-001')
        self.assertEqual(float(first['貨款小計']), 600.0)
