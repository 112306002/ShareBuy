"""
消費者與廠商的聊天：每位消費者跟每家廠商只有一個對話（InquiryRoom，user + vendor 唯一）。
不用先下單，從廠商頁或商品頁就能發起；從訂單頁傳的訊息（見 order_chat.py）也存在同一個對話裡，
用訊息上的 order 標記是在講哪張訂單。

消費者端
GET  /consumer/inquiry/getMessages?user_id=&vendor_id=&thread=   開啟（沒有就建立）對話，回傳分頁與訊息，
                                                                 打開的分頁裡廠商訊息標為已讀
POST /consumer/inquiry/sendMessage {user_id, vendor_id, content, product_id?, order_id?}
GET  /consumer/inquiry/list?user_id=                     消費者所有詢問對話

廠商端
GET  /vendor/inquiry/list?vendor_id=                      廠商所有詢問對話（統一聊天室「商品詢問」分頁）
GET  /vendor/inquiry/getMessages?vendor_id=&room_id=&thread=  讀分頁與訊息，打開的分頁裡消費者訊息標為已讀
POST /vendor/inquiry/sendMessage {vendor_id, room_id, content, order_id?}

畫面上依訂單分成對話分頁（thread）：「一般問題」（商品詢問、一般訊息）一個分頁，每張訂單各自一個分頁。
訂單結束後（取消、或完成且過了退貨期，判斷跟客服聊天共用 support_topics.is_topic_closed），
那張訂單的分頁兩邊都不再顯示、也不能再傳訊息；資料不刪。

傳訊息當下不發站內通知；對方超過 24 小時沒讀才會補一則通知（見 api/notifications.py 的
sync_stale_chat_notifications）。聊天圖示上的未讀數字則是即時的。
"""

from django.db.models import Count, Max, Q
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from api.models import InquiryMessage, InquiryRoom, Order, Product, User, Vendor
from api.support_topics import GENERAL_THREAD, is_topic_closed, order_label

MAX_MESSAGE_LENGTH = 2000
ORDER_CLOSED_ERROR = "這張訂單已經結束，對話已關閉；如有其他問題請在「一般問題」詢問"


def message_thread(message):
    return f"order:{message.order_id}" if message.order_id else GENERAL_THREAD


def closed_order_ids(order_ids):
    """已經結束的訂單（對話分頁關閉）。"""
    order_ids = {order_id for order_id in order_ids if order_id}
    if not order_ids:
        return set()
    return {o.order_id for o in Order.objects.filter(order_id__in=order_ids) if is_topic_closed("order", o)}


def open_messages(messages):
    """去掉已結束訂單的訊息，回傳 (還開著的訊息, 已結束的訂單 id)。"""
    closed = closed_order_ids(m.order_id for m in messages)
    return [m for m in messages if m.order_id not in closed], closed


def build_threads(messages, unread_role):
    """
    把（還開著的）訊息依訂單分成對話分頁，「一般問題」永遠在第一個，其他依最後訊息時間新到舊。
    unread_role：對方的 sender_role，算未讀數用。
    """
    by_key = {}
    for message in messages:
        key = message_thread(message)
        thread = by_key.get(key)
        if thread is None:
            thread = by_key[key] = {
                "key": key,
                "topic": (
                    {"type": "order", "id": str(message.order_id), "label": order_label(message.order)}
                    if message.order_id else None
                ),
                "closed": False,
                "unread_count": 0,
                "last_message": "",
                "last_message_at": None,
            }
        thread["last_message"] = message.content
        thread["last_message_at"] = message.created_at
        if message.sender_role == unread_role and not message.is_read:
            thread["unread_count"] += 1
    general = by_key.pop(GENERAL_THREAD, None) or {
        "key": GENERAL_THREAD, "topic": None, "closed": False, "unread_count": 0,
        "last_message": "", "last_message_at": None,
    }
    return [general, *sorted(by_key.values(), key=lambda t: t["last_message_at"], reverse=True)]


def room_messages_payload(room, reader_unread_role, thread=None, only_thread=None):
    """
    讀一個對話的訊息（已結束訂單的不給），並把對方傳的未讀訊息標成已讀：
    thread 有給就只標那個分頁（畫面上打開的分頁），空字串不標（還沒決定打開哪個分頁），沒給就全部標（舊版畫面）。
    only_thread：只回傳某個分頁的訊息（訂單頁的聊天只看那張訂單）。
    """
    messages = list(room.messages.select_related("product", "order").order_by("created_at", "message_id"))
    messages, _closed = open_messages(messages)
    target = only_thread or thread
    read_ids = [] if target == "" else [
        m.message_id for m in messages
        if m.sender_role == reader_unread_role and not m.is_read
        and (target is None or message_thread(m) == target)
    ]
    if read_ids:
        InquiryMessage.objects.filter(message_id__in=read_ids).update(is_read=True)
        for m in messages:
            if m.message_id in read_ids:
                m.is_read = True
    if only_thread:
        messages = [m for m in messages if message_thread(m) == only_thread]
    return {
        "threads": build_threads(messages, reader_unread_role),
        "messages": [_serialize_message(m) for m in messages],
    }


def find_open_order(order_id, user_id, vendor_id):
    """這位買家跟這家廠商之間、還沒結束的訂單；回傳 (order, 錯誤訊息)。"""
    from api.models import OrderItem

    try:
        order = Order.objects.get(order_id=order_id, user_id=user_id)
    except Exception:
        return None, "找不到這張訂單"
    if not OrderItem.objects.filter(order=order, product__vendor_id=vendor_id).exists():
        return None, "找不到這張訂單"
    if is_topic_closed("order", order):
        return None, ORDER_CLOSED_ERROR
    return order, None


def _serialize_message(message):
    product = message.product
    return {
        "message_id": message.message_id,
        "room_id": message.room_id,
        "sender_role": message.sender_role,
        "sender_id": message.sender_id,
        "content": message.content,
        "is_read": message.is_read,
        "created_at": message.created_at,
        # 從商品頁發起的詢問會附上商品，前端在訊息上方顯示商品卡
        "product": {
            "product_id": product.product_id,
            "product_name": product.product_name,
            "image_url": product.image_url,
            "price": product.discounted_price or product.price,
        } if product else None,
        # 從訂單頁傳的訊息會標上訂單，前端在訊息上方顯示訂單標籤
        "order": {"order_id": str(message.order_id)} if message.order_id else None,
        # 屬於哪個對話分頁：general 或 "order:<訂單編號>"
        "thread": message_thread(message),
    }


def _user_display_name(user):
    return (getattr(user, "display_name", "") or user.name) if user else ""


def _bad_request(message):
    return Response({"success": False, "err": message}, status=status.HTTP_400_BAD_REQUEST)


def _not_found(message):
    return Response({"success": False, "err": message}, status=status.HTTP_404_NOT_FOUND)


def _clean_content(raw):
    content = (raw or "").strip()
    if not content:
        return None, "請輸入訊息內容"
    if len(content) > MAX_MESSAGE_LENGTH:
        return None, f"訊息請在 {MAX_MESSAGE_LENGTH} 字以內"
    return content, None


def _room_summaries(rooms, unread_role):
    """
    對話列表共用：最後一則訊息、時間、對方未讀數。只回傳有訊息的對話；
    已結束訂單的訊息不算，只剩已結束訂單訊息的對話也不顯示。
    """
    rooms = list(
        rooms
        .prefetch_related("messages")
        .annotate(message_count=Count("messages", distinct=True), last_message_at=Max("messages__created_at"))
        .filter(message_count__gt=0)
        .order_by("-last_message_at")
    )
    closed = closed_order_ids(m.order_id for room in rooms for m in room.messages.all())
    result = []
    for room in rooms:
        visible = [m for m in room.messages.all() if m.order_id not in closed]
        if not visible:
            continue
        last = max(visible, key=lambda m: (m.created_at, m.pk))
        result.append({
            "room_id": room.room_id,
            "user_id": room.user_id,
            "user_name": _user_display_name(room.user),
            "vendor_id": room.vendor_id,
            "vendor_name": room.vendor.company_name,
            "last_message": last.content,
            "last_sender_role": last.sender_role,
            "last_message_at": last.created_at,
            "unread_count": sum(1 for m in visible if m.sender_role == unread_role and not m.is_read),
        })
    return result


# ==============================================================================
# 消費者端
# ==============================================================================

@api_view(["GET"])
@permission_classes([AllowAny])
def consumer_inquiry_get_messages(request):
    user = User.objects.filter(pk=request.GET.get("user_id")).first()
    if not user:
        return _bad_request("請先登入")
    vendor = Vendor.objects.filter(vendor_id=request.GET.get("vendor_id"), status="approved").first()
    if not vendor:
        return _not_found("找不到這個廠商")

    room, _ = InquiryRoom.objects.get_or_create(user=user, vendor=vendor)

    return Response({
        "success": True,
        "err": "",
        "room_id": room.room_id,
        "vendor": {"vendor_id": vendor.vendor_id, "vendor_name": vendor.company_name},
        **room_messages_payload(room, "vendor", thread=request.GET.get("thread")),
    }, status=status.HTTP_200_OK)


@api_view(["POST"])
@permission_classes([AllowAny])
def consumer_inquiry_send_message(request):
    user = User.objects.filter(pk=request.data.get("user_id")).first()
    if not user:
        return _bad_request("請先登入")
    vendor = Vendor.objects.filter(vendor_id=request.data.get("vendor_id"), status="approved").first()
    if not vendor:
        return _not_found("找不到這個廠商")
    content, error = _clean_content(request.data.get("content"))
    if error:
        return _bad_request(error)

    # 只接受這家廠商自己的商品，避免附上別家的商品
    product = None
    if request.data.get("product_id"):
        product = Product.objects.filter(
            product_id=request.data.get("product_id"), vendor_id=vendor.vendor_id
        ).first()

    # 在訂單分頁傳的訊息標上那張訂單（訂單結束了就不能再傳）
    order = None
    if request.data.get("order_id"):
        order, error = find_open_order(request.data.get("order_id"), user.pk, vendor.vendor_id)
        if error:
            return _bad_request(error)

    room, _ = InquiryRoom.objects.get_or_create(user=user, vendor=vendor)
    message = InquiryMessage.objects.create(
        room=room, sender_role="user", sender_id=str(user.pk), content=content, product=product, order=order,
    )
    return Response({
        "success": True,
        "err": "",
        "message": _serialize_message(message),
    }, status=status.HTTP_201_CREATED)


@api_view(["GET"])
@permission_classes([AllowAny])
def consumer_inquiry_list(request):
    user = User.objects.filter(pk=request.GET.get("user_id")).first()
    if not user:
        return _bad_request("請先登入")
    rooms = InquiryRoom.objects.filter(user=user).select_related("user", "vendor")
    return Response({
        "success": True,
        "err": "",
        "rooms": _room_summaries(rooms, unread_role="vendor"),
    }, status=status.HTTP_200_OK)


# ==============================================================================
# 廠商端
# ==============================================================================

def _vendor_room(vendor_id, room_id):
    return (
        InquiryRoom.objects
        .select_related("user", "vendor")
        .filter(room_id=room_id, vendor_id=vendor_id)
        .first()
    )


@api_view(["GET"])
@permission_classes([AllowAny])
def vendor_inquiry_list(request):
    vendor_id = request.GET.get("vendor_id")
    if not vendor_id:
        return _bad_request("缺少廠商資訊，請重新登入")
    rooms = InquiryRoom.objects.filter(vendor_id=vendor_id).select_related("user", "vendor")
    return Response({
        "success": True,
        "err": "",
        "rooms": _room_summaries(rooms, unread_role="user"),
    }, status=status.HTTP_200_OK)


@api_view(["GET"])
@permission_classes([AllowAny])
def vendor_inquiry_get_messages(request):
    room = _vendor_room(request.GET.get("vendor_id"), request.GET.get("room_id"))
    if not room:
        return _not_found("找不到這個詢問對話")
    return Response({
        "success": True,
        "err": "",
        "room_id": room.room_id,
        "user_name": _user_display_name(room.user),
        **room_messages_payload(room, "user", thread=request.GET.get("thread")),
    }, status=status.HTTP_200_OK)


@api_view(["POST"])
@permission_classes([AllowAny])
def vendor_inquiry_send_message(request):
    room = _vendor_room(request.data.get("vendor_id"), request.data.get("room_id"))
    if not room:
        return _not_found("找不到這個詢問對話")
    content, error = _clean_content(request.data.get("content"))
    if error:
        return _bad_request(error)

    order = None
    if request.data.get("order_id"):
        order, error = find_open_order(request.data.get("order_id"), room.user_id, room.vendor_id)
        if error:
            return _bad_request(error)

    message = InquiryMessage.objects.create(
        room=room, sender_role="vendor", sender_id=str(room.vendor_id), content=content, order=order,
    )
    return Response({
        "success": True,
        "err": "",
        "message": _serialize_message(message),
    }, status=status.HTTP_201_CREATED)
