"""商城商品：分類、商品列表、店家頁、商品詳情與簡介附件、商品所屬活動"""

from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework import status
from django.utils import timezone
from api.shipping_fee import vendor_pays_shipping
from api.error_messages import internal_error_message
from api.models import Product, Campaigns, CampaignProduct, Vendor, ProductBundleItem, Application
from ..constants import PRODUCT_CATEGORY_CHOICES
from api.auth_tokens import current_user_id
from api.product_options import price_range, product_image_urls, serialize_options
from ._shared import _has_active_campaign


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

    vendors = {
        vendor.vendor_id: vendor
        for vendor in Vendor.objects.filter(vendor_id__in={p.vendor_id for p in products})
    }
    bundle_map = _bundle_items_map(products)
    result = [_serialize_shop_product(p, vendors.get(p.vendor_id), bundle_map) for p in products]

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


def _serialize_shop_product(p, vendor=None, bundle_map=None):
    return {
        'Product_id': p.product_id,
        'Vendor_id': p.vendor_id,
        'Vendor_name': vendor.company_name if vendor else p.vendor_id,
        # 廠商設定運費由廠商付：這家的商品消費者免運（見 api/shipping_fee.py）
        'vendor_pays_shipping': vendor_pays_shipping(vendor),
        'Product_name': p.product_name,
        'description': p.description,
        'price': p.price,
        'discounted_price': p.discounted_price,
        # 選項有不同售價時的範圍，列表顯示「NT$590 起」
        **dict(zip(('price_min', 'price_max'), price_range(p))),
        'stock': p.stock,
        # 每筆訂單最少要買幾件（預設 1），商品頁的數量從這裡起跳
        'min_order_quantity': p.min_order_quantity,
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
        'products': [_serialize_shop_product(p, vendor, bundle_map) for p in products],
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
        'vendor_pays_shipping': vendor_pays_shipping(vendor),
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
        'min_order_quantity': p.min_order_quantity,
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
