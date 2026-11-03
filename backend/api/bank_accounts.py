"""KOC、廠商銀行帳號的遮蔽和變更檢查。

畫面和一般 API 只給末五碼；完整帳號只有平台財務的撥款 CSV 匯出（KOC、廠商）拿得到（會留操作紀錄）。
改帳號等於改錢要匯去哪裡，token 被偷也不能直接改，所以要重新輸入密碼。
"""
from django.contrib.auth.hashers import check_password
from rest_framework import serializers
from rest_framework.response import Response

from api.rate_limit import _hit, _wait_message

# 登入有次數限制，這裡沒有的話拿到 token 的人可以改打這支 API 猜密碼
PASSWORD_ATTEMPT_LIMIT = 10
PASSWORD_ATTEMPT_SECONDS = 10 * 60


def mask_bank_account(value):
    if not value:
        return ''
    return f'****{value[-5:]}' if len(value) > 5 else '****'


def validate_bank_account_input(value):
    # 遮蔽後的文字不能被當成新帳號存回去
    if value and '*' in value:
        raise serializers.ValidationError('請輸入完整的銀行帳號')
    return value


def bank_info_changed(current, submitted):
    """current 是 {欄位名稱: 現在的值}，submitted 是 request.data；沒送的欄位視為不變更"""
    for field, value in current.items():
        new_value = submitted.get(field)
        if new_value is not None and str(new_value).strip() != (value or '').strip():
            return True
    return False


def deny_bank_change(account_key, password_hash, password):
    """密碼正確回傳 None，否則回傳要給前端的錯誤 Response"""
    wait = _hit('bank-change', 'account', account_key, PASSWORD_ATTEMPT_LIMIT, PASSWORD_ATTEMPT_SECONDS)
    if wait:
        return Response({'success': False, 'err': _wait_message(wait)}, status=429, headers={'Retry-After': str(wait)})
    if not isinstance(password, str) or not password:
        return Response({'success': False, 'err': '變更銀行帳戶需要輸入目前密碼'}, status=400)
    if not check_password(password, password_hash):
        return Response({'success': False, 'err': '目前密碼不正確'}, status=401)
    return None
