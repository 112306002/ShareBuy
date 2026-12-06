"""
帳號的敏感變更：銀行帳戶、Email。

Email 就是「忘記密碼」的收件地址，token 被偷的人改掉 Email 再重設密碼，帳號就被接管了，所以：
1. 要重新輸入密碼才能申請變更。
2. 驗證碼寄到新信箱，輸入正確才真的變更，打錯字不會讓之後的驗證碼寄到別人的信箱。
3. 變更後通知新舊信箱，並讓其他裝置的登入失效（token_version 加 1）。
"""
import logging
import secrets
from datetime import timedelta

from django.contrib.auth.hashers import check_password
from django.db import transaction
from django.utils import timezone
from django.utils.crypto import constant_time_compare
from rest_framework.response import Response

from api.emails import send_email_change_code_email, send_email_changed_email
from api.models import EmailChangeRequest, User, Vendor
from api.rate_limit import _hit, _wait_message
from api.verification_codes import hash_code

logger = logging.getLogger(__name__)

# 登入有次數限制，這裡沒有的話拿到 token 的人可以改打這些 API 猜密碼
PASSWORD_ATTEMPT_LIMIT = 10
PASSWORD_ATTEMPT_SECONDS = 10 * 60
EMAIL_CHANGE_CODE_TTL_MINUTES = 10
# 驗證碼只有 6 位數，每一組最多讓人猜這幾次
EMAIL_CHANGE_MAX_ATTEMPTS = 5


def require_password(account_key, password_hash, password, action):
    """密碼正確回傳 None，否則回傳要給前端的錯誤 Response"""
    wait = _hit('sensitive-change', 'account', account_key, PASSWORD_ATTEMPT_LIMIT, PASSWORD_ATTEMPT_SECONDS)
    if wait:
        return Response({'success': False, 'err': _wait_message(wait)}, status=429, headers={'Retry-After': str(wait)})
    if not isinstance(password, str) or not password:
        return Response({'success': False, 'err': f'{action}需要輸入目前密碼'}, status=400)
    if not check_password(password, password_hash):
        return Response({'success': False, 'err': '目前密碼不正確'}, status=401)
    return None


def email_changed(current, submitted):
    """沒送或空白視為不變更；只差大小寫還是同一個信箱，不算變更"""
    if not isinstance(submitted, str) or not submitted.strip():
        return False
    return submitted.strip().lower() != (current or '').strip().lower()


def notify_email_change(name, old_email, new_email):
    # 舊信箱一定要收到，本人才知道帳號被改了。寄信失敗不影響已存好的 Email
    try:
        send_email_changed_email(name, old_email, new_email)
    except Exception:
        logger.exception('Email 變更通知信寄送失敗')


def _owner_filter(account):
    return {'vendor': account} if isinstance(account, Vendor) else {'user': account}


def email_in_use(account, email):
    model = Vendor if isinstance(account, Vendor) else User
    return model.objects.filter(email__iexact=email.strip()).exclude(pk=account.pk).exists()


def start_email_change(account, name, new_email):
    """
    建立變更申請並把驗證碼寄到新信箱，Email 這時還沒變。
    寄信失敗會往上拋，申請不會留下（同一個 transaction）。
    """
    new_email = new_email.strip()
    code = f"{secrets.randbelow(1_000_000):06d}"
    with transaction.atomic():
        # 只認最新一組，舊的申請作廢
        EmailChangeRequest.objects.filter(used_at__isnull=True, **_owner_filter(account)).update(used_at=timezone.now())
        EmailChangeRequest.objects.create(
            new_email=new_email,
            code=hash_code(code),
            expires_at=timezone.now() + timedelta(minutes=EMAIL_CHANGE_CODE_TTL_MINUTES),
            **_owner_filter(account),
        )
        settings_path = '/vendor/settings' if isinstance(account, Vendor) else '/profile'
        send_email_change_code_email(name, new_email, code, settings_path)
    return new_email


def confirm_email_change(account, code, name):
    """
    驗證碼正確才變更 Email。成功回傳 (None, 舊 Email)，失敗回傳 (錯誤訊息, None)。
    變更後 token_version 加 1，其他裝置的登入失效；呼叫端要發新 token 給目前的裝置。
    """
    generic_error = '驗證碼錯誤或已過期，請重新申請變更 Email'
    with transaction.atomic():
        request = (
            EmailChangeRequest.objects.select_for_update()
            .filter(used_at__isnull=True, **_owner_filter(account))
            .order_by('-created_at')
            .first()
        )
        if not request or request.expires_at < timezone.now() or request.failed_attempts >= EMAIL_CHANGE_MAX_ATTEMPTS:
            return generic_error, None
        if not constant_time_compare(request.code, hash_code(str(code or '').strip())):
            request.failed_attempts += 1
            request.save(update_fields=['failed_attempts'])
            return '驗證碼錯誤', None
        # 申請到驗證之間，這個信箱可能被別人註冊走了
        if email_in_use(account, request.new_email):
            request.used_at = timezone.now()
            request.save(update_fields=['used_at'])
            return '這個 Email 已經被其他帳號使用', None

        type(account).objects.select_for_update().filter(pk=account.pk).first()
        old_email = account.email
        account.email = request.new_email
        account.token_version += 1
        account.save(update_fields=['email', 'token_version'])
        request.used_at = timezone.now()
        request.save(update_fields=['used_at'])

    notify_email_change(name, old_email, account.email)
    return None, old_email

