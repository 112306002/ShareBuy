import random, string
from django.contrib.auth.hashers import make_password, check_password
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework import status
from django.utils import timezone
from datetime import datetime, time, timedelta
from django.db import transaction
from django.db.models import Sum, Count, Min
from decimal import Decimal, ROUND_HALF_UP, InvalidOperation
from api.error_messages import internal_error_message, serializer_error_message
from api.r2_storage import upload_image_to_r2

from api.views.constants import (
    sync_expired_promoting_missions,
    restore_order_stock,
    resync_bundle_stock,
    SUBMISSION_REMINDER_DAYS,
    KOC_COMMISSION_RATE_PERCENT,
    KOC_COMMISSION_MIN_PERCENT,
    KOC_COMMISSION_MAX_PERCENT,
    KOC_COMMISSION_MAX_TIERS,
    KOC_COMMISSION_PLATFORM_BASE_PERCENT,
    VENDOR_SETTLEMENT_RATE_PERCENT,
)
from api.koc_commission import (
    CommissionSettingError,
    campaign_commission_summary,
    normalize_commission_setting,
)
from api.models import (
    Vendor, Product, Campaigns, CampaignProduct, Application, KOCMissionNew,
    Submissions, Order, OrderItem, CouponNew, Earnings, ChatRoom, Message,
    Address, User, ShipmentInfo, VendorEmailVerificationCode, VendorPasswordResetCode, VendorLoginHistory, ReturnRequest,
    VendorSettlement, VendorSettlementItem, VendorSettlementPayment,
    VendorReceivable, VendorReceivablePayout, VendorPayoutBatch, KocLinkClickDaily,
    VendorInvoice, ProductBundleItem, KOC,
)
from api.emails import (
    send_vendor_email_verification_email, send_invoice_notification_email,
    send_vendor_password_reset_email,
)
from api.notifications import create_notification
from payments.services import get_order_payment_status, is_payment_effectively_failed, pick_relevant_payment, mark_payment_refund_pending
from .platform import reverse_earning_and_vendor_income_for_return

from api.vendor_serializers import (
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


VENDOR_VERIFICATION_CODE_TTL_MINUTES = 10
VENDOR_PASSWORD_RESET_CODE_TTL_MINUTES = 10
VENDOR_PASSWORD_MIN_LENGTH = 8
# 每個廠商保留幾筆登入記錄、畫面上顯示幾筆（跟消費者/KOC 的登入記錄一致）
VENDOR_LOGIN_HISTORY_KEEP = 10
VENDOR_LOGIN_HISTORY_SHOWN = 5


def _generate_vendor_verification_code():
    return f"{random.randint(0, 999999):06d}"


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
                code=code,
                expires_at=timezone.now() + timedelta(minutes=VENDOR_VERIFICATION_CODE_TTL_MINUTES),
            )
            # 寄信失敗要讓整筆註冊一起 rollback，不然這個 email 會卡在
            # 「已被註冊但帳號永遠拿不到驗證碼」的死狀態
            send_vendor_email_verification_email(vendor, code)
    except Exception as email_error:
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
        vendor=vendor, code=code, is_used=False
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
        code=code,
        expires_at=timezone.now() + timedelta(minutes=VENDOR_VERIFICATION_CODE_TTL_MINUTES),
    )

    try:
        send_vendor_email_verification_email(vendor, code)
    except Exception as email_error:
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

    return Response({
        "success": True,
        "err": "",
        "vendor_id": vendor.vendor_id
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

    return Response({
        "success": True,
        "err": "",
        "password_updated_at": vendor.password_updated_at,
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
        code=code,
        expires_at=timezone.now() + timedelta(minutes=VENDOR_PASSWORD_RESET_CODE_TTL_MINUTES),
    )

    try:
        send_vendor_password_reset_email(vendor, code)
    except Exception:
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
        .filter(vendor=vendor, code=code, is_used=False)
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
            "bank_code": vendor.bank_code,
            "bank_account": vendor.bank_account,
            "bank_account_name": vendor.bank_account_name,
            "platform_fee_rate": str(VENDOR_SETTLEMENT_RATE_PERCENT),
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

    serializer.save()

    return Response({
        "success": True,
        "err": "",
        "vendor_id": vendor.vendor_id
    }, status=status.HTTP_200_OK)



def _vendor_product_create_impl(request):
    """
    新增商品
    URL: /vendor/product/create
    """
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

    product = serializer.save()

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

    serializer.save()

    # 單品庫存變了，用到它的組合可售組數也要跟著更新
    resync_bundle_stock(component_ids=[product.product_id])

    return Response({
        "success": True,
        "err": "",
        "product_id": product.product_id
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

    product.status = new_status
    product.save()

    # 組成商品下架時，用到它的組合可售組數會變 0；重新上架再算回來
    if not product.is_bundle:
        resync_bundle_stock(component_ids=[product.product_id])

    return Response({
        "success": True,
        "err": "",
        "product_id": product.product_id,
        "status": product.status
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

    product_list = []

    for product in products:
        sold_info = sold_map.get(
            product.product_id,
            {"quantity_sold": 0, "total_sales": 0}
        )

        product_list.append({
            "product_id": product.product_id,
            "product_name": product.product_name,
            "description": product.description,
            "image_url": product.image_url,
            "price": product.price,
            "discounted_price": product.discounted_price,
            "stock": product.stock,
            "quantity_sold": sold_info["quantity_sold"],
            "total_sales": int(sold_info["total_sales"]),
            "is_promoting": product.product_id in promoting_product_ids,
            "bound_campaigns": bound_campaign_map.get(product.product_id, []),
            "is_bundle": product.is_bundle,
            "category": product.category,
            "status": product.status,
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
    """活動精靈裡改了既有商品 / 組合的商品簡介時，寫回 Product.description（商城商品頁同一份）"""
    description = data.get("product_description")

    if description is None:
        return

    description = description.strip()

    if description != (product.description or ""):
        product.description = description
        product.save(update_fields=["description"])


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
# Vendor 任務 / Campaign 管理
# ──────────────────────────────────────────────


def _commission_setting_from_request(data):
    """
    從建立／編輯活動的請求整理出分潤設定，回傳 (commission_mode, commission_tiers)。
    沒帶 commission_mode 是舊的呼叫方式，當成固定分潤（固定制一律是平台基本分潤率 3%）。
    設定不合規定時丟 CommissionSettingError（訊息可直接顯示給廠商）。
    """
    mode = data.get("commission_mode") or "fixed"
    return normalize_commission_setting(
        mode, rate=data.get("koc_commission_rate"), tiers=data.get("commission_tiers")
    )


def _commission_base_rate(commission_tiers):
    """第一層的分潤率，寫進 CampaignProduct.koc_commission_rate 給舊畫面顯示用。"""
    return Decimal(str(commission_tiers[0][1]))


def _vendor_campaign_create_impl(request):
    """
    建立任務。

    商品來源二選一：
    1. 傳 product_id：綁定廠商既有商品
    2. 傳 product：建立新商品並綁定
    """
    serializer = VendorCampaignCreateSerializer(
        data=request.data
    )

    if not serializer.is_valid():
        return Response({
            "success": False,
            "err": serializer_error_message(serializer.errors)
        }, status=status.HTTP_400_BAD_REQUEST)

    data = serializer.validated_data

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

    try:
        commission_mode, commission_tiers = _commission_setting_from_request(data)
    except CommissionSettingError as error:
        return Response({
            "success": False,
            "err": str(error)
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
    if data["discount_value"] <= 0:
        return Response({
            "success": False,
            "err": {
                "discount_value": "折扣數必須大於 0"
            }
        }, status=status.HTTP_400_BAD_REQUEST)

    if (
        data["discount_type"] == "fixed"
        and data["discount_value"] > product_price
    ):
        return Response({
            "success": False,
            "err": {
                "discount_value": "直接折價金額不能高於商品原價"
            }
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

            campaign = Campaigns.objects.create(
                vendor=vendor,
                commission_mode=commission_mode,
                commission_tiers=commission_tiers,
                name=data["name"],
                description=data.get("description", ""),
                promo_copy=(data.get("promo_copy") or "").strip(),
                budget=data["budget"],
                reward_type=data.get(
                    "reward_type",
                    "commission"
                ),
                promo_days=data["promo_days"],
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
def vendor_campaign_create(request):
    return _vendor_campaign_create_impl(request)


def _vendor_campaign_update_impl(request):
    """
    修改任務。

    商品來源二選一：
    1. product_id：綁定既有商品
    2. product：建立新商品並重新綁定
    """
    serializer = VendorCampaignUpdateSerializer(
        data=request.data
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

    # 分潤設定：已經有 KOC 接案（建立了任務）就鎖定，KOC 是看到這個條件才接案的，不能中途改。
    # 沒帶 commission_mode（舊的呼叫方式、或前端因為鎖定而不送）就維持原本的設定。
    commission_locked = KOCMissionNew.objects.filter(
        application__campaign=campaign
    ).exists()
    new_commission = None

    if data.get("commission_mode"):
        try:
            requested_commission = _commission_setting_from_request(data)
        except CommissionSettingError as error:
            return Response({
                "success": False,
                "err": str(error)
            }, status=status.HTTP_400_BAD_REQUEST)

        current_commission = (campaign.commission_mode, campaign.commission_tiers)
        if requested_commission != current_commission:
            if commission_locked:
                return Response({
                    "success": False,
                    "err": "此活動已有 KOC 接案，分潤設定無法再修改"
                }, status=status.HTTP_400_BAD_REQUEST)
            new_commission = requested_commission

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


    if data["discount_value"] <= 0:
        return Response({
            "success": False,
            "err": {
                "discount_value": "折扣數必須大於 0"
            }
        }, status=status.HTTP_400_BAD_REQUEST)

    if (
        data["discount_type"] == "fixed"
        and data["discount_value"] > product_price
    ):
        return Response({
            "success": False,
            "err": {
                "discount_value": "直接折價金額不能高於商品原價"
            }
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

            campaign.name = data["name"]
            campaign.description = data.get(
                "description",
                ""
            )
            campaign.promo_copy = (data.get("promo_copy") or "").strip()
            campaign.budget = data["budget"]
            campaign.reward_type = data.get(
                "reward_type",
                "commission"
            )
            campaign.promo_days = data["promo_days"]
            campaign.start_date = start_datetime
            campaign.end_date = end_datetime
            campaign.status = data["status"]
            if new_commission:
                campaign.commission_mode, campaign.commission_tiers = new_commission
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
def vendor_campaign_update(request):
    return _vendor_campaign_update_impl(request)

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

    if campaign.status != "draft":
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
            "budget": str(campaign.budget),
            "reward_type": campaign.reward_type,
            "promo_days": campaign.promo_days,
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
            "approved_count": approved_count_by_campaign.get(
                campaign.campaign_id, 0
            ),
        })

    return Response({
        "success": True,
        "err": "",
        "campaigns": campaign_list,
        # 廠商設定分潤時的限制（建立活動的表單用）
        "commission_limits": {
            "min_rate": KOC_COMMISSION_MIN_PERCENT,
            "max_rate": KOC_COMMISSION_MAX_PERCENT,
            "max_tiers": KOC_COMMISSION_MAX_TIERS,
            # 平台負擔的基本分潤（%）；超過的部分是廠商加碼，併入月結單
            "platform_base_rate": KOC_COMMISSION_PLATFORM_BASE_PERCENT,
            "service_fee_rate": VENDOR_SETTLEMENT_RATE_PERCENT,
        },
    }, status=status.HTTP_200_OK)


@api_view(["GET"])
@permission_classes([AllowAny])
def vendor_campaign_getlist(request):
    return _vendor_campaign_getlist_impl(request)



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

    # 平均一次接案賣出多少：只算這個 KOC 已完成的任務
    # （stage 為 promoting 或 completed），用任務綁定的優惠碼
    # 查出對應訂單，加總訂單金額後除以已完成任務數。
    koc_ids = {a.koc_id for a in applications if a.koc_id}
    completed_count_by_koc = {}
    koc_by_completed_mission = {}
    for kocmission_id, koc_id in (
        KOCMissionNew.objects
        .filter(koc_id__in=koc_ids, stage__in=["promoting", "completed"])
        .values_list("kocmission_id", "koc_id")
    ):
        koc_by_completed_mission[kocmission_id] = koc_id
        completed_count_by_koc[koc_id] = completed_count_by_koc.get(koc_id, 0) + 1

    promo_codes_by_koc = {}
    for kocmission_id, promotion_code in (
        CouponNew.objects
        .filter(kocmission_id__in=list(koc_by_completed_mission))
        .values_list("kocmission_id", "promotion_code")
    ):
        promo_codes_by_koc.setdefault(
            koc_by_completed_mission[kocmission_id], set()
        ).add(promotion_code)

    all_promo_codes = set().union(*promo_codes_by_koc.values()) if promo_codes_by_koc else set()
    sales_by_promo_code = {
        row["promotion_code"]: row["total"] or 0
        for row in (
            Order.objects
            .filter(promotion_code__in=all_promo_codes)
            .values("promotion_code")
            .annotate(total=Sum("total_amount"))
        )
    } if all_promo_codes else {}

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

        koc_avg_sales_amount = None
        completed_count = completed_count_by_koc.get(application.koc_id, 0)
        if completed_count > 0:
            total_sales = sum(
                sales_by_promo_code.get(code, 0)
                for code in promo_codes_by_koc.get(application.koc_id, ())
            )
            koc_avg_sales_amount = float(total_sales) / completed_count

        application_list.append({
            "application_id": application.application_id,
            "koc_id": application.koc_id,
            "koc_name": koc_name,
            "koc_violation_count": koc_violation_count,
            "koc_avg_sales_amount": koc_avg_sales_amount,
            "campaign_id": str(
                application.campaign.campaign_id
            ),
            "campaign_name": application.campaign.name,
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
def vendor_application_getlist(request):
    return _vendor_application_getlist_impl(request)

# 審核頁「接案紀錄」最多列出幾筆過往任務
KOC_HISTORY_MISSION_LIMIT = 30


def _mission_outcome(mission):
    """把任務的 stage / end_reason 轉成審核頁看的結果：進行中、已完成、KOC 取消、逾期未完成、平台終止。"""
    if mission.stage != "completed":
        return "ongoing"
    return {
        "cancelled": "cancelled",
        "expired": "expired",
        "admin_closed": "admin_closed",
    }.get(mission.end_reason, "completed")


def _vendor_koc_history_impl(request):
    """
    廠商審核接案申請時查看 KOC 的過往接案紀錄：違規次數、成效（平均一次接案賣出多少）、每次任務的結果。
    URL: /vendor/koc/history?vendor_id=&koc_id=

    只有收過這位 KOC 申請的廠商可以查看。別家廠商的活動不顯示活動名稱（只顯示「其他廠商的活動」），
    成效數字則照實顯示，讓廠商判斷這位 KOC 的帶貨能力。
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

    # 每個任務的成效：用任務綁定的優惠碼查出訂單數與銷售額（一次撈完再對照）
    code_by_mission = {}
    for kocmission_id, promotion_code in (
        CouponNew.objects
        .filter(kocmission_id__in=[m.kocmission_id for m in missions])
        .order_by("coupon_id")
        .values_list("kocmission_id", "promotion_code")
    ):
        code_by_mission.setdefault(kocmission_id, promotion_code)

    sales_by_code = {
        row["promotion_code"]: row
        for row in (
            Order.objects
            .filter(promotion_code__in=set(code_by_mission.values()))
            .values("promotion_code")
            .annotate(orders=Count("pk"), total=Sum("total_amount"))
        )
    } if code_by_mission else {}

    outcome_counts = {"ongoing": 0, "completed": 0, "cancelled": 0, "expired": 0, "admin_closed": 0}
    total_orders = 0
    total_sales = 0.0
    # 平均一次接案賣出多少：只算真的有進入推廣的任務（promoting 或 completed），
    # 跟審核列表上「平均接案銷售額」同一個算法
    promoted_count = 0
    promoted_sales = 0.0
    mission_rows = []

    for mission in missions:
        campaign = mission.application.campaign
        outcome = _mission_outcome(mission)
        outcome_counts[outcome] += 1

        sales = sales_by_code.get(code_by_mission.get(mission.kocmission_id)) or {}
        orders = sales.get("orders") or 0
        amount = float(sales.get("total") or 0)
        total_orders += orders
        total_sales += amount
        if mission.stage in ("promoting", "completed"):
            promoted_count += 1
            promoted_sales += amount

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
                "orders": orders,
                "sales_amount": amount,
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
            "violation_count": koc.total_violation_count,
            "missed_publishing_count": sum(1 for m in missions if m.missed_publishing_deadline),
            "total_orders": total_orders,
            "total_sales_amount": total_sales,
            "avg_sales_amount": (promoted_sales / promoted_count) if promoted_count else None,
        },
        "missions": mission_rows,
        "missions_truncated": len(missions) > KOC_HISTORY_MISSION_LIMIT,
    }, status=status.HTTP_200_OK)


@api_view(["GET"])
@permission_classes([AllowAny])
def vendor_koc_history(request):
    return _vendor_koc_history_impl(request)


# 產生優惠碼
def generate_promotion_code(koc_id):
    while True:
        random_part = ''.join(
            random.choices(string.digits, k=3)
        )
        code = f"{koc_id}-{random_part}"

        if not CouponNew.objects.filter(promotion_code=code).exists():
            return code


def _vendor_application_review_impl(request):
    """
    廠商審核 KOC 接案申請
    URL: /vendor/application/review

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
    created_chatroom = None

    mission_created = False
    coupon_created = False
    chatroom_created = False

    try:
        with transaction.atomic():
            # 更新接案申請狀態
            application.status = review_result
            update_fields = ["status"]

            if review_result == "rejected":
                application.reject_reason = reject_reason or ""
                update_fields.append("reject_reason")

            application.save(update_fields=update_fields)

            if review_result == "approved":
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
                        application.koc_id
                    )

                    coupon = CouponNew.objects.create(
                        kocmission=mission,
                        promotion_code=promotion_code,
                        status="active",
                        usage_count=0,
                    )

                    coupon_created = True

                # 一個 KOC 任務只能有一個聊天室
                chatroom, chatroom_created = (
                    ChatRoom.objects.get_or_create(
                        kocmission=mission
                    )
                )

                created_mission = mission
                created_coupon = coupon
                created_chatroom = chatroom

    except Exception:
        return Response({
            "success": False,
            "err": internal_error_message("申請審核失敗")
        }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    if application.koc:
        create_notification(
            user=application.koc.user,
            category="koc",
            title="接案申請已通過" if review_result == "approved" else "接案申請被拒絕",
            body=(
                f"您申請的案件「{application.campaign.name}」已通過審核，可以開始接案囉！"
                if review_result == "approved"
                else f"您申請的案件「{application.campaign.name}」很可惜未通過審核。"
            ),
            reference_type="koc_home",
        )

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

        "room_id": (
            created_chatroom.room_id
            if created_chatroom
            else None
        ),
        "chatroom_created": chatroom_created,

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

    order_items = list(
        OrderItem.objects.filter(
            product__vendor_id=vendor_id
        ).select_related("order", "product")
    )

    order_ids = {
        item.order_id
        for item in order_items
    }

    # 付款失敗（或形同失敗）的訂單不該出現在廠商的訂單管理裡，
    # 跟消費者「我的訂單」用同一套判斷（is_payment_effectively_failed）。
    orders_with_transactions = Order.objects.filter(
        order_id__in=order_ids
    ).prefetch_related("payment_transactions")

    failed_order_ids = set()
    for order in orders_with_transactions:
        payment_tx = pick_relevant_payment(order.payment_transactions.all())
        if payment_tx and is_payment_effectively_failed(payment_tx):
            failed_order_ids.add(order.order_id)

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
                "promotion_code": order.promotion_code,
                "total_amount": str(order.total_amount),
                "order_status": order.order_status,
                "payment_status": order.payment_status,
                "shipping_status": order.shipping_status,
                "cancel_reason": order.cancel_reason,
                "invoice_number": order.invoice_number,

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

        order_map[order.order_id]["items"].append({
            "order_item_id": str(item.order_item_id),
            "product_id": item.product.product_id,
            "product_name": item.product.product_name,
            "quantity": item.quantity,
            "unit_price": str(item.unit_price),
            "subtotal": str(item.subtotal),
            "apply_status": item.apply_status,
            "is_bundle": item.product.is_bundle,
            "bundle_items": _order_item_bundle_contents(item, bundle_map),
        })

    return Response({
        "success": True,
        "err": "",
        "orders": list(order_map.values())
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

    items = []

    for item in order_items:
        items.append({
            "order_item_id": str(item.order_item_id),
            "product_id": item.product.product_id,
            "product_name": item.product.product_name,
            "quantity": item.quantity,
            "unit_price": str(item.unit_price),
            "subtotal": str(item.subtotal),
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
    if payment_tx:
        payment_data = {
            "payment_id": payment_tx.payment_transaction_id,
            "payment_method": "信用卡",
            "payment_status": payment_tx.status,
            "transaction_id": payment_tx.ecpay_trade_no,
            "promotion_code": order.promotion_code,
        }
    else:
        payment_data = {
            "payment_id": None,
            "payment_method": None,
            "payment_status": order.payment_status,
            "transaction_id": None,
            "promotion_code": order.promotion_code,
        }

    return Response({
        "success": True,
        "err": "",
        "order": {
            "order_id": str(order.order_id),
            "user_id": order.user_id,
            "guest_id": order.guest_id,
            "promotion_code": order.promotion_code,
            "total_amount": str(order.total_amount),
            "order_status": order.order_status,
            "payment_status": order.payment_status,
            "shipping_status": order.shipping_status,
            "cancel_reason": order.cancel_reason,
            "address_id": order.address_id,
            "invoice_number": order.invoice_number,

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
            "payment": payment_data
        }
    }, status=status.HTTP_200_OK)



@api_view(["POST"])
@permission_classes([AllowAny])
def vendor_order_update_shipping(request):
    vendor_id = request.data.get("vendor_id")
    order_id = request.data.get("order_id")
    shipping_status = request.data.get("shipping_status")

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

    if not shipping_status:
        return Response({
            "success": False,
            "err": "shipping_status is required"
        }, status=status.HTTP_400_BAD_REQUEST)

    valid_status = [
        "unshipped",
        "preparing",
        "shipped",
        "delivered",
        "cancelled"
    ]

    if shipping_status not in valid_status:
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

    with transaction.atomic():
        order.shipping_status = shipping_status

        update_fields = ["shipping_status"]

        # 第一次轉成 delivered 才寫入 delivered_at，這是廠商鑑賞期結算的起算點，
        # 不能因為之後又被重複呼叫同一個狀態而被覆蓋掉。
        if shipping_status == "delivered" and not order.delivered_at:
            order.delivered_at = timezone.now()
            update_fields.append("delivered_at")

        order.save(update_fields=update_fields)

        shipment = ShipmentInfo.objects.filter(
            order=order
        ).first()

        if shipment:
            shipment.shipping_status = shipment_status_map[
                shipping_status
            ]
            shipment.save(
                update_fields=[
                    "shipping_status",
                    "updated_at"
                ]
            )

    shipping_status_labels = {
        "preparing": "備貨中",
        "shipped": "已出貨",
        "delivered": "已送達",
    }
    if shipping_status in shipping_status_labels:
        create_notification(
            user=order.user,
            category="order",
            title=f"訂單{shipping_status_labels[shipping_status]}",
            body=f"您的訂單出貨狀態已更新為「{shipping_status_labels[shipping_status]}」。",
            reference_type="order",
            reference_id=order.order_id,
        )

    return Response({
        "success": True,
        "err": "",
        "order_id": str(order.order_id),
        "shipping_status": order.shipping_status,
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
            'vendor_dispute_deadline': r.vendor_dispute_deadline,
            'packing_proof_urls': r.packing_proof_urls,
        })

    return Response(result, status=status.HTTP_200_OK)


@api_view(['POST'])
@permission_classes([AllowAny])
def vendor_return_review(request):
    vendor_id = request.data.get('vendor_id')
    return_id = request.data.get('return_id')
    action = request.data.get('action')
    vendor_note = (
        request.data.get('vendor_note')
        or ''
    ).strip()

    if (
        not vendor_id
        or not return_id
        or action not in (
            'approve',
            'reject',
        )
    ):
        return Response(
            {
                'success': False,
                'err': (
                    'vendor_id、return_id 為必填，'
                    'action 必須是 approve 或 reject'
                )
            },
            status=status.HTTP_400_BAD_REQUEST
        )

    # 拒絕退貨時一定要留下理由
    if (
        action == 'reject'
        and not vendor_note
    ):
        return Response(
            {
                'success': False,
                'err': '拒絕退貨時必須填寫拒絕理由'
            },
            status=status.HTTP_400_BAD_REQUEST
        )

    return_request, err = (
        _get_return_request_for_vendor(
            return_id,
            vendor_id
        )
    )

    if err:
        return err

    if (
        return_request.status
        != 'requested'
    ):
        return Response(
            {
                'success': False,
                'err': (
                    '此退貨申請目前狀態是'
                    f'「{return_request.status}」，'
                    '不是申請中，無法審核'
                )
            },
            status=status.HTTP_400_BAD_REQUEST
        )

    if action == 'approve':
        return_request.status = (
            'approved'
        )

        return_request.approved_at = (
            timezone.now()
        )

        return_request.rejected_at = None

    else:
        return_request.status = (
            'rejected'
        )

        return_request.rejected_at = (
            timezone.now()
        )

        return_request.approved_at = None

    return_request.vendor_note = (
        vendor_note
    )

    return_request.save(
        update_fields=[
            'status',
            'approved_at',
            'rejected_at',
            'vendor_note',
        ]
    )

    return Response(
        {
            'success': True,
            'err': '',
            'return_id': str(
                return_request.return_id
            ),
            'status':
                return_request.status,
            'vendor_note':
                return_request.vendor_note,
        },
        status=status.HTTP_200_OK
    )


@api_view(["POST"])
@permission_classes([AllowAny])
def vendor_return_confirm_received(request):
    """廠商確認收到消費者退回的商品，退款流程的下一步。"""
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

    if return_request.status not in ("approved", "returning"):
        return Response(
            {"success": False, "err": f"此退貨申請目前狀態是「{return_request.status}」，尚未到可確認收貨的階段"},
            status=status.HTTP_400_BAD_REQUEST
        )

    now = timezone.now()
    return_request.status = "received"
    return_request.returned_at = now
    # 廠商從現在起 48 小時內，如果認為商品有問題，要提出爭議佐證；逾期視為放棄，
    # 交由平台端（或排程）依原流程走退款。
    return_request.vendor_dispute_deadline = now + timedelta(hours=48)
    return_request.save(update_fields=["status", "returned_at", "vendor_dispute_deadline"])

    return Response({
        "success": True,
        "err": "",
        "return_id": str(return_request.return_id),
        "status": return_request.status,
        "vendor_dispute_deadline": return_request.vendor_dispute_deadline,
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
            "err": "此訂單目前沒有待審核的取消申請"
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
    """
    執行整張訂單全額退款的「平台內部帳務」處理。

    第一版規則：
    - 只支援整張訂單全額退款
    - 退款金額固定等於 ReturnRequest.requested_amount / Order.total_amount
    - 不接受前端傳 refunded_amount 改變退款金額
    - 內部帳務收回成功後，才把 ReturnRequest 標記為 refunded

    目前仍不會自動呼叫綠界退款 API；ecpay_refund_trade_no 僅用來記錄
    外部退款完成後取得的交易識別資料。
    """
    vendor_id = request.data.get("vendor_id")
    return_id = request.data.get("return_id")
    ecpay_refund_trade_no = request.data.get("ecpay_refund_trade_no", "")

    if not vendor_id or not return_id:
        return Response(
            {"success": False, "err": "vendor_id、return_id 為必填"},
            status=status.HTTP_400_BAD_REQUEST
        )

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
                return Response(
                    {"success": False, "err": "找不到此退貨申請"},
                    status=status.HTTP_404_NOT_FOUND
                )

            # 同一個 transaction 內重新做廠商歸屬檢查，避免並發下資料被改動。
            vendor_ids = set(
                OrderItem.objects.filter(order=return_request.order)
                .values_list('product__vendor_id', flat=True)
            )
            if len(vendor_ids) != 1:
                return Response(
                    {
                        "success": False,
                        "err": "目前整張訂單退款僅支援單一廠商訂單；此訂單包含多個廠商商品"
                    },
                    status=status.HTTP_400_BAD_REQUEST
                )
            if str(next(iter(vendor_ids), '')) != str(vendor_id):
                return Response(
                    {"success": False, "err": "此退貨申請不屬於這個廠商"},
                    status=status.HTTP_403_FORBIDDEN
                )

            if return_request.status not in ("approved", "returning", "received"):
                return Response(
                    {"success": False, "err": f"此退貨申請目前狀態是「{return_request.status}」，尚未到可退款的階段"},
                    status=status.HTTP_400_BAD_REQUEST
                )

            order_total = Decimal(str(return_request.order.total_amount))
            requested_total = Decimal(str(return_request.requested_amount))

            if order_total <= 0:
                return Response(
                    {"success": False, "err": "訂單總金額異常，無法退款"},
                    status=status.HTTP_400_BAD_REQUEST
                )

            # 第一版只支援整張訂單全額退款。若遇到舊資料 requested_amount
            # 不是整張訂單金額，直接拒絕，避免用舊的部分退款資料誤扣帳。
            if requested_total != order_total:
                return Response(
                    {
                        "success": False,
                        "err": "目前只支援整張訂單全額退款，此退貨申請金額與訂單總金額不一致"
                    },
                    status=status.HTTP_400_BAD_REQUEST
                )

            return_request.refunded_amount = order_total
            return_request.ecpay_refund_trade_no = ecpay_refund_trade_no
            return_request.status = "refunding"
            return_request.save(
                update_fields=["refunded_amount", "ecpay_refund_trade_no", "status"]
            )

            reversal_result = reverse_earning_and_vendor_income_for_return(return_request)
            if not reversal_result.get("success"):
                # 丟 exception 讓 transaction.atomic rollback：refunding、refunded_amount、
                # 錢包與 Transactions 都一起回到執行退款前的狀態。
                raise ValueError(
                    reversal_result.get("message") or "退款帳務處理失敗"
                )

            return_request.status = "refunded"
            return_request.refunded_at = timezone.now()
            return_request.save(update_fields=["status", "refunded_at"])

        return Response({
            "success": True,
            "err": "",
            "return_id": str(return_request.return_id),
            "status": return_request.status,
            "refund_scope": "full_order",
            "refunded_amount": str(return_request.refunded_amount),
            "reversal": reversal_result,
        }, status=status.HTTP_200_OK)

    except ValueError as error:
        return Response(
            {"success": False, "err": str(error)},
            status=status.HTTP_400_BAD_REQUEST
        )
    except Exception:
        return Response(
            {"success": False, "err": internal_error_message("退款帳務處理失敗")},
            status=status.HTTP_500_INTERNAL_SERVER_ERROR
        )


@api_view(["POST"])
@permission_classes([AllowAny])
def vendor_return_raise_dispute(request):
    """
    廠商確認收到退貨商品後，如果認為商品有問題（故意寄壞的、缺配件等），
    要在 vendor_dispute_deadline（收貨後 48 小時）之前提出爭議，
    附上照片佐證（1~5 張）和文字描述，交由平台端判定。
    """
    vendor_id = request.data.get("vendor_id")
    return_id = request.data.get("return_id")
    photo_urls = request.data.get("photo_urls", [])
    description = request.data.get("description", "")

    if not vendor_id or not return_id:
        return Response(
            {"success": False, "err": "vendor_id、return_id 為必填"},
            status=status.HTTP_400_BAD_REQUEST
        )

    if not description or not description.strip():
        return Response(
            {"success": False, "err": "description 為必填，請說明商品問題"},
            status=status.HTTP_400_BAD_REQUEST
        )

    if not isinstance(photo_urls, list) or not (1 <= len(photo_urls) <= 5):
        return Response(
            {"success": False, "err": "photo_urls 需為 1~5 張照片的網址陣列"},
            status=status.HTTP_400_BAD_REQUEST
        )

    return_request, err = _get_return_request_for_vendor(return_id, vendor_id)
    if err:
        return err

    if return_request.status != "received":
        return Response(
            {"success": False, "err": f"此退貨申請目前狀態是「{return_request.status}」，只有已收貨的申請能提出爭議"},
            status=status.HTTP_400_BAD_REQUEST
        )

    if not return_request.vendor_dispute_deadline or timezone.now() > return_request.vendor_dispute_deadline:
        return Response(
            {"success": False, "err": "爭議提出期限（收貨後 48 小時）已過，無法再提出爭議"},
            status=status.HTTP_400_BAD_REQUEST
        )

    return_request.status = "disputed"
    return_request.vendor_dispute_photo_urls = photo_urls
    return_request.vendor_dispute_description = description.strip()
    return_request.save(update_fields=[
        "status", "vendor_dispute_photo_urls", "vendor_dispute_description"
    ])

    return Response({
        "success": True,
        "err": "",
        "return_id": str(return_request.return_id),
        "status": return_request.status,
    }, status=status.HTTP_200_OK)


@api_view(["POST"])
@permission_classes([AllowAny])
def vendor_order_upload_invoice(request):
    """
    廠商自行用綠界（或其他系統）開立發票後，回填發票號碼給平台。
    平台收到後存進 Order，並寄信通知消費者；平台本身不代開發票，
    不需要碰廠商的金流帳密。
    URL: /vendor/order/uploadInvoice
    """
    vendor_id = request.data.get("vendor_id")
    order_id = request.data.get("order_id")
    invoice_number = request.data.get("invoice_number")

    if not vendor_id or not order_id or not invoice_number:
        return Response({
            "success": False,
            "err": "vendor_id、order_id、invoice_number 為必填"
        }, status=status.HTTP_400_BAD_REQUEST)

    try:
        order = Order.objects.select_related("user").get(order_id=order_id)
    except Order.DoesNotExist:
        return Response({
            "success": False,
            "err": "找不到對應的訂單"
        }, status=status.HTTP_404_NOT_FOUND)

    order.invoice_number = invoice_number
    order.invoice_uploaded_at = timezone.now()
    order.save(update_fields=["invoice_number", "invoice_uploaded_at"])

    try:
        send_invoice_notification_email(order)
    except Exception as e:
        print(f"發票通知信寄送失敗（order_id={order_id}）: {e}")

    create_notification(
        user=order.user,
        category="order",
        title="發票已開立",
        body=f"您的訂單發票號碼為 {invoice_number}。",
        reference_type="order",
        reference_id=order.order_id,
    )

    return Response({
        "success": True,
        "err": "",
        "order_id": str(order.order_id),
        "invoice_number": order.invoice_number
    }, status=status.HTTP_200_OK)


@api_view(["POST"])
@permission_classes([AllowAny])
def vendor_report_settlement_payment(request):
    """
    廠商回報已經把服務費結算款匯給平台（金額＋匯款帳號後5碼＋匯款日期）。
    建立一筆 status='pending' 的 VendorSettlementPayment，平台本身不會自動
    更新結算單狀態，要等後台 confirm（見 admin_confirm_vendor_settlement_remittance）
    確認收到款項後才真的生效、並視情況開立發票。
    URL: /vendor/settlement/payment/report
    """
    vendor_id = request.data.get("vendor_id")
    settlement_id = request.data.get("settlement_id")
    amount = request.data.get("amount")
    account_last5 = (request.data.get("account_last5") or "").strip()
    transfer_date = request.data.get("transfer_date")

    if not vendor_id or not settlement_id or not amount or not account_last5 or not transfer_date:
        return Response({
            "success": False,
            "err": "vendor_id、settlement_id、amount、account_last5、transfer_date 為必填"
        }, status=status.HTTP_400_BAD_REQUEST)

    try:
        settlement = VendorSettlement.objects.get(settlement_id=settlement_id)
    except VendorSettlement.DoesNotExist:
        return Response({
            "success": False,
            "err": "找不到對應的結算單"
        }, status=status.HTTP_404_NOT_FOUND)

    if str(settlement.vendor_id) != str(vendor_id):
        return Response({
            "success": False,
            "err": "這張結算單不屬於這個廠商"
        }, status=status.HTTP_403_FORBIDDEN)

    if settlement.status not in ("awaiting_payment", "partially_paid", "overdue"):
        return Response({
            "success": False,
            "err": f"這張結算單目前狀態是「{settlement.get_status_display()}」，不能回報匯款"
        }, status=status.HTTP_400_BAD_REQUEST)

    if VendorSettlementPayment.objects.filter(settlement=settlement, status="pending").exists():
        return Response({
            "success": False,
            "err": "已經有一筆匯款回報正在等待平台確認，請勿重複送出"
        }, status=status.HTTP_400_BAD_REQUEST)

    try:
        amount = Decimal(str(amount))
    except InvalidOperation:
        return Response({
            "success": False,
            "err": "amount 必須是數字"
        }, status=status.HTTP_400_BAD_REQUEST)

    try:
        transfer_date_parsed = datetime.strptime(str(transfer_date), "%Y-%m-%d").date()
    except ValueError:
        return Response({
            "success": False,
            "err": "transfer_date 格式錯誤，需為 YYYY-MM-DD"
        }, status=status.HTTP_400_BAD_REQUEST)

    # paid_at 是 DateTimeField，廠商只填日期沒填時間，補成當天開始（午夜）並
    # 轉成有時區資訊的 datetime，避免 Django 丟 naive datetime 的警告。
    paid_at = timezone.make_aware(datetime.combine(transfer_date_parsed, time.min))

    payment = VendorSettlementPayment.objects.create(
        settlement=settlement,
        amount=amount,
        payment_method="bank_transfer",
        reference_no=account_last5,
        status="pending",
        paid_at=paid_at,
    )

    return Response({
        "success": True,
        "err": "",
        "payment_id": payment.payment_id,
        "settlement_id": settlement.settlement_id,
        "status": payment.status,
    }, status=status.HTTP_200_OK)


@api_view(["GET"])
@permission_classes([AllowAny])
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
    vendor_id = request.data.get("vendor_id")
    coupon_id = request.data.get("coupon_id")
    coupon_status = request.data.get("status")

    if not vendor_id:
        return Response({
            "success": False,
            "err": "vendor_id is required"
        }, status=status.HTTP_400_BAD_REQUEST)

    if not coupon_id:
        return Response({
            "success": False,
            "err": "coupon_id is required"
        }, status=status.HTTP_400_BAD_REQUEST)

    if not coupon_status:
        return Response({
            "success": False,
            "err": "status is required"
        }, status=status.HTTP_400_BAD_REQUEST)

    valid_status = ["active", "inactive", "expired", "disabled"]

    if coupon_status not in valid_status:
        return Response({
            "success": False,
            "err": "Invalid status"
        }, status=status.HTTP_400_BAD_REQUEST)

    try:
        coupon = CouponNew.objects.select_related(
            "kocmission__application__campaign"
        ).get(coupon_id=coupon_id)
    except CouponNew.DoesNotExist:
        return Response({
            "success": False,
            "err": "Coupon not found"
        }, status=status.HTTP_404_NOT_FOUND)

    campaign = coupon.kocmission.application.campaign

    if str(campaign.vendor_id) != str(vendor_id):
        return Response({
            "success": False,
            "err": "This coupon does not belong to this vendor"
        }, status=status.HTTP_403_FORBIDDEN)

    # 只有「啟用中」的優惠碼才能被停用；尚未啟用/已過期/已停用
    # 都不該再被改成 disabled，避免狀態轉換不合理
    if coupon_status == "disabled" and coupon.status != "active":
        return Response({
            "success": False,
            "err": f"Cannot disable a coupon with status '{coupon.status}'"
        }, status=status.HTTP_400_BAD_REQUEST)

    coupon.status = coupon_status
    coupon.save()

    return Response({
        "success": True,
        "err": "",
        "coupon_id": coupon.coupon_id,
        "promotion_code": coupon.promotion_code,
        "status": coupon.status
    }, status=status.HTTP_200_OK)

# ==============================================================================
# KOC 合作成效：總帶貨 GMV / 淨營業額 / ROAS
#
# 歸屬規則跟 KOC 端爆款榜（koc_insights.py）一致：Order.promotion_code 對到
# 這個廠商活動的 CouponNew，且只算該活動 CampaignProduct 裡、屬於這個廠商的商品。
#
# - GMV：曾經付款成功的訂單（paid / completed / refunded），含之後被取消或退款的部分
# - 淨營業額：GMV 扣掉已取消（order_status='cancelled'）與已退款
#   （payment_status='refunded' 或有 status='refunded' 的 ReturnRequest）的訂單
# - 分潤：Earnings 排除 status='cancelled'（退款被收回的分潤不算成本）
# - 平台費：淨營業額 × 系統固定 Vendor 結算費率 15%
# - KOC 分潤屬於平台從這 15% 中支付的成本，不再額外加到 Vendor 成本
# - ROAS：淨營業額 ÷ 平台結算費；分母為 0 時回傳 None，前端顯示「—」
# ==============================================================================
KOC_GMV_PAYMENT_STATUSES = ["paid", "completed", "refunded"]


def _vendor_koc_performance(vendor_id):
    vendor = Vendor.objects.filter(vendor_id=vendor_id).first()
    fee_rate = Decimal(str(VENDOR_SETTLEMENT_RATE_PERCENT)) if vendor else Decimal("0")

    coupon_rows = CouponNew.objects.filter(
        kocmission__application__campaign__vendor_id=vendor_id
    ).values_list(
        "promotion_code",
        "kocmission__application__campaign_id",
    )
    code_campaign = {code: cid for code, cid in coupon_rows}

    campaign_names = dict(
        Campaigns.objects.filter(vendor_id=vendor_id).values_list("campaign_id", "name")
    )

    campaign_products = {}
    for cid, pid in CampaignProduct.objects.filter(
        campaign__vendor_id=vendor_id
    ).values_list("campaign_id", "product_id"):
        campaign_products.setdefault(cid, set()).add(pid)

    orders = {}
    if code_campaign:
        for row in Order.objects.filter(
            promotion_code__in=list(code_campaign.keys()),
            payment_status__in=KOC_GMV_PAYMENT_STATUSES,
        ).values("order_id", "promotion_code", "order_status", "payment_status"):
            orders[row["order_id"]] = row

    refunded_order_ids = set(
        ReturnRequest.objects.filter(
            order_id__in=list(orders.keys()), status="refunded"
        ).values_list("order_id", flat=True)
    ) if orders else set()

    stats = {}

    def _bucket(cid):
        return stats.setdefault(cid, {
            "gmv": Decimal("0"),
            "net_sales": Decimal("0"),
            "orders": set(),
            "net_orders": set(),
            "commission": 0,
        })

    if orders:
        items = OrderItem.objects.filter(
            order_id__in=list(orders.keys()),
            product__vendor_id=vendor_id,
        ).values("order_id", "product_id", "subtotal")

        for it in items:
            order = orders[it["order_id"]]
            cid = code_campaign.get(order["promotion_code"])
            if cid is None or it["product_id"] not in campaign_products.get(cid, ()):
                continue

            amount = Decimal(str(it["subtotal"] or 0))
            b = _bucket(cid)
            b["gmv"] += amount
            b["orders"].add(it["order_id"])

            is_lost = (
                order["order_status"] == "cancelled"
                or order["payment_status"] == "refunded"
                or it["order_id"] in refunded_order_ids
            )
            if not is_lost:
                b["net_sales"] += amount
                b["net_orders"].add(it["order_id"])

    for row in (
        Earnings.objects.filter(kocmission__application__campaign__vendor_id=vendor_id)
        .exclude(status="cancelled")
        .values("kocmission__application__campaign_id")
        .annotate(total=Sum("amount"))
    ):
        _bucket(row["kocmission__application__campaign_id"])["commission"] = row["total"] or 0

    def _summarize(gmv, net_sales, order_count, net_order_count, commission):
        platform_fee = (net_sales * fee_rate / Decimal("100")).quantize(
            Decimal("1"), rounding=ROUND_HALF_UP
        )
        # Vendor 的總平台成本就是 15% 結算費；KOC 分潤是平台從這 15% 中支付，
        # 不能再額外加一次，否則會把 Vendor 成本錯算成 20%。
        cost = platform_fee
        roas = round(float(net_sales / cost), 2) if cost > 0 else None
        return {
            "gmv": int(gmv.quantize(Decimal("1"), rounding=ROUND_HALF_UP)),
            "net_sales": int(net_sales.quantize(Decimal("1"), rounding=ROUND_HALF_UP)),
            "order_count": order_count,
            "net_order_count": net_order_count,
            "commission": int(commission),
            "platform_fee": int(platform_fee),
            "roas": roas,
        }

    breakdown = []
    for cid, b in stats.items():
        row = _summarize(b["gmv"], b["net_sales"], len(b["orders"]), len(b["net_orders"]), b["commission"])
        row["campaign_id"] = str(cid)
        row["campaign_name"] = campaign_names.get(cid, "")
        breakdown.append(row)
    breakdown.sort(key=lambda r: (r["net_sales"], r["gmv"]), reverse=True)

    all_orders = set().union(*(b["orders"] for b in stats.values())) if stats else set()
    all_net_orders = set().union(*(b["net_orders"] for b in stats.values())) if stats else set()
    total = _summarize(
        sum((b["gmv"] for b in stats.values()), Decimal("0")),
        sum((b["net_sales"] for b in stats.values()), Decimal("0")),
        len(all_orders),
        len(all_net_orders),
        sum(b["commission"] for b in stats.values()),
    )
    total["platform_fee_rate"] = str(fee_rate)
    return total, breakdown


@api_view(["GET"])
@permission_classes([AllowAny])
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
def vendor_product_performance(request):
    vendor_id = request.GET.get("vendor_id")
    campaign_id = request.GET.get("campaign_id")
    start_date = request.GET.get("start_date")
    end_date = request.GET.get("end_date")

    if not vendor_id:
        return Response({
            "success": False,
            "err": "vendor_id is required"
        }, status=status.HTTP_400_BAD_REQUEST)

    order_items = OrderItem.objects.filter(
        product__vendor_id=vendor_id,
        order__payment_status__in=["paid", "completed"]
    ).select_related("order", "product")

    if start_date:
        order_items = order_items.filter(order__created_at__date__gte=start_date)

    if end_date:
        order_items = order_items.filter(order__created_at__date__lte=end_date)

    if campaign_id:
        campaign_product_ids = CampaignProduct.objects.filter(
            campaign_id=campaign_id
        ).values_list("product_id", flat=True)

        order_items = order_items.filter(
            product_id__in=campaign_product_ids
        )

    product_data = (
        order_items
        .values(
            "product__product_id",
            "product__product_name"
        )
        .annotate(
            quantity_sold=Sum("quantity"),
            total_sales=Sum("subtotal"),
            total_orders=Count("order", distinct=True),
        )
        .order_by("-total_sales")
    )

    products = []

    for item in product_data:
        product_id = item["product__product_id"]

        product_order_items = order_items.filter(
            product__product_id=product_id
        )

        coupon_codes = product_order_items.filter(
            order__promotion_code__isnull=False
        ).exclude(
            order__promotion_code=""
        ).values_list(
            "order__promotion_code",
            flat=True
        ).distinct()

        coupon_orders = product_order_items.filter(
            order__promotion_code__in=coupon_codes
        ).values(
            "order_id"
        ).distinct().count()

        # 不用 coupon.total_commission 這個快取欄位，直接從 Earnings 帳本算才準
        kocmission_ids_for_coupons = CouponNew.objects.filter(
            promotion_code__in=coupon_codes
        ).values_list("kocmission_id", flat=True)

        commission_result = Earnings.objects.filter(
            kocmission_id__in=kocmission_ids_for_coupons
        ).aggregate(total=Sum("amount"))

        products.append({
            "product_id": str(product_id),
            "product_name": item["product__product_name"],
            "quantity_sold": item["quantity_sold"] or 0,
            "total_sales": int(item["total_sales"] or 0),
            "total_orders": item["total_orders"] or 0,
            "coupon_orders": coupon_orders,
            "total_commission": commission_result["total"] or 0
        })

    return Response({
        "success": True,
        "err": "",
        "products": products
    }, status=status.HTTP_200_OK)


@api_view(["POST"])
@permission_classes([AllowAny])
def vendor_chatroom_create(request):
    """
    建立聊天室
    URL: /vendor/chatroom/create

    Request:
    {
        "vendor_id": "V00001",
        "kocmission_id": 1
    }
    """
    vendor_id = request.data.get("vendor_id")
    kocmission_id = request.data.get("kocmission_id")

    if not vendor_id:
        return Response({
            "success": False,
            "err": "vendor_id is required"
        }, status=status.HTTP_400_BAD_REQUEST)

    if not kocmission_id:
        return Response({
            "success": False,
            "err": "kocmission_id is required"
        }, status=status.HTTP_400_BAD_REQUEST)

    try:
        mission = (
            KOCMissionNew.objects
            .select_related(
                "application__campaign",
                "koc__user"
            )
            .get(
                kocmission_id=kocmission_id
            )
        )
    except KOCMissionNew.DoesNotExist:
        return Response({
            "success": False,
            "err": "KOC mission not found"
        }, status=status.HTTP_404_NOT_FOUND)

    campaign = mission.application.campaign

    if str(campaign.vendor_id) != str(vendor_id):
        return Response({
            "success": False,
            "err": "This mission does not belong to this vendor"
        }, status=status.HTTP_403_FORBIDDEN)

    chatroom, created = ChatRoom.objects.get_or_create(
        kocmission=mission
    )

    return Response({
        "success": True,
        "err": "",
        "created": created,
        "room_id": chatroom.room_id,
        "kocmission_id": mission.kocmission_id,
        "koc_id": mission.koc_id,
        "campaign_id": str(campaign.campaign_id),
        "campaign_name": campaign.name,
        "created_at": chatroom.created_at,
    }, status=(
        status.HTTP_201_CREATED
        if created
        else status.HTTP_200_OK
    ))
    

@api_view(["GET"])
@permission_classes([AllowAny])
def vendor_chatroom_getlist(request):
    """
    取得廠商聊天室清單
    URL: /vendor/chatroom/getlist
    """
    sync_expired_promoting_missions()

    vendor_id = request.GET.get("vendor_id")

    if not vendor_id:
        return Response({
            "success": False,
            "err": "vendor_id is required"
        }, status=status.HTTP_400_BAD_REQUEST)

    chatrooms = (
        ChatRoom.objects
        .filter(
            kocmission__application__campaign__vendor_id=vendor_id
        )
        .select_related(
            "kocmission",
            "kocmission__koc",
            "kocmission__koc__user",
            "kocmission__application__campaign"
        )
        .prefetch_related("messages")
        .order_by("-created_at")
    )

    chatroom_list = []

    for chatroom in chatrooms:
        mission = chatroom.kocmission
        campaign = mission.application.campaign

        koc_name = ""
        if mission.koc and mission.koc.user:
            koc_name = (
                mission.koc.user.display_name
                or mission.koc.user.name
            )

        # 用 prefetch 好的訊息在記憶體裡算，不要每個聊天室再各查兩次資料庫
        room_messages = list(chatroom.messages.all())
        last_message = max(
            room_messages,
            key=lambda m: (m.created_at, m.pk),
            default=None,
        )
        unread_count = sum(
            1 for m in room_messages
            if m.sender_role == "koc" and not m.is_read
        )

        chatroom_list.append({
            "room_id": chatroom.room_id,
            "kocmission_id": mission.kocmission_id,
            "koc_id": mission.koc_id,
            "koc_name": koc_name,
            "campaign_id": str(campaign.campaign_id),
            "campaign_name": campaign.name,
            "mission_stage": mission.stage,
            "last_message": (
                last_message.content
                if last_message
                else ""
            ),
            "last_message_time": (
                last_message.created_at
                if last_message
                else chatroom.created_at
            ),
            "last_sender_role": (
                last_message.sender_role
                if last_message
                else None
            ),
            "unread_count": unread_count,
            "created_at": chatroom.created_at,
        })

    chatroom_list.sort(
        key=lambda room: room["last_message_time"],
        reverse=True
    )

    return Response({
        "success": True,
        "err": "",
        "chatrooms": chatroom_list
    }, status=status.HTTP_200_OK)

@api_view(["GET"])
@permission_classes([AllowAny])
def vendor_chatroom_get_messages(request):
    """
    取得聊天室訊息
    URL: /vendor/chatroom/getMessages
    """
    sync_expired_promoting_missions()

    vendor_id = request.GET.get("vendor_id")
    room_id = request.GET.get("room_id")

    if not vendor_id:
        return Response({
            "success": False,
            "err": "vendor_id is required"
        }, status=status.HTTP_400_BAD_REQUEST)

    if not room_id:
        return Response({
            "success": False,
            "err": "room_id is required"
        }, status=status.HTTP_400_BAD_REQUEST)

    try:
        chatroom = (
            ChatRoom.objects
            .select_related(
                "kocmission__application__campaign",
                "kocmission__koc__user"
            )
            .get(room_id=room_id)
        )
    except ChatRoom.DoesNotExist:
        return Response({
            "success": False,
            "err": "Chat room not found"
        }, status=status.HTTP_404_NOT_FOUND)

    campaign = chatroom.kocmission.application.campaign

    if str(campaign.vendor_id) != str(vendor_id):
        return Response({
            "success": False,
            "err": "This chat room does not belong to this vendor"
        }, status=status.HTTP_403_FORBIDDEN)

    messages = chatroom.messages.all()

    message_list = []

    for message in messages:
        message_list.append({
            "message_id": message.message_id,
            "room_id": chatroom.room_id,
            "sender_role": message.sender_role,
            "sender_id": message.sender_id,
            "content": message.content,
            "is_read": message.is_read,
            "created_at": message.created_at,
        })

    mission = chatroom.kocmission

    koc_name = ""
    if mission.koc and mission.koc.user:
        koc_name = (
            mission.koc.user.display_name
            or mission.koc.user.name
        )

    return Response({
        "success": True,
        "err": "",
        "chatroom": {
            "room_id": chatroom.room_id,
            "kocmission_id": mission.kocmission_id,
            "koc_id": mission.koc_id,
            "koc_name": koc_name,
            "campaign_id": str(campaign.campaign_id),
            "campaign_name": campaign.name,
            "mission_stage": mission.stage,
        },
        "messages": message_list
    }, status=status.HTTP_200_OK)

@api_view(["POST"])
@permission_classes([AllowAny])
def vendor_chatroom_send_message(request):
    """
    廠商發送訊息
    URL: /vendor/chatroom/sendMessage

    Request:
    {
        "vendor_id": "V00001",
        "room_id": 1,
        "content": "您好，請修改文案內容"
    }
    """
    vendor_id = request.data.get("vendor_id")
    room_id = request.data.get("room_id")
    content = request.data.get("content", "").strip()

    if not vendor_id:
        return Response({
            "success": False,
            "err": "vendor_id is required"
        }, status=status.HTTP_400_BAD_REQUEST)

    if not room_id:
        return Response({
            "success": False,
            "err": "room_id is required"
        }, status=status.HTTP_400_BAD_REQUEST)

    if not content:
        return Response({
            "success": False,
            "err": "content is required"
        }, status=status.HTTP_400_BAD_REQUEST)

    try:
        chatroom = (
            ChatRoom.objects
            .select_related(
                "kocmission__application__campaign__vendor",
                "kocmission__koc__user",
            )
            .get(room_id=room_id)
        )
    except ChatRoom.DoesNotExist:
        return Response({
            "success": False,
            "err": "Chat room not found"
        }, status=status.HTTP_404_NOT_FOUND)

    campaign = chatroom.kocmission.application.campaign

    if str(campaign.vendor_id) != str(vendor_id):
        return Response({
            "success": False,
            "err": "This chat room does not belong to this vendor"
        }, status=status.HTTP_403_FORBIDDEN)

    message = Message.objects.create(
        room=chatroom,
        sender_role="vendor",
        sender_id=str(vendor_id),
        content=content,
        is_read=False
    )

    # 傳訊息當下不發通知；KOC 超過 24 小時沒讀才補通知（見 notifications.sync_stale_chat_notifications），
    # 通知的 reference_type='koc_chat' 帶 kocmission_id，前端點了會打開對應的聊天室。

    return Response({
        "success": True,
        "err": "",
        "message": {
            "message_id": message.message_id,
            "room_id": chatroom.room_id,
            "sender_role": message.sender_role,
            "sender_id": message.sender_id,
            "content": message.content,
            "is_read": message.is_read,
            "created_at": message.created_at,
        }
    }, status=status.HTTP_201_CREATED)

@api_view(["POST"])
@permission_classes([AllowAny])
def vendor_chatroom_mark_read(request):
    """
    廠商開啟聊天室後，將 KOC 訊息標記為已讀
    URL: /vendor/chatroom/markRead
    """
    vendor_id = request.data.get("vendor_id")
    room_id = request.data.get("room_id")

    if not vendor_id:
        return Response({
            "success": False,
            "err": "vendor_id is required"
        }, status=status.HTTP_400_BAD_REQUEST)

    if not room_id:
        return Response({
            "success": False,
            "err": "room_id is required"
        }, status=status.HTTP_400_BAD_REQUEST)

    try:
        chatroom = (
            ChatRoom.objects
            .select_related(
                "kocmission__application__campaign"
            )
            .get(room_id=room_id)
        )
    except ChatRoom.DoesNotExist:
        return Response({
            "success": False,
            "err": "Chat room not found"
        }, status=status.HTTP_404_NOT_FOUND)

    campaign = chatroom.kocmission.application.campaign

    if str(campaign.vendor_id) != str(vendor_id):
        return Response({
            "success": False,
            "err": "This chat room does not belong to this vendor"
        }, status=status.HTTP_403_FORBIDDEN)

    updated_count = chatroom.messages.filter(
        sender_role="koc",
        is_read=False
    ).update(is_read=True)

    return Response({
        "success": True,
        "err": "",
        "room_id": chatroom.room_id,
        "updated_count": updated_count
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

# ==============================================================================
# Vendor 月結財務
#
# 金流 A：ShareBuy → Vendor
#   VendorReceivable      = 每張訂單貨款明細
#   VendorPayoutBatch     = 每月貨款月結單
#
# 金流 B：Vendor → ShareBuy
#   VendorSettlementItem  = 每張訂單 15% 服務費明細
#   VendorSettlement      = 每月服務費結算單
#
# 兩筆金流完全分開，不互相抵銷。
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
            f"{vendor.bank_code} ****{vendor.bank_account[-4:]}"
            if vendor.bank_account
            else "未設定"
        ),
        "bank_account_name": (
            vendor.bank_account_name
            or ""
        ),
    }, status=status.HTTP_200_OK)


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
            'receivables__order'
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
            "bank_account_last4": (
                batch.destination_account_last4
                or ''
            ),
            "bank_account_name": (
                batch.destination_account_name
                or ''
            ),
            "created_at": batch.created_at,
            "receivables": detail_rows,
        })

    # 尚未納入月結的逐訂單貨款
    unbatched = (
        VendorReceivable.objects
        .filter(
            vendor=vendor,
            payout_batch__isnull=True,
        )
        .select_related('order')
        .prefetch_related('payouts')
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
        })

    return Response({
        "success": True,
        "err": "",
        "monthly_payout_enabled": True,
        "batches": batch_rows,
        "receivables": receivable_rows,
    }, status=status.HTTP_200_OK)


# ==============================================================================
# Vendor 15% 服務費月結：Vendor → ShareBuy
# ==============================================================================


def _vendor_settlement_paid_amount(settlement):
    """
    回傳某張服務費結算單已由 Admin 確認入帳的總金額。
    VendorSettlementPayment 暫時保留，因現行後端已在使用。
    """
    return (
        settlement.payments
        .filter(status="confirmed")
        .aggregate(
            total=Sum("amount")
        )["total"]
        or Decimal("0.00")
    )


def _vendor_settlement_outstanding_amount(
    settlement
):
    return max(
        Decimal("0.00"),
        Decimal(
            str(
                settlement.amount_due
                or 0
            )
        )
        - _vendor_settlement_paid_amount(
            settlement
        )
    )


@api_view(["GET"])
@permission_classes([AllowAny])
def get_vendor_finance_overview(request):
    """
    Vendor 15% 平台服務費月結總覽。

    每張 VendorSettlement 代表一個月份的服務費結算。
    """
    vendor_id = request.query_params.get(
        "vendor_id"
    )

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

    settlements = (
        VendorSettlement.objects
        .filter(vendor=vendor)
        .prefetch_related("payments")
        .order_by(
            "-period_end",
            "-created_at",
        )
    )

    outstanding_amount = Decimal(
        "0.00"
    )
    overdue_amount = Decimal(
        "0.00"
    )
    paid_amount = Decimal(
        "0.00"
    )
    awaiting_count = 0
    overdue_count = 0
    next_due_date = None

    for settlement in settlements:
        confirmed = (
            _vendor_settlement_paid_amount(
                settlement
            )
        )

        paid_amount += confirmed

        outstanding = max(
            Decimal("0.00"),
            Decimal(
                str(
                    settlement.amount_due
                    or 0
                )
            ) - confirmed
        )

        if (
            settlement.status in (
                "awaiting_payment",
                "partially_paid",
                "overdue",
            )
            and outstanding > 0
        ):
            outstanding_amount += (
                outstanding
            )
            awaiting_count += 1

            if (
                settlement.due_date
                and (
                    next_due_date is None
                    or settlement.due_date
                    < next_due_date
                )
            ):
                next_due_date = (
                    settlement.due_date
                )

        if (
            settlement.status
            == "overdue"
            and outstanding > 0
        ):
            overdue_amount += (
                outstanding
            )
            overdue_count += 1

    # 尚未被月結單彙整的訂單服務費明細。
    pending_items = (
        VendorSettlementItem.objects
        .filter(
            vendor=vendor,
            settlement__isnull=True,
            status__in=[
                "pending",
                "eligible",
                "adjusted",
            ],
        )
    )

    pending_agg = (
        pending_items.aggregate(
            sales=Sum(
                "sales_amount"
            ),
            fee=Sum(
                "settlement_amount"
            ),
            koc=Sum(
                "koc_amount"
            ),
            koc_bonus=Sum(
                "koc_bonus_amount"
            ),
            platform=Sum(
                "platform_amount"
            ),
        )
    )

    latest = settlements.first()

    return Response({
        "success": True,
        "err": "",

        "monthly_settlement_enabled": True,
        "settlement_rate": str(
            VENDOR_SETTLEMENT_RATE_PERCENT
        ),
        "platform_fee_rate": str(
            VENDOR_SETTLEMENT_RATE_PERCENT
        ),

        "outstanding_amount": float(
            outstanding_amount
        ),
        "pending_settlement_amount": float(
            pending_agg["fee"] or 0
        ),
        "pending_sales_amount": float(
            pending_agg["sales"] or 0
        ),
        "pending_koc_amount": float(
            pending_agg["koc"] or 0
        ),
        # 尚未出帳的金額裡，廠商加碼的 KOC 分潤有多少（已包含在 pending_settlement_amount 裡）
        "pending_koc_bonus_amount": float(
            pending_agg["koc_bonus"] or 0
        ),
        "pending_platform_amount": float(
            pending_agg["platform"] or 0
        ),
        "paid_amount": float(
            paid_amount
        ),
        "overdue_amount": float(
            overdue_amount
        ),

        "awaiting_count": awaiting_count,
        "overdue_count": overdue_count,

        "next_due_date": (
            next_due_date.isoformat()
            if next_due_date
            else None
        ),

        "latest_settlement_id": (
            latest.settlement_id
            if latest else None
        ),
        "latest_settlement_month": (
            latest.period_start.strftime(
                '%Y-%m'
            )
            if latest else None
        ),
        "latest_settlement_status": (
            latest.status
            if latest else None
        ),
        "latest_settlement_amount": (
            float(
                latest.amount_due
                or 0
            )
            if latest else 0
        ),

        # 舊 UI 相容欄位
        "withdrawable_amount": 0,
        "pending_amount": float(
            pending_agg["fee"] or 0
        ),
        "hasBankAccount": bool(
            vendor.bank_account
        ),
    }, status=status.HTTP_200_OK)


@api_view(["GET"])
@permission_classes([AllowAny])
def get_vendor_finance_transactions(request):
    """
    Vendor 服務費月結單與尚未月結的訂單服務費明細。
    """
    vendor_id = request.query_params.get(
        "vendor_id"
    )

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

    settlements = (
        VendorSettlement.objects
        .filter(vendor=vendor)
        .prefetch_related("payments", "items", "items__order", "invoices")
        .order_by("-period_end", "-created_at")
    )

    status_text = {
        "draft": (
            "結算中",
            "pending",
        ),
        "awaiting_payment": (
            "待繳款",
            "pending",
        ),
        "partially_paid": (
            "部分繳款",
            "processing",
        ),
        "paid": (
            "已繳清",
            "success",
        ),
        "overdue": (
            "已逾期",
            "error",
        ),
        "cancelled": (
            "已取消",
            "cancelled",
        ),
    }

    settlement_rows = []
    compatibility_transactions = []

    for settlement in settlements:
        paid = (
            _vendor_settlement_paid_amount(
                settlement
            )
        )

        outstanding = max(
            Decimal("0.00"),
            Decimal(
                str(
                    settlement.amount_due
                    or 0
                )
            ) - paid
        )

        label, status_type = (
            status_text.get(
                settlement.status,
                (
                    settlement.status,
                    "pending",
                )
            )
        )

        items = []

        for item in settlement.items.all():
            items.append({
                "settlement_item_id": (
                    item.settlement_item_id
                ),
                "order_id": str(
                    item.order_id
                ),
                "sales_amount": float(
                    item.sales_amount or 0
                ),
                "settlement_rate": float(
                    item.settlement_rate or 0
                ),
                "settlement_amount": float(
                    item.settlement_amount
                    or 0
                ),
                "koc_amount": float(
                    item.koc_amount or 0
                ),
                # 廠商加碼的 KOC 分潤（已包含在 settlement_amount 裡）
                "koc_bonus_amount": float(
                    item.koc_bonus_amount or 0
                ),
                "platform_amount": float(
                    item.platform_amount or 0
                ),
                "status": item.status,
                "eligible_at": (
                    item.eligible_at
                ),
            })

        # 前端（廠商端 Modal）要用第一筆判斷「最新一次回報」的狀態，用
        # payment_id 由大到小排序，不要依賴 settlement.payments.all() 的
        # 預設順序（沒有特別設 Meta.ordering）。用 Python 排序而不是另外下
        # .order_by()，才不會讓這份已經 prefetch_related 好的 queryset
        # 多打一次 DB。
        payments = sorted([{
            "payment_id": p.payment_id,
            "amount": float(
                p.amount or 0
            ),
            "payment_method": (
                p.payment_method
            ),
            "reference_no": (
                p.reference_no
            ),
            "status": p.status,
            "paid_at": p.paid_at,
            "confirmed_at": p.confirmed_at,
            "note": p.note,
        } for p in settlement.payments.all()], key=lambda p: p["payment_id"], reverse=True)

        invoice_obj = next(iter(settlement.invoices.all()), None)
        invoice_payload = None
        if invoice_obj:
            invoice_payload = {
                "invoice_id": invoice_obj.invoice_id,
                "status": invoice_obj.status,
                "invoice_number": invoice_obj.invoice_number,
                "error_message": invoice_obj.error_message,
                "total_amount": float(invoice_obj.total_amount or 0),
            }

        row = {
            "settlement_id": (
                settlement.settlement_id
            ),
            "month": (
                settlement.period_start
                .strftime('%Y-%m')
            ),
            "period_start": (
                settlement.period_start
            ),
            "period_end": (
                settlement.period_end
            ),
            "gross_sales": float(
                settlement.gross_sales or 0
            ),
            "adjustment_amount": float(
                settlement.adjustment_amount
                or 0
            ),
            "settlement_rate": float(
                settlement.settlement_rate
                or 0
            ),
            "amount_due": float(
                settlement.amount_due or 0
            ),
            "koc_amount": float(
                settlement.koc_amount or 0
            ),
            # 本期廠商加碼的 KOC 分潤（已包含在 amount_due 裡）
            "koc_bonus_amount": float(
                settlement.koc_bonus_amount or 0
            ),
            "platform_amount": float(
                settlement.platform_amount
                or 0
            ),
            "paid_amount": float(
                paid
            ),
            "outstanding_amount": float(
                outstanding
            ),
            "status": settlement.status,
            "status_text": label,
            "status_type": status_type,
            "due_date": settlement.due_date,
            "paid_at": settlement.paid_at,
            "created_at": (
                settlement.created_at
            ),
            "items": items,
            "payments": payments,
            "invoice": invoice_payload,
        }

        settlement_rows.append(row)

        # 舊 Finance.jsx 相容資料。
        compatibility_transactions.append({
            "id": (
                f"SET-"
                f"{settlement.settlement_id:06d}"
            ),
            "settlement_id": (
                settlement.settlement_id
            ),
            "order_id": "",
            "type": "vendor_settlement",
            "amount": float(
                settlement.amount_due or 0
            ),
            "gross_amount": float(
                settlement.gross_sales or 0
            ),
            "fee_amount": float(
                settlement.amount_due or 0
            ),
            "platform_fee_display": float(
                settlement.platform_amount
                or 0
            ),
            "koc_commission_fee_display": float(
                settlement.koc_amount or 0
            ),
            "date": (
                settlement.created_at
                .date()
                .isoformat()
            ),
            "dateLabel": "月結日",
            "statusText": label,
            "statusType": status_type,
            "account": (
                "ShareBuy 平台服務費"
            ),
        })

    pending_items = (
        VendorSettlementItem.objects
        .filter(
            vendor=vendor,
            settlement__isnull=True,
        )
        .select_related("order")
        .order_by("-created_at")
    )

    pending_rows = [{
        "settlement_item_id": (
            item.settlement_item_id
        ),
        "order_id": str(
            item.order_id
        ),
        "sales_amount": float(
            item.sales_amount or 0
        ),
        "settlement_amount": float(
            item.settlement_amount or 0
        ),
        "koc_amount": float(
            item.koc_amount or 0
        ),
        "koc_bonus_amount": float(
            item.koc_bonus_amount or 0
        ),
        "platform_amount": float(
            item.platform_amount or 0
        ),
        "status": item.status,
        "eligible_at": item.eligible_at,
        "created_at": item.created_at,
    } for item in pending_items]

    return Response({
        "success": True,
        "err": "",
        "monthly_settlement_enabled": True,
        "settlements": settlement_rows,
        "pending_items": pending_rows,
        "transactions": (
            compatibility_transactions
        ),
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