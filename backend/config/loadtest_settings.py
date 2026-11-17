"""
壓力測試專用的設定，只能連本機的 MySQL（步驟見 loadtest/README.md）：

    DJANGO_SETTINGS_MODULE=config.loadtest_settings gunicorn config.wsgi:application

settings.py 會讀 .env，裡面是正式資料庫的連線資訊，所以這裡整個覆蓋 DATABASES，
而且主機不是本機就直接拒絕啟動，避免壓測打到正式資料庫。
"""
import os

from django.core.exceptions import ImproperlyConfigured

from config.settings import *  # noqa: F401,F403

_LOADTEST_DB_HOST = os.getenv('LOADTEST_DB_HOST', '127.0.0.1')
if _LOADTEST_DB_HOST not in ('127.0.0.1', 'localhost'):
    raise ImproperlyConfigured('壓力測試只能連本機資料庫，LOADTEST_DB_HOST 必須是 127.0.0.1 或 localhost')

DATABASES = {
    'default': {
        'ENGINE': 'django.db.backends.mysql',
        'NAME': os.getenv('LOADTEST_DB_NAME', 'sharebuy_loadtest'),
        'USER': os.getenv('LOADTEST_DB_USER', 'root'),
        'PASSWORD': os.getenv('LOADTEST_DB_PASSWORD', ''),
        'HOST': _LOADTEST_DB_HOST,
        'PORT': os.getenv('LOADTEST_DB_PORT', '3307'),
        # 跟正式環境一樣在 request 之間保留連線
        'CONN_MAX_AGE': 600,
        'OPTIONS': {'charset': 'utf8mb4'},
    }
}

# 壓測不能寄信、開發票或呼叫綠界
EMAIL_BACKEND = 'django.core.mail.backends.locmem.EmailBackend'
ECPAY_INVOICE_ENABLED = False
ECPAY_AUTO_REFUND_ENABLED = False
DEBUG = False
ALLOWED_HOSTS = ['127.0.0.1', 'localhost']

# 壓測的虛擬使用者都從 127.0.0.1 連線，登入次數限制（同一 IP 每分鐘 20 次）會把它們
# 當成同一個人在猜密碼而回 429。真實使用者來自不同 IP，所以壓測時關掉這層限制；
# 要驗證次數限制本身，用 LOADTEST_KEEP_RATE_LIMIT=1 啟動
if not os.getenv('LOADTEST_KEEP_RATE_LIMIT'):
    MIDDLEWARE = [m for m in MIDDLEWARE if m != 'api.rate_limit.RateLimitMiddleware']  # noqa: F405
