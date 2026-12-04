"""
平台管理員登入的兩步驟驗證（email 驗證碼）。

管理員能撥款、退款、改權限，只靠密碼的話，密碼一外洩（釣魚、撞庫、別處外洩的密碼重複使用）
攻擊者就能直接動錢。所以登入分兩步：

1. POST platform/login：帳號密碼正確 → 寄 6 位數驗證碼到管理員信箱，回傳一次性的 challenge，
   **不發登入 token**
2. POST platform/login/verify：帶 challenge + 驗證碼，正確才發登入 token

另外有 POST platform/login/resend 可以重寄驗證碼。

防暴力嘗試：
- 每個 challenge 最多錯 5 次，之後作廢，要重新輸入密碼（密碼那一步還有 Turnstile 和次數限制）
- 重寄有 60 秒冷卻、最多 3 次；重寄不會把錯誤次數歸零
- challenge 和驗證碼都只存雜湊；同一個管理員重新登入時，舊的 challenge 一律作廢
- 驗證碼錯、challenge 過期、已用過都回一樣的訊息，不透露是哪一種

用 ADMIN_MFA_ENABLED（環境變數，預設關閉）開關。關閉時 platform/login 密碼正確就直接發 token，
跟加這個功能之前一樣；verify、resend 拿不到 challenge，也就用不到。

之後要加 TOTP（驗證器 App）時，只要換掉第二步檢查驗證碼的方式，challenge 流程可以沿用。
"""
import hashlib
import logging
import secrets
from datetime import timedelta

from django.db import transaction
from django.utils import timezone
from django.utils.crypto import constant_time_compare
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from api.emails import _mask_email, send_admin_login_code_email
from api.models import AdminLoginChallenge
from api.verification_codes import hash_code
from api.views.admin_auth import _get_client_ip, record_admin_login

logger = logging.getLogger(__name__)

LOGIN_CODE_TTL_MINUTES = 10
LOGIN_CODE_MAX_ATTEMPTS = 5
LOGIN_CODE_RESEND_COOLDOWN_SECONDS = 60
LOGIN_CODE_MAX_RESENDS = 3

INVALID_CHALLENGE_MESSAGE = '驗證碼已失效，請重新登入'
SEND_FAILED_MESSAGE = '驗證碼寄送失敗，請稍後再試'


def _generate_code():
    return f"{secrets.randbelow(1_000_000):06d}"


def _hash_token(token):
    # challenge 是 32 bytes 的隨機值，猜不到，用一般 SHA-256 就夠（不像 6 位數驗證碼要用 HMAC）
    return hashlib.sha256(token.encode('utf-8')).hexdigest()


def _send_code(admin, code, request, now):
    send_admin_login_code_email(
        admin, code, _get_client_ip(request), timezone.localtime(now).strftime('%Y-%m-%d %H:%M'),
    )


def start_login_challenge(admin, request):
    """密碼驗證通過後呼叫：建立 challenge 並寄出驗證碼，回傳給前端的 Response。"""
    now = timezone.now()
    token = secrets.token_urlsafe(32)
    code = _generate_code()
    try:
        with transaction.atomic():
            # 只認最新一次登入，避免同時有好幾組有效的驗證碼
            AdminLoginChallenge.objects.filter(admin=admin, is_used=False).update(is_used=True)
            AdminLoginChallenge.objects.create(
                admin=admin,
                token_hash=_hash_token(token),
                code=hash_code(code),
                code_sent_at=now,
                expires_at=now + timedelta(minutes=LOGIN_CODE_TTL_MINUTES),
            )
            # 寄信失敗就整筆 rollback，不留下一組永遠收不到的驗證碼
            _send_code(admin, code, request, now)
    except Exception:
        logger.exception("寄送管理員登入驗證碼失敗（admin_id=%s）", admin.admin_id)
        return Response({'success': False, 'err': SEND_FAILED_MESSAGE}, status=status.HTTP_503_SERVICE_UNAVAILABLE)

    return Response({
        'success': True,
        'err': '',
        'mfa_required': True,
        'challenge': token,
        'masked_email': _mask_email(admin.email),
        'expires_in': LOGIN_CODE_TTL_MINUTES * 60,
        'resend_cooldown': LOGIN_CODE_RESEND_COOLDOWN_SECONDS,
    }, status=status.HTTP_200_OK)


def _locked_active_challenge(token):
    """回傳還能用的 challenge（已鎖住），不能用就回傳 None。要在 transaction 裡呼叫。"""
    if not isinstance(token, str) or not token:
        return None
    challenge = (
        AdminLoginChallenge.objects.select_for_update()
        .select_related('admin')
        .filter(token_hash=_hash_token(token))
        .first()
    )
    if (
        not challenge
        or challenge.is_used
        or challenge.expires_at <= timezone.now()
        or challenge.failed_attempts >= LOGIN_CODE_MAX_ATTEMPTS
    ):
        return None
    return challenge


def _invalid_challenge_response():
    return Response({'success': False, 'err': INVALID_CHALLENGE_MESSAGE, 'restart': True},
                    status=status.HTTP_400_BAD_REQUEST)


def login_success_response(admin, request):
    """兩步驟都通過後：記錄登入、發 token。回傳格式跟改版前的 platform/login 一樣。"""
    from api.auth_tokens import issue_admin_token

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


# ── 登入第二步：驗證碼 ──
# POST /platform/login/verify
# Body: challenge, code
@api_view(['POST'])
@permission_classes([AllowAny])
def admin_login_verify(request):
    from api.auth_tokens import is_admin_disabled

    code = str(request.data.get('code') or '').strip()

    with transaction.atomic():
        challenge = _locked_active_challenge(request.data.get('challenge'))
        if not challenge:
            return _invalid_challenge_response()

        if not (code.isdigit() and len(code) == 6 and constant_time_compare(challenge.code, hash_code(code))):
            # 在 transaction 裡 return 不會 rollback，錯誤次數會存下來
            challenge.failed_attempts += 1
            if challenge.failed_attempts >= LOGIN_CODE_MAX_ATTEMPTS:
                challenge.is_used = True
                challenge.save(update_fields=['failed_attempts', 'is_used'])
                return Response({'success': False, 'err': '驗證碼錯誤次數過多，請重新登入', 'restart': True},
                                status=status.HTTP_400_BAD_REQUEST)
            challenge.save(update_fields=['failed_attempts'])
            remaining = LOGIN_CODE_MAX_ATTEMPTS - challenge.failed_attempts
            return Response({'success': False, 'err': f'驗證碼錯誤，還可以再試 {remaining} 次'},
                            status=status.HTTP_400_BAD_REQUEST)

        challenge.is_used = True
        challenge.save(update_fields=['is_used'])
        admin = challenge.admin

    # 寄出驗證碼到輸入之間被停用的話，不能放行
    if is_admin_disabled(admin):
        return Response({'success': False, 'err': '此管理員帳號已停用'}, status=status.HTTP_403_FORBIDDEN)

    return login_success_response(admin, request)


# ── 登入第二步：重寄驗證碼 ──
# POST /platform/login/resend
# Body: challenge
@api_view(['POST'])
@permission_classes([AllowAny])
def admin_login_resend(request):
    try:
        with transaction.atomic():
            challenge = _locked_active_challenge(request.data.get('challenge'))
            if not challenge:
                return _invalid_challenge_response()

            now = timezone.now()
            wait = LOGIN_CODE_RESEND_COOLDOWN_SECONDS - int((now - challenge.code_sent_at).total_seconds())
            if wait > 0:
                return Response({'success': False, 'err': f'請稍候 {wait} 秒再重新寄送'},
                                status=status.HTTP_429_TOO_MANY_REQUESTS)
            if challenge.resend_count >= LOGIN_CODE_MAX_RESENDS:
                return Response({'success': False, 'err': '重新寄送次數已達上限，請重新登入', 'restart': True},
                                status=status.HTTP_400_BAD_REQUEST)

            code = _generate_code()
            # 錯誤次數不歸零，否則重寄就能一直多試幾次
            challenge.code = hash_code(code)
            challenge.code_sent_at = now
            challenge.expires_at = now + timedelta(minutes=LOGIN_CODE_TTL_MINUTES)
            challenge.resend_count += 1
            challenge.save(update_fields=['code', 'code_sent_at', 'expires_at', 'resend_count'])
            _send_code(challenge.admin, code, request, now)
    except Exception:
        logger.exception("重寄管理員登入驗證碼失敗")
        return Response({'success': False, 'err': SEND_FAILED_MESSAGE}, status=status.HTTP_503_SERVICE_UNAVAILABLE)

    return Response({
        'success': True,
        'err': '',
        'expires_in': LOGIN_CODE_TTL_MINUTES * 60,
        'resend_cooldown': LOGIN_CODE_RESEND_COOLDOWN_SECONDS,
    }, status=status.HTTP_200_OK)
