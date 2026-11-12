"""平台客服：退貨處理、逾期未取貨、客服工作台、退貨爭議判定"""
from decimal import Decimal

from django.utils import timezone
from django.db import transaction

from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework import status

from api.error_messages import internal_error_message
from api.models import (
    Order,
    AdminAuditLogs,
    OrderItem,
    UnclaimedPackage,
    ReturnRequest,
)
from ._roles import FINANCE_ADMIN_ROLES, SUPPORT_ADMIN_ROLES, admin_role_required, require_admin_role
from .earnings import reverse_earning_and_vendor_income_for_return




# ==============================================================================
# 平台客服：退貨處理（流程見 api/platform_returns.py）
# GET  /platform/returns                    退貨列表（status、method 篩選）
# POST /platform/returns/receive            7-ELEVEN 退貨寄回平台門市：確認收貨並回報狀況
# POST /platform/returns/refund             確認退款（帳務＋手續費＋綠界退刷／待人工退款）
# POST /platform/returns/manual-refunded    人工退款完成後回填綠界退款單號
# POST /platform/returns/reject             商品有問題、不予退款
# POST /platform/returns/retry-logistics    重新建立逆物流
# GET  /platform/support/dashboard          客服工作台
# POST /platform/orders/invoice/retry       重開銷售發票（客服、財務）
# POST /platform/vendor/fee-invoice/retry   重開手續費發票（財務）
# ==============================================================================

RETURN_STATUS_LABELS = dict(ReturnRequest.STATUS_CHOICES)


def _serialize_platform_return(r):
    from api.platform_returns import return_vendor
    vendor = return_vendor(r)
    order = r.order
    item_rows = (
        [r.order_item] if r.order_item_id
        else list(order.items.select_related('product').all())
    )
    return {
        'return_id': str(r.return_id),
        'order_id': str(r.order_id),
        'status': r.status,
        'status_label': RETURN_STATUS_LABELS.get(r.status, r.status),
        'reason': r.reason,
        'reason_label': dict(ReturnRequest.REASON_CHOICES).get(r.reason, r.reason),
        'description': r.description,
        'consumer_name': (order.user.display_name or order.user.name) if order.user else '',
        'consumer_email': order.user.email if order.user else '',
        'vendor_id': vendor.vendor_id if vendor else '',
        'vendor_name': vendor.company_name if vendor else '',
        'items': [
            {
                'product_name': item.product.product_name if item.product else '',
                'option_name': item.option_name,
                'quantity': (r.quantity if r.order_item_id else item.quantity) or 0,
                'subtotal': float(item.subtotal or 0),
            }
            for item in item_rows
        ],
        'requested_amount': float(r.requested_amount),
        'refunded_amount': float(r.refunded_amount) if r.refunded_amount is not None else None,
        'return_method': r.return_method,
        'ecpay_return_trade_no': r.ecpay_return_trade_no,
        'ecpay_return_order_no': r.ecpay_return_order_no,
        'return_cvs_validation_no': r.return_cvs_validation_no,
        'return_logistics_error': r.return_logistics_error,
        'return_logistics_status': r.return_logistics_status,
        'return_logistics_status_msg': r.return_logistics_status_msg,
        'vendor_inspection_deadline': r.vendor_inspection_deadline,
        'packing_proof_urls': r.packing_proof_urls,
        'received_by': r.received_by,
        'received_condition': r.received_condition,
        'received_note': r.received_note,
        'received_photo_urls': r.received_photo_urls,
        'cancelled_at': r.cancelled_at,
        'cancelled_by': r.cancelled_by,
        'cancel_reason': r.cancel_reason,
        'refund_method': r.refund_method,
        'refund_error': r.refund_error,
        'ecpay_refund_trade_no': r.ecpay_refund_trade_no,
        'invoice_number': order.invoice_number,
        'invoice_allowance_no': r.invoice_allowance_no,
        'invoice_allowance_error': r.invoice_allowance_error,
        'admin_note': r.admin_note,
        'requested_at': r.requested_at,
        'returned_at': r.returned_at,
        'refunded_at': r.refunded_at,
    }


def _filter_orders_by_keyword(queryset, q, prefix=''):
    """
    平台後台搜尋：比對訂單編號、消費者姓名／Email／手機、收件人姓名／手機。
    訂單管理、退貨處理、發票開立失敗共用；prefix 是從 queryset 走到 Order 的路徑（例如退貨是 'order__'）。
    """
    from django.db.models import CharField, Q
    from django.db.models.functions import Cast

    q = (q or '').strip()
    if not q:
        return queryset, None
    condition = (
        Q(search_order_id_text__icontains=q.replace('-', '')) | Q(search_order_id_text__icontains=q)
        | Q(**{f'{prefix}user__name__icontains': q}) | Q(**{f'{prefix}user__display_name__icontains': q})
        | Q(**{f'{prefix}user__email__icontains': q}) | Q(**{f'{prefix}user__phone__icontains': q})
        | Q(**{f'{prefix}address__recipient_name__icontains': q}) | Q(**{f'{prefix}address__phone__icontains': q})
    )
    return queryset.annotate(search_order_id_text=Cast(f'{prefix}order_id', CharField())), condition


@api_view(['GET'])
@permission_classes([AllowAny])
@admin_role_required(SUPPORT_ADMIN_ROLES)
def admin_list_returns(request):
    # 平台不設排程：有人打開退貨相關頁面時順便處理到期的退貨（節流，見 platform_returns.maybe_run_return_deadlines）
    from api.platform_returns import maybe_run_return_deadlines
    maybe_run_return_deadlines()

    returns = (
        ReturnRequest.objects
        .select_related('order__user', 'order_item__product')
        .order_by('-requested_at')
    )
    status_filter = request.query_params.get('status')
    if status_filter:
        returns = returns.filter(status__in=status_filter.split(','))
    method = request.query_params.get('method')
    if method:
        returns = returns.filter(return_method=method)
    # 廠商收貨回報的商品狀況（ok／problem），客服工作台的「廠商回報商品有問題」用
    condition = request.query_params.get('condition')
    if condition:
        returns = returns.filter(received_condition=condition)
    # 關鍵字：跟訂單管理同一套比對，再加上退貨單號、商品名稱、逆物流單號
    returns, keyword_condition = _filter_orders_by_keyword(returns, request.query_params.get('q'), prefix='order__')
    if keyword_condition is not None:
        from django.db.models import CharField, Q
        from django.db.models.functions import Cast

        q = request.query_params.get('q').strip()
        returns = returns.annotate(search_return_id_text=Cast('return_id', CharField())).filter(
            keyword_condition
            | Q(search_return_id_text__icontains=q)
            | Q(order_item__product__product_name__icontains=q)
            | Q(ecpay_return_order_no__icontains=q)
            | Q(ecpay_return_trade_no__icontains=q)
            | Q(return_logistics_id__icontains=q)
        ).distinct()
    return Response({
        'success': True,
        'err': '',
        'returns': [_serialize_platform_return(r) for r in returns[:300]],
    }, status=status.HTTP_200_OK)


# ==============================================================================
# 買家逾期未取貨（見 api/unclaimed_packages.py）：列表、手動登記／刪除、已付款訂單退款
# ==============================================================================

@api_view(['GET'])
@permission_classes([AllowAny])
@admin_role_required(SUPPORT_ADMIN_ROLES)
def admin_list_unclaimed(request):
    """
    未取貨紀錄列表。參數：refund_status（none／refunding／refunded，可省略）、
    q（訂單編號、買家姓名／Email／手機，同訂單管理的搜尋）。
    每筆附上買家目前是否被限制超商取貨／貨到付款。
    """
    from api.unclaimed_packages import buyer_restrictions, serialize_record

    records = UnclaimedPackage.objects.select_related('order__user', 'recorded_by').order_by('-unclaimed_at')
    refund_status = request.query_params.get('refund_status')
    if refund_status:
        records = records.filter(refund_status=refund_status)
    records, keyword_condition = _filter_orders_by_keyword(records, request.query_params.get('q'), prefix='order__')
    if keyword_condition is not None:
        records = records.filter(keyword_condition).distinct()

    records = list(records[:300])
    restrictions = {user_id: buyer_restrictions(user_id) for user_id in {r.user_id for r in records}}
    result = []
    for record in records:
        data = serialize_record(record)
        buyer = restrictions.get(record.user_id) or {}
        data['buyer_cvs_pickup_restricted_until'] = (buyer.get('cvs_pickup') or {}).get('until')
        data['buyer_cod_restricted_until'] = (buyer.get('cod') or {}).get('until')
        result.append(data)
    return Response({'success': True, 'err': '', 'records': result}, status=status.HTTP_200_OK)


def _unclaimed_action(request, handler):
    """未取貨操作共用：權限、把流程錯誤轉成 400、回傳更新後的紀錄。"""
    from api.unclaimed_packages import UnclaimedFlowError, serialize_record

    admin_obj, err = require_admin_role(request, SUPPORT_ADMIN_ROLES, source='data')
    if err:
        return err
    try:
        record, message = handler(admin_obj)
    except UnclaimedPackage.DoesNotExist:
        return Response({'success': False, 'err': '找不到這筆未取紀錄'}, status=status.HTTP_404_NOT_FOUND)
    except UnclaimedFlowError as error:
        return Response({'success': False, 'err': str(error)}, status=status.HTTP_400_BAD_REQUEST)
    return Response({
        'success': True, 'err': '', 'message': message or '',
        'record': serialize_record(record) if record else None,
    }, status=status.HTTP_200_OK)


@api_view(['POST'])
@permission_classes([AllowAny])
def admin_unclaimed_create(request):
    """手動登記：order_id、note（必填）、unclaimed_date（YYYY-MM-DD，可省略＝今天）"""
    from datetime import datetime
    from api.unclaimed_packages import UnclaimedFlowError, add_manual_record

    def handler(admin_obj):
        when = None
        raw_date = (request.data.get('unclaimed_date') or '').strip()
        if raw_date:
            try:
                day = datetime.strptime(raw_date, '%Y-%m-%d')
            except ValueError:
                raise UnclaimedFlowError('不成立日格式不正確')
            when = timezone.make_aware(day.replace(hour=12))
            if when > timezone.now():
                raise UnclaimedFlowError('不成立日不能是未來的日期')
        record = add_manual_record(request.data.get('order_id'), admin_obj, request.data.get('note'), when=when)
        return record, '已登記未取紀錄'

    return _unclaimed_action(request, handler)


@api_view(['POST'])
@permission_classes([AllowAny])
def admin_unclaimed_delete(request):
    """刪除登記錯誤的未取紀錄：record_id、reason（必填）"""
    from api.unclaimed_packages import delete_record

    def handler(admin_obj):
        delete_record(request.data.get('record_id'), admin_obj, request.data.get('reason'))
        return None, '已刪除未取紀錄'

    return _unclaimed_action(request, handler)


@api_view(['POST'])
@permission_classes([AllowAny])
def admin_unclaimed_refund(request):
    """已付款未取訂單退款（扣去程運費，退回運費記廠商扣款）：record_id"""
    from api.unclaimed_packages import refund_unclaimed

    return _unclaimed_action(request, lambda admin_obj: refund_unclaimed(request.data.get('record_id'), admin_obj))


@api_view(['POST'])
@permission_classes([AllowAny])
def admin_unclaimed_manual_refunded(request):
    """人工退款完成後回填：record_id、ecpay_refund_trade_no"""
    from api.unclaimed_packages import mark_refunded_manually

    return _unclaimed_action(request, lambda admin_obj: (
        mark_refunded_manually(request.data.get('record_id'), admin_obj, request.data.get('ecpay_refund_trade_no')),
        '退款已完成',
    ))


def _return_action(request, handler):
    """退貨操作共用：權限、找資料、把流程錯誤轉成 400。"""
    from api.platform_returns import ReturnFlowError

    admin_obj, err = require_admin_role(request, SUPPORT_ADMIN_ROLES, source='data')
    if err:
        return err
    return_id = request.data.get('return_id')
    if not return_id or not ReturnRequest.objects.filter(return_id=return_id).exists():
        return Response({'success': False, 'err': '找不到這筆退貨'}, status=status.HTTP_404_NOT_FOUND)
    try:
        payload = handler(admin_obj, return_id) or {}
    except ReturnFlowError as error:
        return Response({'success': False, 'err': str(error)}, status=status.HTTP_400_BAD_REQUEST)
    return_request = ReturnRequest.objects.select_related('order__user', 'order_item__product').get(return_id=return_id)
    return Response({
        'success': True, 'err': '',
        'return': _serialize_platform_return(return_request),
        **payload,
    }, status=status.HTTP_200_OK)


@api_view(['POST'])
@permission_classes([AllowAny])
def admin_return_refund(request):
    from api.platform_returns import execute_refund

    def handler(admin_obj, return_id):
        _return_request, message = execute_refund(return_id, admin_obj)
        return {'message': message}
    return _return_action(request, handler)


@api_view(['POST'])
@permission_classes([AllowAny])
def admin_return_manual_refunded(request):
    from api.platform_returns import mark_refunded_manually

    def handler(admin_obj, return_id):
        mark_refunded_manually(return_id, admin_obj, request.data.get('ecpay_refund_trade_no'))
    return _return_action(request, handler)


@api_view(['POST'])
@permission_classes([AllowAny])
def admin_return_reject(request):
    from api.platform_returns import reject_return

    def handler(admin_obj, return_id):
        reject_return(return_id, admin_obj, request.data.get('note'))
    return _return_action(request, handler)


@api_view(['POST'])
@permission_classes([AllowAny])
def admin_return_retry_logistics(request):
    from api.platform_returns import ReturnFlowError, start_return_logistics

    def handler(admin_obj, return_id):
        return_request = ReturnRequest.objects.select_related('order').get(return_id=return_id)
        if return_request.status not in ('approved',):
            raise ReturnFlowError('只有還沒寄出的退貨可以重新建立逆物流')
        start_return_logistics(return_request)
        return_request.refresh_from_db()
        if return_request.return_logistics_error:
            raise ReturnFlowError(f'逆物流仍建立失敗：{return_request.return_logistics_error}')
    return _return_action(request, handler)


@api_view(['GET'])
@permission_classes([AllowAny])
@admin_role_required(SUPPORT_ADMIN_ROLES)
def admin_support_dashboard(request):
    # 平台不設排程：有人打開退貨相關頁面時順便處理到期的退貨（節流，見 platform_returns.maybe_run_return_deadlines）
    from api.platform_returns import maybe_run_return_deadlines
    maybe_run_return_deadlines()

    from api.models import SupportMessage

    returns = ReturnRequest.objects.all()
    return Response({
        'success': True,
        'err': '',
        'counts': {
            # 已收到退貨（廠商或客服回報過狀況），等客服確認退款
            'awaiting_refund': returns.filter(status='received').count(),
            # 其中廠商回報商品有問題的，要先看說明與照片判斷退款或拒絕
            'problem_reports': returns.filter(status='received', received_condition='problem').count(),
            # 已確認退款、等客服到綠界後台人工退款
            'manual_refund': returns.filter(status='refunding').count(),
            # 逆物流異常（建立失敗，或綠界通知寄件逾期、取件失敗、遺失等），要重試或人工協助
            'logistics_errors': returns.filter(status__in=['approved', 'returning']).exclude(return_logistics_error__isnull=True).exclude(return_logistics_error='').count(),
            'invoice_failed': Order.objects.filter(invoice_status='failed').count(),
            'unread_support': SupportMessage.objects.filter(sender_role__in=['vendor', 'user'], is_read=False).count(),
        },
    }, status=status.HTTP_200_OK)


# ==============================================================================
# 退貨爭議：廠商拒絕退貨後，消費者提出爭議（見 consumer.py 的
# dispute_return_request），status 會變成 'disputed'，這裡是 Admin 端的
# 判定入口。
# GET  /platform/returns/disputes          列出待判定的爭議
# POST /platform/returns/disputes/resolve  判定同意退款或維持拒絕

@api_view(['GET'])
@permission_classes([AllowAny])
def admin_list_return_disputes(request):
    _admin_obj, err = require_admin_role(request, FINANCE_ADMIN_ROLES, source='query')
    if err:
        return err

    disputes = (
        ReturnRequest.objects
        .filter(status='disputed')
        .select_related('order', 'user')
        .order_by('-requested_at')
    )

    result = []
    for r in disputes:
        result.append({
            'Return_id': str(r.return_id),
            'Order_id': str(r.order_id),
            'User_id': r.user_id,
            'Reason': r.reason,
            'Description': r.description,
            'Requested_amount': str(r.requested_amount),
            'Vendor_note': r.vendor_note,
            'Requested_at': r.requested_at,
        })

    return Response(result, status=status.HTTP_200_OK)

@api_view(['POST'])
@permission_classes([AllowAny])
def admin_resolve_return_dispute(request):
    """
    Admin 判定爭議退貨。

    跟 vendor.py 的 vendor_return_process_refund 用同一套安全模式：
    整段包在 transaction.atomic 裡、退款帳務失敗就整筆 rollback，不會
    出現「ReturnRequest 已經是 refunded，但錢其實沒收回成功」的不一致
    ——這支原本沒有這層保護，是這次補上的，跟 vendor_return_process_refund
    當初漏改成同一套模式一樣的問題。

    第一版只支援整張訂單全額退款、單一廠商訂單，跟
    reverse_earning_and_vendor_income_for_return 的限制一致；Admin 不能
    透過 Refunded_amount 帶出跟訂單總額不同的金額，理由跟 vendor 端一樣：
    避免用還沒做的部分退款/多廠商拆帳邏輯誤扣帳。
    """
    admin_obj, err = require_admin_role(request, FINANCE_ADMIN_ROLES, source='data')
    if err:
        return err

    return_id = request.data.get('Return_id')
    decision = request.data.get('Decision')  # 'approve_refund' 或 'reject'
    admin_note = request.data.get('Admin_note', '')

    if not return_id or decision not in ('approve_refund', 'reject'):
        return Response({
            'success': False,
            'err': 'Return_id 為必填，Decision 必須是 approve_refund 或 reject'
        }, status=status.HTTP_400_BAD_REQUEST)

    try:
        with transaction.atomic():
            try:
                return_request = (
                    ReturnRequest.objects
                    .select_for_update()
                    .select_related('order')
                    .get(return_id=return_id)
                )
            except ReturnRequest.DoesNotExist:
                return Response({
                    'success': False,
                    'err': '找不到此退貨申請'
                }, status=status.HTTP_404_NOT_FOUND)

            if return_request.status != 'disputed':
                return Response({
                    'success': False,
                    'err': f'此退貨申請目前狀態是「{return_request.status}」，不是爭議中，無法在這裡判定'
                }, status=status.HTTP_400_BAD_REQUEST)

            if decision == 'reject':
                return_request.status = 'rejected'
                return_request.rejected_at = timezone.now()
                return_request.admin = admin_obj
                return_request.admin_note = admin_note
                return_request.save(
                    update_fields=['status', 'rejected_at', 'admin', 'admin_note']
                )

                AdminAuditLogs.objects.create(
                    admin_id=admin_obj,
                    action_type='resolve_return_dispute_reject',
                    action_reason=f'爭議退貨 {return_id} 判定維持拒絕退款，原因：{admin_note}',
                )

                return Response({
                    'success': True,
                    'err': '',
                    'return_id': str(return_request.return_id),
                    'status': return_request.status,
                }, status=status.HTTP_200_OK)

            # decision == 'approve_refund'
            # 同一個 transaction 內重新確認是單一廠商訂單，避免並發下資料被改動
            vendor_ids = set(
                OrderItem.objects.filter(order=return_request.order)
                .values_list('product__vendor_id', flat=True)
            )
            if len(vendor_ids) != 1:
                return Response({
                    'success': False,
                    'err': '目前整張訂單退款僅支援單一廠商訂單；此訂單包含多個廠商商品，無法在此判定退款'
                }, status=status.HTTP_400_BAD_REQUEST)

            order_total = Decimal(str(return_request.order.total_amount))
            if order_total <= 0:
                return Response({
                    'success': False,
                    'err': '訂單總金額異常，無法退款'
                }, status=status.HTTP_400_BAD_REQUEST)

            # 第一版只支援整張訂單全額退款，不接受 Admin 帶出跟訂單總額
            # 不同的金額——理由跟 vendor_return_process_refund 一樣。
            return_request.refunded_amount = order_total
            return_request.admin = admin_obj
            return_request.admin_note = admin_note
            return_request.status = 'refunding'
            return_request.save(
                update_fields=['refunded_amount', 'admin', 'admin_note', 'status']
            )

            reversal_result = reverse_earning_and_vendor_income_for_return(return_request)
            if not reversal_result.get('success'):
                # 丟例外讓 transaction.atomic rollback：refunding、refunded_amount、
                # 錢包與 Transactions 都一起回到判定前的狀態，不會卡在半套狀態。
                raise ValueError(
                    reversal_result.get('message') or '退款帳務處理失敗'
                )

            return_request.status = 'refunded'
            return_request.refunded_at = timezone.now()
            return_request.save(update_fields=['status', 'refunded_at'])

            AdminAuditLogs.objects.create(
                admin_id=admin_obj,
                action_type='resolve_return_dispute_approve',
                action_reason=(
                    f'爭議退貨 {return_id} 判定同意退款 NT$ {order_total}，'
                    f'原因：{admin_note}'
                ),
            )

        return Response({
            'success': True,
            'err': '',
            'return_id': str(return_request.return_id),
            'status': return_request.status,
            'refund_scope': 'full_order',
            'refunded_amount': str(order_total),
            'reversal': reversal_result,
        }, status=status.HTTP_200_OK)

    except ValueError as error:
        return Response({
            'success': False,
            'err': str(error)
        }, status=status.HTTP_400_BAD_REQUEST)
    except Exception:
        return Response({
            'success': False,
            'err': internal_error_message('退款帳務處理失敗')
        }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
