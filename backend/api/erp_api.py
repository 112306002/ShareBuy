"""
廠商 ERP 串接 API（JSON）。

平台買進再賣：ShareBuy 向廠商進貨，再請廠商直接出貨給消費者（代發貨）。在廠商 ERP 裡，
每張訂單就是「ShareBuy 下給廠商的出貨單」，所以這裡只給出貨、商品、成本帳務需要的資料：
- 給：收件與配送資訊、品項（含廠商料號、組合拆成單品）、成本價 × 件數、退貨、月結狀態、物流
- 不給：消費者付的售價／運費／優惠碼、KOC 分潤、消費者 Email、付款資訊、平台開給消費者的發票號碼

驗證：廠商在設定頁產生 API 金鑰（VendorApiKey），ERP 呼叫時帶
    Authorization: Bearer <金鑰>
金鑰只在產生當下顯示一次，資料庫只存 SHA-256 雜湊。每把金鑰每分鐘最多 ERP_RATE_LIMIT_PER_MINUTE 次。

端點：
    GET /api/erp/v1/orders?updated_since=&status=&page=&page_size=
    GET /api/erp/v1/orders/<order_id>

個資：訂單完成、取消，或送達超過 ERP_RECIPIENT_RETENTION_DAYS 天後，收件人姓名、電話、地址會遮罩，
出貨用不到之後就不再對外提供完整個資。
"""
import hashlib
import re
import secrets
import uuid
from datetime import datetime, timedelta
from decimal import Decimal

from django.core.cache import cache
from django.db.models import Q
from django.utils import timezone
from django.utils.dateparse import parse_date, parse_datetime
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from api.product_options import item_vendor_sku
from api.models import Order, OrderItem, ReturnRequest, ShipmentInfo, Vendor, VendorApiKey, VendorReceivable

API_KEY_PREFIX = 'sbk_'
MAX_ACTIVE_KEYS_PER_VENDOR = 5
ERP_RATE_LIMIT_PER_MINUTE = 60
ERP_RECIPIENT_RETENTION_DAYS = 30
ERP_PAGE_SIZE_DEFAULT = 50
ERP_PAGE_SIZE_MAX = 100

# 曾經付款成功的訂單才是要出貨的單；還沒付款或付款失敗的不給 ERP
_PAID_STATUSES = ('paid', 'completed', 'refunded')

ERP_STATUS_FILTERS = {
    'to_ship': Q(shipping_status__in=['unshipped', 'preparing']) & ~Q(order_status__in=['cancelled']),
    'shipped': Q(shipping_status='shipped'),
    'delivered': Q(shipping_status='delivered'),
    'cancelled': Q(order_status='cancelled') | Q(shipping_status='cancelled'),
}


# ──────────────────────────────────────────────
# 金鑰
# ──────────────────────────────────────────────

def hash_api_key(raw_key):
    return hashlib.sha256(raw_key.encode('utf-8')).hexdigest()


def create_api_key(vendor, name):
    """產生一把新金鑰，回傳 (VendorApiKey, 完整金鑰)。完整金鑰只有這裡拿得到。"""
    raw_key = API_KEY_PREFIX + secrets.token_urlsafe(32)
    api_key = VendorApiKey.objects.create(
        vendor=vendor,
        name=(name or '').strip()[:50] or 'ERP',
        prefix=raw_key[:12],
        key_hash=hash_api_key(raw_key),
    )
    return api_key, raw_key


def serialize_api_key(api_key):
    return {
        'key_id': api_key.key_id,
        'name': api_key.name,
        'prefix': api_key.prefix,
        'created_at': api_key.created_at,
        'last_used_at': api_key.last_used_at,
        'revoked_at': api_key.revoked_at,
        'is_active': api_key.revoked_at is None,
    }


def _error(message, http_status):
    return Response({'success': False, 'err': message}, status=http_status)


def authenticate_erp_request(request):
    """回傳 (VendorApiKey, None) 或 (None, 錯誤 Response)。"""
    header = request.META.get('HTTP_AUTHORIZATION', '')
    if not header.startswith('Bearer '):
        return None, _error('缺少 API 金鑰，請在 Authorization 標頭帶 Bearer <金鑰>', status.HTTP_401_UNAUTHORIZED)
    raw_key = header[len('Bearer '):].strip()
    api_key = (
        VendorApiKey.objects.select_related('vendor')
        .filter(key_hash=hash_api_key(raw_key), revoked_at__isnull=True)
        .first()
    )
    if not api_key:
        return None, _error('API 金鑰無效或已撤銷', status.HTTP_401_UNAUTHORIZED)
    if api_key.vendor.status != 'approved':
        return None, _error('廠商帳號尚未通過確認或已停用', status.HTTP_403_FORBIDDEN)

    # 簡單的每分鐘次數限制（每把金鑰分開算）
    bucket = f'erp-rate:{api_key.key_id}:{timezone.now().strftime("%Y%m%d%H%M")}'
    cache.add(bucket, 0, timeout=70)
    try:
        count = cache.incr(bucket)
    except ValueError:
        cache.set(bucket, 1, timeout=70)
        count = 1
    if count > ERP_RATE_LIMIT_PER_MINUTE:
        return None, _error(f'呼叫太頻繁，每分鐘最多 {ERP_RATE_LIMIT_PER_MINUTE} 次', status.HTTP_429_TOO_MANY_REQUESTS)

    # 最後使用時間：一分鐘內重複呼叫就不再寫資料庫
    now = timezone.now()
    if not api_key.last_used_at or now - api_key.last_used_at > timedelta(minutes=1):
        VendorApiKey.objects.filter(key_id=api_key.key_id).update(last_used_at=now)
    return api_key, None


# ──────────────────────────────────────────────
# 資料組裝（廠商網頁的訂單管理也共用成本價的算法）
# ──────────────────────────────────────────────

def item_unit_cost(item):
    """
    品項的單件成本價：訂單完成時寫進 OrderItem.unit_cost 的快照優先；
    還沒完成的訂單用選項（有設定的話）或商品目前的成本價。都沒有就是 None（平台還沒設定成本價）。
    """
    from api.product_options import option_or_product_cost

    if item.unit_cost is not None:
        return item.unit_cost
    option = item.option if getattr(item, 'option_id', None) else None
    return option_or_product_cost(item.product, option)


def item_cost_amount(item):
    unit_cost = item_unit_cost(item)
    if unit_cost is None:
        return None
    return (Decimal(str(unit_cost)) * (item.quantity or 0)).quantize(Decimal('0.01'))


def _money(value):
    return float(value) if value is not None else None


def _mask_name(name):
    name = name or ''
    if len(name) <= 1:
        return name
    if len(name) == 2:
        return name[0] + '*'
    return name[0] + '*' * (len(name) - 2) + name[-1]


def _mask_phone(phone):
    phone = phone or ''
    return phone[:4] + '***' + phone[-3:] if len(phone) >= 8 else phone


def recipient_is_masked(order, now=None):
    now = now or timezone.now()
    if order.order_status in ('completed', 'cancelled'):
        return True
    return bool(order.delivered_at and now - order.delivered_at > timedelta(days=ERP_RECIPIENT_RETENTION_DAYS))


def _shipping_block(order, shipment, masked):
    address = order.address
    name = address.recipient_name if address else ''
    phone = address.phone if address else ''
    is_cvs = bool(shipment and shipment.logistics_type == 'CVS')
    full_address = '' if is_cvs or not address else (
        f"{address.city or ''}{address.district or ''}{address.detail_address or ''}"
    )
    return {
        'method': shipment.logistics_sub_type if shipment else None,
        'method_label': (
            '7-ELEVEN 取貨' if is_cvs else '黑貓宅配' if shipment and shipment.logistics_type == 'HOME' else None
        ),
        'store_id': shipment.store_id if is_cvs else None,
        'store_name': shipment.store_name if is_cvs else None,
        'store_address': shipment.store_address if is_cvs else None,
        'recipient_name': _mask_name(name) if masked else name,
        'recipient_phone': _mask_phone(phone) if masked else phone,
        'postal_code': (address.postal_code if address and not is_cvs else None),
        'address': ('（已遮罩）' if masked and full_address else full_address) or None,
        'recipient_masked': masked,
    }


def _status(order):
    if order.order_status == 'cancelled' or order.shipping_status == 'cancelled':
        return 'cancelled'
    if order.shipping_status in ('unshipped', 'preparing'):
        return 'to_ship'
    return order.shipping_status  # shipped / delivered


def _returned_quantity(item, returns):
    total = 0
    for return_request in returns:
        if return_request.status != 'refunded':
            continue
        if return_request.order_item_id == item.order_item_id:
            total += return_request.quantity or item.quantity or 0
        elif return_request.order_item_id is None:
            total += item.quantity or 0  # 整張訂單退貨
    return min(total, item.quantity or 0)


def serialize_erp_order(order, items, shipment, returns, receivable, bundle_map, now=None):
    from api.views.vendor import _order_item_bundle_contents

    item_ids = {item.order_item_id for item in items}
    vendor_returns = [r for r in returns if r.order_item_id is None or r.order_item_id in item_ids]
    rows = []
    cost_total = Decimal('0.00')
    cost_missing = False
    for item in items:
        unit_cost = item_unit_cost(item)
        amount = item_cost_amount(item)
        if amount is None:
            cost_missing = True
        else:
            cost_total += amount
        rows.append({
            'order_item_id': str(item.order_item_id),
            'product_id': item.product_id,
            # 有選項時優先帶選項自己的 ERP 料號（廠商 ERP 通常每個顏色是不同料號）
            'vendor_sku': item_vendor_sku(item),
            'product_name': item.product.product_name,
            'option_name': item.option_name,
            'quantity': item.quantity,
            'returned_quantity': _returned_quantity(item, vendor_returns),
            'unit_cost': _money(unit_cost),
            'cost_amount': _money(amount),
            'is_bundle': item.product.is_bundle,
            'bundle_items': [
                {
                    'product_id': component['product_id'],
                    'vendor_sku': component.get('vendor_sku'),
                    'product_name': component['product_name'],
                    'quantity': component['quantity'],
                }
                for component in _order_item_bundle_contents(item, bundle_map)
            ],
        })

    return {
        'order_id': str(order.order_id),
        'created_at': order.created_at,
        'updated_at': order.updated_at or order.created_at,
        'status': _status(order),
        'shipping_status': order.shipping_status,
        'cancel_requested': order.order_status == 'cancel_requested',
        'cancel_reason': order.cancel_reason,
        'shipping': _shipping_block(order, shipment, recipient_is_masked(order, now)),
        'logistics': {
            'carrier': shipment.carrier if shipment else None,
            'tracking_number': shipment.tracking_number if shipment else None,
            'ecpay_logistics_id': shipment.ecpay_logistics_id if shipment else None,
            'cvs_payment_no': shipment.cvs_payment_no if shipment else None,
            'shipped_at': shipment.shipped_at if shipment else None,
            'delivered_at': order.delivered_at,
        },
        'items': rows,
        # 這張訂單 ShareBuy 應付給廠商的貨款（成本價 × 件數）；有品項還沒設定成本價時是 null
        'cost_amount': None if cost_missing else _money(cost_total),
        'returns': [
            {
                'return_id': str(r.return_id),
                'order_item_id': str(r.order_item_id) if r.order_item_id else None,
                'quantity': r.quantity,
                'status': r.status,
                'return_method': r.return_method,
                'received_condition': r.received_condition,
                'requested_at': r.requested_at,
                'returned_at': r.returned_at,
            }
            for r in vendor_returns
        ],
        'settlement': {
            'status': receivable.status,
            'amount_due': _money(receivable.amount_due),
            'payout_batch_id': receivable.payout_batch_id,
        } if receivable else None,
    }


def _vendor_orders(vendor_id):
    return (
        Order.objects
        .filter(items__product__vendor_id=vendor_id, payment_status__in=_PAID_STATUSES)
        .distinct()
    )


def _serialize_orders(orders, vendor_id):
    from api.views.vendor import _bundle_contents_map

    order_ids = [order.order_id for order in orders]
    items_by_order = {}
    for item in (
        OrderItem.objects
        .filter(order_id__in=order_ids, product__vendor_id=vendor_id)
        .select_related('product', 'option')
        .order_by('order_item_id')
    ):
        items_by_order.setdefault(item.order_id, []).append(item)
    shipments = {s.order_id: s for s in ShipmentInfo.objects.filter(order_id__in=order_ids)}
    returns_by_order = {}
    for return_request in ReturnRequest.objects.filter(order_id__in=order_ids).order_by('requested_at'):
        returns_by_order.setdefault(return_request.order_id, []).append(return_request)
    receivables = {
        r.order_id: r for r in VendorReceivable.objects.filter(order_id__in=order_ids, vendor_id=vendor_id)
    }
    bundle_map = _bundle_contents_map([
        item.product_id for items in items_by_order.values() for item in items
    ])
    now = timezone.now()
    return [
        serialize_erp_order(
            order, items_by_order.get(order.order_id, []), shipments.get(order.order_id),
            returns_by_order.get(order.order_id, []), receivables.get(order.order_id), bundle_map, now,
        )
        for order in orders
    ]


def _parse_since(value):
    value = (value or '').strip()
    if not value:
        return None, None
    # 網址裡的 + 沒有編碼時會變成空白：把時區前面的空白補回 +
    value = re.sub(r'(T\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?) (\d{2}:?\d{2})$', r'\1+\2', value)
    parsed = parse_datetime(value)
    if parsed is None:
        day = parse_date(value)
        if day is None:
            return None, '時間格式錯誤，請用 ISO 8601，例如 2026-10-01T00:00:00+08:00'
        parsed = datetime(day.year, day.month, day.day)
    if timezone.is_naive(parsed):
        parsed = timezone.make_aware(parsed)
    return parsed, None


# ──────────────────────────────────────────────
# 端點
# ──────────────────────────────────────────────

@api_view(['GET'])
@permission_classes([AllowAny])
def erp_list_orders(request):
    """
    依更新時間由舊到新排序，ERP 記下最後一筆的 updated_at，下次帶 updated_since 就只拿到之後有變動的訂單。
    """
    api_key, err = authenticate_erp_request(request)
    if err:
        return err
    vendor_id = api_key.vendor.vendor_id

    since, since_err = _parse_since(request.query_params.get('updated_since'))
    if since_err:
        return _error(since_err, status.HTTP_400_BAD_REQUEST)
    status_filter = (request.query_params.get('status') or '').strip()
    if status_filter and status_filter not in ERP_STATUS_FILTERS:
        return _error(f'status 只能是 {"、".join(ERP_STATUS_FILTERS)}', status.HTTP_400_BAD_REQUEST)
    try:
        page = max(int(request.query_params.get('page') or 1), 1)
        page_size = min(max(int(request.query_params.get('page_size') or ERP_PAGE_SIZE_DEFAULT), 1), ERP_PAGE_SIZE_MAX)
    except ValueError:
        return _error('page、page_size 必須是數字', status.HTTP_400_BAD_REQUEST)

    orders = _vendor_orders(vendor_id)
    if since:
        orders = orders.filter(Q(updated_at__gte=since) | Q(updated_at__isnull=True, created_at__gte=since))
    if status_filter:
        orders = orders.filter(ERP_STATUS_FILTERS[status_filter])

    from django.db.models.functions import Coalesce
    orders = orders.annotate(sync_at=Coalesce('updated_at', 'created_at')).order_by('sync_at', 'order_id')
    total = orders.count()
    page_orders = list(orders.select_related('address')[(page - 1) * page_size: page * page_size])

    return Response({
        'success': True,
        'err': '',
        'page': page,
        'page_size': page_size,
        'total': total,
        'next_page': page + 1 if page * page_size < total else None,
        'server_time': timezone.now(),
        'orders': _serialize_orders(page_orders, vendor_id),
    }, status=status.HTTP_200_OK)


@api_view(['GET'])
@permission_classes([AllowAny])
def erp_get_order(request, order_id):
    api_key, err = authenticate_erp_request(request)
    if err:
        return err
    try:
        uuid.UUID(str(order_id))
    except ValueError:
        return _error('找不到這張訂單', status.HTTP_404_NOT_FOUND)
    order = _vendor_orders(api_key.vendor.vendor_id).select_related('address').filter(order_id=order_id).first()
    if not order:
        return _error('找不到這張訂單', status.HTTP_404_NOT_FOUND)
    return Response({
        'success': True,
        'err': '',
        'order': _serialize_orders([order], api_key.vendor.vendor_id)[0],
    }, status=status.HTTP_200_OK)


# ──────────────────────────────────────────────
# 廠商網頁管理金鑰（跟其他廠商端 API 一樣用 vendor_id 識別）
# ──────────────────────────────────────────────

def _vendor_from(value):
    return Vendor.objects.filter(vendor_id=value).first() if value else None


@api_view(['GET'])
@permission_classes([AllowAny])
def vendor_api_key_list(request):
    vendor = _vendor_from(request.query_params.get('vendor_id'))
    if not vendor:
        return _error('找不到廠商', status.HTTP_404_NOT_FOUND)
    return Response({
        'success': True,
        'err': '',
        'keys': [serialize_api_key(key) for key in vendor.api_keys.all()],
    }, status=status.HTTP_200_OK)


@api_view(['POST'])
@permission_classes([AllowAny])
def vendor_api_key_create(request):
    vendor = _vendor_from(request.data.get('vendor_id'))
    if not vendor:
        return _error('找不到廠商', status.HTTP_404_NOT_FOUND)
    if vendor.status != 'approved':
        return _error('廠商帳號通過確認後才能產生 API 金鑰', status.HTTP_403_FORBIDDEN)
    if vendor.api_keys.filter(revoked_at__isnull=True).count() >= MAX_ACTIVE_KEYS_PER_VENDOR:
        return _error(f'最多同時有 {MAX_ACTIVE_KEYS_PER_VENDOR} 把有效金鑰，請先撤銷不用的金鑰', status.HTTP_400_BAD_REQUEST)
    api_key, raw_key = create_api_key(vendor, request.data.get('name'))
    return Response({
        'success': True,
        'err': '',
        'key': serialize_api_key(api_key),
        # 完整金鑰只會在這裡出現一次
        'api_key': raw_key,
    }, status=status.HTTP_201_CREATED)


@api_view(['POST'])
@permission_classes([AllowAny])
def vendor_api_key_revoke(request):
    vendor = _vendor_from(request.data.get('vendor_id'))
    if not vendor:
        return _error('找不到廠商', status.HTTP_404_NOT_FOUND)
    api_key = vendor.api_keys.filter(key_id=request.data.get('key_id')).first()
    if not api_key:
        return _error('找不到這把金鑰', status.HTTP_404_NOT_FOUND)
    if api_key.revoked_at is None:
        api_key.revoked_at = timezone.now()
        api_key.save(update_fields=['revoked_at'])
    return Response({'success': True, 'err': '', 'key': serialize_api_key(api_key)}, status=status.HTTP_200_OK)
