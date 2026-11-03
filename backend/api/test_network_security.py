import os
import tempfile

from django.core.exceptions import ImproperlyConfigured
from django.test import SimpleTestCase, TestCase, override_settings

from config.network_security import allowed_hosts, cors_allowed_origins, database_ssl_options

PUBLIC_URL = '/api/user/login'
PROD_ORIGIN = 'https://sharebuy.onrender.com'


class AllowedHostsTests(SimpleTestCase):
    def test_debug_allows_any_host(self):
        self.assertEqual(allowed_hosts(True, {}), ['*'])

    def test_production_never_allows_any_host(self):
        self.assertNotIn('*', allowed_hosts(False, {}))

    def test_production_includes_current_backend(self):
        self.assertIn('sharebuy-backend.onrender.com', allowed_hosts(False, {}))

    def test_render_hostname_and_extra_hosts_are_added(self):
        hosts = allowed_hosts(False, {
            'RENDER_EXTERNAL_HOSTNAME': 'new-backend.onrender.com',
            'ALLOWED_HOSTS': 'api.example.com, api2.example.com',
        })
        for host in ('new-backend.onrender.com', 'api.example.com', 'api2.example.com'):
            self.assertIn(host, hosts)


class CorsOriginsTests(SimpleTestCase):
    def test_production_includes_current_frontend(self):
        self.assertIn(PROD_ORIGIN, cors_allowed_origins(False, {}))

    def test_production_excludes_localhost(self):
        self.assertNotIn('http://localhost:5173', cors_allowed_origins(False, {}))

    def test_frontend_base_url_trailing_slash_is_removed(self):
        origins = cors_allowed_origins(False, {'FRONTEND_BASE_URL': 'https://shop.example.com/'})
        self.assertIn('https://shop.example.com', origins)

    def test_no_duplicates(self):
        origins = cors_allowed_origins(False, {'FRONTEND_BASE_URL': PROD_ORIGIN, 'CORS_ALLOWED_ORIGINS': PROD_ORIGIN})
        self.assertEqual(origins.count(PROD_ORIGIN), 1)


class DatabaseSslOptionsTests(SimpleTestCase):
    def test_without_ca_tls_stays_on(self):
        # 空 dict 會讓 PyMySQL 完全不用 TLS
        self.assertTrue(database_ssl_options('/tmp', {}))

    def test_ca_enables_certificate_and_hostname_checks(self):
        with tempfile.NamedTemporaryFile(suffix='.pem') as ca:
            options = database_ssl_options('/tmp', {'DB_SSL_CA': ca.name})
        self.assertEqual(options, {'ca': ca.name, 'check_hostname': True, 'verify_mode': True})

    def test_relative_ca_path_uses_base_dir(self):
        with tempfile.TemporaryDirectory() as base_dir:
            open(os.path.join(base_dir, 'ca.pem'), 'w').close()
            options = database_ssl_options(base_dir, {'DB_SSL_CA': 'ca.pem'})
        self.assertEqual(options['ca'], os.path.join(base_dir, 'ca.pem'))

    def test_missing_ca_file_fails_instead_of_skipping_verification(self):
        with self.assertRaises(ImproperlyConfigured):
            database_ssl_options('/tmp', {'DB_SSL_CA': '/no/such/ca.pem'})


# 本機 .env 可能開著 DEBUG，settings.py 算出來的是開發設定，這裡明確指定正式環境的值
@override_settings(
    ALLOWED_HOSTS=allowed_hosts(False, {}) + ['testserver'],
    CORS_ALLOW_ALL_ORIGINS=False,
    CORS_ALLOWED_ORIGINS=cors_allowed_origins(False, {}),
    SECURE_HSTS_SECONDS=31536000,
)
class NetworkSecurityRequestTests(TestCase):
    def test_unknown_host_is_rejected(self):
        self.assertEqual(self.client.post(PUBLIC_URL, HTTP_HOST='evil.example').status_code, 400)

    def test_known_origin_gets_cors_header(self):
        response = self.client.options(
            PUBLIC_URL, HTTP_ORIGIN=PROD_ORIGIN, HTTP_ACCESS_CONTROL_REQUEST_METHOD='POST',
        )
        self.assertEqual(response.headers.get('Access-Control-Allow-Origin'), PROD_ORIGIN)

    def test_unknown_origin_gets_no_cors_header(self):
        response = self.client.options(
            PUBLIC_URL, HTTP_ORIGIN='https://evil.example', HTTP_ACCESS_CONTROL_REQUEST_METHOD='POST',
        )
        self.assertNotIn('Access-Control-Allow-Origin', response.headers)

    def test_hsts_sent_over_https_even_on_early_responses(self):
        # 沒帶 token 打需要登入的 API，由 AuthTokenMiddleware 提早回應
        response = self.client.get('/api/vendor/campaign/getlist', secure=True)
        self.assertIn(response.status_code, (401, 403))
        self.assertIn('max-age=31536000', response.headers.get('Strict-Transport-Security', ''))
