"""KOC、廠商銀行帳號的遮蔽和變更檢查。

畫面和一般 API 只給末五碼；完整帳號只有平台財務的撥款 CSV 匯出（KOC、廠商）拿得到（會留操作紀錄）。
改帳號等於改錢要匯去哪裡，token 被偷也不能直接改，所以要重新輸入密碼，改完也會寄信通知本人。
"""
import logging

from django.contrib.auth.hashers import check_password
from rest_framework import serializers
from rest_framework.response import Response

from api.emails import send_bank_account_changed_email
from api.rate_limit import _hit, _wait_message

logger = logging.getLogger(__name__)

# 只能選這些銀行，要和前端 frontend/src/bankCodes.js 的清單一致
BANK_CODES = frozenset({
    '004', '005', '006', '007', '008', '009', '011', '012', '013', '015', '016', '017', '021',
    '048', '050', '052', '053', '054', '081', '101', '102', '103', '108', '118', '147',
    '803', '805', '806', '807', '808', '809', '810', '812', '816', '822', '823', '824', '826',
})

# 登入有次數限制，這裡沒有的話拿到 token 的人可以改打這支 API 猜密碼
PASSWORD_ATTEMPT_LIMIT = 10
PASSWORD_ATTEMPT_SECONDS = 10 * 60


def mask_bank_account(value):
    if not value:
        return ''
    return f'****{value[-5:]}' if len(value) > 5 else '****'


def validate_bank_account_input(value):
    # 只能是數字，銀行代碼另外一格；遮蔽後的文字（****12345）也會在這裡被擋下
    if value and not (value.isascii() and value.isdigit()):
        raise serializers.ValidationError('帳戶號碼只能輸入數字，請輸入完整的帳戶號碼')
    return value


def validate_bank_code_input(value):
    if value and value not in BANK_CODES:
        raise serializers.ValidationError('請從清單選擇銀行')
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


def notify_bank_change(name, emails, bank_code, bank_account):
    # 一起改 email 時舊信箱也要收到，否則本人不會知道。寄信失敗不影響已存好的帳戶
    recipients = list(dict.fromkeys(email for email in emails if email))
    try:
        send_bank_account_changed_email(name, recipients, bank_code, mask_bank_account(bank_account))
    except Exception:
        logger.exception('銀行帳戶變更通知信寄送失敗')
