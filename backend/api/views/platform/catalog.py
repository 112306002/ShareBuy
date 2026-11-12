"""商品／活動上架：管理員代廠商操作商品、組合商品與活動，以及商品成本價設定"""
from decimal import Decimal, ROUND_HALF_UP

from django.db import transaction

from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework import status
from rest_framework import status as http_status

from api.models import (
    Vendor,
    Campaigns,
    AdminAuditLogs,
    Application,
    Product,
    OrderItem,
    CampaignProduct,
)

from api.views.constants import CAMPAIGN_PENDING_DISCOUNT
from ._roles import FINANCE_ADMIN_ROLES, admin_role_required, require_admin_role
from .vendor_finance import recalculate_cost_missing_receivables



# ==============================================================================
# 商品／活動管理：admin 代操任一廠商的商品與活動（複用 vendor.py 的 _impl 邏輯）
#
# vendor 在模組載入時就 `from .platform import ...`，所以這裡不能在檔案頂端
# `from api.views.vendor import ...`（會互相卡住造成 circular import）。改成在每個
# wrapper 內部才 import，執行到的時候兩個模組都已經載入完畢，不會有這個問題。
# ==============================================================================

# 上架人員（catalog）：代廠商上架商品、組合商品與活動，上架時一併填收貨成本價。
CATALOG_ADMIN_ROLES = {'super_admin', 'catalog'}
# KOC 接案申請一律由廠商審核（或活動交給平台時自動通過），平台端不再有審核接案申請的頁面。


def _catalog_cost_from_request(request):
    """
    上架時一併帶的成本價（cost_price，可省略）。
    回傳 (cost_price 或 None, None) 或 (None, 400 Response)；要在建立商品之前先檢查，
    避免商品建好了才發現成本價格式錯。
    """
    raw = request.data.get('cost_price')
    if raw in (None, ''):
        return None, None
    cost = _parse_cost_price(raw)
    if cost is None:
        return None, Response({
            'success': False,
            'err': '成本價必須是 0 以上的數字'
        }, status=status.HTTP_400_BAD_REQUEST)
    return cost, None


def _catalog_option_costs_from_request(request):
    """上架時各選項的成本價（選填，只有平台端能設定）。回傳 (costs 或 None, None) 或 (None, 400 Response)。"""
    from api.product_options import ProductOptionError, parse_option_costs

    try:
        return parse_option_costs(request.data), None
    except ProductOptionError as error:
        return None, Response({'success': False, 'err': str(error)}, status=status.HTTP_400_BAD_REQUEST)


def _apply_catalog_option_costs(response, product_id, costs):
    """商品建立或修改成功後，存各選項的成本價。"""
    from api.product_options import apply_option_costs

    if costs is None or not product_id or not getattr(response, 'data', {}).get('success', True) \
            or getattr(response, 'status_code', 200) >= 400:
        return
    product = Product.objects.filter(product_id=product_id).first()
    if product:
        apply_option_costs(product, costs)


def _apply_catalog_cost(response, admin_obj, product_id, cost_price):
    """商品／組合建立或修改成功後，把上架人員填的成本價存進去（共用財務設定成本價的邏輯）。"""
    if cost_price is None or not getattr(response, 'data', {}).get('success'):
        return response
    with transaction.atomic():
        product = Product.objects.select_for_update().get(product_id=product_id)
        response.data['resolved_receivable_count'] = _set_product_cost(admin_obj, product, cost_price)
    response.data['cost_price'] = float(cost_price)
    return response


@api_view(["GET"])
@permission_classes([AllowAny])
def admin_product_getlist(request):
    from api.views.vendor import _vendor_product_getlist_impl
    _, err = require_admin_role(request, CATALOG_ADMIN_ROLES, source='query')
    if err:
        return err
    # 商品列表本身就帶成本價（廠商端與平台端共用；廠商只能看、不能改）
    return _vendor_product_getlist_impl(request)


@api_view(["POST"])
@permission_classes([AllowAny])
def admin_product_create(request):
    from api.views.vendor import _vendor_product_create_impl
    admin_obj, err = require_admin_role(request, CATALOG_ADMIN_ROLES, source='data')
    if err:
        return err
    cost_price, err = _catalog_cost_from_request(request)
    if err:
        return err
    option_costs, err = _catalog_option_costs_from_request(request)
    if err:
        return err
    response = _vendor_product_create_impl(request, platform=True)
    _apply_catalog_option_costs(response, response.data.get('product_id'), option_costs)
    return _apply_catalog_cost(response, admin_obj, response.data.get('product_id'), cost_price)


@api_view(["POST"])
@permission_classes([AllowAny])
def admin_product_update(request):
    from api.views.vendor import _vendor_product_update_impl
    admin_obj, err = require_admin_role(request, CATALOG_ADMIN_ROLES, source='data')
    if err:
        return err
    cost_price, err = _catalog_cost_from_request(request)
    if err:
        return err
    option_costs, err = _catalog_option_costs_from_request(request)
    if err:
        return err
    response = _vendor_product_update_impl(request, platform=True)
    _apply_catalog_option_costs(response, response.data.get('product_id') or request.data.get('product_id'), option_costs)
    return _apply_catalog_cost(response, admin_obj, response.data.get('product_id') or request.data.get('product_id'), cost_price)


@api_view(["POST"])
@permission_classes([AllowAny])
def admin_product_update_status(request):
    from api.views.vendor import _vendor_product_update_status_impl
    _, err = require_admin_role(request, CATALOG_ADMIN_ROLES, source='data')
    if err:
        return err
    return _vendor_product_update_status_impl(request, platform=True)


@api_view(["POST"])
@permission_classes([AllowAny])
def admin_product_delete(request):
    from api.views.vendor import _vendor_product_delete_impl
    _, err = require_admin_role(request, CATALOG_ADMIN_ROLES, source='data')
    if err:
        return err
    return _vendor_product_delete_impl(request)


@api_view(["POST"])
@permission_classes([AllowAny])
def admin_product_upload_image(request):
    from api.views.vendor import _vendor_upload_image_impl
    _, err = require_admin_role(request, CATALOG_ADMIN_ROLES, source='data')
    if err:
        return err
    return _vendor_upload_image_impl(request)


@api_view(["POST"])
@permission_classes([AllowAny])
def admin_product_upload_description_file(request):
    from api.views.vendor import _upload_description_file_impl
    _, err = require_admin_role(request, CATALOG_ADMIN_ROLES, source='data')
    if err:
        return err
    return _upload_description_file_impl(request)


@api_view(["GET"])
@permission_classes([AllowAny])
def admin_bundle_getlist(request):
    from api.views.vendor import _vendor_bundle_getlist_impl
    _, err = require_admin_role(request, CATALOG_ADMIN_ROLES, source='query')
    if err:
        return err
    return _vendor_bundle_getlist_impl(request)


@api_view(["POST"])
@permission_classes([AllowAny])
def admin_bundle_create(request):
    from api.views.vendor import _vendor_bundle_create_impl
    admin_obj, err = require_admin_role(request, CATALOG_ADMIN_ROLES, source='data')
    if err:
        return err
    cost_price, err = _catalog_cost_from_request(request)
    if err:
        return err
    response = _vendor_bundle_create_impl(request, platform=True)
    return _apply_catalog_cost(response, admin_obj, response.data.get('bundle_id'), cost_price)


@api_view(["GET"])
@permission_classes([AllowAny])
def admin_campaign_getlist(request):
    from api.views.vendor import _vendor_campaign_getlist_impl
    _, err = require_admin_role(request, CATALOG_ADMIN_ROLES, source='query')
    if err:
        return err
    return _vendor_campaign_getlist_impl(request)


@api_view(["GET"])
@permission_classes([AllowAny])
def admin_campaign_pending_discount(request):
    """跨廠商列出廠商已送出、等平台設定優惠碼折扣的活動（設定好才上線）。"""
    _, err = require_admin_role(request, CATALOG_ADMIN_ROLES, source='query')
    if err:
        return err
    campaigns = (
        Campaigns.objects
        .filter(status=CAMPAIGN_PENDING_DISCOUNT)
        .select_related('vendor')
        .prefetch_related('campaign_products__product')
        .order_by('start_date')
    )
    return Response({
        'success': True,
        'campaigns': [
            {
                'campaign_id': str(campaign.campaign_id),
                'name': campaign.name,
                'vendor_id': campaign.vendor_id,
                'vendor_name': campaign.vendor.company_name,
                'product_names': [cp.product.product_name for cp in campaign.campaign_products.all()],
                'start_date': campaign.start_date.date().isoformat(),
            }
            for campaign in campaigns
        ],
    })


@api_view(["GET"])
@permission_classes([AllowAny])
def admin_product_discount_suggestion(request):
    """平台設定優惠碼折扣時，表單帶入的公式建議值（見 api/discount_suggestion.py）。"""
    from api.discount_suggestion import suggest_discount

    _, err = require_admin_role(request, CATALOG_ADMIN_ROLES, source='query')
    if err:
        return err
    product = Product.objects.filter(product_id=request.query_params.get('product_id')).first()
    if not product:
        return Response({'success': False, 'err': '找不到商品'}, status=http_status.HTTP_404_NOT_FOUND)
    return Response({'success': True, 'err': '', **suggest_discount(product)})


def _review_mode_from_request(request):
    """上架人員設定的審核方式（廠商審核／交給平台）；沒帶就不改。"""
    review_mode = request.data.get('review_mode')
    if review_mode in (None, ''):
        return None, None
    if review_mode not in ('vendor', 'platform'):
        return None, Response({'success': False, 'err': '處理方式只能是廠商確認或平台自動加入'},
                              status=http_status.HTTP_400_BAD_REQUEST)
    return review_mode, None


def _set_campaign_review_mode(campaign_id, review_mode):
    """
    寫入活動的審核方式。改成交給平台時，還在等廠商審核的申請一併自動通過（名額滿了的留給平台處理）。
    回傳這次自動通過幾筆。
    """
    from api.views.vendor import auto_approve_application

    campaign = Campaigns.objects.filter(campaign_id=campaign_id).first()
    if not campaign:
        return 0
    if campaign.review_mode != review_mode:
        campaign.review_mode = review_mode
        campaign.save(update_fields=['review_mode'])
    if review_mode != 'platform':
        return 0
    pending = Application.objects.filter(campaign=campaign, status='pending').select_related('campaign', 'koc__user')
    return sum(1 for application in pending.order_by('created_at', 'application_id') if auto_approve_application(application))


@api_view(["POST"])
@permission_classes([AllowAny])
def admin_campaign_create(request):
    from api.views.vendor import _vendor_campaign_create_impl
    admin_obj, err = require_admin_role(request, CATALOG_ADMIN_ROLES, source='data')
    if err:
        return err
    cost_price, err = _catalog_cost_from_request(request)
    if err:
        return err
    review_mode, err = _review_mode_from_request(request)
    if err:
        return err
    response = _vendor_campaign_create_impl(request, platform=True)
    if response.data.get('success') and review_mode:
        _set_campaign_review_mode(response.data.get('campaign_id'), review_mode)
    # 只有「建立活動時一併建立的新商品」才套用這裡的成本價；綁既有商品不會改它原本的成本價
    if not response.data.get('product_created'):
        return response
    return _apply_catalog_cost(response, admin_obj, response.data.get('product_id'), cost_price)


@api_view(["POST"])
@permission_classes([AllowAny])
def admin_campaign_update(request):
    from api.views.vendor import _vendor_campaign_update_impl
    _, err = require_admin_role(request, CATALOG_ADMIN_ROLES, source='data')
    if err:
        return err
    review_mode, err = _review_mode_from_request(request)
    if err:
        return err
    response = _vendor_campaign_update_impl(request, platform=True)
    if response.data.get('success') and review_mode:
        response.data['auto_approved_count'] = _set_campaign_review_mode(request.data.get('campaign_id'), review_mode)
    return response


@api_view(["POST"])
@permission_classes([AllowAny])
def admin_campaign_delete(request):
    from api.views.vendor import _vendor_campaign_delete_impl
    _, err = require_admin_role(request, CATALOG_ADMIN_ROLES, source='data')
    if err:
        return err
    return _vendor_campaign_delete_impl(request)


@api_view(["POST"])
@permission_classes([AllowAny])
def admin_campaign_delist(request):
    from api.views.vendor import _delist_campaign_impl
    _, err = require_admin_role(request, CATALOG_ADMIN_ROLES, source='data')
    if err:
        return err
    return _delist_campaign_impl(request, platform=True)


@api_view(["POST"])
@permission_classes([AllowAny])
def admin_campaign_relist(request):
    from api.views.vendor import _relist_campaign_impl
    _, err = require_admin_role(request, CATALOG_ADMIN_ROLES, source='data')
    if err:
        return err
    return _relist_campaign_impl(request, platform=True)


# ==============================================================================
# 商品收貨成本價：平台跟廠商談好之後由平台端設定，貨款依「成本價 × 件數」月結撥給廠商
# GET  /platform/products/costs   商品成本價列表（可用 vendor_id、missing_only=1 篩選）
# POST /platform/products/cost    設定單一商品成本價，並重算還在等成本價的貨款
# ==============================================================================

def _parse_cost_price(value):
    try:
        cost = Decimal(str(value)).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
    except (ArithmeticError, ValueError, TypeError):
        return None
    if not cost.is_finite() or cost < 0 or cost >= Decimal('100000000'):
        return None
    return cost


def _set_product_cost(admin_obj, product, cost_price):
    """
    設定商品成本價、重算還在等成本價的貨款並留下操作紀錄；回傳重算的貨款數。
    呼叫端要在 transaction.atomic() 裡、先 select_for_update 鎖住商品。
    只影響「之後」完成的訂單與還停在待設定成本價的貨款；
    已經計算過成本價的訂單維持當時的快照，不會被回頭改寫。
    """
    previous = product.cost_price
    if previous is not None and Decimal(str(previous)) == cost_price:
        return 0
    product.cost_price = cost_price
    product.save(update_fields=['cost_price'])

    resolved = recalculate_cost_missing_receivables(product)

    AdminAuditLogs.objects.create(
        admin_id=admin_obj,
        action_type='update_product_cost',
        vendor=Vendor.objects.filter(vendor_id=product.vendor_id).first(),
        tasks_id=str(product.product_id),
        action_reason=(
            f'商品「{product.product_name}」成本價 '
            f'{"未設定" if previous is None else f"NT$ {previous}"} → NT$ {cost_price}'
            + (f'，重算 {resolved} 筆待設定成本價的貨款' if resolved else '')
        ),
    )
    return resolved


@api_view(['GET'])
@permission_classes([AllowAny])
def admin_list_product_costs(request):
    _admin_obj, err = require_admin_role(request, FINANCE_ADMIN_ROLES, source='query')
    if err:
        return err

    products = Product.objects.all().order_by('vendor_id', 'product_id')
    vendor_id = request.query_params.get('vendor_id')
    if vendor_id:
        products = products.filter(vendor_id=vendor_id)
    if request.query_params.get('missing_only') in ('1', 'true'):
        products = products.filter(cost_price__isnull=True)

    vendor_names = dict(Vendor.objects.values_list('vendor_id', 'company_name'))

    # 每個商品有幾筆貨款正在等它的成本價，讓財務知道先補哪些
    waiting = {}
    for product_id in (
        OrderItem.objects
        .filter(
            unit_cost__isnull=True,
            order__vendor_receivables__status='cost_missing',
        )
        .values_list('product_id', flat=True)
    ):
        waiting[product_id] = waiting.get(product_id, 0) + 1

    return Response({
        'success': True,
        'err': '',
        'products': [
            {
                'Product_id': p.product_id,
                'Product_name': p.product_name,
                'Vendor_id': p.vendor_id,
                'Vendor_name': vendor_names.get(p.vendor_id, ''),
                'Price': p.price,
                'Discounted_price': p.discounted_price,
                'Cost_price': float(p.cost_price) if p.cost_price is not None else None,
                'Is_bundle': p.is_bundle,
                'Status': p.status,
                'Waiting_receivable_count': waiting.get(p.product_id, 0),
            }
            for p in products
        ],
    }, status=status.HTTP_200_OK)


@api_view(['POST'])
@permission_classes([AllowAny])
def admin_update_product_cost(request):
    admin_obj, err = require_admin_role(request, FINANCE_ADMIN_ROLES, source='data')
    if err:
        return err

    cost_price = _parse_cost_price(request.data.get('cost_price'))
    if cost_price is None:
        return Response({
            'success': False,
            'err': '成本價必須是 0 以上的數字'
        }, status=status.HTTP_400_BAD_REQUEST)

    with transaction.atomic():
        try:
            product = Product.objects.select_for_update().get(product_id=request.data.get('product_id'))
        except (Product.DoesNotExist, ValueError, TypeError):
            return Response({
                'success': False,
                'err': '找不到這個商品'
            }, status=status.HTTP_404_NOT_FOUND)

        resolved = _set_product_cost(admin_obj, product, cost_price)

    return Response({
        'success': True,
        'err': '',
        'product_id': product.product_id,
        'cost_price': float(cost_price),
        'resolved_receivable_count': resolved,
        'warning': (
            '成本價高於商品售價，平台每賣出一件都會虧損'
            if cost_price > Decimal(str(product.discounted_price or product.price or 0))
            else ''
        ),
    }, status=status.HTTP_200_OK)


# ==============================================================================
# 商品定價：售價由平台決定（見 api/vendor_pricing.py），廠商只能填建議售價。
# POST /platform/product/setPrice
# Body: Admin_id, product_id, price, discounted_price（選填，要低於售價）, cost_price（選填）
# 一般商品、組合商品都用這支；待定價的商品定價後直接上架。
# 選項售價、買多優惠請用平台端的商品編輯。
# ==============================================================================

def _parse_selling_price(value, label, required):
    if value in (None, ''):
        return None, (f'請填寫{label}' if required else None)
    try:
        price = int(value)
    except (TypeError, ValueError):
        return None, f'{label}要填整數'
    if price <= 0:
        return None, f'{label}要大於 0'
    return price, None


@api_view(['POST'])
@permission_classes([AllowAny])
def admin_set_product_price(request):
    from api.product_options import ProductOptionError, validate_quantity_prices
    from api.vendor_pricing import PENDING_PRICE, notify_vendor_priced

    admin_obj, err = require_admin_role(request, CATALOG_ADMIN_ROLES, source='data')
    if err:
        return err

    price, error = _parse_selling_price(request.data.get('price'), '售價', required=True)
    if not error:
        discounted_price, error = _parse_selling_price(request.data.get('discounted_price'), '優惠價', required=False)
    if not error and discounted_price is not None and discounted_price >= price:
        error = '優惠價要低於售價'
    if error:
        return Response({'success': False, 'err': error}, status=status.HTTP_400_BAD_REQUEST)
    cost_price, err = _catalog_cost_from_request(request)
    if err:
        return err

    try:
        with transaction.atomic():
            try:
                product = Product.objects.select_for_update().get(product_id=request.data.get('product_id'))
            except (Product.DoesNotExist, ValueError, TypeError):
                return Response({'success': False, 'err': '找不到這個商品'}, status=status.HTTP_404_NOT_FOUND)

            selling = discounted_price or price
            fixed = (
                CampaignProduct.objects
                .filter(product=product, discount_type='fixed', campaign__status__in=('active', CAMPAIGN_PENDING_DISCOUNT))
                .select_related('campaign')
                .first()
            )
            if fixed is not None and fixed.discount_value >= selling:
                return Response({
                    'success': False,
                    'err': f'活動「{fixed.campaign.name}」的優惠碼折 {fixed.discount_value} 元，售價要高於折扣金額',
                }, status=status.HTTP_400_BAD_REQUEST)

            previous = (product.price, product.discounted_price, product.status)
            product.price = price
            product.discounted_price = discounted_price
            if product.status == PENDING_PRICE:
                product.status = 'active'
            product.save(update_fields=['price', 'discounted_price', 'status'])
            validate_quantity_prices(product)

            AdminAuditLogs.objects.create(
                admin_id=admin_obj,
                action_type='set_product_price',
                vendor=Vendor.objects.filter(vendor_id=product.vendor_id).first(),
                tasks_id=str(product.product_id),
                action_reason=(
                    f'商品「{product.product_name}」'
                    + ('定價' if previous[2] == PENDING_PRICE else '改價')
                    + f'：售價 NT$ {price}'
                    + (f'、優惠價 NT$ {discounted_price}' if discounted_price else '')
                    + (f'（廠商建議售價 NT$ {product.suggested_price}）' if product.suggested_price else '')
                ),
            )
            resolved = _set_product_cost(admin_obj, product, cost_price) if cost_price is not None else 0
    except ProductOptionError as error:
        return Response({'success': False, 'err': str(error)}, status=status.HTTP_400_BAD_REQUEST)

    first_time = previous[2] == PENDING_PRICE
    if first_time or previous[:2] != (price, discounted_price):
        notify_vendor_priced(product, first_time=first_time)

    cost = product.cost_price
    return Response({
        'success': True,
        'err': '',
        'product_id': product.product_id,
        'price': product.price,
        'discounted_price': product.discounted_price,
        'status': product.status,
        'cost_price': float(cost) if cost is not None else None,
        'resolved_receivable_count': resolved,
        'warning': (
            '成本價高於商品售價，平台每賣出一件都會虧損'
            if cost is not None and cost > Decimal(str(selling)) else ''
        ),
    }, status=status.HTTP_200_OK)


# ==============================================================================
# 上架工作台：上架人員登入後首頁的待辦（跨所有廠商）
# GET /platform/catalog/dashboard
# - 待定價商品：廠商新增、還在等平台定價的商品（全部列出，最多 CATALOG_DASHBOARD_LIMIT 筆）
# - 待設定折扣的活動：廠商送出、等平台設定優惠碼折扣才上線
# ==============================================================================

CATALOG_DASHBOARD_LIMIT = 100
REVIEW_PREVIEW = 5


@api_view(['GET'])
@permission_classes([AllowAny])
@admin_role_required(CATALOG_ADMIN_ROLES)
def admin_catalog_dashboard(request):
    from api.vendor_pricing import PENDING_PRICE

    vendor_names = dict(Vendor.objects.values_list('vendor_id', 'company_name'))
    pending_products = Product.objects.filter(status=PENDING_PRICE).order_by('product_id')
    pending_campaigns = (
        Campaigns.objects.filter(status=CAMPAIGN_PENDING_DISCOUNT)
        .select_related('vendor')
        .prefetch_related('campaign_products__product')
        .order_by('start_date')
    )

    def product_pending_price(campaign):
        rows = list(campaign.campaign_products.all())
        return bool(rows) and rows[0].product.status == PENDING_PRICE

    return Response({
        'success': True,
        'err': '',
        'counts': {
            'pending_price': pending_products.count(),
            'pending_discount': pending_campaigns.count(),
        },
        'pending_price': [
            {
                'product_id': product.product_id,
                'product_name': product.product_name,
                'vendor_id': product.vendor_id,
                'vendor_name': vendor_names.get(product.vendor_id, ''),
                'suggested_price': product.suggested_price,
                'cost_price': float(product.cost_price) if product.cost_price is not None else None,
                'is_bundle': product.is_bundle,
                'image_url': product.image_url or '',
            }
            for product in pending_products[:CATALOG_DASHBOARD_LIMIT]
        ],
        'pending_discount': [
            {
                'campaign_id': str(campaign.campaign_id),
                'name': campaign.name,
                'vendor_id': campaign.vendor_id,
                'vendor_name': campaign.vendor.company_name if campaign.vendor else '',
                'start_date': campaign.start_date,
                # 商品還沒定價的話，要先定價才能設定折扣上線
                'product_pending_price': product_pending_price(campaign),
            }
            for campaign in pending_campaigns[:REVIEW_PREVIEW]
        ],
    }, status=status.HTTP_200_OK)
