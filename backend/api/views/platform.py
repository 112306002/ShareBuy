import functools
import logging
import csv
import io
from django.conf import settings
from django.http import HttpResponse
from django.contrib.auth.hashers import check_password, make_password
from decimal import Decimal, ROUND_HALF_UP
from datetime import date, timedelta

from django.utils import timezone
from django.db import transaction
from django.db.models import Sum

from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework import status
from rest_framework import status as http_status

from api.error_messages import internal_error_message, serializer_error_message
from api.models import (
    User,
    Vendor,
    VendorWallet,
    Campaigns,
    Order,
    ShipmentInfo,
    Transactions,
    ServiceTickets,
    KOCMissionNew,
    CouponNew,
    CampaignParticipants,
    Admins,
    AdminAuditLogs,
    KOC,
    Application,
    CampaignProduct,
    Product,
    Earnings,
    OrderItem,
    KocWallet,
    RemunerationForm,
    RemunerationFormFile,
    UnclaimedPackage,
    VendorPayouts,
    VendorReceivable,
    VendorReceivablePayout,
    VendorPayoutBatch,
    VendorPayoutAdjustment,
    VendorFeeInvoice,
    Payouts,
    ReturnRequest,
    Submissions,
    PayoutSignature,
    CouponDisableRequest,
)

from api.serializers import KOCApproveSerializer, KOCRejectSerializer
from api.views.constants import CAMPAIGN_PENDING_DISCOUNT, ROLE_CODE_MAP, STAGE_CODE_MAP, SUBMISSION_REMINDER_DAYS, EARNINGS_STATUS_CODE_MAP, EARNINGS_STATUS_CHOICES_MAP, REMUNERATION_SERVICE_CONTENT, RETURN_REQUEST_WINDOW_DAYS, is_return_window_open, has_unresolved_return_request, sync_expired_promoting_missions, KOC_COMMISSION_RATE_PERCENT, MIN_PAYOUT_AMOUNT
from api.emails import send_koc_approval_email, send_vendor_approval_email, send_tax_form_rejected_email
from api.bank_accounts import mask_bank_account
from api.views.admin_auth import record_admin_login
from api.notifications import create_notification
from api.payout_signature import (
    create_payout_signature,
    serialize_payout_signature,
    store_signature_image,
    validate_signature_request,
)
from payments.services import pick_relevant_payment
from api.koc_commission import (
    commission_amount_for,
    commission_month_of,
    get_month_quantity,
    quote_new_earning,
)
from api.views.koc import _get_undeclared_amount, _get_unapproved_declared_amount
from api.koc_performance import koc_campaign_performance
from api.auth_tokens import current_id
from api.tax_form_files import file_response, serialize_tax_form_file

logger = logging.getLogger(__name__)


# ==============================================================================
# 財務相關 admin API 的共用權限檢查
#
# 背景：AdminLogin.jsx 的「登入身分權限」選單有 Super Admin / Reviewer / Finance
# 三種角色，Finance 的定位是「財務員，僅看帳與審核」。但底下這些會動到金流的
# admin API 原本完全沒檢查角色，只要帶得出存在的 Admin_id 就能呼叫——代表一個
# Reviewer 帳號一樣能結算分潤、確認撥款。這支統一補上角色檢查。
#
# 目前只針對「金流」相關的 admin API 做角色限制（Admins.role 必須是
# 'Super Admin' 或 'Finance' 才放行），KOC/廠商審核那些非金流的 admin API
# 這次沒有動，範圍限定在這次討論的 AdminFinance.jsx 相關端點。
# ==============================================================================

FINANCE_ADMIN_ROLES = {'super_admin', 'finance'}

# 撥款（廠商貨款月結、KOC 分潤撥款）同樣由 finance / super_admin 處理，
# 但每次確認撥款都必須完成電子簽核（見 api/payout_signature.py）。

# KOC / 廠商的核准、退回只有 super_admin / reviewer 能做（finance 不負責審核）。
REVIEW_ADMIN_ROLES = {'super_admin', 'reviewer'}

# 平台客服（support）：退貨處理，以及廠商／消費者／KOC 的客服聊天室
SUPPORT_ADMIN_ROLES = {'super_admin', 'support'}
# 每個管理員角色都能用的頁面（平台總覽、操作紀錄等）
ALL_ADMIN_ROLES = {'super_admin', 'reviewer', 'finance', 'catalog', 'support'}
# 廠商列表：審核員管理廠商、上架人員選擇要代哪家廠商上架都會用到
VENDOR_LIST_ADMIN_ROLES = {'super_admin', 'reviewer', 'catalog'}


def admin_role_required(allowed_roles):
    """
    放在 @api_view 底下的權限裝飾器：GET 從 query string、其他方法從 body 讀 Admin_id，
    角色不在 allowed_roles 就直接回 400／403／404，不會執行 view 本身。
    """
    def decorator(view):
        @functools.wraps(view)
        def wrapped(request, *args, **kwargs):
            source = 'query' if request.method == 'GET' else 'data'
            _admin_obj, err = require_admin_role(request, allowed_roles, source=source)
            if err:
                return err
            return view(request, *args, **kwargs)
        return wrapped
    return decorator


def reject_unless_review_admin(admin_obj):
    """審核類 API 已經自己取到 admin_obj 時用；角色不對回傳 403 Response，通過回傳 None。"""
    if normalize_admin_role(admin_obj.role) in REVIEW_ADMIN_ROLES:
        return None
    return Response({
        'success': False,
        'err': f'此帳號角色「{admin_obj.role}」無權限執行此操作'
    }, status=status.HTTP_403_FORBIDDEN)


def normalize_admin_role(value):
    """把 Super Admin / super admin / super_admin 統一成 super_admin。"""
    return (
        (value or '')
        .strip()
        .lower()
        .replace(' ', '_')
    )


def require_admin_role(request, allowed_roles, source='data'):
    """
    共用權限檢查：確認這個請求帶的 Admin_id 存在，且該管理員的 role 在允許清單裡。
    source='data'：從 POST body 抓 Admin_id（給寫入類 API 用）
    source='query'：從 query string 抓 Admin_id（給 GET 類 API 用）

    回傳 (admin_obj, None) 代表通過檢查；
    回傳 (None, Response) 代表沒通過，呼叫端要直接把這個 Response 回傳給前端、
    不能繼續往下執行。
    """
    params = request.data if source == 'data' else request.query_params
    # 沒帶 Admin_id 就用登入 token 的管理員（AuthTokenMiddleware 已確認兩者一致），
    # 角色檢查不會因為少帶參數就被跳過
    admin_id = params.get('Admin_id') or params.get('admin_id') or current_id(request, 'admin')

    if not admin_id:
        return None, Response({
            'success': False,
            'err': 'Admin_id is required'
        }, status=status.HTTP_400_BAD_REQUEST)

    try:
        admin_obj = Admins.objects.get(admin_id=admin_id)
    except Admins.DoesNotExist:
        return None, Response({
            'success': False,
            'err': 'Admin not found'
        }, status=status.HTTP_404_NOT_FOUND)

    # 比對時忽略大小寫跟前後空白，避免手動建立的測試資料（例如 "super admin"
    # 或 "Super Admin " 多一個空格）誤判成沒有權限。allowed_roles 也用同一套
    # 正規化處理，所以呼叫端傳 {'Super Admin', 'Finance'} 這種原始寫法即可。
    normalized_role = normalize_admin_role(admin_obj.role)
    normalized_allowed = {
        normalize_admin_role(role)
        for role in allowed_roles
    }

    if normalized_role not in normalized_allowed:
        return None, Response({
            'success': False,
            'err': f'此帳號角色「{admin_obj.role}」無權限執行此操作'
        }, status=status.HTTP_403_FORBIDDEN)

    return admin_obj, None


# ==============================================================================
# 商品／活動管理：admin 代操任一廠商的商品與活動（複用 vendor.py 的 _impl 邏輯）
#
# vendor.py 在模組載入時就 `from .platform import ...`，所以這裡不能在檔案頂端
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
    response = _vendor_product_create_impl(request)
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
    response = _vendor_product_update_impl(request)
    _apply_catalog_option_costs(response, response.data.get('product_id') or request.data.get('product_id'), option_costs)
    return _apply_catalog_cost(response, admin_obj, response.data.get('product_id') or request.data.get('product_id'), cost_price)


@api_view(["POST"])
@permission_classes([AllowAny])
def admin_product_update_status(request):
    from api.views.vendor import _vendor_product_update_status_impl
    _, err = require_admin_role(request, CATALOG_ADMIN_ROLES, source='data')
    if err:
        return err
    return _vendor_product_update_status_impl(request)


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
    response = _vendor_bundle_create_impl(request)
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
# 訂單分潤計算（原本位於 vendor.py，依需求搬移到平台端統一管理）
# ==============================================================================

def _placed_within_promo_period(order, coupon):
    campaign = coupon.kocmission.application.campaign
    deadline = campaign.end_date + timedelta(days=campaign.promo_days or 0)
    return order.created_at <= deadline


def _placed_before_platform_close(order, coupon):
    """平台強制終止任務、活動提前結束前下的訂單：消費者是正常用碼購買，仍要給分潤"""
    mission = coupon.kocmission
    return bool(
        mission and mission.end_reason in ('admin_closed', 'campaign_delisted')
        and coupon.deactivated_at and order.created_at <= coupon.deactivated_at
    )


def _is_fully_refunded(order):
    return (
        order.payment_status == 'refunded'
        or order.return_requests.filter(status='refunded', order_item__isnull=True).exists()
    )


def calculate_order_commission(order):
    """訂單完成後建立 KOC 分潤（見 api/koc_commission.py）。

    訂單完成時直接建立 withdrawable 的 Earnings，並計入 KOCWallet.balance_available，
    解凍時點就是訂單完成。KOC 分潤全部由平台負擔，不向廠商收取。
    分潤基礎只計算該 Campaign 綁定、且屬於該 Campaign Vendor 的商品小計，不含運費。
    分潤率與金額由 quote_new_earning 依活動設定的分潤方式（固定／廠商自訂階層式累進／
    舊活動的平台統一級距）算出，用「當下累計件數」算完就直接定案、永久鎖定：之後同任務
    同月其他訂單讓件數跨級距，只影響「之後才建立」的分潤，不會回頭調整這一筆——因為這
    一筆可能已經解凍、甚至已經被提領走了。
    """
    promotion_code = (order.promotion_code or "").strip()
    if not promotion_code:
        return {"created": False, "earning_id": None, "commission_amount": 0, "message": "訂單未使用優惠碼"}

    try:
        coupon = (CouponNew.objects
                  .select_related("kocmission__koc__user", "kocmission__application__campaign__vendor")
                  .get(promotion_code=promotion_code))
    except CouponNew.DoesNotExist:
        return {"created": False, "earning_id": None, "commission_amount": 0, "message": "找不到優惠碼"}

    # 活動到期（expired）不影響到期前下的訂單：消費者是正常用碼購買，只是活動結束後才完成。
    # 其他非啟用狀態（KOC 退貨、平台終止、核准停用、帳號刪除）是刻意停止，不計分潤
    if coupon.status == "expired":
        if not _placed_within_promo_period(order, coupon):
            return {"created": False, "earning_id": None, "commission_amount": 0, "message": "訂單在優惠碼效期後才成立"}
    elif coupon.status != "active" and not _placed_before_platform_close(order, coupon):
        return {"created": False, "earning_id": None, "commission_amount": 0, "message": "優惠碼尚未啟用"}

    if _is_fully_refunded(order):
        return {"created": False, "earning_id": None, "commission_amount": 0, "message": "訂單已退款"}

    mission = coupon.kocmission
    if not mission or not mission.koc_id or not mission.koc or not mission.koc.user:
        raise ValueError("找不到 KOC 對應資料")

    # 第三層保險：
    # 歷史訂單、直接改資料或其他繞過 checkout 的情況，
    # 只要下單者就是優惠碼所屬 KOC，就不建立 Earnings。
    if (
        order.user_id
        and str(order.user_id) == str(mission.koc.user_id)
    ):
        return {
            "created": False,
            "earning_id": None,
            "commission_amount": 0,
            "message": "KOC 自購訂單不計算分潤",
        }

    existing = Earnings.objects.filter(order=order, kocmission=mission).first()
    if existing:
        return {
            "created": False,
            "earning_id": existing.earnings_id,
            "commission_amount": existing.amount,
            "message": "此訂單已計算過分潤",
        }

    campaign = mission.application.campaign
    campaign_product_ids = set(
        CampaignProduct.objects.filter(campaign=campaign).values_list("product_id", flat=True)
    )
    eligible_items = OrderItem.objects.filter(
        order=order,
        product_id__in=campaign_product_ids,
        product__vendor_id=campaign.vendor_id,
    )
    # 補算舊訂單時可能已經有單品項退款，退掉的件數不算
    commission_base = Decimal('0.00')
    item_quantity = 0
    for item in eligible_items:
        quantity = item.quantity or 0
        kept = quantity - _refunded_quantity(item)
        if kept > 0:
            commission_base += (Decimal(str(item.subtotal)) * kept / quantity).quantize(Decimal('0.01'))
            item_quantity += kept
    if commission_base <= 0:
        return {"created": False, "earning_id": None, "commission_amount": 0, "message": "沒有符合活動的訂單商品"}

    commission_month = commission_month_of(order.completed_at)

    with transaction.atomic():
        # 依活動的分潤方式（固定／階層式累進／舊活動的平台級距）算出這筆的分潤率與金額，
        # 用「當下累計件數」算完就直接定案、永久鎖定。不再呼叫 recalculate_mission_month
        # 整月重算——Earnings 建立時就是 withdrawable，可能已經解凍、甚至已被提領，不能
        # 再回頭調整金額（見 koc_commission 模組 docstring）。
        start_quantity = get_month_quantity(mission, commission_month)
        commission_rate, commission_amount = quote_new_earning(
            mission, commission_month, commission_base, item_quantity
        )

        earning = Earnings.objects.create(
            user=mission.koc.user,
            kocmission=mission,
            order=order,
            amount=commission_amount,
            original_amount=commission_amount,
            status=EARNINGS_STATUS_CHOICES_MAP["withdrawable"],
            commission_base=commission_base,
            item_quantity=item_quantity,
            commission_rate=commission_rate,
            commission_month=commission_month,
            commission_start_quantity=start_quantity,
        )
        wallet, _ = KocWallet.objects.select_for_update().get_or_create(koc=mission.koc)
        wallet.balance_available += commission_amount
        wallet.save(update_fields=["balance_available", "updated_at"])
        Transactions.objects.create(
            koc_wallet=wallet,
            type="reward_withdrawable",
            amount=commission_amount,
            reference_type="earning",
            reference_id=str(earning.earnings_id),
        )
        coupon.usage_count = (coupon.usage_count or 0) + 1
        coupon.save(update_fields=["usage_count"])

    return {
        "created": True,
        "earning_id": earning.earnings_id,
        "commission_amount": earning.amount,
        "commission_base": str(commission_base),
        "commission_rate": str(earning.commission_rate),
        "message": "分潤已建立，可直接提領",
    }


# ==============================================================================
# Vendor 貨款（ShareBuy → Vendor）
#
# 金流：消費者付款全部由 ShareBuy 代收；ShareBuy 依「跟廠商談好的收貨成本價」
# 每月結算撥給廠商（VendorReceivable → VendorPayoutBatch），不再向廠商收服務費。
#
#   VendorReceivable.goods_amount = Σ（品項件數 − 已退款件數）× 成本價
#
# 成本價在訂單完成、建立貨款當下快照到 OrderItem.unit_cost，之後平台調整
# Product.cost_price 不影響已賣出的訂單。商品還沒設定成本價時，貨款先記成
# 'cost_missing'（待設定成本價）不進月結；平台補上成本價後由
# recalculate_cost_missing_receivables 重算。
# 運費目前不納入 Vendor 貨款，shipping_amount 先記 0。
# ==============================================================================

def _refunded_quantity(order_item):
    """這個品項已經退款完成的件數（單品項退貨）；整張訂單退款另外由貨款狀態處理。"""
    total = 0
    for rr in order_item.return_requests.filter(status='refunded'):
        total += rr.quantity or order_item.quantity or 0
    return min(total, order_item.quantity or 0)


def _vendor_goods_amount(items):
    """
    依成本價計算一個 Vendor 在這張訂單的貨款，並把成本價快照寫進 OrderItem.unit_cost。
    回傳 (goods_amount, cost_missing)；有任何品項沒有成本價時 cost_missing=True、金額記 0。
    """
    cost_missing = False
    goods_amount = Decimal('0.00')
    from api.product_options import option_or_product_cost

    for item in items:
        # 選項有自己的成本價就用選項的（例如大尺寸成本較高），否則用商品的
        cost = option_or_product_cost(item.product, item.option if item.option_id else None)
        if item.unit_cost is None and cost is not None:
            item.unit_cost = cost
            item.save(update_fields=['unit_cost'])
        if item.unit_cost is None:
            cost_missing = True
            continue
        quantity = max(0, (item.quantity or 0) - _refunded_quantity(item))
        goods_amount += Decimal(str(item.unit_cost)) * quantity
    if cost_missing:
        return Decimal('0.00'), True
    return goods_amount.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP), False


def _receivable_status(order, eligible_at, cost_missing, now=None):
    if cost_missing:
        return 'cost_missing'
    now = now or timezone.now()
    is_eligible = bool(
        eligible_at
        and eligible_at <= now
        and order.payment_status != 'refunded'
        and not has_unresolved_return_request(order)
    )
    return 'eligible' if is_eligible else 'pending'


def create_vendor_receivables(order):
    """訂單完成時，依成本價建立/更新平台應撥給各 Vendor 的貨款。"""
    order_items = list(
        OrderItem.objects
        .filter(order=order)
        .select_related("product")
    )
    if not order_items:
        return []

    items_by_vendor = {}
    for item in order_items:
        if not item.product or not item.product.vendor_id:
            continue
        items_by_vendor.setdefault(item.product.vendor_id, []).append(item)

    eligible_at = (
        order.delivered_at + timedelta(days=RETURN_REQUEST_WINDOW_DAYS)
        if order.delivered_at
        else None
    )

    results = []

    for vendor_id, items in items_by_vendor.items():
        vendor = Vendor.objects.filter(vendor_id=vendor_id).first()
        if not vendor:
            results.append({
                'vendor_id': vendor_id,
                'created': False,
                'message': '找不到廠商',
            })
            continue

        goods_amount, cost_missing = _vendor_goods_amount(items)
        shipping_amount = Decimal('0.00')
        adjustment_amount = Decimal('0.00')
        amount_due = (
            goods_amount + shipping_amount + adjustment_amount
        ).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)

        receivable, created = VendorReceivable.objects.update_or_create(
            vendor=vendor,
            order=order,
            defaults={
                'goods_amount': goods_amount,
                'shipping_amount': shipping_amount,
                'adjustment_amount': adjustment_amount,
                'amount_due': amount_due,
                'eligible_at': eligible_at,
                'status': _receivable_status(order, eligible_at, cost_missing),
            },
        )

        results.append({
            'vendor_id': vendor_id,
            'created': created,
            'receivable_id': receivable.receivable_id,
            'goods_amount': str(receivable.goods_amount),
            'shipping_amount': str(receivable.shipping_amount),
            'adjustment_amount': str(receivable.adjustment_amount),
            'amount_due': str(receivable.amount_due),
            'eligible_at': (
                receivable.eligible_at.isoformat()
                if receivable.eligible_at
                else None
            ),
            'status': receivable.status,
            'message': (
                '商品尚未設定成本價，貨款待平台補上成本價後計算'
                if cost_missing
                else ('已建立平台應撥 Vendor 貨款' if created else '平台應撥 Vendor 貨款已存在並更新')
            ),
        })

    return results


def recalculate_cost_missing_receivables(product):
    """
    平台幫商品設定成本價後呼叫：把含有這個商品、還停在「待設定成本價」的貨款重算。
    同一張訂單其他商品若還是沒有成本價，會繼續維持 cost_missing。
    回傳重算後不再缺成本價的貨款數。
    """
    receivables = (
        VendorReceivable.objects
        .select_related('order')
        .filter(
            status='cost_missing',
            payout_batch__isnull=True,
            vendor_id=product.vendor_id,
            order__items__product=product,
        )
        .distinct()
    )
    resolved = 0
    for receivable in receivables:
        items = list(
            OrderItem.objects
            .filter(order=receivable.order, product__vendor_id=receivable.vendor_id)
            .select_related('product')
        )
        goods_amount, cost_missing = _vendor_goods_amount(items)
        receivable.goods_amount = goods_amount
        receivable.amount_due = max(
            Decimal('0.00'),
            goods_amount
            + Decimal(str(receivable.shipping_amount or 0))
            + Decimal(str(receivable.adjustment_amount or 0))
        )
        receivable.status = _receivable_status(receivable.order, receivable.eligible_at, cost_missing)
        receivable.save(update_fields=['goods_amount', 'amount_due', 'status', 'updated_at'])
        if not cost_missing:
            resolved += 1
    return resolved


# ==============================================================================
# 退貨退款收回分潤/廠商淨額
#
# 呼叫時機：ReturnRequest 的退款動作完成的當下（退貨審核 API，另外實作，
# 尚未包含在這次的修改範圍）。這支只負責「錢要怎麼收回」，不負責把
# return_request.status 改成 'refunded'——那是呼叫端的責任，順序上應該是
# 先呼叫這支確認錢收回成功，再把 ReturnRequest 狀態落定，避免狀態已經是
# refunded、但錢實際上沒收回成功的不一致。
# ==============================================================================

def _deduct_remuneration_form(earning, delta, results):
    """分潤被收回 delta 元時，同步調整它掛著的勞報單。"""
    # 這筆分潤如果已經掛在某張勞報單上，單上的金額也要跟著往下調，不然會變成
    # 跟 578 vs 559 那次同一種問題：單上寫的金額比錢包裡真的能撥款的還多。
    form = earning.remuneration_form
    if not form:
        return
    if form.status == 'approved':
        # 已核准的單等於 KOC 已經簽名送出的正式文件，不能默默改掉金額；
        # 錢包這邊已經正確扣款、不會多撥，這裡只標記起來讓財務人工覆核
        # （比照下面 Vendor 貨款「已撥款不直接改寫、列入人工覆核」的做法）。
        results['needs_manual_review'].append({
            'remuneration_form_id': form.form_id,
            'koc_id': form.koc_id,
            'reason': (
                f'分潤已因退貨收回 {delta} 元，但掛在已核准的勞報單（單號 '
                f'{form.form_id}，原金額 {form.amount}）上，金額未自動調整，'
                f'需人工確認是否要在下一期撥款扣抵'
            ),
        })
    else:
        form.amount = max(0, form.amount - delta)
        form.save(update_fields=['amount'])


def reverse_earning_and_vendor_income_for_return(return_request):
    """退款完成後收回 KOC 分潤，並依成本價調整平台應撥給 Vendor 的貨款。

    目前既有 Vendor/Admin 實際退款端仍以整張訂單全額退款為主；此函式不再碰 VendorWallet。
    已經撥款或已納入月結單的貨款不改原本的月結單，改建立扣回調整項，下期月結自動扣回。
    """
    order = return_request.order
    if not order:
        return {'success': False, 'message': '此退貨申請沒有關聯的訂單'}
    if return_request.refunded_amount is None:
        return {'success': False, 'message': 'refunded_amount 尚未填寫，無法執行退款帳務'}

    refunded_amount = Decimal(str(return_request.refunded_amount))
    total_amount = Decimal(str(order.total_amount))
    full_refund = refunded_amount == total_amount or return_request.order_item_id is None

    results = {
        'success': True,
        'refund_scope': 'full_order' if full_refund else 'partial_item',
        'earning_adjustment': None,
        'receivable_adjustments': [],
        'clawbacks': [],
        # 已核准的勞報單上的分潤被退貨收回時，金額不自動改，列在這裡給財務人工覆核
        'needs_manual_review': [],
    }

    earning = (Earnings.objects
               .select_related('kocmission__koc')
               .filter(order=order)
               .exclude(status='cancelled')
               .first())
    if earning and earning.kocmission and earning.kocmission.koc:
        wallet, _ = KocWallet.objects.get_or_create(koc=earning.kocmission.koc)
        # 階梯式分潤（commission_base 有值）：部分退款時同步扣掉計算基礎與件數，
        # 分潤金額用「剩下的基礎 × 目前分潤率」重算；舊資料維持按比例扣
        tiered = earning.commission_base is not None and earning.commission_rate is not None
        new_base = new_quantity = None
        if full_refund:
            delta = int(earning.amount)
        else:
            base = sum((Decimal(str(i.subtotal)) for i in OrderItem.objects.filter(order=order)), Decimal('0.00'))
            ratio = min(Decimal('1'), refunded_amount / base) if base > 0 else Decimal('0')
            if tiered:
                new_base = (Decimal(str(earning.commission_base)) * (Decimal('1') - ratio)).quantize(
                    Decimal('0.01'), rounding=ROUND_HALF_UP
                )
                new_quantity = earning.item_quantity or 0
                returned_item = return_request.order_item
                if returned_item and returned_item.product_id and earning.kocmission.application:
                    campaign = earning.kocmission.application.campaign
                    is_campaign_item = CampaignProduct.objects.filter(
                        campaign=campaign, product_id=returned_item.product_id
                    ).exists()
                    if is_campaign_item:
                        new_quantity = max(0, new_quantity - (return_request.quantity or returned_item.quantity or 0))
                delta = earning.amount - commission_amount_for(new_base, earning.commission_rate)
            else:
                delta = int((Decimal(str(earning.amount)) * ratio).quantize(Decimal('1'), rounding=ROUND_HALF_UP))

        if delta > 0:
            with transaction.atomic():
                wallet = KocWallet.objects.select_for_update().get(pk=wallet.pk)
                if earning.status == 'pending':
                    wallet.balance_frozen = max(0, wallet.balance_frozen - delta)
                elif earning.status == 'withdrawable':
                    wallet.balance_available = max(0, wallet.balance_available - delta)
                wallet.save(update_fields=['balance_frozen', 'balance_available', 'updated_at'])
                Transactions.objects.create(
                    koc_wallet=wallet,
                    type='return_deduction',
                    amount=-delta,
                    reference_type='return_request',
                    reference_id=str(return_request.return_id),
                )
                if full_refund or delta >= earning.amount:
                    earning.status = 'cancelled'
                    earning.cancelled_by_return_request = return_request
                    earning.save(update_fields=['status', 'cancelled_by_return_request'])
                else:
                    earning.amount = max(0, earning.amount - delta)
                    update_fields = ['amount']
                    if tiered:
                        earning.commission_base = new_base
                        earning.item_quantity = new_quantity
                        update_fields += ['commission_base', 'item_quantity']
                    earning.save(update_fields=update_fields)

                _deduct_remuneration_form(earning, delta, results)
            results['earning_adjustment'] = {'earnings_id': earning.earnings_id, 'deducted': delta, 'status': earning.status}

    # 同步調整「平台應撥 Vendor 的貨款」：單品項退貨扣「退貨件數 × 當時的成本價」。
    receivables = VendorReceivable.objects.filter(order=order).select_related('vendor')
    if return_request.order_item_id:
        receivables = receivables.filter(
            vendor_id=return_request.order_item.product.vendor_id
        )

    for receivable in receivables:
        confirmed_paid = Decimal(str(receivable.amount_paid))

        if confirmed_paid > 0 or receivable.payout_batch_id:
            # 已經撥款、或已經納入某張月結單：不回頭改那張月結單，
            # 改成建立「退貨扣回貨款」調整項，在下一張月結單自動扣回。
            if full_refund:
                clawback = Decimal(str(receivable.amount_due or 0))
            else:
                returned_item = return_request.order_item
                returned_qty = min(
                    return_request.quantity or returned_item.quantity or 0,
                    returned_item.quantity or 0,
                )
                clawback = Decimal(str(returned_item.unit_cost or 0)) * returned_qty
            if clawback > 0:
                adjustment = VendorPayoutAdjustment.objects.create(
                    vendor=receivable.vendor,
                    adjustment_type='return_clawback',
                    amount=clawback.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP),
                    return_request=return_request,
                    note=f'訂單 {order.order_id} 退貨，扣回已列入月結的貨款',
                )
                results['clawbacks'].append({
                    'vendor_id': receivable.vendor_id,
                    'adjustment_id': adjustment.adjustment_id,
                    'amount': str(adjustment.amount),
                })
            continue

        if full_refund:
            new_goods_amount = Decimal('0.00')
        elif receivable.status == 'cost_missing':
            # 還沒有成本價，貨款本來就還沒算；這筆退貨完成（status='refunded'）後，
            # recalculate_cost_missing_receivables 重算時會自動扣掉退款件數。
            continue
        else:
            returned_item = return_request.order_item
            returned_qty = min(
                return_request.quantity or returned_item.quantity or 0,
                returned_item.quantity or 0,
            )
            unit_cost = Decimal(str(returned_item.unit_cost or 0))
            new_goods_amount = max(
                Decimal('0.00'),
                Decimal(str(receivable.goods_amount)) - unit_cost * returned_qty
            )

        receivable.goods_amount = new_goods_amount
        receivable.amount_due = max(
            Decimal('0.00'),
            new_goods_amount
            + Decimal(str(receivable.shipping_amount or 0))
            + Decimal(str(receivable.adjustment_amount or 0))
        )
        receivable.status = (
            'refunded'
            if receivable.amount_due == 0
            else 'adjusted'
        )
        receivable.save(update_fields=[
            'goods_amount',
            'amount_due',
            'status',
            'updated_at',
        ])

        results['receivable_adjustments'].append({
            'vendor_id': receivable.vendor_id,
            'receivable_id': receivable.receivable_id,
            'goods_amount': str(receivable.goods_amount),
            'amount_due': str(receivable.amount_due),
            'status': receivable.status,
        })

    if full_refund:
        order.payment_status = 'refunded'
        order.save(update_fields=['payment_status'])

    close_missions_for_koc_return(return_request, results)
    return results


# ==============================================================================
# KOC 退貨終止任務
#
# 條款：KOC 申請任務要先買活動商品，用那筆訂單申請。KOC 把這筆訂單退貨的話，用它申請的
# 任務就終止，任務帶來的分潤（KOC 用優惠碼帶來的訂單分潤）全部不發。退貨期限本來就是
# 送達後 RETURN_REQUEST_WINDOW_DAYS 天，所以退得掉的一定是這段期間內申請的任務。
#
# 退款完成時才處理（由上面的 reverse_earning_and_vendor_income_for_return 呼叫）：
# 退貨被拒絕、或 KOC 自己取消退貨的話，任務不受影響。
# ==============================================================================

KOC_RETURN_REJECT_REASON = '已將申請任務時購買的商品退貨，依平台條款不能再接這個任務'


def close_missions_for_koc_return(return_request, results):
    order = return_request.order
    applications = Application.objects.filter(order=order, koc__user_id=order.user_id)
    # 單一品項退貨：只有退的是這個活動的商品才算
    if return_request.order_item_id:
        applications = applications.filter(
            campaign__campaign_products__product_id=return_request.order_item.product_id
        )

    results['closed_missions'] = []
    closed_missions = []
    for application in applications.select_related('campaign').distinct():
        if application.status == 'pending':
            application.status = 'rejected'
            application.reject_reason = KOC_RETURN_REJECT_REASON
            application.save(update_fields=['status', 'reject_reason'])

        missions = (
            KOCMissionNew.objects
            .select_related('koc__user', 'application__campaign__vendor')
            .filter(application=application)
        )
        for mission in missions:
            # 已經逾期或被平台終止的任務保留原本的結案原因；進行中或正常結案的改成退貨終止
            if mission.stage != 'completed' or not mission.end_reason:
                was_open = mission.stage != 'completed'
                mission.stage = 'completed'
                mission.end_reason = 'koc_returned'
                mission.save(update_fields=['stage', 'end_reason'])
                results['closed_missions'].append(mission.kocmission_id)
                if was_open:
                    closed_missions.append(mission)

            # 優惠碼停用後，之後才完成的訂單也不會再產生分潤（見 calculate_order_commission）
            CouponNew.objects.filter(kocmission=mission).update(status='inactive', deactivated_at=timezone.now())

            earnings = (
                Earnings.objects
                .select_related('remuneration_form')
                .filter(kocmission=mission)
                .exclude(status='cancelled')
            )
            for earning in earnings:
                _clawback_earning_for_koc_return(earning, mission, return_request, results)

    if closed_missions:
        def notify():
            for mission in closed_missions:
                _notify_mission_parties(
                    mission,
                    title='任務已因 KOC 退貨終止',
                    body=(
                        f'案件「{mission.application.campaign.name}」的 KOC 已將申請任務時購買的商品退貨，'
                        f'依平台條款，此任務已終止，任務分潤不予發放。'
                    ),
                )
        transaction.on_commit(notify)


def _clawback_earning_for_koc_return(earning, mission, return_request, results):
    if earning.status == 'transferred':
        # 已經轉帳出去的錢沒辦法自動收回，交給財務處理
        results['needs_manual_review'].append({
            'earnings_id': earning.earnings_id,
            'koc_id': mission.koc_id,
            'reason': (
                f'任務 {mission.kocmission_id} 因 KOC 退貨終止，但這筆分潤 {earning.amount} 元已經轉帳，'
                f'需人工向 KOC 追回或在下一期撥款扣抵'
            ),
        })
        return

    delta = int(earning.amount)
    if delta > 0 and mission.koc:
        wallet, _ = KocWallet.objects.select_for_update().get_or_create(koc=mission.koc)
        if earning.status == 'pending':
            wallet.balance_frozen = max(0, wallet.balance_frozen - delta)
        elif earning.status == 'withdrawable':
            wallet.balance_available = max(0, wallet.balance_available - delta)
        wallet.save(update_fields=['balance_frozen', 'balance_available', 'updated_at'])
        Transactions.objects.create(
            koc_wallet=wallet,
            type='return_deduction',
            amount=-delta,
            reference_type='return_request',
            reference_id=str(return_request.return_id),
        )
        _deduct_remuneration_form(earning, delta, results)

    earning.status = 'cancelled'
    earning.cancelled_by_return_request = return_request
    earning.save(update_fields=['status', 'cancelled_by_return_request'])


# ==============================================================================
# 貨款月結共用工具：月份區間計算、貨款結算資格同步
# ==============================================================================


def _previous_calendar_month():
    """回傳上個曆月的第一天與最後一天。"""
    today = timezone.localdate()
    this_month_start = today.replace(day=1)
    previous_month_end = this_month_start - timedelta(days=1)
    previous_month_start = previous_month_end.replace(day=1)
    return previous_month_start, previous_month_end


def _month_bounds(month_value=None):
    """
    將 YYYY-MM 轉成該月第一天、最後一天。

    若未帶 month，預設使用上個曆月。
    例如 2026-10-01 執行時，預設結算 2026-09。
    """
    if not month_value:
        return _previous_calendar_month()

    try:
        year_text, month_text = str(month_value).strip().split('-', 1)
        year = int(year_text)
        month = int(month_text)

        if month < 1 or month > 12:
            raise ValueError

        period_start = date(year, month, 1)

        if month == 12:
            next_month_start = date(year + 1, 1, 1)
        else:
            next_month_start = date(year, month + 1, 1)

        period_end = next_month_start - timedelta(days=1)
        return period_start, period_end
    except Exception:
        raise ValueError('month 格式必須為 YYYY-MM，例如 2026-09')


def _next_month_start(period_end):
    return period_end + timedelta(days=1)


def _month_datetime_bounds(period_start, period_end):
    """
    eligible_at 是 DateTimeField，所以月結篩選使用：
        >= 本月第一天 00:00
        <  下月第一天 00:00
    """
    tz = timezone.get_current_timezone()
    start_dt = timezone.make_aware(
        timezone.datetime.combine(period_start, timezone.datetime.min.time()),
        tz
    )
    next_month = period_end + timedelta(days=1)
    end_dt = timezone.make_aware(
        timezone.datetime.combine(next_month, timezone.datetime.min.time()),
        tz
    )
    return start_dt, end_dt


def _complete_due_orders():
    """
    先把送達滿 7 天、該自動完成的訂單完成。訂單完成時才會建立廠商貨款（VendorReceivable）
    與 KOC 分潤（Earnings），而自動完成平常只在消費者打開「我的訂單」時順便做；
    月結、KOC 撥款前一定要先做，否則消費者沒回來看過的訂單，貨款與分潤不會算進去。
    """
    from api.views.consumer import sync_auto_completed_orders

    sync_auto_completed_orders(force=True)


def _sync_monthly_finance_eligibility():
    """
    將已過退貨風險期、無退款／未結退貨的貨款明細同步成 eligible。
    「待設定成本價」（cost_missing）的貨款不在這裡處理，要等成本價補上後重算。

    只做資格同步，不建立月結單。
    """
    _complete_due_orders()
    now = timezone.now()

    receivables = (
        VendorReceivable.objects
        .select_related('order')
        .filter(
            payout_batch__isnull=True,
            status__in=['pending', 'eligible']
        )
    )

    for receivable in receivables:
        if (
            receivable.eligible_at
            and receivable.eligible_at <= now
            and receivable.order.payment_status != 'refunded'
            and not has_unresolved_return_request(receivable.order)
        ):
            if receivable.status != 'eligible':
                receivable.status = 'eligible'
                receivable.save(update_fields=['status', 'updated_at'])


ADJUSTMENT_TYPE_LABELS = dict(VendorPayoutAdjustment.TYPE_CHOICES)


def serialize_adjustment(adjustment):
    return {
        'adjustment_id': adjustment.adjustment_id,
        'type': adjustment.adjustment_type,
        'type_label': ADJUSTMENT_TYPE_LABELS.get(adjustment.adjustment_type, adjustment.adjustment_type),
        'amount': float(adjustment.amount),
        'note': adjustment.note,
        'order_id': str(adjustment.return_request.order_id) if adjustment.return_request_id else None,
        'created_at': adjustment.created_at,
    }


def payout_batch_deductions(batch):
    """月結單扣了哪些（退貨扣回、退貨運費、金流手續費）以及手續費發票，廠商端與財務端共用。"""
    fee_invoice = VendorFeeInvoice.objects.filter(batch=batch).first()
    return {
        'Deductions': [
            serialize_adjustment(adjustment)
            for adjustment in batch.adjustments.select_related('return_request').order_by('created_at')
        ],
        'Fee_invoice': (
            {
                'status': fee_invoice.status,
                'invoice_number': fee_invoice.invoice_number,
                'total_amount': float(fee_invoice.total_amount),
                'error_message': fee_invoice.error_message,
            }
            if fee_invoice else None
        ),
    }


def _apply_pending_adjustments(batch):
    """
    把廠商還沒扣的調整項扣進這張月結單；呼叫端要在 transaction.atomic() 裡。
    依建立先後扣，扣到不夠就停，剩下的留給下一期。回傳這期總共扣了多少。
    """
    remaining = Decimal(str(batch.amount_due))
    deducted = Decimal('0.00')
    applied_ids = []
    for adjustment in (
        VendorPayoutAdjustment.objects
        .select_for_update()
        .filter(vendor=batch.vendor, applied_batch__isnull=True)
        .order_by('created_at', 'adjustment_id')
    ):
        if adjustment.amount > remaining:
            break
        remaining -= adjustment.amount
        deducted += adjustment.amount
        applied_ids.append(adjustment.adjustment_id)
    if applied_ids:
        VendorPayoutAdjustment.objects.filter(adjustment_id__in=applied_ids).update(applied_batch=batch)
        batch.adjustment_amount = Decimal(str(batch.adjustment_amount)) - deducted
        batch.amount_due = remaining
        batch.save(update_fields=['adjustment_amount', 'amount_due', 'updated_at'])
    return deducted


def _next_supplemental_sequence(model_cls, vendor, period_start, period_end, type_field):
    filter_kwargs = {
        'vendor': vendor,
        'period_start': period_start,
        'period_end': period_end,
        type_field: 'supplemental',
    }

    latest = (
        model_cls.objects
        .filter(**filter_kwargs)
        .order_by('-sequence')
        .first()
    )

    return (latest.sequence + 1) if latest else 1


# ==============================================================================
# 匯出轉帳資訊：結算完之後，財務要實際去銀行系統把錢匯出去，這支把「目前所有
# 還沒處理的撥款申請」匯出成 CSV，包含銀行帳戶資訊跟金額，財務可以直接拿去
# 對照銀行的批次匯款作業。
#
# 廠商跟 KOC 分開匯出（各自的銀行欄位結構本來就不完全一樣：廠商有獨立的
# bank_account_name「戶名」欄位，KOC 沒有；財務實際作業上兩邊送的銀行批次
# 範本也大概率不同），用 type 參數區分，各自產生獨立檔案，不會混在同一份。
#
# 注意：這支只是「匯出」，不會改變任何撥款申請的狀態。匯款實際做完之後，
# 還是要回來個別簽核「確認已匯款」（KOC 走 admin_confirm_koc_payout）。
#
# GET /platform/payouts/export?type=vendor|koc&status=pending
# （status 預設 KOC 是 pending、廠商是 ready，也可以帶其他狀態匯出歷史紀錄；type 為必填）
# 廠商匯出的是貨款月結單（VendorPayoutBatch），匯款後走 admin_confirm_vendor_payout_batch。
# ==============================================================================

def _csv_safe(value):
    # 名稱是使用者自己填的，開頭是這些符號時 Excel 會當成公式執行
    text = str(value or '')
    return f"'{text}" if text.startswith(('=', '+', '-', '@', '\t', '\r')) else text


def _batch_account_check(batch):
    # 月結單只留產生當下的帳戶快照（末五碼，舊單是末四碼），完整帳號一律是廠商現在的帳號。
    # 廠商之後改過帳號要讓財務知道，不然簽核的帳戶和實際匯款的會對不上
    vendor = batch.vendor
    if not vendor.bank_account:
        return '未設定帳戶'
    last_digits = batch.destination_account_last5 or ''
    unchanged = (
        vendor.bank_code == batch.destination_bank_code
        and bool(last_digits)
        and vendor.bank_account[-len(last_digits):] == last_digits
        and vendor.bank_account_name == batch.destination_account_name
    )
    return '一致' if unchanged else '月結單產生後已變更，請先確認'


def _export_vendor_payout_transfers(admin_obj, export_status, vendor_id=None):
    batches = (
        VendorPayoutBatch.objects.select_related('vendor')
        .filter(status=export_status)
        .order_by('scheduled_payout_date', 'batch_id')
    )
    if vendor_id:
        batches = batches.filter(vendor_id=vendor_id)
    fieldnames = ['月結單號', '廠商編號', '廠商名稱', '銀行代碼', '帳戶號碼', '戶名', '金額', '預計撥款日', '帳戶檢核']
    rows = [{
        '月結單號': batch.batch_id,
        '廠商編號': batch.vendor_id,
        '廠商名稱': _csv_safe(batch.vendor.company_name),
        '銀行代碼': batch.vendor.bank_code or '',
        '帳戶號碼': batch.vendor.bank_account or '',
        '戶名': _csv_safe(batch.vendor.bank_account_name),
        '金額': batch.amount_due,
        '預計撥款日': batch.scheduled_payout_date,
        '帳戶檢核': _batch_account_check(batch),
    } for batch in batches]
    # 這裡拿得到完整銀行帳號，要留紀錄
    AdminAuditLogs.objects.create(
        admin_id=admin_obj,
        action_type='export_vendor_payout_transfers',
        action_reason=f'status={export_status}，共 {len(rows)} 筆',
    )
    output = io.StringIO()
    writer = csv.DictWriter(output, fieldnames=fieldnames)
    writer.writeheader()
    writer.writerows(rows)
    response = HttpResponse('\ufeff' + output.getvalue(), content_type='text/csv; charset=utf-8')
    response['Content-Disposition'] = f'attachment; filename="payout_transfers_vendor_{timezone.localdate()}.csv"'
    return response


@api_view(['GET'])
@permission_classes([AllowAny])
def admin_export_payout_transfers(request):
    """匯出 KOC 撥款或廠商貨款月結的匯款資料，這是唯一拿得到完整銀行帳號的地方。"""
    admin_obj, err = require_admin_role(request, FINANCE_ADMIN_ROLES, source='query')
    if err:
        return err
    export_type = request.query_params.get('type')
    if export_type == 'vendor':
        return _export_vendor_payout_transfers(
            admin_obj,
            request.query_params.get('status', 'ready'),
            vendor_id=request.query_params.get('vendor_id'),
        )
    export_status = request.query_params.get('status', 'pending')
    if export_type != 'koc':
        return Response({'success': False, 'err': "type 請使用 'koc' 或 'vendor'"}, status=status.HTTP_400_BAD_REQUEST)
    fieldnames = ['撥款單號','KOC用戶ID','KOC名稱','銀行代碼','帳戶號碼','戶名','金額','申請日期']
    rows=[]
    # 銀行代碼/帳號是這筆撥款產生當下的快照（見 admin_generate_koc_payouts），
    # 不是即時讀 KOC 個人資料——避免 KOC 後來改掉帳戶，匯出的 CSV 卻用新帳戶
    # 轉帳到跟審核通過當下不同的地方。
    payouts=(Payouts.objects.select_related('koc').filter(status=export_status).order_by('payout_date'))
    for p in payouts:
        user=p.koc
        rows.append({'撥款單號':p.payout_id,'KOC用戶ID':user.user_id,'KOC名稱':_csv_safe(user.display_name or user.name),
                     '銀行代碼':p.bank_code or '','帳戶號碼':p.bank_account or '',
                     '戶名':_csv_safe(user.name),'金額':p.amount,'申請日期':p.payout_date})
    # 這裡拿得到完整銀行帳號，要留紀錄
    AdminAuditLogs.objects.create(
        admin_id=admin_obj,
        action_type='export_koc_payout_transfers',
        action_reason=f'status={export_status}，共 {len(rows)} 筆',
    )
    output=io.StringIO(); writer=csv.DictWriter(output,fieldnames=fieldnames); writer.writeheader(); writer.writerows(rows)
    response=HttpResponse('\ufeff'+output.getvalue(),content_type='text/csv; charset=utf-8')
    response['Content-Disposition']=f'attachment; filename="payout_transfers_koc_{timezone.localdate()}.csv"'
    return response


# ==============================================================================
# Vendor 貨款月結：ShareBuy → Vendor
#
# VendorReceivable：
#   每張訂單、每個 Vendor 的貨款明細。
#
# VendorPayoutBatch：
#   依 eligible_at 所屬月份彙整成一張 Vendor 貨款月結單。
#
# 月結月份以「取得結算資格的月份」為準，不是 Order 建立月份。
# 撥給 Vendor 的金額是成本價合計（件數 × 成本價），ShareBuy 不再向 Vendor 收服務費。
# ==============================================================================


def _sync_vendor_receivable_status(receivable):
    """
    同步 VendorReceivable 狀態。

    新月結制：
    - 尚未過退貨風險期：pending
    - 已符合資格、尚未進月結：eligible
    - 已加入 VendorPayoutBatch：included
    - 該月結已完成：paid

    舊 VendorReceivablePayout 僅保留相容既有資料。
    """
    if receivable.status in ('refunded', 'cancelled'):
        return receivable

    due = Decimal(
        str(receivable.amount_due or 0)
    )

    if due <= 0:
        receivable.status = 'refunded'
        receivable.paid_at = None

    elif receivable.payout_batch_id:
        batch = receivable.payout_batch

        if batch.status == 'paid':
            receivable.status = 'paid'
            receivable.paid_at = (
                batch.paid_at
                or receivable.paid_at
                or timezone.now()
            )
        else:
            receivable.status = 'included'
            receivable.paid_at = None

    else:
        # 相容 0052 之前／月結切換前已存在的單筆撥款紀錄。
        legacy_paid = (
            receivable.payouts
            .filter(status='confirmed')
            .aggregate(total=Sum('amount'))['total']
            or Decimal('0.00')
        )

        if legacy_paid >= due:
            receivable.status = 'paid'

            if not receivable.paid_at:
                receivable.paid_at = timezone.now()

        elif (
            receivable.eligible_at
            and receivable.eligible_at <= timezone.now()
            and receivable.order.payment_status != 'refunded'
            and not has_unresolved_return_request(receivable.order)
        ):
            receivable.status = 'eligible'
            receivable.paid_at = None

        else:
            receivable.status = 'pending'
            receivable.paid_at = None

    receivable.save(
        update_fields=[
            'status',
            'paid_at',
            'updated_at',
        ]
    )

    return receivable


@api_view(['GET'])
@permission_classes([AllowAny])
def admin_list_vendor_receivables(request):
    """
    保留逐訂單貨款明細查詢，供稽核／明細頁使用。

    新月結流程不再從此 API 對單筆 receivable 建立撥款。
    """
    _admin_obj, err = require_admin_role(
        request,
        FINANCE_ADMIN_ROLES,
        source='query'
    )
    if err:
        return err

    vendor_id = request.query_params.get(
        'vendor_id'
    )

    requested_status = request.query_params.get(
        'status'
    )

    qs = (
        VendorReceivable.objects
        .select_related(
            'vendor',
            'order',
            'payout_batch',
        )
        .prefetch_related('payouts')
        .order_by('-created_at')
    )

    if vendor_id:
        qs = qs.filter(
            vendor_id=vendor_id
        )

    rows = []

    for receivable in qs[:500]:
        _sync_vendor_receivable_status(
            receivable
        )

        if (
            requested_status
            and receivable.status != requested_status
        ):
            continue

        batch = receivable.payout_batch

        rows.append({
            'Receivable_id': receivable.receivable_id,
            'Vendor_id': receivable.vendor_id,
            'Vendor_name': receivable.vendor.company_name,
            'Order_id': str(receivable.order_id),

            'Goods_amount': float(
                receivable.goods_amount or 0
            ),

            'Shipping_amount': float(
                receivable.shipping_amount or 0
            ),

            'Adjustment_amount': float(
                receivable.adjustment_amount or 0
            ),

            'Amount_due': float(
                receivable.amount_due or 0
            ),

            'Amount_paid': float(
                receivable.amount_paid or 0
            ),

            'Outstanding_amount': float(
                receivable.outstanding_amount or 0
            ),

            'Eligible_at': receivable.eligible_at,
            'Paid_at': receivable.paid_at,
            'Status': receivable.status,

            'Payout_batch_id': (
                batch.batch_id
                if batch else None
            ),

            'Payout_batch_status': (
                batch.status
                if batch else None
            ),

            'Payout_month': (
                batch.period_start.strftime('%Y-%m')
                if batch else None
            ),

            'Created_at': receivable.created_at,
        })

    return Response({
        'success': True,
        'err': '',
        'receivables': rows,
    }, status=status.HTTP_200_OK)


@api_view(['GET'])
@permission_classes([AllowAny])
def admin_list_pending_vendor_adjustments(request):
    """
    列出還沒被扣的廠商扣款項（退貨扣回貨款、退貨運費、金流手續費）。

    這些項目會在廠商「下一次」產生貨款月結單時被自動扣除；如果廠商之後
    沒有任何符合資格的訂單（例如唯一一筆訂單就被退貨），這筆扣款會永遠
    停在待扣狀態，廠商等於實質上欠平台這筆錢。這支 API 讓財務可以看到
    這些卡住的扣款，`Stuck` 標示該廠商目前沒有排隊等撥款的訂單。

    GET:
      /platform/vendor/payout-adjustments/pending
        ?Admin_id=1
        &vendor_id=<可選>
    """
    _admin_obj, err = require_admin_role(
        request,
        FINANCE_ADMIN_ROLES,
        source='query'
    )
    if err:
        return err

    vendor_id = request.query_params.get('vendor_id')

    qs = (
        VendorPayoutAdjustment.objects
        .filter(applied_batch__isnull=True)
        .select_related('vendor', 'return_request')
        .order_by('vendor_id', 'created_at')
    )

    if vendor_id:
        qs = qs.filter(vendor_id=vendor_id)

    adjustments = list(qs[:500])

    vendor_ids = {item.vendor_id for item in adjustments}

    vendors_with_eligible_receivable = set(
        VendorReceivable.objects
        .filter(
            vendor_id__in=vendor_ids,
            payout_batch__isnull=True,
            status='eligible',
        )
        .values_list('vendor_id', flat=True)
        .distinct()
    )

    rows = []

    for adjustment in adjustments:
        row = serialize_adjustment(adjustment)
        row['Vendor_id'] = adjustment.vendor_id
        row['Vendor_name'] = adjustment.vendor.company_name
        row['Stuck'] = adjustment.vendor_id not in vendors_with_eligible_receivable
        rows.append(row)

    return Response({
        'success': True,
        'err': '',
        'adjustments': rows,
    }, status=status.HTTP_200_OK)


@api_view(['GET'])
@permission_classes([AllowAny])
def admin_list_finance_vendors(request):
    """
    財務頁「指定廠商」篩選用的精簡廠商清單：列出平台上所有廠商（不限於已經有
    貨款資料的），只回傳挑選用的最少欄位。完整廠商資料請用 /platform/vendors
    （那支只開放 super_admin/reviewer/catalog，財務角色沒有權限）。
    """
    _admin_obj, err = require_admin_role(
        request,
        FINANCE_ADMIN_ROLES,
        source='query'
    )
    if err:
        return err

    vendors = [
        {
            'Vendor_id': vendor.vendor_id,
            'Vendor_name': vendor.company_name,
        }
        for vendor in Vendor.objects.all().order_by('company_name')
    ]

    return Response({
        'success': True,
        'err': '',
        'vendors': vendors,
    }, status=status.HTTP_200_OK)


@api_view(['GET'])
@permission_classes([AllowAny])
def admin_list_monthly_payout_ready_vendors(request):
    """
    列出指定月份可產生「貨款月結單」的 Vendor。

    GET:
      /platform/vendor/payout-batches/ready
        ?Admin_id=1
        &month=2026-09
    """
    _admin_obj, err = require_admin_role(
        request,
        FINANCE_ADMIN_ROLES,
        source='query'
    )
    if err:
        return err

    try:
        period_start, period_end = _month_bounds(
            request.query_params.get('month')
        )
    except ValueError as exc:
        return Response({
            'success': False,
            'err': str(exc)
        }, status=status.HTTP_400_BAD_REQUEST)

    _sync_monthly_finance_eligibility()

    start_dt, end_dt = _month_datetime_bounds(
        period_start,
        period_end
    )

    qs = (
        VendorReceivable.objects
        .select_related('vendor', 'order')
        .filter(
            payout_batch__isnull=True,
            status='eligible',
            eligible_at__gte=start_dt,
            eligible_at__lt=end_dt,
        )
        .order_by('vendor_id', 'eligible_at')
    )

    by_vendor = {}

    for receivable in qs:
        if (
            receivable.order.payment_status == 'refunded'
            or has_unresolved_return_request(
                receivable.order
            )
        ):
            continue

        entry = by_vendor.setdefault(
            receivable.vendor_id,
            {
                'Vendor_id': receivable.vendor_id,
                'Vendor_name': receivable.vendor.company_name,
                'Receivable_count': 0,
                'Goods_amount': Decimal('0.00'),
                'Shipping_amount': Decimal('0.00'),
                'Adjustment_amount': Decimal('0.00'),
                'Amount_due': Decimal('0.00'),
                'Bank_code': receivable.vendor.bank_code or '',
                'Bank_account_last5': (
                    receivable.vendor.bank_account[-5:]
                    if receivable.vendor.bank_account
                    else ''
                ),
                'Bank_account_name': (
                    receivable.vendor.bank_account_name
                    or ''
                ),
                'Has_bank_account': bool(
                    receivable.vendor.bank_account
                ),
            }
        )

        entry['Receivable_count'] += 1
        entry['Goods_amount'] += (
            receivable.goods_amount
            or Decimal('0.00')
        )
        entry['Shipping_amount'] += (
            receivable.shipping_amount
            or Decimal('0.00')
        )
        entry['Adjustment_amount'] += (
            receivable.adjustment_amount
            or Decimal('0.00')
        )
        entry['Amount_due'] += (
            receivable.amount_due
            or Decimal('0.00')
        )

    result = []

    for entry in by_vendor.values():
        entry['Month'] = (
            period_start.strftime('%Y-%m')
        )
        entry['Period_start'] = period_start
        entry['Period_end'] = period_end

        for key in (
            'Goods_amount',
            'Shipping_amount',
            'Adjustment_amount',
            'Amount_due',
        ):
            entry[key] = float(entry[key])

        result.append(entry)

    result.sort(
        key=lambda row: row['Amount_due'],
        reverse=True
    )

    return Response({
        'success': True,
        'err': '',
        'month': period_start.strftime('%Y-%m'),
        'period_start': period_start,
        'period_end': period_end,
        'vendors': result,
    }, status=status.HTTP_200_OK)


@api_view(['POST'])
@permission_classes([AllowAny])
def admin_generate_vendor_payout_batch(request):
    """
    產生 ShareBuy → Vendor 的貨款月結單。

    POST body:
      {
        "Admin_id": 1,
        "vendor_id": "V00001",   # 可選；不帶則該月全部 Vendor
        "month": "2026-09"       # 可選；預設上個月
      }
    """
    admin_obj = None

    if request.data.get('Admin_id'):
        admin_obj, err = require_admin_role(
            request,
            FINANCE_ADMIN_ROLES,
            source='data'
        )
        if err:
            return err
    else:
        cron_token = request.headers.get(
            'X-Cron-Token'
        )

        expected_token = getattr(
            settings,
            'VENDOR_PAYOUT_CRON_TOKEN',
            None
        )

        if (
            not expected_token
            or cron_token != expected_token
        ):
            return Response({
                'success': False,
                'err': (
                    '未授權：需要有效的 '
                    'Admin_id 或 X-Cron-Token'
                )
            }, status=status.HTTP_403_FORBIDDEN)

    target_vendor_id = request.data.get(
        'vendor_id'
    )

    try:
        period_start, period_end = _month_bounds(
            request.data.get('month')
        )
    except ValueError as exc:
        return Response({
            'success': False,
            'err': str(exc)
        }, status=status.HTTP_400_BAD_REQUEST)

    _sync_monthly_finance_eligibility()

    start_dt, end_dt = _month_datetime_bounds(
        period_start,
        period_end
    )

    qs = (
        VendorReceivable.objects
        .select_related('vendor', 'order')
        .filter(
            payout_batch__isnull=True,
            status='eligible',
            eligible_at__gte=start_dt,
            eligible_at__lt=end_dt,
        )
        .order_by('vendor_id', 'eligible_at')
    )

    if target_vendor_id:
        qs = qs.filter(
            vendor_id=target_vendor_id
        )

    by_vendor = {}

    for receivable in qs:
        if (
            receivable.order.payment_status == 'refunded'
            or has_unresolved_return_request(
                receivable.order
            )
        ):
            continue

        by_vendor.setdefault(
            receivable.vendor_id,
            []
        ).append(receivable)

    created_batches = []

    for vendor_id, receivables in by_vendor.items():
        vendor = receivables[0].vendor

        regular_batch = VendorPayoutBatch.objects.filter(
            vendor=vendor,
            period_start=period_start,
            period_end=period_end,
            batch_type='regular',
            sequence=1,
        ).first()

        if regular_batch:
            batch_type = 'supplemental'
            sequence = _next_supplemental_sequence(
                VendorPayoutBatch,
                vendor,
                period_start,
                period_end,
                'batch_type',
            )
        else:
            batch_type = 'regular'
            sequence = 1

        if not vendor.bank_account:
            created_batches.append({
                'vendor_id': vendor_id,
                'vendor_name': vendor.company_name,
                'error': (
                    'Vendor 尚未設定收款銀行帳戶'
                ),
                'already_existed': False,
                'skipped': True,
            })
            continue

        goods_amount = sum(
            (
                item.goods_amount
                for item in receivables
            ),
            Decimal('0.00')
        )

        shipping_amount = sum(
            (
                item.shipping_amount
                for item in receivables
            ),
            Decimal('0.00')
        )

        adjustment_amount = sum(
            (
                item.adjustment_amount
                for item in receivables
            ),
            Decimal('0.00')
        )

        amount_due = sum(
            (
                item.amount_due
                for item in receivables
            ),
            Decimal('0.00')
        )

        # 先定為次月 5 日預計撥款。
        scheduled_payout_date = (
            _next_month_start(period_end)
            + timedelta(days=4)
        )

        with transaction.atomic():
            batch = VendorPayoutBatch.objects.create(
                vendor=vendor,
                period_start=period_start,
                period_end=period_end,
                batch_type=batch_type,
                sequence=sequence,
                goods_amount=goods_amount,
                shipping_amount=shipping_amount,
                adjustment_amount=adjustment_amount,
                amount_due=amount_due,
                status='ready',
                payout_method='bank_transfer',
                destination_bank_code=(
                    vendor.bank_code or ''
                ),
                destination_account_last5=(
                    vendor.bank_account[-5:]
                    if vendor.bank_account
                    else ''
                ),
                destination_account_name=(
                    vendor.bank_account_name
                    or ''
                ),
                scheduled_payout_date=(
                    scheduled_payout_date
                ),
            )

            VendorReceivable.objects.filter(
                pk__in=[
                    item.pk
                    for item in receivables
                ]
            ).update(
                payout_batch=batch,
                status='included'
            )

            # 扣掉還沒扣的調整項（退貨扣回貨款、退貨運費、金流手續費），先來的先扣；
            # 本期貨款不夠扣的留到下一期，月結單金額不會變成負數。
            deducted = _apply_pending_adjustments(batch)

        # 這期有扣手續費就開一張 B2B 手續費發票給廠商；開立失敗不影響月結單，財務可以重開
        fee_invoice = None
        try:
            from api.invoicing import issue_batch_fee_invoice
            fee_invoice = issue_batch_fee_invoice(batch)
        except Exception:
            logger.exception('手續費發票開立失敗（batch=%s）', batch.batch_id)
        amount_due = batch.amount_due

        created_batches.append({
            'batch_id': batch.batch_id,
            'deducted_amount': str(deducted),
            'fee_invoice_status': fee_invoice.status if fee_invoice else None,
            'vendor_id': vendor_id,
            'vendor_name': vendor.company_name,
            'batch_type': batch.batch_type,
            'sequence': batch.sequence,
            'display_label': (
                '正式月結'
                if batch.batch_type == 'regular'
                else f'補結算 #{batch.sequence}'
            ),
            'receivable_count': len(
                receivables
            ),
            'goods_amount': str(
                goods_amount
            ),
            'amount_due': str(
                amount_due
            ),
            'scheduled_payout_date': (
                scheduled_payout_date
            ),
            'status': batch.status,
            'already_existed': False,
            'skipped': False,
        })

        if admin_obj:
            AdminAuditLogs.objects.create(
                admin_id=admin_obj,
                action_type=(
                    'generate_vendor_monthly_payout_batch'
                ),
                vendor=vendor,
                tasks_id=str(
                    batch.batch_id
                ),
                action_reason=(
                    f'建立 {period_start:%Y-%m} 月 '
                    f'Vendor 貨款月結單 '
                    f'#{batch.batch_id}，'
                    f'{len(receivables)} 筆貨款，'
                    f'應撥 NT$ {amount_due}'
                ),
            )

    return Response({
        'success': True,
        'err': '',
        'month': period_start.strftime('%Y-%m'),
        'period_start': period_start,
        'period_end': period_end,
        'batches': created_batches,
    }, status=status.HTTP_201_CREATED)


@api_view(['GET'])
@permission_classes([AllowAny])
def admin_list_vendor_payout_batches(request):
    """
    列出 Vendor 貨款月結單。
    """
    _admin_obj, err = require_admin_role(
        request,
        FINANCE_ADMIN_ROLES,
        source='query'
    )
    if err:
        return err

    vendor_id = request.query_params.get(
        'vendor_id'
    )

    requested_status = request.query_params.get(
        'status'
    )

    month_value = request.query_params.get(
        'month'
    )

    qs = (
        VendorPayoutBatch.objects
        .select_related(
            'vendor',
            'confirmed_by',
        )
        .prefetch_related(
            'receivables__order'
        )
        .order_by(
            '-period_start',
            '-created_at',
        )
    )

    if vendor_id:
        qs = qs.filter(
            vendor_id=vendor_id
        )

    if requested_status:
        qs = qs.filter(
            status=requested_status
        )

    if month_value:
        try:
            period_start, period_end = (
                _month_bounds(month_value)
            )
        except ValueError as exc:
            return Response({
                'success': False,
                'err': str(exc)
            }, status=status.HTTP_400_BAD_REQUEST)

        qs = qs.filter(
            period_start=period_start,
            period_end=period_end,
        )

    rows = []

    for batch in qs[:300]:
        rows.append({
            'Batch_id': batch.batch_id,
            'Vendor_id': batch.vendor_id,
            'Vendor_name': batch.vendor.company_name,
            'Batch_type': batch.batch_type,
            'Sequence': batch.sequence,
            'Display_label': (
                '正式月結'
                if batch.batch_type == 'regular'
                else f'補結算 #{batch.sequence}'
            ),

            'Month': batch.period_start.strftime(
                '%Y-%m'
            ),

            'Period_start': batch.period_start,
            'Period_end': batch.period_end,

            'Receivable_count': (
                batch.receivables.count()
            ),

            'Goods_amount': float(
                batch.goods_amount or 0
            ),

            'Shipping_amount': float(
                batch.shipping_amount or 0
            ),

            'Adjustment_amount': float(
                batch.adjustment_amount or 0
            ),

            'Amount_due': float(
                batch.amount_due or 0
            ),

            'Amount_paid': float(
                batch.amount_paid or 0
            ),

            'Outstanding_amount': float(
                batch.outstanding_amount or 0
            ),

            'Status': batch.status,

            'Scheduled_payout_date': (
                batch.scheduled_payout_date
            ),

            'Paid_at': batch.paid_at,

            'Bank_code': (
                batch.destination_bank_code
                or ''
            ),

            'Bank_account_last5': (
                batch.destination_account_last5
                or ''
            ),

            'Bank_account_name': (
                batch.destination_account_name
                or ''
            ),

            'Transaction_reference': (
                batch.transaction_reference
                or ''
            ),

            'Created_at': batch.created_at,
            **payout_batch_deductions(batch),
        })

    return Response({
        'success': True,
        'err': '',
        'batches': rows,
    }, status=status.HTTP_200_OK)


@api_view(['POST'])
@permission_classes([AllowAny])
def admin_confirm_vendor_payout_batch(request):
    """
    確認一張 Vendor 貨款月結單是否已完成匯款。

    POST:
      {
        "Admin_id": 1,
        "batch_id": 123,
        "status": "completed",
        "transaction_reference": "BANK-...",
        "Password": "...",
        "Agree": true,
        "Signature_image": "data:image/png;base64,..."
      }

    必須完成電子簽核（Password / Agree / Signature_image）。
    """
    admin_obj, err = require_admin_role(
        request,
        FINANCE_ADMIN_ROLES,
        source='data'
    )
    if err:
        return err

    signature_png, err = validate_signature_request(
        request,
        admin_obj
    )
    if err:
        return err

    batch_id = request.data.get(
        'batch_id'
    )

    new_status = request.data.get(
        'status'
    )

    transaction_reference = (
        request.data.get(
            'transaction_reference'
        )
        or request.data.get(
            'reference_no'
        )
        or ''
    ).strip()

    action_reason = (
        request.data.get(
            'Action_reason'
        )
        or ''
    )

    if not batch_id:
        return Response({
            'success': False,
            'err': 'batch_id 為必填'
        }, status=status.HTTP_400_BAD_REQUEST)

    status_map = {
        'completed': 'paid',
        'confirmed': 'paid',
        'paid': 'paid',
        'failed': 'failed',
        'cancelled': 'cancelled',
    }

    target_status = status_map.get(
        new_status
    )

    if not target_status:
        return Response({
            'success': False,
            'err': (
                'status 必須是 '
                'completed/confirmed/paid、'
                'failed 或 cancelled'
            )
        }, status=status.HTTP_400_BAD_REQUEST)

    stored_image, err = store_signature_image(
        signature_png,
        'vendor_payout_batch',
        batch_id
    )
    if err:
        return err

    try:
        with transaction.atomic():
            batch = (
                VendorPayoutBatch.objects
                .select_for_update()
                .select_related('vendor')
                .get(batch_id=batch_id)
            )

            if batch.status == 'paid':
                return Response({
                    'success': False,
                    'err': '此貨款月結單已完成撥款'
                }, status=status.HTTP_400_BAD_REQUEST)

            if transaction_reference:
                batch.transaction_reference = (
                    transaction_reference
                )

            previous_status = batch.status
            batch.status = target_status

            if target_status == 'paid':
                batch.paid_at = timezone.now()
                batch.confirmed_by = admin_obj

            else:
                batch.paid_at = None

            batch.note = action_reason

            batch.save(update_fields=[
                'status',
                'transaction_reference',
                'paid_at',
                'confirmed_by',
                'note',
                'updated_at',
            ])

            if target_status == 'paid':
                batch.receivables.update(
                    status='paid',
                    paid_at=batch.paid_at,
                )

            elif target_status in (
                'failed',
                'cancelled',
            ):
                # 月結單仍保留供稽核；
                # 明細也仍掛在原批次，不重新進其他月份。
                batch.receivables.update(
                    status='included',
                    paid_at=None,
                )

            signature = create_payout_signature(
                request,
                admin_obj,
                payout_type='vendor_payout_batch',
                payout_ref_id=batch.batch_id,
                action=(
                    'completed'
                    if target_status == 'paid'
                    else target_status
                ),
                amount=batch.amount_due,
                payee_name=batch.vendor.company_name,
                payload={
                    'batch_id': batch.batch_id,
                    'vendor_id': batch.vendor_id,
                    'vendor_name': batch.vendor.company_name,
                    'period_start': str(batch.period_start),
                    'period_end': str(batch.period_end),
                    'batch_type': batch.batch_type,
                    'sequence': batch.sequence,
                    'goods_amount': str(batch.goods_amount),
                    'shipping_amount': str(batch.shipping_amount),
                    'adjustment_amount': str(batch.adjustment_amount),
                    'amount_due': str(batch.amount_due),
                    'payout_method': batch.payout_method,
                    'destination_bank_code': batch.destination_bank_code or '',
                    'destination_account_last5': batch.destination_account_last5 or '',
                    'destination_account_name': batch.destination_account_name or '',
                    'transaction_reference': batch.transaction_reference or '',
                    'previous_status': previous_status,
                    'new_status': target_status,
                    'note': action_reason,
                },
                stored_image=stored_image,
            )

            AdminAuditLogs.objects.create(
                admin_id=admin_obj,
                action_type=(
                    'confirm_vendor_monthly_payout'
                    if target_status == 'paid'
                    else 'vendor_monthly_payout_failed'
                ),
                vendor=batch.vendor,
                tasks_id=str(
                    batch.batch_id
                ),
                action_reason=(
                    (
                        action_reason
                        or (
                            f'Vendor 貨款月結單 '
                            f'#{batch.batch_id} '
                            f'標記為 {target_status}，'
                            f'金額 NT$ {batch.amount_due}'
                        )
                    )
                    + f'（電子簽核 #{signature.signature_id}）'
                ),
            )

        return Response({
            'success': True,
            'err': '',
            'batch_id': batch.batch_id,
            'status': batch.status,
            'amount_due': float(
                batch.amount_due
            ),
            'paid_at': batch.paid_at,
            'transaction_reference': (
                batch.transaction_reference
            ),
            'signature_id': signature.signature_id,
        }, status=status.HTTP_200_OK)

    except VendorPayoutBatch.DoesNotExist:
        return Response({
            'success': False,
            'err': '找不到此 Vendor 貨款月結單'
        }, status=status.HTTP_404_NOT_FOUND)


# --------------------------------------------------------------------------
# 舊 0052 單筆撥款 API：保留名稱避免舊前端暫時 404，但停止建立新單筆撥款。
# --------------------------------------------------------------------------

@api_view(['POST'])
@permission_classes([AllowAny])
def admin_create_vendor_receivable_payout(request):
    return Response({
        'success': False,
        'err': (
            '貨款已改為月結制，'
            '請使用 VendorPayoutBatch 月結功能，'
            '不再逐筆建立 VendorReceivablePayout。'
        )
    }, status=status.HTTP_410_GONE)


@api_view(['POST'])
@permission_classes([AllowAny])
def admin_confirm_vendor_receivable_payout(request):
    return Response({
        'success': False,
        'err': (
            '貨款已改為月結制。'
            '舊單筆 VendorReceivablePayout '
            '僅保留歷史資料。'
        )
    }, status=status.HTTP_410_GONE)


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
# KOC 合作成效（平台角度）：KOC 分潤是平台出的錢，所以 ROAS 與毛利放在平台端
# GET /platform/koc/performance?Admin_id=1&vendor_id=V00001（vendor_id 可省略）
# 計算方式見 api/koc_performance.py
# ==============================================================================

@api_view(['GET'])
@permission_classes([AllowAny])
def admin_koc_performance(request):
    _admin_obj, err = require_admin_role(request, FINANCE_ADMIN_ROLES, source='query')
    if err:
        return err

    total, breakdown = koc_campaign_performance(request.query_params.get('vendor_id') or None)
    return Response({
        'success': True,
        'err': '',
        'total': total,
        'campaigns': breakdown,
    }, status=status.HTTP_200_OK)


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


# ==============================================================================
# KOC 撥款申請：後台處理（比照廠商那一套，補上原本缺的後台端點）
# GET  /platform/koc/payouts              列出 KOC 撥款申請
# POST /platform/koc/payout/confirm       把撥款申請標記為完成或失敗
# ==============================================================================

@api_view(['GET'])
@permission_classes([AllowAny])
def admin_list_koc_payouts(request):
    _admin_obj, err = require_admin_role(request, FINANCE_ADMIN_ROLES, source='query')
    if err:
        return err

    payout_status = request.query_params.get('status', 'pending')

    payouts = (
        Payouts.objects
        .select_related('koc')
        .prefetch_related('remuneration_form__files')
        .order_by('-payout_date')
    )

    if payout_status:
        payouts = payouts.filter(status=payout_status)

    result = []
    for p in payouts:
        user = p.koc
        form = p.remuneration_form
        result.append({
            'Payout_id': p.payout_id,
            'Koc_user_id': user.user_id,
            'Koc_name': user.display_name or user.name,
            # 這筆撥款產生當下複製的帳戶快照（見 admin_generate_koc_payouts），
            # 不是 KOC 個人資料目前的值
            'Bank_display': (
                f"{p.bank_code} {mask_bank_account(p.bank_account)}" if p.bank_account else '未設定'
            ),
            # 這筆撥款的銀行帳戶是從哪張勞報單來的，財務可以直接開啟核對
            'Remuneration_form_id': form.form_id if form else None,
            'Remuneration_form_files': (
                [serialize_tax_form_file(f) for f in form.files.all()] if form else []
            ),
            'Amount': p.amount,
            'Payout_date': p.payout_date,
            'Status': p.status,
        })

    return Response(result, status=status.HTTP_200_OK)


@api_view(['POST'])
@permission_classes([AllowAny])
def admin_confirm_koc_payout(request):
    # 必須完成電子簽核（Password / Agree / Signature_image）
    admin_obj, err = require_admin_role(request, FINANCE_ADMIN_ROLES, source='data')
    if err:
        return err

    payout_id = request.data.get('payout_id')
    new_status = request.data.get('status')  # 'completed' 或 'failed'
    action_reason = request.data.get('Action_reason')

    if new_status not in ('completed', 'failed'):
        return Response({
            'success': False,
            'err': "status 必須是 'completed' 或 'failed'"
        }, status=status.HTTP_400_BAD_REQUEST)

    try:
        payout = Payouts.objects.select_related('koc__koc_profile').get(payout_id=payout_id)
    except Payouts.DoesNotExist:
        return Response({
            'success': False,
            'err': '找不到這筆撥款申請'
        }, status=status.HTTP_404_NOT_FOUND)

    if payout.status != 'pending':
        return Response({
            'success': False,
            'err': f'這筆撥款申請已經是「{payout.status}」狀態，不能重複處理'
        }, status=status.HTTP_400_BAD_REQUEST)

    signature_png, err = validate_signature_request(request, admin_obj)
    if err:
        return err

    stored_image, err = store_signature_image(signature_png, 'koc_payout', payout.payout_id)
    if err:
        return err

    koc = getattr(payout.koc, 'koc_profile', None)

    with transaction.atomic():
        # 鎖住再檢查一次，避免兩個人同時簽核同一筆撥款
        locked_status = Payouts.objects.select_for_update().values_list('status', flat=True).get(pk=payout.pk)
        if locked_status != 'pending':
            return Response({
                'success': False,
                'err': f'這筆撥款申請已經是「{locked_status}」狀態，不能重複處理'
            }, status=status.HTTP_400_BAD_REQUEST)

        payout.status = new_status
        payout.save(update_fields=['status'])

        # 如果匯款失敗，錢要退回 KOC 的可提領餘額（退回撥款當時扣掉的金額，
        # 不能讓錢憑空消失）。
        if new_status == 'failed' and koc:
            wallet, _ = KocWallet.objects.select_for_update().get_or_create(koc=koc)
            wallet.balance_available = wallet.balance_available + payout.amount
            wallet.save(update_fields=['balance_available', 'updated_at'])

            Transactions.objects.create(
                koc_wallet=wallet,
                type="withdraw_failed_refund",
                amount=payout.amount,
                reference_type="payout",
                reference_id=str(payout.payout_id)
            )

        koc_user = payout.koc
        signature = create_payout_signature(
            request,
            admin_obj,
            payout_type='koc_payout',
            payout_ref_id=payout.payout_id,
            action=new_status,
            amount=payout.amount,
            payee_name=koc_user.display_name or koc_user.name,
            payload={
                'payout_id': payout.payout_id,
                'koc_user_id': koc_user.user_id,
                'koc_name': koc_user.display_name or koc_user.name,
                'account_name': koc_user.name or '',
                # 記實際要匯款的帳戶（撥款單快照），舊撥款單沒有快照才看個人資料
                'bank_number': payout.bank_code or (koc.bank_number if koc else '') or '',
                'bank_account_last5': (payout.bank_account or (koc.bank_account if koc else '') or '')[-5:],
                'amount': payout.amount,
                'payout_date': str(payout.payout_date),
                'previous_status': 'pending',
                'new_status': new_status,
                'note': action_reason or '',
            },
            stored_image=stored_image,
        )

        # 稽核紀錄：誰、對哪個 KOC 的哪一筆撥款申請、做了什麼判定
        AdminAuditLogs.objects.create(
            admin_id=admin_obj,
            action_type='confirm_koc_payout_completed' if new_status == 'completed' else 'confirm_koc_payout_failed',
            tasks_id=str(payout.payout_id),
            koc=koc,
            action_reason=(
                (action_reason or f'撥款申請 #{payout.payout_id}，金額 NT$ {payout.amount}，標記為「{new_status}」')
                + f'（電子簽核 #{signature.signature_id}）'
            ),
        )

    return Response({
        'success': True,
        'err': '',
        'payout_id': payout.payout_id,
        'status': payout.status,
        'signature_id': signature.signature_id,
    }, status=status.HTTP_200_OK)


# ==============================================================================
# 撥款電子簽核紀錄
# GET /platform/payout-signatures          列表（可用 payout_type / payout_ref_id 篩選），不含簽名圖
# GET /platform/payout-signatures/detail   單筆（含簽名圖與 hash 驗證結果）
# ==============================================================================

@api_view(['GET'])
@permission_classes([AllowAny])
def admin_list_payout_signatures(request):
    _admin_obj, err = require_admin_role(request, FINANCE_ADMIN_ROLES, source='query')
    if err:
        return err

    signatures = PayoutSignature.objects.all()
    payout_type = request.query_params.get('payout_type')
    payout_ref_id = request.query_params.get('payout_ref_id')
    if payout_type:
        signatures = signatures.filter(payout_type=payout_type)
    if payout_ref_id:
        signatures = signatures.filter(payout_ref_id=str(payout_ref_id))

    try:
        limit = min(max(int(request.query_params.get('limit', 100)), 1), 500)
    except (TypeError, ValueError):
        limit = 100

    return Response({
        'success': True,
        'err': '',
        'signatures': [
            serialize_payout_signature(sig)
            for sig in signatures.order_by('-signed_at', '-signature_id')[:limit]
        ],
    }, status=status.HTTP_200_OK)


@api_view(['GET'])
@permission_classes([AllowAny])
def admin_get_payout_signature(request):
    _admin_obj, err = require_admin_role(request, FINANCE_ADMIN_ROLES, source='query')
    if err:
        return err

    try:
        sig = PayoutSignature.objects.get(signature_id=request.query_params.get('signature_id'))
    except (PayoutSignature.DoesNotExist, ValueError, TypeError):
        return Response({
            'success': False,
            'err': '找不到這筆簽核紀錄'
        }, status=status.HTTP_404_NOT_FOUND)

    return Response({
        'success': True,
        'err': '',
        'signature': serialize_payout_signature(sig, include_image=True),
    }, status=status.HTTP_200_OK)


# ==============================================================================
# KOC 撥款改平台批次：原本 koc.request_payout 是 KOC 自己隨時申請提領，
# 現在改成由平台統一批次處理（例如每兩週跑一次）——KOC 不用也不能再自行
# 申請，只要把分潤申報到勞務報酬單、等平台審核通過即可。
#
# 這支會幫每一個「未申報金額 = 0 且已申報待確認金額 = 0（也就是錢包餘額
# 全部都已經審核通過）、確定撥款金額達最低提領門檻」的 KOC 各自建立一筆
# Payouts，把 balance_available 歸零、把對應金額的 withdrawable Earnings
# 標記為 transferred。收款帳戶不要求 KOC 另外在個人資料綁定，是寫在審核
# 通過的勞務報酬單文件上，財務人工核對文件後再去匯款。之後的後台流程
# （列表 admin_list_koc_payouts、匯出 admin_export_payout_transfers、
# 標記完成/失敗 admin_confirm_koc_payout）完全沿用既有的，不用另外改。
#
# 這支本身「不管日期」，只要被打就會立刻對所有符合條件的 KOC 跑一次；
# 實際「每兩週哪幾天跑」由外部排程系統設定。
#
# 權限：跟 admin_generate_vendor_payout_batch 一樣雙軌——帶 Admin_id 走
# 原本的角色檢查（後台可以放一顆「手動批次撥款」按鈕），沒帶就比對
# X-Cron-Token 這個 header 是否等於 settings.VENDOR_PAYOUT_CRON_TOKEN
# （這個 token 是共用的，不是只給 Vendor 撥款用）。
#
# POST /platform/koc/payouts/generate
# ==============================================================================

def _koc_display_name(koc):
    return (koc.user.display_name or koc.user.name) if koc.user_id else koc.koc_id


def _koc_payout_state(koc):
    """
    這位 KOC 現在能不能產生撥款（產生撥款與財務頁的摘要共用同一套規則）：
    - none：錢包沒有可撥的錢
    - undeclared：還有分潤沒申報勞報單
    - unapproved：已申報但勞報單還沒審核通過（待審核或被退回）
    - too_small：都核准了，但金額未達最低撥款金額（跨行手續費 + 1）
    - ready：可以產生撥款
    """
    try:
        balance = koc.wallet.balance_available
    except KocWallet.DoesNotExist:
        balance = 0
    undeclared = _get_undeclared_amount(koc)
    unapproved = _get_unapproved_declared_amount(koc)
    if balance <= 0:
        state = 'none'
    elif undeclared > 0:
        state = 'undeclared'
    elif unapproved > 0:
        state = 'unapproved'
    elif balance < MIN_PAYOUT_AMOUNT:
        state = 'too_small'
    else:
        state = 'ready'
    return {'state': state, 'balance': balance, 'undeclared_amount': undeclared, 'unapproved_amount': unapproved}


@api_view(['GET'])
@permission_classes([AllowAny])
def admin_koc_payout_summary(request):
    """
    財務頁 KOC 分潤的摘要：
    - ready：勞報單都核准、可以產生撥款的金額與人數（按「產生本期 KOC 撥款」就會變成待撥款）
    - reviewing：已交勞報單、等財務審核的金額（勞報單審核頁處理）
    - rejected：勞報單被退回、等 KOC 重新上傳的金額
    - undeclared：還沒申報勞報單的分潤
    - too_small：都核准了但未達最低撥款金額（累積到下次）
    URL: /platform/koc/payouts/summary
    """
    _admin_obj, err = require_admin_role(request, FINANCE_ADMIN_ROLES, source='query')
    if err:
        return err
    _complete_due_orders()

    totals = {key: {'amount': 0, 'count': 0} for key in ('ready', 'undeclared', 'too_small')}
    for koc in KOC.objects.select_related('user', 'wallet'):
        payout_state = _koc_payout_state(koc)
        if payout_state['state'] in ('ready', 'too_small'):
            totals[payout_state['state']]['amount'] += payout_state['balance']
            totals[payout_state['state']]['count'] += 1
        if payout_state['undeclared_amount'] > 0:
            totals['undeclared']['amount'] += payout_state['undeclared_amount']
            totals['undeclared']['count'] += 1

    for form_status, key in (('pending_review', 'reviewing'), ('rejected', 'rejected')):
        forms = RemunerationForm.objects.filter(status=form_status)
        totals[key] = {
            'amount': int(forms.aggregate(total=Sum('amount'))['total'] or 0),
            'count': forms.count(),
        }

    return Response({
        'success': True,
        'err': '',
        'min_payout_amount': MIN_PAYOUT_AMOUNT,
        **totals,
    }, status=status.HTTP_200_OK)


@api_view(['POST'])
@permission_classes([AllowAny])
def admin_generate_koc_payouts(request):
    admin_obj = None
    _complete_due_orders()

    if request.data.get('Admin_id'):
        admin_obj, err = require_admin_role(request, FINANCE_ADMIN_ROLES, source='data')
        if err:
            return err
    else:
        cron_token = request.headers.get('X-Cron-Token')
        expected_token = getattr(settings, 'VENDOR_PAYOUT_CRON_TOKEN', None)
        if not expected_token or cron_token != expected_token:
            return Response({
                'success': False,
                'err': '未授權：需要有效的 Admin_id 或 X-Cron-Token'
            }, status=status.HTTP_403_FORBIDDEN)

    generated = []
    skipped = []

    # 收款帳戶寫在勞務報酬單文件上，由財務人工核對匯款，不要求 KOC 另外在
    # 個人資料綁定 KOC.bank_account，所以這裡不篩選這個欄位。
    kocs = (
        KOC.objects
        .select_related('user', 'wallet')
    )

    for koc in kocs:
        payout_state = _koc_payout_state(koc)
        if payout_state['state'] == 'none':
            continue

        if payout_state['state'] in ('undeclared', 'unapproved'):
            skipped.append({
                'koc_id': koc.koc_id,
                'koc_name': _koc_display_name(koc),
                'reason': (
                    '還有分潤沒申報勞報單' if payout_state['state'] == 'undeclared' else '勞報單還沒審核通過'
                ),
                'undeclared_amount': payout_state['undeclared_amount'],
                'unapproved_amount': payout_state['unapproved_amount'],
            })
            continue

        wallet = koc.wallet

        with transaction.atomic():
            locked_wallet = KocWallet.objects.select_for_update().get(pk=wallet.pk)
            payout_amount = locked_wallet.balance_available

            if payout_amount < MIN_PAYOUT_AMOUNT:
                skipped.append({
                    'koc_id': koc.koc_id,
                    'koc_name': _koc_display_name(koc),
                    'reason': f'確定撥款金額未達 NT$ {MIN_PAYOUT_AMOUNT}，累積到下次再撥',
                    'amount': payout_amount,
                })
                continue

            locked_wallet.balance_available -= payout_amount
            locked_wallet.save(update_fields=['balance_available', 'updated_at'])

            # 收款帳戶改成從 KOC 最近一張「審核通過」的勞報單複製快照（每次申報都
            # 要求 KOC 重新確認過的帳戶），不再即時讀個人資料欄位——這位 KOC 能走到
            # 這裡代表 unapproved_amount 已經是 0，理論上一定找得到至少一張核准的單；
            # 真的找不到（例如這個欄位上線前就已核准的舊單）就留空字串，匯出 CSV
            # 時財務會看到帳戶是空的，需要自己再去對照紙本勞報單。
            latest_form = (
                RemunerationForm.objects
                .filter(koc=koc, status='approved')
                .order_by('-reviewed_at', '-submitted_at')
                .first()
            )

            payout = Payouts.objects.create(
                koc=koc.user,
                amount=payout_amount,
                payout_date=timezone.localdate(),
                status='pending',
                bank_code=latest_form.bank_code if latest_form else '',
                bank_account=latest_form.bank_account if latest_form else '',
                remuneration_form=latest_form,
            )

            # 把這筆撥款金額對應到的「可提領」分潤標記為已轉帳，
            # 依建立時間先後扣抵，扣到撥款金額為止
            remaining = payout_amount
            withdrawable_earnings = (
                Earnings.objects
                .filter(user=koc.user, status='withdrawable')
                .order_by('created_at')
            )
            for earning in withdrawable_earnings:
                if remaining <= 0:
                    break
                earning.status = 'transferred'
                earning.save(update_fields=['status'])
                remaining -= earning.amount

        generated.append({
            'koc_id': koc.koc_id,
            'payout_id': payout.payout_id,
            'amount': payout_amount,
        })

    if admin_obj:
        AdminAuditLogs.objects.create(
            admin_id=admin_obj,
            action_type='generate_koc_payouts',
            action_reason=f'批次產生 KOC 撥款 {len(generated)} 筆，略過 {len(skipped)} 筆',
        )

    return Response({
        'success': True,
        'err': '',
        'generated_count': len(generated),
        'generated': generated,
        'skipped_count': len(skipped),
        'skipped': skipped,
    }, status=status.HTTP_200_OK)


# ==============================================================================

# 舊排程名稱直接指向新制結算產生端點；避免在 DRF @api_view wrapper 內再次呼叫另一個 wrapper。


# ==============================================================================
# 活動結算：活動結束後，把該活動所有「可提領」的分潤一次匯入 KOC 錢包
# POST /platform_admin/campaign/settle-earnings
# ==============================================================================

@api_view(['GET'])
@permission_classes([AllowAny])
def admin_get_earnings(request):
    _admin_obj, err = require_admin_role(request, FINANCE_ADMIN_ROLES, source='query')
    if err:
        return err

    earnings = Earnings.objects.select_related(
        'user', 'kocmission__application__campaign'
    ).order_by('-created_at')

    result = []
    for earning in earnings:
        campaign = None
        if earning.kocmission and earning.kocmission.application:
            campaign = earning.kocmission.application.campaign

        result.append({
            'Earnings_id': earning.earnings_id,
            'KOCMission_id': earning.kocmission_id,
            'Influencer_id': earning.user_id,
            'Influencer_name': earning.user.name if earning.user else None,
            'Campaign_id': str(campaign.campaign_id) if campaign else None,
            'Campaign_name': campaign.name if campaign else None,
            'amount': earning.amount,
            'status': earning.status,
            'created_at': earning.created_at,
        })

    return Response(result, status=status.HTTP_200_OK)


# 列出「有可提領分潤」的活動，並標出是否已經過了 end_date + promo_days，
# 可以讓前端知道要顯示可結算還是要等待。
#
# 注意：calculate_order_commission 現在建立 Earnings 時就直接是 withdrawable，
# 正常流程不會再產生 pending 分潤，這支 API（以及下面的 admin_settle_campaign_earnings）
# 只當作補算舊資料或例外情況的手動工具保留，不是主要結算路徑。
# ==============================================================================
# Platform Admin - 平台總覽
# GET /platform_admin/overview
# ==============================================================================

# ==============================================================================
# 審核工作台（審核員首頁）：各類待處理事項的數量，以及每類等最久的前幾筆
# GET /platform/review/dashboard?Admin_id=1
# ==============================================================================

REVIEW_DASHBOARD_PREVIEW = 5


@api_view(['GET'])
@permission_classes([AllowAny])
@admin_role_required(REVIEW_ADMIN_ROLES)
def admin_review_dashboard(request):
    now = timezone.now()

    pending_vendors = Vendor.objects.filter(status='pending').order_by('created_at')
    pending_kocs = (
        KOC.objects.filter(approval_status='pending')
        .select_related('user')
        .order_by('user__created_at')
    )
    # 跟「逾期未交件」提醒同一套規則：停在待交文案／待交作品連結，而且已經超過交件期限
    overdue_missions = (
        KOCMissionNew.objects.filter(
            stage__in=['writing', 'publishing'],
            submission_deadline_at__lt=now,
        )
        .select_related('koc__user', 'application__campaign')
        .order_by('submission_deadline_at')
    )
    # 廠商申請停用 KOC 優惠碼，等平台審核（見 admin_coupon_disable_list）
    pending_coupon_disables = (
        CouponDisableRequest.objects.filter(status='pending')
        .select_related('vendor', 'coupon__kocmission__koc__user')
        .order_by('created_at')
    )
    preview = REVIEW_DASHBOARD_PREVIEW
    return Response({
        'success': True,
        'err': '',
        'counts': {
            'pending_vendors': pending_vendors.count(),
            'pending_kocs': pending_kocs.count(),
            'overdue_missions': overdue_missions.count(),
            'pending_coupon_disables': pending_coupon_disables.count(),
        },
        'pending_vendors': [
            {
                'vendor_id': vendor.vendor_id,
                'name': vendor.company_name,
                'since': vendor.created_at,
            }
            for vendor in pending_vendors[:preview]
        ],
        'pending_kocs': [
            {
                'koc_id': koc.koc_id,
                'name': koc.user.display_name or koc.user.name if koc.user else koc.koc_id,
                'since': koc.user.created_at if koc.user else None,
            }
            for koc in pending_kocs[:preview]
        ],
        'overdue_missions': [
            {
                'kocmission_id': mission.kocmission_id,
                'koc_name': (
                    (mission.koc.user.display_name or mission.koc.user.name)
                    if mission.koc and mission.koc.user else ''
                ),
                'campaign_name': (
                    mission.application.campaign.name
                    if mission.application and mission.application.campaign else ''
                ),
                'stage': mission.stage,
                'deadline': mission.submission_deadline_at,
            }
            for mission in overdue_missions[:preview]
        ],
        'pending_coupon_disables': [
            {
                'request_id': req.request_id,
                'promotion_code': req.coupon.promotion_code,
                'vendor_name': req.vendor.company_name if req.vendor else '',
                'koc_name': (
                    (req.coupon.kocmission.koc.user.display_name or req.coupon.kocmission.koc.user.name)
                    if req.coupon.kocmission.koc and req.coupon.kocmission.koc.user else ''
                ),
                'since': req.created_at,
            }
            for req in pending_coupon_disables[:preview]
        ],
    }, status=status.HTTP_200_OK)


@api_view(['GET'])
@permission_classes([AllowAny])
@admin_role_required(ALL_ADMIN_ROLES)
def admin_overview(request):
    user_count = User.objects.count()
    vendor_count = Vendor.objects.count()
    order_count = Order.objects.count()
    campaign_count = Campaigns.objects.count()
    # 舊版 Payment model 只有走過模擬結帳流程才會有紀錄，改成直接數 Order.payment_status='paid'
    # 的筆數 —— 這是綠界（PaymentTransaction）跟舊版轉帳/貨到付款流程都會寫入的共同欄位
    payment_count = Order.objects.filter(payment_status='paid').count()
    ticket_count = ServiceTickets.objects.count()
    kocmission_count = KOCMissionNew.objects.count()
    # 總覽卡片右上角的成長標籤：近 30 天新增的會員與廠商
    recent_since = timezone.now() - timedelta(days=30)
    new_user_count = User.objects.filter(created_at__gte=recent_since).count()
    new_vendor_count = Vendor.objects.filter(created_at__gte=recent_since).count()

    return Response({
        "success": True,
        "overview": {
            "User_count": user_count,
            "Vendor_count": vendor_count,
            "Order_count": order_count,
            "Campaign_count": campaign_count,
            "KOCMission_count": kocmission_count,
            "Payment_count": payment_count,
            "Ticket_count": ticket_count,
            "New_user_count_30d": new_user_count,
            "New_vendor_count_30d": new_vendor_count,
        }
    }, status=status.HTTP_200_OK)


# ==============================================================================
# Platform Admin - 網站流量趨勢（資料來源：GA4）
# GET /platform/analytics/traffic?range=7d|30d|year
# ==============================================================================

TRAFFIC_RANGE_DAYS = {"7d": 7, "30d": 30}


@api_view(['GET'])
@permission_classes([AllowAny])
@admin_role_required(ALL_ADMIN_ROLES)
def admin_site_traffic(request):
    from api.ga4_client import get_site_traffic, GA4NotConfigured, friendly_error

    range_key = request.GET.get("range") or "7d"
    today = timezone.localdate()
    if range_key == "year":
        start_date = date(today.year, 1, 1)
    elif range_key in TRAFFIC_RANGE_DAYS:
        # 「近 7 天」含今天共 7 天
        start_date = today - timedelta(days=TRAFFIC_RANGE_DAYS[range_key] - 1)
    else:
        return Response({
            "success": False,
            "err": "不支援的時間範圍"
        }, status=status.HTTP_400_BAD_REQUEST)

    try:
        traffic = get_site_traffic(start_date, today)
    except GA4NotConfigured as error:
        return Response({
            "success": False,
            "err": str(error)
        }, status=status.HTTP_503_SERVICE_UNAVAILABLE)
    except Exception as error:
        return Response({
            "success": False,
            "err": friendly_error(error, "網站流量")
        }, status=status.HTTP_502_BAD_GATEWAY)

    return Response({
        "success": True,
        "err": "",
        "range": range_key,
        **traffic,
    }, status=status.HTTP_200_OK)


# ==============================================================================
# Platform Admin - 查看廠商列表
# GET /platform_admin/vendors
# ==============================================================================

@api_view(['GET'])
@permission_classes([AllowAny])
@admin_role_required(VENDOR_LIST_ADMIN_ROLES)
def admin_vendor_list(request):
    vendor_id = request.query_params.get('Vendor_id')
    company_name = request.query_params.get('Company_name')
    email = request.query_params.get('Email')
    vendor_status = request.query_params.get('Status')

    vendors = Vendor.objects.all().order_by('-created_at')

    if vendor_id:
        vendors = vendors.filter(vendor_id=vendor_id)

    if company_name:
        vendors = vendors.filter(company_name__icontains=company_name)

    if email:
        vendors = vendors.filter(email__icontains=email)

    if vendor_status:
        vendors = vendors.filter(status=vendor_status)

    data = []

    for vendor in vendors:
        data.append({
            "Vendor_id": vendor.vendor_id,
            "Company_name": vendor.company_name,
            "Contact_name": vendor.contact_name,
            "Email": vendor.email,
            "Tax_ID": vendor.tax_id,
            "Status": vendor.status,
            "Created_at": vendor.created_at,
        })

    return Response({
        "success": True,
        "err": "",
        "total": len(data),
        "vendors": data,

    }, status=status.HTTP_200_OK)


# 顯示待審核koc名單
@api_view(['GET'])
@permission_classes([AllowAny])
@admin_role_required(REVIEW_ADMIN_ROLES)
def koc_get_pending_list(request):
    # 查所有 approval_status='pending' 的 KOC
    pending_kocs = KOC.objects.filter(
        approval_status='pending'
    ).select_related('user').order_by('koc_id')

    result = []
    for koc in pending_kocs:
        result.append({
            "koc_id": koc.koc_id,
            "user_id": koc.user.user_id,
            "name": koc.user.name,
            "email": koc.user.email,
            "ig_account": koc.ig_account,
            "ig_url": koc.ig_url,
            "fb_account": koc.fb_account,
            "fb_url": koc.fb_url,
            "threads_account": koc.threads_account,
            "threads_url": koc.threads_url,
            "user_role": ROLE_CODE_MAP.get(koc.user.role, -1), 
            "applied_at": koc.user.created_at.strftime('%Y-%m-%d %H:%M') if koc.user.created_at else None,
        })

    return Response({
        "success": True,
        "err": "",
        "pending_list": result,
        "total": len(result)
    }, status=status.HTTP_200_OK)

# ==============================================================================
# Platform Admin - 查看廠商詳細資料
# GET /platform_admin/vendor/detail?Vendor_id=1
# ==============================================================================

@api_view(['GET'])
@permission_classes([AllowAny])
@admin_role_required(REVIEW_ADMIN_ROLES)
def admin_vendor_detail(request):
    vendor_id = request.query_params.get('Vendor_id')

    if not vendor_id:
        return Response({
            "success": False,
            "err": "Vendor_id is required"
        }, status=status.HTTP_400_BAD_REQUEST)

    try:
        vendor = Vendor.objects.get(vendor_id=vendor_id)
    except Vendor.DoesNotExist:
        return Response({
            "success": False,
            "err": "Vendor not found"
        }, status=status.HTTP_404_NOT_FOUND)

    # 查廠商錢包
    wallet = None

    try:
        vendor_wallet = VendorWallet.objects.get(vendor=vendor)
        wallet = {
            "Wallet_id": vendor_wallet.id,
            "Vendor_id": vendor.vendor_id,
            "Balance_available": vendor_wallet.balance_available,
            "Balance_frozen": vendor_wallet.balance_frozen,
            "Updated_at": vendor_wallet.updated_at,
        }
    except VendorWallet.DoesNotExist:
        wallet = None

    # 查廠商活動
    # 注意：Campaigns.vendor_id 是 CharField，Vendor.vendor_id 是 AutoField
    campaigns = Campaigns.objects.filter(
        vendor_id=str(vendor.vendor_id)
    ).order_by('-start_date')

    campaign_data = []

    for campaign in campaigns:
        campaign_data.append({
            "Campaign_id": campaign.campaign_id,
            "Vendor_id": campaign.vendor_id,
            "Name": campaign.name,
            "Description": campaign.description,
            "Reward_type": campaign.reward_type,
            "Start_date": campaign.start_date,
            "End_date": campaign.end_date,
            "Status": campaign.status,
        })

    return Response({
        "success": True,
        "vendor": {
            "Vendor_id": vendor.vendor_id,
            "Company_name": vendor.company_name,
            "Contact_name": vendor.contact_name,
            "Email": vendor.email,
            "Tax_ID": vendor.tax_id,
            "Status": vendor.status,
            "Created_at": vendor.created_at,
        },
        "wallet": wallet,
        "campaigns": campaign_data
    }, status=status.HTTP_200_OK)


# ==============================================================================
# Platform Admin - 審核廠商申請
# PATCH /platform_admin/vendor/review
# ==============================================================================

@api_view(['PATCH'])
@permission_classes([AllowAny])
def admin_vendor_review(request):
    admin_id = request.data.get('Admin_id')
    vendor_id = request.data.get('Vendor_id')
    review_status = request.data.get('Status')
    action_reason = request.data.get('Action_reason')

    if not admin_id:
        return Response({
            "success": False,
            "err": "Admin_id is required"
        }, status=status.HTTP_400_BAD_REQUEST)

    if not vendor_id:
        return Response({
            "success": False,
            "err": "Vendor_id is required"
        }, status=status.HTTP_400_BAD_REQUEST)

    if not review_status:
        return Response({
            "success": False,
            "err": "Status is required"
        }, status=status.HTTP_400_BAD_REQUEST)

    allowed_status = ["pending", "approved", "rejected"]

    if review_status not in allowed_status:
        return Response({
            "success": False,
            "err": "Status must be pending, approved, or rejected"
        }, status=status.HTTP_400_BAD_REQUEST)

    try:
        admin_obj = Admins.objects.get(admin_id=admin_id)
    except Admins.DoesNotExist:
        return Response({
            "success": False,
            "err": "Admin not found"
        }, status=status.HTTP_404_NOT_FOUND)

    role_err = reject_unless_review_admin(admin_obj)
    if role_err:
        return role_err

    try:
        vendor = Vendor.objects.get(vendor_id=vendor_id)
    except Vendor.DoesNotExist:
        return Response({
            "success": False,
            "err": "Vendor not found"
        }, status=status.HTTP_404_NOT_FOUND)

    # 更新廠商審核狀態
    vendor.status = review_status
    vendor.save()

    # 自動新增管理員操作紀錄
    if review_status == "approved":
        audit_action_type = "approve_vendor"
    elif review_status == "rejected":
        audit_action_type = "reject_vendor"
    else:
        audit_action_type = "review_vendor"

    audit_log = AdminAuditLogs.objects.create(
        admin_id=admin_obj,
        action_type=audit_action_type,
        vendor=vendor,
        action_reason=action_reason
    )

    # 寄送審核通過通知信；寄信失敗不影響審核結果，只記錄下來
    if review_status == "approved":
        try:
            send_vendor_approval_email(vendor)
        except Exception as email_error:
            logger.warning(f"寄送廠商審核通過通知信失敗（vendor_id={vendor.vendor_id}）: {email_error}")

    return Response({
        "success": True,
        "vendor": {
            "Vendor_id": vendor.vendor_id,
            "Company_name": vendor.company_name,
            "Contact_name": vendor.contact_name,
            "Email": vendor.email,
            "Tax_ID": vendor.tax_id,
            "Status": vendor.status,
            "Created_at": vendor.created_at,
        },
        "audit_log": {
            "Log_id": audit_log.log_id,
            "Admin_id": audit_log.admin_id.admin_id,
            "Action_type": audit_log.action_type,
            "Vendor_id": audit_log.vendor_id,
            "Action_reason": audit_log.action_reason,
            "Created_at": audit_log.created_at,
        }
    }, status=status.HTTP_200_OK)


# ==============================================================================
# Platform Admin - 查看優惠碼使用狀況
# GET /platform/coupons
# ==============================================================================

@api_view(['GET'])
@permission_classes([AllowAny])
@admin_role_required(ALL_ADMIN_ROLES)
def admin_coupon_usage(request):
    promotion_code = request.query_params.get('Promotion_code')
    campaign_id = request.query_params.get('Campaign_id')
    coupon_status = request.query_params.get('Status')


    coupons = CouponNew.objects.select_related(
        'kocmission__application__campaign',
        'kocmission__koc',
    ).all().order_by('-coupon_id')


    # 依優惠碼模糊搜尋
    if promotion_code:
        coupons = coupons.filter(
            promotion_code__icontains=promotion_code
        )

    # 依狀態搜尋：inactive、active、expired
    if coupon_status:
        coupons = coupons.filter(status=coupon_status)

    # 依活動編號搜尋
    if campaign_id:
        coupons = coupons.filter(
            kocmission__application__campaign__campaign_id=campaign_id
        )


    coupons = list(coupons)

    # 🔥 批次查出所有優惠碼對應的訂單，依 promotion_code 分組，避免迴圈內逐一查詢
    promotion_codes = [coupon.promotion_code for coupon in coupons]
    orders_by_code = {}
    for order in Order.objects.filter(promotion_code__in=promotion_codes).order_by('-created_at'):
        orders_by_code.setdefault(order.promotion_code, []).append(order)

    # 🔥 批次查出每個任務(kocmission)累積的分潤總額，避免迴圈內逐一查詢。
    # 不用 coupon.total_commission 這個快取欄位，直接從 Earnings 帳本算才準。
    kocmission_ids = [coupon.kocmission_id for coupon in coupons]
    commission_by_kocmission_id = {
        row['kocmission']: row['total']
        for row in Earnings.objects.filter(kocmission_id__in=kocmission_ids)
        .exclude(status='cancelled')
        .values('kocmission')
        .annotate(total=Sum('amount'))
    }

    data = []

    for coupon in coupons:
        matching_orders = orders_by_code.get(coupon.promotion_code, [])
        latest_order = matching_orders[0] if matching_orders else None
        actual_order_count = len(matching_orders)

        campaign = coupon.kocmission.application.campaign
        koc = coupon.kocmission.koc

        data.append({
            "Coupon_id": coupon.coupon_id,
            "Promotion_code": coupon.promotion_code,
            "Status": coupon.status,
            "Usage_count": coupon.usage_count,
            "Actual_order_count": actual_order_count,
            "Total_commission": commission_by_kocmission_id.get(coupon.kocmission_id, 0),

            "KOCMission_id": coupon.kocmission_id,
            "KOC_id": koc.koc_id if koc else None,

            "Campaign_id": str(campaign.campaign_id),
            "Campaign_name": campaign.name,

            "Latest_order": {
                "Order_id": (
                    str(latest_order.order_id)
                    if latest_order
                    else None
                ),
                "User_id": (
                    latest_order.user_id
                    if latest_order
                    else None
                ),
                "Total_amount": (
                    float(latest_order.total_amount)
                    if latest_order
                    else None
                ),
                "Payment_status": (
                    latest_order.payment_status
                    if latest_order
                    else None
                ),
                "Created_at": (
                    latest_order.created_at
                    if latest_order
                    else None
                ),
            }

        })

    return Response({
        "success": True,
        "err": "",
        "total": len(data),
        "coupons": data,

    }, status=status.HTTP_200_OK)


# ==============================================================================
# 廠商停用 KOC 優惠碼申請（平台審核）
# 廠商不能直接停用優惠碼（等於單方面終止跟 KOC 的合作），要填理由送審：
# - 廠商：vendor.py 的 vendor_coupon_disable_request 送出申請
# - 平台：admin_coupon_disable_list 看申請、admin_coupon_disable_review 核准（優惠碼改 disabled）或退回
# 下面兩個 helper vendor.py 也會用（優惠碼列表附上最新一筆申請狀態）。
# ==============================================================================

COUPON_DISABLE_REASON_MIN = 10
COUPON_DISABLE_REASON_MAX = 500
COUPON_DISABLE_NOTE_MAX = 500

COUPON_DISABLE_STATUS_LABELS = dict(CouponDisableRequest.STATUS_CHOICES)


def _coupon_disable_koc_name(mission):
    koc = mission.koc if mission else None
    if not koc or not koc.user:
        return ''
    return koc.user.display_name or koc.user.name or ''


def serialize_coupon_disable_request(req):
    """廠商端與平台端共用的格式；廠商端用不到的欄位多給也無妨（都是自己的資料）。"""
    if not req:
        return None
    return {
        'request_id': req.request_id,
        'status': req.status,
        'status_label': COUPON_DISABLE_STATUS_LABELS.get(req.status, req.status),
        'reason': req.reason,
        'review_note': req.review_note or '',
        'created_at': req.created_at,
        'reviewed_at': req.reviewed_at,
    }


def latest_coupon_disable_requests(coupon_ids):
    """{coupon_id: 最新一筆停用申請}，給廠商優惠碼列表用（一次查完，不在迴圈裡查）。"""
    latest = {}
    for req in (
        CouponDisableRequest.objects
        .filter(coupon_id__in=list(coupon_ids))
        .order_by('coupon_id', '-created_at', '-request_id')
    ):
        latest.setdefault(req.coupon_id, req)
    return latest


@api_view(['GET'])
@permission_classes([AllowAny])
def admin_coupon_disable_list(request):
    _, err = require_admin_role(request, REVIEW_ADMIN_ROLES, source='query')
    if err:
        return err

    status_filter = (request.query_params.get('status') or 'pending').strip()

    qs = (
        CouponDisableRequest.objects
        .select_related(
            'vendor',
            'reviewed_by',
            'coupon__kocmission__koc__user',
            'coupon__kocmission__application__campaign',
        )
        .order_by('created_at' if status_filter == 'pending' else '-created_at')
    )
    if status_filter != 'all':
        if status_filter not in COUPON_DISABLE_STATUS_LABELS:
            return Response({
                'success': False,
                'err': 'status 必須是 pending、approved、rejected 或 all',
            }, status=status.HTTP_400_BAD_REQUEST)
        qs = qs.filter(status=status_filter)

    rows = []
    for req in qs[:200]:
        coupon = req.coupon
        mission = coupon.kocmission
        campaign = mission.application.campaign if mission and mission.application else None
        row = serialize_coupon_disable_request(req)
        row.update({
            'coupon_id': coupon.coupon_id,
            'promotion_code': coupon.promotion_code,
            'coupon_status': coupon.status,
            'usage_count': coupon.usage_count,
            'vendor_id': req.vendor_id,
            'vendor_name': req.vendor.company_name if req.vendor else '',
            'koc_id': mission.koc_id if mission else '',
            'koc_name': _coupon_disable_koc_name(mission),
            'kocmission_id': mission.kocmission_id if mission else None,
            'mission_stage': mission.stage if mission else '',
            'campaign_id': str(campaign.campaign_id) if campaign else '',
            'campaign_name': campaign.name if campaign else '',
            'campaign_end_date': campaign.end_date if campaign else None,
            'reviewed_by': req.reviewed_by.name if req.reviewed_by else '',
        })
        rows.append(row)

    return Response({
        'success': True,
        'err': '',
        'pending_count': CouponDisableRequest.objects.filter(status='pending').count(),
        'requests': rows,
    }, status=status.HTTP_200_OK)


@api_view(['POST'])
@permission_classes([AllowAny])
def admin_coupon_disable_review(request):
    admin_obj, err = require_admin_role(request, REVIEW_ADMIN_ROLES, source='data')
    if err:
        return err

    request_id = request.data.get('request_id')
    action = (request.data.get('action') or '').strip()
    review_note = (request.data.get('review_note') or '').strip()

    if not request_id:
        return Response({'success': False, 'err': 'request_id is required'}, status=status.HTTP_400_BAD_REQUEST)
    if action not in ('approve', 'reject'):
        return Response({'success': False, 'err': 'action 必須是 approve 或 reject'}, status=status.HTTP_400_BAD_REQUEST)
    if action == 'reject' and not review_note:
        return Response({'success': False, 'err': '退回申請時請填寫退回理由，會通知廠商'}, status=status.HTTP_400_BAD_REQUEST)
    if len(review_note) > COUPON_DISABLE_NOTE_MAX:
        return Response({
            'success': False,
            'err': f'備註最多 {COUPON_DISABLE_NOTE_MAX} 個字',
        }, status=status.HTTP_400_BAD_REQUEST)

    with transaction.atomic():
        req = (
            CouponDisableRequest.objects
            .select_for_update()
            .select_related(
                'vendor',
                'coupon__kocmission__koc__user',
                'coupon__kocmission__application__campaign',
            )
            .filter(request_id=request_id)
            .first()
        )
        if not req:
            return Response({'success': False, 'err': '找不到這筆停用申請'}, status=status.HTTP_404_NOT_FOUND)
        if req.status != 'pending':
            return Response({
                'success': False,
                'err': f'這筆申請{COUPON_DISABLE_STATUS_LABELS.get(req.status, req.status)}，不能重複處理',
            }, status=status.HTTP_400_BAD_REQUEST)

        coupon = CouponNew.objects.select_for_update().get(coupon_id=req.coupon_id)
        mission = coupon.kocmission
        campaign = mission.application.campaign

        coupon_changed = False
        if action == 'approve' and coupon.status == 'active':
            coupon.status = 'disabled'
            coupon.deactivated_at = timezone.now()
            coupon.save(update_fields=['status', 'deactivated_at'])
            coupon_changed = True

        req.status = 'approved' if action == 'approve' else 'rejected'
        req.review_note = review_note
        req.reviewed_by = admin_obj
        req.reviewed_at = timezone.now()
        req.save(update_fields=['status', 'review_note', 'reviewed_by', 'reviewed_at'])

        AdminAuditLogs.objects.create(
            admin_id=admin_obj,
            action_type='approve_coupon_disable' if action == 'approve' else 'reject_coupon_disable',
            tasks_id=str(mission.kocmission_id),
            koc=mission.koc,
            vendor=req.vendor,
            action_reason=(
                f'優惠碼 {coupon.promotion_code}｜廠商理由：{req.reason}'
                + (f'｜備註：{review_note}' if review_note else '')
            ),
        )

    # 通知放在交易外：寫通知失敗不影響審核結果
    if action == 'approve':
        create_notification(
            vendor=req.vendor,
            category='koc',
            title='優惠碼停用申請已核准',
            body=(
                f'活動「{campaign.name}」的優惠碼 {coupon.promotion_code} 已停用。'
                + (f'平台備註：{review_note}' if review_note else '')
            ),
            reference_type='vendor_koc',
            reference_id=str(coupon.coupon_id),
        )
        if coupon_changed and mission.koc and mission.koc.user:
            create_notification(
                user=mission.koc.user,
                category='koc',
                title='優惠碼已停用',
                body=f'案件「{campaign.name}」的優惠碼 {coupon.promotion_code} 已由平台停用，之後的訂單無法再使用這組優惠碼。',
                reference_type='koc_home',
                reference_id=str(mission.kocmission_id),
            )
    else:
        create_notification(
            vendor=req.vendor,
            category='koc',
            title='優惠碼停用申請未通過',
            body=f'活動「{campaign.name}」的優惠碼 {coupon.promotion_code} 維持啟用。平台說明：{review_note}',
            reference_type='vendor_koc',
            reference_id=str(coupon.coupon_id),
        )

    return Response({
        'success': True,
        'err': '',
        'request_id': req.request_id,
        'status': req.status,
        'coupon_id': coupon.coupon_id,
        'coupon_status': coupon.status,
    }, status=status.HTTP_200_OK)


# ==============================================================================
# Platform Admin - 查看每月成效追蹤資料
# GET /platform/performance
# 可選參數：Year、Month、Campaign_id、Promotion_code
# ==============================================================================

@api_view(['GET'])
@permission_classes([AllowAny])
@admin_role_required(ALL_ADMIN_ROLES)
def admin_performance(request):
    now = timezone.localtime()

    # 沒有帶 Year、Month 時，預設查詢本月
    try:
        year = int(
            request.query_params.get('Year', now.year)
        )
        month = int(
            request.query_params.get('Month', now.month)
        )
    except (TypeError, ValueError):
        return Response({
            "success": False,
            "err": "Year 和 Month 必須是整數"
        }, status=status.HTTP_400_BAD_REQUEST)

    if month < 1 or month > 12:
        return Response({
            "success": False,
            "err": "Month 必須介於 1 到 12"
        }, status=status.HTTP_400_BAD_REQUEST)

    campaign_id = request.query_params.get('Campaign_id')
    promotion_code = request.query_params.get('Promotion_code')

    coupons = CouponNew.objects.select_related(
        'kocmission__application__campaign',
        'kocmission__koc',
    ).all().order_by('-coupon_id')

    if campaign_id:
        coupons = coupons.filter(
            kocmission__application__campaign__campaign_id=campaign_id
        )

    if promotion_code:
        coupons = coupons.filter(
            promotion_code__icontains=promotion_code
        )

    coupons = list(coupons)

    # 🔥 批次查出每個任務(kocmission)歷史累積的分潤總額，避免迴圈內逐一查詢。
    # 不用 coupon.total_commission 這個快取欄位，直接從 Earnings 帳本算才準。
    kocmission_ids = [coupon.kocmission_id for coupon in coupons]
    all_time_commission_by_kocmission_id = {
        row['kocmission']: row['total']
        for row in Earnings.objects.filter(kocmission_id__in=kocmission_ids)
        .exclude(status='cancelled')
        .values('kocmission')
        .annotate(total=Sum('amount'))
    }

    performance_data = []

    total_actual_orders = 0
    total_completed_orders = 0
    total_revenue = 0
    total_commission = 0
    coupons_used_this_month = 0

    for coupon in coupons:
        campaign = coupon.kocmission.application.campaign
        koc = coupon.kocmission.koc

        # 只查指定月份使用此優惠碼的訂單
        monthly_orders = Order.objects.filter(
            promotion_code=coupon.promotion_code,
            created_at__year=year,
            created_at__month=month,
        )

        # 只把付款完成的訂單算入營收
        completed_orders = monthly_orders.filter(
            payment_status__in=['completed', 'paid']
        )

        actual_order_count = monthly_orders.count()
        completed_order_count = completed_orders.count()

        if actual_order_count > 0:
            coupons_used_this_month += 1

        monthly_revenue = sum(
            float(order.total_amount or 0)
            for order in completed_orders
        )

        average_order_amount = (
            monthly_revenue / completed_order_count
            if completed_order_count > 0
            else 0
        )

        # 從 Earnings 計算這個月實際產生的分潤
        monthly_earnings = Earnings.objects.filter(
            kocmission=coupon.kocmission,
            order__in=completed_orders,
            created_at__year=year,
            created_at__month=month,
        ).exclude(status='cancelled')

        monthly_commission = sum(
            float(earning.amount or 0)
            for earning in monthly_earnings
        )

        total_actual_orders += actual_order_count
        total_completed_orders += completed_order_count
        total_revenue += monthly_revenue
        total_commission += monthly_commission

        performance_data.append({
            "Coupon_id": coupon.coupon_id,
            "Promotion_code": coupon.promotion_code,
            "Coupon_status": coupon.status,

            "KOCMission_id": coupon.kocmission_id,
            "KOC_id": koc.koc_id if koc else None,

            "Campaign_id": str(campaign.campaign_id),
            "Campaign_name": campaign.name,

            # 本月資料
            "Usage_count": actual_order_count,
            "Actual_order_count": actual_order_count,
            "Completed_order_count": completed_order_count,
            "Revenue": round(monthly_revenue, 2),
            "Average_order_amount": round(
                average_order_amount,
                2
            ),
            "Total_commission": round(
                monthly_commission,
                2
            ),

            # 額外保留原本 Coupon 表的累計資料
            "Usage_count_all_time": coupon.usage_count,
            "Total_commission_all_time": float(
                all_time_commission_by_kocmission_id.get(coupon.kocmission_id, 0)
            ),
        })

    overall_average_order_amount = (
        total_revenue / total_completed_orders
        if total_completed_orders > 0
        else 0
    )

    return Response({
        "success": True,
        "err": "",

        "period": {
            "Year": year,
            "Month": month,
            "Label": f"{year}-{month:02d}",
        },

        "summary": {
            "Total_coupons": len(coupons),
            "Coupons_used_this_month": coupons_used_this_month,

            # 保留原本欄位名稱，前端不用大改
            "Total_usage_count": total_actual_orders,
            "Total_actual_orders": total_actual_orders,
            "Total_completed_orders": total_completed_orders,
            "Total_revenue": round(total_revenue, 2),
            "Average_order_amount": round(
                overall_average_order_amount,
                2
            ),
            "Total_commission": round(
                total_commission,
                2
            ),
        },

        "performance": performance_data,
    }, status=status.HTTP_200_OK)


# 同意koc申請
@api_view(['POST'])
@permission_classes([AllowAny])
def koc_approve(request):
    serializer = KOCApproveSerializer(data=request.data)
    if not serializer.is_valid():
        return Response({
            "success": False,
            "err": serializer_error_message(serializer.errors)
        }, status=http_status.HTTP_400_BAD_REQUEST)

    data = serializer.validated_data

    try:
        admin = Admins.objects.get(pk=data['admin_id'])
    except Admins.DoesNotExist:
        return Response({
            "success": False,
            "err": "找不到對應的管理員"
        }, status=http_status.HTTP_404_NOT_FOUND)

    role_err = reject_unless_review_admin(admin)
    if role_err:
        return role_err

    try:
        koc = KOC.objects.select_related('user').get(pk=data['koc_id'])
    except KOC.DoesNotExist:
        return Response({
            "success": False,
            "err": "找不到對應的 KOC 申請"
        }, status=http_status.HTTP_404_NOT_FOUND)

    if koc.approval_status != 'pending':
        return Response({
            "success": False,
            "err": f"此申請目前狀態為「{koc.get_approval_status_display()}」，無法處理"
        }, status=http_status.HTTP_400_BAD_REQUEST)

    # 更新 KOC 審核狀態
    koc.approval_status = 'approved'
    koc.reject_reason = None
    koc.save()

    # 同步更新 User.role
    user = koc.user
    user.role = '1'
    user.save()

    # 寫入 AdminAuditLogs
    AdminAuditLogs.objects.create(
        admin_id=admin,
        action_type='approve_koc',
        koc=koc,
        action_reason=None,
    )

    # 寄送審核通過通知信；寄信失敗不影響審核結果，只記錄下來
    try:
        send_koc_approval_email(user)
    except Exception as email_error:
        logger.warning(f"寄送 KOC 審核通過通知信失敗（koc_id={koc.koc_id}）: {email_error}")

    return Response({
        "success": True,
        "err": "",
        "koc_id": koc.koc_id,
        "message": "已確認通過"
    }, status=http_status.HTTP_200_OK)


# 否決koc申請
@api_view(['POST'])
@permission_classes([AllowAny])
def koc_reject(request):
    serializer = KOCRejectSerializer(data=request.data)
    if not serializer.is_valid():
        return Response({
            "success": False,
            "err": serializer_error_message(serializer.errors)
        }, status=http_status.HTTP_400_BAD_REQUEST)

    data = serializer.validated_data

    try:
        admin = Admins.objects.get(pk=data['admin_id'])
    except Admins.DoesNotExist:
        return Response({
            "success": False,
            "err": "找不到對應的管理員"
        }, status=http_status.HTTP_404_NOT_FOUND)

    role_err = reject_unless_review_admin(admin)
    if role_err:
        return role_err

    try:
        koc = KOC.objects.select_related('user').get(pk=data['koc_id'])
    except KOC.DoesNotExist:
        return Response({
            "success": False,
            "err": "找不到對應的 KOC 申請"
        }, status=http_status.HTTP_404_NOT_FOUND)

    if koc.approval_status != 'pending':
        return Response({
            "success": False,
            "err": f"此申請目前狀態為「{koc.get_approval_status_display()}」，無法處理"
        }, status=http_status.HTTP_400_BAD_REQUEST)

    # 更新 KOC 審核狀態
    koc.approval_status = 'rejected'
    koc.reject_reason = data['reject_reason']
    koc.save()

    # 寫入 AdminAuditLogs
    AdminAuditLogs.objects.create(
        admin_id=admin,
        action_type='reject_koc',
        koc=koc,
        action_reason=data['reject_reason'],
    )

    # TODO: 寄送審核拒絕通知(信件或簡訊)，告知拒絕原因
    # send_rejection_notification(user, data['reject_reason'])

    return Response({
        "success": True,
        "err": "",
        "koc_id": koc.koc_id,
        "message": "已拒絕此申請"
    }, status=http_status.HTTP_200_OK)

# 顯示koc列表
@api_view(['GET'])
@permission_classes([AllowAny])
@admin_role_required(REVIEW_ADMIN_ROLES)
def koc_get_list(request):
    # 只列出審核通過的 KOC
    kocs = KOC.objects.filter(
        approval_status='approved'
    ).select_related('user').order_by('koc_id')

    result = []
    for koc in kocs:
        result.append({
            "koc_id": koc.koc_id,
            "name": koc.user.name,
            "ig_account": koc.ig_account,
            "ig_url": koc.ig_url,
            "fb_account": koc.fb_account,
            "fb_url": koc.fb_url,
            "threads_account": koc.threads_account,
            "threads_url": koc.threads_url,
            "status": 1 if koc.is_suspended else 0,  # 0:已啟用, 1:已停權
        })

    return Response({
        "success": True,
        "err": "",
        "koc_list": result,
        "total": len(result)
    }, status=http_status.HTTP_200_OK)

# 獲取koc任務詳情
@api_view(['GET'])
@permission_classes([AllowAny])
@admin_role_required(REVIEW_ADMIN_ROLES)
def koc_get_detail(request):
    sync_expired_promoting_missions()

    koc_id = request.query_params.get('koc_id')
    user_id = request.query_params.get('User_id')
    application_id = request.query_params.get('Application_id')
    kocmission_id = request.query_params.get('KOCMisson_id')
    status_param = request.query_params.get('Status')

    # 至少要有一個參數
    if not any([koc_id, user_id, application_id, kocmission_id]):
        return Response({
            "success": False,
            "err": "請至少提供一個查詢參數"
        }, status=http_status.HTTP_400_BAD_REQUEST)

    # 先找到 KOC
    try:
        if koc_id:
            koc = KOC.objects.select_related('user').get(pk=koc_id)
        elif user_id:
            koc = KOC.objects.select_related('user').get(user_id=user_id)
        else:
            koc = None
    except KOC.DoesNotExist:
        return Response({
            "success": False,
            "err": "找不到對應的 KOC"
        }, status=http_status.HTTP_404_NOT_FOUND)

    # 查詢 Application
    applications = Application.objects.filter(
        koc=koc
    ).select_related('campaign__vendor') if koc else Application.objects.none()

    if application_id:
        applications = applications.filter(application_id=application_id)
    if status_param:
        applications = applications.filter(status=status_param)

    applications = list(applications)

    # 🔥 批次查出所有活動的商品，避免迴圈內逐一查詢
    campaign_ids = [app.campaign_id for app in applications]
    campaign_products = CampaignProduct.objects.filter(
        campaign_id__in=campaign_ids
    ).select_related('product')
    product_id_map = {}
    for cp in campaign_products:
        if cp.campaign_id not in product_id_map and cp.product:
            product_id_map[cp.campaign_id] = cp.product.product_id

    # 🔥 批次查出所有申請對應的任務，依 application_id 分組，避免迴圈內逐一查詢
    missions_qs = KOCMissionNew.objects.filter(application__in=applications)
    if kocmission_id:
        missions_qs = missions_qs.filter(kocmission_id=kocmission_id)
    missions_qs = list(missions_qs)

    missions_by_application = {}
    for mission in missions_qs:
        missions_by_application.setdefault(mission.application_id, []).append(mission)

    # 🔥 批次查出所有任務對應的優惠碼，避免迴圈內逐一查詢
    coupons = CouponNew.objects.filter(kocmission__in=missions_qs)
    coupon_map = {}
    for coupon in coupons:
        if coupon.kocmission_id not in coupon_map:
            coupon_map[coupon.kocmission_id] = coupon

    result = []
    for app in applications:
        campaign = app.campaign
        vendor = campaign.vendor

        product_id = product_id_map.get(campaign.campaign_id)

        for mission in missions_by_application.get(app.application_id, []):
            # 取得優惠碼
            coupon = coupon_map.get(mission.kocmission_id)

            result.append({
                # Application 層級
                "Application_id": str(app.application_id),
                "User_id": koc.user.user_id if koc else None,
                "Brand_id": str(vendor.vendor_id),
                "Mission_id": str(campaign.campaign_id),
                "Status": app.status,

                # KOCMission 層級
                "KOCMisson_id": str(mission.kocmission_id),
                "Product_id": str(product_id) if product_id else None,
                "Promotion_code": coupon.promotion_code if coupon else None,
                "Stage": STAGE_CODE_MAP.get(mission.stage),
                "Tasks_id": str(mission.kocmission_id),
                "Deadline": campaign.end_date.strftime('%Y-%m-%d %H:%M') if campaign.end_date else None,
            })

    return Response({
        "success": True,
        "err": "",
        "total": len(result),
        "data": result
    }, status=http_status.HTTP_200_OK)
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework import status
from api.models import Admins, User, Order, Transactions, AdminAuditLogs

# ==============================================================================
# KOC 任務的管理員例外處理
#
# 任務階段平常由流程自動推進（廠商核准申請 → 撰寫文案 → KOC 交文案 → 審核中 →
# 廠商通過 → 待發佈 → KOC 交連結 → 推廣中 → 活動結束自動結案），管理員不能再
# 任意指定階段，只保留兩種例外操作，且都必須填寫原因並寫入操作紀錄：
#   POST /platform/kocmission/forceClose   強制結案（違規、廠商要求終止等）
#   POST /platform/kocmission/revertStage  退回上一階段（更正誤操作）
# Body: Admin_id, KOCMission_id, Reason
# ==============================================================================

MISSION_ADMIN_ROLES = {'super_admin', 'reviewer'}
MISSION_STAGE_LABELS = {
    'writing': '撰寫文案',
    'reviewing': '文案確認中',
    'publishing': '待發佈',
    'promoting': '推廣中',
    'completed': '已結案',
}
# 可以退回的階段 → 退回後的階段。
# KOC 不再提交文案給廠商審核（任務核准後直接進入待發佈），所以只剩推廣中可以退回待發佈。
MISSION_REVERT_TARGET = {
    'promoting': 'publishing',
}


def _get_mission_for_admin_action(request):
    """共用檢查：管理員角色、任務存在、原因必填。回傳 (admin, mission, reason, err)。"""
    admin_obj, err = require_admin_role(request, MISSION_ADMIN_ROLES, source='data')
    if err:
        return None, None, None, err

    reason = (request.data.get('Reason') or '').strip()
    if not reason:
        return None, None, None, Response({
            'success': False,
            'err': '請填寫處理原因'
        }, status=http_status.HTTP_400_BAD_REQUEST)

    try:
        mission = KOCMissionNew.objects.select_related(
            'application__campaign__vendor', 'koc__user'
        ).get(pk=request.data.get('KOCMission_id'))
    except (KOCMissionNew.DoesNotExist, ValueError, TypeError):
        return None, None, None, Response({
            'success': False,
            'err': '找不到對應的 KOC 任務'
        }, status=http_status.HTTP_404_NOT_FOUND)

    return admin_obj, mission, reason, None


def _notify_mission_parties(mission, title, body):
    """通知任務的 KOC 與廠商；通知失敗不影響操作本身。"""
    campaign = mission.application.campaign
    if mission.koc and mission.koc.user:
        create_notification(
            user=mission.koc.user,
            category='koc',
            title=title,
            body=body,
            reference_type='koc_home',
            reference_id=str(mission.kocmission_id),
        )
    if campaign.vendor:
        create_notification(
            vendor=campaign.vendor,
            category='koc',
            title=title,
            body=body,
        )


@api_view(['POST'])
@permission_classes([AllowAny])
def admin_force_close_mission(request):
    sync_expired_promoting_missions()

    admin_obj, mission, reason, err = _get_mission_for_admin_action(request)
    if err:
        return err

    if mission.stage == 'completed':
        return Response({
            'success': False,
            'err': '這個任務已經結束了'
        }, status=http_status.HTTP_400_BAD_REQUEST)

    previous_stage = mission.stage
    campaign = mission.application.campaign

    with transaction.atomic():
        mission.stage = 'completed'
        mission.end_reason = 'admin_closed'
        mission.save(update_fields=['stage', 'end_reason'])

        # 結案後優惠碼與推廣連結不能再使用；終止前下的訂單仍會給分潤
        CouponNew.objects.filter(kocmission=mission).update(status='inactive', deactivated_at=timezone.now())

        AdminAuditLogs.objects.create(
            admin_id=admin_obj,
            action_type='admin_close_mission',
            tasks_id=str(mission.kocmission_id),
            koc=mission.koc,
            vendor=campaign.vendor,
            action_reason=f'{MISSION_STAGE_LABELS.get(previous_stage, previous_stage)} → 強制結案：{reason}',
        )

    _notify_mission_parties(
        mission,
        title='任務已由平台終止',
        body=f'案件「{campaign.name}」的任務已由平台終止，原因：{reason}',
    )

    return Response({
        'success': True,
        'err': '',
        'KOCMission_id': mission.kocmission_id,
        'Stage': STAGE_CODE_MAP.get(mission.stage),
    }, status=http_status.HTTP_200_OK)


@api_view(['POST'])
@permission_classes([AllowAny])
def admin_revert_mission_stage(request):
    sync_expired_promoting_missions()

    admin_obj, mission, reason, err = _get_mission_for_admin_action(request)
    if err:
        return err

    previous_stage = mission.stage
    target_stage = MISSION_REVERT_TARGET.get(previous_stage)
    if not target_stage:
        return Response({
            'success': False,
            'err': f'「{MISSION_STAGE_LABELS.get(previous_stage, previous_stage)}」階段的任務無法退回'
        }, status=http_status.HTTP_400_BAD_REQUEST)

    campaign = mission.application.campaign
    submissions = Submissions.objects.filter(kocmission=mission).order_by('-submitted_time')
    platform_feedback = f'平台退回：{reason}'

    with transaction.atomic():
        update_fields = ['stage']
        mission.stage = target_stage

        if previous_stage == 'promoting':
            # 推廣中 → 待發佈：作品連結標成退回，KOC 要重新提交連結；
            # 優惠碼是在提交連結時啟用的，一起停用，重新提交連結後會再啟用
            latest_link = submissions.filter(submission_type='link').first()
            if latest_link:
                latest_link.status = 'revising'
                latest_link.vendor_feedback = platform_feedback
                latest_link.save(update_fields=['status', 'vendor_feedback'])
            CouponNew.objects.filter(kocmission=mission).update(status='inactive', deactivated_at=timezone.now())

        # 回到需要 KOC 交件的階段時，比照正常流程重新起算交件提醒期限
        if target_stage in ('writing', 'publishing'):
            mission.submission_deadline_at = timezone.now() + timedelta(days=SUBMISSION_REMINDER_DAYS)
            mission.submission_reminder_sent = False
            update_fields += ['submission_deadline_at', 'submission_reminder_sent']

        mission.save(update_fields=update_fields)

        AdminAuditLogs.objects.create(
            admin_id=admin_obj,
            action_type='admin_revert_mission_stage',
            tasks_id=str(mission.kocmission_id),
            koc=mission.koc,
            vendor=campaign.vendor,
            action_reason=(
                f'{MISSION_STAGE_LABELS[previous_stage]} → '
                f'{MISSION_STAGE_LABELS[target_stage]}：{reason}'
            ),
        )

    _notify_mission_parties(
        mission,
        title='任務階段已由平台調整',
        body=(
            f'案件「{campaign.name}」的任務已由平台退回到'
            f'「{MISSION_STAGE_LABELS[target_stage]}」，原因：{reason}'
        ),
    )

    return Response({
        'success': True,
        'err': '',
        'KOCMission_id': mission.kocmission_id,
        'Stage': STAGE_CODE_MAP.get(mission.stage),
    }, status=http_status.HTTP_200_OK)


# 查看全平台所有 KOC 任務
@api_view(['GET'])
@permission_classes([AllowAny])
@admin_role_required(REVIEW_ADMIN_ROLES)
def get_all_missions(request):
    from api.support_topics import campaign_status_label

    sync_expired_promoting_missions()

    # 🔥 用 select_related 一次帶出 koc/user/活動/廠商，避免迴圈內逐一查詢
    missions = KOCMissionNew.objects.select_related(
        'koc__user',
        'application__campaign__vendor'
    ).order_by('-kocmission_id')

    result = []
    for mission in missions:
        campaign = mission.application.campaign

        result.append({
            "kocmission_id": str(mission.kocmission_id),
            "koc_id": mission.koc.koc_id if mission.koc else None,
            "koc_name": mission.koc.user.name if mission.koc else None,
            "vendor_name": campaign.vendor.company_name,
            "stage": STAGE_CODE_MAP.get(mission.stage),
            "deadline": campaign.end_date.strftime('%Y-%m-%d') if campaign.end_date else None,
            # 前端「任務與活動追蹤」依活動分組顯示
            "campaign_id": str(campaign.campaign_id),
            "campaign_name": campaign.name,
            "campaign_status_label": campaign_status_label(campaign),
            "campaign_start": campaign.start_date.strftime('%Y-%m-%d') if campaign.start_date else None,
        })

    return Response({
        "success": True,
        "err": "",
        "missions": result,
        "total": len(result)
    }, status=http_status.HTTP_200_OK)


# 查看使用推薦碼的訂單與對應分潤資料
@api_view(['GET'])
@permission_classes([AllowAny])
@admin_role_required(REVIEW_ADMIN_ROLES)
def get_earnings_tracking(request):
    # 只撈訂單有帶推薦碼、且已經產生分潤紀錄的 Earnings
    earnings_list = list(
        Earnings.objects.filter(order__isnull=False)
        .exclude(order__promotion_code__isnull=True)
        .exclude(order__promotion_code='')
        .select_related('order')
        .order_by('-created_at')
    )

    # 批次查出推薦碼對應的 KOC 與任務（CouponNew -> KOCMissionNew -> KOC / 活動），
    # 前端依 KOC → 任務 → 訂單分組顯示；避免迴圈內逐一查詢
    promotion_codes = {earning.order.promotion_code for earning in earnings_list}
    coupons = CouponNew.objects.filter(
        promotion_code__in=promotion_codes
    ).select_related(
        'kocmission__koc__user',
        'kocmission__application__campaign__vendor',
    )

    coupon_info_map = {}
    for coupon in coupons:
        if coupon.promotion_code in coupon_info_map:
            continue
        mission = coupon.kocmission
        koc_user = mission.koc.user if mission and mission.koc else None
        campaign = (
            mission.application.campaign
            if mission and mission.application else None
        )
        coupon_info_map[coupon.promotion_code] = {
            "koc_user_id": koc_user.user_id if koc_user else None,
            "koc_name": (koc_user.display_name or koc_user.name) if koc_user else None,
            "kocmission_id": mission.kocmission_id if mission else None,
            "campaign_name": campaign.name if campaign else None,
            "vendor_name": (
                campaign.vendor.company_name
                if campaign and campaign.vendor else None
            ),
        }

    result = []
    for earning in earnings_list:
        promotion_code = earning.order.promotion_code
        info = coupon_info_map.get(promotion_code, {})
        result.append({
            "promotion_code": promotion_code,
            # 推薦碼查不到對應任務時（舊資料），KOC 改用分潤紀錄本身的 user
            "koc_user_id": info.get("koc_user_id") or earning.user_id,
            "koc_name": info.get("koc_name"),
            "kocmission_id": info.get("kocmission_id"),
            "campaign_name": info.get("campaign_name"),
            "vendor_name": info.get("vendor_name"),
            "order_id": str(earning.order.order_id),
            "order_total": float(earning.order.total_amount),
            "order_created_at": earning.order.created_at,
            "amount": earning.amount,
            # 舊資料沒有 original_amount，以 amount 代替；部分退款時兩者會不同
            "original_amount": (
                earning.original_amount
                if earning.original_amount is not None
                else earning.amount
            ),
            "status": earning.status,
        })

    return Response({
        "success": True,
        "err": "",
        "tracking": result,
        "total": len(result)
    }, status=http_status.HTTP_200_OK)


# ── 平台管理員登入 ──
@api_view(['POST'])
@permission_classes([AllowAny])
def admin_login(request):
    from django.utils import timezone
    email = request.data.get('Email')
    password = request.data.get('Password')

    if not email or not password:
        return Response(
            {'success': False, 'err': 'Email 和 Password 為必填'},
            status=status.HTTP_400_BAD_REQUEST
        )

    try:
        admin = Admins.objects.get(email=email)
    except Admins.DoesNotExist:
        return Response(
            {'success': False, 'err': '帳號或密碼錯誤'},
            status=status.HTTP_401_UNAUTHORIZED
        )

    if not check_password(password, admin.password):
        return Response(
            {'success': False, 'err': '帳號或密碼錯誤'},
            status=status.HTTP_401_UNAUTHORIZED
        )

    from api.auth_tokens import is_admin_disabled, issue_admin_token

    if is_admin_disabled(admin):
        return Response(
            {'success': False, 'err': '此管理員帳號已停用'},
            status=status.HTTP_403_FORBIDDEN
        )

    admin.last_login_at = timezone.now()
    admin.save(update_fields=['last_login_at'])
    # 給「登入與安全性」頁面用；寫入失敗不影響登入（函式內部自己吞例外）
    record_admin_login(admin, request)

    return Response({
        'success': True,
        # 之後每個平台 API 都要帶 Authorization: Bearer <token>（見 api/auth_tokens.py）
        'token': issue_admin_token(admin),
        'Admin_id': admin.admin_id,
        'Name': admin.name,
        'Email': admin.email,
        'Role': admin.role,
        'Status': admin.status,
        'Last_login_at': admin.last_login_at,
    }, status=status.HTTP_200_OK)


# ── 新增管理員帳號（只有 super_admin 可以） ──
# POST /platform/admins/create
# Body: Admin_id（操作者）, Name, Email, Password, Role（reviewer / finance / catalog / support / super_admin）
ADMIN_ACCOUNT_ROLES = {'reviewer', 'finance', 'catalog', 'support', 'super_admin'}
ADMIN_ROLE_LABELS = {'reviewer': '營運專員', 'finance': '財務管理', 'catalog': '上架人員', 'support': '平台客服', 'super_admin': '超級管理員'}
ADMIN_PASSWORD_MIN_LENGTH = 8


@api_view(['POST'])
@permission_classes([AllowAny])
def admin_create_account(request):
    operator, err = require_admin_role(request, {'super_admin'}, source='data')
    if err:
        return err

    name = (request.data.get('Name') or '').strip()
    email = (request.data.get('Email') or '').strip().lower()
    password = request.data.get('Password') or ''
    role = normalize_admin_role(request.data.get('Role'))

    if not name or not email or not password:
        return Response({
            'success': False,
            'err': '姓名、信箱與初始密碼皆為必填'
        }, status=status.HTTP_400_BAD_REQUEST)
    if role not in ADMIN_ACCOUNT_ROLES:
        return Response({
            'success': False,
            'err': '請選擇有效的管理員角色'
        }, status=status.HTTP_400_BAD_REQUEST)
    if len(password) < ADMIN_PASSWORD_MIN_LENGTH:
        return Response({
            'success': False,
            'err': f'初始密碼至少需要 {ADMIN_PASSWORD_MIN_LENGTH} 個字元'
        }, status=status.HTTP_400_BAD_REQUEST)
    if Admins.objects.filter(email__iexact=email).exists():
        return Response({
            'success': False,
            'err': '這個信箱已經是管理員帳號'
        }, status=status.HTTP_400_BAD_REQUEST)

    with transaction.atomic():
        new_admin = Admins.objects.create(
            name=name,
            email=email,
            password=make_password(password),
            role=role,
            status='active',
        )
        AdminAuditLogs.objects.create(
            admin_id=operator,
            action_type='create_admin',
            action_reason=f'建立{ADMIN_ROLE_LABELS[role]}帳號：{name}（{email}）',
        )

    return Response({
        'success': True,
        'err': '',
        'Admin_id': new_admin.admin_id,
        'Name': new_admin.name,
        'Email': new_admin.email,
        'Role': new_admin.role,
    }, status=status.HTTP_201_CREATED)


# ── 查看一般使用者列表 ──
@api_view(['GET'])
@permission_classes([AllowAny])
@admin_role_required(REVIEW_ADMIN_ROLES)
def get_consumers(request):
    user_id = request.query_params.get('User_id', None)
    role = request.query_params.get('Role', None)
    email = request.query_params.get('Email', None)

    users = User.objects.all()

    if user_id:
        users = users.filter(user_id=user_id)
    if role is not None:
        users = users.filter(role=str(role))
    if email:
        users = users.filter(email=email)

    result = []
    for u in users:
        result.append({
            'User_id': u.user_id,
            'Role': u.role,
            'Name': u.name,
            'Email': u.email,
            'Phone': u.phone,
            'Created_At': u.created_at,
        })

    return Response(result, status=status.HTTP_200_OK)


# ── 查看使用者訂單資料 ──
@api_view(['GET'])
@permission_classes([AllowAny])
@admin_role_required(REVIEW_ADMIN_ROLES)
def get_consumer_orders(request):
    user_id = request.query_params.get('User_id', None)
    order_id = request.query_params.get('Order_id', None)
    payment_status = request.query_params.get('payment_status', None)

    orders = Order.objects.all()

    if user_id:
        orders = orders.filter(user_id=user_id)
    if order_id:
        orders = orders.filter(order_id=order_id)
    if payment_status:
        orders = orders.filter(payment_status=payment_status)

    result = []
    for o in orders:
        result.append({
            'Order_id': str(o.order_id),
            'User_id': o.user_id,
            'Guest_id': o.guest_id,
            'Promotion_code': o.promotion_code,
            'total_amount': float(o.total_amount),
            'order_status': o.order_status,
            'payment_status': o.payment_status,
            'shipping_status': o.shipping_status,
            'Address_id': o.address_id,
            'created_at': o.created_at,
        })

    return Response(result, status=status.HTTP_200_OK)


# ── 查看訂單與付款資料 ──
@api_view(['GET'])
@permission_classes([AllowAny])
def get_payments(request):
    """
    改成直接從 Order + PaymentTransaction 組資料，不再讀舊版 Payment model。
    基準從「有 Payment 紀錄的訂單」變成「全部訂單」——包含還沒付款的，
    這樣後台才看得到卡在待付款狀態的訂單，用 payment_status=unpaid 篩選即可排除。
    走綠界的訂單用 PaymentTransaction 補上付款方式/交易編號；
    走舊版轉帳/貨到付款流程的訂單沒有 PaymentTransaction，退回顯示 Order.payment_status，
    付款方式留空——那條舊流程唯一記錄「轉帳」/「貨到付款」字樣的地方(Payment.payment_method)
    現在沒讀了，這個資訊目前無法從 Order/PaymentTransaction 還原。
    """
    _admin_obj, err = require_admin_role(request, FINANCE_ADMIN_ROLES, source='query')
    if err:
        return err

    order_id = request.query_params.get('Order_id', None)
    payment_transaction_id = request.query_params.get('Payment_id', None)
    payment_status = request.query_params.get('payment_status', None)

    # prefetch_related 一次撈完全部訂單的 PaymentTransaction，避免對每筆訂單各查一次（N+1）
    orders = Order.objects.all().prefetch_related('payment_transactions')

    if order_id:
        orders = orders.filter(order_id=order_id)
    if payment_status:
        orders = orders.filter(payment_status=payment_status)
    if payment_transaction_id:
        orders = orders.filter(payment_transactions__payment_transaction_id=payment_transaction_id)

    result = []
    for o in orders:
        payment_tx = pick_relevant_payment(o.payment_transactions.all())

        result.append({
            'Order_id': str(o.order_id),
            'User_id': o.user_id,
            'Guest_id': o.guest_id,
            'Promotion_code': o.promotion_code,
            'total_amount': float(o.total_amount),
            'order_status': o.order_status,
            'payment_status': payment_tx.status if payment_tx else o.payment_status,
            'shipping_status': o.shipping_status,
            'Address_id': o.address_id,
            'created_at': o.created_at,
            'Payment_id': payment_tx.payment_transaction_id if payment_tx else None,
            'payment_method': '信用卡' if payment_tx else None,
            'transaction_id': payment_tx.ecpay_trade_no if payment_tx else None,
        })

    return Response(result, status=status.HTTP_200_OK)


# ── 查看交易紀錄 ──
# 修正：原本這裡讀的是 t.wallets_id，但 Transactions 已經改成 koc_wallet /
# vendor_wallet 兩個各自獨立的外鍵（多型設計，見 models.py 裡的說明），沒有
# 叫 wallets_id 的欄位，原本的寫法會直接噴 AttributeError，是壞的。
# 改成用 koc_wallet / vendor_wallet 哪個有值來判斷這筆交易屬於哪種錢包，
# 順便把持有人名稱帶出來，後台列表才看得出這筆錢是誰的。
@api_view(['GET'])
@permission_classes([AllowAny])
def get_transactions(request):
    _admin_obj, err = require_admin_role(request, FINANCE_ADMIN_ROLES, source='query')
    if err:
        return err

    transaction_id = request.query_params.get('Transaction_ID', None)
    wallet_type = request.query_params.get('Wallet_type', None)  # 'koc' 或 'vendor'，選填
    wallets_id = request.query_params.get('Wallets_id', None)
    reference_type = request.query_params.get('Reference_type', None)

    transactions = (
        Transactions.objects
        .select_related('koc_wallet__koc__user', 'vendor_wallet__vendor')
        .order_by('-created_at')
    )

    if transaction_id:
        transactions = transactions.filter(transaction_id=transaction_id)
    if reference_type:
        transactions = transactions.filter(reference_type=reference_type)

    if wallet_type == 'koc':
        transactions = transactions.filter(koc_wallet__isnull=False)
        if wallets_id:
            transactions = transactions.filter(koc_wallet_id=wallets_id)
    elif wallet_type == 'vendor':
        transactions = transactions.filter(vendor_wallet__isnull=False)
        if wallets_id:
            transactions = transactions.filter(vendor_wallet_id=wallets_id)

    result = []
    for t in transactions:
        if t.koc_wallet_id:
            owner_type = 'koc'
            owner_wallet_id = t.koc_wallet_id
            owner_id = t.koc_wallet.koc_id
            owner_name = (
                t.koc_wallet.koc.user.display_name
                or t.koc_wallet.koc.user.name
            ) if t.koc_wallet.koc and t.koc_wallet.koc.user else t.koc_wallet.koc_id
        else:
            owner_type = 'vendor'
            owner_wallet_id = t.vendor_wallet_id
            owner_id = t.vendor_wallet.vendor_id
            owner_name = t.vendor_wallet.vendor.company_name if t.vendor_wallet.vendor else t.vendor_wallet.vendor_id

        result.append({
            'Transaction_ID': t.transaction_id,
            'Wallet_type': owner_type,
            'Wallets_id': owner_wallet_id,
            'Owner_id': owner_id,
            'Owner_name': owner_name,
            'Type': t.type,
            'Amount': t.amount,
            'Gross_amount': t.gross_amount,
            'Fee_amount': t.fee_amount,
            'Platform_fee_display': t.platform_fee_display,
            'Koc_commission_fee_display': t.koc_commission_fee_display,
            'Reference_type': t.reference_type,
            'Reference_id': t.reference_id,
            'created_at': t.created_at,
        })

    return Response(result, status=status.HTTP_200_OK)


# 操作紀錄 action_type 的中文名稱（平台總覽「最新系統動態」顯示用）
# 目前還會寫入的操作類型（篩選選單只列這些）。新增操作類型時，前端 admin/auditActionLabels.js 要一起加。
AUDIT_ACTION_LABELS = {
    'approve_koc': '核准 KOC 申請',
    'reject_koc': '退回 KOC 申請',
    'approve_vendor': '核准廠商入駐',
    'reject_vendor': '退回廠商申請',
    'review_vendor': '更新廠商確認狀態',
    'export_koc_payout_transfers': '匯出 KOC 撥款帳號 CSV',
    'export_vendor_payout_transfers': '匯出廠商貨款帳號 CSV',
    'generate_vendor_monthly_payout_batch': '產生廠商月撥款批次',
    'confirm_vendor_monthly_payout': '確認廠商月撥款',
    'vendor_monthly_payout_failed': '廠商月撥款失敗',
    'generate_koc_payouts': '產生 KOC 撥款',
    'confirm_koc_payout_completed': '確認 KOC 撥款完成',
    'confirm_koc_payout_failed': 'KOC 撥款失敗',
    'resolve_return_dispute_approve': '退貨爭議：同意退款',
    'resolve_return_dispute_reject': '退貨爭議：維持拒絕',
    'create_admin': '新增管理員帳號',
    'update_product_cost': '設定商品成本價',
    'return_refund': '確認退貨退款',
    'return_manual_refunded': '人工退款完成',
    'return_reject': '退貨不予退款',
    'admin_close_mission': '強制結案 KOC 任務',
    'approve_coupon_disable': '核准廠商停用優惠碼',
    'reject_coupon_disable': '退回廠商停用優惠碼申請',
    'admin_revert_mission_stage': '退回 KOC 任務階段',
    'unclaimed_record_add': '登記買家逾期未取',
    'unclaimed_record_delete': '刪除買家未取紀錄',
    'unclaimed_refund': '逾期未取訂單退款',
    'unclaimed_manual_refunded': '逾期未取人工退款完成',
}

# 舊功能留下的紀錄：程式已經不會再寫入，只用來把舊紀錄顯示成中文，不列在篩選選單裡
LEGACY_AUDIT_ACTION_LABELS = {
    'generate_vendor_monthly_settlement': '產生廠商貨款月結單（舊）',
    'confirm_vendor_settlement_paid': '確認廠商貨款已撥付（舊）',
    'confirm_vendor_settlement_failed': '廠商貨款撥付失敗（舊）',
    'reject_vendor_settlement_payment': '退回廠商貨款撥付（舊）',
    'confirm_vendor_remittance_issued': '確認廠商匯款已開立（舊）',
    'confirm_vendor_payout_completed': '確認廠商撥款完成（舊）',
    'run_monthly_vendor_payouts': '執行廠商月撥款（舊）',
    'settle_vendor_earnings': '結算廠商收入（舊）',
    'settle_campaign_earnings': '結算活動分潤（舊）',
    'notify_vendor_review_overdue': '提醒廠商確認逾期（舊）',
    'return_confirm_received': '平台確認收到退貨（舊）',
}

# tasks_id 欄位依操作類型存不同東西（撥款批次、商品、任務、退貨單…），顯示時要用對應的名稱
AUDIT_TASK_REF_LABELS = {
    'generate_vendor_monthly_payout_batch': '撥款批次',
    'confirm_vendor_monthly_payout': '撥款批次',
    'vendor_monthly_payout_failed': '撥款批次',
    'confirm_koc_payout_completed': 'KOC 撥款單',
    'confirm_koc_payout_failed': 'KOC 撥款單',
    'update_product_cost': '商品',
    'admin_close_mission': 'KOC 任務',
    'admin_revert_mission_stage': 'KOC 任務',
    'approve_coupon_disable': 'KOC 任務',
    'reject_coupon_disable': 'KOC 任務',
    'return_refund': '退貨單',
    'return_manual_refunded': '退貨單',
    'return_reject': '退貨單',
    'unclaimed_record_add': '訂單',
    'unclaimed_record_delete': '訂單',
    'unclaimed_refund': '訂單',
    'unclaimed_manual_refunded': '訂單',
}


def audit_action_label(action_type):
    return AUDIT_ACTION_LABELS.get(action_type) or LEGACY_AUDIT_ACTION_LABELS.get(action_type) or action_type


# ── 查看管理員操作紀錄 ──
# 超級管理員看得到所有管理員的紀錄，可再用 Operator_id（某位管理員）、Operator_role（某種角色）篩選；
# 其他角色只看得到自己的操作。Admin_id 是登入者本人（權限檢查用），不是篩選條件。
# 選填 Action_type、Vendor_id、Influencer_id；limit：只取最新 N 筆（平台總覽用）
@api_view(['GET'])
@permission_classes([AllowAny])
@admin_role_required(ALL_ADMIN_ROLES)
def get_audit_logs(request):
    viewer, _err = require_admin_role(request, ALL_ADMIN_ROLES, source='query')
    action_type = request.query_params.get('Action_type', None)
    vendor_id = request.query_params.get('Vendor_id', None)
    influencer_id = request.query_params.get('Influencer_id', None)
    limit = request.query_params.get('limit', None)

    logs = AdminAuditLogs.objects.select_related('admin_id', 'vendor', 'koc__user').order_by('-created_at')

    if normalize_admin_role(viewer.role) == 'super_admin':
        operator_id = request.query_params.get('Operator_id')
        if operator_id:
            logs = logs.filter(admin_id=operator_id)
        operator_role = normalize_admin_role(request.query_params.get('Operator_role'))
        if operator_role:
            # 舊資料的 role 可能存成 "Super Admin"，所以先撈出該角色的管理員再篩
            logs = logs.filter(admin_id__in=[
                a.admin_id for a in Admins.objects.only('admin_id', 'role')
                if normalize_admin_role(a.role) == operator_role
            ])
    else:
        logs = logs.filter(admin_id=viewer.admin_id)

    if action_type:
        logs = logs.filter(action_type=action_type)
    if vendor_id:
        logs = logs.filter(vendor_id=vendor_id)
    if influencer_id:
        logs = logs.filter(koc_id=influencer_id)
    if limit and limit.isdigit():
        logs = logs[:int(limit)]

    result = []
    for log in logs:
        operator_role = normalize_admin_role(log.admin_id.role)
        targets = []
        if log.vendor_id:
            targets.append({'label': '廠商', 'value': log.vendor.company_name if log.vendor else log.vendor_id})
        if log.koc_id:
            koc_user = log.koc.user if log.koc else None
            targets.append({
                'label': 'KOC',
                'value': ((koc_user.display_name or koc_user.name) if koc_user else '') or log.koc_id,
            })
        if log.tasks_id:
            targets.append({'label': AUDIT_TASK_REF_LABELS.get(log.action_type, '編號'), 'value': log.tasks_id})
        if log.submission_id:
            targets.append({'label': '投稿', 'value': log.submission_id})
        result.append({
            'Log_id': log.log_id,
            'Admin_id': log.admin_id.admin_id,
            'Admin_name': log.admin_id.name,
            'Admin_role': operator_role,
            'Admin_role_label': ADMIN_ROLE_LABELS.get(operator_role, log.admin_id.role or ''),
            'Action_type': log.action_type,
            'Action_label': audit_action_label(log.action_type),
            'Is_legacy_action': log.action_type not in AUDIT_ACTION_LABELS,
            'Submission_id': log.submission_id,
            'Tasks_id': log.tasks_id,
            'Influencer_id': log.koc_id,
            'Vendor_id': log.vendor_id,
            'Targets': targets,
            'Action_reason': log.action_reason,
            'created_at': log.created_at,
        })

    return Response(result, status=status.HTTP_200_OK)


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


# ==============================================================================
# 勞務報酬單（勞報單）審核
# ==============================================================================

@api_view(['GET'])
@permission_classes([AllowAny])
@admin_role_required(FINANCE_ADMIN_ROLES)
def admin_get_tax_forms(request):
    """
    勞報單列表，給平台/財務審核用。
    URL: /platform/taxForms/getlist?status=pending_review（status 可省略，省略就回全部）
    """
    status_filter = request.query_params.get('status')

    valid_statuses = {choice[0] for choice in RemunerationForm.STATUS_CHOICES}
    if status_filter and status_filter not in valid_statuses:
        return Response({
            'success': False,
            'err': f"status 必須是 {', '.join(sorted(valid_statuses))} 其中之一"
        }, status=status.HTTP_400_BAD_REQUEST)

    forms = RemunerationForm.objects.select_related('koc__user').prefetch_related('files').order_by('-submitted_at')

    if status_filter:
        forms = forms.filter(status=status_filter)

    result = []
    for form in forms:
        koc_user = form.koc.user if form.koc else None

        result.append({
            'form_id': form.form_id,
            'koc_id': form.koc_id,
            'koc_name': (koc_user.display_name or koc_user.name) if koc_user else '',
            'service_content': REMUNERATION_SERVICE_CONTENT,
            'amount': form.amount,
            # KOC 申報當下輸入的收款帳戶，審核時財務可以跟上傳的勞報單檔案核對是否一致
            'bank_code': form.bank_code,
            'bank_account': form.bank_account,
            'status': form.status,
            # 舊流程的雲端連結（新的單是空字串）；新的單看 files（新到舊，第一筆是目前送審的檔案）
            'cloud_link_url': form.cloud_link_url,
            'files': [serialize_tax_form_file(f) for f in form.files.all()],
            'submitted_at': form.submitted_at,
            'reviewed_at': form.reviewed_at,
            'reject_reason': form.reject_reason,
        })

    return Response({
        'success': True,
        'err': '',
        'forms': result,
    }, status=status.HTTP_200_OK)


@api_view(['POST'])
@permission_classes([AllowAny])
@admin_role_required(FINANCE_ADMIN_ROLES)
def admin_review_tax_form(request):
    """
    平台/財務審核勞報單：通過或退回。
    URL: /platform/taxForms/review

    Request:
    {
        "form_id": 1,
        "admin_id": "1",
        "action": "approve" | "reject",
        "reject_reason": "簽名不清楚"   # action=reject 時必填
    }
    """
    form_id = request.data.get('form_id')
    admin_id = request.data.get('admin_id')
    action = request.data.get('action')
    reject_reason = (request.data.get('reject_reason') or '').strip()

    if not form_id:
        return Response({'success': False, 'err': 'form_id is required'}, status=status.HTTP_400_BAD_REQUEST)
    if not admin_id:
        return Response({'success': False, 'err': 'admin_id is required'}, status=status.HTTP_400_BAD_REQUEST)
    if action not in ('approve', 'reject'):
        return Response({'success': False, 'err': "action 必須是 'approve' 或 'reject'"}, status=status.HTTP_400_BAD_REQUEST)
    if action == 'reject' and not reject_reason:
        return Response({'success': False, 'err': '退回時必須填寫原因'}, status=status.HTTP_400_BAD_REQUEST)

    try:
        form = RemunerationForm.objects.select_related('koc__user').get(form_id=form_id)
    except RemunerationForm.DoesNotExist:
        return Response({'success': False, 'err': '找不到對應的勞報單'}, status=status.HTTP_404_NOT_FOUND)

    if form.status == 'approved':
        return Response({'success': False, 'err': '此勞報單已經審核通過，無法再次審核'}, status=status.HTTP_400_BAD_REQUEST)

    form.status = 'approved' if action == 'approve' else 'rejected'
    form.reviewed_at = timezone.now()
    # 審核人記登入的管理員（middleware 已確認參數的 admin_id 就是本人）
    form.reviewed_by_admin_id = str(current_id(request, 'admin') or admin_id)
    form.reject_reason = reject_reason if action == 'reject' else None
    form.save(update_fields=['status', 'reviewed_at', 'reviewed_by_admin_id', 'reject_reason'])
    # 審核結果也記在這次提交的檔案上，之後重新提交時才查得到「哪一份因為什麼被退回」
    latest_file = form.files.order_by('-file_id').first()
    if latest_file:
        latest_file.review_status = form.status
        latest_file.reject_reason = form.reject_reason
        latest_file.reviewed_at = form.reviewed_at
        latest_file.save(update_fields=['review_status', 'reject_reason', 'reviewed_at'])

    if action == 'reject':
        koc_user = form.koc.user if form.koc else None
        if koc_user and koc_user.email:
            try:
                send_tax_form_rejected_email(koc_user, form.amount, reject_reason)
            except Exception:
                logger.exception('勞報單退回通知信寄送失敗：form_id=%s', form.form_id)

    if form.koc:
        create_notification(
            user=form.koc.user,
            category='koc',
            title='勞務報酬單審核通過' if action == 'approve' else '勞務報酬單被退回',
            body=(
                f'您申報的 NT$ {form.amount:,} 勞務報酬單已審核通過。'
                if action == 'approve'
                else f'您申報的 NT$ {form.amount:,} 勞務報酬單被退回：{reject_reason}'
            ),
            reference_type='tax_form_records',
        )

    return Response({
        'success': True,
        'err': '',
        'form_id': form.form_id,
        'status': form.status,
    }, status=status.HTTP_200_OK)


@api_view(['GET'])
@permission_classes([AllowAny])
@admin_role_required(FINANCE_ADMIN_ROLES)
def admin_tax_form_file(request):
    """
    財務查看 KOC 上傳的勞報單檔案（含退回前的舊版本）。
    URL: /platform/taxForms/file?file_id=
    """
    file_id = request.query_params.get('file_id')
    if not file_id:
        return Response({'success': False, 'err': 'file_id is required'}, status=status.HTTP_400_BAD_REQUEST)
    file_record = RemunerationFormFile.objects.filter(file_id=file_id).first()
    if not file_record:
        return Response({'success': False, 'err': '找不到這個檔案'}, status=status.HTTP_404_NOT_FOUND)
    response = file_response(file_record)
    if response is None:
        return Response({'success': False, 'err': '檔案讀取失敗，請稍後再試'}, status=status.HTTP_502_BAD_GATEWAY)
    return response