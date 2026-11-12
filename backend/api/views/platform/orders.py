"""訂單管理：訂單列表、發票開立失敗重開"""


from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework import status

from api.models import (
    Vendor,
    Order,
    ShipmentInfo,
    VendorPayoutBatch,
)

from payments.services import pick_relevant_payment
from ._roles import FINANCE_ADMIN_ROLES, SUPPORT_ADMIN_ROLES, admin_role_required, require_admin_role
from .support import _filter_orders_by_keyword



# ==============================================================================
# 訂單管理（平台買進再賣：消費者是跟平台買的，平台要看得到每一張訂單的
# 付款、銷售發票、出貨物流與退貨狀況）。客服回答消費者問題、財務對帳都用這頁。
# ==============================================================================

ORDER_ADMIN_ROLES = SUPPORT_ADMIN_ROLES | FINANCE_ADMIN_ROLES

ORDER_STATUS_LABELS = {
    'pending': '處理中', 'processing': '處理中', 'cancel_requested': '申請取消中',
    'completed': '已完成', 'cancelled': '已取消',
}
ORDER_PAYMENT_LABELS = {
    'unpaid': '未付款', 'pending': '待付款', 'paid': '已付款', 'completed': '已付款', 'failed': '付款失敗',
    'refund_pending': '待退款', 'partially_refunded': '部分退款', 'refunded': '已退款',
}
ORDER_SHIPPING_LABELS = {
    'unshipped': '待出貨', 'preparing': '備貨中', 'shipped': '已出貨', 'delivered': '已送達', 'cancelled': '已取消',
}
_PAID = ['paid', 'completed']
_OPEN_RETURN_STATUSES = ['requested', 'approved', 'returning', 'received', 'refunding', 'disputed']


def _order_tab_filters():
    from django.db.models import Q
    not_cancelled = ~Q(order_status__in=['cancelled'])
    return {
        'all': Q(),
        'unpaid': Q(payment_status__in=['unpaid', 'pending', 'failed']) & not_cancelled,
        'to_ship': Q(payment_status__in=_PAID, shipping_status__in=['unshipped', 'preparing']) & not_cancelled,
        'shipping': Q(shipping_status='shipped') & not_cancelled,
        'delivered': Q(shipping_status='delivered') & ~Q(order_status__in=['completed', 'cancelled']),
        'completed': Q(order_status='completed'),
        'cancelled': Q(order_status__in=['cancelled', 'cancel_requested']),
        'returns': Q(return_requests__status__in=_OPEN_RETURN_STATUSES),
        'invoice_failed': Q(invoice_status='failed'),
    }


def _shipment_of(order):
    try:
        return order.shipment_info
    except ShipmentInfo.DoesNotExist:
        return None


def _serialize_admin_order(order, vendor_names):
    payment_tx = pick_relevant_payment(order.payment_transactions.all())
    payment_status = payment_tx.status if payment_tx else order.payment_status
    shipment = _shipment_of(order)
    address = order.address
    items = list(order.items.all())
    vendor_ids = sorted({item.product.vendor_id for item in items if item.product})
    returns = sorted(order.return_requests.all(), key=lambda r: r.requested_at or order.created_at, reverse=True)
    if shipment and shipment.logistics_type == 'CVS':
        shipping_method = '7-ELEVEN 取貨'
    elif shipment and shipment.logistics_type == 'HOME':
        shipping_method = '黑貓宅配'
    else:
        shipping_method = ''
    return {
        'order_id': str(order.order_id),
        'created_at': order.created_at,
        'consumer_id': order.user_id,
        'consumer_name': (order.user.display_name or order.user.name) if order.user else '',
        'consumer_email': order.user.email if order.user else '',
        'consumer_phone': order.user.phone if order.user else '',
        'recipient_name': address.recipient_name if address else '',
        'recipient_phone': address.phone if address else '',
        'recipient_address': (
            f"{address.postal_code or ''} {address.city or ''}{address.district or ''}{address.detail_address or ''}".strip()
            if address else ''
        ),
        'vendors': [{'vendor_id': vid, 'name': vendor_names.get(vid, vid)} for vid in vendor_ids],
        'items': [
            {
                'product_name': item.product.product_name if item.product else '',
                'option_name': item.option_name,
                'quantity': item.quantity,
                'unit_price': float(item.unit_price or 0),
                'subtotal': float(item.subtotal or 0),
            }
            for item in items
        ],
        'shipping_fee': float(order.shipping_fee or 0),
        'total_amount': float(order.total_amount or 0),
        'promotion_code': order.promotion_code,
        'order_status': order.order_status,
        'order_status_label': ORDER_STATUS_LABELS.get(order.order_status, order.order_status),
        'cancel_reason': order.cancel_reason,
        'payment_status': payment_status,
        'payment_status_label': ORDER_PAYMENT_LABELS.get(payment_status, payment_status),
        'payment_trade_no': payment_tx.ecpay_trade_no if payment_tx else None,
        'shipping_status': order.shipping_status,
        'shipping_status_label': ORDER_SHIPPING_LABELS.get(order.shipping_status, order.shipping_status),
        'shipping_method': shipping_method,
        'store_name': shipment.store_name if shipment else None,
        'store_address': shipment.store_address if shipment else None,
        'logistics_id': shipment.ecpay_logistics_id if shipment else None,
        'cvs_payment_no': shipment.cvs_payment_no if shipment else None,
        'delivered_at': order.delivered_at,
        'completed_at': order.completed_at,
        'invoice_number': order.invoice_number,
        'invoice_status': order.invoice_status,
        'invoice_error': order.invoice_error,
        'returns': [
            {
                'return_id': str(r.return_id),
                'status': r.status,
                'status_label': r.get_status_display(),
                'requested_amount': float(r.requested_amount or 0),
                'requested_at': r.requested_at,
            }
            for r in returns
        ],
    }


@api_view(['GET'])
@permission_classes([AllowAny])
@admin_role_required(ORDER_ADMIN_ROLES)
def admin_list_orders(request):
    """
    平台訂單列表。
    參數：tab（all/unpaid/to_ship/shipping/delivered/completed/cancelled/returns/invoice_failed）、
    q（訂單編號、消費者姓名／Email／手機、收件人姓名／手機）、page、page_size（最多 50）。
    回傳每個分頁的筆數，讓前端顯示在分頁標籤上。
    """

    filters = _order_tab_filters()
    tab = request.query_params.get('tab') or 'all'
    if tab not in filters:
        return Response({'success': False, 'err': '不支援的訂單分類'}, status=status.HTTP_400_BAD_REQUEST)

    base, keyword_condition = _filter_orders_by_keyword(Order.objects.all(), request.query_params.get('q'))
    if keyword_condition is not None:
        base = base.filter(keyword_condition)

    counts = {key: base.filter(condition).distinct().count() for key, condition in filters.items()}

    try:
        page = max(int(request.query_params.get('page') or 1), 1)
        page_size = min(max(int(request.query_params.get('page_size') or 20), 1), 50)
    except ValueError:
        page, page_size = 1, 20

    orders = (
        base.filter(filters[tab]).distinct()
        .select_related('user', 'address', 'shipment_info')
        .prefetch_related('items__product', 'payment_transactions', 'return_requests')
        .order_by('-created_at')
    )
    page_orders = list(orders[(page - 1) * page_size: page * page_size])

    vendor_ids = {
        item.product.vendor_id
        for order in page_orders for item in order.items.all() if item.product
    }
    vendor_names = dict(Vendor.objects.filter(vendor_id__in=vendor_ids).values_list('vendor_id', 'company_name'))

    return Response({
        'success': True,
        'err': '',
        'tab': tab,
        'page': page,
        'page_size': page_size,
        'total': counts[tab],
        'counts': counts,
        'orders': [_serialize_admin_order(order, vendor_names) for order in page_orders],
    }, status=status.HTTP_200_OK)


@api_view(['GET'])
@permission_classes([AllowAny])
@admin_role_required(SUPPORT_ADMIN_ROLES | FINANCE_ADMIN_ROLES)
def admin_list_failed_invoices(request):
    """付款成功但銷售發票沒開成功的訂單，客服／財務可以重開。可用 q 搜尋（同訂單管理）。"""
    orders, keyword_condition = _filter_orders_by_keyword(
        Order.objects.filter(invoice_status='failed'), request.query_params.get('q')
    )
    if keyword_condition is not None:
        orders = orders.filter(keyword_condition)
    orders = orders.select_related('user').order_by('-created_at')[:100]
    return Response({
        'success': True,
        'err': '',
        'orders': [
            {
                'order_id': str(order.order_id),
                'consumer_name': (order.user.display_name or order.user.name) if order.user else '',
                'consumer_email': order.user.email if order.user else '',
                'total_amount': float(order.total_amount),
                'invoice_error': order.invoice_error,
                'created_at': order.created_at,
            }
            for order in orders
        ],
    }, status=status.HTTP_200_OK)


@api_view(['POST'])
@permission_classes([AllowAny])
def admin_retry_order_invoice(request):
    from api.invoicing import issue_order_sales_invoice

    _admin_obj, err = require_admin_role(request, SUPPORT_ADMIN_ROLES | FINANCE_ADMIN_ROLES, source='data')
    if err:
        return err
    order_id = request.data.get('order_id')
    if not order_id or not Order.objects.filter(order_id=order_id).exists():
        return Response({'success': False, 'err': '找不到這張訂單'}, status=status.HTTP_404_NOT_FOUND)
    ok, message = issue_order_sales_invoice(order_id)
    order = Order.objects.get(order_id=order_id)
    return Response({
        'success': ok,
        'err': '' if ok else message,
        'invoice_status': order.invoice_status,
        'invoice_number': order.invoice_number,
    }, status=status.HTTP_200_OK if ok else status.HTTP_502_BAD_GATEWAY)


@api_view(['POST'])
@permission_classes([AllowAny])
def admin_retry_fee_invoice(request):
    from api.invoicing import issue_batch_fee_invoice

    _admin_obj, err = require_admin_role(request, FINANCE_ADMIN_ROLES, source='data')
    if err:
        return err
    try:
        batch = VendorPayoutBatch.objects.select_related('vendor').get(batch_id=request.data.get('batch_id'))
    except (VendorPayoutBatch.DoesNotExist, ValueError, TypeError):
        return Response({'success': False, 'err': '找不到這張月結單'}, status=status.HTTP_404_NOT_FOUND)
    fee_invoice = issue_batch_fee_invoice(batch)
    if not fee_invoice:
        return Response({'success': False, 'err': '這張月結單沒有扣手續費，不需要開發票'}, status=status.HTTP_400_BAD_REQUEST)
    ok = fee_invoice.status == 'issued'
    return Response({
        'success': ok,
        'err': '' if ok else (fee_invoice.error_message or '手續費發票開立失敗'),
        'invoice_number': fee_invoice.invoice_number,
        'status': fee_invoice.status,
    }, status=status.HTTP_200_OK if ok else status.HTTP_502_BAD_GATEWAY)
