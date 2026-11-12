"""退貨：申請、上傳打包證明、查看、取消、提出爭議、上傳圖片"""
from decimal import Decimal, ROUND_HALF_UP
from django.core.exceptions import ValidationError as DjangoValidationError
from datetime import timedelta

from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework import status
from django.utils import timezone
from api.error_messages import internal_error_message
from api.r2_storage import upload_image_to_r2
from api.models import Product, Order, OrderItem, ReturnRequest
from ..constants import is_return_window_open, has_unresolved_return_request, RETURN_REQUEST_WINDOW_DAYS
from api.auth_tokens import current_user_id


# ==============================================================================
# 退貨退款：消費者端
# POST /consumer/order/return/create    申請退貨退款
# GET  /consumer/order/return/list      查看自己的退貨申請
# POST /consumer/order/return/dispute   廠商拒絕後提出爭議，交給 Admin 判定
# ==============================================================================

def _check_order_ownership(order, request):
    """
    訂單一定是登入會員下的（create_order 要求 User_id），所以一律用登入 token 的使用者
    （AuthTokenMiddleware 設的 current_user_id(request)）比對訂單買家，回傳 None 代表通過。
    以前比對參數裡的 User_id／Guest_id，兩個都不帶就會直接放行。
    """
    if not current_user_id(request) or str(order.user_id) != str(current_user_id(request)):
        return Response(
            {'success': False, 'err': '無權限操作此訂單'},
            status=status.HTTP_403_FORBIDDEN
        )
    return None


@api_view(['POST'])
@permission_classes([AllowAny])
def create_return_request(request):
    """
    建立整張訂單退貨退款申請。

    第一版只支援：
    - 整張訂單全額退貨退款
    - 單一廠商訂單

    requested_amount 不接受前端指定，永遠由後端使用 Order.total_amount，
    避免前端竄改退款金額，也避免目前尚未完成的部分退款／跨廠商拆帳邏輯。
    """
    order_id = request.data.get('Order_id')
    user_id = request.data.get('User_id')
    guest_id = request.data.get('Guest_id')
    reason = request.data.get('reason')
    description = request.data.get('description', '')
    order_item_id = request.data.get('Order_item_id')  # 選填：有帶代表是單品項部分退貨
    return_quantity = request.data.get('quantity')  # 只在有帶 Order_item_id 時使用

    if not order_id or not reason:
        return Response(
            {'success': False, 'err': 'Order_id 和 reason 為必填'},
            status=status.HTTP_400_BAD_REQUEST
        )

    if order_item_id and not return_quantity:
        return Response(
            {'success': False, 'err': '指定 Order_item_id 時，quantity 為必填'},
            status=status.HTTP_400_BAD_REQUEST
        )

    valid_reasons = dict(ReturnRequest.REASON_CHOICES)
    if reason not in valid_reasons:
        return Response(
            {'success': False, 'err': f'reason 必須是以下其中之一：{", ".join(valid_reasons.keys())}'},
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
            {'success': False, 'err': '此訂單已取消，無法申請退貨'},
            status=status.HTTP_400_BAD_REQUEST
        )

    if order.payment_status == 'refunded':
        return Response(
            {'success': False, 'err': '此訂單已完成退款，無法再次申請退貨'},
            status=status.HTTP_400_BAD_REQUEST
        )

    # 單一廠商限制只適用整張訂單退款；單品項部分退貨不受此限（本來就只針對一個品項）。
    if not order_item_id:
        vendor_ids = set(
            OrderItem.objects.filter(order=order)
            .values_list('product__vendor_id', flat=True)
        )
        if len(vendor_ids) != 1:
            return Response(
                {
                    'success': False,
                    'err': '目前整張訂單退貨退款僅支援單一廠商訂單；此訂單包含多個廠商商品，暫無法線上申請'
                },
                status=status.HTTP_400_BAD_REQUEST
            )

        # 廠商可為個別商品標記「不適用七天鑑賞期退貨」（依消保法法定例外原因）；
        # 只要這張訂單裡有任何一個商品不可退，就不能整張退，強制消費者改用
        # 單品項退貨（那樣只要選到的那個商品本身可退就行，不受這張訂單其他商品影響）。
        non_returnable_products = (
            OrderItem.objects.filter(order=order, product__is_returnable=False)
            .select_related('product')
        )
        if non_returnable_products.exists():
            names = '、'.join(item.product.product_name for item in non_returnable_products)
            return Response(
                {
                    'success': False,
                    'err': f'此訂單包含不適用七天鑑賞期退貨的商品（{names}），無法整張退貨，請改為選擇單一商品申請退貨'
                },
                status=status.HTTP_400_BAD_REQUEST
            )
    else:
        # 單品項退貨：只要檢查這個被選中的品項本身能不能退。
        try:
            target_item = OrderItem.objects.select_related('product').get(
                order_item_id=order_item_id, order=order
            )
        except OrderItem.DoesNotExist:
            return Response(
                {'success': False, 'err': '找不到對應的訂單品項'},
                status=status.HTTP_404_NOT_FOUND
            )
        if target_item.product and not target_item.product.is_returnable:
            reason_label = dict(Product.NON_RETURNABLE_REASON_CHOICES).get(
                target_item.product.non_returnable_reason, ''
            )
            return Response(
                {
                    'success': False,
                    'err': f'此商品不適用七天鑑賞期退貨（原因：{reason_label}）'
                },
                status=status.HTTP_400_BAD_REQUEST
            )

    # 退貨期限用 delivered_at 起算，不看消費者有沒有點過「確認收貨」。
    if not order.delivered_at:
        return Response(
            {'success': False, 'err': '此訂單尚未送達，無法申請退貨'},
            status=status.HTTP_400_BAD_REQUEST
        )

    if not is_return_window_open(order):
        deadline = order.delivered_at + timedelta(days=RETURN_REQUEST_WINDOW_DAYS)
        return Response(
            {'success': False, 'err': f'退貨期限已於 {deadline.isoformat()} 截止'},
            status=status.HTTP_400_BAD_REQUEST
        )

    if has_unresolved_return_request(order):
        return Response(
            {'success': False, 'err': '此訂單已有一筆退貨申請正在處理中'},
            status=status.HTTP_400_BAD_REQUEST
        )

    # 已經退款完成的單品項退貨：整張退貨會把已退過的部分再退一次，所以只能繼續用單品項退貨；
    # 單品項退貨的件數上限要扣掉這個品項已經退款的件數。
    refunded_item_returns = ReturnRequest.objects.filter(
        order=order, status='refunded', order_item__isnull=False,
    )
    if not order_item_id and refunded_item_returns.exists():
        return Response(
            {'success': False, 'err': '此訂單已有商品退款完成，無法整張退貨，請改為選擇單一商品申請退貨'},
            status=status.HTTP_400_BAD_REQUEST
        )

    # 退款金額完全由後端計算，不接受前端指定，避免竄改。
    refund_scope = 'full_order'
    order_item_obj = None
    final_quantity = None

    if order_item_id:
        # 單品項部分退貨：退款金額 = 該品項實付小計（已扣優惠碼折扣）÷ 件數 × 退貨數量。
        # 運費不退：只有整張訂單退貨才連運費一起退。
        refund_scope = 'partial_item'

        try:
            order_item_obj = OrderItem.objects.get(order_item_id=order_item_id, order=order)
        except OrderItem.DoesNotExist:
            return Response(
                {'success': False, 'err': '找不到對應的訂單品項'},
                status=status.HTTP_404_NOT_FOUND
            )

        try:
            final_quantity = int(return_quantity)
        except (TypeError, ValueError):
            return Response(
                {'success': False, 'err': 'quantity 必須是正整數'},
                status=status.HTTP_400_BAD_REQUEST
            )

        already_refunded_quantity = sum(
            r.quantity or order_item_obj.quantity
            for r in refunded_item_returns.filter(order_item=order_item_obj)
        )
        returnable_quantity = max(0, order_item_obj.quantity - already_refunded_quantity)
        if returnable_quantity == 0:
            return Response(
                {'success': False, 'err': '此商品已全部退款完成，無法再申請退貨'},
                status=status.HTTP_400_BAD_REQUEST
            )

        if final_quantity <= 0 or final_quantity > returnable_quantity:
            refunded_hint = f'（已退款 {already_refunded_quantity} 件）' if already_refunded_quantity else ''
            return Response(
                {'success': False, 'err': f'退貨數量必須介於 1 到 {returnable_quantity} 之間{refunded_hint}'},
                status=status.HTTP_400_BAD_REQUEST
            )

        # OrderItem.subtotal 是建立訂單時已經扣掉優惠碼折扣的實付小計（unit_price 是原價）。
        # 退到最後一件時用「實付小計 − 之前已退金額」，避免分次退貨的四捨五入誤差累積成多退或少退。
        item_paid_subtotal = Decimal(str(order_item_obj.subtotal))
        if final_quantity == returnable_quantity:
            already_refunded_amount = sum(
                (Decimal(str(r.refunded_amount if r.refunded_amount is not None else r.requested_amount))
                 for r in refunded_item_returns.filter(order_item=order_item_obj)),
                Decimal('0.00'),
            )
            final_amount = (item_paid_subtotal - already_refunded_amount).quantize(
                Decimal('0.01'), rounding=ROUND_HALF_UP
            )
        else:
            final_amount = (item_paid_subtotal * final_quantity / order_item_obj.quantity).quantize(
                Decimal('0.01'), rounding=ROUND_HALF_UP
            )

        if final_amount < 0:
            final_amount = Decimal('0.00')
    else:
        # 整張訂單全額退款
        final_amount = Decimal(str(order.total_amount))

    if final_amount <= 0 and refund_scope == 'full_order':
        return Response(
            {'success': False, 'err': '訂單總金額異常，無法申請退款'},
            status=status.HTTP_400_BAD_REQUEST
        )

    return_request = ReturnRequest.objects.create(
        order=order,
        user_id=order.user_id,
        order_item=order_item_obj,
        quantity=final_quantity,
        reason=reason,
        description=description,
        requested_amount=final_amount,
        status='requested',
    )

    # 平台處理退貨：能走到這裡代表已經通過鑑賞期與「商品可退貨」的檢查，直接核准，
    # 並依原訂單的運送方式建立逆物流（宅配寄回廠商倉庫、7-ELEVEN 交貨便寄到廠商的退貨門市）。
    # 逆物流建立失敗不影響退貨申請成立，錯誤會記下來，平台客服可以重試。
    from api.platform_returns import return_vendor, start_return_logistics

    return_request.status = 'approved'
    return_request.approved_at = timezone.now()
    return_request.save(update_fields=['status', 'approved_at'])
    start_return_logistics(return_request)
    return_request.refresh_from_db()

    auto_return_info = {
        'return_method': return_request.return_method,
        'ecpay_return_trade_no': return_request.ecpay_return_trade_no,
        'ecpay_return_order_no': return_request.ecpay_return_order_no,
        'return_cvs_validation_no': return_request.return_cvs_validation_no,
        'return_ship_deadline': return_request.return_ship_deadline,
        'logistics_error': return_request.return_logistics_error,
    }

    # 通知廠商：退貨會直接回到廠商手上（宅配寄到倉庫、7-ELEVEN 寄到廠商選的退貨門市），
    # 收到後要確認商品狀況。通知失敗不影響退貨申請。
    try:
        from api.notifications import create_notification
        vendor_obj = return_vendor(return_request)
        if vendor_obj:
            if return_request.return_method == 'home':
                notify_body = (
                    f'訂單 {order.order_id} 申請退貨（原因：{valid_reasons.get(reason, reason)}），'
                    f'黑貓會把商品直接寄回貴公司倉庫，收到後請到「訂單管理」確認收貨並回報商品狀況。'
                )
            else:
                notify_body = (
                    f'訂單 {order.order_id} 申請退貨（原因：{valid_reasons.get(reason, reason)}），'
                    f'消費者會用 7-ELEVEN 交貨便寄到貴公司設定的退貨門市'
                    f'（{vendor_obj.return_store_name or "退貨門市"}），到店後請在期限內取件，'
                    f'並到「訂單管理」確認收貨、回報商品狀況。'
                )
            create_notification(
                vendor=vendor_obj,
                category='return',
                title='有新的退貨（已自動核准）',
                body=notify_body,
                reference_type='vendor_return',
                reference_id=str(return_request.return_id),
            )
    except Exception:
        pass
    return Response({
        'success': True,
        'err': '',
        'return_id': str(return_request.return_id),
        'status': return_request.status,
        'refund_scope': refund_scope,
        'requested_amount': str(return_request.requested_amount),
        'auto_return': auto_return_info,
    }, status=status.HTTP_201_CREATED)


@api_view(['POST'])
@permission_classes([AllowAny])
def upload_return_packing_proof(request):
    """
    消費者在寄出退貨商品前，上傳打包過程的照片/影片證明
    （外觀完好、配件齊全、緩衝材包好），1~5 張。

    只有申請還在 requested 或 approved 階段（商品還沒真的寄出、
    廠商也還沒收到）能補打包證明；一旦進入 returning 之後的狀態
    就不再開放上傳，避免爭議發生後回頭補造證據。
    """
    return_id = request.data.get('Return_id')
    user_id = request.data.get('User_id')
    guest_id = request.data.get('Guest_id')
    photo_urls = request.data.get('photo_urls', [])

    if not return_id:
        return Response(
            {'success': False, 'err': 'Return_id 為必填'},
            status=status.HTTP_400_BAD_REQUEST
        )

    if not isinstance(photo_urls, list) or not (1 <= len(photo_urls) <= 5):
        return Response(
            {'success': False, 'err': 'photo_urls 需為 1~5 張照片/影片的網址陣列'},
            status=status.HTTP_400_BAD_REQUEST
        )

    try:
        return_request = ReturnRequest.objects.select_related('order').get(return_id=return_id)
    except ReturnRequest.DoesNotExist:
        return Response(
            {'success': False, 'err': '找不到此退貨申請'},
            status=status.HTTP_404_NOT_FOUND
        )

    ownership_err = _check_order_ownership(return_request.order, request)
    if ownership_err:
        return ownership_err

    if return_request.status not in ('requested', 'approved'):
        return Response(
            {'success': False, 'err': f'此退貨申請目前狀態是「{return_request.status}」，無法再上傳打包證明'},
            status=status.HTTP_400_BAD_REQUEST
        )

    return_request.packing_proof_urls = photo_urls
    return_request.packing_proof_uploaded_at = timezone.now()
    return_request.save(update_fields=['packing_proof_urls', 'packing_proof_uploaded_at'])

    return Response({
        'success': True,
        'err': '',
        'return_id': str(return_request.return_id),
        'packing_proof_urls': return_request.packing_proof_urls,
    }, status=status.HTTP_200_OK)


@api_view(['GET'])
@permission_classes([AllowAny])
def get_return_requests(request):
    # 平台不設排程：有人打開退貨相關頁面時順便處理到期的退貨（節流，見 platform_returns.maybe_run_return_deadlines）
    from api.platform_returns import maybe_run_return_deadlines
    maybe_run_return_deadlines()

    order_id = request.query_params.get('Order_id')
    user_id = request.query_params.get('User_id')
    guest_id = request.query_params.get('Guest_id')

    # 一律只看登入者自己訂單的退貨（以前只帶 Guest_id 就能依流水號查別人的退貨）
    returns = (
        ReturnRequest.objects.filter(order__user_id=current_user_id(request))
        .select_related('order').order_by('-requested_at')
    )

    if order_id:
        returns = returns.filter(order_id=order_id)
    if user_id:
        returns = returns.filter(order__user_id=user_id)
    if guest_id:
        returns = returns.filter(order__guest_id=guest_id)

    result = []
    for r in returns:
        result.append({
            'return_id': str(r.return_id),
            'order_id': str(r.order_id),
            'reason': r.reason,
            'description': r.description,
            'status': r.status,
            'requested_amount': str(r.requested_amount),
            'refunded_amount': str(r.refunded_amount) if r.refunded_amount is not None else None,
            'vendor_note': r.vendor_note,
            'admin_note': r.admin_note,
            # 平台處理退貨：寄回方式（home 黑貓到府收件寄回廠商、cvs 7-ELEVEN 交貨便寄到廠商門市）與物流資訊
            'return_method': r.return_method,
            'ecpay_return_trade_no': r.ecpay_return_trade_no,
            'ecpay_return_order_no': r.ecpay_return_order_no,
            'return_cvs_validation_no': r.return_cvs_validation_no,
            'return_ship_deadline': r.return_ship_deadline,
            'return_logistics_error': r.return_logistics_error,
            'received_condition': r.received_condition,
            'refund_method': r.refund_method,
            'invoice_allowance_no': r.invoice_allowance_no,
            'requested_at': r.requested_at,
            'approved_at': r.approved_at,
            'rejected_at': r.rejected_at,
            'returned_at': r.returned_at,
            'refunded_at': r.refunded_at,
            'cancelled_at': r.cancelled_at,
            'cancelled_by': r.cancelled_by,
            'cancel_reason': r.cancel_reason,
        })

    return Response(result, status=status.HTTP_200_OK)


@api_view(['POST'])
@permission_classes([AllowAny])
def cancel_return_request(request):
    """
    消費者取消還沒寄出的退貨申請（status 還在 requested/approved）。
    取消後這筆不再算處理中，鑑賞期內可以重新申請；已寄出後就不能取消，要聯絡客服。
    """
    from api.platform_returns import ReturnFlowError, cancel_return

    return_id = request.data.get('Return_id')
    user_id = request.data.get('User_id')
    guest_id = request.data.get('Guest_id')

    if not return_id:
        return Response(
            {'success': False, 'err': 'Return_id 為必填'},
            status=status.HTTP_400_BAD_REQUEST
        )

    try:
        return_request = ReturnRequest.objects.select_related('order').get(return_id=return_id)
    except (ReturnRequest.DoesNotExist, ValueError, DjangoValidationError):
        return Response(
            {'success': False, 'err': '找不到此退貨申請'},
            status=status.HTTP_404_NOT_FOUND
        )

    ownership_err = _check_order_ownership(return_request.order, request)
    if ownership_err:
        return ownership_err

    try:
        return_request = cancel_return(
            return_request.return_id, cancelled_by='consumer', reason=request.data.get('reason') or '',
        )
    except ReturnFlowError as error:
        return Response({'success': False, 'err': str(error)}, status=status.HTTP_400_BAD_REQUEST)

    return Response({
        'success': True,
        'err': '',
        'return_id': str(return_request.return_id),
        'status': return_request.status,
    }, status=status.HTTP_200_OK)


@api_view(['POST'])
@permission_classes([AllowAny])
def dispute_return_request(request):
    """舊流程（廠商拒絕退貨 → 消費者提爭議）已停用，保留 URL 回 410。"""
    # 平台處理退貨後，消費者不會再遇到「廠商拒絕退貨」；對退貨結果有疑問請透過客服聊天室聯繫平台客服。
    return Response(
        {'success': False, 'err': '退貨已改由平台處理，對結果有疑問請透過客服聊天室聯繫平台客服'},
        status=status.HTTP_410_GONE,
    )


@api_view(['POST'])
@permission_classes([AllowAny])
def consumer_upload_image(request):
    """
    消費者上傳圖片（目前用於退貨打包證明），存到 R2，回傳圖片網址。
    URL: /consumer/upload-image
    """
    file_obj = request.FILES.get('image')

    if not file_obj:
        return Response({
            "success": False,
            "err": "請提供圖片檔案（欄位名稱：image）"
        }, status=status.HTTP_400_BAD_REQUEST)

    try:
        image_url = upload_image_to_r2(file_obj, file_obj.name)
        return Response({
            "success": True,
            "image_url": image_url
        }, status=status.HTTP_200_OK)
    except Exception:
        return Response({
            "success": False,
            "err": internal_error_message("圖片上傳失敗")
        }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
