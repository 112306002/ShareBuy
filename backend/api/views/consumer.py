from decimal import Decimal, ROUND_HALF_UP
from django.core.exceptions import ValidationError as DjangoValidationError
from datetime import timedelta
import re

from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework import status
from django.db import transaction
from django.utils import timezone
from api.error_messages import internal_error_message
from api.r2_storage import upload_image_to_r2
from api.models import Product, Cart, CartItem, Wishlist, CouponNew, Guest, Order, OrderItem, Transactions, Campaigns, CampaignProduct, User, Vendor, Address, ShipmentInfo, ReturnRequest, ProductBundleItem, Application
from .platform import (
    calculate_order_commission,
    create_vendor_receivables,
)
from .constants import restore_order_stock, find_stock_shortage, deduct_stock_for_lines, is_return_window_open, has_unresolved_return_request, RETURN_REQUEST_WINDOW_DAYS, is_order_auto_completable, PRODUCT_CATEGORY_CHOICES
from payments.models import PaymentTransaction
from payments.services import is_payment_effectively_failed, pick_relevant_payment, get_order_payment_status, mark_payment_refund_pending
from api.auth_tokens import current_user_id
from api.coupon_usage import COUPON_ALREADY_USED_ERROR, has_used_coupon
from api.promo_codes import canonical_promotion_code
from api.product_options import active_options, price_range, product_image_urls, quantity_unit_price, selling_price, serialize_options


def _has_active_campaign(product_id):
    """
    商品是否還能透過活動被看到／加入購物車：活動在 start_date ~ end_date 之間（狀態
    'active'），或活動剛結束、狀態已被排程工作轉成 'closed'，但還在 promo_days 寬限期內
    （跟 checkout 套用優惠碼時的 _is_campaign_promo_expired 用同一套規則——優惠碼在寬限期
    內都還能用，商品本身卻在這段期間就查不到的話，KOC 推廣連結跟已發出的優惠碼在寬限期內
    會直接失效，跟原本「寬限期內仍可推廣/折抵」的設計互相矛盾）。
    """
    now = timezone.now()
    candidates = CampaignProduct.objects.filter(
        product_id=product_id,
        campaign__status__in=['active', 'closed'],
        campaign__start_date__lte=now,
    ).select_related('campaign')
    return any(not _is_campaign_promo_expired(cp.campaign) for cp in candidates)


def _is_campaign_promo_expired(campaign):
    """活動是否已經超過優惠碼效期（活動結束日 + promo_days 寬限期）"""
    deadline = campaign.end_date + timedelta(days=campaign.promo_days or 0)
    return timezone.now() > deadline


def _apply_fixed_discount(lines, discount_value):
    """
    固定金額折扣每筆訂單只折一次：同一個商品有多行（不同選項）時按小計比例攤到各行，
    尾差留給最後一行。退貨、分潤都看品項的 subtotal，所以要攤到每一行。
    """
    total = sum((line['base_subtotal'] for line in lines), Decimal('0'))
    remaining = min(discount_value, total)
    for index, line in enumerate(lines):
        if index == len(lines) - 1:
            share = remaining
        else:
            share = (line['base_subtotal'] * min(discount_value, total) / total).quantize(
                Decimal('0.01'), rounding=ROUND_HALF_UP
            )
        line['final_subtotal'] = line['base_subtotal'] - share
        remaining -= share


def _get_coupon_owner_user_id(coupon):
    """
    取得優惠碼所屬 KOC 的 User.user_id。

    CouponNew -> KOCMissionNew -> KOC -> User

    若舊資料關聯不完整，回傳 None，避免檢查本身造成 500。
    """
    try:
        mission = coupon.kocmission
        koc = mission.koc if mission else None

        if not koc:
            return None

        return str(koc.user_id) if koc.user_id else None

    except Exception:
        return None


def _is_own_koc_coupon(coupon, user_id):
    """目前登入會員是否就是這張優惠碼所屬 KOC。"""
    if not user_id:
        return False

    owner_user_id = _get_coupon_owner_user_id(coupon)

    return (
        owner_user_id is not None
        and str(owner_user_id) == str(user_id)
    )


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


## 商品分類清單：給前端（廠商建立/編輯商品的分類下拉選單、消費者端的分類篩選）
## 用同一份清單，之後要增減分類只要改 constants.py 的 PRODUCT_CATEGORY_CHOICES。
@api_view(['GET'])
@permission_classes([AllowAny])
def get_product_categories(request):
    return Response([
        {'code': code, 'label': label}
        for code, label in PRODUCT_CATEGORY_CHOICES
    ], status=status.HTTP_200_OK)


## 商品查詢
@api_view(['GET'])
@permission_classes([AllowAny])
def get_products(request):
    product_name = request.query_params.get('Product_name', None)
    category = request.query_params.get('category', None)
    product_status = request.query_params.get('status', None)

    products = _shop_listed_products()
    # 過濾條件
    if product_name:
        products = products.filter(product_name__icontains=product_name)
    if category:
        products = products.filter(category=category)
    if product_status:
        products = products.filter(status=product_status)

    vendor_names = dict(
        Vendor.objects.filter(vendor_id__in={p.vendor_id for p in products})
        .values_list('vendor_id', 'company_name')
    )
    bundle_map = _bundle_items_map(products)
    result = [_serialize_shop_product(p, vendor_names.get(p.vendor_id), bundle_map) for p in products]

    return Response(result, status=status.HTTP_200_OK)


def _shop_listed_products():
    """
    商城上架中的商品：商品本身 active，而且目前有「進行中」的活動——活動狀態要是 active，
    現在時間落在 start_date ~ end_date 之間，跟廠商端判斷「推廣中」用同一套規則。
    商城列表與廠商商店頁共用，兩邊列出的商品才會一致。
    """
    now = timezone.now()
    promoted_product_ids = CampaignProduct.objects.filter(
        campaign__status='active',
        campaign__start_date__lte=now,
        campaign__end_date__gte=now
    ).values_list('product_id', flat=True)
    return Product.objects.filter(status='active', product_id__in=promoted_product_ids).prefetch_related('options')


def _bundle_items_map(products):
    """一次查出列表中所有組合商品的組成內容：{bundle_id: [{Product_id, Product_name, quantity}]}"""
    bundle_ids = [p.product_id for p in products if p.is_bundle]
    result = {}
    if not bundle_ids:
        return result

    for bundle_item in (
        ProductBundleItem.objects
        .filter(bundle_id__in=bundle_ids)
        .select_related('component')
        .order_by('bundle_item_id')
    ):
        result.setdefault(bundle_item.bundle_id, []).append({
            'Product_id': bundle_item.component.product_id,
            'Product_name': bundle_item.component.product_name,
            'quantity': bundle_item.quantity,
        })
    return result


def _serialize_shop_product(p, vendor_name=None, bundle_map=None):
    return {
        'Product_id': p.product_id,
        'Vendor_id': p.vendor_id,
        'Vendor_name': vendor_name or p.vendor_id,
        'Product_name': p.product_name,
        'description': p.description,
        'price': p.price,
        'discounted_price': p.discounted_price,
        # 選項有不同售價時的範圍，列表顯示「NT$590 起」
        **dict(zip(('price_min', 'price_max'), price_range(p))),
        'stock': p.stock,
        'category': p.category,
        'image_url': p.image_url,
        'status': p.status,
        'is_bundle': p.is_bundle,
        'bundle_items': (bundle_map or {}).get(p.product_id, []),
        # 有選項（例如顏色）的商品不能從列表直接加入購物車，要到商品頁選
        'option_label': p.option_label,
        'option_label2': p.option_label2,
    }


## 廠商商店頁：廠商公開資訊 + 該廠商在商城上架中的所有商品
## GET /consumer/vendor/store?Vendor_id=
## 只回傳可公開的欄位（公司名稱、加入時間），聯絡人、Email、統編、銀行帳戶等一律不給
@api_view(['GET'])
@permission_classes([AllowAny])
def get_vendor_store(request):
    vendor_id = request.query_params.get('Vendor_id')
    if not vendor_id:
        return Response(
            {'success': False, 'err': 'Vendor_id 為必填'},
            status=status.HTTP_400_BAD_REQUEST
        )

    vendor = Vendor.objects.filter(vendor_id=vendor_id, status='approved').first()
    if not vendor:
        return Response(
            {'success': False, 'err': '找不到這個廠商'},
            status=status.HTTP_404_NOT_FOUND
        )

    products = list(_shop_listed_products().filter(vendor_id=vendor.vendor_id).order_by('-product_id'))
    bundle_map = _bundle_items_map(products)

    return Response({
        'success': True,
        'err': '',
        'vendor': {
            'Vendor_id': vendor.vendor_id,
            'Vendor_name': vendor.company_name,
            'joined_at': vendor.created_at,
        },
        'products': [_serialize_shop_product(p, vendor.company_name, bundle_map) for p in products],
    }, status=status.HTTP_200_OK)

## 商品詳細資料
@api_view(['GET'])
@permission_classes([AllowAny])
def get_buyer_order_restrictions(request):
    """
    結帳頁用：登入買家目前有沒有因為累積未取貨被暫停超商取貨／貨到付款，以及原因。
    URL: /consumer/order/restrictions
    """
    from api.unclaimed_packages import buyer_restrictions, cod_block_message, cvs_pickup_block_message

    user_id = current_user_id(request)
    restrictions = buyer_restrictions(user_id)
    return Response({
        'success': True,
        'err': '',
        'cvs_pickup': {**restrictions['cvs_pickup'], 'message': cvs_pickup_block_message(user_id)},
        'cod': {**restrictions['cod'], 'message': cod_block_message(user_id)},
    }, status=status.HTTP_200_OK)


@api_view(['GET'])
@permission_classes([AllowAny])
def get_product_description_file(request):
    """
    轉送商品簡介附件（主要是 PDF）給前端 pdf.js 繪製成頁面：pdf.js 要用程式抓檔，
    直接抓 R2 公開網址會被瀏覽器的跨網域限制擋下，改由後端讀回來。只接受我們上傳的附件網址。
    URL: /consumer/product/descriptionFile?url=
    """
    import logging

    from django.http import HttpResponse
    from api.product_description_files import DescriptionFileError, read_description_file

    try:
        data, content_type = read_description_file(request.query_params.get('url'))
    except DescriptionFileError as error:
        return Response({'success': False, 'err': str(error)}, status=status.HTTP_404_NOT_FOUND)
    except Exception:
        logging.getLogger(__name__).exception('讀取商品簡介附件失敗')
        return Response({'success': False, 'err': '檔案讀取失敗，請稍後再試'}, status=status.HTTP_502_BAD_GATEWAY)

    response = HttpResponse(data, content_type=content_type)
    # 附件內容不會變（每次上傳都是新的檔名），可以放心快取
    response['Cache-Control'] = 'public, max-age=86400'
    response['X-Content-Type-Options'] = 'nosniff'
    return response


@api_view(['GET'])
@permission_classes([AllowAny])
def get_product_detail(request):
    product_id = request.query_params.get('Product_id', None)

    if not product_id:
        return Response(
            {'success': False, 'err': 'Product_id 為必填'},
            status=status.HTTP_400_BAD_REQUEST
        )

    try:
        p = Product.objects.get(product_id=product_id, status='active')
    except Product.DoesNotExist:
        return Response(
            {'success': False, 'err': '商品不存在或已下架'},
            status=status.HTTP_404_NOT_FOUND
        )

    if not _has_active_campaign(product_id):
        return Response(
            {'success': False, 'err': '商品不存在或已下架'},
            status=status.HTTP_404_NOT_FOUND
        )

    vendor = Vendor.objects.filter(vendor_id=p.vendor_id).first()

    # 組合商品：附上組成內容，商品頁可以顯示「內含 A x2、B x1」
    bundle_items = []
    if p.is_bundle:
        bundle_items = [
            {
                'Product_id': bundle_item.component.product_id,
                'Product_name': bundle_item.component.product_name,
                'image_url': bundle_item.component.image_url,
                'price': bundle_item.component.price,
                'quantity': bundle_item.quantity,
            }
            for bundle_item in (
                ProductBundleItem.objects
                .filter(bundle=p)
                .select_related('component')
                .order_by('bundle_item_id')
            )
        ]

    return Response({
        'Product_id': p.product_id,
        'Vendor_id': p.vendor_id,
        'Vendor_name': vendor.company_name if vendor else p.vendor_id,
        'Product_name': p.product_name,
        'description': p.description,
        # 商品簡介附件（廠商提供的說明圖、型錄 PDF），顯示在文字介紹下方
        'description_files': p.description_files or [],
        'price': p.price,
        'discounted_price': p.discounted_price,
        # 買多優惠：買 N 件起每件 X 元，商品頁、購物車、結帳都依件數換算
        'quantity_prices': p.quantity_prices or [],
        # 選項有不同售價時的範圍；選好選項後看 options[].price
        **dict(zip(('price_min', 'price_max'), price_range(p))),
        'stock': p.stock,
        'category': p.category,
        'image_url': p.image_url,
        # 商品頁輪播的所有照片（第一張是封面）
        'image_urls': product_image_urls(p),
        'status': p.status,
        'is_bundle': p.is_bundle,
        'bundle_items': bundle_items,
        # 商品選項（例如顏色）：有選項時一定要選一個才能加入購物車，stock 是各選項自己的庫存
        'option_label': p.option_label,
        'option_label2': p.option_label2,
        'options': serialize_options(p),
    }, status=status.HTTP_200_OK)

## 建立購物車
@api_view(['POST'])
@permission_classes([AllowAny])
def create_cart(request):
    user_id = request.data.get('User_id')

    if not user_id:
        return Response(
            {'success': False, 'err': 'User_id 為必填'},
            status=status.HTTP_400_BAD_REQUEST
        )

    try:
        user = User.objects.get(user_id=user_id)
    except User.DoesNotExist:
        return Response(
            {'success': False, 'err': '使用者不存在'},
            status=status.HTTP_404_NOT_FOUND
        )

    # 如果已有購物車就回傳現有的，不重複建立
    cart, created = Cart.objects.get_or_create(
    user=user,
    defaults={'status': 'active'}
    )

    return Response({
        'Cart_id': cart.cart_id,
        'User_id': cart.user.user_id,
        'Created_at': cart.created_at,
        'Updated_at': cart.updated_at,
        'status': cart.status,
    }, status=status.HTTP_200_OK)

# 加入購物車商品
@api_view(['POST'])
@permission_classes([AllowAny])
def add_cart_item(request):
    cart_id = request.data.get('Cart_id')
    product_id = request.data.get('Product_id')
    quantity = request.data.get('Quantity', 1)

    if not cart_id or not product_id:
        return Response(
            {'success': False, 'err': 'Cart_id、Product_id 為必填'},
            status=status.HTTP_400_BAD_REQUEST
        )

    try:
        cart = Cart.objects.get(cart_id=cart_id, user_id=current_user_id(request))
    except Cart.DoesNotExist:
        return Response(
            {'success': False, 'err': '購物車不存在'},
            status=status.HTTP_404_NOT_FOUND
        )

    try:
        product = Product.objects.get(product_id=product_id, status='active')
    except Product.DoesNotExist:
        return Response(
            {'success': False, 'err': '商品不存在或已下架'},
            status=status.HTTP_404_NOT_FOUND
        )

    if not _has_active_campaign(product_id):
        return Response(
            {'success': False, 'err': '商品不存在或已下架'},
            status=status.HTTP_404_NOT_FOUND
        )

    # 有選項的商品（例如顏色）一定要選一個，同一個商品不同選項是不同的購物車品項
    option, option_err = _resolve_product_option(product, request.data.get('Option_id'))
    if option_err:
        return option_err

    unit_price = selling_price(product, option)
    subtotal = unit_price * quantity

    existing_item = CartItem.objects.filter(cart=cart, product=product, option=option).first()
    
    if existing_item:
        existing_item.quantity += quantity
        existing_item.subtotal = existing_item.unit_price * existing_item.quantity
        existing_item.save()
        item = existing_item
    else:
        item = CartItem.objects.create(
            cart=cart,
            product=product,
            option=option,
            quantity=quantity,
            unit_price=unit_price,
            subtotal=subtotal,
        )

    return Response({
    'Cart_item_id': item.cart_item_id,
    'Cart_id': item.cart.cart_id,
    'Product_id': item.product.product_id,
    'Option_id': option.option_id if option else None,
    'option_name': option.name if option else None,
    'quantity': item.quantity,
    'Unit_price': item.unit_price,
    'subtotal': item.subtotal,
    }, status=status.HTTP_201_CREATED)


def _resolve_product_option(product, option_id):
    """
    下單／加入購物車時確認選的選項：有選項的商品一定要選、而且要是這個商品還在賣的選項；
    沒有選項的商品不能帶選項。回傳 (ProductOption 或 None, 錯誤 Response 或 None)。
    """
    options = active_options(product)
    if not options:
        if option_id:
            return None, Response({'success': False, 'err': '這個商品沒有選項'}, status=status.HTTP_400_BAD_REQUEST)
        return None, None
    if not option_id:
        return None, Response(
            {'success': False, 'err': f'請選擇{product.option_label or "商品選項"}'},
            status=status.HTTP_400_BAD_REQUEST,
        )
    option = next((o for o in options if str(o.option_id) == str(option_id)), None)
    if not option:
        return None, Response(
            {'success': False, 'err': f'{product.product_name} 的這個選項已經沒有販售，請重新選擇'},
            status=status.HTTP_400_BAD_REQUEST,
        )
    return option, None


# 查看購物車
@api_view(['GET'])
@permission_classes([AllowAny])
def view_cart(request):
    user_id = request.query_params.get('User_id')
    cart_id = request.query_params.get('Cart_id', None)

    if not user_id:
        return Response(
            {'success': False, 'err': 'User_id 為必填'},
            status=status.HTTP_400_BAD_REQUEST
        )

    try:
        user = User.objects.get(user_id=user_id)
    except User.DoesNotExist:
        return Response(
            {'success': False, 'err': '使用者不存在'},
            status=status.HTTP_404_NOT_FOUND
        )

    carts = Cart.objects.filter(user=user)
    if cart_id:
        carts = carts.filter(cart_id=cart_id)

    if not carts.exists():
        return Response({'Cart_id': None, 'items': []}, status=status.HTTP_200_OK)

    cart = carts.first()
    items = CartItem.objects.filter(cart=cart).select_related('product', 'option')

    vendor_ids = {item.product.vendor_id for item in items if item.product}
    vendor_name_by_id = {
        v.vendor_id: v.company_name
        for v in Vendor.objects.filter(vendor_id__in=vendor_ids)
    }

    # 一個商品只會綁一個活動：查出每個商品所屬活動的 status，
    # 購物車顯示「是否下架」時，商品本身 status 和活動 status 都要看，
    # 任一邊不是 active 就視為下架（不能再購買）。
    product_ids = [item.product.product_id for item in items if item.product]
    campaign_status_by_product_id = {
        cp.product_id: cp.campaign.status
        for cp in CampaignProduct.objects.filter(product_id__in=product_ids).select_related('campaign')
    }

    result_items = []
    for item in items:
        campaign_status = campaign_status_by_product_id.get(item.product.product_id)
        is_active = item.product.status == 'active' and (campaign_status is None or campaign_status == 'active')
        result_items.append({
            'Cart_item_id': item.cart_item_id,
            'Product_id': item.product.product_id,
            'product_name': item.product.product_name,
            'image_url': item.product.image_url,
            'Unit_price': item.unit_price,
            'Quantity': item.quantity,
            'subtotal': item.subtotal,
            # 買多優惠看的是實際勾選要結帳的件數，所以交給前端依勾選換算；下單時後端再算一次
            'quantity_prices': item.product.quantity_prices or [],
            'Vendor_id': item.product.vendor_id,
            'Vendor_name': vendor_name_by_id.get(item.product.vendor_id, item.product.vendor_id),
            # 選的商品選項（例如「藍色」）；選項被廠商拿掉就視為下架，要重新選
            'Option_id': item.option_id,
            'option_label': item.product.option_label,
            'option_label2': item.product.option_label2,
            'option_name': item.option.name if item.option else None,
            'stock': item.option.stock if item.option else item.product.stock,
            'product_status': (
                'active' if is_active and (not item.option or item.option.is_active) else 'inactive'
            ),
        })

    return Response({
        'Cart_id': cart.cart_id,
        'User_id': cart.user.user_id,
        'items': result_items,
    }, status=status.HTTP_200_OK)


# 修改購物車商品數量
@api_view(['PATCH'])
@permission_classes([AllowAny])
def update_cart_item(request):
    cart_item_id = request.data.get('Cart_item_id')
    quantity = request.data.get('Quantity') or request.data.get('quantity')

    if not cart_item_id or not quantity:
        return Response(
            {'success': False, 'err': 'Cart_item_id、Quantity 為必填'},
            status=status.HTTP_400_BAD_REQUEST
        )

    try:
        item = CartItem.objects.get(cart_item_id=cart_item_id, cart__user_id=current_user_id(request))
    except CartItem.DoesNotExist:
        return Response(
            {'success': False, 'err': '購物車商品不存在'},
            status=status.HTTP_404_NOT_FOUND
        )

    item.quantity = quantity
    item.subtotal = item.unit_price * quantity
    item.save()

    return Response({
        'Cart_item_id': item.cart_item_id,
        'quantity': item.quantity,
        'Unit_price': item.unit_price,
        'subtotal': item.subtotal,
    }, status=status.HTTP_200_OK)


# 刪除購物車商品
@api_view(['DELETE'])
@permission_classes([AllowAny])
def delete_cart_item(request):
    cart_item_id = request.data.get('Cart_item_id')

    if not cart_item_id:
        return Response(
            {'success': False, 'err': 'Cart_item_id 為必填'},
            status=status.HTTP_400_BAD_REQUEST
        )

    try:
        item = CartItem.objects.get(cart_item_id=cart_item_id, cart__user_id=current_user_id(request))
    except CartItem.DoesNotExist:
        return Response(
            {'success': False, 'err': '購物車商品不存在'},
            status=status.HTTP_404_NOT_FOUND
        )

    cart_id = item.cart.cart_id
    product_id = item.product.product_id
    item.delete()

    return Response({
        'Cart_item_id': cart_item_id,
        'Cart_id': cart_id,
        'Product_id': product_id,
    }, status=status.HTTP_200_OK)


# ── 加入收藏清單 ──
@api_view(['POST'])
@permission_classes([AllowAny])
def add_wishlist(request):
    user_id = request.data.get('User_id')
    product_id = request.data.get('Product_id')

    if not user_id or not product_id:
        return Response(
            {'success': False, 'err': 'User_id 和 Product_id 為必填'},
            status=status.HTTP_400_BAD_REQUEST
        )

    try:
        user = User.objects.get(user_id=user_id)
    except User.DoesNotExist:
        return Response(
            {'success': False, 'err': '使用者不存在'},
            status=status.HTTP_404_NOT_FOUND
        )

    try:
        product = Product.objects.get(product_id=product_id)
    except Product.DoesNotExist:
        return Response(
            {'success': False, 'err': '商品不存在'},
            status=status.HTTP_404_NOT_FOUND
        )

    # 用 get_or_create 避免重複點擊加入收藏時，同一個商品被建立多筆重複紀錄
    wishlist, _ = Wishlist.objects.get_or_create(
        user=user,
        product=product,
    )

    return Response({
        'Wishlist_id': wishlist.wishlist_id,
        'User_id': wishlist.user.user_id,
        'Product_id': wishlist.product.product_id,
    }, status=status.HTTP_201_CREATED)


# ── 查看收藏清單 ──
@api_view(['GET'])
@permission_classes([AllowAny])
def view_wishlist(request):
    user_id = request.query_params.get('User_id') or request.query_params.get('user_id')

    if not user_id:
        return Response(
            {'success': False, 'err': 'User_id 為必填'},
            status=status.HTTP_400_BAD_REQUEST
        )

    try:
        user = User.objects.get(user_id=user_id)
    except User.DoesNotExist:
        return Response(
            {'success': False, 'err': '使用者不存在'},
            status=status.HTTP_404_NOT_FOUND
        )

    wishlists = Wishlist.objects.filter(user=user).select_related('product')

    # 一個商品只會綁一個活動：查出每個商品所屬活動的 status，
    # 收藏頁面顯示「是否下架」時，商品本身 status 和活動 status 都要看，
    # 任一邊不是 active 就視為下架。
    product_ids = [w.product.product_id for w in wishlists if w.product]
    campaign_status_by_product_id = {
        cp.product_id: cp.campaign.status
        for cp in CampaignProduct.objects.filter(product_id__in=product_ids).select_related('campaign')
    }

    result = []
    for w in wishlists:
        campaign_status = campaign_status_by_product_id.get(w.product.product_id)
        is_active = w.product.status == 'active' and (campaign_status is None or campaign_status == 'active')
        result.append({
            'Wishlist_id': w.wishlist_id,
            'User_id': w.user.user_id,
            'Product_id': w.product.product_id,
            'product_name': w.product.product_name,
            'price': w.product.discounted_price or w.product.price,
            'image_url': w.product.image_url,
            'stock': w.product.stock,
            'option_label': w.product.option_label,
            'option_label2': w.product.option_label2,
            'product_status': 'active' if is_active else 'inactive',
        })

    return Response(result, status=status.HTTP_200_OK)


# ── 刪除收藏商品 ──
@api_view(['DELETE'])
@permission_classes([AllowAny])
def delete_wishlist(request):
    wishlist_id = request.data.get('Wishlist_id')
    user_id = request.data.get('User_id')
    product_id = request.data.get('Product_id')

    if wishlist_id:
        matches = Wishlist.objects.filter(wishlist_id=wishlist_id)
    elif user_id and product_id:
        # 前端實際上都是用 User_id + Product_id 呼叫這支 API（沒有先查出 Wishlist_id）
        matches = Wishlist.objects.filter(user_id=user_id, product_id=product_id)
    else:
        return Response(
            {'success': False, 'err': '需提供 Wishlist_id，或 User_id 和 Product_id'},
            status=status.HTTP_400_BAD_REQUEST
        )

    wishlist = matches.select_related('user', 'product').first()

    if not wishlist:
        return Response(
            {'success': False, 'err': '收藏商品不存在'},
            status=status.HTTP_404_NOT_FOUND
        )

    result_wishlist_id = wishlist.wishlist_id
    result_user_id = wishlist.user.user_id
    result_product_id = wishlist.product.product_id
    wishlist.delete()

    return Response({
        'Wishlist_id': result_wishlist_id,
        'User_id': result_user_id,
        'Product_id': result_product_id,
    }, status=status.HTTP_200_OK)


# ── 驗證優惠碼 ──
@api_view(['POST'])
@permission_classes([AllowAny])
def verify_coupon(request):
    response = _verify_coupon(request)
    # 結帳頁從推廣連結自動帶入優惠碼失敗時，畫面上不顯示錯誤；
    # 把被拒絕的原因印到 log，排查時才知道是哪一種情況
    if response.status_code >= 400:
        print(
            f"優惠碼驗證未通過：code={request.data.get('Promotion_code')} "
            f"user={request.data.get('User_id')} 原因={response.data.get('err')}"
        )
    return response


def _verify_coupon(request):
    promotion_code = canonical_promotion_code(request.data.get('Promotion_code'))
    user_id = request.data.get('User_id')

    if not promotion_code:
        return Response(
            {'success': False, 'err': 'Promotion_code 為必填'},
            status=status.HTTP_400_BAD_REQUEST
        )

    try:
        coupon = (
            CouponNew.objects
            .select_related(
                'kocmission__koc__user',
                'kocmission__application__campaign'
            )
            .get(promotion_code=promotion_code)
        )
    except CouponNew.DoesNotExist:
        return Response(
            {'success': False, 'err': '優惠碼不存在'},
            status=status.HTTP_404_NOT_FOUND
        )

    if coupon.status != 'active':
        return Response(
            {'success': False, 'err': '優惠碼未啟用或已失效'},
            status=status.HTTP_400_BAD_REQUEST
        )

    # 第一層：輸入優惠碼時就擋掉 KOC 自己的推廣碼。
    if _is_own_koc_coupon(coupon, user_id):
        return Response(
            {'success': False, 'err': '不可使用自己的推廣優惠碼'},
            status=status.HTTP_400_BAD_REQUEST
        )

    if user_id and has_used_coupon(user_id, promotion_code):
        return Response(
            {'success': False, 'err': COUPON_ALREADY_USED_ERROR},
            status=status.HTTP_400_BAD_REQUEST
        )

    try:
        campaign = coupon.kocmission.application.campaign
    except Exception:
        return Response(
            {'success': False, 'err': '優惠碼未綁定任何活動'},
            status=status.HTTP_400_BAD_REQUEST
        )

    if _is_campaign_promo_expired(campaign):
        # lazy write：讀到才順便把狀態寫回，不用額外排程
        coupon.status = 'expired'
        coupon.save(update_fields=['status'])
        return Response(
            {'success': False, 'err': '優惠碼已過期'},
            status=status.HTTP_400_BAD_REQUEST
        )

    campaign_products = CampaignProduct.objects.filter(campaign=campaign).select_related('product')

    if not campaign_products:
        return Response(
            {'success': False, 'err': '此優惠碼沒有適用的商品'},
            status=status.HTTP_400_BAD_REQUEST
        )

    # 折扣規則是每個商品各自在 CampaignProduct 裡的 discount_type/discount_value，
    # 不是 coupon 本身的欄位；promotion_code 只是啟用這個活動折扣的開關。
    product_discounts = [
        {
            'product_id': cp.product.product_id,
            'discount_type': cp.discount_type,
            'discount_value': float(cp.discount_value),
        }
        for cp in campaign_products
    ]

    return Response({
        'Coupon_id': coupon.coupon_id,
        'Promotion_code': coupon.promotion_code,
        'Campaign_id': str(campaign.campaign_id),
        'Campaign_name': campaign.name,
        'applicable_product_ids': [pd['product_id'] for pd in product_discounts],
        'product_discounts': product_discounts,
    }, status=status.HTTP_200_OK)


# ── 建立訪客資料 ──
@api_view(['POST'])
@permission_classes([AllowAny])
def create_guest(request):
    order_id = request.data.get('Order_id')

    if not order_id:
        return Response(
            {'success': False, 'err': 'Order_id 為必填'},
            status=status.HTTP_400_BAD_REQUEST
        )

    try:
        order = Order.objects.get(order_id=order_id, user_id=current_user_id(request))
    except Order.DoesNotExist:
        return Response(
            {'success': False, 'err': '訂單不存在'},
            status=status.HTTP_404_NOT_FOUND
        )

    guest = Guest.objects.create(order_id=order)

    return Response({
        'Guest_id': guest.guest_id,
        'Order_id': guest.order_id.order_id,
    }, status=status.HTTP_201_CREATED)


# 運費也是後端自己算，不採信前端傳的金額，理由同下面「後端重新計算金額」——
# 這兩個數字要跟 CheckoutPage.jsx 的 shippingAmount 保持一致，之後那邊改價要記得同步。
SHIPPING_FEE_HOME = Decimal('130')
SHIPPING_FEE_CVS = Decimal('65')


# ── 建立訂單 ──
@api_view(['POST'])
@permission_classes([AllowAny])
def create_order(request):
    user_id = request.data.get('User_id', None)
    promotion_code = canonical_promotion_code(request.data.get('Promotion_code')) or None
    items_data = request.data.get('items') or []

    # ============================
    # 收件資訊
    # ============================
    recipient_name = request.data.get('recipient')
    recipient_phone = request.data.get('recipient_phone')
    recipient_address = request.data.get('recipient_address')

    recipient_postal_code = (
        request.data.get('recipient_postal_code')
        or request.data.get('postal_code')
        or ''
    )
    recipient_city = (
        request.data.get('recipient_city')
        or request.data.get('city')
        or ''
    )
    recipient_district = (
        request.data.get('recipient_district')
        or request.data.get('district')
        or ''
    )

    # ============================
    # 配送資訊
    # ============================
    shipping_method = request.data.get('shipping_method', 'home')
    logistics_type = request.data.get('logistics_type')
    logistics_sub_type = request.data.get('logistics_sub_type')

    store_id = request.data.get('store_id')
    store_name = request.data.get('store_name')
    store_address = request.data.get('store_address')

    # ============================
    # 基本驗證
    # ============================
    if not user_id:
        return Response(
            {
                'success': False,
                'err': 'User_id 為必填，需登入會員才能下單'
            },
            status=status.HTTP_400_BAD_REQUEST
        )

    if not items_data:
        return Response(
            {
                'success': False,
                'err': 'items 為必填，訂單至少需要一項商品'
            },
            status=status.HTTP_400_BAD_REQUEST
        )

    # ============================
    # 收件人姓名驗證
    # 綠界物流限制：
    # 中文 2～5 個字；英文 4～10 個字元。
    # 前端會先驗證一次，後端仍需再驗證，避免繞過前端直接送 API。
    # ============================
    recipient_name = (recipient_name or '').strip()

    if not recipient_name:
        return Response(
            {
                'success': False,
                'err': '收件人姓名為必填'
            },
            status=status.HTTP_400_BAD_REQUEST
        )

    is_chinese_name = bool(
        re.fullmatch(r'[\u4e00-\u9fff]{2,5}', recipient_name)
    )

    is_english_name = bool(
        re.fullmatch(r'[A-Za-z]+(?: [A-Za-z]+)*', recipient_name)
    ) and 4 <= len(recipient_name) <= 10

    if not is_chinese_name and not is_english_name:
        return Response(
            {
                'success': False,
                'err': '收件人姓名格式不正確：中文請輸入 2～5 個字，英文請輸入 4～10 個字元'
            },
            status=status.HTTP_400_BAD_REQUEST
        )

    # ============================
    # 配送方式驗證
    # ============================
    if shipping_method not in ('home', 'cvs'):
        return Response(
            {
                'success': False,
                'err': 'shipping_method 必須為 home 或 cvs'
            },
            status=status.HTTP_400_BAD_REQUEST
        )

    # 宅配需要地址
    if shipping_method == 'home':
        if not recipient_address:
            return Response(
                {
                    'success': False,
                    'err': '宅配必須提供配送地址'
                },
                status=status.HTTP_400_BAD_REQUEST
            )

        # 後端統一配送類型
        logistics_type = 'HOME'

        if not logistics_sub_type:
            logistics_sub_type = 'TCAT'

    # 超商取貨需要門市資訊
    elif shipping_method == 'cvs':
        if not store_id:
            return Response(
                {
                    'success': False,
                    'err': '超商取貨必須選擇取貨門市'
                },
                status=status.HTTP_400_BAD_REQUEST
            )

        logistics_type = 'CVS'

        if not logistics_sub_type:
            logistics_sub_type = 'UNIMARTC2C'

        # 刷卡訂單累積未取貨達門檻，暫停超商取貨（見 api/unclaimed_packages.py）
        from api.unclaimed_packages import cvs_pickup_block_message
        block_message = cvs_pickup_block_message(current_user_id(request) or user_id)
        if block_message:
            return Response({'success': False, 'err': block_message}, status=status.HTTP_403_FORBIDDEN)

    # ============================
    # 商品資料
    # ============================
    product_ids = [
        item.get('Product_id')
        for item in items_data
    ]

    products_by_id = {
        p.product_id: p
        for p in Product.objects.prefetch_related('options').filter(
            product_id__in=product_ids
        )
    }

    # 組合商品要展開成組成商品再檢查一次總量（見 constants.find_stock_shortage）
    stock_lines = []

    for item in items_data:
        product_id = item.get('Product_id')

        try:
            quantity = int(
                item.get('Quantity') or 1
            )
        except (TypeError, ValueError):
            return Response(
                {
                    'success': False,
                    'err': f'商品 {product_id} 的數量格式錯誤'
                },
                status=status.HTTP_400_BAD_REQUEST
            )

        if quantity <= 0:
            return Response(
                {
                    'success': False,
                    'err': f'商品 {product_id} 的數量必須大於 0'
                },
                status=status.HTTP_400_BAD_REQUEST
            )

        product = products_by_id.get(
            product_id
        )

        if not product:
            return Response(
                {
                    'success': False,
                    'err': f'商品 {product_id} 不存在'
                },
                status=status.HTTP_400_BAD_REQUEST
            )

        # 有選項的商品（例如顏色）要帶 Option_id，庫存看選項自己的

        option, option_err = _resolve_product_option(product, item.get('Option_id'))

        if option_err:

            return option_err

        available = option.stock if option else product.stock

        if available < quantity:

            return Response(

                {

                    'success': False,

                    'err': f'{product.product_name}{f"（{option.name}）" if option else ""} 庫存不足'

                },

                status=status.HTTP_400_BAD_REQUEST

            )

        stock_lines.append((product, quantity, option.option_id if option else None))

        item['_option'] = option

    # 單項都夠，但「組合 + 組合裡的單品」一起買時，組成商品的總需求可能超過庫存
    shortages = find_stock_shortage(stock_lines)

    if shortages:
        return Response(
            {
                'success': False,
                'err': f'{"、".join(shortages)} 庫存不足'
            },
            status=status.HTTP_400_BAD_REQUEST
        )

    # ============================
    # 後端重新計算金額
    # ============================
    line_items = []

    # 買多優惠：同一筆訂單同商品不同選項的件數合計
    total_quantity_by_product = {}

    for item in items_data:
        product_id = item.get('Product_id')
        total_quantity_by_product[product_id] = (
            total_quantity_by_product.get(product_id, 0)
            + int(item.get('Quantity') or 1)
        )

    for item in items_data:
        product_id = item.get('Product_id')
        quantity = int(
            item.get('Quantity') or 1
        )

        product = products_by_id[
            product_id
        ]

        # 選項有自己的售價就用選項的，達到買多優惠件數就用級距的單價（見 product_options）
        unit_price = Decimal(
            quantity_unit_price(product, total_quantity_by_product[product_id], item.get('_option'))
        )

        base_subtotal = (
            unit_price * quantity
        )

        line_items.append({
            'product': product,
            'option': item.get('_option'),
            'quantity': quantity,
            'unit_price': unit_price,
            'base_subtotal': base_subtotal,
            'eligible': False,
            'final_subtotal': base_subtotal,
        })

    # ============================
    # 優惠碼
    # ============================
    if promotion_code:
        coupon = (
            CouponNew.objects
            .select_related(
                'kocmission__koc__user',
                'kocmission__application__campaign'
            )
            .filter(
                promotion_code=promotion_code
            )
            .first()
        )

        if not coupon:
            return Response(
                {
                    'success': False,
                    'err': '優惠碼不存在'
                },
                status=status.HTTP_400_BAD_REQUEST
            )

        if coupon.status != 'active':
            return Response(
                {
                    'success': False,
                    'err': '優惠碼未啟用或已失效'
                },
                status=status.HTTP_400_BAD_REQUEST
            )

        # 第二層：即使繞過 verify_coupon 直接打 create_order，
        # 也禁止 KOC 用自己的優惠碼建立訂單。
        if _is_own_koc_coupon(coupon, user_id):
            return Response(
                {
                    'success': False,
                    'err': '不可使用自己的推廣優惠碼'
                },
                status=status.HTTP_400_BAD_REQUEST
            )

        # 第二層：即使繞過 verify_coupon 也不能重複使用
        if has_used_coupon(user_id, promotion_code):
            return Response(
                {
                    'success': False,
                    'err': COUPON_ALREADY_USED_ERROR
                },
                status=status.HTTP_400_BAD_REQUEST
            )

        try:
            campaign = (
                coupon
                .kocmission
                .application
                .campaign
            )
        except Exception:
            return Response(
                {
                    'success': False,
                    'err': '優惠碼未綁定任何活動'
                },
                status=status.HTTP_400_BAD_REQUEST
            )

        if _is_campaign_promo_expired(
            campaign
        ):
            coupon.status = 'expired'

            coupon.save(
                update_fields=['status']
            )

            return Response(
                {
                    'success': False,
                    'err': '優惠碼已過期'
                },
                status=status.HTTP_400_BAD_REQUEST
            )

        campaign_products_by_product_id = {
            cp.product_id: cp
            for cp in CampaignProduct.objects.filter(
                campaign=campaign
            )
        }

        fixed_discount_lines = {}

        for line in line_items:
            campaign_product = (
                campaign_products_by_product_id.get(
                    line['product'].product_id
                )
            )

            # 商品不屬於活動
            if not campaign_product:
                continue

            line['eligible'] = True

            discount_value = (
                campaign_product.discount_value
            )

            if (
                campaign_product.discount_type
                == 'percentage'
            ):
                discounted = (
                    line['base_subtotal']
                    * (
                        Decimal('1')
                        - discount_value
                        / Decimal('100')
                    )
                )

            else:
                fixed_discount_lines.setdefault(
                    campaign_product.product_id,
                    (discount_value, [])
                )[1].append(line)
                continue

            line['final_subtotal'] = max(
                discounted,
                Decimal('0')
            ).quantize(
                Decimal('0.01'),
                rounding=ROUND_HALF_UP
            )

        for discount_value, lines in fixed_discount_lines.values():
            _apply_fixed_discount(lines, discount_value)

    items_total = sum(
        (
            line['final_subtotal']
            for line in line_items
        ),
        Decimal('0')
    ).quantize(
        Decimal('0.01'),
        rounding=ROUND_HALF_UP
    )

    shipping_fee = (
        SHIPPING_FEE_CVS
        if shipping_method == 'cvs'
        else SHIPPING_FEE_HOME
    )

    total_amount = items_total + shipping_fee

    # ============================
    # 建立訂單
    # ============================
    with transaction.atomic():

        # --------------------------
        # Address
        # --------------------------
        address = None

        if (
            recipient_name
            or recipient_phone
            or recipient_address
        ):
            address = Address.objects.create(
                user_id=user_id,
                recipient_name=(
                    recipient_name or ''
                ),
                phone=(
                    recipient_phone or ''
                ),

                # 宅配才寫真正配送地址
                # 超商取貨這裡不需要塞門市地址
                city=(
                    recipient_city
                    if shipping_method == 'home'
                    else ''
                ),
                district=(
                    recipient_district
                    if shipping_method == 'home'
                    else ''
                ),
                detail_address=(
                    recipient_address
                    if shipping_method == 'home'
                    else ''
                ),
                postal_code=(
                    recipient_postal_code
                    if shipping_method == 'home'
                    else ''
                ),
            )

        # --------------------------
        # Order
        # --------------------------
        order = Order.objects.create(
            user_id=user_id,
            promotion_code=(
                promotion_code or ''
            ),
            total_amount=total_amount,
            shipping_fee=shipping_fee,
            order_status='pending',
            payment_status='unpaid',
            shipping_status='unshipped',
            address=address,
        )

        # --------------------------
        # ShipmentInfo
        # --------------------------
        shipment = ShipmentInfo.objects.create(
            order=order,

            provider='ecpay',

            logistics_type=(
                logistics_type
            ),

            logistics_sub_type=(
                logistics_sub_type
            ),

            store_id=(
                store_id
                if shipping_method == 'cvs'
                else None
            ),

            store_name=(
                store_name
                if shipping_method == 'cvs'
                else None
            ),

            store_address=(
                store_address
                if shipping_method == 'cvs'
                else None
            ),

            # 還沒有真正呼叫綠界建立物流單，
            # 所以現在先不會有物流編號
            merchant_trade_no=None,
            ecpay_logistics_id=None,

            shipping_status='pending',
        )

        # --------------------------
        # OrderItem
        # --------------------------
        created_items = []

        for line in line_items:
            product = line['product']

            order_item = (
                OrderItem.objects.create(
                    order=order,
                    product=product,
                    quantity=line[
                        'quantity'
                    ],
                    unit_price=line[
                        'unit_price'
                    ],
                    subtotal=line[
                        'final_subtotal'
                    ],
                    option=line['option'],
                    option_name=line['option'].name if line['option'] else None,
                )
            )

            created_items.append(
                order_item
            )

        # 扣庫存：組合商品展開扣組成商品，並更新組合的可售組數
        deduct_stock_for_lines([
            (line['product'], line['quantity'], line['option'].option_id if line['option'] else None)
            for line in line_items
        ])

    # ============================
    # Response
    # ============================
    return Response(
        {
            'success': True,

            'orderId': str(
                order.order_id
            ),

            'orderStatus':
                order.order_status,

            'paymentStatus':
                order.payment_status,

            'shippingStatus':
                order.shipping_status,

            'totalAmount':
                float(
                    order.total_amount
                ),

            'shippingFee':
                float(
                    order.shipping_fee
                ),

            'itemCount':
                len(created_items),

            'shipment': {
                'shipmentId':
                    shipment.shipment_id,

                'provider':
                    shipment.provider,

                'logisticsType':
                    shipment.logistics_type,

                'logisticsSubType':
                    shipment.logistics_sub_type,

                'storeId':
                    shipment.store_id,

                'storeName':
                    shipment.store_name,

                'storeAddress':
                    shipment.store_address,

                'shippingStatus':
                    shipment.shipping_status,
            },
        },
        status=status.HTTP_201_CREATED
    )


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
        .select_related('product')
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
                    'option_name': item.option_name,
                    'image_url': item.product.image_url,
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


# ── 查看商品所屬活動 ──
@api_view(['GET'])
@permission_classes([AllowAny])
def get_product_campaign(request):
    product_id = request.query_params.get('Product_id')

    if not product_id:
        return Response({'success': False, 'err': 'Product_id 為必填'}, status=status.HTTP_400_BAD_REQUEST)

    try:
        campaign_product = CampaignProduct.objects.filter(product__product_id=product_id).first()
        if not campaign_product:
            return Response({'success': False, 'err': '找不到對應活動'}, status=status.HTTP_404_NOT_FOUND)

        campaign = Campaigns.objects.get(campaign_id=campaign_product.campaign_id)
        # 優惠折扣是 KOC 優惠碼給消費者的折扣，只有這個活動接案成功（申請通過）的 KOC 看得到；
        # 其他人（消費者、還沒接案的 KOC）只回傳 discount_unlocked=False，不帶折扣內容
        viewer_id = current_user_id(request)
        discount_unlocked = bool(viewer_id) and Application.objects.filter(
            campaign=campaign, koc__user_id=viewer_id, status='approved'
        ).exists()
        data = {
            'campaign_id': str(campaign.campaign_id),
            'name': campaign.name,
            'reward_type': campaign.reward_type,
            'discount_unlocked': discount_unlocked,
            'start_date': campaign.start_date,
            'end_date': campaign.end_date,
            'status': campaign.status,
        }
        if discount_unlocked:
            data['discount_type'] = campaign_product.discount_type
            data['discount_value'] = float(campaign_product.discount_value)
        return Response(data, status=status.HTTP_200_OK)
    except Exception:
        return Response({'success': False, 'err': internal_error_message('活動資料讀取失敗')}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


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