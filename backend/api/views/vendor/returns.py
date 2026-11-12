"""退貨退款與取消訂單（廠商端）"""
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework import status
from django.utils import timezone
from django.db import transaction



from api.views.constants import (
    restore_order_stock,
)
from api.models import (
    OrderItem, ShipmentInfo, ReturnRequest,
)
from api.notifications import create_notification
from payments.services import get_order_payment_status, mark_payment_refund_pending






# ==============================================================================
# 退貨退款：廠商端
# GET  /vendor/return/getlist          列出這個廠商訂單的退貨申請
# POST /vendor/return/review           同意 / 拒絕退貨申請
# POST /vendor/return/confirmReceived  確認收到消費者退回的商品
# POST /vendor/return/processRefund    執行退款（收回分潤/廠商淨額）
# ==============================================================================

def _get_return_request_for_vendor(return_id, vendor_id):
    """
    第一版整張訂單退款只支援單一廠商訂單。

    因此不只是「訂單裡有一項商品屬於此廠商」就算有權限，而是整張訂單
    的所有 OrderItem 都必須屬於目前 vendor_id，避免多廠商訂單中其中一個
    廠商可以替其他廠商的商品一起核准／退款。
    """
    try:
        return_request = ReturnRequest.objects.select_related('order').get(return_id=return_id)
    except ReturnRequest.DoesNotExist:
        return None, Response(
            {"success": False, "err": "找不到此退貨申請"},
            status=status.HTTP_404_NOT_FOUND
        )

    vendor_ids = set(
        OrderItem.objects.filter(order=return_request.order)
        .values_list('product__vendor_id', flat=True)
    )

    if len(vendor_ids) != 1:
        return None, Response(
            {
                "success": False,
                "err": "目前整張訂單退款僅支援單一廠商訂單；此訂單包含多個廠商商品"
            },
            status=status.HTTP_400_BAD_REQUEST
        )

    if str(next(iter(vendor_ids), '')) != str(vendor_id):
        return None, Response(
            {"success": False, "err": "此退貨申請不屬於這個廠商"},
            status=status.HTTP_403_FORBIDDEN
        )

    return return_request, None


@api_view(["GET"])
@permission_classes([AllowAny])
def vendor_return_getlist(request):
    from api.platform_returns import can_confirm_after_auto_cancel, maybe_run_return_deadlines

    # 平台不設排程：有人打開退貨相關頁面時順便處理到期的退貨（節流，見 platform_returns.maybe_run_return_deadlines）
    maybe_run_return_deadlines()

    vendor_id = request.GET.get("vendor_id")
    status_filter = request.GET.get("status")

    if not vendor_id:
        return Response(
            {"success": False, "err": "vendor_id is required"},
            status=status.HTTP_400_BAD_REQUEST
        )

    order_ids = OrderItem.objects.filter(
        product__vendor_id=vendor_id
    ).values_list("order_id", flat=True).distinct()

    returns = ReturnRequest.objects.filter(
        order_id__in=order_ids
    ).select_related("order").order_by("-requested_at")

    if status_filter:
        returns = returns.filter(status=status_filter)

    result = []
    for r in returns:
        result.append({
            "return_id": str(r.return_id),
            "order_id": str(r.order_id),
            "user_id": r.user_id,
            "reason": r.reason,
            "description": r.description,
            "status": r.status,
            "requested_amount": str(r.requested_amount),
            "refunded_amount": str(r.refunded_amount) if r.refunded_amount is not None else None,
            "requested_at": r.requested_at,
            'vendor_note': r.vendor_note,
            'packing_proof_urls': r.packing_proof_urls,
            # 平台處理退貨：宅配（home）寄回廠商倉庫、7-ELEVEN（cvs）寄到廠商選的退貨門市，
            # 兩種都由廠商確認收貨並回報狀況
            'return_method': r.return_method,
            'ecpay_return_order_no': r.ecpay_return_order_no,
            'return_ship_deadline': r.return_ship_deadline,
            'needs_vendor_confirmation': bool(r.return_method) and r.status in ('approved', 'returning'),
            # 退貨送到後的驗收期限（2 個工作天），逾期系統視為商品正常
            'vendor_inspection_deadline': r.vendor_inspection_deadline,
            # 逾期被系統自動取消、但廠商其實收到了：取消後 7 天內仍可確認收貨（黑貓已收件、綠界通知沒送到的情況）
            'can_confirm_after_auto_cancel': (
                bool(r.return_method) and r.status == 'cancelled' and can_confirm_after_auto_cancel(r)
            ),
            'cancelled_by': r.cancelled_by,
            'return_logistics_status_msg': r.return_logistics_status_msg,
            'received_by': r.received_by,
            'received_condition': r.received_condition,
            'received_note': r.received_note,
            'received_photo_urls': r.received_photo_urls or [],
            'returned_at': r.returned_at,
            'refunded_at': r.refunded_at,
        })

    return Response(result, status=status.HTTP_200_OK)


@api_view(['POST'])
@permission_classes([AllowAny])
def vendor_return_review(request):
    """已停用：退貨已改由平台處理：符合鑑賞期的退貨會自動核准，廠商不需要審核"""
    return Response({
        "success": False,
        "err": "退貨已改由平台處理：符合鑑賞期的退貨會自動核准，廠商不需要處理",
    }, status=status.HTTP_410_GONE)


@api_view(["POST"])
@permission_classes([AllowAny])
def vendor_return_confirm_received(request):
    """
    廠商確認收到退貨（宅配由黑貓寄回倉庫、7-ELEVEN 寄到廠商的退貨門市），並回報商品狀況（正常／有問題＋說明、最多 5 張照片網址）。
    這是廠商在退貨流程裡唯一要做的事；退款由平台客服確認後執行。
    """
    from api.platform_returns import ReturnFlowError, record_received

    vendor_id = request.data.get("vendor_id")
    return_id = request.data.get("return_id")
    if not vendor_id or not return_id:
        return Response(
            {"success": False, "err": "vendor_id、return_id 為必填"},
            status=status.HTTP_400_BAD_REQUEST
        )

    return_request, err = _get_return_request_for_vendor(return_id, vendor_id)
    if err:
        return err

    photo_urls = request.data.get("photo_urls") or []
    if not isinstance(photo_urls, list):
        photo_urls = []
    try:
        record_received(
            return_request,
            received_by="vendor",
            condition=request.data.get("condition") or "ok",
            note=request.data.get("note") or "",
            photo_urls=[str(url) for url in photo_urls],
        )
    except ReturnFlowError as error:
        return Response({"success": False, "err": str(error)}, status=status.HTTP_400_BAD_REQUEST)

    return Response({
        "success": True,
        "err": "",
        "return_id": str(return_request.return_id),
        "status": return_request.status,
        "received_condition": return_request.received_condition,
    }, status=status.HTTP_200_OK)


@api_view(["POST"])
@permission_classes([AllowAny])
def vendor_order_respond_cancel_request(request):
    """
    廠商核准或拒絕消費者在「備貨中」狀態發起的取消申請。

    approve=True：訂單正式變成 cancelled，商品庫存加回去。
    approve=False：訂單退回 pending，繼續原本的備貨/出貨流程，庫存不變。
    """
    vendor_id = request.data.get("vendor_id")
    order_id = request.data.get("order_id")
    approve = request.data.get("approve")

    if not vendor_id:
        return Response({
            "success": False,
            "err": "vendor_id is required"
        }, status=status.HTTP_400_BAD_REQUEST)

    if not order_id:
        return Response({
            "success": False,
            "err": "order_id is required"
        }, status=status.HTTP_400_BAD_REQUEST)

    if approve is None:
        return Response({
            "success": False,
            "err": "approve is required"
        }, status=status.HTTP_400_BAD_REQUEST)

    order_items = OrderItem.objects.filter(
        order_id=order_id,
        product__vendor_id=vendor_id
    ).select_related("order", "product")

    if not order_items.exists():
        return Response({
            "success": False,
            "err": "Order not found or does not belong to this vendor"
        }, status=status.HTTP_404_NOT_FOUND)

    order = order_items[0].order

    if order.order_status != "cancel_requested":
        return Response({
            "success": False,
            "err": "此訂單目前沒有待處理的取消申請"
        }, status=status.HTTP_400_BAD_REQUEST)

    payment_tx = None

    with transaction.atomic():
        if approve:
            order.order_status = "cancelled"
            order.shipping_status = "cancelled"
            order.save(update_fields=["order_status", "shipping_status"])

            shipment = ShipmentInfo.objects.filter(order=order).first()
            if shipment:
                shipment.shipping_status = "cancelled"
                shipment.save(update_fields=["shipping_status", "updated_at"])

            restore_order_stock(order)

            payment_tx = get_order_payment_status(order)
            if payment_tx:
                mark_payment_refund_pending(payment_tx)
        else:
            order.order_status = "pending"
            order.cancel_rejected_at = timezone.now()
            order.save(update_fields=["order_status", "cancel_rejected_at"])

    create_notification(
        user=order.user,
        category="order",
        title="取消申請已核准" if approve else "取消申請被拒絕",
        body=(
            "您的取消訂單申請已核准，訂單已取消。"
            if approve
            else "您的取消訂單申請已被廠商拒絕，訂單將繼續處理。"
        ),
        reference_type="order",
        reference_id=order.order_id,
    )

    return Response({
        "success": True,
        "err": "",
        "order_id": str(order.order_id),
        "order_status": order.order_status,
        "shipping_status": order.shipping_status,
        "cancel_rejected": bool(order.cancel_rejected_at),
        "payment_status": payment_tx.status if payment_tx else None,
    }, status=status.HTTP_200_OK)


@api_view(["POST"])
@permission_classes([AllowAny])
def vendor_return_process_refund(request):
    """已停用：退貨已改由平台處理：退款由平台客服執行，廠商不需要處理"""
    return Response({
        "success": False,
        "err": "退貨已改由平台處理：退款由平台客服執行，廠商不需要處理",
    }, status=status.HTTP_410_GONE)


@api_view(["POST"])
@permission_classes([AllowAny])
def vendor_return_raise_dispute(request):
    """已停用：商品有問題請在「確認收到退貨」時選擇「商品有問題」並說明，平台客服會依說明判斷"""
    return Response({
        "success": False,
        "err": "商品有問題請在「確認收到退貨」時選擇「商品有問題」並說明，平台客服會依說明判斷",
    }, status=status.HTTP_410_GONE)


@api_view(["POST"])
@permission_classes([AllowAny])
def vendor_order_upload_invoice(request):
    """已停用：銷售發票已改由平台開立給消費者，廠商不需要上傳發票"""
    return Response({
        "success": False,
        "err": "銷售發票已改由平台開立給消費者，廠商不需要上傳發票",
    }, status=status.HTTP_410_GONE)
