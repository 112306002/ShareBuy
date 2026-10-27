import json
import hashlib
import time
import re
from datetime import datetime, timedelta
from django.utils import timezone
from urllib.parse import urlencode, parse_qs, parse_qsl, quote_plus
from urllib.request import Request, urlopen

from api.error_messages import internal_error_message
from api.models import Order, ShipmentInfo, OrderItem, Vendor, ReturnRequest

from django.conf import settings
from django.http import HttpResponse
from django.views.decorators.csrf import csrf_exempt

from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny



# 綠界 GoodsName 不允許的特殊符號。
# Serializer 會阻止新資料進 DB；這裡是為了相容資料庫中已存在的舊商品。
ECPAY_GOODS_NAME_FORBIDDEN_PATTERN = re.compile(
    r"""[\^'`!@#%&*+\\\"<>|_\[\]]"""
)



# 綠界超商取貨收件人姓名驗證
# 中文：2~5 個中文字
# 英文：4~10 個半形英文字母，可包含空白
ECPAY_CVS_CHINESE_NAME_PATTERN = re.compile(r"^[\u4e00-\u9fff]{2,5}$")
ECPAY_CVS_ENGLISH_NAME_PATTERN = re.compile(r"^[A-Za-z ]{4,10}$")


def is_valid_ecpay_cvs_receiver_name(name):
    value = (name or "").strip()

    if not value:
        return False

    if ECPAY_CVS_CHINESE_NAME_PATTERN.fullmatch(value):
        return True

    if ECPAY_CVS_ENGLISH_NAME_PATTERN.fullmatch(value):
        return True

    return False


def sanitize_ecpay_goods_name(name):
    cleaned = ECPAY_GOODS_NAME_FORBIDDEN_PATTERN.sub(
        "",
        str(name or "")
    ).strip()

    return cleaned


def truncate_ecpay_goods_name(value, max_length=50):
    """
    綠界欄位長度：中文/全形字元以 2 計，其餘以 1 計。
    避免直接用 [:50] 導致中文實際長度超標。
    """
    result = []
    length = 0

    for char in str(value or ""):
        char_length = 2 if ord(char) > 127 else 1

        if length + char_length > max_length:
            break

        result.append(char)
        length += char_length

    return "".join(result)


@api_view(["GET"])
@permission_classes([AllowAny])
def ecpay_store_map(request):
    """
    產生綠界 Stage 超商選店表單。
    """

    # 用目前這台後端的網址，部署到哪個網域都能收到綠界回傳
    callback_url = request.build_absolute_uri(
        "/api/shipping/ecpay/map/callback/"
    )

    print(
        "CallbackURL:",
        callback_url
    )

    html = f"""
    <!DOCTYPE html>
    <html lang="zh-Hant">

    <head>
        <meta charset="UTF-8">
        <title>選擇超商門市</title>
    </head>

    <body onload="document.getElementById('ecpay-form').submit();">

        <p>正在前往綠界超商門市選擇...</p>

        <form
            id="ecpay-form"
            method="post"
            action="{settings.ECPAY_LOGISTICS_MAP_URL}"
        >

            <input
                type="hidden"
                name="MerchantID"
                value="{settings.ECPAY_LOGISTICS_MERCHANT_ID}"
            >

            <input
                type="hidden"
                name="LogisticsType"
                value="CVS"
            >

            <input
                type="hidden"
                name="LogisticsSubType"
                value="{settings.ECPAY_LOGISTICS_SUBTYPE}"
            >

            <input
                type="hidden"
                name="IsCollection"
                value="N"
            >

            <input
                type="hidden"
                name="ServerReplyURL"
                value="{callback_url}"
            >

            <input
                type="hidden"
                name="ExtraData"
                value="G15"
            >

            <input
                type="hidden"
                name="Device"
                value="0"
            >

        </form>

    </body>
    </html>
    """

    return HttpResponse(html)


@csrf_exempt
def ecpay_store_map_callback(request):
    """
    接收綠界選店完成後 POST 回來的門市資料。

    不再使用 window.opener，
    而是把目前 popup 導向 React 的結果頁。
    """

    if request.method != "POST":
        return HttpResponse(
            "Method not allowed",
            status=405
        )

    store_data = {
        "logistics_sub_type": request.POST.get(
            "LogisticsSubType",
            ""
        ),
        "store_id": request.POST.get(
            "CVSStoreID",
            ""
        ),
        "store_name": request.POST.get(
            "CVSStoreName",
            ""
        ),
        "store_address": request.POST.get(
            "CVSAddress",
            ""
        ),
        "store_telephone": request.POST.get(
            "CVSTelephone",
            ""
        ),
        "store_outside": request.POST.get(
            "CVSOutSide",
            ""
        ),
    }

    query_string = urlencode(store_data)

    # 導回前端（FRONTEND_BASE_URL），結果頁再把門市傳回開啟選店的那一頁（結帳頁／廠商設定頁）
    frontend_url = (
        f"{settings.FRONTEND_BASE_URL.rstrip('/')}/ecpay-store-result"
        f"?{query_string}"
    )

    html = f"""
    <!DOCTYPE html>
    <html lang="zh-Hant">

    <head>
        <meta charset="UTF-8">
        <title>門市選擇完成</title>

        <meta
            http-equiv="refresh"
            content="0;url={frontend_url}"
        >
    </head>

    <body>

        <p>
            門市選擇完成，正在返回結帳頁...
        </p>

        <script>
            window.location.replace(
                {json.dumps(frontend_url)}
            );
        </script>

    </body>
    </html>
    """

    return HttpResponse(html)


def generate_ecpay_check_mac_value(params):
    """
    綠界物流整合 API CheckMacValue
    """

    # CheckMacValue 本身不能參與計算
    filtered = {
        key: str(value)
        for key, value in params.items()
        if key != "CheckMacValue"
        and value is not None
    }

    # 依 key 排序
    sorted_items = sorted(
        filtered.items(),
        key=lambda item: item[0].lower()
    )

    query_string = "&".join(
        f"{key}={value}"
        for key, value in sorted_items
    )

    raw = (
        f"HashKey={settings.ECPAY_LOGISTICS_HASH_KEY}"
        f"&{query_string}"
        f"&HashIV={settings.ECPAY_LOGISTICS_HASH_IV}"
    )

    encoded = quote_plus(
        raw,
        safe="-_.!*()"
    ).lower()

    return hashlib.md5(
        encoded.encode("utf-8")
    ).hexdigest().upper()


# ── 綠界正向物流（出貨）狀態 → 平台出貨狀態 ──
# 代碼出自綠界官方「物流狀態代碼一覽表」（https://developers.ecpay.com.tw/logistics_status/）。
# 以前收到綠界的貨態通知只記「已建立」，訂單本身的出貨狀態不會跟著變，
# 廠商用綠界出貨後消費者／KOC 端一直顯示待出貨，送達後也不會開始算鑑賞期、自動完成。
# 對照表：代碼 → ShipmentInfo.shipping_status（廠商端物流明細顯示用）
SHIPMENT_LOGISTICS_STATUS = {
    'CVS': {
        '2068': 'shipped',     # 賣家已到門市寄件
        '2030': 'in_transit',  # 物流中心驗收成功
        '2041': 'in_transit',  # 物流中心理貨中
        '2043': 'in_transit',  # 門市指定時間不配送，後續配送中
        '2058': 'in_transit',  # 天候不佳，後續配送中
        '2062': 'in_transit',  # 包裹門市確認中
        '2073': 'arrived',     # 包裹配達取件門市
        '2098': 'arrived',     # 包裹重新配達取件門市
        '2067': 'picked_up',   # 買家已到店取貨
    },
    'HOME': {
        '3001': 'in_transit',  # 轉運中（黑貓已收件）
        '3006': 'in_transit',  # 配送中
        '3002': 'in_transit', '3007': 'in_transit', '3008': 'in_transit', '3009': 'in_transit',
        '3010': 'in_transit', '3011': 'in_transit', '3012': 'in_transit', '3013': 'in_transit',
        '3014': 'in_transit', '3015': 'in_transit',
        '3118': 'in_transit', '3119': 'in_transit', '3120': 'in_transit', '3121': 'in_transit',
        '3003': 'delivered',   # 配完
    },
}
# 訂單出貨狀態只會往前走，不會因為晚到的舊通知倒退
ORDER_SHIPPING_RANK = {'unshipped': 0, 'preparing': 1, 'shipped': 2, 'delivered': 3}
ORDER_SHIPPING_LABELS = {'preparing': '備貨中', 'shipped': '已出貨', 'delivered': '已送達'}


def notify_shipping_status(order, shipping_status, shipment=None):
    """出貨狀態變了通知消費者（廠商手動改狀態、綠界貨態同步共用）。"""
    from api.notifications import create_notification

    label = ORDER_SHIPPING_LABELS.get(shipping_status)
    if not label or not order.user_id:
        return
    body = f"您的訂單出貨狀態已更新為「{label}」。"
    if shipping_status == "shipped" and shipment and shipment.tracking_number:
        carrier_text = f"{shipment.carrier} " if shipment.carrier else ""
        body += f"物流單號：{carrier_text}{shipment.tracking_number}"
    create_notification(
        user=order.user,
        category="order",
        title=f"訂單{label}",
        body=body,
        reference_type="order",
        reference_id=order.order_id,
    )


def advance_order_shipping(order, shipping_status, shipment=None, notify=True):
    """
    把訂單出貨狀態往前推到 shipping_status（只進不退；已取消的訂單不動）。
    第一次到「已出貨／已送達」補上出貨時間，第一次「已送達」寫入 delivered_at（鑑賞期起算點）。
    回傳狀態是否有變。
    """
    if order.order_status == "cancelled" or order.shipping_status == "cancelled":
        return False
    if ORDER_SHIPPING_RANK.get(shipping_status, -1) <= ORDER_SHIPPING_RANK.get(order.shipping_status, -1):
        return False
    order.shipping_status = shipping_status
    update_fields = ["shipping_status"]
    if shipping_status == "delivered" and not order.delivered_at:
        order.delivered_at = timezone.now()
        update_fields.append("delivered_at")
    order.save(update_fields=update_fields)
    if shipment and shipping_status in ("shipped", "delivered") and not shipment.shipped_at:
        shipment.shipped_at = timezone.now()
        shipment.save(update_fields=["shipped_at", "updated_at"])
    if notify:
        notify_shipping_status(order, shipping_status, shipment)
    return True


def apply_shipment_logistics_status(shipment, code):
    """
    依綠界回報的出貨物流狀態代碼更新物流明細與訂單出貨狀態
    （綠界貨態通知、廠商按「查詢物流」都會呼叫）。不認得的代碼只忽略，不會讓狀態倒退。
    回傳訂單出貨狀態是否有變。
    """
    code = str(code or "").strip()
    # 超商包裹逾期未取、退回物流中心：記一筆未取貨（累積會限制買家的超商取貨／貨到付款），訂單出貨狀態不動
    from api.unclaimed_packages import UNCLAIMED_LOGISTICS_CODES, record_unclaimed
    if shipment.logistics_type == "CVS" and code in UNCLAIMED_LOGISTICS_CODES:
        if shipment.shipping_status != "unclaimed":
            shipment.shipping_status = "unclaimed"
            shipment.save(update_fields=["shipping_status", "updated_at"])
        record_unclaimed(shipment.order, source="logistics", logistics_code=code)
        return False
    shipment_status = SHIPMENT_LOGISTICS_STATUS.get(shipment.logistics_type or "", {}).get(code)
    if not shipment_status:
        return False
    if shipment.shipping_status != shipment_status and shipment.shipping_status not in ("cancelled",):
        shipment.shipping_status = shipment_status
        shipment.save(update_fields=["shipping_status", "updated_at"])
    order_status = "delivered" if shipment_status in ("picked_up", "delivered") else "shipped"
    return advance_order_shipping(shipment.order, order_status, shipment)


# 綠界貨態通知沒送到時的補救：有人打開訂單列表時，順便向綠界查還沒送達的綠界物流單。
# 同一張物流單 15 分鐘內只查一次（用 updated_at 判斷），一次最多查幾張、每張最多等 5 秒，避免拖慢頁面。
SHIPMENT_RECHECK_MINUTES = 15
SHIPMENT_RECHECK_LIMIT = 3
SHIPMENT_RECHECK_TIMEOUT_SECONDS = 5


def refresh_open_ecpay_shipments(order_queryset):
    """order_queryset：要檢查的訂單範圍（某位消費者／某個廠商的訂單）。回傳出貨狀態有變的筆數。"""
    import logging

    cutoff = timezone.now() - timedelta(minutes=SHIPMENT_RECHECK_MINUTES)
    shipments = (
        ShipmentInfo.objects
        .filter(order__in=order_queryset, ecpay_logistics_id__isnull=False, updated_at__lt=cutoff,
                order__shipping_status__in=["preparing", "shipped"])
        .exclude(ecpay_logistics_id="")
        .exclude(order__order_status="cancelled")
        .select_related("order", "order__user")
        .order_by("updated_at")[:SHIPMENT_RECHECK_LIMIT]
    )
    changed = 0
    for shipment in shipments:
        try:
            data = query_ecpay_logistics_status_raw(shipment.ecpay_logistics_id, timeout=SHIPMENT_RECHECK_TIMEOUT_SECONDS)
            if apply_shipment_logistics_status(shipment, data.get("LogisticsStatus")):
                changed += 1
        except Exception as error:
            logging.getLogger(__name__).warning("查詢綠界物流狀態失敗（shipment=%s）：%s", shipment.shipment_id, error)
        finally:
            # 記下這次查過的時間，15 分鐘內不再查
            shipment.save(update_fields=["updated_at"])
    return changed


def create_ecpay_logistics_order(order):
    try:
        shipment = ShipmentInfo.objects.get(order=order)
    except ShipmentInfo.DoesNotExist:
        raise ValueError("此訂單沒有 ShipmentInfo")

    if shipment.ecpay_logistics_id:
        return {
            "success": True,
            "already_created": True,
            "shipment": shipment,
        }

    if not order.address:
        raise ValueError("此訂單沒有收件人資料")

    order_items = list(
        OrderItem.objects
        .filter(order=order)
        .select_related("product")
    )

    if not order_items:
        raise ValueError("此訂單沒有商品")

    vendor_ids = {
        str(item.product.vendor_id)
        for item in order_items
        if item.product and item.product.vendor_id
    }

    if len(vendor_ids) != 1:
        raise ValueError(
            "目前物流建單僅支援單一廠商訂單；"
            "此訂單包含多個廠商商品，需拆單後才能建立物流單"
        )

    vendor_id = next(iter(vendor_ids))

    vendor = Vendor.objects.filter(
        vendor_id=vendor_id
    ).first()

    if not vendor:
        raise ValueError("找不到訂單所屬廠商")

    sender_name = (vendor.sender_name or "").strip()
    sender_phone = (vendor.sender_phone or "").strip()
    sender_postal_code = (vendor.sender_postal_code or "").strip()
    sender_address = (
        f"{vendor.sender_city or ''}"
        f"{vendor.sender_district or ''}"
        f"{vendor.sender_address or ''}"
    ).strip()

    if not sender_name:
        raise ValueError("廠商尚未設定寄件人姓名")

    if (
        len(sender_phone) != 10
        or not sender_phone.startswith("09")
        or not sender_phone.isdigit()
    ):
        raise ValueError(
            "廠商寄件人手機必須為 09 開頭的 10 碼手機號碼"
        )

    receiver_name = (
        order.address.recipient_name or ""
    ).strip()

    receiver_phone = (
        order.address.phone or ""
    ).strip()

    if not receiver_name:
        raise ValueError("缺少收件人姓名")

    if (
        len(receiver_phone) != 10
        or not receiver_phone.startswith("09")
        or not receiver_phone.isdigit()
    ):
        raise ValueError(
            "收件人手機必須為 09 開頭的 10 碼手機號碼"
        )

    if not settings.ECPAY_LOGISTICS_REPLY_URL:
        raise ValueError(
            "尚未設定 ECPAY_LOGISTICS_REPLY_URL"
        )

    from api.product_options import item_display_name

    goods_names = [
        sanitize_ecpay_goods_name(
            item_display_name(item)
        )
        for item in order_items
    ]

    goods_names = [
        name
        for name in goods_names
        if name
    ]

    if not goods_names:
        raise ValueError(
            "商品名稱清理後為空，請先修改商品名稱"
        )

    goods_name = truncate_ecpay_goods_name(
        ",".join(goods_names),
        50
    )

    merchant_trade_no = (
        "G15"
        + datetime.now().strftime("%y%m%d%H%M%S")
        + str(shipment.shipment_id)
    )[:20]

    params = {
        "MerchantID": settings.ECPAY_LOGISTICS_MERCHANT_ID,
        "MerchantTradeNo": merchant_trade_no,
        "MerchantTradeDate": datetime.now().strftime("%Y/%m/%d %H:%M:%S"),
        "GoodsAmount": int(order.total_amount),
        "IsCollection": "N",
        "GoodsName": goods_name,
        "SenderName": sender_name,
        "SenderCellPhone": sender_phone,
        "ReceiverName": receiver_name,
        "ReceiverCellPhone": receiver_phone,
        "ServerReplyURL": settings.ECPAY_LOGISTICS_REPLY_URL,
    }

    # 7-ELEVEN C2C
    if (
        shipment.logistics_type == "CVS"
        and shipment.logistics_sub_type == "UNIMARTC2C"
    ):
        if not shipment.store_id:
            raise ValueError("此超商訂單沒有取貨門市")

        if not is_valid_ecpay_cvs_receiver_name(receiver_name):
            raise ValueError(
                "7-ELEVEN 收件人姓名格式不符合規定："
                "中文需 2～5 個字，"
                "英文需 4～10 個半形英文字母"
            )

        params.update({
            "LogisticsType": "CVS",
            "LogisticsSubType": "UNIMARTC2C",
            "CollectionAmount": 0,
            "ReceiverStoreID": shipment.store_id,
        })

    # 黑貓宅配
    elif (
        shipment.logistics_type == "HOME"
        and shipment.logistics_sub_type == "TCAT"
    ):
        receiver_postal_code = (
            order.address.postal_code or ""
        ).strip()

        receiver_address = (
            f"{order.address.city or ''}"
            f"{order.address.district or ''}"
            f"{order.address.detail_address or ''}"
        ).strip()

        if not sender_postal_code:
            raise ValueError("廠商尚未設定寄件郵遞區號")

        if len(sender_address) <= 6:
            raise ValueError("廠商寄件地址不完整")

        if not receiver_postal_code:
            raise ValueError("宅配訂單缺少收件人郵遞區號")

        if len(receiver_address) <= 6:
            raise ValueError("宅配收件地址不完整")

        params.update({
            "LogisticsType": "HOME",
            "LogisticsSubType": "TCAT",
            "SenderZipCode": sender_postal_code,
            "SenderAddress": sender_address,
            "ReceiverZipCode": receiver_postal_code,
            "ReceiverAddress": receiver_address,
            "Temperature": "0001",
            "Specification": "0001",
            "ScheduledPickupTime": "4",
            "ScheduledDeliveryTime": "4",
            "Distance": "00",
        })

    else:
        raise ValueError("目前不支援此物流方式")

    params["CheckMacValue"] = (
        generate_ecpay_check_mac_value(params)
    )

    encoded_data = urlencode(params).encode("utf-8")

    request = Request(
        settings.ECPAY_LOGISTICS_CREATE_URL,
        data=encoded_data,
        headers={
            "Content-Type": "application/x-www-form-urlencoded",
        },
        method="POST",
    )

    try:
        with urlopen(request, timeout=30) as response:
            raw_response = response.read().decode("utf-8")
    except Exception:
        raise ValueError(
            internal_error_message("無法連線綠界物流")
        )

    if not raw_response.startswith("1|"):
        raise ValueError(
            f"綠界建立物流單失敗：{raw_response}"
        )

    response_query = raw_response.split("|", 1)[1]

    response_data = {
        key: values[0]
        for key, values in parse_qs(
            response_query,
            keep_blank_values=True
        ).items()
    }

    logistics_id = response_data.get("AllPayLogisticsID")

    returned_trade_no = (
        response_data.get("MerchantTradeNo")
        or merchant_trade_no
    )

    if not logistics_id:
        raise ValueError(
            "綠界回傳成功，但沒有 AllPayLogisticsID"
        )

    shipment.merchant_trade_no = returned_trade_no
    shipment.ecpay_logistics_id = logistics_id
    shipment.booking_note = (
        response_data.get("BookingNote") or None
    )
    shipment.shipping_status = "created"

    shipment.save(
        update_fields=[
            "merchant_trade_no",
            "ecpay_logistics_id",
            "booking_note",
            "shipping_status",
            "updated_at",
        ]
    )

    # 物流單建好了，訂單從「待出貨」改成「備貨中」，消費者端才知道廠商已經在處理；
    # 等綠界回報寄出、送達時再往下推（apply_shipment_logistics_status）
    advance_order_shipping(order, "preparing", shipment)

    return {
        "success": True,
        "already_created": False,
        "shipment": shipment,
        "response": response_data,
    }

@csrf_exempt
def ecpay_logistics_status_callback(request):
    if request.method != "POST":
        return HttpResponse(
            "Method not allowed",
            status=405
        )

    received = request.POST.dict()

    received_check_mac = received.pop(
        "CheckMacValue",
        ""
    )

    # 驗證綠界 CheckMacValue
    expected_check_mac = (
        generate_ecpay_check_mac_value(
            received
        )
    )

    if (
        not received_check_mac
        or received_check_mac.upper()
        != expected_check_mac.upper()
    ):
        print(
            "ECPay callback CheckMacValue 驗證失敗"
        )

        return HttpResponse(
            "0|CheckMacValue Error",
            status=400
        )

    logistics_id = received.get(
        "AllPayLogisticsID"
    )

    merchant_trade_no = received.get(
        "MerchantTradeNo"
    )

    rtn_code = received.get(
        "RtnCode"
    )

    rtn_msg = received.get(
        "RtnMsg",
        ""
    )

    shipment = None

    if logistics_id:
        shipment = (
            ShipmentInfo.objects
            .filter(
                ecpay_logistics_id=
                    logistics_id
            )
            .first()
        )

    if (
        not shipment
        and merchant_trade_no
    ):
        shipment = (
            ShipmentInfo.objects
            .filter(
                merchant_trade_no=
                    merchant_trade_no
            )
            .first()
        )

    if not shipment:
        print(
            "找不到對應 ShipmentInfo:",
            logistics_id,
            merchant_trade_no
        )

        # 即使找不到也先回 1|OK，
        # 避免綠界持續重送相同通知
        return HttpResponse("1|OK")

    print(
        "ECPay Logistics Callback:",
        {
            "shipment_id":
                shipment.shipment_id,
            "logistics_id":
                logistics_id,
            "rtn_code":
                rtn_code,
            "rtn_msg":
                rtn_msg,
        }
    )

    # ---------------------------------
    # 狀態映射：寄出、到店、取貨／配完時，訂單出貨狀態跟著更新
    # （Stage 不會模擬貨態通知，測試環境只會停在「已建立」）
    # ---------------------------------
    if apply_shipment_logistics_status(shipment, rtn_code):
        return HttpResponse("1|OK")

    if shipment.shipping_status == "pending":
        shipment.shipping_status = "created"

        shipment.save(
            update_fields=[
                "shipping_status",
                "updated_at",
            ]
        )

    return HttpResponse("1|OK")


def query_ecpay_logistics_status_raw(logistics_id, timeout=30):
    """
    用綠界物流編號（AllPayLogisticsID）查詢物流訂單，回傳已驗證 CheckMacValue 的欄位 dict
    （LogisticsStatus 是目前的物流狀態代碼）。出貨單與 7-ELEVEN 退貨交貨便共用。
    """
    params = {
        "MerchantID":
            settings.ECPAY_LOGISTICS_MERCHANT_ID,

        "AllPayLogisticsID":
            logistics_id,

        "TimeStamp":
            str(int(time.time())),
    }

    params["CheckMacValue"] = (
        generate_ecpay_check_mac_value(
            params
        )
    )

    request_data = urlencode(
        params
    ).encode("utf-8")

    req = Request(
        settings.ECPAY_LOGISTICS_QUERY_URL,
        data=request_data,
        headers={
            "Content-Type":
                "application/x-www-form-urlencoded"
        },
        method="POST"
    )

    try:
        with urlopen(
            req,
            timeout=timeout
        ) as response:
            raw_response = (
                response
                .read()
                .decode("utf-8")
            )

    except Exception:
        raise ValueError(
            internal_error_message("查詢綠界物流失敗")
        )

    response_data = {
        key: values[0]
        for key, values in parse_qs(
            raw_response,
            keep_blank_values=True
        ).items()
    }

    # --------------------------
    # 驗證綠界回傳 CheckMacValue
    # --------------------------

    received_check_mac = (
        response_data.pop(
            "CheckMacValue",
            ""
        )
    )

    if received_check_mac:
        expected_check_mac = (
            generate_ecpay_check_mac_value(
                response_data
            )
        )

        if (
            received_check_mac.upper()
            != expected_check_mac.upper()
        ):
            raise ValueError(
                "綠界查詢結果 CheckMacValue 驗證失敗"
            )

    return response_data


def query_ecpay_logistics_order(shipment):
    if not shipment.ecpay_logistics_id:
        raise ValueError(
            "此物流單尚未有綠界物流編號"
        )
    response_data = query_ecpay_logistics_status_raw(shipment.ecpay_logistics_id)

    # --------------------------
    # 取得寄貨編號
    # --------------------------

    cvs_payment_no = (
        response_data.get(
            "CVSPaymentNo"
        )
        or ""
    )

    cvs_validation_no = (
        response_data.get(
            "CVSValidationNo"
        )
        or ""
    )

    logistics_status = (
        response_data.get(
            "LogisticsStatus"
        )
        or ""
    )

    shipment.cvs_payment_no = (
        cvs_payment_no or None
    )

    shipment.cvs_validation_no = (
        cvs_validation_no or None
    )

    booking_note = (
        response_data.get("BookingNote")
        or response_data.get("ShipmentNo")
        or ""
    )

    if (
        shipment.logistics_type == "HOME"
        and booking_note
    ):
        shipment.booking_note = booking_note

    shipment.save(
        update_fields=[
            "cvs_payment_no",
            "cvs_validation_no",
            "booking_note",
            "updated_at",
        ]
    )

    # 主動查詢到的物流狀態也同步到訂單（綠界通知沒送到時的補救）
    apply_shipment_logistics_status(shipment, logistics_status)

    return {
        "shipment": shipment,
        "cvs_payment_no":
            cvs_payment_no,
        "cvs_validation_no":
            cvs_validation_no,
        "delivery_code":
            (
                cvs_payment_no
                + cvs_validation_no
            ),
        "logistics_status":
            logistics_status,
        "booking_note":
            shipment.booking_note or "",
        "ecpay_response":
            response_data,
    }


def create_ecpay_return_c2c_order(return_request):
    """
    7-ELEVEN 退貨：建一張新的交貨便（C2C）訂單，寄件人是消費者、收件門市是廠商在設定頁
    選的退貨門市（Vendor.return_store_*）。消費者拿寄貨編號＋驗證碼到任一間 7-ELEVEN 的
    ibon 寄出，廠商到自己選的門市取件，平台不經手商品。運費由平台的綠界帳號月結，
    之後從廠商貨款扣除（platform_returns.apply_return_fees）。

    注意：包裹到店後廠商約有 7 天可以取件，逾期綠界會退回寄件人（消費者）。
    成功時把綠界訂單編號、物流編號、寄貨編號、驗證碼寫回 return_request；失敗拋出 ValueError。
    """
    order = return_request.order
    shipment = ShipmentInfo.objects.filter(order=order).first()
    if not shipment or shipment.logistics_type != "CVS" or shipment.logistics_sub_type != "UNIMARTC2C":
        raise ValueError("目前僅支援 7-ELEVEN 取貨訂單的超商退貨")
    if not settings.ECPAY_LOGISTICS_RETURN_REPLY_URL:
        raise ValueError("退貨物流設定不完整（ECPAY_LOGISTICS_RETURN_REPLY_URL），請聯絡平台管理員")

    if return_request.order_item:
        order_items = [return_request.order_item]
    else:
        order_items = list(OrderItem.objects.filter(order=order).select_related("product"))
    vendor_ids = {item.product.vendor_id for item in order_items if item.product}
    if len(vendor_ids) != 1:
        raise ValueError("退貨商品必須屬於同一個廠商，才能寄到廠商的退貨門市")
    vendor = Vendor.objects.filter(vendor_id=next(iter(vendor_ids))).first()
    if not vendor:
        raise ValueError("找不到商品所屬廠商")

    receiver_name = (vendor.return_receiver_name or "").strip()
    receiver_phone = (vendor.return_receiver_phone or "").strip()
    if not vendor.return_store_id or not receiver_name or not receiver_phone:
        raise ValueError("廠商尚未設定 7-ELEVEN 退貨門市與取件人，請廠商到設定頁補齊")
    if not is_valid_ecpay_cvs_receiver_name(receiver_name):
        raise ValueError("廠商退貨取件人姓名格式不符合規定：中文需 2～5 個字，英文需 4～10 個半形英文字母")
    if len(receiver_phone) != 10 or not receiver_phone.startswith("09") or not receiver_phone.isdigit():
        raise ValueError("廠商退貨取件人手機必須為 09 開頭的 10 碼手機號碼")

    # 寄件人是消費者（原訂單的收件人）
    sender_name = ((order.address.recipient_name if order.address else "") or "").strip()
    sender_phone = ((order.address.phone if order.address else "") or "").strip()
    if not sender_name or not is_valid_ecpay_cvs_receiver_name(sender_name):
        raise ValueError("寄件人姓名格式不符合規定：中文需 2～5 個字，英文需 4～10 個半形英文字母")
    if len(sender_phone) != 10 or not sender_phone.startswith("09") or not sender_phone.isdigit():
        raise ValueError("寄件人手機必須為 09 開頭的 10 碼手機號碼")

    from api.product_options import item_display_name
    goods_names = [sanitize_ecpay_goods_name(item_display_name(item)) for item in order_items]
    goods_name = truncate_ecpay_goods_name(",".join(name for name in goods_names if name), 50) or "退貨商品"
    goods_amount = int(return_request.requested_amount)
    if goods_amount <= 0 or goods_amount > 20000:
        raise ValueError("退貨金額超出綠界交貨便可接受範圍（1~20000）")

    merchant_trade_no = (
        "RTN" + datetime.now().strftime("%y%m%d%H%M%S") + str(return_request.return_id).replace("-", "")
    )[:20]
    params = {
        "MerchantID": settings.ECPAY_LOGISTICS_MERCHANT_ID,
        "MerchantTradeNo": merchant_trade_no,
        "MerchantTradeDate": datetime.now().strftime("%Y/%m/%d %H:%M:%S"),
        "LogisticsType": "CVS",
        "LogisticsSubType": "UNIMARTC2C",
        "GoodsAmount": goods_amount,
        "CollectionAmount": 0,
        "IsCollection": "N",
        "GoodsName": goods_name,
        "SenderName": sender_name,
        "SenderCellPhone": sender_phone,
        "ReceiverName": receiver_name,
        "ReceiverCellPhone": receiver_phone,
        "ReceiverStoreID": vendor.return_store_id,
        "ServerReplyURL": settings.ECPAY_LOGISTICS_RETURN_REPLY_URL,
        "Remark": f"退貨申請 {return_request.return_id}"[:200],
    }
    params["CheckMacValue"] = generate_ecpay_check_mac_value(params)

    request = Request(
        settings.ECPAY_LOGISTICS_CREATE_URL,
        data=urlencode(params).encode("utf-8"),
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        method="POST",
    )
    try:
        with urlopen(request, timeout=30) as response:
            raw_response = response.read().decode("utf-8").strip()
    except Exception:
        raise ValueError(internal_error_message("無法連線綠界物流"))

    # 回應格式跟出貨建單一樣："1|AllPayLogisticsID=...&CVSPaymentNo=...&CVSValidationNo=..."
    if not raw_response.startswith("1|"):
        raise ValueError(f"綠界建立退貨交貨便失敗：{raw_response}")
    result = dict(parse_qsl(raw_response.split("|", 1)[1]))
    logistics_id = result.get("AllPayLogisticsID") or ""
    payment_no = result.get("CVSPaymentNo") or ""
    if not logistics_id or not payment_no:
        raise ValueError(f"綠界退貨交貨便沒有回傳寄貨編號：{raw_response}")

    return_request.ecpay_return_trade_no = merchant_trade_no
    return_request.ecpay_return_order_no = payment_no
    return_request.return_logistics_id = logistics_id
    return_request.return_cvs_validation_no = result.get("CVSValidationNo") or ""
    return_request.return_ship_deadline = timezone.now() + timedelta(days=7)
    return_request.return_ship_expired = False
    return_request.save(update_fields=[
        "ecpay_return_trade_no", "ecpay_return_order_no", "return_logistics_id",
        "return_cvs_validation_no", "return_ship_deadline", "return_ship_expired",
    ])
    return {
        "success": True,
        "ecpay_return_trade_no": merchant_trade_no,
        "ecpay_return_order_no": payment_no,
        "return_cvs_validation_no": return_request.return_cvs_validation_no,
        "return_store_name": vendor.return_store_name,
        "return_ship_deadline": return_request.return_ship_deadline,
    }


# ==============================================================================
# 黑貓宅配逆物流：退貨直接寄回廠商倉庫（平台不經手商品）
#
# Source: web_fetch https://developers.ecpay.com.tw/22512/ 2026-10-18（宅配逆物流 ReturnHome）
# - 帶原訂單的 AllPayLogisticsID，綠界會自動把原本的寄件／收件人反過來；
#   我們再把收件人改成廠商倉庫（Vendor.sender_*），貨就會直接送到廠商。
# - 成功回應是純文字 "1|OK"，其他回應都視為失敗；不會回傳新的物流編號。
# - 只支援黑貓（TCAT），中華郵政沒有逆物流。
# 測試環境可以呼叫，但上線前仍要用正式帳號實際建一張確認。
# ==============================================================================

def create_ecpay_return_home_order(return_request):
    order = return_request.order
    shipment = ShipmentInfo.objects.filter(order=order).first()
    if not shipment or shipment.logistics_type != "HOME":
        raise ValueError("此訂單不是宅配訂單，無法建立宅配退貨")
    if not shipment.ecpay_logistics_id:
        raise ValueError("原訂單沒有綠界物流編號（可能還沒出貨），無法建立宅配退貨")
    if not settings.ECPAY_LOGISTICS_RETURN_REPLY_URL:
        raise ValueError("退貨物流設定不完整（ECPAY_LOGISTICS_RETURN_REPLY_URL），請聯絡平台管理員")

    if return_request.order_item:
        order_items = [return_request.order_item]
    else:
        order_items = list(OrderItem.objects.filter(order=order).select_related("product"))
    vendor_ids = {item.product.vendor_id for item in order_items if item.product}
    if len(vendor_ids) != 1:
        raise ValueError("退貨商品必須屬於同一個廠商，才能寄回廠商倉庫")
    vendor = Vendor.objects.filter(vendor_id=next(iter(vendor_ids))).first()
    if not vendor:
        raise ValueError("找不到商品所屬廠商")

    warehouse_address = f"{vendor.sender_city or ''}{vendor.sender_district or ''}{vendor.sender_address or ''}"
    receiver_name = (vendor.sender_name or vendor.contact_name or "")[:10]
    receiver_phone = vendor.sender_phone or ""
    if not (receiver_name and receiver_phone and vendor.sender_postal_code and 6 < len(warehouse_address) < 60):
        raise ValueError("廠商尚未設定完整的退貨倉庫（寄件人姓名、電話、郵遞區號與地址），請廠商到設定頁補齊")

    from api.product_options import item_display_name
    goods_names = [sanitize_ecpay_goods_name(item_display_name(item)) for item in order_items]
    goods_name = truncate_ecpay_goods_name(",".join(name for name in goods_names if name), 50) or "退貨商品"
    goods_amount = int(return_request.requested_amount)
    if goods_amount <= 0 or goods_amount > 20000:
        raise ValueError("退貨金額超出綠界逆物流可接受範圍（1~20000）")

    params = {
        "MerchantID": settings.ECPAY_LOGISTICS_MERCHANT_ID,
        "AllPayLogisticsID": shipment.ecpay_logistics_id,
        "LogisticsSubType": "TCAT",
        "ServerReplyURL": settings.ECPAY_LOGISTICS_RETURN_REPLY_URL,
        "ReceiverName": receiver_name,
        "ReceiverPhone": receiver_phone,
        "ReceiverZipCode": vendor.sender_postal_code,
        "ReceiverAddress": warehouse_address,
        "ReceiverEmail": vendor.email,
        "GoodsAmount": goods_amount,
        "GoodsName": goods_name,
        "Temperature": "0001",
        "Specification": "0001",
        "ScheduledPickupTime": "4",
        "ScheduledDeliveryTime": "4",
        "Remark": f"退貨申請 {return_request.return_id}",
        "PlatformID": "",
    }
    params["CheckMacValue"] = generate_ecpay_check_mac_value(params)

    request = Request(
        settings.ECPAY_LOGISTICS_RETURN_HOME_URL,
        data=urlencode(params).encode("utf-8"),
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        method="POST",
    )
    try:
        with urlopen(request, timeout=30) as response:
            raw_response = response.read().decode("utf-8").strip()
    except Exception:
        raise ValueError(internal_error_message("無法連線綠界宅配逆物流"))

    if not raw_response.startswith("1|"):
        raise ValueError(f"綠界建立宅配退貨失敗：{raw_response}")

    return_request.return_ship_deadline = timezone.now() + timedelta(days=7)
    return_request.return_ship_expired = False
    return_request.save(update_fields=["return_ship_deadline", "return_ship_expired"])
    return {"success": True, "message": "已預約黑貓到府收件，退貨會直接寄回廠商"}


@csrf_exempt
def ecpay_return_logistics_status_callback(request):
    """
    退貨（逆物流）狀態通知。跟出貨的 ecpay_logistics_status_callback 分開，避免退貨通知
    （可能帶著原訂單的物流編號）把原訂單的出貨狀態改掉。
    依 RtnCode（物流狀態代碼）判斷：真的寄出才把「已同意」改成「商品退回中」，寄件失敗、遺失等
    記成逆物流異常（見 platform_returns.apply_return_logistics_status）。
    """
    if request.method != "POST":
        return HttpResponse("Method not allowed", status=405)
    received = request.POST.dict()
    received_check_mac = received.pop("CheckMacValue", "")
    if not received_check_mac or received_check_mac.upper() != generate_ecpay_check_mac_value(received).upper():
        return HttpResponse("0|CheckMacValue Error", status=400)

    # 7-ELEVEN 退貨是新開的交貨便，用它自己的物流編號對應；
    # 宅配逆物流沿用原訂單的物流編號，用原訂單對應
    logistics_id = received.get("AllPayLogisticsID")
    trade_no = received.get("MerchantTradeNo") or received.get("RtnMerchantTradeNo")
    returns = ReturnRequest.objects.filter(status__in=["approved", "returning"])
    if logistics_id and returns.filter(return_logistics_id=logistics_id).exists():
        returns = returns.filter(return_logistics_id=logistics_id)
    elif trade_no and returns.filter(ecpay_return_trade_no=trade_no).exists():
        returns = returns.filter(ecpay_return_trade_no=trade_no)
    else:
        shipment = ShipmentInfo.objects.filter(ecpay_logistics_id=logistics_id).first() if logistics_id else None
        returns = returns.filter(order=shipment.order, return_method="home") if shipment else returns.none()
    from api.platform_returns import apply_return_logistics_status

    order_ids = []
    for return_request in returns:
        apply_return_logistics_status(return_request, received.get("RtnCode"), received.get("RtnMsg", ""))
        order_ids.append(return_request.order_id)
    # 手動更新訂單的 updated_at（廠商 ERP 增量同步用）
    Order.objects.filter(order_id__in=order_ids).update(updated_at=timezone.now())
    return HttpResponse("1|OK")
