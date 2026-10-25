"""
測試共用：帶登入 token 的 Client／request。

API 會經過 AuthTokenMiddleware（api/auth_tokens.py）檢查 token，
AuthClient 依網址自動帶上對應身分（廠商／平台管理員／消費者）的 token；
直接呼叫 view 的測試用 auth_header() 把 token 放進 RequestFactory 的標頭。
"""
from django.test import Client

from api.auth_tokens import issue_admin_token, issue_user_token, issue_vendor_token


def auth_header(obj):
    """依物件類型發 token，回傳可以直接 ** 展開給 Client／RequestFactory 的標頭。"""
    from api.models import Admins, User, Vendor

    if isinstance(obj, Vendor):
        token = issue_vendor_token(obj)
    elif isinstance(obj, Admins):
        token = issue_admin_token(obj)
    elif isinstance(obj, User):
        token = issue_user_token(obj)
    else:
        raise TypeError(f'不支援的身分：{obj!r}')
    return {'HTTP_AUTHORIZATION': f'Bearer {token}'}


class AuthClient(Client):
    def __init__(self, *, user=None, vendor=None, admin=None, **defaults):
        super().__init__(**defaults)
        self.identities = {'user': user, 'vendor': vendor, 'admin': admin}

    def _role_for(self, path, query, body):
        path = path.lstrip('/')
        if path.startswith('api/'):
            path = path[len('api/'):]
        if path.startswith('vendor/'):
            return 'vendor'
        if path.startswith('platform/'):
            return 'admin'
        if path.startswith(('consumer/', 'koc/', 'user/', 'payments/')):
            return 'user'
        if path.startswith('notifications/'):
            return 'vendor' if ('vendor_id' in query or b'vendor_id' in body) else 'user'
        return None

    def request(self, **request):
        if 'HTTP_AUTHORIZATION' not in request:
            body = request.get('wsgi.input')
            body_bytes = body.read() if body is not None else b''
            if body is not None:
                from django.test.client import FakePayload
                request['wsgi.input'] = FakePayload(body_bytes)
            role = self._role_for(request.get('PATH_INFO', ''), request.get('QUERY_STRING', ''), body_bytes)
            identity = self.identities.get(role) if role else None
            if identity is not None:
                request.update(auth_header(identity))
        return super().request(**request)


def _default_vendor(vendor_id='V00001'):
    """有些舊測試只在商品上寫 vendor_id、沒有建 Vendor；發廠商 token 需要真的有這個廠商。"""
    from api.models import Vendor

    return Vendor.objects.filter(vendor_id=vendor_id).first() or Vendor.objects.create(
        vendor_id=vendor_id, company_name='測試廠商', contact_name='廠商聯絡人',
        email=f'{vendor_id.lower()}@auth-client.test', password='x', tax_id='12345678',
    )


def with_auth_client(cls):
    """
    類別裝飾器：原本的 setUp 跑完後，把 self.client 換成 AuthClient，
    身分取自測試裡的 self.user、self.vendor（沒有就用 V00001）、self.admin／self.support_admin。
    """
    original_setup = cls.setUp

    def setUp(self):
        original_setup(self)
        self.client = AuthClient(
            user=getattr(self, 'user', None),
            vendor=getattr(self, 'vendor', None) or _default_vendor(),
            admin=getattr(self, 'admin', None) or getattr(self, 'support_admin', None),
        )

    cls.setUp = setUp
    return cls
