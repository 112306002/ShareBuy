"""廠商帳號：註冊、Email 驗證、登入、密碼、個人資料"""
import logging
import secrets
from django.contrib.auth.hashers import make_password, check_password
from api.account_security import email_changed, email_in_use, require_password, start_email_change
from api.bank_accounts import bank_info_changed, mask_bank_account, notify_bank_change
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework import status
from django.utils import timezone
from datetime import timedelta
from django.db import transaction

from api.error_messages import serializer_error_message

logger = logging.getLogger(__name__)

from api.models import (
    Vendor, VendorEmailVerificationCode, VendorPasswordResetCode, VendorLoginHistory,
)
from api.emails import (
    send_vendor_email_verification_email, send_vendor_password_reset_email,
)
from api.verification_codes import hash_code

from api.vendor_serializers import (
    VendorRegisterSerializer,
    VendorLoginSerializer,
    VendorProfileUpdateSerializer,
)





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
            "shipping_fee_payer": vendor.shipping_fee_payer,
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
