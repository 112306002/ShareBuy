"""
廠商與消費者／KOC 的聊天依訂單分頁（api/views/inquiry.py、order_chat.py）：

1. 「一般問題」（商品詢問）一個分頁，每張訂單各自一個分頁，未讀數各自算
2. 訂單結束（完成且過了退貨期、或取消）後，那個分頁兩邊都看不到、也不能再傳
"""
from datetime import timedelta
from decimal import Decimal

from django.test import TestCase
from django.utils import timezone

from api.models import Order, OrderItem, Product, User, Vendor
from api.test_auth_helpers import AuthClient


class InquiryThreadsTest(TestCase):
    def setUp(self):
        self.vendor = Vendor.objects.create(vendor_id='V00001', company_name='水壺廠', contact_name='王', email='v@t.test',
                                            password='x', tax_id='1', status='approved')
        self.user = User.objects.create(role='consumer', name='小明', email='u@t.test', password='x', phone='0911')
        product = Product.objects.create(vendor_id='V00001', product_name='保溫水壺', price=590, stock=5, status='active')
        self.order = Order.objects.create(user=self.user, total_amount=Decimal('720'), shipping_fee=Decimal('130'))
        OrderItem.objects.create(order=self.order, product=product, quantity=1, unit_price=590, subtotal=590)
        self.client = AuthClient(user=self.user, vendor=self.vendor)
        self.thread = f'order:{self.order.order_id}'

    def _user_general(self, content='有現貨嗎？'):
        return self.client.post('/api/consumer/inquiry/sendMessage', {
            'user_id': self.user.user_id, 'vendor_id': 'V00001', 'content': content}, content_type='application/json')

    def _user_order(self, content='什麼時候出貨？'):
        return self.client.post('/api/user/orderChat/sendMessage', {
            'user_id': self.user.user_id, 'order_id': str(self.order.order_id), 'content': content},
            content_type='application/json')

    def _vendor_messages(self, **params):
        room_id = self.client.get('/api/vendor/inquiry/list', {'vendor_id': 'V00001'}).json()['rooms'][0]['room_id']
        return room_id, self.client.get('/api/vendor/inquiry/getMessages', {
            'vendor_id': 'V00001', 'room_id': room_id, **params}).json()

    def _close_order(self):
        self.order.order_status = 'completed'
        self.order.delivered_at = timezone.now() - timedelta(days=30)
        self.order.save(update_fields=['order_status', 'delivered_at'])

    def test_threads_and_per_thread_unread(self):
        self._user_general()
        self.assertEqual(self._user_order().status_code, 201)

        room_id, body = self._vendor_messages(thread='general')
        self.assertEqual([t['key'] for t in body['threads']], ['general', self.thread])
        self.assertEqual(body['threads'][1]['unread_count'], 1)  # 只打開一般問題，訂單分頁還是未讀

        # 廠商在訂單分頁回覆
        res = self.client.post('/api/vendor/inquiry/sendMessage', {
            'vendor_id': 'V00001', 'room_id': room_id, 'content': '明天出貨', 'order_id': str(self.order.order_id)},
            content_type='application/json')
        self.assertEqual(res.json()['message']['thread'], self.thread)

        # 訂單頁的聊天只看這張訂單
        body = self.client.get('/api/user/orderChat/getMessages', {
            'user_id': self.user.user_id, 'order_id': str(self.order.order_id)}).json()
        self.assertEqual([m['content'] for m in body['messages']], ['什麼時候出貨？', '明天出貨'])
        self.assertFalse(body['closed'])

    def test_closed_order_thread_hidden_both_sides(self):
        self._user_general()
        self._user_order()
        self._close_order()

        _room_id, body = self._vendor_messages()
        self.assertEqual([t['key'] for t in body['threads']], ['general'])
        self.assertEqual([m['content'] for m in body['messages']], ['有現貨嗎？'])

        body = self.client.get('/api/consumer/inquiry/getMessages', {
            'user_id': self.user.user_id, 'vendor_id': 'V00001'}).json()
        self.assertEqual([t['key'] for t in body['threads']], ['general'])

        body = self.client.get('/api/user/orderChat/getMessages', {
            'user_id': self.user.user_id, 'order_id': str(self.order.order_id)}).json()
        self.assertTrue(body['closed'])
        self.assertEqual(body['messages'], [])
        self.assertEqual(self._user_order().status_code, 400)
        self.assertEqual(self.client.get('/api/vendor/orderChat/list', {'vendor_id': 'V00001'}).json()['rooms'], [])

    def test_room_with_only_closed_orders_disappears_from_list(self):
        self._user_order()
        self._close_order()
        self.assertEqual(self.client.get('/api/vendor/inquiry/list', {'vendor_id': 'V00001'}).json()['rooms'], [])
        self.assertEqual(self.client.get('/api/consumer/inquiry/list', {
            'user_id': self.user.user_id}).json()['rooms'], [])
