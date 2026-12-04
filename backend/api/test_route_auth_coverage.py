"""
確保新加的 API 不會不小心變成「不用登入就能呼叫」。

AuthTokenMiddleware（api/auth_tokens.py）是依網址前綴決定要不要登入：vendor/、platform/、
consumer/、koc/、user/、payments/ 開頭的才檢查。DRF 的預設權限是 AllowAny，所以網址
不在這些前綴底下的 API，**預設就是公開的**，而且不會有任何錯誤或警告。

這個測試把所有路由列出來，每一條都必須是下面其中一種，否則失敗：
1. 在 RULES 的前綴底下（middleware 會要求登入）
2. 在 SHARED_PREFIXES 底下（通知 API，依帶的編號決定身分）
3. 在 PUBLIC_PATHS（登入前就要用的 API，例如登入、註冊、商城公開頁）
4. 在下面的 SELF_AUTHENTICATED，並寫明它自己用什麼方式驗證
5. 只在 DEBUG（本機開發）才會掛上的路由

另外也檢查 PUBLIC_PATHS、SELF_AUTHENTICATED 沒有已經不存在的路徑：
留著過期的公開名單，之後有人剛好用同一個網址開新 API，就會直接變成公開。
"""
import importlib
import re

from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import URLPattern, URLResolver, get_resolver

from api.auth_tokens import PUBLIC_PATHS, RULES, SHARED_PREFIXES, issue_vendor_token

# 不走 middleware 的身分驗證、自己驗證的路由。新增前請確認 view 裡真的有檢查。
SELF_AUTHENTICATED = {
    'erp/v1/orders': '廠商自己產生的 ERP API 金鑰（api/erp_api.py）',
    'erp/v1/orders/<str:order_id>': '廠商自己產生的 ERP API 金鑰（api/erp_api.py）',
    'cron/completeDueOrders': 'X-Cron-Token（auth_tokens.cron_token_valid）',
    'shipping/ecpay/status/callback': '綠界伺服器回呼，驗 CheckMacValue',
    'shipping/ecpay/return/callback': '綠界伺服器回呼，驗 CheckMacValue',
    'shipping/ecpay/map': '只產生導向綠界選店頁的表單，不讀寫資料',
    'shipping/ecpay/map/callback': '綠界選店完成後導回前端，只轉送門市資料，不讀寫資料',
    'link/<str:promotion_code>': 'KOC 推廣短連結，本來就要公開',
    'r/<str:promotion_code>': 'KOC 推廣短連結，本來就要公開',
}

# config/urls.py 只在 DEBUG 時掛上的路由（Django 內建後台、內建 JWT 登入、上傳檔案）
DEBUG_ONLY_PREFIXES = ('admin', 'auth/login', 'auth/refresh', 'media/')

PROTECTED_PREFIXES = tuple(prefix for prefix, _ in RULES)


def _walk(patterns, prefix=''):
    for pattern in patterns:
        if isinstance(pattern, URLResolver):
            yield from _walk(pattern.url_patterns, prefix + str(pattern.pattern))
        elif isinstance(pattern, URLPattern):
            yield prefix + str(pattern.pattern)


def _normalize(route):
    """跟 auth_tokens._api_path 一樣：去掉開頭的 api/ 和結尾的 /"""
    route = route.lstrip('^').rstrip('$').lstrip('/')
    if route.startswith('api/'):
        route = route[len('api/'):]
    return route.rstrip('/')


def _all_routes(urlconf=None):
    return {_normalize(route) for route in _walk(get_resolver(urlconf).url_patterns)}


def _route_matches(listed_path, routes):
    """PUBLIC_PATHS 存的是實際網址，路由可能帶 <參數>，兩種都要比得到"""
    if listed_path in routes:
        return True
    for route in routes:
        if '<' in route:
            regex = re.sub(r'<[^>]+>', r'[^/]+', re.escape(route))
            if re.fullmatch(regex, listed_path):
                return True
    return False


class RouteAuthCoverageTests(SimpleTestCase):

    def test_every_route_requires_login_or_is_explicitly_public(self):
        unprotected = sorted(
            route for route in _all_routes()
            if not route.startswith(PROTECTED_PREFIXES)
            and not route.startswith(SHARED_PREFIXES)
            and route not in PUBLIC_PATHS
            and route not in SELF_AUTHENTICATED
            and not route.startswith(DEBUG_ONLY_PREFIXES)
        )
        self.assertEqual(
            unprotected, [],
            '\n這些路由不用登入就能呼叫。請把網址放到 vendor/、platform/、consumer/、koc/、user/、payments/ '
            '其中一個前綴底下；確定要公開的話，加進 api/auth_tokens.py 的 PUBLIC_PATHS，'
            '或在這個測試的 SELF_AUTHENTICATED 寫明它自己怎麼驗證身分。',
        )

    def test_public_lists_have_no_stale_paths(self):
        routes = _all_routes()
        stale = sorted(path for path in PUBLIC_PATHS if not _route_matches(path, routes))
        self.assertEqual(stale, [], '\nPUBLIC_PATHS 裡這些路徑已經沒有對應的路由，請刪掉')
        stale = sorted(path for path in SELF_AUTHENTICATED if path not in routes)
        self.assertEqual(stale, [], '\nSELF_AUTHENTICATED 裡這些路徑已經沒有對應的路由，請刪掉')

    def test_debug_only_routes_are_absent_in_production(self):
        import config.urls

        try:
            with override_settings(DEBUG=False):
                importlib.reload(config.urls)
                routes = _all_routes(config.urls)
            leaked = sorted(route for route in routes if route.startswith(DEBUG_ONLY_PREFIXES))
            self.assertEqual(leaked, [], '\n這些只給本機開發的路由在正式環境（DEBUG=False）也會掛上')
        finally:
            importlib.reload(config.urls)


class SharedPrefixMixedIdentityTests(TestCase):
    """通知 API 同時帶 vendor_id 和 user_id 時，middleware 只會檢查 vendor_id，
    view 卻用 user_id 查，廠商就能看到別人的通知。現在同時帶兩個直接擋掉。"""

    def setUp(self):
        from api.models import Notification, User, Vendor

        self.vendor = Vendor.objects.create(vendor_id='V00001', company_name='廠商', contact_name='x',
                                            email='v@route.test', password='x', tax_id='1', status='approved')
        self.victim = User.objects.create(role='consumer', name='消費者', email='u@route.test', password='x', phone='09')
        Notification.objects.create(user=self.victim, category='order', title='訂單已出貨', body='秘密內容')
        self.auth = {'HTTP_AUTHORIZATION': f'Bearer {issue_vendor_token(self.vendor)}'}

    def test_vendor_cannot_read_user_notifications_by_adding_user_id(self):
        res = self.client.get('/api/notifications/list',
                              {'vendor_id': self.vendor.vendor_id, 'user_id': self.victim.user_id}, **self.auth)
        self.assertEqual(res.status_code, 400)
        self.assertNotIn('秘密內容', res.content.decode())

    def test_vendor_cannot_mark_user_notifications_read(self):
        from api.models import Notification

        notification = Notification.objects.get(user=self.victim)
        res = self.client.post('/api/notifications/markRead', {
            'vendor_id': self.vendor.vendor_id, 'user_id': self.victim.user_id,
            'notification_id': notification.notification_id,
        }, content_type='application/json', **self.auth)
        self.assertEqual(res.status_code, 400)
        notification.refresh_from_db()
        self.assertFalse(notification.is_read)

    def test_vendor_can_still_read_own_notifications(self):
        res = self.client.get('/api/notifications/list', {'vendor_id': self.vendor.vendor_id}, **self.auth)
        self.assertEqual(res.status_code, 200, res.content)
