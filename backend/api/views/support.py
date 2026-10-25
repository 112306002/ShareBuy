from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework import status

from api.models import SupportChatRoom, SupportMessage, Vendor, User
from api.support_topics import (
    TOPIC_FIELDS, SupportTopicError, build_threads, get_topic_object, is_topic_closed, list_user_topics,
    list_vendor_topics, message_thread_key, resolve_message_topic, serialize_message_topic, topic_context,
)
from api.views.platform import SUPPORT_ADMIN_ROLES, admin_role_required

# 訊息上的主題（任務／活動／訂單）要一起查出來，顯示名稱才不會每則訊息各查一次
TOPIC_RELATED = ("kocmission__application__campaign", "kocmission__koc__user", "kocmission__application__koc__user",
                 "campaign", "order")


def _serialize_message(message, participant_type="user"):
    return {
        "message_id": message.message_id,
        "room_id": message.room_id,
        "sender_role": message.sender_role,
        "sender_id": message.sender_id,
        "content": message.content,
        "is_read": message.is_read,
        "created_at": message.created_at,
        # 問題主題（見 api/support_topics.py）：{type, id, label} 或 null
        "topic": serialize_message_topic(message, participant_type),
        # 屬於哪個對話分頁：general 或 "order:<id>"、"mission:<id>"、"campaign:<id>"
        "thread": message_thread_key(message),
    }


def _room_message_objects(room):
    return list(room.messages.select_related(*TOPIC_RELATED).all())


def _mark_read(messages, sender_role, thread=None, skip_threads=()):
    """
    把某一方發的未讀訊息標為已讀，回傳標了幾則。
    thread：None 全部標；空字串不標（畫面還沒決定打開哪個分頁）；其他只標那個分頁。
    """
    if thread == "":
        return 0
    ids = []
    for m in messages:
        key = message_thread_key(m)
        if m.sender_role != sender_role or m.is_read or key in skip_threads:
            continue
        if thread and key != thread:
            continue
        ids.append(m.message_id)
        m.is_read = True
    if ids:
        SupportMessage.objects.filter(message_id__in=ids).update(is_read=True)
    return len(ids)


def _participant_messages_response(room, thread=None):
    """
    消費者／KOC／廠商看自己的客服對話：已結束的訂單／任務／活動分頁不顯示。
    thread 有給（目前打開的分頁）就只把那個分頁的客服訊息標已讀；空字串不標；沒給就全部標已讀（舊版畫面）。
    """
    messages = _room_message_objects(room)
    _threads, closed = build_threads(messages, room.participant_type, "admin")
    _mark_read(messages, "admin", thread=thread, skip_threads=closed)
    threads, closed = build_threads(messages, room.participant_type, "admin")
    return Response({
        "success": True,
        "err": "",
        "room_id": room.room_id,
        "threads": [t for t in threads if not t["closed"]],
        "messages": [
            _serialize_message(m, room.participant_type)
            for m in messages if message_thread_key(m) not in closed
        ],
    }, status=status.HTTP_200_OK)


def _participant_unread_count(room):
    """header 圖示的未讀數：已結束的分頁看不到，不算。"""
    if not room:
        return 0
    unread = list(
        room.messages.filter(sender_role="admin", is_read=False).select_related(*TOPIC_RELATED)
    )
    _threads, closed = build_threads(unread, room.participant_type, "admin")
    return sum(1 for m in unread if message_thread_key(m) not in closed)


def _create_participant_message(room, sender_role, sender_id, content, data):
    """廠商／消費者送訊息：可以帶 topic_type + topic_id 標記在問哪個任務／活動／訂單。"""
    try:
        topic_fields = resolve_message_topic(room.participant_type, room.participant_id, data)
    except SupportTopicError as error:
        return None, Response({"success": False, "err": str(error)}, status=status.HTTP_400_BAD_REQUEST)
    message = SupportMessage.objects.create(
        room=room, sender_role=sender_role, sender_id=sender_id, content=content, **topic_fields,
    )
    return message, None


def _participant_display_name(participant_type, participant_id):
    if participant_type == "vendor":
        vendor = Vendor.objects.filter(vendor_id=participant_id).first()
        return vendor.company_name if vendor else ""

    user = User.objects.filter(user_id=participant_id).first()
    if not user:
        return ""
    return user.display_name or user.name


def _participant_kind(participant_type, participant_id):
    """聊天室對象的身分：廠商、KOC 或消費者（KOC 跟消費者都是 User，用是否通過 KOC 審核區分）。"""
    if participant_type == "vendor":
        return "vendor"
    from api.models import KOC
    is_koc = KOC.objects.filter(user_id=participant_id, approval_status="approved").exists()
    return "koc" if is_koc else "consumer"


# ==============================================================================
# 廠商端
# ==============================================================================

@api_view(["POST"])
@permission_classes([AllowAny])
def vendor_support_get_or_create_room(request):
    """
    取得（或第一次諮詢時建立）廠商的客服聊天室，一個廠商只會有一間。
    URL: /vendor/support/getOrCreateRoom
    """
    vendor_id = request.data.get("vendor_id")

    if not vendor_id:
        return Response({
            "success": False,
            "err": "vendor_id is required"
        }, status=status.HTTP_400_BAD_REQUEST)

    room, created = SupportChatRoom.objects.get_or_create(
        participant_type="vendor",
        participant_id=str(vendor_id),
    )

    return Response({
        "success": True,
        "err": "",
        "created": created,
        "room_id": room.room_id,
        "created_at": room.created_at,
    }, status=status.HTTP_201_CREATED if created else status.HTTP_200_OK)


@api_view(["GET"])
@permission_classes([AllowAny])
def vendor_support_get_messages(request):
    """
    取得廠商客服聊天室的對話分頁與訊息（已結束的訂單／任務／活動不顯示），
    同時把目前打開分頁（?thread=）的客服訊息標記為已讀。
    URL: /vendor/support/getMessages?vendor_id=&thread=
    """
    vendor_id = request.GET.get("vendor_id")

    if not vendor_id:
        return Response({
            "success": False,
            "err": "vendor_id is required"
        }, status=status.HTTP_400_BAD_REQUEST)

    room, _ = SupportChatRoom.objects.get_or_create(
        participant_type="vendor",
        participant_id=str(vendor_id),
    )

    return _participant_messages_response(room, thread=request.GET.get("thread"))


@api_view(["POST"])
@permission_classes([AllowAny])
def vendor_support_send_message(request):
    """
    廠商在客服聊天室發送訊息。
    URL: /vendor/support/sendMessage
    """
    vendor_id = request.data.get("vendor_id")
    content = request.data.get("content", "").strip()

    if not vendor_id:
        return Response({
            "success": False,
            "err": "vendor_id is required"
        }, status=status.HTTP_400_BAD_REQUEST)

    if not content:
        return Response({
            "success": False,
            "err": "content is required"
        }, status=status.HTTP_400_BAD_REQUEST)

    room, _ = SupportChatRoom.objects.get_or_create(
        participant_type="vendor",
        participant_id=str(vendor_id),
    )

    message, err = _create_participant_message(room, "vendor", str(vendor_id), content, request.data)
    if err:
        return err

    return Response({
        "success": True,
        "err": "",
        "message": _serialize_message(message, room.participant_type),
    }, status=status.HTTP_201_CREATED)


@api_view(["GET"])
@permission_classes([AllowAny])
def vendor_support_unread_count(request):
    """
    廠商 header 客服圖示的未讀數字，還沒諮詢過（沒有聊天室）就是 0。
    URL: /vendor/support/unreadCount
    """
    vendor_id = request.GET.get("vendor_id")

    if not vendor_id:
        return Response({
            "success": False,
            "err": "vendor_id is required"
        }, status=status.HTTP_400_BAD_REQUEST)

    room = SupportChatRoom.objects.filter(
        participant_type="vendor", participant_id=str(vendor_id),
    ).first()

    unread_count = _participant_unread_count(room)

    return Response({
        "success": True,
        "err": "",
        "unread_count": unread_count,
    }, status=status.HTTP_200_OK)


# ==============================================================================
# 消費者 / KOC 端（都是 User，共用同一組端點）
# ==============================================================================

@api_view(["POST"])
@permission_classes([AllowAny])
def user_support_get_or_create_room(request):
    """
    取得（或第一次諮詢時建立）消費者/KOC 的客服聊天室，一個帳號只會有一間。
    URL: /user/support/getOrCreateRoom
    """
    user_id = request.data.get("user_id")

    if not user_id:
        return Response({
            "success": False,
            "err": "user_id is required"
        }, status=status.HTTP_400_BAD_REQUEST)

    room, created = SupportChatRoom.objects.get_or_create(
        participant_type="user",
        participant_id=str(user_id),
    )

    return Response({
        "success": True,
        "err": "",
        "created": created,
        "room_id": room.room_id,
        "created_at": room.created_at,
    }, status=status.HTTP_201_CREATED if created else status.HTTP_200_OK)


@api_view(["GET"])
@permission_classes([AllowAny])
def user_support_get_messages(request):
    """
    取得消費者/KOC 客服聊天室的對話分頁與訊息（已結束的訂單／任務不顯示），
    同時把目前打開分頁（?thread=）的客服訊息標記為已讀。
    URL: /user/support/getMessages?user_id=&thread=
    """
    user_id = request.GET.get("user_id")

    if not user_id:
        return Response({
            "success": False,
            "err": "user_id is required"
        }, status=status.HTTP_400_BAD_REQUEST)

    room, _ = SupportChatRoom.objects.get_or_create(
        participant_type="user",
        participant_id=str(user_id),
    )

    return _participant_messages_response(room, thread=request.GET.get("thread"))


@api_view(["POST"])
@permission_classes([AllowAny])
def user_support_send_message(request):
    """
    消費者/KOC 在客服聊天室發送訊息。
    URL: /user/support/sendMessage
    """
    user_id = request.data.get("user_id")
    content = request.data.get("content", "").strip()

    if not user_id:
        return Response({
            "success": False,
            "err": "user_id is required"
        }, status=status.HTTP_400_BAD_REQUEST)

    if not content:
        return Response({
            "success": False,
            "err": "content is required"
        }, status=status.HTTP_400_BAD_REQUEST)

    room, _ = SupportChatRoom.objects.get_or_create(
        participant_type="user",
        participant_id=str(user_id),
    )

    message, err = _create_participant_message(room, "user", str(user_id), content, request.data)
    if err:
        return err

    return Response({
        "success": True,
        "err": "",
        "message": _serialize_message(message, room.participant_type),
    }, status=status.HTTP_201_CREATED)


@api_view(["GET"])
@permission_classes([AllowAny])
def user_support_unread_count(request):
    """
    消費者/KOC header 客服圖示的未讀數字，還沒諮詢過（沒有聊天室）就是 0。
    URL: /user/support/unreadCount
    """
    user_id = request.GET.get("user_id")

    if not user_id:
        return Response({
            "success": False,
            "err": "user_id is required"
        }, status=status.HTTP_400_BAD_REQUEST)

    room = SupportChatRoom.objects.filter(
        participant_type="user", participant_id=str(user_id),
    ).first()

    unread_count = _participant_unread_count(room)

    return Response({
        "success": True,
        "err": "",
        "unread_count": unread_count,
    }, status=status.HTTP_200_OK)


# ==============================================================================
# 平台客服端
# ==============================================================================

@api_view(["GET"])
@permission_classes([AllowAny])
@admin_role_required(SUPPORT_ADMIN_ROLES)
def admin_support_get_rooms(request):
    """
    客服聊天室列表，依 participant_type 分成廠商端／消費者端兩側。
    URL: /platform/support/getRooms?participant_type=vendor|user
    """
    participant_type = request.GET.get("participant_type")

    if participant_type not in ("vendor", "user"):
        return Response({
            "success": False,
            "err": "participant_type must be 'vendor' or 'user'"
        }, status=status.HTTP_400_BAD_REQUEST)

    rooms = (
        SupportChatRoom.objects
        .filter(participant_type=participant_type)
        .prefetch_related("messages")
    )

    room_list = []

    for room in rooms:
        last_message = room.messages.order_by("-created_at").first()

        unread_count = room.messages.filter(
            sender_role=participant_type, is_read=False,
        ).count()

        # 最近一次問的主題，列表上讓客服一眼看出這個人在問什麼
        latest_topic_message = (
            room.messages.exclude(topic_type__isnull=True).exclude(topic_type="")
            .select_related(*TOPIC_RELATED).order_by("-created_at").first()
        )

        room_list.append({
            "room_id": room.room_id,
            "participant_type": room.participant_type,
            "participant_id": room.participant_id,
            "participant_name": _participant_display_name(
                room.participant_type, room.participant_id
            ),
            "participant_kind": _participant_kind(room.participant_type, room.participant_id),
            "last_message": last_message.content if last_message else "",
            "last_message_time": (
                last_message.created_at if last_message else room.created_at
            ),
            "last_sender_role": last_message.sender_role if last_message else None,
            "unread_count": unread_count,
            "latest_topic": (
                serialize_message_topic(latest_topic_message, room.participant_type) if latest_topic_message else None
            ),
            "created_at": room.created_at,
        })

    room_list.sort(key=lambda room: room["last_message_time"], reverse=True)

    return Response({
        "success": True,
        "err": "",
        "rooms": room_list,
    }, status=status.HTTP_200_OK)


@api_view(["GET"])
@permission_classes([AllowAny])
@admin_role_required(SUPPORT_ADMIN_ROLES)
def admin_support_get_messages(request):
    """
    取得指定客服聊天室的訊息（不會自動標記已讀，客服端開房間跟讀訊息是分開兩個動作，
    對齊廠商-KOC 聊天室既有的 markRead 模式）。
    URL: /platform/support/getMessages?room_id=1
    """
    room_id = request.GET.get("room_id")

    if not room_id:
        return Response({
            "success": False,
            "err": "room_id is required"
        }, status=status.HTTP_400_BAD_REQUEST)

    try:
        room = SupportChatRoom.objects.get(room_id=room_id)
    except SupportChatRoom.DoesNotExist:
        return Response({
            "success": False,
            "err": "Chat room not found"
        }, status=status.HTTP_404_NOT_FOUND)

    # 客服看得到全部分頁，已結束的標 closed（唯讀）
    message_objects = _room_message_objects(room)
    threads, _closed = build_threads(message_objects, room.participant_type, room.participant_type)
    messages = [_serialize_message(m, room.participant_type) for m in message_objects]

    return Response({
        "success": True,
        "err": "",
        "threads": threads,
        "room": {
            "room_id": room.room_id,
            "participant_type": room.participant_type,
            "participant_id": room.participant_id,
            "participant_name": _participant_display_name(
                room.participant_type, room.participant_id
            ),
        },
        "messages": messages,
    }, status=status.HTTP_200_OK)


@api_view(["POST"])
@permission_classes([AllowAny])
@admin_role_required(SUPPORT_ADMIN_ROLES)
def admin_support_send_message(request):
    """
    客服在聊天室發送訊息，可以帶 topic_type + topic_id 回覆在那個訂單／任務／活動的分頁。
    URL: /platform/support/sendMessage
    """
    room_id = request.data.get("room_id")
    admin_id = request.data.get("admin_id")
    content = request.data.get("content", "").strip()

    if not room_id:
        return Response({
            "success": False,
            "err": "room_id is required"
        }, status=status.HTTP_400_BAD_REQUEST)

    if not admin_id:
        return Response({
            "success": False,
            "err": "admin_id is required"
        }, status=status.HTTP_400_BAD_REQUEST)

    if not content:
        return Response({
            "success": False,
            "err": "content is required"
        }, status=status.HTTP_400_BAD_REQUEST)

    try:
        room = SupportChatRoom.objects.get(room_id=room_id)
    except SupportChatRoom.DoesNotExist:
        return Response({
            "success": False,
            "err": "Chat room not found"
        }, status=status.HTTP_404_NOT_FOUND)

    # 回覆在哪個對話分頁：topic_type + topic_id；沒帶就是「一般問題」
    topic_fields = {}
    topic_type = (request.data.get("topic_type") or "").strip()
    topic_id = request.data.get("topic_id")
    if topic_type or topic_id:
        obj = get_topic_object(room.participant_type, room.participant_id, topic_type, topic_id)
        if obj is None:
            return Response({"success": False, "err": "找不到這個對話主題"}, status=status.HTTP_400_BAD_REQUEST)
        if is_topic_closed(topic_type, obj):
            return Response({"success": False, "err": "這個對話已經結束，對方看不到，無法再回覆"},
                            status=status.HTTP_400_BAD_REQUEST)
        topic_fields = {"topic_type": topic_type, TOPIC_FIELDS[topic_type]: obj}

    message = SupportMessage.objects.create(
        room=room,
        sender_role="admin",
        sender_id=str(admin_id),
        content=content,
        **topic_fields,
    )

    return Response({
        "success": True,
        "err": "",
        "message": _serialize_message(message, room.participant_type),
    }, status=status.HTTP_201_CREATED)


@api_view(["POST"])
@permission_classes([AllowAny])
@admin_role_required(SUPPORT_ADMIN_ROLES)
def admin_support_mark_read(request):
    """
    客服開啟聊天室後，將廠商/消費者發的訊息標記為已讀（帶 thread 只標那個分頁）。
    URL: /platform/support/markRead
    """
    room_id = request.data.get("room_id")

    if not room_id:
        return Response({
            "success": False,
            "err": "room_id is required"
        }, status=status.HTTP_400_BAD_REQUEST)

    try:
        room = SupportChatRoom.objects.get(room_id=room_id)
    except SupportChatRoom.DoesNotExist:
        return Response({
            "success": False,
            "err": "Chat room not found"
        }, status=status.HTTP_404_NOT_FOUND)

    # thread 有給就只標那個分頁（客服切分頁時各自已讀）
    thread = request.data.get("thread")
    if thread:
        updated_count = _mark_read(_room_message_objects(room), room.participant_type, thread=thread)
    else:
        updated_count = room.messages.filter(
            sender_role=room.participant_type, is_read=False,
        ).update(is_read=True)

    return Response({
        "success": True,
        "err": "",
        "room_id": room.room_id,
        "updated_count": updated_count,
    }, status=status.HTTP_200_OK)


# ==============================================================================
# 問題主題（任務／活動／訂單）
# ==============================================================================

@api_view(["GET"])
@permission_classes([AllowAny])
def vendor_support_topics(request):
    """
    廠商客服聊天可以選的問題主題：自己的活動、任務、訂單（各最近 30 筆）。
    URL: /vendor/support/topics?vendor_id=
    """
    vendor_id = request.GET.get("vendor_id")
    if not vendor_id:
        return Response({"success": False, "err": "vendor_id is required"}, status=status.HTTP_400_BAD_REQUEST)
    return Response({"success": True, "err": "", **list_vendor_topics(vendor_id)}, status=status.HTTP_200_OK)


@api_view(["GET"])
@permission_classes([AllowAny])
def user_support_topics(request):
    """
    消費者／KOC 客服聊天可以選的問題主題：自己的任務（KOC 才有）、訂單（各最近 30 筆）。
    URL: /user/support/topics?user_id=
    """
    user_id = request.GET.get("user_id")
    if not user_id:
        return Response({"success": False, "err": "user_id is required"}, status=status.HTTP_400_BAD_REQUEST)
    return Response({"success": True, "err": "", **list_user_topics(user_id)}, status=status.HTTP_200_OK)


@api_view(["GET"])
@permission_classes([AllowAny])
@admin_role_required(SUPPORT_ADMIN_ROLES)
def admin_support_topic_context(request):
    """
    客服點開訊息上的主題，看那個任務／活動／訂單的詳細資料（任務會附上舊的廠商-KOC 聊天紀錄）。
    只查得到這間聊天室那個人的主題。
    URL: /platform/support/topicContext?room_id=&topic_type=mission|campaign|order&topic_id=
    """
    try:
        room = SupportChatRoom.objects.get(room_id=request.GET.get("room_id"))
    except (SupportChatRoom.DoesNotExist, ValueError, TypeError):
        return Response({"success": False, "err": "Chat room not found"}, status=status.HTTP_404_NOT_FOUND)

    context = topic_context(
        room.participant_type, room.participant_id, request.GET.get("topic_type"), request.GET.get("topic_id"),
    )
    if context is None:
        return Response({"success": False, "err": "找不到這個主題的資料"}, status=status.HTTP_404_NOT_FOUND)
    return Response({"success": True, "err": "", **context}, status=status.HTTP_200_OK)


@api_view(["GET", "POST"])
@permission_classes([AllowAny])
def mission_chat_gone(request):
    """
    已停用：廠商與 KOC 之間不再有任務聊天室，任務有疑問請透過客服聊天（可以標記是哪個任務）。
    舊的聊天紀錄保留在資料庫，只給客服在任務資料面板查看（見 support_topics._mission_context）。
    """
    return Response({
        "success": False,
        "err": "任務聊天室已停用，任務相關問題請透過客服聊天詢問",
    }, status=status.HTTP_410_GONE)
