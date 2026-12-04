"""
登入、註冊、驗證碼相關 API 的次數限制。

這些 API 不用登入就能呼叫，沒有限制的話：
- 登入：可以一直猜密碼
- 驗證碼、重設密碼：驗證碼只有 6 位數，一直猜遲早猜中，等於可以重設別人的密碼
- 註冊、重寄驗證信、忘記密碼：可以被拿來大量寄信，SendGrid 免費額度一下就用完

每支 API 同時用兩種方式計算（規則見 RULES）：
- 同一個 IP：擋單一來源大量嘗試。學校網路很多人共用同一個 IP，所以上限放寬
- 同一個 email：擋針對某個帳號的嘗試，換 IP 也沒用
任何一種超過上限就回 429，格式跟其他 API 一樣是 {success, err}，前端直接顯示 err。

計數存在 Django cache（預設是每個 process 自己的記憶體）：gunicorn 只開 1 個 worker
時剛好是全站共用；重新部署後會歸零。
"""
import hashlib
import sys
import time

from django.core.cache import cache
from django.http import JsonResponse

from api.auth_tokens import _api_path, _request_values

LOGIN = (('ip', 20, 60), ('email', 10, 10 * 60))
SEND_EMAIL = (('ip', 30, 10 * 60), ('email', 5, 10 * 60))
CHECK_CODE = (('ip', 30, 10 * 60), ('email', 10, 10 * 60))

# 網址 → [(計算方式, 次數上限, 幾秒內)]
RULES = {
    'user/login': LOGIN,
    'vendor/auth/login': LOGIN,
    'platform/login': LOGIN,

    'user/signUp': SEND_EMAIL,
    'user/resendVerification': SEND_EMAIL,
    'user/password/forgot': SEND_EMAIL,
    'vendor/auth/register': SEND_EMAIL,
    'vendor/auth/resendVerification': SEND_EMAIL,
    'vendor/auth/password/forgot': SEND_EMAIL,
    'platform/password/forgot': SEND_EMAIL,
    'platform/login/resend': SEND_EMAIL,

    'user/verifyEmail': CHECK_CODE,
    'user/password/reset': CHECK_CODE,
    'vendor/auth/verifyEmail': CHECK_CODE,
    'vendor/auth/password/reset': CHECK_CODE,
    'platform/password/reset': CHECK_CODE,
    'platform/login/verify': CHECK_CODE,
}

# 平台管理員登入用的欄位是 Email，其他都是 email
EMAIL_FIELDS = ('email', 'Email')


def _client_ip(request):
    # Render 前面有一層 proxy，REMOTE_ADDR 會是 proxy 的 IP，要先看 X-Forwarded-For
    forwarded = request.META.get('HTTP_X_FORWARDED_FOR', '')
    if forwarded:
        return forwarded.split(',')[0].strip()
    return request.META.get('REMOTE_ADDR', '')


def _email(request):
    for key, value in _request_values(request):
        if key in EMAIL_FIELDS and isinstance(value, str) and value.strip():
            return value.strip().lower()
    return None


def _hit(path, kind, value, limit, seconds):
    """這次請求記一筆；超過上限回傳還要等幾秒，沒超過回傳 None。"""
    now = time.time()
    window = int(now // seconds)
    # email 不直接當 cache key（長度、特殊字元），先雜湊
    digest = hashlib.sha256(value.encode('utf-8')).hexdigest()[:32]
    key = f'rl:{path}:{kind}:{digest}:{window}'

    if cache.add(key, 1, timeout=seconds):
        count = 1
    else:
        try:
            count = cache.incr(key)
        except ValueError:
            # 剛好在 add 跟 incr 之間過期
            cache.add(key, 1, timeout=seconds)
            count = 1

    if count > limit:
        return int(seconds - now % seconds) + 1
    return None


def _wait_message(wait_seconds):
    if wait_seconds < 60:
        return f'嘗試次數過多，請 {wait_seconds} 秒後再試'
    return f'嘗試次數過多，請約 {(wait_seconds + 59) // 60} 分鐘後再試'


class RateLimitMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response
        # 跑測試時不限制：同一個 email 會在很多測試裡重複註冊、登入
        self.enabled = 'test' not in sys.argv[1:2]

    def __call__(self, request):
        if self.enabled and request.method == 'POST':
            path = _api_path(request)
            rules = RULES.get(path)
            if rules:
                values = {'ip': _client_ip(request), 'email': _email(request)}
                wait = 0
                for kind, limit, seconds in rules:
                    if values[kind]:
                        wait = max(wait, _hit(path, kind, values[kind], limit, seconds) or 0)
                if wait:
                    response = JsonResponse({'success': False, 'err': _wait_message(wait)}, status=429)
                    response['Retry-After'] = str(wait)
                    return response
        return self.get_response(request)
