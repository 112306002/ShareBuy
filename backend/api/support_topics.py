"""
客服聊天的「問題主題」：每則訊息可以標記在問哪個任務／活動／訂單（SupportMessage.topic_type）。

- KOC：任務（不再有廠商-KOC 任務聊天室，任務有疑問改找客服）、訂單（KOC 也會買東西）
- 消費者：訂單
- 廠商：任務、活動、訂單

每個人還是只有一間客服聊天室，但畫面上依主題分成不同對話分頁（thread）：
「一般問題」一個分頁，每張訂單、每個任務（廠商還有活動）各自一個分頁，客服回覆也會標在那個分頁。
訂單／任務／活動結束後（is_topic_closed），那個分頁在消費者、KOC、廠商端就隱藏、不能再傳訊息；
資料不刪，客服端仍可以查看（唯讀）。客服點分頁可以看那個任務／活動／訂單的資料（topic_context）。
任何主題都會確認屬於聊天室的那個人，避免標記或查看別人的任務／訂單。
"""
from django.db.models import Count, Q, Sum

from api.models import (
    CampaignProduct, Campaigns, ChatRoom, CouponNew, Earnings, KOCMissionNew, Order, OrderItem, ReturnRequest,
    ShipmentInfo, Submissions, User, Vendor,
)

TOPIC_TYPES_BY_PARTICIPANT = {
    'user': ('mission', 'order'),
    'vendor': ('mission', 'campaign', 'order'),
}
TOPIC_LIST_LIMIT = 30
# 任務結案原因（KOCMissionNew.end_reason）的中文
MISSION_END_REASON_LABELS = {'cancelled': 'KOC 取消', 'expired': '逾期未完成', 'admin_closed': '平台終止', 'koc_returned': 'KOC 退貨終止'}


def campaign_status_label(campaign):
    """活動狀態的中文：資料庫只存 active／inactive，排程中、推廣中、已結案依日期判斷（跟活動管理頁一致）。"""
    from datetime import timedelta

    from django.utils import timezone

    if campaign.status == 'pending_discount':
        return '待平台設定折扣'
    if campaign.status != 'active':
        return '已停用'
    now = timezone.now()
    if campaign.start_date and now < campaign.start_date:
        return '排程中'
    if not campaign.end_date or now <= campaign.end_date:
        return '招募中'
    if now <= campaign.end_date + timedelta(days=campaign.promo_days or 0):
        return '推廣中'
    return '已結案'


class SupportTopicError(ValueError):
    """訊息可以直接顯示給使用者。"""


# ── 找出主題並確認屬於這個人 ──

def _user_missions(user_id):
    return KOCMissionNew.objects.filter(
        Q(koc__user_id=user_id) | Q(koc__isnull=True, application__koc__user_id=user_id)
    )


def _vendor_missions(vendor_id):
    return KOCMissionNew.objects.filter(application__campaign__vendor_id=vendor_id)


def _vendor_orders(vendor_id):
    return Order.objects.filter(items__product__vendor_id=vendor_id).distinct()


def get_topic_object(participant_type, participant_id, topic_type, topic_id):
    """回傳這個人可以用的任務／活動／訂單；找不到或不是他的回傳 None。"""
    if not topic_type or not topic_id or topic_type not in TOPIC_TYPES_BY_PARTICIPANT.get(participant_type, ()):
        return None
    try:
        if topic_type == 'mission':
            missions = _user_missions(participant_id) if participant_type == 'user' else _vendor_missions(participant_id)
            return missions.select_related('application__campaign__vendor', 'koc__user', 'application__koc__user').get(
                kocmission_id=int(topic_id))
        if topic_type == 'campaign':
            return Campaigns.objects.select_related('vendor').get(campaign_id=topic_id, vendor_id=participant_id)
        if topic_type == 'order':
            orders = (
                Order.objects.filter(user_id=participant_id) if participant_type == 'user'
                else _vendor_orders(participant_id)
            )
            return orders.get(order_id=topic_id)
    except (KOCMissionNew.DoesNotExist, Campaigns.DoesNotExist, Order.DoesNotExist, ValueError, TypeError):
        return None
    except Exception:  # UUID 格式錯誤等
        return None
    return None


def resolve_message_topic(participant_type, participant_id, data):
    """
    從送出訊息的請求讀主題（topic_type + topic_id），回傳要寫進 SupportMessage 的欄位。
    沒帶主題回傳 {}；帶了但找不到或不是他的就丟 SupportTopicError。
    """
    topic_type = (data.get('topic_type') or '').strip()
    topic_id = data.get('topic_id')
    if not topic_type and not topic_id:
        return {}
    obj = get_topic_object(participant_type, participant_id, topic_type, topic_id)
    if obj is None:
        raise SupportTopicError('找不到這個問題主題，請重新選擇')
    if is_topic_closed(topic_type, obj):
        raise SupportTopicError(f'這個{TOPIC_TYPE_LABELS[topic_type]}已經結束，對話已關閉；如有其他問題請在「一般問題」詢問')
    field = {'mission': 'kocmission', 'campaign': 'campaign', 'order': 'order'}[topic_type]
    return {'topic_type': topic_type, field: obj}


# ── 對話分頁（thread）與結束判斷 ──

GENERAL_THREAD = 'general'
TOPIC_TYPE_LABELS = {'mission': '任務', 'campaign': '活動', 'order': '訂單'}
TOPIC_FIELDS = {'mission': 'kocmission', 'campaign': 'campaign', 'order': 'order'}


def thread_key(topic_type, topic_id):
    return f'{topic_type}:{topic_id}' if topic_type and topic_id else GENERAL_THREAD


def message_thread_key(message):
    field = TOPIC_FIELDS.get(message.topic_type)
    return thread_key(message.topic_type, getattr(message, f'{field}_id', None) if field else None)


def is_topic_closed(topic_type, obj):
    """
    訂單／任務／活動結束了沒，結束後那個對話分頁就關閉（使用者端隱藏、不能再傳訊息）。
    - 訂單：取消且沒有待退款；或已完成、過了退貨期、沒有處理中的退貨
    - 任務：已結案（含 KOC 取消、逾期、平台終止）
    - 活動：已結案或已停用
    """
    if obj is None:
        return True
    if topic_type == 'mission':
        return obj.stage == 'completed'
    if topic_type == 'campaign':
        return campaign_status_label(obj) in ('已結案', '已停用')
    if topic_type == 'order':
        from api.views.constants import has_unresolved_return_request, is_return_window_open

        if obj.order_status == 'cancelled':
            return obj.payment_status != 'refund_pending'
        if obj.order_status == 'completed':
            return not is_return_window_open(obj) and not has_unresolved_return_request(obj)
        return False
    return False


def message_topic_object(message):
    field = TOPIC_FIELDS.get(message.topic_type)
    return getattr(message, field) if field else None


def build_threads(messages, participant_type, unread_role):
    """
    把聊天室的訊息依主題分成對話分頁。messages 要依時間排序、帶好主題物件（select_related）。
    unread_role：哪一方發的未讀訊息要算進未讀數（使用者端看 admin，客服端看 vendor／user）。
    回傳 (threads, closed_keys)；threads 是 [{key, topic, closed, unread_count, last_message, last_message_at}]，
    「一般問題」永遠在第一個，其他依最後訊息時間新到舊。
    """
    by_key = {}
    for message in messages:
        key = message_thread_key(message)
        thread = by_key.get(key)
        if thread is None:
            obj = message_topic_object(message) if key != GENERAL_THREAD else None
            thread = by_key[key] = {
                'key': key,
                'topic': serialize_message_topic(message, participant_type) if obj else None,
                'closed': is_topic_closed(message.topic_type, obj) if obj else False,
                'unread_count': 0,
                'last_message': '',
                'last_message_at': None,
            }
        thread['last_message'] = message.content
        thread['last_message_at'] = message.created_at
        if message.sender_role == unread_role and not message.is_read:
            thread['unread_count'] += 1
    general = by_key.pop(GENERAL_THREAD, None) or {
        'key': GENERAL_THREAD, 'topic': None, 'closed': False, 'unread_count': 0,
        'last_message': '', 'last_message_at': None,
    }
    others = sorted(by_key.values(), key=lambda t: t['last_message_at'], reverse=True)
    threads = [general, *others]
    return threads, {t['key'] for t in threads if t['closed']}


# ── 顯示名稱 ──

def _person_name(user):
    return (user.display_name or user.name) if user else ''


def _mission_koc_user(mission):
    if mission.koc_id and mission.koc:
        return mission.koc.user
    koc = mission.application.koc if mission.application_id else None
    return koc.user if koc else None


def mission_label(mission, with_koc=False):
    campaign = mission.application.campaign if mission.application_id else None
    label = f'任務｜{campaign.name if campaign else f"#{mission.kocmission_id}"}'
    if with_koc:
        name = _person_name(_mission_koc_user(mission))
        if name:
            label += f'・{name}'
    return label


def campaign_label(campaign):
    return f'活動｜{campaign.name}'


def order_label(order):
    first = order.items.select_related('product').first()
    product = first.product.product_name if first and first.product else ''
    more = order.items.count() - 1 if first else 0
    suffix = f'・{product}' + (f' 等 {more + 1} 件' if more > 0 else '') if product else ''
    return f'訂單｜{str(order.order_id)[:8]}{suffix}'


def serialize_message_topic(message, participant_type='user'):
    """訊息上的主題：{'type', 'id', 'label'}；沒有主題回傳 None。"""
    if message.topic_type == 'mission' and message.kocmission_id:
        return {'type': 'mission', 'id': str(message.kocmission_id),
                'label': mission_label(message.kocmission, with_koc=participant_type == 'vendor')}
    if message.topic_type == 'campaign' and message.campaign_id:
        return {'type': 'campaign', 'id': str(message.campaign_id), 'label': campaign_label(message.campaign)}
    if message.topic_type == 'order' and message.order_id:
        return {'type': 'order', 'id': str(message.order_id), 'label': order_label(message.order)}
    return None


# ── 可以選的主題清單（送訊息時的下拉選單） ──

def _open_orders(orders):
    """還沒結束的訂單（最近 TOPIC_LIST_LIMIT 筆）；已取消且不用退款的先在查詢排除，其他逐筆判斷。"""
    candidates = (
        orders.exclude(Q(order_status='cancelled') & ~Q(payment_status='refund_pending'))
        .order_by('-created_at')[:TOPIC_LIST_LIMIT * 2]
    )
    return [o for o in candidates if not is_topic_closed('order', o)][:TOPIC_LIST_LIMIT]


def list_user_topics(user_id):
    from api.views.platform import MISSION_STAGE_LABELS

    missions = [
        {'type': 'mission', 'id': str(m.kocmission_id), 'label': mission_label(m),
         'sub': MISSION_STAGE_LABELS.get(m.stage, m.stage)}
        for m in _user_missions(user_id).exclude(stage='completed')
        .select_related('application__campaign').order_by('-kocmission_id')[:TOPIC_LIST_LIMIT]
    ]
    orders = [
        {'type': 'order', 'id': str(o.order_id), 'label': order_label(o),
         'sub': o.created_at.strftime('%Y/%m/%d') if o.created_at else ''}
        for o in _open_orders(Order.objects.filter(user_id=user_id))
    ]
    return {'missions': missions, 'orders': orders}


def list_vendor_topics(vendor_id):
    from api.views.platform import MISSION_STAGE_LABELS

    campaigns = [
        {'type': 'campaign', 'id': str(c.campaign_id), 'label': campaign_label(c),
         'sub': c.start_date.strftime('%Y/%m/%d') if c.start_date else ''}
        for c in Campaigns.objects.filter(vendor_id=vendor_id).order_by('-start_date')[:TOPIC_LIST_LIMIT * 2]
        if not is_topic_closed('campaign', c)
    ][:TOPIC_LIST_LIMIT]
    missions = [
        {'type': 'mission', 'id': str(m.kocmission_id), 'label': mission_label(m, with_koc=True),
         'sub': MISSION_STAGE_LABELS.get(m.stage, m.stage)}
        for m in _vendor_missions(vendor_id).exclude(stage='completed')
        .select_related('application__campaign', 'koc__user', 'application__koc__user')
        .order_by('-kocmission_id')[:TOPIC_LIST_LIMIT]
    ]
    orders = [
        {'type': 'order', 'id': str(o.order_id), 'label': order_label(o),
         'sub': o.created_at.strftime('%Y/%m/%d') if o.created_at else ''}
        for o in _open_orders(_vendor_orders(vendor_id))
    ]
    return {'campaigns': campaigns, 'missions': missions, 'orders': orders}


# ── 客服端的資料面板 ──

def _mission_context(mission):
    from api.views.platform import MISSION_STAGE_LABELS

    campaign = mission.application.campaign if mission.application_id else None
    koc_user = _mission_koc_user(mission)
    koc = getattr(koc_user, 'koc_profile', None) if koc_user else None
    submission = Submissions.objects.filter(kocmission=mission).order_by('-submitted_time').first()
    coupon = CouponNew.objects.filter(kocmission=mission).first()
    earnings_total = (
        Earnings.objects.filter(kocmission=mission).exclude(status='cancelled').aggregate(total=Sum('amount'))['total'] or 0
    )
    # 舊的廠商-KOC 任務聊天紀錄：雙方都看不到了，只留給客服查（例如有爭議時看過去怎麼溝通）
    chat_room = ChatRoom.objects.filter(kocmission=mission).first()
    legacy_chat = [
        {'sender_role': m.sender_role, 'content': m.content, 'created_at': m.created_at}
        for m in (chat_room.messages.order_by('created_at') if chat_room else [])
    ]
    return {
        'kocmission_id': mission.kocmission_id,
        'campaign_name': campaign.name if campaign else '',
        'vendor_name': campaign.vendor.company_name if campaign and campaign.vendor else '',
        'campaign_start': campaign.start_date if campaign else None,
        'campaign_end': campaign.end_date if campaign else None,
        'koc_name': _person_name(koc_user),
        'stage': mission.stage,
        'stage_label': MISSION_STAGE_LABELS.get(mission.stage, mission.stage),
        'end_reason': mission.end_reason,
        'end_reason_label': MISSION_END_REASON_LABELS.get(mission.end_reason, '') if mission.end_reason else '',
        'submission_deadline_at': mission.submission_deadline_at,
        'missed_publishing_deadline': mission.missed_publishing_deadline,
        'latest_submission': {
            'content_url': submission.content_url,
            'status': submission.status,
            'submitted_time': submission.submitted_time,
        } if submission else None,
        'coupon': {
            'promotion_code': coupon.promotion_code,
            'status': coupon.status,
            'usage_count': coupon.usage_count,
            'click_count': coupon.click_count,
        } if coupon else None,
        'earnings_total': earnings_total,
        'koc_violation_count': koc.total_violation_count if koc else None,
        'koc_is_suspended': koc.is_suspended if koc else None,
        'legacy_chat': legacy_chat,
    }


def _campaign_context(campaign):
    stage_counts = dict(
        KOCMissionNew.objects.filter(application__campaign=campaign).values_list('stage').annotate(n=Count('pk'))
    )
    return {
        'campaign_id': str(campaign.campaign_id),
        'name': campaign.name,
        'status': campaign.status,
        'status_label': campaign_status_label(campaign),
        'start_date': campaign.start_date,
        'end_date': campaign.end_date,
        'promo_days': campaign.promo_days,
        'recruit_limit': campaign.recruit_limit,
        'products': [
            cp.product.product_name
            for cp in CampaignProduct.objects.filter(campaign=campaign).select_related('product') if cp.product
        ],
        'mission_stage_counts': stage_counts,
        'pending_applications': campaign.applications.filter(status='pending').count(),
    }


def _order_context(order):
    from api.views.platform import ORDER_PAYMENT_LABELS, ORDER_SHIPPING_LABELS, ORDER_STATUS_LABELS, RETURN_STATUS_LABELS

    shipment = ShipmentInfo.objects.filter(order=order).first()
    return {
        'order_id': str(order.order_id),
        'created_at': order.created_at,
        'buyer_name': _person_name(order.user),
        'order_status': ORDER_STATUS_LABELS.get(order.order_status, order.order_status),
        'payment_status': ORDER_PAYMENT_LABELS.get(order.payment_status, order.payment_status),
        'shipping_status': ORDER_SHIPPING_LABELS.get(order.shipping_status, order.shipping_status),
        'total_amount': float(order.total_amount or 0),
        'shipping_fee': float(order.shipping_fee or 0),
        'items': [
            {'product_name': item.product.product_name if item.product else '', 'option_name': item.option_name,
             'quantity': item.quantity, 'subtotal': float(item.subtotal or 0)}
            for item in OrderItem.objects.filter(order=order).select_related('product')
        ],
        'tracking_number': shipment.tracking_number if shipment else None,
        'returns': [
            {'status': RETURN_STATUS_LABELS.get(r.status, r.status), 'requested_amount': float(r.requested_amount or 0),
             'requested_at': r.requested_at}
            for r in ReturnRequest.objects.filter(order=order).order_by('-requested_at')
        ],
    }


def topic_context(participant_type, participant_id, topic_type, topic_id):
    """客服點開主題時的詳細資料；主題不屬於聊天室的那個人回傳 None。"""
    obj = get_topic_object(participant_type, participant_id, topic_type, topic_id)
    if obj is None:
        return None
    if topic_type == 'mission':
        return {'type': 'mission', 'label': mission_label(obj, with_koc=True), 'mission': _mission_context(obj)}
    if topic_type == 'campaign':
        return {'type': 'campaign', 'label': campaign_label(obj), 'campaign': _campaign_context(obj)}
    return {'type': 'order', 'label': order_label(obj), 'order': _order_context(obj)}


def participant_exists(participant_type, participant_id):
    if participant_type == 'vendor':
        return Vendor.objects.filter(vendor_id=participant_id).exists()
    return User.objects.filter(user_id=participant_id).exists()
