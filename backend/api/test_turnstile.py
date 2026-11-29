import json
from unittest import mock

import requests
from django.http import JsonResponse
from django.test import RequestFactory, SimpleTestCase, override_settings

from api.turnstile import TurnstileMiddleware, verify_token

SECRET = 'test-secret'


def _cloudflare(success, error_codes=()):
    response = mock.Mock()
    response.raise_for_status.return_value = None
    response.json.return_value = {'success': success, 'error-codes': list(error_codes)}
    return response


@override_settings(TURNSTILE_SECRET_KEY=SECRET)
class TurnstileMiddlewareTests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.middleware = TurnstileMiddleware(lambda request: JsonResponse({'success': True}))

    def _post(self, path, body):
        request = self.factory.post(path, data=json.dumps(body), content_type='application/json')
        return self.middleware(request)

    @mock.patch('api.turnstile.requests.post')
    def test_valid_token_passes(self, post):
        post.return_value = _cloudflare(True)
        response = self._post('/api/user/login', {'email': 'a@test.com', 'turnstileToken': 'good'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(post.call_args.kwargs['data']['secret'], SECRET)
        self.assertEqual(post.call_args.kwargs['data']['response'], 'good')

    @mock.patch('api.turnstile.requests.post')
    def test_invalid_token_is_rejected(self, post):
        post.return_value = _cloudflare(False, ['invalid-input-response'])
        response = self._post('/api/user/signUp', {'email': 'a@test.com', 'turnstileToken': 'bad'})
        self.assertEqual(response.status_code, 400)
        self.assertFalse(json.loads(response.content)['success'])

    @mock.patch('api.turnstile.requests.post')
    def test_missing_token_is_rejected_without_calling_cloudflare(self, post):
        response = self._post('/vendor/auth/register', {'email': 'a@test.com'})
        self.assertEqual(response.status_code, 400)
        post.assert_not_called()

    @mock.patch('api.turnstile.requests.post')
    def test_all_protected_paths(self, post):
        paths = [
            '/api/user/login', '/api/vendor/auth/login', '/api/platform/login',
            '/api/user/signUp', '/api/vendor/auth/register',
            '/api/user/password/forgot', '/api/vendor/auth/password/forgot', '/api/platform/password/forgot',
        ]
        for path in paths:
            with self.subTest(path=path):
                self.assertEqual(self._post(path, {}).status_code, 400)
        post.assert_not_called()

    @mock.patch('api.turnstile.requests.post')
    def test_other_paths_are_not_checked(self, post):
        for path in ('/api/user/verifyEmail', '/api/user/password/reset', '/api/user/resendVerification'):
            with self.subTest(path=path):
                self.assertEqual(self._post(path, {}).status_code, 200)
        post.assert_not_called()

    @mock.patch('api.turnstile.requests.post')
    def test_cloudflare_down_lets_request_through(self, post):
        post.side_effect = requests.ConnectionError('down')
        response = self._post('/api/user/login', {'turnstileToken': 'any'})
        self.assertEqual(response.status_code, 200)

    @override_settings(TURNSTILE_SECRET_KEY='')
    @mock.patch('api.turnstile.requests.post')
    def test_disabled_without_secret(self, post):
        self.assertEqual(self._post('/api/user/login', {}).status_code, 200)
        post.assert_not_called()


@override_settings(TURNSTILE_SECRET_KEY=SECRET)
class VerifyTokenTests(SimpleTestCase):
    @mock.patch('api.turnstile.requests.post')
    def test_sends_remote_ip(self, post):
        post.return_value = _cloudflare(True)
        self.assertTrue(verify_token('tok', '1.2.3.4'))
        self.assertEqual(post.call_args.kwargs['data']['remoteip'], '1.2.3.4')

    def test_empty_token(self):
        self.assertFalse(verify_token(''))
