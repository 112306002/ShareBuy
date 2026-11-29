"""
登入、註冊、忘記密碼 API 的 Cloudflare Turnstile 機器人驗證。

rate_limit.py 只能擋同一個 IP 或同一個 email 一直送；機器人換很多 IP、用很多不同 email
大量註冊或觸發寄信時擋不住，所以這幾支 API 還要再過 Turnstile。

前端放 Turnstile 元件，通過後拿到一次性的 token，跟表單一起用 turnstileToken 欄位送來，
這裡再拿 secret key 去 Cloudflare 確認 token 是真的。

- 沒設定 TURNSTILE_SECRET_KEY 時整個關閉（本機開發、跑測試、壓力測試用）
- Cloudflare 本身連不上時放行並記 log：這種情況機器人無法自己製造，還有 rate_limit 擋著，
  不要因為 Cloudflare 故障就讓所有人都不能登入
"""
import logging

import requests
from django.conf import settings
from django.http import JsonResponse

from api.auth_tokens import _api_path, _request_values
from api.rate_limit import _client_ip

logger = logging.getLogger(__name__)

VERIFY_URL = 'https://challenges.cloudflare.com/turnstile/v0/siteverify'
TOKEN_FIELD = 'turnstileToken'

PROTECTED_PATHS = {
    'user/login',
    'vendor/auth/login',
    'platform/login',

    'user/signUp',
    'vendor/auth/register',

    'user/password/forgot',
    'vendor/auth/password/forgot',
    'platform/password/forgot',
}

FAILED_MESSAGE = '機器人驗證未通過，請重新完成驗證後再送出'


def _token(request):
    for key, value in _request_values(request):
        if key == TOKEN_FIELD and isinstance(value, str):
            return value.strip()
    return ''


def verify_token(token, remote_ip=''):
    """token 有效回傳 True。Cloudflare 連不上時也回傳 True（見檔案開頭說明）。"""
    if not token:
        return False
    data = {'secret': settings.TURNSTILE_SECRET_KEY, 'response': token}
    if remote_ip:
        data['remoteip'] = remote_ip
    try:
        response = requests.post(VERIFY_URL, data=data, timeout=5)
        response.raise_for_status()
        result = response.json()
    except (requests.RequestException, ValueError) as error:
        logger.warning('Turnstile 驗證服務連線失敗，這次先放行：%s', error)
        return True
    if not result.get('success'):
        logger.info('Turnstile 驗證未通過：%s', result.get('error-codes'))
        return False
    return True


class TurnstileMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if (
            settings.TURNSTILE_SECRET_KEY
            and request.method == 'POST'
            and _api_path(request) in PROTECTED_PATHS
            and not verify_token(_token(request), _client_ip(request))
        ):
            return JsonResponse({'success': False, 'err': FAILED_MESSAGE}, status=400)
        return self.get_response(request)
