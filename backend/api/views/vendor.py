import functools
import logging
import re, uuid
import secrets
from django.contrib.auth.hashers import make_password, check_password
from api.account_security import email_changed, email_in_use, require_password, start_email_change
from api.bank_accounts import bank_info_changed, mask_bank_account, notify_bank_change
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework import status, serializers
from django.utils import timezone
from datetime import datetime, time, timedelta
from django.db import transaction

from api.product_options import has_varied_option_prices, item_display_name, item_vendor_sku
from django.db.models import Sum, Count, Min
from decimal import Decimal, ROUND_HALF_UP, InvalidOperation
from api.error_messages import internal_error_message, serializer_error_message
from api.promo_codes import build_promotion_code, clean_prefix, suggest_prefixes
from api.r2_storage import upload_image_to_r2
from api.product_description_files import DescriptionFileError, DescriptionFilesField, upload_description_file

logger = logging.getLogger(__name__)

from api.views.constants import (
    CAMPAIGN_PENDING_DISCOUNT,
    sync_expired_promoting_missions,
    restore_order_stock,
    resync_bundle_stock,
    SUBMISSION_REMINDER_DAYS,
    KOC_COMMISSION_RATE_PERCENT,
)
from api.koc_performance import koc_campaign_performance, vendor_view
from api.koc_commission import (
    campaign_commission_summary,
    platform_commission_setting,
    platform_commission_summary,
)
from api.models import (
    Vendor, Product, Campaigns, CampaignProduct, Application, KOCMissionNew,
    Submissions, Order, OrderItem, CouponNew, Earnings, ChatRoom, Message,
    Address, User, ShipmentInfo, VendorEmailVerificationCode, VendorPasswordResetCode, VendorLoginHistory, ReturnRequest,
    VendorReceivable, VendorReceivablePayout, VendorPayoutBatch, VendorPayoutAdjustment, KocLinkClickDaily,
    ProductBundleItem, KOC, CouponDisableRequest,
)
from api.emails import (
    send_vendor_email_verification_email, send_invoice_notification_email,
    send_vendor_password_reset_email,
)
from api.notifications import create_notification
from api.views.campaign_end import latest_end_requests, serialize_end_request
from api.verification_codes import hash_code
from api.erp_api import item_cost_amount, item_unit_cost
from payments.services import get_order_payment_status, is_payment_effectively_failed, pick_relevant_payment, mark_payment_refund_pending
from .platform import (
    reverse_earning_and_vendor_income_for_return,
    latest_coupon_disable_requests,
    serialize_coupon_disable_request,
    COUPON_DISABLE_REASON_MIN,
    COUPON_DISABLE_REASON_MAX,
    _refunded_quantity,
    payout_batch_deductions,
    serialize_adjustment,
)

from api.vendor_serializers import (
    CodePrefixField,
    VendorRegisterSerializer,
    VendorLoginSerializer,
    VendorProfileUpdateSerializer,
    VendorProductCreateSerializer,
    VendorProductUpdateSerializer,
    VendorProductStatusSerializer,
    VendorBundleSaveSerializer,
    VendorCampaignCreateSerializer,
    VendorCampaignUpdateSerializer,
    VendorApplicationReviewSerializer,
)

from api.views.shipping import (
    create_ecpay_logistics_order,
    query_ecpay_logistics_order
)


from api.views.vendor_reports import parse_optional_date_range, build_product_performance

# 出貨回填的物流單號：各家物流單號只會有英數字與「-」
TRACKING_NUMBER_PATTERN = re.compile(r"[A-Za-z0-9-]{4,50}")

VENDOR_VERIFICATION_CODE_TTL_MINUTES = 10
VENDOR_PASSWORD_RESET_CODE_TTL_MINUTES = 10
VENDOR_PASSWORD_MIN_LENGTH = 8
# 每個廠商保留幾筆登入記錄、畫面上顯示幾筆（跟消費者/KOC 的登入記錄一致）
VENDOR_LOGIN_HISTORY_KEEP = 10
VENDOR_LOGIN_HISTORY_SHOWN = 5


def _generate_vendor_verification_code():
    # 驗證碼要用 secrets：random 是可預測的亂數，不能拿來產生驗證用的密碼
    return f"{secrets.randbelow(1_000_000):06d}"


@api_view(["POST"])
@permission_classes([AllowAny])
def vendor_register(request):
    """
    廠商註冊
    URL: /vendor/auth/register

    跟消費者/KOC 註冊（user_signup）一樣，要先寄驗證碼到信箱確認廠商真的收得到信，
    才能完成註冊；廠商在完成信箱驗證前無法登入。這跟 Vendor.status（平台審核廠商資格
    的 pending/approved/rejected）是兩件獨立的事，信箱驗證只是確認帳號本身能登入。
    """
    serializer = VendorRegisterSerializer(data=request.data)

    if not serializer.is_valid():
        return Response({
            "success": False,
            "err": serializer_error_message(serializer.errors)
        }, status=status.HTTP_400_BAD_REQUEST)

    email = serializer.validated_data.get("email")
    tax_id = serializer.validated_data.get("tax_id")

    existing_vendor = Vendor.objects.filter(email=email).first()
    if existing_vendor:
        if existing_vendor.is_verified:
            return Response({
                "success": False,
                "err": "這個 Email 已經註冊過了"
            }, status=status.HTTP_400_BAD_REQUEST)
        else:
            # 之前註冊過但沒完成信箱驗證，視為未完成的舊紀錄，
            # 刪掉重來，讓廠商可以用同一個 email 重新走一次註冊流程
            VendorEmailVerificationCode.objects.filter(vendor=existing_vendor).delete()
            existing_vendor.delete()

    if Vendor.objects.filter(tax_id=tax_id).exists():
        return Response({
            "success": False,
            "err": "這個統一編號已經註冊過了"
        }, status=status.HTTP_400_BAD_REQUEST)

    try:
        with transaction.atomic():
            vendor = serializer.save(
                password=make_password(serializer.validated_data["password"]),
                is_verified=False,
            )

            code = _generate_vendor_verification_code()
            VendorEmailVerificationCode.objects.create(
                vendor=vendor,
                code=hash_code(code),
                expires_at=timezone.now() + timedelta(minutes=VENDOR_VERIFICATION_CODE_TTL_MINUTES),
            )
            # 寄信失敗要讓整筆註冊一起 rollback，不然這個 email 會卡在
            # 「已被註冊但帳號永遠拿不到驗證碼」的死狀態
            send_vendor_email_verification_email(vendor, code)
    except Exception as email_error:
        logger.warning(f"廠商註冊寄送驗證信失敗: {email_error}")
        return Response({
            "success": False,
            "err": "驗證信寄送失敗，請稍後再試"
        }, status=status.HTTP_502_BAD_GATEWAY)

    return Response({
        "success": True,
        "err": "",
        "vendor_id": vendor.vendor_id,
        "requiresVerification": True,
    }, status=status.HTTP_201_CREATED)


## 廠商註冊信箱驗證：輸入驗證碼確認信箱真的存在
@api_view(["POST"])
@permission_classes([AllowAny])
def vendor_verify_email(request):
    """
    URL: /vendor/auth/verifyEmail
    """
    email = request.data.get("email")
    code = request.data.get("code")

    if not email or not code:
        return Response({
            "success": False,
            "err": "email、code 為必填"
        }, status=status.HTTP_400_BAD_REQUEST)

    try:
        vendor = Vendor.objects.get(email=email)
    except Vendor.DoesNotExist:
        return Response({
            "success": False,
            "err": "找不到使用這個 Email 的廠商帳號"
        }, status=status.HTTP_404_NOT_FOUND)

    if vendor.is_verified:
        return Response({"success": True, "err": ""}, status=status.HTTP_200_OK)

    verification = VendorEmailVerificationCode.objects.filter(
        vendor=vendor, code=hash_code(code), is_used=False
    ).order_by("-created_at").first()

    if not verification:
        return Response({
            "success": False,
            "err": "驗證碼錯誤"
        }, status=status.HTTP_400_BAD_REQUEST)

    if verification.expires_at < timezone.now():
        return Response({
            "success": False,
            "err": "驗證碼已過期，請重新寄送"
        }, status=status.HTTP_400_BAD_REQUEST)

    vendor.is_verified = True
    vendor.save(update_fields=["is_verified"])

    verification.is_used = True
    verification.save(update_fields=["is_used"])

    return Response({"success": True, "err": ""}, status=status.HTTP_200_OK)


## 重新寄送廠商註冊驗證碼
@api_view(["POST"])
@permission_classes([AllowAny])
def vendor_resend_verification_code(request):
    """
    URL: /vendor/auth/resendVerification
    """
    email = request.data.get("email")

    if not email:
        return Response({
            "success": False,
            "err": "email 為必填"
        }, status=status.HTTP_400_BAD_REQUEST)

    try:
        vendor = Vendor.objects.get(email=email)
    except Vendor.DoesNotExist:
        return Response({
            "success": False,
            "err": "找不到使用這個 Email 的廠商帳號"
        }, status=status.HTTP_404_NOT_FOUND)

    if vendor.is_verified:
        return Response({
            "success": False,
            "err": "此帳號已經完成驗證"
        }, status=status.HTTP_400_BAD_REQUEST)

    code = _generate_vendor_verification_code()
    VendorEmailVerificationCode.objects.create(
        vendor=vendor,
        code=hash_code(code),
        expires_at=timezone.now() + timedelta(minutes=VENDOR_VERIFICATION_CODE_TTL_MINUTES),
    )

    try:
        send_vendor_email_verification_email(vendor, code)
    except Exception as email_error:
        logger.warning(f"重新寄送廠商驗證信失敗（vendor_id={vendor.vendor_id}）: {email_error}")
        return Response({
            "success": False,
            "err": "驗證信寄送失敗，請稍後再試"
        }, status=status.HTTP_502_BAD_GATEWAY)

    return Response({"success": True, "err": ""}, status=status.HTTP_200_OK)


@api_view(["POST"])
@permission_classes([AllowAny])
def vendor_login(request):
    """
    廠商登入
    URL: /vendor/auth/login
    """
    serializer = VendorLoginSerializer(data=request.data)

    if not serializer.is_valid():
        return Response({
            "success": False,
            "err": serializer_error_message(serializer.errors)
        }, status=status.HTTP_400_BAD_REQUEST)

    email = serializer.validated_data["email"]
    vendor_id = serializer.validated_data["vendor_id"]
    password = serializer.validated_data["password"]

    # 用 Email 登入（不分大小寫）；沒帶 Email 才退回用廠商編號（舊的呼叫方式）。
    # Vendor.email 在資料庫沒有設唯一，萬一有重複的信箱，就以密碼對得上的那個帳號為準。
    if email:
        candidates = Vendor.objects.filter(email__iexact=email).order_by("vendor_id")
    else:
        candidates = Vendor.objects.filter(vendor_id=vendor_id)

    # 密碼一律以雜湊比對；原本允許明文比對的後門已移除，
    # 資料庫裡的明文測試密碼已全部轉成雜湊（密碼本身不變）
    vendor = next(
        (candidate for candidate in candidates if check_password(password, candidate.password)),
        None,
    )

    if not vendor:
        # 帳號不存在與密碼錯誤回傳同一個訊息，避免別人藉登入頁試出哪些廠商帳號存在
        return Response({
            "success": False,
            "err": "Email 或密碼錯誤"
        }, status=status.HTTP_401_UNAUTHORIZED)

    # 信箱還沒驗證不能登入，前端要能分辨這種情況去導去驗證流程。
    # 把帳號上登記的 email 一併帶回去給前端開驗證彈窗（用登記的那個，不用使用者輸入的大小寫）
    # ——這個時間點密碼已經驗證正確，不是洩漏帳號資訊給不相關的人。
    if not vendor.is_verified:
        return Response({
            "success": False,
            "err": "請先完成 Email 驗證",
            "needsVerification": True,
            "email": vendor.email,
        }, status=status.HTTP_403_FORBIDDEN)

    # 記錄登入記錄（後台「登入與安全性」顯示用）；寫入失敗不影響登入
    try:
        VendorLoginHistory.objects.create(
            vendor=vendor,
            ip_address=request.META.get("REMOTE_ADDR", ""),
            user_agent=request.META.get("HTTP_USER_AGENT", "")[:255],
        )
        old_ids = list(
            VendorLoginHistory.objects
            .filter(vendor=vendor)
            .order_by("-login_at", "-log_id")
            .values_list("log_id", flat=True)[VENDOR_LOGIN_HISTORY_KEEP:]
        )
        if old_ids:
            VendorLoginHistory.objects.filter(log_id__in=old_ids).delete()
    except Exception:
        pass

    from api.auth_tokens import issue_vendor_token

    return Response({
        "success": True,
        "err": "",
        "vendor_id": vendor.vendor_id,
        # 之後每個廠商 API 都要帶 Authorization: Bearer <token>（見 api/auth_tokens.py）
        "token": issue_vendor_token(vendor),
    }, status=status.HTTP_200_OK)


@api_view(["GET"])
@permission_classes([AllowAny])
def vendor_login_history(request):
    """
    廠商後台「登入與安全性」：最近的登入記錄、上次更新密碼的時間
    URL: /vendor/auth/loginHistory?vendor_id=
    """
    vendor = Vendor.objects.filter(vendor_id=request.GET.get("vendor_id")).first()
    if not vendor:
        return Response({
            "success": False,
            "err": "找不到廠商資料，請重新登入"
        }, status=status.HTTP_404_NOT_FOUND)

    logs = (
        VendorLoginHistory.objects
        .filter(vendor=vendor)
        .order_by("-login_at", "-log_id")[:VENDOR_LOGIN_HISTORY_SHOWN]
    )
    return Response({
        "success": True,
        "err": "",
        "password_updated_at": vendor.password_updated_at,
        "logs": [
            {
                "log_id": log.log_id,
                "ip_address": log.ip_address,
                "user_agent": log.user_agent,
                "login_at": log.login_at,
            }
            for log in logs
        ],
    }, status=status.HTTP_200_OK)


@api_view(["POST"])
@permission_classes([AllowAny])
def vendor_change_password(request):
    """
    廠商後台更新密碼：要先輸入目前密碼
    URL: /vendor/auth/changePassword  {vendor_id, current_password, new_password}
    """
    vendor_id = request.data.get("vendor_id")
    current_password = request.data.get("current_password") or ""
    new_password = request.data.get("new_password") or ""

    if not vendor_id or not current_password or not new_password:
        return Response({
            "success": False,
            "err": "請輸入目前密碼與新密碼"
        }, status=status.HTTP_400_BAD_REQUEST)

    if len(new_password) < VENDOR_PASSWORD_MIN_LENGTH:
        return Response({
            "success": False,
            "err": f"新密碼需至少 {VENDOR_PASSWORD_MIN_LENGTH} 位"
        }, status=status.HTTP_400_BAD_REQUEST)

    vendor = Vendor.objects.filter(vendor_id=vendor_id).first()
    if not vendor:
        return Response({
            "success": False,
            "err": "找不到廠商資料，請重新登入"
        }, status=status.HTTP_404_NOT_FOUND)

    if not check_password(current_password, vendor.password):
        return Response({
            "success": False,
            "err": "目前密碼不正確"
        }, status=status.HTTP_401_UNAUTHORIZED)

    vendor.password = make_password(new_password)
    vendor.password_updated_at = timezone.now()
    vendor.save(update_fields=["password", "password_updated_at"])

    from api.auth_tokens import issue_vendor_token

    return Response({
        "success": True,
        "err": "",
        "password_updated_at": vendor.password_updated_at,
        # 改密碼後舊的 token 全部失效（其他裝置會被登出），這台換成新 token 繼續使用
        "token": issue_vendor_token(vendor),
    }, status=status.HTTP_200_OK)

def _find_vendor_by_email(email):
    """用 Email 找廠商（不分大小寫）；Vendor.email 沒有設唯一，萬一重複就取廠商編號最小的那個。"""
    email = (email or "").strip()
    if not email:
        return None
    return Vendor.objects.filter(email__iexact=email).order_by("vendor_id").first()


@api_view(["POST"])
@permission_classes([AllowAny])
def vendor_forgot_password(request):
    """
    廠商忘記密碼：寄驗證碼到廠商登記的信箱（流程比照消費者/KOC 的 user/password/forgot）
    URL: /vendor/auth/password/forgot  {email}
    """
    email = (request.data.get("email") or "").strip()
    if not email:
        return Response({
            "success": False,
            "err": "請輸入 Email"
        }, status=status.HTTP_400_BAD_REQUEST)

    vendor = _find_vendor_by_email(email)
    if not vendor:
        return Response({
            "success": False,
            "err": "找不到使用這個 Email 的廠商帳號"
        }, status=status.HTTP_404_NOT_FOUND)

    # 重新申請時，之前還沒用掉的驗證碼一律作廢，只有最新寄出的那組有效
    VendorPasswordResetCode.objects.filter(vendor=vendor, is_used=False).update(is_used=True)

    code = _generate_vendor_verification_code()
    VendorPasswordResetCode.objects.create(
        vendor=vendor,
        code=hash_code(code),
        expires_at=timezone.now() + timedelta(minutes=VENDOR_PASSWORD_RESET_CODE_TTL_MINUTES),
    )

    try:
        send_vendor_password_reset_email(vendor, code)
    except Exception as email_error:
        logger.warning(f"寄送廠商忘記密碼驗證碼失敗（vendor_id={vendor.vendor_id}）: {email_error}")
        return Response({
            "success": False,
            "err": "驗證碼寄送失敗，請稍後再試"
        }, status=status.HTTP_502_BAD_GATEWAY)

    return Response({"success": True, "err": ""}, status=status.HTTP_200_OK)


@api_view(["POST"])
@permission_classes([AllowAny])
def vendor_reset_password(request):
    """
    廠商忘記密碼：驗證驗證碼並重設密碼
    URL: /vendor/auth/password/reset  {email, code, new_password}
    """
    email = (request.data.get("email") or "").strip()
    code = str(request.data.get("code") or "").strip()
    new_password = request.data.get("new_password") or ""

    if not email or not code or not new_password:
        return Response({
            "success": False,
            "err": "請輸入 Email、驗證碼與新密碼"
        }, status=status.HTTP_400_BAD_REQUEST)

    if len(new_password) < VENDOR_PASSWORD_MIN_LENGTH:
        return Response({
            "success": False,
            "err": f"密碼需至少 {VENDOR_PASSWORD_MIN_LENGTH} 位"
        }, status=status.HTTP_400_BAD_REQUEST)

    vendor = _find_vendor_by_email(email)
    if not vendor:
        return Response({
            "success": False,
            "err": "找不到使用這個 Email 的廠商帳號"
        }, status=status.HTTP_404_NOT_FOUND)

    reset_code = (
        VendorPasswordResetCode.objects
        .filter(vendor=vendor, code=hash_code(code), is_used=False)
        .order_by("-created_at")
        .first()
    )

    if not reset_code:
        return Response({
            "success": False,
            "err": "驗證碼錯誤"
        }, status=status.HTTP_400_BAD_REQUEST)

    if reset_code.expires_at < timezone.now():
        return Response({
            "success": False,
            "err": "驗證碼已過期，請重新申請"
        }, status=status.HTTP_400_BAD_REQUEST)

    vendor.password = make_password(new_password)
    vendor.password_updated_at = timezone.now()
    vendor.save(update_fields=["password", "password_updated_at"])

    reset_code.is_used = True
    reset_code.save(update_fields=["is_used"])

    return Response({"success": True, "err": ""}, status=status.HTTP_200_OK)


@api_view(["GET"])
@permission_classes([AllowAny])
def vendor_profile_get(request):
    """
    取得廠商資料
    URL: /vendor/profile/get
    """
    vendor_id = request.GET.get("vendor_id")

    if not vendor_id:
        return Response({
            "success": False,
            "err": "vendor_id is required"
        }, status=status.HTTP_400_BAD_REQUEST)

    try:
        vendor = Vendor.objects.get(vendor_id=vendor_id)
    except Vendor.DoesNotExist:
        return Response({
            "success": False,
            "err": "Vendor not found"
        }, status=status.HTTP_404_NOT_FOUND)

    return Response({
        "success": True,
        "err": "",
        "vendor": {
            "vendor_id": vendor.vendor_id,
            "company_name": vendor.company_name,
            "contact_name": vendor.contact_name,
            "email": vendor.email,
            "tax_id": vendor.tax_id,
            "sender_name": vendor.sender_name,
            "sender_phone": vendor.sender_phone,
            "sender_postal_code": vendor.sender_postal_code,
            "sender_city": vendor.sender_city,
            "sender_district": vendor.sender_district,
            "sender_address": vendor.sender_address,
            "return_store_id": vendor.return_store_id,
            "return_store_name": vendor.return_store_name,
            "return_store_address": vendor.return_store_address,
            "return_receiver_name": vendor.return_receiver_name,
            "return_receiver_phone": vendor.return_receiver_phone,
            "bank_code": vendor.bank_code,
            "bank_account_masked": mask_bank_account(vendor.bank_account),
            "bank_account_name": vendor.bank_account_name,
            "created_at": vendor.created_at,
        }
    }, status=status.HTTP_200_OK)

@api_view(["POST"])
@permission_classes([AllowAny])
def vendor_profile_update(request):
    """
    修改廠商資料
    URL: /vendor/profile/update
    """
    vendor_id = request.data.get("vendor_id")

    if not vendor_id:
        return Response({
            "success": False,
            "err": "vendor_id is required"
        }, status=status.HTTP_400_BAD_REQUEST)

    try:
        vendor = Vendor.objects.get(vendor_id=vendor_id)
    except Vendor.DoesNotExist:
        return Response({
            "success": False,
            "err": "Vendor not found"
        }, status=status.HTTP_404_NOT_FOUND)

    serializer = VendorProfileUpdateSerializer(
        vendor,
        data=request.data,
        partial=True
    )

    if not serializer.is_valid():
        return Response({
            "success": False,
            "err": serializer_error_message(serializer.errors)
        }, status=status.HTTP_400_BAD_REQUEST)

    previous_email = vendor.email
    email_was_changed = email_changed(previous_email, request.data.get("email"))
    bank_changed = bank_info_changed(
        {
            "bank_code": vendor.bank_code,
            "bank_account": vendor.bank_account,
            "bank_account_name": vendor.bank_account_name,
        },
        request.data,
    )
    if bank_changed or email_was_changed:
        action = "變更 Email" if email_was_changed and not bank_changed else "變更銀行帳戶"
        denied = require_password(
            f"vendor:{vendor.vendor_id}", vendor.password, request.data.get("current_password"), action,
        )
        if denied:
            return denied

    # Email 不在這裡直接變更：驗證碼寄到新信箱，輸入後才生效（見 api/account_security.py）
    email_pending = None
    if email_was_changed:
        if email_in_use(vendor, request.data.get("email")):
            return Response({
                "success": False,
                "err": "此 Email 已被使用"
            }, status=status.HTTP_400_BAD_REQUEST)
        try:
            email_pending = start_email_change(
                vendor, vendor.contact_name or vendor.company_name, request.data.get("email"),
            )
        except Exception:
            logger.exception("變更 Email 驗證碼寄送失敗（vendor_id=%s）", vendor.vendor_id)
            return Response({
                "success": False,
                "err": "驗證碼寄送失敗，請稍後再試；這次的修改都沒有儲存"
            }, status=status.HTTP_502_BAD_GATEWAY)

    serializer.save(email=previous_email) if email_was_changed else serializer.save()

    if bank_changed:
        notify_bank_change(
            vendor.contact_name or vendor.company_name, [previous_email, vendor.email],
            vendor.bank_code, vendor.bank_account,
        )
    return Response({
        "success": True,
        "err": "",
        "email_pending": email_pending,
        "vendor_id": vendor.vendor_id
    }, status=status.HTTP_200_OK)



def _vendor_product_create_impl(request):
    """
    新增商品
    URL: /vendor/product/create
    """
    from api.product_options import (
        ProductOptionError, apply_images, apply_options, parse_image_urls, parse_options, parse_quantity_prices,
        validate_quantity_prices,
    )

    data = request.data.copy()

    if not data.get("status"):
        data["status"] = "active"

    serializer = VendorProductCreateSerializer(data=data)

    if not serializer.is_valid():
        return Response({
            "success": False,
            "err": serializer_error_message(serializer.errors)
        }, status=status.HTTP_400_BAD_REQUEST)

    vendor_id = serializer.validated_data.get("vendor_id")

    if not Vendor.objects.filter(vendor_id=vendor_id).exists():
        return Response({
            "success": False,
            "err": "Vendor not found"
        }, status=status.HTTP_404_NOT_FOUND)

    # 多張照片與選項（見 api/product_options.py）：先全部驗證，有錯就不建立商品
    try:
        image_urls = parse_image_urls(request.data)
        parsed_options = parse_options(request.data)
        quantity_prices = parse_quantity_prices(request.data)
    except ProductOptionError as error:
        return Response({"success": False, "err": str(error)}, status=status.HTTP_400_BAD_REQUEST)
    if image_urls is None and data.get("image_url"):
        image_urls = [data.get("image_url")]

    try:
        with transaction.atomic():
            product = serializer.save()
            if image_urls is not None:
                apply_images(product, image_urls)
            if parsed_options is not None:
                apply_options(product, *parsed_options)
            if quantity_prices is not None:
                product.quantity_prices = quantity_prices
                product.save(update_fields=['quantity_prices'])
            validate_quantity_prices(product)
    except ProductOptionError as error:
        return Response({"success": False, "err": str(error)}, status=status.HTTP_400_BAD_REQUEST)

    return Response({
        "success": True,
        "err": "",
        "product_id": product.product_id,
        "status": product.status
    }, status=status.HTTP_201_CREATED)


@api_view(["POST"])
@permission_classes([AllowAny])
def vendor_product_create(request):
    return _vendor_product_create_impl(request)


def _vendor_product_update_impl(request):
    """
    修改商品資料
    URL: /vendor/product/update
    """
    product_id = request.data.get("product_id")
    vendor_id = request.data.get("vendor_id")

    if not product_id:
        return Response({
            "success": False,
            "err": "product_id is required"
        }, status=status.HTTP_400_BAD_REQUEST)

    if not vendor_id:
        return Response({
            "success": False,
            "err": "vendor_id is required"
        }, status=status.HTTP_400_BAD_REQUEST)

    try:
        product = Product.objects.get(product_id=product_id, vendor_id=vendor_id)
    except Product.DoesNotExist:
        return Response({
            "success": False,
            "err": "Product not found"
        }, status=status.HTTP_404_NOT_FOUND)

    # 組合商品的庫存是算出來的，不能從一般商品編輯直接改
    if product.is_bundle:
        return Response({
            "success": False,
            "err": "組合商品請到「組合商品」頁面修改"
        }, status=status.HTTP_400_BAD_REQUEST)

    from api.product_options import (
        ProductOptionError, apply_images, apply_options, parse_image_urls, parse_options, parse_quantity_prices,
        validate_quantity_prices,
    )

    serializer = VendorProductUpdateSerializer(
        product,
        data=request.data,
        partial=True
    )

    if not serializer.is_valid():
        return Response({
            "success": False,
            "err": serializer_error_message(serializer.errors)
        }, status=status.HTTP_400_BAD_REQUEST)

    try:
        image_urls = parse_image_urls(request.data)
        parsed_options = parse_options(request.data)
        quantity_prices = parse_quantity_prices(request.data)
    except ProductOptionError as error:
        return Response({"success": False, "err": str(error)}, status=status.HTTP_400_BAD_REQUEST)

    # 已經是不同售價的舊資料不擋，才不會連改庫存都改不了
    had_varied_prices = has_varied_option_prices(product)
    previous_status = product.status

    try:
        with transaction.atomic():
            serializer.save()
            if image_urls is not None:
                apply_images(product, image_urls)
            if parsed_options is not None:
                apply_options(product, *parsed_options)
            if quantity_prices is not None:
                product.quantity_prices = quantity_prices
                product.save(update_fields=['quantity_prices'])
            validate_quantity_prices(product)
            if not had_varied_prices and has_varied_option_prices(product):
                fixed_campaign = find_running_fixed_discount_campaign(product.product_id)
                if fixed_campaign is not None:
                    raise ProductOptionError(
                        f"此商品參加的活動「{fixed_campaign.name}」是固定金額折扣，選項不能設定不同售價；"
                        "請先把活動折扣改成百分比，已有優惠碼被使用的活動要等活動結束後再調整"
                    )
    except ProductOptionError as error:
        return Response({"success": False, "err": str(error)}, status=status.HTTP_400_BAD_REQUEST)

    # 單品庫存變了，用到它的組合可售組數也要跟著更新
    resync_bundle_stock(component_ids=[product.product_id])

    # 商品下架/上架連動用這個商品推廣的 KOC 任務（見 _delist_missions_for_product）
    moved_count = 0
    restored_count = 0
    skipped_count = 0
    if previous_status == "active" and product.status == "inactive":
        moved_count = _delist_missions_for_product(product)
    elif previous_status == "inactive" and product.status == "active":
        restored_count, skipped_count = _relist_missions_for_product(product)

    return Response({
        "success": True,
        "err": "",
        "product_id": product.product_id,
        "moved_mission_count": moved_count,
        "restored_mission_count": restored_count,
        "skipped_mission_count": skipped_count,
    }, status=status.HTTP_200_OK)


@api_view(["POST"])
@permission_classes([AllowAny])
def vendor_product_update(request):
    return _vendor_product_update_impl(request)


def _vendor_product_update_status_impl(request):
    """
    商品上架 / 下架
    URL: /vendor/product/updateStatus
    """
    serializer = VendorProductStatusSerializer(data=request.data)

    if not serializer.is_valid():
        return Response({
            "success": False,
            "err": serializer_error_message(serializer.errors)
        }, status=status.HTTP_400_BAD_REQUEST)

    product_id = serializer.validated_data["product_id"]
    vendor_id = serializer.validated_data["vendor_id"]
    new_status = serializer.validated_data["status"]

    if new_status not in ["active", "inactive"]:
        return Response({
            "success": False,
            "err": "Invalid status"
        }, status=status.HTTP_400_BAD_REQUEST)

    try:
        product = Product.objects.get(product_id=product_id, vendor_id=vendor_id)
    except Product.DoesNotExist:
        return Response({
            "success": False,
            "err": "Product not found"
        }, status=status.HTTP_404_NOT_FOUND)

    previous_status = product.status
    product.status = new_status
    product.save()

    # 組成商品下架時，用到它的組合可售組數會變 0；重新上架再算回來
    if not product.is_bundle:
        resync_bundle_stock(component_ids=[product.product_id])

    # 商品下架/上架連動用這個商品推廣的 KOC 任務：下架時還沒結案的任務先移到已結案
    # （不算違規）；重新上架時，如果活動還沒真的過期就復原回原本階段。
    moved_count = 0
    restored_count = 0
    skipped_count = 0
    if previous_status == "active" and new_status == "inactive":
        moved_count = _delist_missions_for_product(product)
    elif previous_status == "inactive" and new_status == "active":
        restored_count, skipped_count = _relist_missions_for_product(product)

    return Response({
        "success": True,
        "err": "",
        "product_id": product.product_id,
        "status": product.status,
        "moved_mission_count": moved_count,
        "restored_mission_count": restored_count,
        "skipped_mission_count": skipped_count,
    }, status=status.HTTP_200_OK)


@api_view(["POST"])
@permission_classes([AllowAny])
def vendor_product_update_status(request):
    return _vendor_product_update_status_impl(request)


def _vendor_product_delete_impl(request):
    """
    刪除商品
    URL: /vendor/product/delete

    只有未被活動綁定、且沒有訂單紀錄的商品可以刪除。
    """
    vendor_id = request.data.get("vendor_id")
    product_id = request.data.get("product_id")

    if not vendor_id:
        return Response({
            "success": False,
            "err": "vendor_id is required"
        }, status=status.HTTP_400_BAD_REQUEST)

    if not product_id:
        return Response({
            "success": False,
            "err": "product_id is required"
        }, status=status.HTTP_400_BAD_REQUEST)

    try:
        product = Product.objects.get(
            product_id=product_id,
            vendor_id=vendor_id
        )
    except Product.DoesNotExist:
        return Response({
            "success": False,
            "err": "Product not found"
        }, status=status.HTTP_404_NOT_FOUND)

    # 已綁定活動，不允許刪除
    if CampaignProduct.objects.filter(
        product=product
    ).exists():
        return Response({
            "success": False,
            "err": "此商品已綁定活動，無法刪除；請改為下架商品"
        }, status=status.HTTP_400_BAD_REQUEST)

    # 被組合商品用到，不允許刪除（組合內容會憑空少一項）
    if ProductBundleItem.objects.filter(
        component=product
    ).exists():
        return Response({
            "success": False,
            "err": "此商品已被組合商品使用，請先從組合中移除，或改為下架商品"
        }, status=status.HTTP_400_BAD_REQUEST)

    # 已有訂單紀錄，不允許刪除
    if OrderItem.objects.filter(
        product=product
    ).exists():
        return Response({
            "success": False,
            "err": "此商品已有訂單紀錄，無法刪除；請改為下架商品"
        }, status=status.HTTP_400_BAD_REQUEST)

    deleted_product_id = product.product_id
    product.delete()

    return Response({
        "success": True,
        "err": "",
        "product_id": deleted_product_id
    }, status=status.HTTP_200_OK)


@api_view(["POST"])
@permission_classes([AllowAny])
def vendor_product_delete(request):
    return _vendor_product_delete_impl(request)


def _vendor_product_getlist_impl(request):
    """
    獲取商品清單
    URL: /vendor/product/getlist
    """
    vendor_id = request.GET.get("vendor_id")
    product_status = request.GET.get("status")
    # 預設只列一般商品；組合商品有自己的頁面（/vendor/bundle/getlist）
    include_bundles = request.GET.get("include_bundles") in ("1", "true", "True")

    if not vendor_id:
        return Response({
            "success": False,
            "err": "vendor_id is required"
        }, status=status.HTTP_400_BAD_REQUEST)

    products = Product.objects.filter(vendor_id=vendor_id)

    if not include_bundles:
        products = products.filter(is_bundle=False)

    if product_status:
        products = products.filter(status=product_status)

    # 透過 OrderItem 加總每個商品「實際」賣出的數量與銷售額，
    # 而不是讓前端顯示寫死的 0。
    sold_data = (
        OrderItem.objects
        .filter(
            product__vendor_id=vendor_id,
            order__payment_status__in=["paid", "completed"]
        )
        .values("product_id")
        .annotate(
            quantity_sold=Sum("quantity"),
            total_sales=Sum("subtotal")
        )
    )

    sold_map = {
        row["product_id"]: {
            "quantity_sold": row["quantity_sold"] or 0,
            "total_sales": row["total_sales"] or 0
        }
        for row in sold_data
    }

    # 「推廣中」要看商品是否真的掛在一個「進行中」的活動上
    # （活動狀態為 active，且現在時間落在 start_date ~ end_date 之間），
    # 不是單純看商品自己的上架/下架狀態。
    now = timezone.now()

    promoting_product_ids = set(
        CampaignProduct.objects
        .filter(
            product__vendor_id=vendor_id,
            campaign__status="active",
            campaign__start_date__lte=now,
            campaign__end_date__gte=now
        )
        .values_list("product_id", flat=True)
    )

    bound_campaign_map = _bound_campaigns_by_product(vendor_id)

    from api.product_options import product_image_urls, serialize_options

    product_list = []

    for product in products.prefetch_related('options'):
        sold_info = sold_map.get(
            product.product_id,
            {"quantity_sold": 0, "total_sales": 0}
        )

        product_list.append({
            "product_id": product.product_id,
            "product_name": product.product_name,
            "description": product.description,
            "description_files": product.description_files or [],
            "image_url": product.image_url,
            "price": product.price,
            "discounted_price": product.discounted_price,
            "stock": product.stock,
            "quantity_sold": sold_info["quantity_sold"],
            "total_sales": int(sold_info["total_sales"]),
            "is_promoting": product.product_id in promoting_product_ids,
            "bound_campaigns": bound_campaign_map.get(product.product_id, []),
            "is_bundle": product.is_bundle,
            # 跟平台談好的收貨成本價（唯讀，由平台設定）；null 代表平台還沒設定
            "cost_price": float(product.cost_price) if product.cost_price is not None else None,
            "vendor_sku": product.vendor_sku,
            "category": product.category,
            "status": product.status,
            "image_urls": product_image_urls(product),
            # 商品選項（例如顏色），每個選項各自的庫存；沒有選項是 null／[]
            "option_label": product.option_label,
            "option_label2": product.option_label2,
            "options": serialize_options(product, include_sku=True),
            "quantity_prices": product.quantity_prices or [],
        })

    return Response({
        "success": True,
        "err": "",
        "products": product_list
    }, status=status.HTTP_200_OK)


@api_view(["GET"])
@permission_classes([AllowAny])
def vendor_product_getlist(request):
    return _vendor_product_getlist_impl(request)



# ──────────────────────────────────────────────
# 商品 ↔ 活動 綁定限制：同一商品同一時間只能綁一個活動
# ──────────────────────────────────────────────
#
# 「佔用期間」= 活動 start_date ~ end_date。
# 不加 promo_days：constants.sync_expired_promoting_missions() 在 end_date 一過
# 就會把該活動的優惠碼改成 expired、任務轉 completed、活動轉 closed，
# 實際上 end_date 之後折扣碼已經不能用，商品也就不再被這個活動推廣。
#
# 不佔用商品的狀態：
# - draft：兩個草稿可以選同一商品，先發佈的佔住，後發佈的在發佈時被擋。
# - closed：只會由 sync 在 end_date 過後寫入（沒有手動結案流程），代表已結束。

CAMPAIGN_NON_OCCUPYING_STATUSES = ("draft", "closed")


def _campaign_occupied_until(campaign):
    return campaign.end_date


def find_product_campaign_conflict(
    product_id,
    start_datetime,
    end_datetime,
    exclude_campaign_id=None,
):
    """
    回傳與 [start_datetime, end_datetime] 期間重疊、
    且已綁定同一商品的其他已發佈活動；沒有衝突回傳 None。
    """
    new_until = end_datetime

    campaign_products = (
        CampaignProduct.objects
        .filter(product_id=product_id)
        .exclude(campaign__status__in=CAMPAIGN_NON_OCCUPYING_STATUSES)
        .select_related("campaign")
    )

    if exclude_campaign_id is not None:
        campaign_products = campaign_products.exclude(
            campaign_id=exclude_campaign_id
        )

    for campaign_product in campaign_products:
        other = campaign_product.campaign
        if (
            other.start_date <= new_until
            and start_datetime <= _campaign_occupied_until(other)
        ):
            return other

    return None


def find_running_fixed_discount_campaign(product_id):
    """商品目前參加中、折扣是固定金額的已發佈活動；沒有回傳 None。"""
    campaign_product = (
        CampaignProduct.objects
        .filter(product_id=product_id, discount_type="fixed", campaign__end_date__gte=timezone.now())
        .exclude(campaign__status__in=CAMPAIGN_NON_OCCUPYING_STATUSES)
        .select_related("campaign")
        .first()
    )
    return campaign_product.campaign if campaign_product else None


def product_campaign_conflict_message(campaign):
    occupied_until = timezone.localtime(
        _campaign_occupied_until(campaign)
    ).date().isoformat()
    start = timezone.localtime(campaign.start_date).date().isoformat()

    return (
        f"此商品已綁定活動「{campaign.name}」"
        f"（{start} ~ {occupied_until}），"
        f"同一商品同一時間只能參加一個活動，請調整活動日期或改選其他商品"
    )


def _bound_campaigns_by_product(vendor_id):
    """
    {product_id: [目前或之後會佔用該商品的已發佈活動（依開始日排序）]}
    給建立活動精靈判斷「選的日期是否跟既有活動重疊」用，一般商品與組合商品共用。
    """
    now = timezone.now()
    bound_campaign_map = {}

    for campaign_product in (
        CampaignProduct.objects
        .filter(product__vendor_id=vendor_id)
        .exclude(campaign__status__in=CAMPAIGN_NON_OCCUPYING_STATUSES)
        .select_related("campaign")
    ):
        campaign = campaign_product.campaign
        occupied_until = _campaign_occupied_until(campaign)

        if occupied_until < now:
            continue

        bound_campaign_map.setdefault(campaign_product.product_id, []).append({
            "campaign_id": str(campaign.campaign_id),
            "name": campaign.name,
            "start_date": timezone.localtime(campaign.start_date).date().isoformat(),
            "occupied_until": timezone.localtime(occupied_until).date().isoformat(),
        })

    for bound_list in bound_campaign_map.values():
        bound_list.sort(key=lambda item: item["start_date"])

    return bound_campaign_map


# ──────────────────────────────────────────────
# Vendor 組合商品（例：A 商品 x2 + B 商品 x1）
# ──────────────────────────────────────────────
#
# 組合本身是一筆 Product（is_bundle=True），所以購物車、訂單、活動綁定、優惠碼、
# 月結、「一個商品一次只能綁一個活動」都直接沿用一般商品的流程。
# 組成內容記在 ProductBundleItem；庫存規則見 constants.py「庫存（含組合商品）」。


def _activate_product_if_needed(product):
    """
    商品被綁進活動、或被選為組合商品的組成品時，自動把它改成上架（active）。
    廠商／平台之後仍可以手動把它下架，這裡只是省去「先手動上架才能綁活動」這一步。
    """
    if product.status != "active":
        product.status = "active"
        product.save(update_fields=["status"])


def _apply_product_description(product, data):
    """
    活動精靈裡的商品簡介寫回活動綁定的商品（商城商品頁同一份）：
    product_description 是文字（選既有商品／組合時才帶；新商品的文字在 product.description），
    product_description_files 是附件（新舊商品都帶在最外層）。沒帶的欄位不更動。
    """
    update_fields = []

    description = data.get("product_description")
    if description is not None:
        description = description.strip()
        if description != (product.description or ""):
            product.description = description
            update_fields.append("description")

    files = data.get("product_description_files")
    if files is not None and files != (product.description_files or []):
        product.description_files = files
        update_fields.append("description_files")

    if update_fields:
        product.save(update_fields=update_fields)


def _bundle_contents_map(product_ids):
    """{bundle_id: [(組成商品 Product, 每組數量)]}，給訂單明細展開組合內容用"""
    contents = {}
    for bundle_item in (
        ProductBundleItem.objects
        .filter(bundle_id__in=list(set(product_ids)))
        .select_related("component")
        .order_by("bundle_item_id")
    ):
        contents.setdefault(bundle_item.bundle_id, []).append(
            (bundle_item.component, bundle_item.quantity)
        )
    return contents


def _order_item_bundle_contents(order_item, bundle_map):
    """
    訂單品項若是組合，回傳出貨時要裝的內容（數量已乘上購買組數）：
    買 2 組「防曬乳 x2 + 卸妝油 x1」→ 防曬乳 x4、卸妝油 x2
    """
    if not order_item.product.is_bundle:
        return []
    return [
        {
            "product_id": component.product_id,
            "vendor_sku": component.vendor_sku,
            "product_name": component.product_name,
            "quantity_per_bundle": per_bundle,
            "quantity": per_bundle * order_item.quantity,
        }
        for component, per_bundle in bundle_map.get(order_item.product_id, [])
    ]


def _validate_bundle_components(vendor_id, items):
    """
    確認組成商品都是這個廠商的一般商品（不能放別人的商品，也不能組合裡再放組合）。
    回傳 (錯誤訊息 or None, {product_id: Product})
    """
    product_ids = [item["product_id"] for item in items]

    components = {
        product.product_id: product
        for product in Product.objects.filter(
            product_id__in=product_ids,
            vendor_id=vendor_id,
            is_bundle=False
        )
    }

    if len(components) != len(product_ids):
        return "組合只能選擇自己商品庫中的一般商品（不能放入其他組合）", components

    # 有選項的商品各選項分開記庫存，組合不知道要扣哪個選項
    with_options = [p.product_name for p in components.values() if p.option_label]
    if with_options:
        return f"有選項的商品不能放進組合：{'、'.join(with_options)}", components

    return None, components


def _bundle_return_policy(components):
    """組成商品只要有一個不適用七天鑑賞期，整組就不適用，原因沿用該商品的原因。"""
    for product in components:
        if not product.is_returnable:
            return False, product.non_returnable_reason
    return True, None


def _bundle_ad_category(components):
    """組成商品廣告類別都一樣就沿用，不一樣就歸類為 other。"""
    categories = {product.ad_category for product in components}
    return categories.pop() if len(categories) == 1 else "other"


def _serialize_bundle(bundle, bundle_items, bound_campaign_map, sold_info, has_orders):
    items = [
        {
            "product_id": bundle_item.component.product_id,
            "product_name": bundle_item.component.product_name,
            "price": bundle_item.component.price,
            "stock": bundle_item.component.stock,
            "status": bundle_item.component.status,
            "image_url": bundle_item.component.image_url,
            "quantity": bundle_item.quantity,
        }
        for bundle_item in bundle_items
    ]

    return {
        "bundle_id": bundle.product_id,
        "product_id": bundle.product_id,
        "product_name": bundle.product_name,
        "description": bundle.description,
        "description_files": bundle.description_files or [],
        "price": bundle.price,
        "discounted_price": bundle.discounted_price,
        "image_url": bundle.image_url,
        "category": bundle.category,
        "status": bundle.status,
        "is_bundle": True,
        # 可售組數（由組成商品庫存換算）
        "stock": bundle.stock,
        "items": items,
        "items_total_price": sum(item["price"] * item["quantity"] for item in items),
        # 已有訂單的組合不能再改組成內容，否則舊訂單取消時會加回錯的庫存
        "items_locked": has_orders,
        "quantity_sold": sold_info["quantity_sold"],
        "total_sales": int(sold_info["total_sales"]),
        "bound_campaigns": bound_campaign_map.get(bundle.product_id, []),
    }


def _vendor_bundle_getlist_impl(request):
    """
    組合商品清單
    URL: /vendor/bundle/getlist?vendor_id=&status=
    """
    vendor_id = request.GET.get("vendor_id")
    bundle_status = request.GET.get("status")

    if not vendor_id:
        return Response({
            "success": False,
            "err": "vendor_id is required"
        }, status=status.HTTP_400_BAD_REQUEST)

    bundles = Product.objects.filter(vendor_id=vendor_id, is_bundle=True).order_by("-product_id")

    if bundle_status:
        bundles = bundles.filter(status=bundle_status)

    bundles = list(bundles)
    bundle_ids = [bundle.product_id for bundle in bundles]

    items_by_bundle = {}
    for bundle_item in (
        ProductBundleItem.objects
        .filter(bundle_id__in=bundle_ids)
        .select_related("component")
        .order_by("bundle_item_id")
    ):
        items_by_bundle.setdefault(bundle_item.bundle_id, []).append(bundle_item)

    ordered_bundle_ids = set(
        OrderItem.objects
        .filter(product_id__in=bundle_ids)
        .values_list("product_id", flat=True)
    )

    sold_map = {
        row["product_id"]: {
            "quantity_sold": row["quantity_sold"] or 0,
            "total_sales": row["total_sales"] or 0,
        }
        for row in (
            OrderItem.objects
            .filter(
                product_id__in=bundle_ids,
                order__payment_status__in=["paid", "completed"]
            )
            .values("product_id")
            .annotate(quantity_sold=Sum("quantity"), total_sales=Sum("subtotal"))
        )
    }

    bound_campaign_map = _bound_campaigns_by_product(vendor_id)

    return Response({
        "success": True,
        "err": "",
        "bundles": [
            _serialize_bundle(
                bundle,
                items_by_bundle.get(bundle.product_id, []),
                bound_campaign_map,
                sold_map.get(bundle.product_id, {"quantity_sold": 0, "total_sales": 0}),
                bundle.product_id in ordered_bundle_ids,
            )
            for bundle in bundles
        ]
    }, status=status.HTTP_200_OK)


@api_view(["GET"])
@permission_classes([AllowAny])
def vendor_bundle_getlist(request):
    return _vendor_bundle_getlist_impl(request)


def _vendor_bundle_create_impl(request):
    """
    建立組合商品
    URL: /vendor/bundle/create
    body: { vendor_id, product_name, description, price, category, image_url,
            items: [{ product_id, quantity }, ...] }
    """
    serializer = VendorBundleSaveSerializer(data=request.data)

    if not serializer.is_valid():
        return Response({
            "success": False,
            "err": serializer_error_message(serializer.errors)
        }, status=status.HTTP_400_BAD_REQUEST)

    data = serializer.validated_data
    vendor_id = data["vendor_id"]

    if not Vendor.objects.filter(vendor_id=vendor_id).exists():
        return Response({
            "success": False,
            "err": "Vendor not found"
        }, status=status.HTTP_404_NOT_FOUND)

    err, components = _validate_bundle_components(vendor_id, data["items"])
    if err:
        return Response({"success": False, "err": err}, status=status.HTTP_400_BAD_REQUEST)

    is_returnable, non_returnable_reason = _bundle_return_policy(components.values())

    try:
        with transaction.atomic():
            bundle = Product.objects.create(
                vendor_id=vendor_id,
                product_name=data["product_name"],
                description=data.get("description") or "",
                price=data["price"],
                discounted_price=None,
                stock=0,
                category=data.get("category") or None,
                image_url=data.get("image_url") or None,
                status="active",
                is_bundle=True,
                ad_category=_bundle_ad_category(components.values()),
                is_returnable=is_returnable,
                non_returnable_reason=non_returnable_reason,
            )

            ProductBundleItem.objects.bulk_create([
                ProductBundleItem(
                    bundle=bundle,
                    component=components[item["product_id"]],
                    quantity=item["quantity"],
                )
                for item in data["items"]
            ])

            # 組成品沒上架的話，組合商品算出來的可售組數永遠是 0，所以組成品一併自動上架
            for component in components.values():
                _activate_product_if_needed(component)

            resync_bundle_stock(bundle_ids=[bundle.product_id])

    except Exception:
        return Response({
            "success": False,
            "err": internal_error_message("組合商品建立失敗")
        }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    return Response({
        "success": True,
        "err": "",
        "bundle_id": bundle.product_id,
    }, status=status.HTTP_201_CREATED)


@api_view(["POST"])
@permission_classes([AllowAny])
def vendor_bundle_create(request):
    return _vendor_bundle_create_impl(request)


@api_view(["POST"])
@permission_classes([AllowAny])
def vendor_bundle_update(request):
    """
    修改組合商品（名稱、價格、說明、圖片、組成內容）
    URL: /vendor/bundle/update
    已有訂單的組合只能改名稱/價格/說明/圖片，組成內容不能改。
    """
    serializer = VendorBundleSaveSerializer(data=request.data)

    if not serializer.is_valid():
        return Response({
            "success": False,
            "err": serializer_error_message(serializer.errors)
        }, status=status.HTTP_400_BAD_REQUEST)

    data = serializer.validated_data
    vendor_id = data["vendor_id"]
    bundle_id = data.get("bundle_id")

    if not bundle_id:
        return Response({
            "success": False,
            "err": "bundle_id is required"
        }, status=status.HTTP_400_BAD_REQUEST)

    try:
        bundle = Product.objects.get(product_id=bundle_id, vendor_id=vendor_id, is_bundle=True)
    except Product.DoesNotExist:
        return Response({
            "success": False,
            "err": "找不到這個組合商品"
        }, status=status.HTTP_404_NOT_FOUND)

    err, components = _validate_bundle_components(vendor_id, data["items"])
    if err:
        return Response({"success": False, "err": err}, status=status.HTTP_400_BAD_REQUEST)

    current_items = {
        bundle_item.component_id: bundle_item.quantity
        for bundle_item in ProductBundleItem.objects.filter(bundle=bundle)
    }
    new_items = {item["product_id"]: item["quantity"] for item in data["items"]}
    items_changed = current_items != new_items

    if items_changed and OrderItem.objects.filter(product=bundle).exists():
        return Response({
            "success": False,
            "err": "此組合已有訂單，組成內容不能再修改（名稱、價格、說明、圖片可以改）；要換內容請另建新組合"
        }, status=status.HTTP_400_BAD_REQUEST)

    is_returnable, non_returnable_reason = _bundle_return_policy(components.values())

    try:
        with transaction.atomic():
            bundle.product_name = data["product_name"]
            bundle.description = data.get("description") or ""
            bundle.price = data["price"]
            bundle.category = data.get("category") or None
            bundle.image_url = data.get("image_url") or None
            bundle.ad_category = _bundle_ad_category(components.values())
            bundle.is_returnable = is_returnable
            bundle.non_returnable_reason = non_returnable_reason
            bundle.save()

            if items_changed:
                ProductBundleItem.objects.filter(bundle=bundle).delete()
                ProductBundleItem.objects.bulk_create([
                    ProductBundleItem(
                        bundle=bundle,
                        component=components[item["product_id"]],
                        quantity=item["quantity"],
                    )
                    for item in data["items"]
                ])

            # 組成品沒上架的話，組合商品算出來的可售組數永遠是 0，所以組成品一併自動上架
            for component in components.values():
                _activate_product_if_needed(component)

            resync_bundle_stock(bundle_ids=[bundle.product_id])

    except Exception:
        return Response({
            "success": False,
            "err": internal_error_message("組合商品更新失敗")
        }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    return Response({
        "success": True,
        "err": "",
        "bundle_id": bundle.product_id,
    }, status=status.HTTP_200_OK)


@api_view(["POST"])
@permission_classes([AllowAny])
def vendor_bundle_delete(request):
    """
    刪除組合商品（規則同一般商品：沒綁活動、沒訂單才能刪；否則請下架）
    URL: /vendor/bundle/delete
    上架 / 下架沿用 /vendor/product/updateStatus。
    """
    vendor_id = request.data.get("vendor_id")
    bundle_id = request.data.get("bundle_id")

    if not vendor_id or not bundle_id:
        return Response({
            "success": False,
            "err": "vendor_id 與 bundle_id 為必填"
        }, status=status.HTTP_400_BAD_REQUEST)

    try:
        bundle = Product.objects.get(product_id=bundle_id, vendor_id=vendor_id, is_bundle=True)
    except Product.DoesNotExist:
        return Response({
            "success": False,
            "err": "找不到這個組合商品"
        }, status=status.HTTP_404_NOT_FOUND)

    if CampaignProduct.objects.filter(product=bundle).exists():
        return Response({
            "success": False,
            "err": "此組合已綁定活動，無法刪除；請改為下架"
        }, status=status.HTTP_400_BAD_REQUEST)

    if OrderItem.objects.filter(product=bundle).exists():
        return Response({
            "success": False,
            "err": "此組合已有訂單紀錄，無法刪除；請改為下架"
        }, status=status.HTTP_400_BAD_REQUEST)

    # ProductBundleItem.bundle 是 CASCADE，組成明細會一起刪掉
    bundle.delete()

    return Response({
        "success": True,
        "err": "",
        "bundle_id": int(bundle_id),
    }, status=status.HTTP_200_OK)


# ──────────────────────────────────────────────
# 廠商端不顯示 KOC 分潤
#
# KOC 分潤全部由平台負擔，屬於平台的成本與收益資訊，不讓廠商知道。
# 商品／活動／接案申請的 _impl 跟平台端（platform.py 的 admin_* wrapper）共用，
# 平台端需要分潤資料，所以不改 _impl，而是在「廠商端」的 API 出口把分潤欄位拿掉。
# ──────────────────────────────────────────────
VENDOR_HIDDEN_FINANCE_KEYS = {
    "commission",
    "commission_label",
    "commission_locked",
    "koc_commission_rate",
    "platform_commission",
    "total_commission",
}


def _strip_finance_keys(value):
    if isinstance(value, dict):
        return {
            key: _strip_finance_keys(item)
            for key, item in value.items()
            if key not in VENDOR_HIDDEN_FINANCE_KEYS
        }
    if isinstance(value, list):
        return [_strip_finance_keys(item) for item in value]
    return value


def hide_platform_finance(view):
    """放在廠商端 API 的 @api_view 底下：回傳前拿掉 KOC 分潤相關欄位。"""
    @functools.wraps(view)
    def wrapped(request, *args, **kwargs):
        response = view(request, *args, **kwargs)
        if isinstance(getattr(response, "data", None), (dict, list)):
            response.data = _strip_finance_keys(response.data)
        return response
    return wrapped


# ──────────────────────────────────────────────
# Vendor 任務 / Campaign 管理
# ──────────────────────────────────────────────


def _commission_base_rate(commission_tiers):
    """第一層的分潤率，寫進 CampaignProduct.koc_commission_rate 給舊畫面顯示用。"""
    return Decimal(str(commission_tiers[0][1]))


# ──────────────────────────────────────────────
# 活動草稿
# ──────────────────────────────────────────────
#
# 草稿是「還沒填完」的活動，所以不能套用發佈時的完整驗證：
# 預算、折扣、截止日、商品都允許先空著，發佈時才全部檢查。
# 草稿也不佔用商品（見 CAMPAIGN_NON_OCCUPYING_STATUSES），所以不做檔期衝突檢查。
#
# 資料表欄位不能是空值的部分，存草稿時補預設值：
# - start_date 沒填 → 今天；end_date 沒填 → 同 start_date
# - discount_value 沒填 → 0（前端讀回草稿時把 0 當成沒填）
# - 分潤一律用平台設定（platform_commission_setting），廠商不能自訂
# - 沒選商品，或新商品資料沒填完整 → 先不綁商品（不會建立半套商品出現在商城）


class VendorCampaignDraftSerializer(serializers.Serializer):
    vendor_id = serializers.CharField()
    campaign_id = serializers.UUIDField(required=False, allow_null=True)
    name = serializers.CharField(max_length=255)
    description = serializers.CharField(required=False, allow_blank=True, allow_null=True)
    promo_copy = serializers.CharField(required=False, allow_blank=True, allow_null=True, max_length=5000)
    promo_copy_from_description = serializers.BooleanField(required=False, default=False)
    promo_copy_files = DescriptionFilesField()
    product_description = serializers.CharField(required=False, allow_blank=True, allow_null=True, max_length=5000)
    product_description_files = DescriptionFilesField()
    reward_type = serializers.CharField(required=False, allow_blank=True, allow_null=True)
    discount_type = serializers.ChoiceField(choices=["percentage", "fixed"], required=False, allow_null=True)
    discount_value = serializers.DecimalField(max_digits=10, decimal_places=2, min_value=0, required=False, allow_null=True)
    promo_days = serializers.IntegerField(min_value=1, max_value=30, required=False, allow_null=True)
    code_prefix = CodePrefixField()
    start_date = serializers.DateField(required=False, allow_null=True)
    end_date = serializers.DateField(required=False, allow_null=True)
    product_id = serializers.IntegerField(required=False, allow_null=True)
    product = serializers.DictField(required=False, allow_null=True)
    commission_mode = serializers.CharField(required=False, allow_blank=True, allow_null=True)
    commission_tiers = serializers.JSONField(required=False, allow_null=True)
    koc_commission_rate = serializers.JSONField(required=False, allow_null=True)

    def validate(self, data):
        start_date, end_date = data.get("start_date"), data.get("end_date")
        if start_date and end_date and end_date < start_date:
            raise serializers.ValidationError({"end_date": "申請截止日期不能早於任務開始日期"})
        if data.get("discount_type") == "percentage" and (data.get("discount_value") or 0) > 100:
            raise serializers.ValidationError({"discount_value": "百分比折扣不能超過 100%"})
        return data


VARIED_PRICE_FIXED_DISCOUNT_ERROR = "此商品的選項售價不同，活動折扣只能用百分比"


def _draft_new_product(product_data):
    """新商品資料要「名稱、售價、庫存」都有填才建立，否則回傳 None（草稿先不綁商品）。"""
    if not product_data:
        return None

    name = str(product_data.get("product_name") or "").strip()
    try:
        price = int(product_data.get("price"))
        stock = int(product_data.get("stock"))
    except (TypeError, ValueError):
        return None

    if not name or price < 0 or stock < 0:
        return None

    discounted_price = product_data.get("discounted_price")
    try:
        discounted_price = int(discounted_price) if discounted_price not in (None, "") else None
    except (TypeError, ValueError):
        discounted_price = None

    return {
        "product_name": name,
        "description": product_data.get("description") or "",
        "price": price,
        "discounted_price": discounted_price,
        "stock": stock,
        "category": product_data.get("category") or "",
        "image_url": product_data.get("image_url") or "",
    }


def _is_valid_uuid(value):
    try:
        uuid.UUID(str(value))
        return True
    except (TypeError, ValueError):
        return False


def _keep_discount_payload(request_data, campaign_product=None):
    """
    優惠碼折扣由平台出，只有平台能設定（平台端的 admin_campaign_create / update 帶 platform=True）。
    廠商的請求一律不吃折扣欄位，換成活動目前的折扣；新活動先存 0，等平台設定。
    """
    payload = request_data.copy()
    payload["discount_type"] = campaign_product.discount_type if campaign_product else "percentage"
    payload["discount_value"] = campaign_product.discount_value if campaign_product else 0
    return payload


def _save_campaign_draft(request, campaign=None, platform=False):
    serializer = VendorCampaignDraftSerializer(data=request.data)

    if not serializer.is_valid():
        return Response({
            "success": False,
            "err": serializer_error_message(serializer.errors)
        }, status=status.HTTP_400_BAD_REQUEST)

    data = serializer.validated_data
    vendor_id = data["vendor_id"]

    vendor = Vendor.objects.filter(vendor_id=vendor_id).first()
    if not vendor:
        return Response({
            "success": False,
            "err": "Vendor not found"
        }, status=status.HTTP_404_NOT_FOUND)

    # KOC 分潤由平台統一決定（跟正式建立活動一樣），草稿也不吃請求裡的分潤設定
    commission_mode, commission_tiers = platform_commission_setting()

    start_date = data.get("start_date") or timezone.localdate()
    end_date = data.get("end_date") or start_date
    start_datetime = timezone.make_aware(datetime.combine(start_date, time.min))
    end_datetime = timezone.make_aware(datetime.combine(end_date, time.max))

    existing_product = None
    new_product_data = None
    product_id = data.get("product_id")

    if product_id:
        existing_product = Product.objects.filter(product_id=product_id, vendor_id=vendor_id).first()
        if existing_product is None:
            return Response({
                "success": False,
                "err": "找不到這個商品，請重新選擇"
            }, status=status.HTTP_404_NOT_FOUND)
    else:
        new_product_data = _draft_new_product(data.get("product"))

    # 有送商品資料，但沒填完整，所以這次沒綁商品；前端據此提示廠商
    product_skipped = bool(data.get("product")) and new_product_data is None and existing_product is None

    discount_type = data.get("discount_type") or "percentage"
    discount_value = data.get("discount_value") or Decimal("0")

    if not platform:
        kept = CampaignProduct.objects.filter(campaign=campaign).first() if campaign else None
        discount_type = kept.discount_type if kept else "percentage"
        discount_value = kept.discount_value if kept else Decimal("0")

    try:
        with transaction.atomic():
            if existing_product is not None:
                product = existing_product
                _apply_product_description(product, data)
            elif new_product_data is not None:
                product = Product.objects.create(
                    vendor_id=vendor.vendor_id,
                    status="active",
                    **new_product_data
                )
                _apply_product_description(product, data)
            else:
                product = None

            if campaign is None:
                campaign = Campaigns(vendor=vendor)

            campaign.name = data["name"].strip()
            campaign.description = data.get("description") or ""
            campaign.promo_copy = (data.get("promo_copy") or "").strip()
            campaign.promo_copy_from_description = bool(data.get("promo_copy_from_description"))
            if data.get("promo_copy_files") is not None:
                campaign.promo_copy_files = data["promo_copy_files"]
            campaign.reward_type = data.get("reward_type") or "commission"
            campaign.promo_days = data.get("promo_days") or 7
            campaign.code_prefix = data.get("code_prefix") or ""
            campaign.start_date = start_datetime
            campaign.end_date = end_datetime
            campaign.status = "draft"
            campaign.commission_mode = commission_mode
            campaign.commission_tiers = commission_tiers
            campaign.save()

            campaign_product = CampaignProduct.objects.filter(campaign=campaign).first()

            if product is None:
                # 表單上目前沒有（完整的）商品，草稿跟著解除綁定
                CampaignProduct.objects.filter(campaign=campaign).delete()
            elif campaign_product:
                campaign_product.product = product
                campaign_product.discount_type = discount_type
                campaign_product.discount_value = discount_value
                campaign_product.koc_commission_rate = _commission_base_rate(commission_tiers)
                campaign_product.save(update_fields=[
                    "product", "discount_type", "discount_value", "koc_commission_rate",
                ])
            else:
                CampaignProduct.objects.create(
                    campaign=campaign,
                    product=product,
                    discount_type=discount_type,
                    discount_value=discount_value,
                    koc_commission_rate=_commission_base_rate(commission_tiers),
                )

    except Exception:
        return Response({
            "success": False,
            "err": internal_error_message("草稿儲存失敗")
        }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    return Response({
        "success": True,
        "err": "",
        "campaign_id": str(campaign.campaign_id),
        "product_id": product.product_id if product else None,
        "product_created": new_product_data is not None,
        "product_skipped": product_skipped,
        "status": campaign.status,
    }, status=status.HTTP_200_OK)


def _vendor_campaign_create_impl(request, platform=False):
    """
    建立任務。

    商品來源二選一：
    1. 傳 product_id：綁定廠商既有商品
    2. 傳 product：建立新商品並綁定

    status=draft 走 _save_campaign_draft（欄位可以先空著）。
    """
    if request.data.get("status") == "draft":
        return _save_campaign_draft(request, platform=platform)

    serializer = VendorCampaignCreateSerializer(
        data=request.data if platform else _keep_discount_payload(request.data)
    )

    if not serializer.is_valid():
        return Response({
            "success": False,
            "err": serializer_error_message(serializer.errors)
        }, status=status.HTTP_400_BAD_REQUEST)

    data = serializer.validated_data

    # 廠商送出後要等平台設定折扣才上線
    if not platform and data["status"] == "active":
        data["status"] = CAMPAIGN_PENDING_DISCOUNT

    vendor_id = data["vendor_id"]
    product_id = data.get("product_id")
    product_data = data.get("product")

    try:
        vendor = Vendor.objects.get(
            vendor_id=vendor_id
        )
    except Vendor.DoesNotExist:
        return Response({
            "success": False,
            "err": "Vendor not found"
        }, status=status.HTTP_404_NOT_FOUND)

    # KOC 分潤由平台統一決定（累進制），廠商不能自訂；請求裡帶的分潤設定一律忽略
    commission_mode, commission_tiers = platform_commission_setting()

    start_datetime = timezone.make_aware(
        datetime.combine(
            data["start_date"],
            time.min
        )
    )

    end_datetime = timezone.make_aware(
        datetime.combine(
            data["end_date"],
            time.max
        )
    )

    # 先準備商品價格，還不寫入資料庫
    existing_product = None

    if product_id is not None:
        try:
            existing_product = Product.objects.get(
                product_id=product_id,
                vendor_id=vendor_id
            )
        except Product.DoesNotExist:
            return Response({
                "success": False,
                "err": "Product not found or does not belong to this vendor"
            }, status=status.HTTP_404_NOT_FOUND)

        product_price = existing_product.price

    else:
        if not product_data:
            return Response({
                "success": False,
                "err": "請選擇既有商品或提供新商品資料"
            }, status=status.HTTP_400_BAD_REQUEST)

        # 新商品還沒建立，可以直接從 request 資料取得價格
        product_price = product_data["price"]


    # 所有折扣驗證都在寫入資料庫前完成
    if platform and data["discount_value"] <= 0:
        return Response({
            "success": False,
            "err": {
                "discount_value": "折扣數必須大於 0"
            }
        }, status=status.HTTP_400_BAD_REQUEST)

    if (
        platform
        and data["discount_type"] == "fixed"
        and data["discount_value"] > product_price
    ):
        return Response({
            "success": False,
            "err": {
                "discount_value": "直接折價金額不能高於商品原價"
            }
        }, status=status.HTTP_400_BAD_REQUEST)

    if (
        platform
        and data["discount_type"] == "fixed"
        and existing_product is not None
        and has_varied_option_prices(existing_product)
    ):
        return Response({
            "success": False,
            "err": VARIED_PRICE_FIXED_DISCOUNT_ERROR
        }, status=status.HTTP_400_BAD_REQUEST)

    try:
        with transaction.atomic():

            # 既有商品：鎖住商品列再檢查，避免兩個請求同時把同一商品綁進不同活動
            if existing_product is not None:
                product = Product.objects.select_for_update().get(
                    product_id=existing_product.product_id
                )

                conflict = find_product_campaign_conflict(
                    product_id=product.product_id,
                    start_datetime=start_datetime,
                    end_datetime=end_datetime,
                )

                if conflict is not None:
                    return Response({
                        "success": False,
                        "err": product_campaign_conflict_message(conflict)
                    }, status=status.HTTP_400_BAD_REQUEST)

                _apply_product_description(product, data)
                _activate_product_if_needed(product)

            # 新商品現在才寫入資料庫
            else:
                product = Product.objects.create(
                    vendor_id=vendor.vendor_id,
                    product_name=product_data["product_name"],
                    description=product_data.get(
                        "description",
                        ""
                    ),
                    price=product_data["price"],
                    discounted_price=product_data.get(
                        "discounted_price"
                    ),
                    stock=product_data["stock"],
                    category=product_data.get(
                        "category",
                        ""
                    ),
                    image_url=product_data.get(
                        "image_url",
                        ""
                    ),
                    status="active"
                )
                _apply_product_description(product, data)

            campaign = Campaigns.objects.create(
                vendor=vendor,
                commission_mode=commission_mode,
                commission_tiers=commission_tiers,
                name=data["name"],
                description=data.get("description", ""),
                promo_copy=(data.get("promo_copy") or "").strip(),
                promo_copy_from_description=bool(data.get("promo_copy_from_description")),
                promo_copy_files=data.get("promo_copy_files") or [],
                reward_type=data.get(
                    "reward_type",
                    "commission"
                ),
                promo_days=data["promo_days"],
                code_prefix=data.get("code_prefix") or "",
                start_date=start_datetime,
                end_date=end_datetime,
                status=data["status"],
                recruit_limit=data.get("recruit_limit")
            )

            CampaignProduct.objects.create(
                campaign=campaign,
                product=product,
                discount_type=data["discount_type"],
                discount_value=data["discount_value"],
                # 分潤方式存在 Campaigns；這裡存第一層的分潤率給舊畫面顯示用
                koc_commission_rate=_commission_base_rate(commission_tiers)
            )

    except Exception:
        return Response({
            "success": False,
            "err": internal_error_message("任務建立失敗")
        }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    return Response({
        "success": True,
        "err": "",
        "campaign_id": str(campaign.campaign_id),
        "product_id": product.product_id,
        "product_created": product_id is None,
        "status": campaign.status
    }, status=status.HTTP_201_CREATED)


@api_view(["POST"])
@permission_classes([AllowAny])
@hide_platform_finance
def vendor_campaign_create(request):
    return _with_vendor_campaign_terms(request, _vendor_campaign_create_impl)


def _with_vendor_campaign_terms(request, impl):
    """
    廠商送出活動（不是存草稿）時，必須同意目前版本的《活動合作條款》，並記錄同意的版本與時間。
    已經同意過目前版本的活動，之後編輯不用再同意一次；條款上線前就已經上線的活動，編輯時也不擋
    （只有新送出、草稿或待平台設定折扣的活動送出時才要同意）。
    """
    from api.views.constants import VENDOR_CAMPAIGN_TERMS_VERSION

    campaign_id = request.data.get("campaign_id")
    existing = (
        Campaigns.objects.filter(campaign_id=campaign_id).only("status", "vendor_terms_version").first()
        if campaign_id and _is_valid_uuid(campaign_id) else None
    )
    submitting = request.data.get("status") != "draft" and (
        existing is None or existing.status in ("draft", CAMPAIGN_PENDING_DISCOUNT)
    )
    already_agreed = bool(existing) and existing.vendor_terms_version == VENDOR_CAMPAIGN_TERMS_VERSION
    if submitting and not already_agreed and request.data.get("campaign_terms_version") != VENDOR_CAMPAIGN_TERMS_VERSION:
        return Response({
            "success": False,
            "err": "請先閱讀並同意最新版的活動合作條款",
            "need_campaign_terms": True,
            "campaign_terms_version": VENDOR_CAMPAIGN_TERMS_VERSION,
        }, status=status.HTTP_409_CONFLICT)

    response = impl(request)
    if submitting and not already_agreed and response.status_code < 300 and response.data.get("campaign_id"):
        Campaigns.objects.filter(campaign_id=response.data["campaign_id"]).update(
            vendor_terms_version=VENDOR_CAMPAIGN_TERMS_VERSION, vendor_terms_agreed_at=timezone.now(),
        )
    return response


def _vendor_campaign_update_impl(request, platform=False):
    """
    修改任務。

    商品來源二選一：
    1. product_id：綁定既有商品
    2. product：建立新商品並重新綁定

    status=draft 走 _save_campaign_draft（欄位可以先空著）；已發佈的活動不能改回草稿。
    """
    if request.data.get("status") == "draft":
        draft = Campaigns.objects.filter(
            campaign_id=request.data.get("campaign_id"),
            vendor_id=request.data.get("vendor_id"),
        ).first() if _is_valid_uuid(request.data.get("campaign_id")) else None

        if draft is None:
            return Response({
                "success": False,
                "err": "Campaign not found"
            }, status=status.HTTP_404_NOT_FOUND)

        if draft.status != "draft":
            return Response({
                "success": False,
                "err": "已發佈的活動不能改回草稿"
            }, status=status.HTTP_400_BAD_REQUEST)

        return _save_campaign_draft(request, campaign=draft, platform=platform)

    payload = request.data
    if not platform:
        kept_campaign = Campaigns.objects.filter(
            campaign_id=request.data.get("campaign_id"),
            vendor_id=request.data.get("vendor_id"),
        ).first() if _is_valid_uuid(request.data.get("campaign_id")) else None
        payload = _keep_discount_payload(
            request.data,
            CampaignProduct.objects.filter(campaign=kept_campaign).first() if kept_campaign else None,
        )
    # 編輯待設定折扣的活動時表單會帶目前的狀態；平台存檔就是上線，廠商存檔下面會維持待設定
    if payload.get("status") == CAMPAIGN_PENDING_DISCOUNT:
        payload = payload.copy()
        payload["status"] = "active"

    serializer = VendorCampaignUpdateSerializer(
        data=payload
    )

    if not serializer.is_valid():
        return Response({
            "success": False,
            "err": serializer_error_message(serializer.errors)
        }, status=status.HTTP_400_BAD_REQUEST)

    data = serializer.validated_data

    campaign_id = data["campaign_id"]
    vendor_id = data["vendor_id"]

    product_id = data.get("product_id")
    product_data = data.get("product")

    try:
        campaign = Campaigns.objects.get(
            campaign_id=campaign_id,
            vendor_id=vendor_id
        )
    except Campaigns.DoesNotExist:
        return Response({
            "success": False,
            "err": "Campaign not found"
        }, status=status.HTTP_404_NOT_FOUND)

    campaign_product = CampaignProduct.objects.filter(
        campaign=campaign
    ).first()

    # 該活動只要有任何優惠碼已被使用過，折扣與綁定商品就鎖定；
    # 避免事後更動讓已發生的訂單/分潤跟畫面顯示對不起來。
    coupon_used = CouponNew.objects.filter(
        kocmission__application__campaign=campaign,
        usage_count__gt=0
    ).exists()

    if not platform:
        if campaign.status in ("draft", CAMPAIGN_PENDING_DISCOUNT):
            data["status"] = CAMPAIGN_PENDING_DISCOUNT
        elif product_data or (
            campaign_product
            and product_id is not None
            and str(campaign_product.product_id) != str(product_id)
        ):
            # 折扣是平台依這個商品設定的，上線後由廠商換商品會讓折扣對不上
            return Response({
                "success": False,
                "err": "活動已上線，如需更換商品請聯繫平台"
            }, status=status.HTTP_400_BAD_REQUEST)

    # KOC 分潤由平台統一決定，編輯活動時不會改動分潤設定。

    if coupon_used and campaign_product:
        locked_field_changed = (
            str(campaign_product.discount_type) != str(data["discount_type"])
            or Decimal(str(campaign_product.discount_value)) != Decimal(str(data["discount_value"]))
            or (
                product_id is not None
                and str(campaign_product.product_id) != str(product_id)
            )
        )

        if locked_field_changed:
            return Response({
                "success": False,
                "err": "此活動已有優惠碼被使用，折扣與綁定商品無法再修改"
            }, status=status.HTTP_400_BAD_REQUEST)

    start_datetime = timezone.make_aware(
        datetime.combine(
            data["start_date"],
            time.min
        )
    )

    end_datetime = timezone.make_aware(
        datetime.combine(
            data["end_date"],
            time.max
        )
    )

    existing_product = None

    if product_id is not None:
        try:
            existing_product = Product.objects.get(
                product_id=product_id,
                vendor_id=vendor_id
            )
        except Product.DoesNotExist:
            return Response({
                "success": False,
                "err": "Product not found or does not belong to this vendor"
            }, status=status.HTTP_404_NOT_FOUND)

        product_price = existing_product.price

    else:
        if not product_data:
            return Response({
                "success": False,
                "err": "New product data is required"
            }, status=status.HTTP_400_BAD_REQUEST)

        product_price = product_data["price"]


    if platform and data["discount_value"] <= 0:
        return Response({
            "success": False,
            "err": {
                "discount_value": "折扣數必須大於 0"
            }
        }, status=status.HTTP_400_BAD_REQUEST)

    if (
        platform
        and data["discount_type"] == "fixed"
        and data["discount_value"] > product_price
    ):
        return Response({
            "success": False,
            "err": {
                "discount_value": "直接折價金額不能高於商品原價"
            }
        }, status=status.HTTP_400_BAD_REQUEST)

    # 已發佈的舊活動折扣沒動就放行（單純改名稱、預算不該被擋），草稿發佈時一定要檢查
    keeps_published_fixed_discount = (
        campaign.status == "active"
        and campaign_product is not None
        and existing_product is not None
        and campaign_product.product_id == existing_product.product_id
        and campaign_product.discount_type == "fixed"
        and Decimal(str(campaign_product.discount_value)) == Decimal(str(data["discount_value"]))
    )

    if (
        platform
        and data["discount_type"] == "fixed"
        and existing_product is not None
        and not keeps_published_fixed_discount
        and has_varied_option_prices(existing_product)
    ):
        return Response({
            "success": False,
            "err": VARIED_PRICE_FIXED_DISCOUNT_ERROR
        }, status=status.HTTP_400_BAD_REQUEST)

    try:
        with transaction.atomic():

            if existing_product is not None:
                product = Product.objects.select_for_update().get(
                    product_id=existing_product.product_id
                )

                # 只有「換商品 / 草稿→發佈 / 改日期」才需要重新檢查，
                # 單純改名稱、預算之類不檢查，避免舊資料裡已重疊的活動連改名都改不了。
                product_changed = (
                    campaign_product is None
                    or campaign_product.product_id != product.product_id
                )
                publishing = (
                    campaign.status in CAMPAIGN_NON_OCCUPYING_STATUSES
                    and data["status"] not in CAMPAIGN_NON_OCCUPYING_STATUSES
                )
                period_changed = (
                    campaign.start_date != start_datetime
                    or campaign.end_date != end_datetime
                )

                if product_changed or publishing or period_changed:
                    conflict = find_product_campaign_conflict(
                        product_id=product.product_id,
                        start_datetime=start_datetime,
                        end_datetime=end_datetime,
                        exclude_campaign_id=campaign.campaign_id,
                    )

                    if conflict is not None:
                        return Response({
                            "success": False,
                            "err": product_campaign_conflict_message(conflict)
                        }, status=status.HTTP_400_BAD_REQUEST)

                _apply_product_description(product, data)
                _activate_product_if_needed(product)
            else:
                product = Product.objects.create(
                    vendor_id=vendor_id,
                    product_name=product_data["product_name"],
                    description=product_data.get(
                        "description",
                        ""
                    ),
                    price=product_data["price"],
                    discounted_price=product_data.get(
                        "discounted_price"
                    ),
                    stock=product_data["stock"],
                    category=product_data.get(
                        "category",
                        ""
                    ),
                    image_url=product_data.get(
                        "image_url",
                        ""
                    ),
                    status="active"
                )
                _apply_product_description(product, data)

            campaign.name = data["name"]
            campaign.description = data.get(
                "description",
                ""
            )
            campaign.promo_copy = (data.get("promo_copy") or "").strip()
            campaign.promo_copy_from_description = bool(data.get("promo_copy_from_description"))
            if data.get("promo_copy_files") is not None:
                campaign.promo_copy_files = data["promo_copy_files"]
            campaign.reward_type = data.get(
                "reward_type",
                "commission"
            )
            campaign.promo_days = data["promo_days"]
            # 舊前端沒帶這欄時保留原值；已發出去的優惠碼不受影響，只影響之後核准的 KOC
            if "code_prefix" in data:
                campaign.code_prefix = data["code_prefix"] or ""
            campaign.start_date = start_datetime
            campaign.end_date = end_datetime
            campaign.status = data["status"]
            campaign.save()

            # 第一層的分潤率（舊活動沿用平台級距的基本分潤率），給舊畫面顯示用
            base_commission_rate = Decimal(
                campaign_commission_summary(campaign)["base_rate"]
            )

            campaign_product = CampaignProduct.objects.filter(
                campaign=campaign
            ).first()

            if campaign_product:
                campaign_product.product = product
                campaign_product.discount_type = data[
                    "discount_type"
                ]
                campaign_product.discount_value = data[
                    "discount_value"
                ]
                campaign_product.koc_commission_rate = base_commission_rate

                campaign_product.save(
                    update_fields=[
                        "product",
                        "discount_type",
                        "discount_value",
                        "koc_commission_rate",
                    ]
                )
            else:
                CampaignProduct.objects.create(
                    campaign=campaign,
                    product=product,
                    discount_type=data["discount_type"],
                    discount_value=data["discount_value"],
                    koc_commission_rate=base_commission_rate
                )

    except Exception:
        return Response({
            "success": False,
            "err": internal_error_message("任務更新失敗")
        }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    return Response({
        "success": True,
        "err": "",
        "campaign_id": str(campaign.campaign_id),
        "product_id": product.product_id,
        "product_created": product_id is None,
        "status": campaign.status
    }, status=status.HTTP_200_OK)


@api_view(["POST"])
@permission_classes([AllowAny])
@hide_platform_finance
def vendor_campaign_update(request):
    return _with_vendor_campaign_terms(request, _vendor_campaign_update_impl)


# ==============================================================================
# 活動下架／重新上架：廠商或平台都可以把一個活動暫時下架（商品不佔檔期、消費者看不到），
# 下架當下所有還沒結案的 KOC 任務（不論是上傳作品階段還是推廣中）直接一併移到「已結案」，
# 不算 KOC 違規——這是廠商/平台的決定，不是 KOC 沒做好。重新上架時，只要活動本身還沒
# 真的過期（含 promo_days 寬限期），就把這些任務復原回下架前的階段；真的過期的話就不
# 恢復，維持已結案，呼叫端要把這個狀況用 skipped_mission_count 告訴使用者。
#
# 'delisted' 是全新的狀態值，跟系統自動寫入的 'closed'（到期失效）是分開的語意。
# ==============================================================================

def _delist_campaign_missions(campaign):
    """把活動底下所有還沒結案的任務記下目前階段、改成已結案。冪等（沒有符合條件的任務就是 no-op）。"""
    missions = KOCMissionNew.objects.filter(
        application__campaign=campaign
    ).exclude(stage='completed')

    count = 0
    ended = []
    for mission in missions:
        mission.stage_before_delist = mission.stage
        mission.stage = 'completed'
        mission.end_reason = 'campaign_delisted'
        mission.save(update_fields=['stage_before_delist', 'stage', 'end_reason'])
        count += 1
        ended.append(mission)

    # 提前結束後優惠碼立刻失效；結束前下的訂單仍照常給分潤（見 calculate_order_commission）
    CouponNew.objects.filter(
        kocmission__application__campaign=campaign, status='active',
    ).update(status='inactive', deactivated_at=timezone.now())

    for mission in ended:
        if mission.koc and mission.koc.user:
            create_notification(
                user=mission.koc.user,
                category='koc',
                title='活動已提前結束',
                body=(
                    f'案件「{campaign.name}」已提前結束，優惠碼與推廣連結即日起失效；'
                    '結束前成立的訂單仍會照常計算分潤。這個任務已移到已結案，不會記錄違規。'
                ),
                reference_type='koc_home',
                reference_id=str(mission.kocmission_id),
            )

    return count


def _relist_campaign_missions(campaign):
    """
    把這個活動因為下架而結案的任務復原回原本階段。

    活動如果已經真的過期（超過 end_date + promo_days 寬限期），就不恢復，維持已結案；
    回傳 (restored_count, skipped_count)。
    """
    deadline = campaign.end_date + timedelta(days=campaign.promo_days or 0)
    if timezone.now() > deadline:
        skipped = KOCMissionNew.objects.filter(
            application__campaign=campaign,
            end_reason='campaign_delisted',
            stage_before_delist__isnull=False,
        ).count()
        return 0, skipped

    missions = KOCMissionNew.objects.filter(
        application__campaign=campaign,
        end_reason='campaign_delisted',
        stage_before_delist__isnull=False,
    )

    restored = 0
    promoting_ids = []
    for mission in missions:
        if mission.stage_before_delist == 'promoting':
            promoting_ids.append(mission.kocmission_id)
        mission.stage = mission.stage_before_delist
        mission.stage_before_delist = None
        mission.end_reason = None
        mission.save(update_fields=['stage', 'stage_before_delist', 'end_reason'])
        restored += 1

    # 下架前在推廣中的任務，優惠碼跟著恢復（其他階段本來就還沒啟用優惠碼）
    CouponNew.objects.filter(kocmission_id__in=promoting_ids, status='inactive').update(status='active')

    return restored, 0


def end_campaign_early(campaign):
    """
    提前結束（下架）活動：任務移到已結案、優惠碼停用、通知 KOC。回傳移到已結案的任務數。
    平台直接下架、核准廠商的提前結束申請都走這裡；呼叫端要在 transaction 裡呼叫。
    """
    campaign.status = "delisted"
    campaign.save(update_fields=["status"])
    return _delist_campaign_missions(campaign)


def _get_campaign_for_delist(request, platform):
    campaign_id = request.data.get("campaign_id")
    if not campaign_id:
        return None, Response({
            "success": False,
            "err": "campaign_id is required"
        }, status=status.HTTP_400_BAD_REQUEST)

    qs = Campaigns.objects.all()
    if not platform:
        vendor_id = request.data.get("vendor_id")
        if not vendor_id:
            return None, Response({
                "success": False,
                "err": "vendor_id is required"
            }, status=status.HTTP_400_BAD_REQUEST)
        qs = qs.filter(vendor_id=vendor_id)

    campaign = qs.filter(campaign_id=campaign_id).first()
    if not campaign:
        return None, Response({
            "success": False,
            "err": "找不到這個活動"
        }, status=status.HTTP_404_NOT_FOUND)

    return campaign, None


def _delist_campaign_impl(request, platform=False):
    campaign, err = _get_campaign_for_delist(request, platform)
    if err:
        return err

    if campaign.status not in ("active", CAMPAIGN_PENDING_DISCOUNT):
        return Response({
            "success": False,
            "err": f"活動目前狀態是「{campaign.status}」，不能下架"
        }, status=status.HTTP_400_BAD_REQUEST)

    with transaction.atomic():
        moved_count = end_campaign_early(campaign)

    return Response({
        "success": True,
        "err": "",
        "campaign_id": str(campaign.campaign_id),
        "status": campaign.status,
        "moved_mission_count": moved_count,
    }, status=status.HTTP_200_OK)


def _relist_campaign_impl(request, platform=False):
    campaign, err = _get_campaign_for_delist(request, platform)
    if err:
        return err

    if campaign.status != "delisted":
        return Response({
            "success": False,
            "err": f"活動目前狀態是「{campaign.status}」，不是下架狀態，無法重新上架"
        }, status=status.HTTP_400_BAD_REQUEST)

    with transaction.atomic():
        campaign.status = "active"
        campaign.save(update_fields=["status"])
        restored_count, skipped_count = _relist_campaign_missions(campaign)

    return Response({
        "success": True,
        "err": "",
        "campaign_id": str(campaign.campaign_id),
        "status": campaign.status,
        "restored_mission_count": restored_count,
        "skipped_mission_count": skipped_count,
    }, status=status.HTTP_200_OK)


@api_view(["POST"])
@permission_classes([AllowAny])
def vendor_campaign_delist(request):
    """廠商不能自己下架：要提前結束請走 vendor/campaign/endRequest 送平台審核"""
    return Response({
        "success": False,
        "err": "廠商不能直接下架活動，請填寫理由申請提前結束，由平台審核",
    }, status=status.HTTP_403_FORBIDDEN)


@api_view(["POST"])
@permission_classes([AllowAny])
def vendor_campaign_relist(request):
    """重新上架只能由平台操作：廠商不能自己結束活動，也不能自己恢復"""
    return Response({
        "success": False,
        "err": "活動重新上架要由平台處理，請聯絡客服",
    }, status=status.HTTP_403_FORBIDDEN)


# ==============================================================================
# 商品下架／重新上架連動 KOC 任務：道理跟上面活動下架一樣，但觸發點是「商品」本身
# 被下架，不是整個活動被下架——活動狀態不動，只動商品底下那些活動的任務。
# 一個活動目前實務上都只綁一個商品（CampaignProduct 雖然設計成多對多，但現有資料
# 每個活動都剛好一個商品），所以商品一下架，等於底下活動也沒有商品可以推廣了。
# ==============================================================================

def _delist_missions_for_product(product):
    """商品下架：把推廣這個商品的活動底下還沒結案的任務記下階段、改成已結案。冪等。"""
    campaign_ids = CampaignProduct.objects.filter(product=product).values_list('campaign_id', flat=True)

    missions = KOCMissionNew.objects.filter(
        application__campaign_id__in=list(campaign_ids)
    ).exclude(stage='completed')

    count = 0
    for mission in missions:
        mission.stage_before_delist = mission.stage
        mission.stage = 'completed'
        mission.end_reason = 'product_delisted'
        mission.save(update_fields=['stage_before_delist', 'stage', 'end_reason'])
        count += 1

    return count


def _relist_missions_for_product(product):
    """
    商品重新上架：把因為這個商品下架而結案的任務復原回原本階段。

    活動如果已經真的過期（超過 end_date + promo_days 寬限期），就不恢復，維持已結案；
    回傳 (restored_count, skipped_count)。
    """
    campaign_ids = CampaignProduct.objects.filter(product=product).values_list('campaign_id', flat=True)

    missions = KOCMissionNew.objects.filter(
        application__campaign_id__in=list(campaign_ids),
        end_reason='product_delisted',
        stage_before_delist__isnull=False,
    ).select_related('application__campaign')

    restored = 0
    skipped = 0
    now = timezone.now()

    for mission in missions:
        campaign = mission.application.campaign
        deadline = campaign.end_date + timedelta(days=campaign.promo_days or 0)

        if now > deadline:
            skipped += 1
            continue

        mission.stage = mission.stage_before_delist
        mission.stage_before_delist = None
        mission.end_reason = None
        mission.save(update_fields=['stage', 'stage_before_delist', 'end_reason'])
        restored += 1

    return restored, skipped


def _vendor_campaign_delete_impl(request):
    """
    刪除任務草稿
    URL: /vendor/campaign/delete
    """
    campaign_id = request.data.get("campaign_id")
    vendor_id = request.data.get("vendor_id")

    if not campaign_id:
        return Response({
            "success": False,
            "err": "campaign_id is required"
        }, status=status.HTTP_400_BAD_REQUEST)

    if not vendor_id:
        return Response({
            "success": False,
            "err": "vendor_id is required"
        }, status=status.HTTP_400_BAD_REQUEST)

    try:
        campaign = Campaigns.objects.get(
            campaign_id=campaign_id,
            vendor_id=vendor_id
        )
    except Campaigns.DoesNotExist:
        return Response({
            "success": False,
            "err": "Campaign not found"
        }, status=status.HTTP_404_NOT_FOUND)

    if campaign.status not in ("draft", CAMPAIGN_PENDING_DISCOUNT):
        return Response({
            "success": False,
            "err": "Only draft campaigns can be deleted"
        }, status=status.HTTP_400_BAD_REQUEST)

    # 刪除 CampaignProduct 關聯，但不刪除原本商品庫中的商品
    CampaignProduct.objects.filter(
        campaign=campaign
    ).delete()

    campaign.delete()

    return Response({
        "success": True,
        "err": "",
        "campaign_id": str(campaign_id)
    }, status=status.HTTP_200_OK)


@api_view(["POST"])
@permission_classes([AllowAny])
def vendor_campaign_delete(request):
    return _vendor_campaign_delete_impl(request)

def _vendor_campaign_getlist_impl(request):
    # 讀取活動列表前先跑一次過期同步，不然 end_date 已過的活動會一直卡在
    # status='active'（後台卡片顯示「招募中」），因為全專案沒有排程會自動
    # 更新這個欄位，只能靠讀取的當下 lazy-write 補上。
    sync_expired_promoting_missions()

    vendor_id = request.GET.get("vendor_id")
    campaign_status = request.GET.get("status")

    if not vendor_id:
        return Response({
            "success": False,
            "err": "vendor_id is required"
        }, status=status.HTTP_400_BAD_REQUEST)

    campaigns = Campaigns.objects.filter(vendor_id=vendor_id)

    if campaign_status:
        campaigns = campaigns.filter(status=campaign_status)

    campaigns = list(campaigns)
    campaign_ids = [campaign.campaign_id for campaign in campaigns]
    end_requests = latest_end_requests(campaign_ids)

    # 下面三樣都一次撈出所有活動的份再分組，不要每個活動各查好幾次資料庫
    campaign_products_by_campaign = {}
    for campaign_product in (
        CampaignProduct.objects
        .filter(campaign_id__in=campaign_ids)
        .select_related("product")
        .order_by("pk")
    ):
        campaign_products_by_campaign.setdefault(
            campaign_product.campaign_id, []
        ).append(campaign_product)

    # 該活動只要有任何一張優惠碼被實際使用過（usage_count > 0），
    # 折扣與分潤條件就視為「鎖定」，避免事後更動讓已發生的訂單/分潤跟畫面對不起來。
    coupon_used_campaign_ids = set(
        CouponNew.objects
        .filter(
            kocmission__application__campaign_id__in=campaign_ids,
            usage_count__gt=0
        )
        .values_list("kocmission__application__campaign_id", flat=True)
    )

    # 已經有 KOC 接案的活動，分潤設定鎖定不能改
    commission_locked_campaign_ids = set(
        KOCMissionNew.objects
        .filter(application__campaign_id__in=campaign_ids)
        .values_list("application__campaign_id", flat=True)
    )

    approved_count_by_campaign = {
        row["campaign_id"]: row["total"]
        for row in (
            Application.objects
            .filter(campaign_id__in=campaign_ids, status="approved")
            .values("campaign_id")
            .annotate(total=Count("pk"))
        )
    }

    campaign_list = []

    for campaign in campaigns:
        campaign_products = campaign_products_by_campaign.get(
            campaign.campaign_id, []
        )
        coupon_used = campaign.campaign_id in coupon_used_campaign_ids
        commission = campaign_commission_summary(campaign)

        products = []

        for campaign_product in campaign_products:
            product = campaign_product.product
            products.append({
                "product_id": product.product_id,
                "product_name": product.product_name,
                "description": product.description,
                "description_files": product.description_files or [],
                "price": product.price,
                "discounted_price": product.discounted_price,
                "stock": product.stock,
                "category": product.category,
                "image_url": product.image_url,
                "status": product.status,
                "is_bundle": product.is_bundle,

                "discount_type": campaign_product.discount_type,
                "discount_value": str(
                    campaign_product.discount_value
                ),
                "koc_commission_rate": commission["base_rate"],
            })

        campaign_list.append({
            "campaign_id": str(campaign.campaign_id),
            "vendor_id": campaign.vendor_id,
            "name": campaign.name,
            "description": campaign.description,
            "promo_copy": campaign.promo_copy,
            "promo_copy_from_description": campaign.promo_copy_from_description,
            "promo_copy_files": campaign.promo_copy_files or [],
            "reward_type": campaign.reward_type,
            "promo_days": campaign.promo_days,
            "code_prefix": campaign.code_prefix,
            "start_date": (
                campaign.start_date.date().isoformat()
                if campaign.start_date
                else None
            ),
            "end_date": (
                campaign.end_date.date().isoformat()
                if campaign.end_date
                else None
            ),
            "status": campaign.status,
            "coupon_used": coupon_used,
            # 分潤方式：mode（platform_tier 舊活動／fixed 固定／progressive 階層式累進）、
            # label（一句話說明）、tiers（各層件數與分潤率）
            "commission": commission,
            "commission_locked": campaign.campaign_id in commission_locked_campaign_ids,
            "products": products,
            "recruit_limit": campaign.recruit_limit,
            "review_mode": campaign.review_mode,
            "end_request": serialize_end_request(end_requests.get(campaign.campaign_id)),
            "approved_count": approved_count_by_campaign.get(
                campaign.campaign_id, 0
            ),
        })

    return Response({
        "success": True,
        "err": "",
        "campaigns": campaign_list,
        # 平台統一的 KOC 分潤規則（建立活動的表單顯示用，廠商不能修改）
        "platform_commission": platform_commission_summary(),
    }, status=status.HTTP_200_OK)


@api_view(["GET"])
@permission_classes([AllowAny])
@hide_platform_finance
def vendor_campaign_getlist(request):
    return _vendor_campaign_getlist_impl(request)


# 活動縮寫推薦：廠商輸入活動/商品名稱後給 3 個建議（不用 AI，見 promo_codes.suggest_prefixes），
# 廠商之前用過的縮寫也會列進來
@api_view(["GET"])
@permission_classes([AllowAny])
def vendor_campaign_code_prefix_suggest(request):
    vendor_id = request.GET.get("vendor_id")
    name = (request.GET.get("name") or "").strip()[:255]
    previous = (
        Campaigns.objects
        .filter(vendor_id=vendor_id)
        .exclude(code_prefix="")
        .order_by("-start_date")
        .values_list("code_prefix", flat=True)[:5]
    )
    return Response({
        "success": True,
        "suggestions": suggest_prefixes(name, previous=list(previous)),
    })



# ──────────────────────────────────────────────
# Vendor KOC 報名審核
# ──────────────────────────────────────────────

def _vendor_application_getlist_impl(request):
    vendor_id = request.GET.get("vendor_id")
    campaign_id = request.GET.get("campaign_id")
    application_status = request.GET.get("status")

    if not vendor_id:
        return Response({
            "success": False,
            "err": "vendor_id is required"
        }, status=status.HTTP_400_BAD_REQUEST)

    # 超過 72 小時沒審的申請先自動通過，列表上看到的才是最新狀態
    auto_approve_overdue_applications(vendor_id=vendor_id)

    campaigns = Campaigns.objects.filter(vendor_id=vendor_id)

    if campaign_id:
        campaigns = campaigns.filter(campaign_id=campaign_id)

    applications = Application.objects.filter(campaign__in=campaigns)

    if application_status:
        applications = applications.filter(status=application_status)

    # 以下資料都一次撈出所有申請的份再用 dict 對照，
    # 不要每筆申請各查好幾次資料庫（申請一多會慢到二十幾秒）
    # 排序固定下來（同一個活動的申請排在一起、依申請先後），跟改寫前資料庫預設回傳的順序一致
    applications = list(
        applications
        .select_related("campaign", "koc", "koc__user")
        .order_by("campaign_id", "application_id")
    )

    mission_by_application = {}
    for mission in (
        KOCMissionNew.objects
        .filter(application_id__in=[a.application_id for a in applications])
        .order_by("kocmission_id")
    ):
        mission_by_application.setdefault(mission.application_id, mission)

    coupon_by_mission = {}
    for coupon in (
        CouponNew.objects
        .filter(kocmission_id__in=[m.kocmission_id for m in mission_by_application.values()])
        .order_by("coupon_id")
    ):
        coupon_by_mission.setdefault(coupon.kocmission_id, coupon)

    # 折扣/分潤設定要看 CampaignProduct，不是 coupon 自己的欄位
    campaign_product_by_campaign = {}
    for campaign_product in (
        CampaignProduct.objects
        .filter(campaign_id__in={a.campaign_id for a in applications})
        .select_related("product")
        .order_by("pk")
    ):
        campaign_product_by_campaign.setdefault(
            campaign_product.campaign_id, campaign_product
        )

    # 平均一次接案帶來幾筆有效訂單：只算這個 KOC 有進入推廣的任務（stage 為 promoting 或 completed），
    # 跟接案紀錄（_vendor_koc_history_impl）同一個算法；不用金額，避免透露別家廠商的銷售額
    from api.koc_performance import koc_mission_results

    koc_ids = {a.koc_id for a in applications if a.koc_id}
    promoted_missions = list(
        KOCMissionNew.objects
        .filter(koc_id__in=koc_ids, stage__in=["promoting", "completed"])
        .select_related("application__campaign")
    )
    promoted_results = koc_mission_results(promoted_missions)
    promoted_stats_by_koc = {}
    for promoted in promoted_missions:
        stats = promoted_stats_by_koc.setdefault(promoted.koc_id, {"missions": 0, "orders": 0})
        stats["missions"] += 1
        stats["orders"] += promoted_results[promoted.kocmission_id]["orders"]

    application_list = []

    for application in applications:
        mission = mission_by_application.get(application.application_id)
        coupon = coupon_by_mission.get(mission.kocmission_id) if mission else None
        campaign_product = campaign_product_by_campaign.get(application.campaign_id)

        koc_name = ""
        if application.koc and application.koc.user:
            koc_name = (
                application.koc.user.display_name
                or application.koc.user.name
                or ""
            )

        koc_violation_count = application.koc.total_violation_count if application.koc else 0

        promoted_stats = promoted_stats_by_koc.get(application.koc_id)
        koc_avg_orders = (
            promoted_stats["orders"] / promoted_stats["missions"] if promoted_stats else None
        )

        application_list.append({
            "application_id": application.application_id,
            "koc_id": application.koc_id,
            "koc_name": koc_name,
            "koc_violation_count": koc_violation_count,
            "koc_avg_orders": koc_avg_orders,
            "campaign_id": str(
                application.campaign.campaign_id
            ),
            "campaign_name": application.campaign.name,
            # 審核方式：vendor 廠商審核、platform 交給平台（廠商不能拒絕）
            "review_mode": application.campaign.review_mode,
            "product_id": (
                campaign_product.product.product_id
                if campaign_product
                else None
            ),
            "product_name": (
                campaign_product.product.product_name
                if campaign_product
                else None
            ),
            "status": application.status,
            "detail_status": application.status,
            # 待審的申請到這個時間還沒處理就會自動通過
            "auto_approve_at": (
                (application.created_at + timedelta(hours=APPLICATION_AUTO_APPROVE_HOURS)).isoformat()
                if application.status == "pending" and application.created_at else None
            ),
            "reject_reason": application.reject_reason or "",
            "created_at": (
                application.created_at.isoformat()
                if application.created_at
                else None
            ),
            "order_id": (
                str(application.order_id)
                if application.order_id
                else None
            ),

            "kocmission_id": (
                mission.kocmission_id
                if mission
                else None
            ),

            "promotion_code": (
                coupon.promotion_code
                if coupon
                else None
            ),

            "coupon_status": (
                coupon.status
                if coupon
                else None
            ),

            "discount_type": (
                campaign_product.discount_type
                if campaign_product
                else None
            ),

            "discount_value": (
                str(campaign_product.discount_value)
                if campaign_product
                else None
            ),

            "koc_commission_rate": (
                campaign_commission_summary(application.campaign)["base_rate"]
                if campaign_product else None
            ),
            "commission_label": campaign_commission_summary(application.campaign)["label"],
        })

    return Response({
        "success": True,
        "err": "",
        "applications": application_list
    }, status=status.HTTP_200_OK)


@api_view(["GET"])
@permission_classes([AllowAny])
@hide_platform_finance
def vendor_application_getlist(request):
    return _vendor_application_getlist_impl(request)

# 審核頁「接案紀錄」最多列出幾筆過往任務
KOC_HISTORY_MISSION_LIMIT = 30


def _mission_outcome(mission):
    """把任務的 stage / end_reason 轉成審核頁看的結果：進行中、已完成、KOC 取消、逾期未完成、平台終止、KOC 退貨終止。"""
    if mission.stage != "completed":
        return "ongoing"
    return {
        "cancelled": "cancelled",
        "expired": "expired",
        "admin_closed": "admin_closed",
        "koc_returned": "koc_returned",
    }.get(mission.end_reason, "completed")


def _vendor_koc_history_impl(request):
    """
    廠商審核接案申請時查看 KOC 的過往接案紀錄：違規次數、成效（平均一次接案帶來幾筆有效訂單）、每次任務的結果。
    URL: /vendor/koc/history?vendor_id=&koc_id=

    只有收過這位 KOC 申請的廠商可以查看。別家廠商的活動不顯示活動名稱（只顯示「其他廠商的活動」），
    成效只給有效訂單數與售出件數，不給金額：活動日期加上金額就能推出競爭對手的銷售額。
    自家活動另外顯示貨款（成本價 × 件數），不顯示消費者付的售價。
    不提供 KOC 的社群帳號（IG / FB / Threads）：平台希望廠商依帶貨成效決定，而不是依名氣篩選。
    """
    vendor_id = request.GET.get("vendor_id")
    koc_id = request.GET.get("koc_id")

    if not vendor_id or not koc_id:
        return Response({
            "success": False,
            "err": "缺少廠商或 KOC 資訊，請重新整理後再試"
        }, status=status.HTTP_400_BAD_REQUEST)

    if not Application.objects.filter(campaign__vendor_id=vendor_id, koc_id=koc_id).exists():
        return Response({
            "success": False,
            "err": "只能查看申請過您活動的 KOC"
        }, status=status.HTTP_403_FORBIDDEN)

    koc = KOC.objects.select_related("user").filter(koc_id=koc_id).first()
    if not koc:
        return Response({
            "success": False,
            "err": "找不到這位 KOC"
        }, status=status.HTTP_404_NOT_FOUND)

    missions = list(
        KOCMissionNew.objects
        .filter(koc_id=koc_id)
        .select_related("application__campaign")
        .order_by("-kocmission_id")
    )

    from api.koc_performance import koc_mission_results

    # 每個任務的成效：有效訂單數、售出件數；貨款（成本價）只給自家活動看
    results = koc_mission_results(missions)

    outcome_counts = {"ongoing": 0, "completed": 0, "cancelled": 0, "expired": 0, "admin_closed": 0, "koc_returned": 0}
    total_orders = 0
    total_units = 0
    # 平均一次接案帶來幾筆訂單：只算真的有進入推廣的任務（promoting 或 completed），
    # 跟審核列表上「平均接案訂單」同一個算法
    promoted_count = 0
    promoted_orders = 0
    mission_rows = []

    for mission in missions:
        campaign = mission.application.campaign
        outcome = _mission_outcome(mission)
        outcome_counts[outcome] += 1

        result = results[mission.kocmission_id]
        total_orders += result["orders"]
        total_units += result["units"]
        if mission.stage in ("promoting", "completed"):
            promoted_count += 1
            promoted_orders += result["orders"]

        if len(mission_rows) < KOC_HISTORY_MISSION_LIMIT:
            is_own = str(campaign.vendor_id) == str(vendor_id)
            mission_rows.append({
                "kocmission_id": mission.kocmission_id,
                "is_own_campaign": is_own,
                "campaign_name": campaign.name if is_own else "其他廠商的活動",
                "start_date": campaign.start_date.date().isoformat() if campaign.start_date else None,
                "end_date": campaign.end_date.date().isoformat() if campaign.end_date else None,
                "stage": mission.stage,
                "outcome": outcome,
                "missed_publishing_deadline": mission.missed_publishing_deadline,
                "orders": result["orders"],
                "units": result["units"],
                # 別家活動的金額不給：日期加金額就能推出競爭對手賣了多少
                "cost_amount": float(result["cost_amount"]) if is_own else None,
                "cost_complete": result["cost_complete"] if is_own else None,
            })

    user = koc.user
    return Response({
        "success": True,
        "err": "",
        "koc": {
            "koc_id": koc.koc_id,
            "name": (user.display_name or user.name) if user else "",
            # 故意不回傳 IG / FB / Threads 帳號：審核要看的是帶貨成效，
            # 不希望廠商用社群名氣篩人，讓沒有名氣的 KOC 也有機會
            "is_suspended": koc.is_suspended,
        },
        "summary": {
            "total_missions": len(missions),
            "ongoing_count": outcome_counts["ongoing"],
            "completed_count": outcome_counts["completed"],
            "cancelled_count": outcome_counts["cancelled"],
            "expired_count": outcome_counts["expired"],
            "admin_closed_count": outcome_counts["admin_closed"],
            "koc_returned_count": outcome_counts["koc_returned"],
            "violation_count": koc.total_violation_count,
            "missed_publishing_count": sum(1 for m in missions if m.missed_publishing_deadline),
            "total_orders": total_orders,
            "total_units": total_units,
            "avg_orders": (promoted_orders / promoted_count) if promoted_count else None,
        },
        "missions": mission_rows,
        "missions_truncated": len(missions) > KOC_HISTORY_MISSION_LIMIT,
    }, status=status.HTTP_200_OK)


@api_view(["GET"])
@permission_classes([AllowAny])
def vendor_koc_history(request):
    return _vendor_koc_history_impl(request)


# 產生優惠碼：SB-<活動縮寫>-<KOC 推廣代號>-<隨機碼>，格式見 api/promo_codes.py
def generate_promotion_code(koc, campaign):
    prefix = (campaign.code_prefix or '') if campaign else ''
    handle = (koc.promo_handle or '') if koc else ''
    while True:
        code = build_promotion_code(prefix, handle)
        # 不分大小寫比對：消費者輸入的碼也是不分大小寫找
        if not CouponNew.objects.filter(promotion_code__iexact=code).exists():
            return code


def _approve_application_records(application):
    """
    通過接案申請要建立的資料（要在 transaction 裡呼叫）：申請改為 approved、建立 KOC 任務、建立已啟用的優惠碼。
    廠商審核、平台審核、平台審核活動的自動通過共用。回傳 (mission, coupon, mission_created, coupon_created)。
    """
    coupon_created = False
    application.status = "approved"
    application.save(update_fields=["status"])

    # 建立或取得 KOC 任務
    mission, mission_created = (
        KOCMissionNew.objects.get_or_create(
            application=application,
            defaults={
                # koc 是 ForeignKey，
                # 使用 koc_id 指定實際主鍵值
                "koc_id": application.koc_id,
                # 任務建立時直接進入待發佈：KOC 不再提交文案給廠商審核，
                # 自行發文後上傳作品連結即可（對齊 STAGE_CODE_MAP 的 "publishing"）
                "stage": "publishing",
                # 進入 publishing 起算 SUBMISSION_REMINDER_DAYS 天的交件提醒期限
                "submission_deadline_at": timezone.now() + timedelta(days=SUBMISSION_REMINDER_DAYS),
            }
        )
    )

    # 舊資料如果已經有任務，但沒有綁定 KOC，
    # 就補上 KOC 關聯
    mission_fields_to_update = []

    if not mission.koc_id:
        mission.koc_id = application.koc_id
        mission_fields_to_update.append("koc")

    if not mission.stage:
        mission.stage = "publishing"
        mission.submission_deadline_at = timezone.now() + timedelta(days=SUBMISSION_REMINDER_DAYS)
        mission.submission_reminder_sent = False
        mission_fields_to_update.append("stage")
        mission_fields_to_update.append("submission_deadline_at")
        mission_fields_to_update.append("submission_reminder_sent")

    if mission_fields_to_update:
        mission.save(
            update_fields=mission_fields_to_update
        )

    # 建立或取得優惠碼
    coupon = CouponNew.objects.filter(
        kocmission=mission
    ).first()

    if not coupon:
        # 取得這個任務所綁定商品的折扣與分潤設定
        campaign_product = (
            CampaignProduct.objects
            .filter(campaign=application.campaign)
            .first()
        )

        if not campaign_product:
            raise ValueError(
                "Campaign product configuration not found"
            )

        promotion_code = generate_promotion_code(
            application.koc, application.campaign
        )

        coupon = CouponNew.objects.create(
            kocmission=mission,
            promotion_code=promotion_code,
            status="active",
            usage_count=0,
        )

        coupon_created = True

    return mission, coupon, mission_created, coupon_created


def _notify_application_result(application, review_result):
    if application.koc:
        create_notification(
            user=application.koc.user,
            category="koc",
            title="接案申請已確認合作" if review_result == "approved" else "接案申請已被婉拒",
            body=(
                f"您申請的案件「{application.campaign.name}」廠商已確認合作，可以開始接案囉！"
                if review_result == "approved"
                else f"您申請的案件「{application.campaign.name}」很可惜這次廠商婉拒了。"
            ),
            reference_type="koc_home",
        )


def auto_approve_application(application):
    """
    平台審核（review_mode=platform）的活動：KOC 一申請就自動通過。
    名額已滿、申請沒有 KOC 或建立資料失敗時維持 pending，留給平台在「KOC 接案審核」處理。回傳是否通過。
    """
    campaign = application.campaign
    if not application.koc_id or application.status != "pending":
        return False
    try:
        with transaction.atomic():
            if campaign.recruit_limit is not None:
                approved_count = Application.objects.filter(campaign=campaign, status="approved").count()
                if approved_count >= campaign.recruit_limit:
                    return False
            _approve_application_records(application)
    except Exception:
        application.status = "pending"
        return False
    _notify_application_result(application, "approved")
    return True


# 廠商自己審核的活動：KOC 申請超過這麼久廠商都沒處理（沒通過也沒拒絕），就自動通過
APPLICATION_AUTO_APPROVE_HOURS = 72


def auto_approve_overdue_applications(vendor_id=None, koc_id=None):
    """
    平台不設排程：廠商打開審核管理、KOC 看自己的申請時順便處理（lazy job），
    把申請超過 APPLICATION_AUTO_APPROVE_HOURS 小時還在待審的申請自動通過，並通知廠商。
    名額已滿等通不過的維持待審。回傳這次通過幾筆。
    """
    from django.db.models import Q

    cutoff = timezone.now() - timedelta(hours=APPLICATION_AUTO_APPROVE_HOURS)
    overdue = (
        Application.objects
        .filter(status="pending")
        .filter(Q(created_at__lte=cutoff) | Q(created_at__isnull=True))
        .select_related("campaign__vendor", "koc__user")
        .order_by("created_at", "application_id")
    )
    if vendor_id:
        overdue = overdue.filter(campaign__vendor_id=vendor_id)
    if koc_id:
        overdue = overdue.filter(koc_id=koc_id)

    approved = 0
    for application in overdue:
        if not auto_approve_application(application):
            continue
        approved += 1
        koc_user = application.koc.user if application.koc else None
        create_notification(
            vendor=application.campaign.vendor,
            category="koc",
            title="KOC 接案申請已自動通過",
            body=(
                f"{(koc_user.display_name or koc_user.name) if koc_user else 'KOC'} 申請的案件「{application.campaign.name}」"
                f"超過 {APPLICATION_AUTO_APPROVE_HOURS} 小時未確認，系統已自動通過。"
            ),
            reference_type="vendor_review",
            reference_id=str(application.application_id),
        )
    return approved


def _vendor_application_review_impl(request):
    """
    廠商審核 KOC 接案申請
    URL: /vendor/application/review

    活動交給平台審核（review_mode=platform）時，廠商不能拒絕。
    廠商自己審核的活動，申請超過 APPLICATION_AUTO_APPROVE_HOURS 小時沒處理會自動通過（auto_approve_overdue_applications）。

    通過時：
    1. Application 狀態改為 approved
    2. 建立 KOCMissionNew
    3. 建立優惠碼，直接啟用（KOC 不用等上傳作品連結就能先讓粉絲使用）
    4. 自動建立聊天室

    拒絕時：
    1. Application 狀態改為 rejected
    """

    serializer = VendorApplicationReviewSerializer(
        data=request.data
    )

    if not serializer.is_valid():
        return Response({
            "success": False,
            "err": serializer_error_message(serializer.errors)
        }, status=status.HTTP_400_BAD_REQUEST)

    vendor_id = serializer.validated_data["vendor_id"]
    application_id = serializer.validated_data["application_id"]
    review_result = serializer.validated_data["status"]
    reject_reason = serializer.validated_data.get("reject_reason", "")

    if review_result not in ["approved", "rejected"]:
        return Response({
            "success": False,
            "err": "Invalid review result"
        }, status=status.HTTP_400_BAD_REQUEST)

    try:
        application = (
            Application.objects
            .select_related(
                "campaign",
                "koc"
            )
            .get(
                application_id=application_id
            )
        )
    except Application.DoesNotExist:
        return Response({
            "success": False,
            "err": "Application not found"
        }, status=status.HTTP_404_NOT_FOUND)

    # 確認這筆申請屬於目前登入的廠商
    if str(application.campaign.vendor_id) != str(vendor_id):
        return Response({
            "success": False,
            "err": (
                "This application does not belong "
                "to this vendor"
            )
        }, status=status.HTTP_403_FORBIDDEN)

    if review_result == "rejected" and application.campaign.review_mode == "platform":
        return Response({
            "success": False,
            "err": "這個活動的接案申請由平台處理，廠商無法婉拒；如有疑問請聯絡平台客服"
        }, status=status.HTTP_403_FORBIDDEN)

    # 目前新版 Model 中 application.koc 可以為空值
    if review_result == "approved" and not application.koc_id:
        return Response({
            "success": False,
            "err": "This application does not have a KOC"
        }, status=status.HTTP_400_BAD_REQUEST)

    # 招募人數已達上限就不能再通過新申請
    if review_result == "approved" and application.campaign.recruit_limit is not None:
        approved_count = Application.objects.filter(
            campaign=application.campaign,
            status="approved"
        ).exclude(application_id=application.application_id).count()
        if approved_count >= application.campaign.recruit_limit:
            return Response({
                "success": False,
                "err": "此活動招募人數已達上限，無法再通過新的申請"
            }, status=status.HTTP_400_BAD_REQUEST)

    created_mission = None
    created_coupon = None

    mission_created = False
    coupon_created = False

    try:
        with transaction.atomic():
            if review_result == "approved":
                created_mission, created_coupon, mission_created, coupon_created = (
                    _approve_application_records(application)
                )
            else:
                application.status = "rejected"
                application.reject_reason = reject_reason or ""
                application.save(update_fields=["status", "reject_reason"])

    except Exception:
        return Response({
            "success": False,
            "err": internal_error_message("申請確認失敗")
        }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    _notify_application_result(application, review_result)

    return Response({
        "success": True,
        "err": "",

        "application_id": application.application_id,
        "status": application.status,

        "kocmission_id": (
            created_mission.kocmission_id
            if created_mission
            else None
        ),
        "mission_created": mission_created,

        "coupon_id": (
            created_coupon.coupon_id
            if created_coupon
            else None
        ),
        "promotion_code": (
            created_coupon.promotion_code
            if created_coupon
            else None
        ),
        "coupon_status": (
            created_coupon.status
            if created_coupon
            else None
        ),
        "coupon_created": coupon_created,

    }, status=status.HTTP_200_OK)


@api_view(["POST"])
@permission_classes([AllowAny])
def vendor_application_review(request):
    return _vendor_application_review_impl(request)

@api_view(["GET"])
@permission_classes([AllowAny])
def vendor_order_getlist(request):
    vendor_id = request.GET.get("vendor_id")

    if not vendor_id:
        return Response({
            "success": False,
            "err": "vendor_id is required"
        }, status=status.HTTP_400_BAD_REQUEST)

    # 綠界物流的寄出／送達通知沒送到時，順便向綠界查一次（每張物流單 15 分鐘最多一次）
    from api.views.shipping import refresh_open_ecpay_shipments
    refresh_open_ecpay_shipments(Order.objects.filter(items__product__vendor_id=vendor_id).distinct())

    # 可選的下單日期區間（YYYY-MM-DD，台灣時間，含頭含尾）
    try:
        created_from, created_to = parse_optional_date_range(
            request.GET.get("start_date"),
            request.GET.get("end_date"),
        )
    except ValueError as exc:
        return Response({
            "success": False,
            "err": str(exc)
        }, status=status.HTTP_400_BAD_REQUEST)

    # 只撈這個廠商自己的商品；同一張訂單裡其他廠商的品項一律不會出現在這裡
    # 品項依商品編號、同商品再依選項順序排，每次列出來的順序才一致（order_item_id 是 UUID，不能拿來排）
    order_items_qs = OrderItem.objects.filter(
        product__vendor_id=vendor_id
    ).select_related("order", "product").order_by("product_id", "option__sort_order", "option_id")

    if created_from:
        order_items_qs = order_items_qs.filter(order__created_at__gte=created_from)
    if created_to:
        order_items_qs = order_items_qs.filter(order__created_at__lt=created_to)

    order_items = list(order_items_qs)

    order_ids = {
        item.order_id
        for item in order_items
    }

    # 訂單裡還有別家廠商的商品：前端要提示「出貨狀態是整張訂單共用」
    multi_vendor_order_ids = set(
        OrderItem.objects
        .filter(order_id__in=order_ids)
        .exclude(product__vendor_id=vendor_id)
        .values_list("order_id", flat=True)
    )

    # 付款失敗（或形同失敗）的訂單不該出現在廠商的訂單管理裡，
    # 跟消費者「我的訂單」用同一套判斷（is_payment_effectively_failed）。
    orders_with_transactions = Order.objects.filter(
        order_id__in=order_ids
    ).prefetch_related("payment_transactions")

    failed_order_ids = set()
    payment_status_by_order = {}
    for order in orders_with_transactions:
        payment_tx = pick_relevant_payment(order.payment_transactions.all())
        if payment_tx and is_payment_effectively_failed(payment_tx):
            failed_order_ids.add(order.order_id)
        elif payment_tx:
            payment_status_by_order[order.order_id] = payment_tx.status

    order_items = [
        item for item in order_items
        if item.order_id not in failed_order_ids
    ]

    order_ids = order_ids - failed_order_ids

    shipment_by_order = {
        shipment.order_id: shipment
        for shipment in ShipmentInfo.objects.filter(
            order_id__in=order_ids
        )
    }

    bundle_map = _bundle_contents_map([item.product_id for item in order_items])

    order_map = {}

    for item in order_items:
        order = item.order
        shipment = shipment_by_order.get(order.order_id)

        if order.order_id not in order_map:
            order_map[order.order_id] = {
                "order_id": str(order.order_id),
                "user_id": order.user_id,
                "guest_id": order.guest_id,
                # 平台買進再賣：廠商端只看成本價計算的貨款，不顯示消費者付的售價、運費、
                # 優惠碼與平台開給消費者的發票（跟 ERP API 同一套原則，見 api/erp_api.py）。
                # vendor_cost_amount 是這張訂單裡自家商品的「成本價 × 件數」，有品項還沒設定成本價時是 None
                "vendor_cost_amount": Decimal("0.00"),
                "is_multi_vendor": order.order_id in multi_vendor_order_ids,
                "order_status": order.order_status,
                # 退款只會更新付款交易（已退款／部分退款／待退款），Order.payment_status 不會跟著變，
                # 有付款交易時以交易狀態為準；轉帳/貨到付款的舊訂單沒有交易，才看 Order.payment_status
                "payment_status": payment_status_by_order.get(order.order_id, order.payment_status),
                "shipping_status": order.shipping_status,
                "cancel_reason": order.cancel_reason,
                "shipping_carrier": (
                    shipment.carrier
                    if shipment
                    else None
                ),
                "tracking_number": (
                    shipment.tracking_number
                    if shipment
                    else None
                ),
                "shipped_at": (
                    shipment.shipped_at.isoformat()
                    if shipment and shipment.shipped_at
                    else None
                ),
                "ecpay_logistics_id": (
                    shipment.ecpay_logistics_id
                    if shipment
                    else None
                ),

                # 宅配才需要實際地址。
                # CVS 即使 detail_address 是空字串，也不能被視為「缺少配送資訊」。
                "has_address": bool(order.address_id),
                "has_shipping_info": bool(
                    (shipment and shipment.logistics_type == "CVS" and shipment.store_id)
                    or order.address_id
                ),

                "logistics_type": (
                    shipment.logistics_type
                    if shipment
                    else None
                ),
                "logistics_sub_type": (
                    shipment.logistics_sub_type
                    if shipment
                    else None
                ),
                "store_name": (
                    shipment.store_name
                    if shipment
                    else None
                ),
                "shipment_status": (
                    shipment.shipping_status
                    if shipment
                    else None
                ),

                "created_at": (
                    order.created_at.isoformat()
                    if order.created_at
                    else None
                ),
                "items": []
            }

        cost_amount = item_cost_amount(item)
        if cost_amount is None or order_map[order.order_id]["vendor_cost_amount"] is None:
            order_map[order.order_id]["vendor_cost_amount"] = None
        else:
            order_map[order.order_id]["vendor_cost_amount"] += cost_amount

        unit_cost = item_unit_cost(item)
        order_map[order.order_id]["items"].append({
            "order_item_id": str(item.order_item_id),
            "product_id": item.product.product_id,
            "vendor_sku": item_vendor_sku(item),
            "product_name": item.product.product_name,
            "option_name": item.option_name,
            "quantity": item.quantity,
            "unit_cost": str(unit_cost) if unit_cost is not None else None,
            "cost_amount": str(cost_amount) if cost_amount is not None else None,
            "apply_status": item.apply_status,
            "is_bundle": item.product.is_bundle,
            "bundle_items": _order_item_bundle_contents(item, bundle_map),
        })

    orders = list(order_map.values())
    for order_data in orders:
        if order_data["vendor_cost_amount"] is not None:
            order_data["vendor_cost_amount"] = str(order_data["vendor_cost_amount"])

    return Response({
        "success": True,
        "err": "",
        "orders": orders
    }, status=status.HTTP_200_OK)

@api_view(["POST"])
@permission_classes([AllowAny])
def vendor_order_create_logistics(request):
    vendor_id = request.data.get(
        "vendor_id"
    )

    order_id = request.data.get(
        "order_id"
    )

    if not vendor_id or not order_id:
        return Response(
            {
                "success": False,
                "err":
                    "vendor_id、order_id 為必填"
            },
            status=status.HTTP_400_BAD_REQUEST
        )

    order_items = (
        OrderItem.objects
        .filter(
            order_id=order_id,
            product__vendor_id=vendor_id
        )
        .select_related("order")
    )

    if not order_items.exists():
        return Response(
            {
                "success": False,
                "err":
                    "訂單不存在或不屬於此廠商"
            },
            status=status.HTTP_404_NOT_FOUND
        )

    order = order_items[0].order

    if order.payment_status not in (
        "paid",
        "completed"
    ):
        return Response(
            {
                "success": False,
                "err":
                    "訂單尚未付款，不能建立物流單"
            },
            status=status.HTTP_400_BAD_REQUEST
        )

    try:
        result = (
            create_ecpay_logistics_order(
                order
            )
        )

        shipment = result["shipment"]

        return Response(
            {
                "success": True,

                "already_created":
                    result["already_created"],

                "order_id":
                    str(order.order_id),

                "merchant_trade_no":
                    shipment.merchant_trade_no,

                "ecpay_logistics_id":
                    shipment.ecpay_logistics_id,

                "booking_note":
                    shipment.booking_note,

                "shipment_status":
                    shipment.shipping_status,
            },
            status=status.HTTP_200_OK
        )

    except ValueError as error:
        return Response(
            {
                "success": False,
                "err": str(error)
            },
            status=status.HTTP_400_BAD_REQUEST
        )

    except Exception:
        return Response(
            {
                "success": False,
                "err":
                    internal_error_message("建立物流單失敗")
            },
            status=status.HTTP_500_INTERNAL_SERVER_ERROR
        )



@api_view(["POST"])
@permission_classes([AllowAny])
def vendor_order_query_logistics(request):
    vendor_id = request.data.get("vendor_id")
    order_id = request.data.get("order_id")

    if not vendor_id or not order_id:
        return Response(
            {
                "success": False,
                "err": "vendor_id、order_id 為必填"
            },
            status=status.HTTP_400_BAD_REQUEST
        )

    order_items = (
        OrderItem.objects
        .filter(
            order_id=order_id,
            product__vendor_id=vendor_id
        )
        .select_related("order")
    )

    if not order_items.exists():
        return Response(
            {
                "success": False,
                "err": "訂單不存在或不屬於此廠商"
            },
            status=status.HTTP_404_NOT_FOUND
        )

    order = order_items[0].order

    shipment = (
        ShipmentInfo.objects
        .filter(order=order)
        .first()
    )

    if not shipment:
        return Response(
            {
                "success": False,
                "err": "找不到物流資料"
            },
            status=status.HTTP_404_NOT_FOUND
        )

    if not shipment.ecpay_logistics_id:
        return Response(
            {
                "success": False,
                "err": "此訂單尚未建立綠界物流單"
            },
            status=status.HTTP_400_BAD_REQUEST
        )

    try:
        result = query_ecpay_logistics_order(
            shipment
        )

        return Response(
            {
                "success": True,
                "ecpay_logistics_id":
                    shipment.ecpay_logistics_id,

                "cvs_payment_no":
                    result["cvs_payment_no"],

                "cvs_validation_no":
                    result["cvs_validation_no"],

                "delivery_code":
                    result["delivery_code"],

                "booking_note":
                    result["booking_note"],

                "logistics_status":
                    result["logistics_status"],
            },
            status=status.HTTP_200_OK
        )

    except ValueError as error:
        return Response(
            {
                "success": False,
                "err": str(error)
            },
            status=status.HTTP_400_BAD_REQUEST
        )

    except Exception:
        return Response(
            {
                "success": False,
                "err": internal_error_message("查詢物流失敗")
            },
            status=status.HTTP_500_INTERNAL_SERVER_ERROR
        )



@api_view(["GET"])
@permission_classes([AllowAny])
def vendor_order_get_detail(request):
    vendor_id = request.GET.get("vendor_id")
    order_id = request.GET.get("order_id")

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

    payment_tx = get_order_payment_status(order)

    # 跟訂單列表一致：付款失敗（或形同失敗）的訂單不該讓廠商看到，
    # 直接連結過來也視為找不到，而不是顯示一筆付款失敗的訂單。
    if payment_tx and is_payment_effectively_failed(payment_tx):
        return Response({
            "success": False,
            "err": "Order not found or does not belong to this vendor"
        }, status=status.HTTP_404_NOT_FOUND)

    shipment = ShipmentInfo.objects.filter(
        order_id=order_id
    ).first()

    # ── 收件資訊 ──
    recipient_name = None
    recipient_phone = None
    address_data = None

    if order.user_id:
        member = User.objects.filter(
            user_id=order.user_id
        ).first()

        if member:
            recipient_name = (
                member.display_name
                or member.name
            )
            recipient_phone = member.phone

    if order.address_id:
        address = Address.objects.filter(
            address_id=order.address_id
        ).first()

        if address:
            address_data = {
                "address_id": address.address_id,
                "phone": address.phone,
                "city": address.city,
                "district": address.district,
                "detail_address": address.detail_address,
                "postal_code": address.postal_code,
            }

            if address.phone:
                recipient_phone = address.phone

            if address.recipient_name:
                recipient_name = address.recipient_name

    shipping_info = {
        "recipient_name": recipient_name,
        "recipient_phone": recipient_phone,
        "address": address_data,
    }

    shipment_data = None

    if shipment:
        shipment_data = {
            "shipment_id": shipment.shipment_id,
            "provider": shipment.provider,
            "logistics_type": shipment.logistics_type,
            "logistics_sub_type": shipment.logistics_sub_type,
            "store_id": shipment.store_id,
            "store_name": shipment.store_name,
            "store_address": shipment.store_address,
            "merchant_trade_no": shipment.merchant_trade_no,
            "cvs_payment_no": shipment.cvs_payment_no,
            "cvs_validation_no": shipment.cvs_validation_no,
            "ecpay_logistics_id": shipment.ecpay_logistics_id,
            "booking_note": shipment.booking_note,
            "shipping_status": shipment.shipping_status,
        }

    bundle_map = _bundle_contents_map([item.product_id for item in order_items])

    is_multi_vendor = (
        OrderItem.objects
        .filter(order_id=order_id)
        .exclude(product__vendor_id=vendor_id)
        .exists()
    )

    items = []
    vendor_cost_amount = Decimal("0.00")

    for item in order_items:
        unit_cost = item_unit_cost(item)
        cost_amount = item_cost_amount(item)
        if cost_amount is None or vendor_cost_amount is None:
            vendor_cost_amount = None
        else:
            vendor_cost_amount += cost_amount
        items.append({
            "order_item_id": str(item.order_item_id),
            "product_id": item.product.product_id,
            "vendor_sku": item_vendor_sku(item),
            "product_name": item.product.product_name,
            "option_name": item.option_name,
            "quantity": item.quantity,
            "unit_cost": str(unit_cost) if unit_cost is not None else None,
            "cost_amount": str(cost_amount) if cost_amount is not None else None,
            "apply_status": item.apply_status,
            "is_bundle": item.product.is_bundle,
            "bundle_items": _order_item_bundle_contents(item, bundle_map),
        })

    # 舊版 Payment model 只有走過綠界前的模擬結帳流程才會有紀錄，改成一律從
    # Order + PaymentTransaction 組資料：有 PaymentTransaction（綠界訂單）就用那筆的資訊，
    # 沒有的話（轉帳/貨到付款走的是舊流程，只會寫 Order.payment_status，不會建立 PaymentTransaction）
    # 退回顯示 Order.payment_status，付款方式留空由前端顯示「—」。
    # 注意：轉帳/貨到付款曾經記錄在 Payment.payment_method 的方式名稱（"轉帳"/"貨到付款"）
    # 目前沒有其他地方存了，這裡拿不到、也顯示不出來。
    # 廠商只需要知道付款狀態（決定能不能出貨），交易編號、優惠碼屬於平台的銷售資訊，不給廠商
    payment_data = {
        "payment_method": "信用卡" if payment_tx else None,
        "payment_status": payment_tx.status if payment_tx else order.payment_status,
    }

    # 退貨不會改 Order.order_status（見 ReturnRequest 的說明），廠商要從這裡看到訂單有沒有被退貨。
    # 跟訂單其他欄位一樣不給金額：退款金額是消費者付的售價，屬於平台的銷售資訊
    returns_data = [
        {
            "return_id": str(r.return_id),
            "status": r.status,
            "reason": r.reason,
            "description": r.description,
            "order_item_id": str(r.order_item_id) if r.order_item_id else None,
            "product_name": r.order_item.product.product_name if r.order_item_id else None,
            "quantity": r.quantity,
            "received_condition": r.received_condition,
            "requested_at": r.requested_at,
            "returned_at": r.returned_at,
            "refunded_at": r.refunded_at,
        }
        for r in ReturnRequest.objects.filter(order_id=order_id)
        .select_related("order_item__product")
        .order_by("-requested_at")
        # 只看自家商品的退貨；整張訂單層級的舊退貨（沒有 order_item）也算
        if not r.order_item_id or r.order_item.product.vendor_id == vendor_id
    ]

    return Response({
        "success": True,
        "err": "",
        "order": {
            "order_id": str(order.order_id),
            "user_id": order.user_id,
            "guest_id": order.guest_id,
            # 這張訂單自家商品的貨款（成本價 × 件數）；有品項還沒設定成本價時是 None
            "vendor_cost_amount": str(vendor_cost_amount) if vendor_cost_amount is not None else None,
            "is_multi_vendor": is_multi_vendor,
            "order_status": order.order_status,
            "payment_status": payment_data["payment_status"],
            "shipping_status": order.shipping_status,
            "cancel_reason": order.cancel_reason,
            "address_id": order.address_id,
            "shipping_carrier": (
                shipment.carrier
                if shipment
                else None
            ),
            "tracking_number": (
                shipment.tracking_number
                if shipment
                else None
            ),
            "shipped_at": (
                shipment.shipped_at.isoformat()
                if shipment and shipment.shipped_at
                else None
            ),
            "delivered_at": (
                order.delivered_at.isoformat()
                if order.delivered_at
                else None
            ),

            # 原本收件資料保留
            "shipping_info": shipping_info,

            # 新增：物流詳細資料
            "shipment": shipment_data,

            "created_at": (
                order.created_at.isoformat()
                if order.created_at
                else None
            ),
            "items": items,
            "payment": payment_data,
            "returns": returns_data,
        }
    }, status=status.HTTP_200_OK)



def _create_manual_shipment(order):
    """
    早期訂單在 create_order 補上 ShipmentInfo 之前建立，沒有物流資料。
    廠商回填單號時才補建一筆：有宅配地址就記成 HOME；沒有地址就記成 MANUAL，
    不能用模型預設的 CVS，否則畫面會把它當成超商取貨、去找不存在的門市。
    """
    if order.address_id:
        logistics_type, logistics_sub_type = "HOME", "TCAT"
    else:
        logistics_type, logistics_sub_type = "MANUAL", ""

    return ShipmentInfo.objects.create(
        order=order,
        logistics_type=logistics_type,
        logistics_sub_type=logistics_sub_type,
        shipping_status="pending",
    )


@api_view(["POST"])
@permission_classes([AllowAny])
def vendor_order_update_shipping(request):
    """
    更新出貨狀態，同時可回填物流商與物流單號。
    URL: /vendor/order/updateShipping
    body: {
        vendor_id, order_id,
        shipping_status,            # 可省略：只回填單號、不改狀態
        shipping_carrier,           # 可省略
        tracking_number,            # 可省略；改成「已出貨」時必須有單號（或已建立綠界物流單）
    }
    """
    vendor_id = request.data.get("vendor_id")
    order_id = request.data.get("order_id")
    shipping_status = request.data.get("shipping_status")

    # None 代表這次沒帶這個欄位（維持原值）；空字串代表要清掉
    raw_carrier = request.data.get("shipping_carrier")
    raw_tracking = request.data.get("tracking_number")
    carrier = None if raw_carrier is None else str(raw_carrier).strip()
    tracking_number = None if raw_tracking is None else str(raw_tracking).strip()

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

    if not shipping_status and carrier is None and tracking_number is None:
        return Response({
            "success": False,
            "err": "shipping_status is required"
        }, status=status.HTTP_400_BAD_REQUEST)

    if carrier is not None and len(carrier) > 30:
        return Response({
            "success": False,
            "err": "物流商名稱最多 30 個字"
        }, status=status.HTTP_400_BAD_REQUEST)

    if tracking_number is not None and tracking_number and not TRACKING_NUMBER_PATTERN.fullmatch(tracking_number):
        return Response({
            "success": False,
            "err": "物流單號只能包含英文、數字與「-」，長度 4～50 字"
        }, status=status.HTTP_400_BAD_REQUEST)

    valid_status = [
        "unshipped",
        "preparing",
        "shipped",
        "delivered",
        "cancelled"
    ]

    if shipping_status and shipping_status not in valid_status:
        return Response({
            "success": False,
            "err": "Invalid shipping_status"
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

    # 沒帶 shipping_status 代表只回填單號，狀態維持不變
    previous_shipping_status = order.shipping_status
    if not shipping_status:
        shipping_status = previous_shipping_status

    if order.order_status == "cancelled" and shipping_status != "cancelled":
        return Response({
            "success": False,
            "err": "此訂單已取消，無法更新出貨資料"
        }, status=status.HTTP_400_BAD_REQUEST)

    if (
        shipping_status in ("shipped", "delivered")
        and order.payment_status not in ("paid", "completed")
    ):
        return Response({
            "success": False,
            "err": "訂單尚未完成付款，不能標記為已出貨或已送達"
        }, status=status.HTTP_400_BAD_REQUEST)

    existing_shipment = ShipmentInfo.objects.filter(order=order).first()
    has_ecpay_logistics = bool(
        existing_shipment and existing_shipment.ecpay_logistics_id
    )
    effective_tracking = (
        tracking_number
        if tracking_number is not None
        else ((existing_shipment.tracking_number if existing_shipment else "") or "")
    )

    # 改成「已出貨」一定要能追蹤：自行出貨要填單號，走綠界的已經有綠界物流編號
    if (
        shipping_status == "shipped"
        and previous_shipping_status != "shipped"
        and not effective_tracking
        and not has_ecpay_logistics
    ):
        return Response({
            "success": False,
            "err": "標記為已出貨前，請先填寫物流單號"
        }, status=status.HTTP_400_BAD_REQUEST)

    # Order 與 ShipmentInfo 使用不同的初始狀態名稱：
    # Order: unshipped
    # ShipmentInfo: pending
    shipment_status_map = {
        "unshipped": "pending",
        "preparing": "preparing",
        "shipped": "shipped",
        "delivered": "delivered",
        "cancelled": "cancelled",
    }

    status_changed = shipping_status != previous_shipping_status
    needs_shipped_at = shipping_status in ("shipped", "delivered") and not (
        existing_shipment and existing_shipment.shipped_at
    )

    with transaction.atomic():
        order.shipping_status = shipping_status

        update_fields = ["shipping_status"]

        # 第一次轉成 delivered 才寫入 delivered_at，這是廠商鑑賞期結算的起算點，
        # 不能因為之後又被重複呼叫同一個狀態而被覆蓋掉。
        if shipping_status == "delivered" and not order.delivered_at:
            order.delivered_at = timezone.now()
            update_fields.append("delivered_at")

        order.save(update_fields=update_fields)

        shipment = existing_shipment
        shipment_created = False

        # 物流資料統一存在 ShipmentInfo。要寫單號／出貨時間但這張訂單沒有
        # ShipmentInfo（早期建立的舊訂單）時才補建一筆。
        if shipment is None and (
            carrier is not None or tracking_number is not None or needs_shipped_at
        ):
            shipment = _create_manual_shipment(order)
            shipment_created = True

        if shipment is not None:
            shipment_fields = []

            # 補建的那筆也要跟訂單目前的出貨狀態對齊
            if status_changed or shipment_created:
                shipment.shipping_status = shipment_status_map[shipping_status]
                shipment_fields.append("shipping_status")

            if carrier is not None:
                shipment.carrier = carrier or None
                shipment_fields.append("carrier")

            if tracking_number is not None:
                shipment.tracking_number = tracking_number or None
                shipment_fields.append("tracking_number")

            # 第一次轉成 shipped 才寫入 shipped_at（報表與匯出用），之後不覆蓋。
            # 直接從待出貨跳到已送達也補一個出貨時間，報表才不會缺。
            if needs_shipped_at:
                shipment.shipped_at = timezone.now()
                shipment_fields.append("shipped_at")

            if shipment_fields:
                shipment.save(update_fields=shipment_fields + ["updated_at"])

    # 只有狀態真的有變才通知消費者；單純回填/修正單號不重複推播
    if status_changed:
        from api.views.shipping import notify_shipping_status
        notify_shipping_status(order, shipping_status, shipment)

    return Response({
        "success": True,
        "err": "",
        "order_id": str(order.order_id),
        "shipping_status": order.shipping_status,
        "shipping_carrier": shipment.carrier if shipment else None,
        "tracking_number": shipment.tracking_number if shipment else None,
        "shipped_at": (
            shipment.shipped_at.isoformat()
            if shipment and shipment.shipped_at
            else None
        ),
        "shipment_status": (
            shipment.shipping_status
            if shipment
            else None
        )
    }, status=status.HTTP_200_OK)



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


@api_view(["GET"])
@permission_classes([AllowAny])
@hide_platform_finance
def vendor_coupon_get_usage_list(request):
    sync_expired_promoting_missions()

    vendor_id = request.GET.get("vendor_id")
    campaign_id = request.GET.get("campaign_id")
    status_filter = request.GET.get("status")

    if not vendor_id:
        return Response({
            "success": False,
            "err": "vendor_id is required"
        }, status=status.HTTP_400_BAD_REQUEST)

    coupons = CouponNew.objects.filter(
        kocmission__application__campaign__vendor_id=vendor_id
    ).select_related(
        "kocmission",
        "kocmission__application",
        "kocmission__application__campaign"
    )

    if campaign_id:
        coupons = coupons.filter(
            kocmission__application__campaign__campaign_id=campaign_id
        )

    # 後台的「已到期」分頁：活動結束自動到期（expired）和廠商手動停用（disabled）都算
    if status_filter == "expired":
        coupons = coupons.filter(status__in=["expired", "disabled"])
    elif status_filter:
        coupons = coupons.filter(status=status_filter)

    coupons = list(coupons)

    # 每張優惠碼最新一筆停用申請（審核中／已核准／已退回），前端顯示審核狀態用
    disable_requests = latest_coupon_disable_requests(coupon.coupon_id for coupon in coupons)

    # 折扣/分潤設定要看 CampaignProduct，不是 coupon 自己的欄位；
    # total_commission 也不用 coupon 上的快取欄位，直接從 Earnings 帳本算。
    campaign_ids = {
        coupon.kocmission.application.campaign_id for coupon in coupons
    }
    campaign_product_by_campaign_id = {}
    for cp in CampaignProduct.objects.filter(campaign_id__in=campaign_ids):
        campaign_product_by_campaign_id.setdefault(cp.campaign_id, cp)

    kocmission_ids = [coupon.kocmission_id for coupon in coupons]
    commission_by_kocmission_id = {
        row['kocmission']: row['total']
        for row in Earnings.objects.filter(kocmission_id__in=kocmission_ids)
        .values('kocmission')
        .annotate(total=Sum('amount'))
    }

    coupon_list = []

    for coupon in coupons:
        mission = coupon.kocmission
        application = mission.application
        campaign = application.campaign
        campaign_product = campaign_product_by_campaign_id.get(campaign.campaign_id)
        link_submission = (
            Submissions.objects
            .filter(
                kocmission=mission,
                submission_type="link"
            )
            .order_by("-submitted_time")
            .first()
        )

        coupon_list.append({
            "coupon_id": coupon.coupon_id,
            "promotion_code": coupon.promotion_code,
            "discount_type": (
                campaign_product.discount_type if campaign_product else None
            ),
            "discount_value": (
                str(campaign_product.discount_value) if campaign_product else None
            ),
            "koc_commission_rate": (
                campaign_commission_summary(campaign)["base_rate"] if campaign_product else None
            ),
            "commission_label": campaign_commission_summary(campaign)["label"],
            "status": coupon.status,
            "usage_count": coupon.usage_count,
            "total_commission": commission_by_kocmission_id.get(mission.kocmission_id, 0),
            "disable_request": serialize_coupon_disable_request(disable_requests.get(coupon.coupon_id)),

            "kocmission_id": mission.kocmission_id,
            "koc_id": mission.koc_id,
            "stage": mission.stage,

            "application_id": application.application_id,
            "campaign_id": str(campaign.campaign_id),
            "campaign_name": campaign.name,
            "campaign_end_date": campaign.end_date,
            "vendor_id": campaign.vendor_id,

            "content_url": (
                link_submission.content_url
                if link_submission
                else None
            ),

            "link_submission_status": (
                link_submission.status
                if link_submission
                else None
            ),

            "link_submitted_time": (
                link_submission.submitted_time
                if link_submission
                else None
            )
        })

    return Response({
        "success": True,
        "err": "",
        "coupons": coupon_list
    }, status=status.HTTP_200_OK)


# ──────────────────────────────────────────────
# 聊天室 api
# ──────────────────────────────────────────────

@api_view(["POST"])
@permission_classes([AllowAny])
def vendor_coupon_update_status(request):
    """
    已停用：廠商不能再直接停用／啟用 KOC 優惠碼（等於單方面終止合作）。
    要停用請走 vendor/coupon/disableRequest 填理由送平台審核（見下方 vendor_coupon_disable_request）；
    啟用不需要廠商操作，核准接案時就會自動啟用。route 保留，舊前端呼叫會拿到明確的錯誤訊息。
    """
    return Response({
        "success": False,
        "err": "廠商不能直接變更優惠碼狀態，停用請填寫理由送平台確認",
    }, status=status.HTTP_403_FORBIDDEN)


# 廠商停用 KOC 優惠碼：填理由送平台審核（審核在 platform.py 的 admin_coupon_disable_review）
@api_view(['POST'])
@permission_classes([AllowAny])
def vendor_coupon_disable_request(request):
    vendor_id = request.data.get('vendor_id')
    coupon_id = request.data.get('coupon_id')
    reason = (request.data.get('reason') or '').strip()

    if not vendor_id:
        return Response({'success': False, 'err': 'vendor_id is required'}, status=status.HTTP_400_BAD_REQUEST)
    if not coupon_id:
        return Response({'success': False, 'err': 'coupon_id is required'}, status=status.HTTP_400_BAD_REQUEST)
    if len(reason) < COUPON_DISABLE_REASON_MIN:
        return Response({
            'success': False,
            'err': f'請填寫停用理由（至少 {COUPON_DISABLE_REASON_MIN} 個字），平台會依理由確認',
        }, status=status.HTTP_400_BAD_REQUEST)
    if len(reason) > COUPON_DISABLE_REASON_MAX:
        return Response({
            'success': False,
            'err': f'停用理由最多 {COUPON_DISABLE_REASON_MAX} 個字',
        }, status=status.HTTP_400_BAD_REQUEST)

    vendor = Vendor.objects.filter(vendor_id=vendor_id).first()
    if not vendor:
        return Response({'success': False, 'err': 'Vendor not found'}, status=status.HTTP_404_NOT_FOUND)

    with transaction.atomic():
        coupon = (
            CouponNew.objects
            .select_for_update()
            .select_related('kocmission__application__campaign', 'kocmission__koc__user')
            .filter(coupon_id=coupon_id)
            .first()
        )
        if not coupon:
            return Response({'success': False, 'err': 'Coupon not found'}, status=status.HTTP_404_NOT_FOUND)

        campaign = coupon.kocmission.application.campaign
        if str(campaign.vendor_id) != str(vendor.vendor_id):
            return Response({
                'success': False,
                'err': 'This coupon does not belong to this vendor',
            }, status=status.HTTP_403_FORBIDDEN)

        if coupon.status != 'active':
            return Response({
                'success': False,
                'err': '只有啟用中的優惠碼可以申請停用',
            }, status=status.HTTP_400_BAD_REQUEST)

        if CouponDisableRequest.objects.filter(coupon=coupon, status='pending').exists():
            return Response({
                'success': False,
                'err': '這張優惠碼已經有停用申請在確認中',
            }, status=status.HTTP_400_BAD_REQUEST)

        req = CouponDisableRequest.objects.create(
            coupon=coupon,
            vendor=vendor,
            reason=reason,
        )

    return Response({
        'success': True,
        'err': '',
        'coupon_id': coupon.coupon_id,
        'disable_request': serialize_coupon_disable_request(req),
    }, status=status.HTTP_201_CREATED)

# ==============================================================================
# KOC 合作成效（計算邏輯見 api/koc_performance.py）。廠商端只看銷售成效，
# 成本、平台毛利與 ROAS 在平台端（admin_koc_performance）。
# ==============================================================================


def _vendor_koc_performance(vendor_id):
    total, breakdown = koc_campaign_performance(vendor_id)
    return vendor_view(total), [vendor_view(row) for row in breakdown]


@api_view(["GET"])
@permission_classes([AllowAny])
@hide_platform_finance
def vendor_analytics_overview(request):
    vendor_id = request.GET.get("vendor_id")

    if not vendor_id:
        return Response({
            "success": False,
            "err": "vendor_id is required"
        }, status=status.HTTP_400_BAD_REQUEST)

    # 1. 活動總數
    total_campaigns = Campaigns.objects.filter(
        vendor_id=vendor_id
    ).count()

    # 2. 這個廠商商品相關的訂單明細（只計算已付款訂單，未付款/未完成付款不算實際銷售）
    order_items = OrderItem.objects.filter(
        product__vendor_id=vendor_id,
        order__payment_status__in=["paid", "completed"]
    ).select_related("order", "product")

    # 3. 訂單總數，不重複計算同一張訂單
    total_orders = order_items.values("order_id").distinct().count()

    # 4. 商品銷售金額：用 OrderItem subtotal 加總
    revenue_result = order_items.aggregate(
        total_revenue=Sum("subtotal")
    )
    total_revenue = revenue_result["total_revenue"] or 0

    # 5. 優惠碼資料
    coupons = CouponNew.objects.filter(
        kocmission__application__campaign__vendor_id=vendor_id
    )

    coupon_usage_result = coupons.aggregate(
        total_coupon_usage=Sum("usage_count"),
    )

    total_coupon_usage = coupon_usage_result["total_coupon_usage"] or 0

    # 不用 coupon.total_commission 這個快取欄位，直接從 Earnings 帳本算才準
    total_commission = Earnings.objects.filter(
        kocmission__application__campaign__vendor_id=vendor_id
    ).aggregate(total=Sum("amount"))["total"] or 0

    # 6. KOC 報名數
    total_applications = Application.objects.filter(
        campaign__vendor_id=vendor_id
    ).count()

    # 7. 投稿數
    total_submissions = Submissions.objects.filter(
        kocmission__application__campaign__vendor_id=vendor_id
    ).count()

    # 8. KOC 合作成效（GMV / 淨營業額 / ROAS）
    koc_performance, campaign_breakdown = _vendor_koc_performance(vendor_id)

    return Response({
        "success": True,
        "err": "",
        "analytics": {
            "vendor_id": vendor_id,
            "koc_performance": koc_performance,
            "campaign_breakdown": campaign_breakdown,
            "total_campaigns": total_campaigns,
            "total_applications": total_applications,
            "total_submissions": total_submissions,
            "total_orders": total_orders,
            "total_revenue": str(total_revenue),
            "total_coupon_usage": total_coupon_usage,
            "total_commission": total_commission
        }
    }, status=status.HTTP_200_OK)


@api_view(["GET"])
@permission_classes([AllowAny])
@hide_platform_finance
def vendor_product_performance(request):
    """
    成效分析：各商品銷售與 KOC 優惠碼成效
    URL: /vendor/analytics/productPerformance?vendor_id=&campaign_id=&start_date=&end_date=

    銷售量、訂單數、銷售額跟報表（vendor_reports.py）共用同一套定義：
    已取消的訂單不算、退款要扣掉，total_sales 是淨銷售額。
    total_commission 只算日期區間內、這些訂單實際產生的 KOC 分潤，依小計攤到各商品。
    """
    vendor_id = request.GET.get("vendor_id")

    if not vendor_id:
        return Response({
            "success": False,
            "err": "vendor_id is required"
        }, status=status.HTTP_400_BAD_REQUEST)

    try:
        start_dt, end_dt = parse_optional_date_range(
            request.GET.get("start_date"),
            request.GET.get("end_date"),
        )
    except ValueError as exc:
        return Response({
            "success": False,
            "err": str(exc)
        }, status=status.HTTP_400_BAD_REQUEST)

    products = build_product_performance(
        vendor_id,
        start_dt=start_dt,
        end_dt=end_dt,
        campaign_id=request.GET.get("campaign_id") or None,
    )

    return Response({
        "success": True,
        "err": "",
        "products": products
    }, status=status.HTTP_200_OK)


def _vendor_upload_image_impl(request):
    """
    上傳商品圖片到 R2，回傳圖片網址
    URL: /vendor/product/upload-image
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
    except Exception as e:
        return Response({
            "success": False,
            "err": internal_error_message("圖片上傳失敗")
        }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


@api_view(["POST"])
@permission_classes([AllowAny])
def vendor_upload_image(request):
    return _vendor_upload_image_impl(request)


def _upload_description_file_impl(request):
    """
    上傳商品簡介附件（說明圖或型錄 PDF）到 R2，回傳 {url, name, kind, size}；
    存檔要等活動精靈送出時，跟著 product_description_files 一起寫回商品。
    URL: /vendor/product/upload-description-file（multipart，欄位 file）
    """
    try:
        file_info = upload_description_file(request.FILES.get("file"))
    except DescriptionFileError as error:
        return Response({"success": False, "err": str(error)}, status=status.HTTP_400_BAD_REQUEST)
    except Exception:
        logger.exception("商品簡介附件上傳失敗")
        return Response({
            "success": False,
            "err": internal_error_message("檔案上傳失敗")
        }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
    return Response({"success": True, "err": "", "file": file_info}, status=status.HTTP_200_OK)


@api_view(["POST"])
@permission_classes([AllowAny])
def vendor_upload_description_file(request):
    return _upload_description_file_impl(request)

# ==============================================================================
# Vendor 月結財務
#
# ShareBuy 代收消費者貨款，依跟廠商談好的成本價每月撥款給廠商：
#   VendorReceivable      = 每張訂單貨款明細（件數 × 成本價）
#   VendorPayoutBatch     = 每月貨款月結單
# 不向廠商收服務費。
# ==============================================================================


def _vendor_receivable_legacy_paid_amount(receivable):
    """
    相容 0052 前後已存在的舊單筆 VendorReceivablePayout。
    新月結資料不再建立新的單筆 payout。
    """
    return (
        receivable.payouts
        .filter(status='confirmed')
        .aggregate(total=Sum('amount'))['total']
        or Decimal('0.00')
    )


def _vendor_batch_paid_amount(batch):
    return (
        Decimal(str(batch.amount_due or 0))
        if batch.status == 'paid'
        else Decimal('0.00')
    )


@api_view(["GET"])
@permission_classes([AllowAny])
def get_vendor_receivable_overview(request):
    """
    Vendor 貨款月結總覽。

    舊 Finance.jsx 仍會讀：
      pending_goods_amount
      eligible_goods_amount
      payout_pending_amount
      paid_goods_amount

    所以先保留這些欄位，但語意改成月結制：
      pending_goods_amount:
          尚未取得月結資格的貨款
      eligible_goods_amount:
          已取得資格、尚未被納入月結批次的貨款
      payout_pending_amount:
          已產生月結單、平台尚未完成匯款的貨款
      paid_goods_amount:
          已完成月結匯款的貨款
    """
    vendor_id = request.query_params.get("vendor_id")

    if not vendor_id:
        return Response({
            "success": False,
            "err": "vendor_id is required"
        }, status=status.HTTP_400_BAD_REQUEST)

    try:
        vendor = Vendor.objects.get(vendor_id=vendor_id)
    except Vendor.DoesNotExist:
        return Response({
            "success": False,
            "err": "Vendor not found"
        }, status=status.HTTP_404_NOT_FOUND)

    receivables = (
        VendorReceivable.objects
        .filter(vendor=vendor)
        .select_related('payout_batch', 'order')
        .prefetch_related('payouts')
        .order_by('-created_at')
    )

    pending_amount = Decimal('0.00')
    eligible_amount = Decimal('0.00')
    paid_amount = Decimal('0.00')

    pending_count = 0
    eligible_count = 0

    for receivable in receivables:
        amount_due = Decimal(str(receivable.amount_due or 0))

        # 已經納入月結批次的 receivable，金額統一由下方
        # VendorPayoutBatch 彙總，避免 paid batch 被重複計算兩次。
        if receivable.payout_batch_id:
            continue

        legacy_paid = _vendor_receivable_legacy_paid_amount(
            receivable
        )

        if legacy_paid > 0:
            paid_amount += min(
                amount_due,
                legacy_paid
            )

        outstanding = max(
            Decimal('0.00'),
            amount_due - legacy_paid
        )

        if outstanding <= 0:
            continue

        if receivable.status in ('eligible', 'adjusted'):
            eligible_amount += outstanding
            eligible_count += 1
        elif receivable.status not in (
            'refunded',
            'cancelled',
            'paid',
        ):
            pending_amount += outstanding
            pending_count += 1

    payout_batches = (
        VendorPayoutBatch.objects
        .filter(vendor=vendor)
        .order_by('-period_start', '-created_at')
    )

    payout_pending_amount = Decimal('0.00')
    payout_pending_count = 0
    batch_paid_amount = Decimal('0.00')

    for batch in payout_batches:
        amount_due = Decimal(
            str(batch.amount_due or 0)
        )

        if batch.status == 'paid':
            batch_paid_amount += amount_due

        elif batch.status in (
            'draft',
            'ready',
            'failed',
            'adjusted',
        ):
            payout_pending_amount += amount_due
            payout_pending_count += 1

    # 已進 batch 的 receivable 在上面的 receivable loop 全部略過，
    # 因此 paid 金額只由 batch 統一計算一次。
    paid_amount = (
        paid_amount
        + batch_paid_amount
    )

    latest_batch = payout_batches.first()

    return Response({
        "success": True,
        "err": "",

        # 舊版前端相容欄位
        "pending_goods_amount": float(
            pending_amount
        ),
        "eligible_goods_amount": float(
            eligible_amount
        ),
        "payout_pending_amount": float(
            payout_pending_amount
        ),
        "paid_goods_amount": float(
            paid_amount
        ),
        "pending_count": pending_count,
        "eligible_count": eligible_count,
        "payout_pending_count": payout_pending_count,

        # 月結版欄位
        "monthly_payout_enabled": True,
        "latest_batch_id": (
            latest_batch.batch_id
            if latest_batch else None
        ),
        "latest_batch_month": (
            latest_batch.period_start.strftime('%Y-%m')
            if latest_batch else None
        ),
        "latest_batch_status": (
            latest_batch.status
            if latest_batch else None
        ),
        "latest_batch_amount": (
            float(latest_batch.amount_due or 0)
            if latest_batch else 0
        ),
        "latest_scheduled_payout_date": (
            latest_batch.scheduled_payout_date
            if latest_batch else None
        ),

        "hasBankAccount": bool(
            vendor.bank_account
        ),
        "bank_display": (
            f"{vendor.bank_code} {mask_bank_account(vendor.bank_account)}"
            if vendor.bank_account
            else "未設定"
        ),
        "bank_account_name": (
            vendor.bank_account_name
            or ""
        ),
    }, status=status.HTTP_200_OK)


def _vendor_receivable_items(receivable):
    """
    一筆貨款的計算明細：這張訂單裡屬於該廠商的每個品項 件數 × 成本價。
    廠商用來核對每月撥款；成本價是訂單完成當下的快照（OrderItem.unit_cost）。
    """
    rows = []
    for item in receivable.order.items.all():
        if not item.product or item.product.vendor_id != receivable.vendor_id:
            continue
        refunded = _refunded_quantity(item)
        quantity = max(0, (item.quantity or 0) - refunded)
        unit_cost = item.unit_cost
        rows.append({
            "product_name": item_display_name(item),
            "quantity": item.quantity or 0,
            "refunded_quantity": refunded,
            "unit_cost": float(unit_cost) if unit_cost is not None else None,
            "line_amount": float(unit_cost * quantity) if unit_cost is not None else None,
        })
    return rows


@api_view(["GET"])
@permission_classes([AllowAny])
def get_vendor_receivables(request):
    """
    Vendor 貨款月結與訂單明細。

    新前端主要使用 `batches`。
    `receivables` 保留逐訂單明細，用於展開某一期月結或歷史稽核。
    """
    vendor_id = request.query_params.get("vendor_id")

    if not vendor_id:
        return Response({
            "success": False,
            "err": "vendor_id is required"
        }, status=status.HTTP_400_BAD_REQUEST)

    try:
        vendor = Vendor.objects.get(
            vendor_id=vendor_id
        )
    except Vendor.DoesNotExist:
        return Response({
            "success": False,
            "err": "Vendor not found"
        }, status=status.HTTP_404_NOT_FOUND)

    batches = (
        VendorPayoutBatch.objects
        .filter(vendor=vendor)
        .prefetch_related(
            'receivables__order__items__product',
            'receivables__order__items__return_requests',
        )
        .order_by(
            '-period_start',
            '-created_at',
        )
    )

    batch_rows = []

    for batch in batches:
        detail_rows = []

        for receivable in (
            batch.receivables
            .all()
            .order_by('-eligible_at')
        ):
            detail_rows.append({
                "receivable_id": (
                    receivable.receivable_id
                ),
                "order_id": str(
                    receivable.order_id
                ),
                "goods_amount": float(
                    receivable.goods_amount or 0
                ),
                "shipping_amount": float(
                    receivable.shipping_amount or 0
                ),
                "adjustment_amount": float(
                    receivable.adjustment_amount or 0
                ),
                "amount_due": float(
                    receivable.amount_due or 0
                ),
                "eligible_at": (
                    receivable.eligible_at
                ),
                "status": (
                    receivable.status
                ),
                "items": _vendor_receivable_items(receivable),
            })

        batch_rows.append({
            "batch_id": batch.batch_id,
            "month": (
                batch.period_start.strftime(
                    '%Y-%m'
                )
            ),
            "period_start": batch.period_start,
            "period_end": batch.period_end,
            "receivable_count": len(
                detail_rows
            ),
            "goods_amount": float(
                batch.goods_amount or 0
            ),
            "shipping_amount": float(
                batch.shipping_amount or 0
            ),
            "adjustment_amount": float(
                batch.adjustment_amount or 0
            ),
            "amount_due": float(
                batch.amount_due or 0
            ),
            "amount_paid": float(
                _vendor_batch_paid_amount(
                    batch
                )
            ),
            "outstanding_amount": (
                0.0
                if batch.status == 'paid'
                else float(
                    batch.amount_due or 0
                )
            ),
            "status": batch.status,
            "scheduled_payout_date": (
                batch.scheduled_payout_date
            ),
            "paid_at": batch.paid_at,
            "transaction_reference": (
                batch.transaction_reference
            ),
            "bank_code": (
                batch.destination_bank_code
                or ''
            ),
            "bank_account_last5": (
                batch.destination_account_last5
                or ''
            ),
            "bank_account_name": (
                batch.destination_account_name
                or ''
            ),
            "created_at": batch.created_at,
            "receivables": detail_rows,
            # 這期扣了哪些（退貨扣回貨款、退貨運費、金流手續費）與手續費發票
            **{key.lower(): value for key, value in payout_batch_deductions(batch).items()},
        })

    # 尚未納入月結的逐訂單貨款
    unbatched = (
        VendorReceivable.objects
        .filter(
            vendor=vendor,
            payout_batch__isnull=True,
        )
        .select_related('order')
        .prefetch_related(
            'payouts',
            'order__items__product',
            'order__items__return_requests',
        )
        .order_by('-created_at')
    )

    receivable_rows = []

    for receivable in unbatched:
        legacy_paid = (
            _vendor_receivable_legacy_paid_amount(
                receivable
            )
        )

        outstanding = max(
            Decimal('0.00'),
            Decimal(
                str(
                    receivable.amount_due
                    or 0
                )
            ) - legacy_paid
        )

        receivable_rows.append({
            "receivable_id": (
                receivable.receivable_id
            ),
            "order_id": str(
                receivable.order_id
            ),
            "goods_amount": float(
                receivable.goods_amount or 0
            ),
            "shipping_amount": float(
                receivable.shipping_amount or 0
            ),
            "adjustment_amount": float(
                receivable.adjustment_amount or 0
            ),
            "amount_due": float(
                receivable.amount_due or 0
            ),
            "amount_paid": float(
                legacy_paid
            ),
            "outstanding_amount": float(
                outstanding
            ),
            "eligible_at": (
                receivable.eligible_at
            ),
            "paid_at": receivable.paid_at,
            "status": receivable.status,
            "created_at": (
                receivable.created_at
            ),
            "items": _vendor_receivable_items(receivable),
        })

    # 還沒扣的調整項：會在下一張月結單扣除
    pending_adjustments = [
        serialize_adjustment(adjustment)
        for adjustment in (
            VendorPayoutAdjustment.objects
            .filter(vendor=vendor, applied_batch__isnull=True)
            .select_related('return_request')
            .order_by('created_at')
        )
    ]

    return Response({
        "success": True,
        "err": "",
        "monthly_payout_enabled": True,
        "batches": batch_rows,
        "receivables": receivable_rows,
        "pending_adjustments": pending_adjustments,
    }, status=status.HTTP_200_OK)


@api_view(["POST"])
@permission_classes([AllowAny])
def vendor_request_payout(request):
    """
    舊 API 相容端點。

    貨款已改成月結制：
    Vendor 不需要，也不能自行提出貨款提領申請。
    """
    return Response({
        "success": False,
        "err": (
            "貨款採月結制，由 ShareBuy 依每月貨款月結單主動撥付；"
            "廠商不需自行申請提領。"
        )
    }, status=status.HTTP_410_GONE)


def _resolve_ga4_date(value):
    """把 GA4 的日期寫法（today / yesterday / NdaysAgo / YYYY-MM-DD）轉成 date。"""
    today = timezone.localdate()
    if value == "today":
        return today
    if value == "yesterday":
        return today - timedelta(days=1)
    if value.endswith("daysAgo"):
        return today - timedelta(days=int(value[:-len("daysAgo")]))
    return datetime.strptime(value, "%Y-%m-%d").date()


def _attach_link_clicks(funnel, coupon_qs, start_date, end_date):
    """
    把後端記錄的短連結點擊數（KocLinkClickDaily，已濾掉社群預覽機器人）
    併進連結漏斗。點擊數由伺服器端計算，不受廣告攔截器影響，
    所以通常會比 GA4 的落地事件數多一些。
    """
    link = funnel.get("link")
    if not link:
        return

    rows = (
        KocLinkClickDaily.objects
        .filter(
            coupon__in=coupon_qs,
            click_date__gte=_resolve_ga4_date(start_date),
            click_date__lte=_resolve_ga4_date(end_date),
        )
        .values("coupon__promotion_code")
        .annotate(total=Sum("click_count"))
    )
    clicks = {row["coupon__promotion_code"]: row["total"] or 0 for row in rows}

    for row in link["by_code"]:
        row["clicks"] = clicks.get(row["code"], 0)
    link["summary"]["clicks"] = sum(clicks.values())


def _db_coupon_checkout_stats(codes, start_date, end_date):
    """
    從資料庫統計每組優惠碼的「開始結帳」與「完成購買」（不靠 GA4）：
    - 開始結帳：期間內用這組優惠碼建立的訂單（不論後來有沒有付款），與 GA4 begin_checkout 同一時機
    - 完成購買：其中付款狀態為已付款的訂單（已退款不算），營收為這些訂單的總金額
    GA4 只收得到瀏覽器送出的事件，被廣告攔截器擋掉、或不是走網站結帳流程的訂單都會漏算；
    這兩步改用資料庫才會跟 KOC 分潤、廠商帳務對得上。
    回傳 {優惠碼: {begin_checkout_events, begin_checkout_users, purchases, purchase_users, revenue}}
    """
    if not codes:
        return {}

    tz = timezone.get_current_timezone()
    start_dt = timezone.make_aware(datetime.combine(_resolve_ga4_date(start_date), time.min), tz)
    end_dt = timezone.make_aware(
        datetime.combine(_resolve_ga4_date(end_date) + timedelta(days=1), time.min), tz
    )

    stats = {}
    orders = Order.objects.filter(
        promotion_code__in=codes,
        created_at__gte=start_dt,
        created_at__lt=end_dt,
    ).values('promotion_code', 'user_id', 'payment_status', 'total_amount')

    for order in orders:
        row = stats.setdefault(order['promotion_code'], {
            'begin_checkout_events': 0,
            'checkout_users': set(),
            'purchases': 0,
            'purchase_user_set': set(),
            'revenue': 0.0,
        })
        row['begin_checkout_events'] += 1
        row['checkout_users'].add(order['user_id'])
        if order['payment_status'] in ('paid', 'completed'):
            row['purchases'] += 1
            row['purchase_user_set'].add(order['user_id'])
            row['revenue'] += float(order['total_amount'] or 0)

    return {
        code: {
            'begin_checkout_events': row['begin_checkout_events'],
            'begin_checkout_users': len(row['checkout_users']),
            'purchases': row['purchases'],
            'purchase_users': len(row['purchase_user_set']),
            'revenue': row['revenue'],
        }
        for code, row in stats.items()
    }


def _apply_db_checkout_stats(funnel, codes, db_stats):
    """用資料庫的結帳／購買數字覆蓋優惠碼漏斗，並重算總計與轉換率。套用次數仍來自 GA4。"""
    keys = ('begin_checkout_events', 'begin_checkout_users', 'purchases', 'purchase_users', 'revenue')
    rows_by_code = {row['code']: row for row in funnel.get('by_code', [])}
    by_code = []
    for code in codes:
        row = rows_by_code.get(code, {'code': code, 'promotion_uses': None})
        stat = db_stats.get(code, {})
        for key in keys:
            row[key] = stat.get(key, 0.0 if key == 'revenue' else 0)
        by_code.append(row)

    summary = funnel.setdefault('summary', {})
    for key in keys:
        summary[key] = sum(row[key] for row in by_code)
    checkout_users = summary['begin_checkout_users']
    summary['checkout_cvr'] = (
        min(summary['purchase_users'] / checkout_users, 1.0) if checkout_users else None
    )
    summary['abandonment_rate'] = (
        1 - summary['checkout_cvr'] if summary['checkout_cvr'] is not None else None
    )
    funnel['by_code'] = by_code


@api_view(["GET"])
@permission_classes([AllowAny])
def vendor_analytics_funnel(request):
    """
    廠商的 KOC 優惠碼電商漏斗。
    - 套用優惠碼次數、推廣連結漏斗：GA4 Data API
    - 開始結帳、完成購買、營收：資料庫（見 _db_coupon_checkout_stats）
    GA4 讀取失敗時仍回傳資料庫的數字，套用次數為 null，並附上 ga4_error。
    URL: GET /vendor/analytics/funnel?vendor_id=...&start_date=...&end_date=...

    只追蹤「KOC 優惠碼帶來的流量」：先查出這個廠商所有活動底下的優惠碼，
    再用優惠碼去 GA4 篩選 select_promotion / begin_checkout / purchase 事件。
    另外回傳 link：從推廣連結（/r/<優惠碼>）進站的漏斗，點擊數來自後端記錄。
    """
    from api.ga4_client import get_coupon_funnel, GA4NotConfigured, friendly_error

    vendor_id = request.GET.get("vendor_id")
    campaign_id = request.GET.get("campaign_id")
    start_date = request.GET.get("start_date") or "30daysAgo"
    end_date = request.GET.get("end_date") or "today"

    if not vendor_id:
        return Response({
            "success": False,
            "err": "vendor_id is required"
        }, status=status.HTTP_400_BAD_REQUEST)

    coupon_qs = CouponNew.objects.filter(
        kocmission__application__campaign__vendor_id=vendor_id
    )
    if campaign_id:
        coupon_qs = coupon_qs.filter(
            kocmission__application__campaign_id=campaign_id
        )
    codes = list(coupon_qs.values_list("promotion_code", flat=True))

    ga4_error = ""
    try:
        funnel = get_coupon_funnel(codes, start_date, end_date)
    except GA4NotConfigured as error:
        funnel, ga4_error = None, str(error)
    except Exception as error:
        funnel, ga4_error = None, friendly_error(error, "優惠碼")
    if funnel is None:
        # GA4 讀不到時，資料庫的結帳／購買數字照樣顯示，套用次數與推廣連結漏斗留空
        funnel = {"summary": {"promotion_uses": None}, "by_code": [], "link": None, "link_error": ga4_error}

    try:
        _apply_db_checkout_stats(funnel, codes, _db_coupon_checkout_stats(codes, start_date, end_date))
        _attach_link_clicks(funnel, coupon_qs, start_date, end_date)
    except Exception:
        return Response({
            "success": False,
            "err": internal_error_message("優惠碼成效讀取失敗")
        }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    return Response({
        "success": True,
        "err": "",
        "coupon_count": len(codes),
        "ga4_error": ga4_error,
        **funnel,
    }, status=status.HTTP_200_OK)