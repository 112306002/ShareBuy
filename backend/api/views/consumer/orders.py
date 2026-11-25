"""消費者訂單：查看訂單、付款紀錄、完成與取消訂單、到期自動完成"""
from datetime import timedelta

from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework import status
from django.db import transaction
from django.utils import timezone
from api.models import Order, OrderItem, Vendor, ShipmentInfo
from ..platform import (
    calculate_order_commission,
    create_vendor_receivables,
)
from ..constants import restore_order_stock, RETURN_REQUEST_WINDOW_DAYS, is_order_auto_completable
from payments.services import is_payment_effectively_failed, pick_relevant_payment, get_order_payment_status, mark_payment_refund_pending
from api.auth_tokens import current_user_id
from api.product_options import option_image_url
from .returns import _check_order_ownership


def _complete_order_with_finance(order):
    """
    用同一套流程完成訂單，確保「手動完成」與「7 天後自動完成」都會：
    1. 寫入 order_status / completed_at。
    2. 建立 KOC 分潤（由平台負擔）。
    3. 建立 VendorReceivable：ShareBuy → Vendor 依成本價計算的貨款。

    回傳：
    (commission_result, receivable_result, changed)

    兩條帳都放在同一個 transaction.atomic() 中：
    若真正的資料庫寫入發生錯誤，整張訂單的 completed 與財務資料一起 rollback，
    避免出現「訂單已完成但少一條帳」的狀況。
    """
    with transaction.atomic():
        locked_order = (
            Order.objects
            .select_for_update()
            .get(order_id=order.order_id)
        )

        if locked_order.order_status == 'completed':
            return None, None, False

        locked_order.order_status = 'completed'
        if not locked_order.completed_at:
            locked_order.completed_at = timezone.now()

        locked_order.save(
            update_fields=['order_status', 'completed_at']
        )

        # 1. KOC 分潤
        commission_result = calculate_order_commission(
            locked_order
        )

        # 2. ShareBuy → Vendor 貨款（成本價 × 件數）
        receivable_result = create_vendor_receivables(
            locked_order
        )

    return (
        commission_result,
        receivable_result,
        True,
    )


# sync_auto_completed_orders 的節流：自動完成是「送達滿 7 天」才觸發，晚一分鐘沒有差別，
# 但它掛在「我的訂單」最前面，每次開頁面都要多等一次遠端資料庫查詢。
# 同一個程序在這段時間內只實際執行一次。
SYNC_AUTO_COMPLETE_MIN_INTERVAL_SECONDS = 60
_last_sync_auto_complete_at = 0.0


def sync_auto_completed_orders(force=False):
    """節流版入口：實際邏輯在 _sync_auto_completed_orders。force=True 可強制立刻執行。"""
    import sys
    import time
    global _last_sync_auto_complete_at

    # 跑測試時不節流，測試才能立刻看到同步結果
    throttled = not force and 'test' not in sys.argv[1:2]
    now = time.monotonic()
    if throttled and now - _last_sync_auto_complete_at < SYNC_AUTO_COMPLETE_MIN_INTERVAL_SECONDS:
        return 0
    _last_sync_auto_complete_at = now
    return _sync_auto_completed_orders()


def _sync_auto_completed_orders():
    """
    Lazy sync：把已送達超過 7 天、沒有未結案退貨申請的訂單自動完成。

    不能用 QuerySet.update() 直接改狀態，因為完成訂單同時是建立
    KOC 分潤與 VendorReceivable（廠商貨款）的觸發點；因此逐筆走
    _complete_order_with_finance。
    """
    cutoff = timezone.now() - timedelta(days=RETURN_REQUEST_WINDOW_DAYS)

    candidates = (
        Order.objects
        .filter(
            shipping_status='delivered',
            delivered_at__isnull=False,
            delivered_at__lt=cutoff,
            payment_status__in=['paid', 'completed'],
        )
        .exclude(order_status__in=['completed', 'cancelled'])
        .order_by('delivered_at')
    )

    completed_count = 0

    for order in candidates:
        if not is_order_auto_completable(order):
            continue

        _commission, _receivable, changed = _complete_order_with_finance(order)
        if changed:
            completed_count += 1

    return completed_count


@api_view(['POST'])
@permission_classes([AllowAny])
def cron_complete_due_orders(request):
    """
    給免費的外部排程服務（GitHub Actions、cron-job.org 之類）定時呼叫，取代 Render
    要付費才有的 Cron Job：強制跑一次 sync_auto_completed_orders，把送達超過
    RETURN_REQUEST_WINDOW_DAYS 天、消費者還沒確認收貨的訂單自動完成（建立 KOC 分潤
    與廠商貨款）。跟 management command `complete_due_orders`是同一套邏輯，只是多一層
    給外部排程打的 HTTP 介面，兩種排程方式擇一設定即可，重複呼叫也不會重複處理。

    這個路徑刻意不用 vendor/platform/consumer/koc/user 開頭，AuthTokenMiddleware
    不會要求任何身分 token（見 api/auth_tokens.py 的 RULES），改用 X-Cron-Token
    這個 header 自己驗證，跟 admin_generate_koc_payouts 的 cron 模式一致。
    URL: POST /api/cron/completeDueOrders
    """
    from django.conf import settings

    cron_token = request.headers.get('X-Cron-Token')
    expected_token = getattr(settings, 'VENDOR_PAYOUT_CRON_TOKEN', None)
    if not expected_token or cron_token != expected_token:
        return Response({
            'success': False,
            'err': '未授權：需要有效的 X-Cron-Token',
        }, status=status.HTTP_403_FORBIDDEN)

    completed_count = sync_auto_completed_orders(force=True)
    return Response({
        'success': True,
        'err': '',
        'completed_count': completed_count,
    }, status=status.HTTP_200_OK)


# ── 查看訂單 ──
@api_view(['GET'])
@permission_classes([AllowAny])
def view_order(request):
    # 使用者查看訂單時順便執行一次自動完成同步。
    sync_auto_completed_orders()
    # 綠界付款通知沒送到、卡在待付款的交易，順便向綠界查一次（每筆 10 分鐘最多一次）；
    # 不查的話，超過 30 分鐘的 pending 會被當成付款失敗藏起來，付了錢的訂單反而看不到
    from payments.services import reconcile_user_pending_payments
    reconcile_user_pending_payments(current_user_id(request))
    # 綠界物流的寄出／送達通知沒送到時，順便向綠界查一次（每張物流單 15 分鐘最多一次）
    from api.views.shipping import refresh_open_ecpay_shipments
    refresh_open_ecpay_shipments(Order.objects.filter(user_id=current_user_id(request)))

    user_id = request.query_params.get('User_id') or request.query_params.get('user_id')
    guest_id = request.query_params.get('Guest_id', None)
    order_id = request.query_params.get('Order_id', None)

    # 收件地址跟訂單一起 JOIN 回來，少一次查詢
    # 一律只看登入者自己的訂單（以前不帶 User_id 會回傳所有人的訂單）
    # 最新下單的排最前面（order_id 是 UUID，不排序的話資料庫回傳的順序是亂的）
    orders = (
        Order.objects.filter(user_id=current_user_id(request))
        .select_related('address').prefetch_related('payment_transactions')
        .order_by('-created_at')
    )

    if user_id:
        orders = orders.filter(user_id=user_id)
    if guest_id:
        orders = orders.filter(guest_id=guest_id)
    if order_id:
        orders = orders.filter(order_id=order_id)

    # 付款失敗（或形同失敗）的訂單不該出現在消費者的訂單列表/詳情裡：
    # 走綠界付款失敗後，使用者只會回到購物車重新結帳（會建立一筆新訂單），
    # 這筆舊訂單就變成沒有人會再去付款的孤兒訂單，顯示出來只會讓人誤會。
    # is_payment_effectively_failed 涵蓋兩種情況：真的是 failed，或卡在 pending
    # 超過 30 分鐘（使用者直接關分頁放棄，沒有走 ClientBackURL 也沒等到 ReturnURL，
    # 系統永遠不會收到明確的失敗通知，只能用時間判斷）。
    # 還沒付過款(沒有 PaymentTransaction)、或曾經失敗後來重試成功的訂單都正常顯示
    # （pick_relevant_payment 本身就會優先挑成功的那筆）。
    order_list = []
    for order in orders:
        payment_tx = pick_relevant_payment(order.payment_transactions.all())
        if payment_tx and is_payment_effectively_failed(payment_tx):
            continue
        order_list.append(order)

    order_ids = [order.order_id for order in order_list]

    # 商品明細一次撈出所有訂單的份，再用 order_id 分組，避免對每張訂單各發一次查詢（N+1）
    items_by_order = {}
    vendor_ids = set()

    for item in (
        OrderItem.objects
        .filter(order_id__in=order_ids)
        .select_related('product', 'option')
    ):
        items_by_order.setdefault(item.order_id, []).append(item)
        if item.product and item.product.vendor_id:
            vendor_ids.add(item.product.vendor_id)

    vendor_name_by_id = {
        v.vendor_id: v.company_name
        for v in Vendor.objects.filter(vendor_id__in=vendor_ids)
    }

    shipment_by_order = {
        shipment.order_id: shipment
        for shipment in ShipmentInfo.objects.filter(order_id__in=order_ids)
    }

    result = []

    for order in order_list:
        items = items_by_order.get(order.order_id, [])

        first_vendor_id = (
            items[0].product.vendor_id
            if items and items[0].product
            else None
        )

        recipient_data = None

        if order.address_id:
            address = order.address

            if address:
                recipient_data = {
                    'recipient_name': address.recipient_name,
                    'phone': address.phone,
                    'postal_code': address.postal_code,
                    'city': address.city,
                    'district': address.district,
                    'detail_address': address.detail_address,
                }

        shipment = shipment_by_order.get(order.order_id)
        shipment_data = None

        if shipment:
            shipment_data = {
                'shipment_id': shipment.shipment_id,
                'provider': shipment.provider,
                'logistics_type': shipment.logistics_type,
                'logistics_sub_type': shipment.logistics_sub_type,
                'store_id': shipment.store_id,
                'store_name': shipment.store_name,
                'store_address': shipment.store_address,
                'merchant_trade_no': shipment.merchant_trade_no,
                'ecpay_logistics_id': shipment.ecpay_logistics_id,
                'booking_note': shipment.booking_note,
                'shipping_status': shipment.shipping_status,
            }

        order_data = {
            'Order_id': str(order.order_id),
            'User_id': order.user_id,
            'Guest_id': order.guest_id,
            'Promotion_code': order.promotion_code,
            'total_amount': float(order.total_amount),
            'shipping_fee': float(order.shipping_fee),
            'order_status': order.order_status,
            'payment_status': order.payment_status,
            'shipping_status': order.shipping_status,
            # 平台開立的電子發票（綠界載具）；null 代表還沒開好
            'invoice_number': order.invoice_number,
            'invoice_status': order.invoice_status,
            'cancel_rejected': bool(order.cancel_rejected_at),
            'cancel_reason': order.cancel_reason,
            'Address_id': order.address_id,
            'created_at': order.created_at,
            'vendor_id': first_vendor_id,
            'delivered_at': order.delivered_at,
            'completed_at': order.completed_at,
            'vendor_name': vendor_name_by_id.get(first_vendor_id, ''),
            'recipient': recipient_data,
            'shipment': shipment_data,
            'items': [
                {
                    'Order_item_id': str(item.order_item_id),
                    'Product_id': item.product_id,
                    'product_name': item.product.product_name,
                    # 付款完成後從購物車拿掉已購品項，要用商品＋選項比對（見前端 PaymentResultPage）
                    'Option_id': item.option_id,
                    'option_name': item.option_name,
                    # 選項有指定照片就顯示那張，沒有用商品封面（訂單列表、訂單聊天室都用這裡）
                    'image_url': option_image_url(item.product, item.option),
                    'quantity': item.quantity,
                    'Unit_price': float(item.unit_price),
                    'subtotal': float(item.subtotal),
                }
                for item in items
            ],
        }

        result.append(order_data)

    return Response(result, status=status.HTTP_200_OK)



# ── 建立交易紀錄 ──
@api_view(['POST'])
@permission_classes([AllowAny])
def create_transaction(request):
    """
    暫時停用內部錢包扣款/帳務邏輯，等第三方金流 API 串接後再實作真正的
    Transactions 寫入。koc_wallet/vendor_wallet 目前都拿不到真實錢包，
    若照舊寫入會違反 transactions_exactly_one_wallet 這個 Check Constraint，
    這裡先直接回傳模擬成功。
    """
    type_ = request.data.get('Type') or request.data.get('type')
    amount = request.data.get('Amount')
    reference_type = request.data.get('Reference_type')
    reference_id = request.data.get('Reference_id')

    if not type_ or not amount:
        return Response(
            {'success': False, 'err': 'Type、Amount 為必填'},
            status=status.HTTP_400_BAD_REQUEST
        )

    # transaction = Transactions.objects.create(
    #     koc_wallet=None,
    #     vendor_wallet=None,
    #     type=type_,
    #     amount=amount,
    #     reference_type=reference_type,
    #     reference_id=str(reference_id) if reference_id else None,
    # )

    return Response({
        'success': True,
        'Transaction_ID': None,
        'Type': type_,
        'Amount': amount,
        'Reference_type': reference_type,
        'Reference_id': str(reference_id) if reference_id else None,
    }, status=status.HTTP_200_OK)


# ── 前端回報付款狀態（已停用） ──
# 以前轉帳／貨到付款結帳時，前端直接呼叫這兩支把訂單標成「已付款」，但平台沒有真的收款
# （沒有匯款對帳、物流也沒有代收貨款），等於任何人下單選轉帳就能拿到已付款的訂單。
# 現在只開放信用卡，付款結果一律由綠界伺服器通知（payments/ecpay/notify）更新。
CLIENT_PAYMENT_UPDATE_GONE = '付款結果由綠界通知更新，不能由前端回報；目前僅支援信用卡付款'


@api_view(['POST'])
@permission_classes([AllowAny])
def update_payment(request):
    return Response({'success': False, 'err': CLIENT_PAYMENT_UPDATE_GONE}, status=status.HTTP_410_GONE)


@api_view(['POST'])
@permission_classes([AllowAny])
def payment_result(request):
    return Response({'success': False, 'err': CLIENT_PAYMENT_UPDATE_GONE}, status=status.HTTP_410_GONE)


# ── 完成訂單 ──
@api_view(['PATCH'])
@permission_classes([AllowAny])
def update_order_status(request):
    order_id = request.data.get('Order_id')
    order_status = request.data.get('order_status')
    user_id = request.data.get('User_id')
    guest_id = request.data.get('Guest_id')

    if not order_id or not order_status:
        return Response(
            {'success': False, 'err': 'Order_id 和 order_status 為必填'},
            status=status.HTTP_400_BAD_REQUEST
        )

    try:
        order = Order.objects.get(order_id=order_id)
    except Order.DoesNotExist:
        return Response(
            {'success': False, 'err': '訂單不存在'},
            status=status.HTTP_404_NOT_FOUND
        )

    ownership_err = _check_order_ownership(order, request)
    if ownership_err:
        return ownership_err

    # 消費者只能「確認收貨、完成訂單」；取消要走 cancel_order（會處理庫存與退款），
    # 其他狀態由廠商出貨流程／平台更新。以前這裡什麼狀態都收，消費者可以把訂單改成任意狀態。
    if order_status != 'completed':
        return Response(
            {'success': False, 'err': '只能將訂單更新為「已完成」'},
            status=status.HTTP_400_BAD_REQUEST
        )

    commission_result = None
    receivable_result = None

    # 「完成訂單」是分潤唯一的觸發點，需要額外驗證，
    # 避免商品送達前、或已取消/退款的訂單被算進分潤。
    if order_status == 'completed':
        if order.order_status == 'cancelled':
            return Response(
                {'success': False, 'err': '此訂單已取消，無法確認完成'},
                status=status.HTTP_400_BAD_REQUEST
            )

        if order.payment_status not in ('paid', 'completed'):
            return Response(
                {'success': False, 'err': '此訂單尚未完成付款，無法確認完成'},
                status=status.HTTP_400_BAD_REQUEST
            )

        if order.shipping_status != 'delivered':
            return Response(
                {'success': False, 'err': '此訂單尚未送達，無法確認完成'},
                status=status.HTTP_400_BAD_REQUEST
            )

        commission_result, receivable_result, changed = _complete_order_with_finance(order)

        # 重新抓一次，讓 response 裡的 completed_at / order_status 是最新資料。
        order.refresh_from_db(fields=['order_status', 'completed_at'])

    response_data = {
        'success': True,
        'Order_id': str(order.order_id),
        'order_status': order.order_status,
        'completed_at': order.completed_at,
    }

    if commission_result:
        response_data['commission'] = commission_result

    if receivable_result:
        response_data['vendor_receivable'] = receivable_result

    return Response(response_data, status=status.HTTP_200_OK)


# ── 取消訂單 ──
@api_view(['POST'])
@permission_classes([AllowAny])
def cancel_order(request):
    """
    消費者取消訂單。

    - 待出貨（unshipped）：廠商還沒開始備貨，直接取消，庫存立刻加回去。
    - 備貨中（preparing）：廠商已經在準備商品，改成 cancel_requested，
      等廠商核准或拒絕；核准後才會真的變成 cancelled、庫存才加回去
      （見 vendor.vendor_order_respond_cancel_request）。
    - 已出貨/已送達：不能取消，要走退貨流程（目前系統還沒有）。
    """
    order_id = request.data.get('order_id') or request.data.get('Order_id')
    user_id = request.data.get('user_id') or request.data.get('User_id')
    guest_id = request.data.get('guest_id') or request.data.get('Guest_id')
    reason = (request.data.get('reason') or '').strip()

    if not order_id:
        return Response(
            {'success': False, 'err': 'order_id 為必填'},
            status=status.HTTP_400_BAD_REQUEST
        )

    if not reason:
        return Response(
            {'success': False, 'err': '請填寫取消原因'},
            status=status.HTTP_400_BAD_REQUEST
        )

    try:
        order = Order.objects.get(order_id=order_id)
    except Order.DoesNotExist:
        return Response(
            {'success': False, 'err': '訂單不存在'},
            status=status.HTTP_404_NOT_FOUND
        )

    ownership_err = _check_order_ownership(order, request)
    if ownership_err:
        return ownership_err

    if order.order_status == 'cancelled':
        return Response(
            {'success': False, 'err': '此訂單已經是取消狀態'},
            status=status.HTTP_400_BAD_REQUEST
        )

    if order.order_status == 'cancel_requested':
        return Response(
            {'success': False, 'err': '取消申請處理中，請等待廠商回覆'},
            status=status.HTTP_400_BAD_REQUEST
        )

    if order.order_status == 'completed':
        return Response(
            {'success': False, 'err': '此訂單已完成，無法取消'},
            status=status.HTTP_400_BAD_REQUEST
        )

    if order.cancel_rejected_at:
        return Response(
            {'success': False, 'err': '賣家已拒絕您的取消申請，無法再次申請取消'},
            status=status.HTTP_400_BAD_REQUEST
        )

    payment_tx = None

    with transaction.atomic():
        if order.shipping_status == 'unshipped':
            order.order_status = 'cancelled'
            order.shipping_status = 'cancelled'
            order.cancel_reason = reason
            order.save(update_fields=['order_status', 'shipping_status', 'cancel_reason'])

            shipment = ShipmentInfo.objects.filter(order=order).first()
            if shipment:
                shipment.shipping_status = 'cancelled'
                shipment.save(update_fields=['shipping_status', 'updated_at'])

            restore_order_stock(order)

            payment_tx = get_order_payment_status(order)
            if payment_tx:
                mark_payment_refund_pending(payment_tx)
        elif order.shipping_status == 'preparing':
            order.order_status = 'cancel_requested'
            order.cancel_reason = reason
            order.save(update_fields=['order_status', 'cancel_reason'])
        else:
            return Response(
                {'success': False, 'err': '訂單已出貨，無法取消'},
                status=status.HTTP_400_BAD_REQUEST
            )

    return Response({
        'success': True,
        'err': '',
        'order_id': str(order.order_id),
        'order_status': order.order_status,
        'shipping_status': order.shipping_status,
        'payment_status': payment_tx.status if payment_tx else None,
    }, status=status.HTTP_200_OK)
