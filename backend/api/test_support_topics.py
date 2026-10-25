"""
客服聊天的問題主題（api/support_topics.py）：

1. KOC 可以標記自己的任務／訂單；廠商可以標記自己的活動／任務／訂單；別人的會被擋
2. 客服端看到每則訊息的主題、列表顯示最新主題，點開看任務資料（含舊的廠商-KOC 聊天紀錄）
3. 只查得到這間聊天室那個人的主題
"""
from datetime import timedelta
from decimal import Decimal

from django.test import TestCase
from django.utils import timezone

from api.models import (
    KOC, Admins, Application, Campaigns, ChatRoom, CouponNew, KOCMissionNew, Message, Order, OrderItem, Product,
    SupportChatRoom, User, Vendor,
)
from api.test_auth_helpers import AuthClient


class SupportTopicsTest(TestCase):
    def setUp(self):
        self.vendor = Vendor.objects.create(vendor_id='V00001', company_name='水壺廠', contact_name='王', email='v@t.test',
                                            password='x', tax_id='1', status='approved')
        self.other_vendor = Vendor.objects.create(vendor_id='V00002', company_name='別家', contact_name='李',
                                                  email='v2@t.test', password='x', tax_id='2', status='approved')
        self.koc_user = User.objects.create(role='koc', name='小美', email='k@t.test', password='x', phone='0911')
        self.other_user = User.objects.create(role='koc', name='路人', email='o@t.test', password='x', phone='0922')
        self.koc = KOC.objects.create(user=self.koc_user, approval_status='approved')
        KOC.objects.create(user=self.other_user, approval_status='approved')
        self.support = Admins.objects.create(name='客服', email='s@t.test', password='x', role='support', status='active')
        now = timezone.now()
        self.campaign = Campaigns.objects.create(vendor=self.vendor, name='保溫水壺推廣', budget=1000, reward_type='cash',
                                                 start_date=now - timedelta(days=3), end_date=now + timedelta(days=10))
        application = Application.objects.create(koc=self.koc, campaign=self.campaign, status='approved')
        self.mission = KOCMissionNew.objects.create(application=application, koc=self.koc, stage='publishing')
        CouponNew.objects.create(kocmission=self.mission, promotion_code='KOC123', status='active', usage_count=4)
        # 舊的廠商-KOC 任務聊天紀錄
        room = ChatRoom.objects.create(kocmission=self.mission)
        Message.objects.create(room=room, sender_role='vendor', sender_id='V00001', content='請記得標註品牌')
        product = Product.objects.create(vendor_id='V00001', product_name='保溫水壺', price=590, stock=5, status='active')
        self.order = Order.objects.create(user=self.koc_user, total_amount=Decimal('720'), shipping_fee=Decimal('130'))
        OrderItem.objects.create(order=self.order, product=product, quantity=1, unit_price=590, subtotal=590)
        self.client = AuthClient(user=self.koc_user, vendor=self.vendor, admin=self.support)

    def _koc_send(self, **topic):
        return self.client.post('/api/user/support/sendMessage', {
            'user_id': self.koc_user.user_id, 'content': '這個任務的發佈期限是哪天？', **topic,
        }, content_type='application/json')

    def test_koc_topics_and_sending_with_mission_topic(self):
        res = self.client.get('/api/user/support/topics', {'user_id': self.koc_user.user_id})
        self.assertEqual([t['label'] for t in res.json()['missions']], ['任務｜保溫水壺推廣'])
        self.assertEqual(len(res.json()['orders']), 1)

        res = self._koc_send(topic_type='mission', topic_id=self.mission.kocmission_id)
        self.assertEqual(res.status_code, 201, res.content)
        self.assertEqual(res.json()['message']['topic']['label'], '任務｜保溫水壺推廣')

        res = self.client.get('/api/user/support/getMessages', {'user_id': self.koc_user.user_id})
        self.assertEqual(res.json()['messages'][0]['topic']['type'], 'mission')

    def test_cannot_tag_someone_elses_mission_or_order(self):
        other = AuthClient(user=self.other_user)
        res = other.post('/api/user/support/sendMessage', {
            'user_id': self.other_user.user_id, 'content': '?', 'topic_type': 'mission',
            'topic_id': self.mission.kocmission_id}, content_type='application/json')
        self.assertEqual(res.status_code, 400)
        res = other.post('/api/user/support/sendMessage', {
            'user_id': self.other_user.user_id, 'content': '?', 'topic_type': 'order',
            'topic_id': str(self.order.order_id)}, content_type='application/json')
        self.assertEqual(res.status_code, 400)

    def test_vendor_can_tag_own_campaign_but_not_other_vendors(self):
        res = self.client.get('/api/vendor/support/topics', {'vendor_id': 'V00001'})
        body = res.json()
        self.assertEqual([t['label'] for t in body['campaigns']], ['活動｜保溫水壺推廣'])
        self.assertEqual([t['label'] for t in body['missions']], ['任務｜保溫水壺推廣・小美'])

        res = self.client.post('/api/vendor/support/sendMessage', {
            'vendor_id': 'V00001', 'content': '活動可以延長嗎？', 'topic_type': 'campaign',
            'topic_id': str(self.campaign.campaign_id)}, content_type='application/json')
        self.assertEqual(res.status_code, 201, res.content)

        other = AuthClient(vendor=self.other_vendor)
        res = other.post('/api/vendor/support/sendMessage', {
            'vendor_id': 'V00002', 'content': '?', 'topic_type': 'campaign',
            'topic_id': str(self.campaign.campaign_id)}, content_type='application/json')
        self.assertEqual(res.status_code, 400)

    def test_admin_sees_latest_topic_and_mission_context_with_legacy_chat(self):
        self._koc_send(topic_type='mission', topic_id=self.mission.kocmission_id)
        room = SupportChatRoom.objects.get(participant_type='user', participant_id=self.koc_user.user_id)

        res = self.client.get('/api/platform/support/getRooms', {'Admin_id': self.support.admin_id,
                                                                 'participant_type': 'user'})
        self.assertEqual(res.json()['rooms'][0]['latest_topic']['label'], '任務｜保溫水壺推廣')

        res = self.client.get('/api/platform/support/topicContext', {
            'Admin_id': self.support.admin_id, 'room_id': room.room_id,
            'topic_type': 'mission', 'topic_id': self.mission.kocmission_id})
        self.assertEqual(res.status_code, 200, res.content)
        mission = res.json()['mission']
        self.assertEqual((mission['stage_label'], mission['vendor_name']), ('待發佈', '水壺廠'))
        self.assertEqual(mission['coupon']['usage_count'], 4)
        self.assertEqual([m['content'] for m in mission['legacy_chat']], ['請記得標註品牌'])

        res = self.client.get('/api/platform/support/topicContext', {
            'Admin_id': self.support.admin_id, 'room_id': room.room_id,
            'topic_type': 'order', 'topic_id': str(self.order.order_id)})
        self.assertEqual(res.json()['order']['items'][0]['product_name'], '保溫水壺')

    def test_admin_context_only_for_that_rooms_participant(self):
        room = SupportChatRoom.objects.create(participant_type='user', participant_id=self.other_user.user_id)
        res = self.client.get('/api/platform/support/topicContext', {
            'Admin_id': self.support.admin_id, 'room_id': room.room_id,
            'topic_type': 'mission', 'topic_id': self.mission.kocmission_id})
        self.assertEqual(res.status_code, 404)

    def test_vendor_approval_no_longer_creates_mission_chat_room(self):
        self.assertEqual(self.client.get('/api/vendor/chatroom/getlist', {'vendor_id': 'V00001'}).status_code, 410)


class SupportThreadsTest(SupportTopicsTest):
    """依訂單／任務分成對話分頁，結束後使用者端隱藏、不能再傳；客服仍看得到（唯讀）。"""

    def _room(self):
        return SupportChatRoom.objects.get(participant_type='user', participant_id=self.koc_user.user_id)

    def _admin_reply(self, **topic):
        return self.client.post('/api/platform/support/sendMessage', {
            'Admin_id': self.support.admin_id, 'admin_id': self.support.admin_id,
            'room_id': self._room().room_id, 'content': '我們確認一下', **topic,
        }, content_type='application/json')

    def test_messages_grouped_into_threads_and_admin_replies_into_thread(self):
        self._koc_send()
        self._koc_send(topic_type='mission', topic_id=self.mission.kocmission_id)
        res = self._admin_reply(topic_type='mission', topic_id=self.mission.kocmission_id)
        self.assertEqual(res.status_code, 201, res.content)
        self.assertEqual(res.json()['message']['thread'], f'mission:{self.mission.kocmission_id}')

        body = self.client.get('/api/user/support/getMessages', {
            'user_id': self.koc_user.user_id, 'thread': 'general'}).json()
        keys = [t['key'] for t in body['threads']]
        self.assertEqual(keys, ['general', f'mission:{self.mission.kocmission_id}'])
        # 只打開「一般問題」，任務分頁的客服回覆還是未讀
        self.assertEqual(body['threads'][1]['unread_count'], 1)
        self.assertEqual(self.client.get('/api/user/support/unreadCount', {
            'user_id': self.koc_user.user_id}).json()['unread_count'], 1)

    def test_closed_mission_thread_hidden_and_read_only(self):
        self._koc_send(topic_type='mission', topic_id=self.mission.kocmission_id)
        self._admin_reply(topic_type='mission', topic_id=self.mission.kocmission_id)
        self.mission.stage = 'completed'
        self.mission.save(update_fields=['stage'])

        body = self.client.get('/api/user/support/getMessages', {'user_id': self.koc_user.user_id}).json()
        self.assertEqual([t['key'] for t in body['threads']], ['general'])
        self.assertEqual(body['messages'], [])
        self.assertEqual(self.client.get('/api/user/support/unreadCount', {
            'user_id': self.koc_user.user_id}).json()['unread_count'], 0)
        self.assertEqual(self._koc_send(topic_type='mission', topic_id=self.mission.kocmission_id).status_code, 400)
        self.assertEqual(self._admin_reply(topic_type='mission', topic_id=self.mission.kocmission_id).status_code, 400)
        topics = self.client.get('/api/user/support/topics', {'user_id': self.koc_user.user_id}).json()
        self.assertEqual(topics['missions'], [])

        # 客服還是看得到，標成已結束
        body = self.client.get('/api/platform/support/getMessages', {
            'Admin_id': self.support.admin_id, 'room_id': self._room().room_id}).json()
        mission_thread = next(t for t in body['threads'] if t['key'].startswith('mission:'))
        self.assertTrue(mission_thread['closed'])
        self.assertEqual(len(body['messages']), 2)

    def test_order_thread_closes_after_return_window(self):
        self._koc_send(topic_type='order', topic_id=str(self.order.order_id))
        thread = f'order:{self.order.order_id}'
        keys = lambda: [t['key'] for t in self.client.get('/api/user/support/getMessages', {
            'user_id': self.koc_user.user_id}).json()['threads']]

        # 已完成但還在退貨期內：對話還開著
        self.order.order_status = 'completed'
        self.order.delivered_at = timezone.now() - timedelta(days=2)
        self.order.save(update_fields=['order_status', 'delivered_at'])
        self.assertIn(thread, keys())

        self.order.delivered_at = timezone.now() - timedelta(days=30)
        self.order.save(update_fields=['delivered_at'])
        self.assertNotIn(thread, keys())
