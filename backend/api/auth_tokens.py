"""
登入驗證：廠商、平台管理員、消費者／KOC 三種身分。

以前所有 API 都只看參數裡的 vendor_id／Admin_id／User_id 認人，知道別人的編號
就能冒用對方（例如拿客服的 Admin_id 呼叫退款、拿別人的 User_id 看訂單）。現在：

1. 登入成功時發一組簽章過的 token（JWT，有效期 TOKEN_LIFETIME；平台管理員較短，見
   ADMIN_TOKEN_LIFETIME，前端另外有閒置 30 分鐘自動登出），裡面記著身分
   （role）、編號，以及目前密碼雜湊的指紋：改密碼、重設密碼後舊 token 全部失效。
   前端每個請求放在 Authorization: Bearer <token>。
2. AuthTokenMiddleware 依網址統一檢查（規則見 RULES）：
   - 該身分專用的 API 沒帶有效 token → 401（login_required），前端導回登入頁
   - 參數裡的編號（vendor_id、Admin_id、User_id…）跟 token 不是同一人 → 403
   通過後把登入者記在 request.auth_vendor_id／auth_admin_id／auth_user_id；
   只帶物件編號（訂單、任務、聊天室）的 API 用 current_user_id(request) 確認資料是不是登入者的。
3. 平台管理員停用（status 是 inactive／disabled 等）後，token 也跟著失效。

ERP 串接（/erp/v1/...）用廠商自己產生的 API 金鑰，不走這裡（見 api/erp_api.py）；
綠界的伺服器回呼（付款、物流通知）也不需要 token，靠 CheckMacValue 驗證。
"""
import hashlib
import json
from datetime import timedelta

from django.http import JsonResponse

TOKEN_LIFETIME = timedelta(days=7)
# 平台管理員能撥款、退款、改權限，登入最多維持一個工作天，時間到就要重新登入
ADMIN_TOKEN_LIFETIME = timedelta(hours=8)

VENDOR, ADMIN, USER = 'vendor', 'admin', 'user'

# 登入前就要呼叫、不需要 token 的 API
PUBLIC_PATHS = {
    'vendor/auth/register', 'vendor/auth/login', 'vendor/auth/verifyEmail', 'vendor/auth/resendVerification',
    'vendor/auth/password/forgot', 'vendor/auth/password/reset',
    'platform/login', 'platform/password/forgot', 'platform/password/reset',
    # 管理員登入第二步（email 驗證碼），靠第一步發的 challenge 認人（見 api/admin_mfa.py）
    'platform/login/verify', 'platform/login/resend',
    'user/signUp', 'user/login', 'user/password/forgot', 'user/password/reset',
    'user/verifyEmail', 'user/resendVerification',
    # 商城公開頁面：商品、分類、店家頁
    'consumer/products', 'consumer/vendor/store', 'consumer/product/categories',
    'consumer/product/detail', 'consumer/product/campaign',
    # 商品簡介附件（型錄 PDF）轉送給商品頁的 pdf.js 繪製，訪客也要看得到
    'consumer/product/descriptionFile',
    # 綠界的伺服器回呼與導回頁（靠 CheckMacValue 驗證）
    'payments/ecpay/notify', 'payments/ecpay/result', 'payments/ecpay/client-back',
}

# 每種身分在參數裡用來表示「我是誰」的欄位名稱
CLAIM_FIELDS = {
    VENDOR: ('vendor_id',),
    ADMIN: ('Admin_id', 'admin_id'),
    USER: ('user_id', 'User_id'),
}

# 網址前綴 → 需要哪種身分。通知 API 兩種身分共用，看帶的是 vendor_id 還是 user_id
RULES = (
    ('vendor/', VENDOR),
    ('platform/', ADMIN),
    ('consumer/', USER),
    ('koc/', USER),
    ('user/', USER),
    ('payments/', USER),
)
SHARED_PREFIXES = ('notifications/',)


# 只擋明確停用的帳號；正式資料庫裡手動建立的帳號 status 可能是空的或大小寫不一，不能一律要求 'active'
DISABLED_ADMIN_STATUSES = {'inactive', 'disabled', 'suspended', '停用'}


def is_admin_disabled(admin):
    return (admin.status or '').strip().lower() in DISABLED_ADMIN_STATUSES


def _fingerprint(password_hash):
    return hashlib.sha256((password_hash or '').encode('utf-8')).hexdigest()[:16]


def _load_subject(role, subject_id):
    """回傳 (編號, 密碼雜湊, token 版本號)；帳號不存在或已停用回傳 None。"""
    from api.models import Admins, User, Vendor

    if role == VENDOR:
        obj = Vendor.objects.filter(vendor_id=subject_id).only('vendor_id', 'password', 'token_version').first()
        return (obj.vendor_id, obj.password, obj.token_version) if obj else None
    if role == ADMIN:
        obj = Admins.objects.filter(admin_id=subject_id).only('admin_id', 'password', 'status').first()
        if not obj or is_admin_disabled(obj):
            return None
        return (obj.admin_id, obj.password, 0)
    if role == USER:
        obj = User.objects.filter(user_id=subject_id).only('user_id', 'password', 'token_version').first()
        return (obj.user_id, obj.password, obj.token_version) if obj else None
    return None


def issue_token(role, subject_id, password_hash, lifetime=TOKEN_LIFETIME, version=0):
    from rest_framework_simplejwt.tokens import AccessToken

    token = AccessToken()
    token.set_exp(lifetime=lifetime)
    token['role'] = role
    token['sub_id'] = str(subject_id)
    token['pwd'] = _fingerprint(password_hash)
    token['ver'] = version
    return str(token)


def issue_vendor_token(vendor):
    return issue_token(VENDOR, vendor.vendor_id, vendor.password, version=vendor.token_version)


def issue_admin_token(admin):
    return issue_token(ADMIN, admin.admin_id, admin.password, lifetime=ADMIN_TOKEN_LIFETIME)


def issue_user_token(user):
    return issue_token(USER, user.user_id, user.password, version=user.token_version)


def verify_token(raw_token):
    """回傳 (role, 編號)；token 無效、過期、帳號停用或密碼改過就回傳 None。"""
    from rest_framework_simplejwt.exceptions import TokenError
    from rest_framework_simplejwt.tokens import AccessToken

    try:
        token = AccessToken(raw_token)
    except TokenError:
        return None
    role, subject_id = token.get('role'), token.get('sub_id')
    if role not in CLAIM_FIELDS or not subject_id:
        return None
    subject = _load_subject(role, subject_id)
    if not subject or token.get('pwd') != _fingerprint(subject[1]):
        return None
    # 這個欄位上線前發的 token 沒有 ver，視為 0，部署時不會把所有人登出
    if token.get('ver', 0) != subject[2]:
        return None
    return role, str(subject[0])


def _identity_from_header(request):
    header = request.META.get('HTTP_AUTHORIZATION', '')
    raw_token = header[len('Bearer '):].strip() if header.startswith('Bearer ') else ''
    return verify_token(raw_token) if raw_token else None


def current_id(request, role):
    """
    登入者的編號（沒登入或不是這個身分回傳 None）。
    平常由 AuthTokenMiddleware 先算好放在 request.auth_<role>_id；
    沒經過 middleware 的呼叫（例如直接呼叫 view 的測試）就自己從 Authorization 標頭解。
    """
    cached = getattr(request, f'auth_{role}_id', None)
    if cached is not None:
        return cached
    if getattr(request, '_auth_identity_resolved', False):
        return None
    identity = _identity_from_header(request)
    request._auth_identity_resolved = True
    if identity:
        setattr(request, f'auth_{identity[0]}_id', identity[1])
        return identity[1] if identity[0] == role else None
    return None


def cron_token_valid(request):
    """排程呼叫（GitHub Actions）帶的 X-Cron-Token 對不對。沒設定 VENDOR_PAYOUT_CRON_TOKEN 時一律不通過。
    用 constant_time_compare，不要用 == / !=，避免從回應時間猜出 token。"""
    from django.conf import settings
    from django.utils.crypto import constant_time_compare

    expected = getattr(settings, 'VENDOR_PAYOUT_CRON_TOKEN', None)
    received = request.headers.get('X-Cron-Token')
    return bool(expected) and bool(received) and constant_time_compare(received, expected)


def current_user_id(request):
    return current_id(request, USER)


def _api_path(request):
    """去掉開頭的 / 和 api/：api.urls 同時掛在 /api/ 和根目錄，兩種網址都要檢查。"""
    path = request.path.lstrip('/')
    if path.startswith('api/'):
        path = path[len('api/'):]
    return path.rstrip('/')


def _request_values(request):
    """把 query string、JSON body、表單合成一份 [(欄位, 值)]，用來找參數裡的身分編號。"""
    pairs = list(request.GET.items())
    if request.method not in ('GET', 'HEAD', 'OPTIONS'):
        content_type = request.META.get('CONTENT_TYPE', '')
        if content_type.startswith('application/json'):
            try:
                body = json.loads(request.body or b'{}')
            except (ValueError, UnicodeDecodeError):
                body = None
            if isinstance(body, dict):
                pairs.extend(body.items())
        elif content_type.startswith(('multipart/form-data', 'application/x-www-form-urlencoded')):
            # DRF 支援 middleware 先讀過 request.POST，之後 request.data 仍然拿得到表單與檔案
            pairs.extend(request.POST.items())
    return pairs


def _claimed_ids(pairs, role):
    fields = CLAIM_FIELDS[role]
    return {str(value) for key, value in pairs if key in fields and value not in (None, '')}


def _koc_ids_belong_to(pairs, user_id):
    """KOC 申請任務用 koc_id（KOC 資料表的編號）表示自己，要對到登入的使用者。"""
    from api.models import KOC

    koc_ids = {str(value) for key, value in pairs if key == 'koc_id' and value not in (None, '')}
    if not koc_ids:
        return True
    owned = set(KOC.objects.filter(koc_id__in=koc_ids, user_id=user_id).values_list('koc_id', flat=True))
    return owned == koc_ids


def _error(message, http_status, **extra):
    return JsonResponse({'success': False, 'err': message, **extra}, status=http_status)


def _required_role(path, pairs):
    if path in PUBLIC_PATHS:
        return None
    for prefix, role in RULES:
        if path.startswith(prefix):
            return role
    if path.startswith(SHARED_PREFIXES):
        if _claimed_ids(pairs, VENDOR):
            return VENDOR
        if _claimed_ids(pairs, USER):
            return USER
    return None


class AuthTokenMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        request.auth_vendor_id = request.auth_admin_id = request.auth_user_id = None
        if request.method == 'OPTIONS':  # CORS 預檢請求不帶 Authorization
            return self.get_response(request)

        identity = _identity_from_header(request)
        request._auth_identity_resolved = True
        if identity:
            role, subject_id = identity
            setattr(request, f'auth_{role}_id', subject_id)

        path = _api_path(request)
        pairs = _request_values(request) if (path.startswith(tuple(p for p, _ in RULES) + SHARED_PREFIXES)) else []
        # 共用的 API 只能帶其中一種身分：同時帶的話這裡只會檢查 vendor_id，
        # view 卻可能用 user_id 查，等於廠商可以看別人的通知
        if path.startswith(SHARED_PREFIXES) and _claimed_ids(pairs, VENDOR) and _claimed_ids(pairs, USER):
            return _error('vendor_id 和 user_id 只能帶其中一個', 400)
        required = _required_role(path, pairs)
        if not required:
            return self.get_response(request)

        subject_id = getattr(request, f'auth_{required}_id')
        if not subject_id:
            # login_required 讓前端分得出「要重新登入」和一般的 401（例如改密碼時目前密碼打錯）
            return _error('登入已過期，請重新登入', 401, login_required=True, login_role=required)
        if any(value != subject_id for value in _claimed_ids(pairs, required)):
            return _error('沒有權限存取其他帳號的資料', 403)
        if required == USER and not _koc_ids_belong_to(pairs, subject_id):
            return _error('沒有權限存取其他帳號的資料', 403)

        return self.get_response(request)
