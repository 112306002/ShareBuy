from pathlib import Path
from datetime import timedelta
from dotenv import load_dotenv
import os
import sys

from django.core.exceptions import ImproperlyConfigured

from config.network_security import allowed_hosts, cors_allowed_origins, database_ssl_options

load_dotenv()

import pymysql
pymysql.install_as_MySQLdb()

BASE_DIR = Path(__file__).resolve().parent.parent

# 正式環境（Render）一定要關掉：DEBUG 開著時程式一出錯，錯誤頁會把程式碼片段、
# 設定值、請求內容整個顯示給外人看。本機開發要在 .env 加 DEBUG=True
DEBUG = os.getenv("DEBUG", "False").lower() in ["true", "1", "t"]

# SECRET_KEY 同時是登入 token（JWT）的簽章金鑰，外人知道它就能偽造任何人的 token。
# 程式碼裡的預設值是公開的，只能給本機開發和跑測試用；正式環境沒設就直接啟動失敗，
# 不能默默退回預設值
SECRET_KEY = os.getenv("SECRET_KEY", "").strip("'\" ")
if not SECRET_KEY:
    if DEBUG or "test" in sys.argv[1:2]:
        SECRET_KEY = "django-insecure-15o+w&lvzvtw-!%+lnf6-9k2%t9=bu9d=4sdsjvkwuco*269!*"
    else:
        raise ImproperlyConfigured("正式環境必須設定 SECRET_KEY 環境變數")


# 不在名單內的 Host 一律回 400。request.build_absolute_uri()（例如綠界選店的回傳網址）
# 會用到 Host，全開的話外人可以偽造
ALLOWED_HOSTS = allowed_hosts(DEBUG)

# 銀行帳號的加密金鑰（見 api/encrypted_fields.py），逗號分隔可放多把，第一把用來加密。
# 不共用 SECRET_KEY：兩者要能分開更換。本機若連同一個資料庫，要設定和正式環境相同的金鑰
FIELD_ENCRYPTION_KEYS = [key.strip() for key in os.getenv("FIELD_ENCRYPTION_KEY", "").split(",") if key.strip()]
if not FIELD_ENCRYPTION_KEYS:
    if "test" in sys.argv[1:2]:
        FIELD_ENCRYPTION_KEYS = ["Fw7nUQ0m3dX1m0bq0wXb0kq1w2nWQnJc0mS5cJ3m1Sg="]
    elif not DEBUG:
        raise ImproperlyConfigured("正式環境必須設定 FIELD_ENCRYPTION_KEY 環境變數")
# 舊明文全部搬移完後，在環境變數設成 False
FIELD_ENCRYPTION_ALLOW_PLAINTEXT = os.getenv("FIELD_ENCRYPTION_ALLOW_PLAINTEXT", "True").lower() in ["true", "1", "t"]

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "rest_framework",
    "rest_framework_simplejwt",
    "corsheaders",
    "api",
    "payments",
]

MIDDLEWARE = [
    # 放第一個，登入失敗（401）、次數限制（429）這類提早回應的請求才會帶到 HSTS 等安全標頭
    "django.middleware.security.SecurityMiddleware",
    "corsheaders.middleware.CorsMiddleware",
    "django.middleware.common.CommonMiddleware",
    # 登入、註冊、驗證碼 API 的次數限制（見 api/rate_limit.py）
    "api.rate_limit.RateLimitMiddleware",
    # 登入、註冊、忘記密碼要過 Cloudflare Turnstile 機器人驗證（見 api/turnstile.py）
    # 放在次數限制後面：被擋下的大量請求就不用再去問 Cloudflare
    "api.turnstile.TurnstileMiddleware",
    # 廠商／平台管理員／消費者 API 要帶登入 token，且只能存取自己的資料（見 api/auth_tokens.py）
    "api.auth_tokens.AuthTokenMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

# 只有名單內的前端網站能用瀏覽器呼叫 API；本機開發（DEBUG）維持全開
CORS_ALLOW_ALL_ORIGINS = DEBUG
CORS_ALLOWED_ORIGINS = cors_allowed_origins(DEBUG)

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"

# 廣告文案合規檢測服務（ad-checker）。KOC 同意免責條款後，後端發一張簽章通行證，
# 瀏覽器帶著通行證直接呼叫 ad-checker（見 api/views/ai_check.py）。
# AI_CHECK_SHARED_SECRET 要跟 ad-checker 服務設定成同一個值。
# 沒設定 ADGUARD_API_URL 時：在 Render 上（Render 會自動設定 RENDER 環境變數）用正式的
# ad-checker，本機開發用 127.0.0.1:8001。瀏覽器是直接打這個網址，不能預設成 127.0.0.1，
# 否則正式環境的 KOC 會連到自己的電腦、顯示「網路連線異常」。
_DEFAULT_ADGUARD_API_URL = (
    'https://sharebuy-adguard.onrender.com' if os.getenv('RENDER') else 'http://127.0.0.1:8001'
)
ADGUARD_API_URL = os.getenv('ADGUARD_API_URL', _DEFAULT_ADGUARD_API_URL).rstrip('/')
AI_CHECK_SHARED_SECRET = os.getenv('AI_CHECK_SHARED_SECRET', '')

# Cloudflare Turnstile 的 secret key；沒設定時不檢查機器人驗證（見 api/turnstile.py）
TURNSTILE_SECRET_KEY = os.getenv('TURNSTILE_SECRET_KEY', '').strip()

# 給免費的外部排程服務（GitHub Actions、cron-job.org 之類，Render 本身的 Cron Job
# 要付費）定時呼叫自動化端點用的共用密鑰，帶在 X-Cron-Token header 裡驗證身分。
# 同一組密鑰給所有「排程觸發」的端點共用（見 api/views/consumer/orders.py 的
# cron_complete_due_orders、api/views/platform/koc_finance.py 的
# admin_generate_koc_payouts）。沒設定時這些端點一律拒絕，不會默默放行。
VENDOR_PAYOUT_CRON_TOKEN = os.getenv('VENDOR_PAYOUT_CRON_TOKEN', '')

DATABASES = {
    'default': {
        'ENGINE': 'django.db.backends.mysql',
        'NAME': os.getenv('DB_NAME', 'defaultdb'),
        'USER': os.getenv('DB_USER', 'avnadmin'),
        'PASSWORD': os.getenv('DB_PASSWORD', ''),
        'HOST': os.getenv('DB_HOST', ''),
        'PORT': os.getenv('DB_PORT', '14195'),
        # 資料庫是遠端連線（含 TLS 握手），預設值 0 會讓 Django 每個 request 結束就斷線、
        # 下個 request 又要重新握手一次，實測光是重新建立連線就要花將近 2 秒。
        # 設成正數讓連線在多個 request 之間保留重複使用，大幅降低每次請求的延遲。
        'CONN_MAX_AGE': 600,
        'OPTIONS': {
            # 憑證驗證要設定 DB_SSL_CA，見 config/network_security.py
            'ssl': database_ssl_options(BASE_DIR),
        },
        'CONN_HEALTH_CHECKS': True,
    }
}


# ==============================================================================
# ECPay Logistics - Stage
# ==============================================================================
ECPAY_LOGISTICS_MERCHANT_ID = os.getenv(
    "ECPAY_LOGISTICS_MERCHANT_ID",
    ""
)

ECPAY_LOGISTICS_HASH_KEY = os.getenv(
    "ECPAY_LOGISTICS_HASH_KEY",
    ""
)

ECPAY_LOGISTICS_HASH_IV = os.getenv(
    "ECPAY_LOGISTICS_HASH_IV",
    ""
)

ECPAY_LOGISTICS_MAP_URL = os.getenv(
    "ECPAY_LOGISTICS_MAP_URL",
    "https://logistics-stage.ecpay.com.tw/Express/map"
)

ECPAY_LOGISTICS_SUBTYPE = os.getenv(
    "ECPAY_LOGISTICS_SUBTYPE",
    "UNIMARTC2C"
)

ECPAY_LOGISTICS_CREATE_URL = os.getenv(
    "ECPAY_LOGISTICS_CREATE_URL",
    "https://logistics-stage.ecpay.com.tw/Express/Create"
)

ECPAY_LOGISTICS_SENDER_NAME = os.getenv(
    "ECPAY_LOGISTICS_SENDER_NAME",
    "測試人員"
)

ECPAY_LOGISTICS_SENDER_PHONE = os.getenv(
    "ECPAY_LOGISTICS_SENDER_PHONE",
    "0912345678"
)

ECPAY_LOGISTICS_REPLY_URL = os.getenv(
    "ECPAY_LOGISTICS_REPLY_URL",
    ""
)

ECPAY_LOGISTICS_QUERY_URL = os.getenv(
    "ECPAY_LOGISTICS_QUERY_URL",
    "https://logistics-stage.ecpay.com.tw/Helper/QueryLogisticsTradeInfo/V5"
)

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": [],
    "DEFAULT_PERMISSION_CLASSES": (
        "rest_framework.permissions.AllowAny",
    ),
}

SIMPLE_JWT = {
    "ACCESS_TOKEN_LIFETIME": timedelta(hours=2),
    "REFRESH_TOKEN_LIFETIME": timedelta(days=7),
    "ROTATE_REFRESH_TOKENS": True,
}


MEDIA_URL = "/media/"
MEDIA_ROOT = BASE_DIR / "media"

LANGUAGE_CODE = "zh-hant"
TIME_ZONE = "Asia/Taipei"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# 平台管理員登入的兩步驟驗證（email 驗證碼，見 api/admin_mfa.py）。
# 預設關閉：要先確認正式環境寄得出信（設定 BREVO_API_KEY 或 SENDGRID_API_KEY），否則打開後
# 管理員收不到驗證碼，會全部登不進後台。
ADMIN_MFA_ENABLED = os.getenv("ADMIN_MFA_ENABLED", "False").lower() in ["true", "1", "t"]

# ==============================================================================
# Email
# 正式環境（Render）用 HTTP API 寄信：Render 免費方案的防火牆會擋掉傳統 SMTP 587/465 埠，
# 走 HTTPS 443 埠的寄信服務不受影響。兩種都只需要驗證單一寄件信箱，不用擁有自己的網域。
# 優先順序：BREVO_API_KEY → SENDGRID_API_KEY → Gmail SMTP（EMAIL_HOST_USER）→ 都沒填就用 console 印出來。
# ==============================================================================
BREVO_API_KEY = os.getenv("BREVO_API_KEY", "").strip("'\" ")
SENDGRID_API_KEY = os.getenv("SENDGRID_API_KEY", "").strip("'\" ")

EMAIL_HOST_USER = os.getenv("EMAIL_HOST_USER", "").strip("'\" ")
# 應用程式密碼本身不該含任何空格；Google 畫面上是用空格分成 4 組方便閱讀
# （例如 abcd efgh ijkl mnop），一不小心連空格整串複製貼上，.strip() 只清得掉頭尾、
# 清不掉中間的空格，所以密碼這行額外用 replace 把字串裡所有空格都拿掉。
EMAIL_HOST_PASSWORD = os.getenv("EMAIL_HOST_PASSWORD", "").strip("'\" ").replace(" ", "")

if BREVO_API_KEY:
    EMAIL_BACKEND = "api.email_backend.BrevoEmailBackend"
elif SENDGRID_API_KEY:
    EMAIL_BACKEND = "api.email_backend.SendGridEmailBackend"
elif EMAIL_HOST_USER:
    EMAIL_BACKEND = "django.core.mail.backends.smtp.EmailBackend"
else:
    EMAIL_BACKEND = "django.core.mail.backends.console.EmailBackend"

EMAIL_HOST = os.getenv("EMAIL_HOST", "smtp.gmail.com").strip("'\" ")
EMAIL_PORT = int(os.getenv("EMAIL_PORT", "587"))

# 讓 TLS 判斷不論大寫、小寫 true / 1 都能正確解析為 True
EMAIL_USE_TLS = os.getenv("EMAIL_USE_TLS", "True").lower() in ["true", "1", "t"]
EMAIL_USE_SSL = False  # 明確關閉 SSL，避免與 TLS 衝突

# 寄件人必須是在 Brevo（Senders）或 SendGrid（Single Sender Verification）驗證過的信箱，
# 沒特別設定 DEFAULT_FROM_EMAIL 時就沿用原本 Gmail SMTP 的那個地址。
DEFAULT_FROM_EMAIL = os.getenv("DEFAULT_FROM_EMAIL", f"KOC Platform <{EMAIL_HOST_USER}>")
# ==============================================================================
# ECPay 綠界科技
# MerchantID / HashKey / HashIV 皆從環境變數讀取，不寫死在程式碼裡；
# 未設定時故意留空字串，缺漏會在 payments/services.py 實際呼叫時明確報錯，
# 而不是讓別的、沒用到 ECPay 的指令（如 manage.py test）因為缺環境變數而啟動失敗。
# ==============================================================================
ECPAY_MERCHANT_ID = os.getenv("ECPAY_MERCHANT_ID", "")
ECPAY_HASH_KEY = os.getenv("ECPAY_HASH_KEY", "")
ECPAY_HASH_IV = os.getenv("ECPAY_HASH_IV", "")
# stage：測試環境（payment-stage.ecpay.com.tw） / production：正式環境（payment.ecpay.com.tw）
ECPAY_ENV = os.getenv("ECPAY_ENV", "stage")
# 綠界 Server-to-Server 付款結果通知網址（ReturnURL），必須是可公開訪問的網址（本機開發需用 ngrok 等工具轉發）
ECPAY_RETURN_URL = os.getenv("ECPAY_RETURN_URL", "")
# 消費者付款完成後，綠界把「瀏覽器」導回的網址（OrderResultURL）。
# 這條路徑打的也是後端（跟 ReturnURL 一樣要公開可訪問），後端收到後再把瀏覽器導去 FRONTEND_BASE_URL 底下的結果頁，
# 不能直接填前端網址：OrderResultURL 帶回的是 Form POST + CheckMacValue，前端 SPA 沒有能力接收、驗證這個請求。
ECPAY_ORDER_RESULT_URL = os.getenv("ECPAY_ORDER_RESULT_URL", "")

# 消費者在綠界付款頁主動按「返回商店」時（例如 3D/簡訊 OTP 驗證失敗後顯示的按鈕）打的網址。
# 官方文件明講這個導回「不會帶付款結果」，綠界不會附上任何可辨識交易的參數，
# 所以送出去的 ClientBackURL 是我們自己在網址上加 ?merchant_trade_no=... 帶進去，
# 這樣後端收到請求時才知道使用者是從哪一筆交易按「返回商店」離開的。
# 一樣要能公開訪問（跟 ReturnURL/OrderResultURL 一樣本機開發需用 ngrok）。
ECPAY_CLIENT_BACK_URL = os.getenv("ECPAY_CLIENT_BACK_URL", "")

# 前端網站的網域，後端驗證完 OrderResultURL 通知、或處理完 ClientBackURL 後，
# 會把瀏覽器導去 FRONTEND_BASE_URL 底下對應的頁面（結果頁 / 購物車）
FRONTEND_BASE_URL = os.getenv("FRONTEND_BASE_URL", "http://localhost:5173")

# ==============================================================================
# 平台處理退貨與發票（平台買進再賣：平台開銷售發票給消費者、對廠商開手續費發票）
# ==============================================================================
# 綠界退刷（信用卡 DoAction）只能在正式環境呼叫，測試環境沒有這支 API。
# 預設關閉：客服按退款時標成「待人工退款」，到綠界廠商後台退完再回系統填單號。
# 正式帳號申請下來、ECPAY_ENV=production 後，把它設成 true 才會自動退刷。
ECPAY_AUTO_REFUND_ENABLED = os.getenv("ECPAY_AUTO_REFUND_ENABLED", "false").lower() in ["true", "1", "t"]

# 退貨（逆物流）狀態通知網址：跟出貨的通知分開（見 shipping.ecpay_return_logistics_status_callback），
# 要是公開網址，例如 https://<後端網域>/api/shipping/ecpay/return/callback/
ECPAY_LOGISTICS_RETURN_REPLY_URL = os.getenv("ECPAY_LOGISTICS_RETURN_REPLY_URL", "")

# 黑貓宅配逆物流（寄回廠商倉庫）
ECPAY_LOGISTICS_RETURN_HOME_URL = os.getenv(
    "ECPAY_LOGISTICS_RETURN_HOME_URL",
    "https://logistics-stage.ecpay.com.tw/Express/ReturnHome",
)

# 綠界電子發票（B2C 銷售發票、折讓；B2B 手續費發票）。
# 預設是綠界公開的測試商店（2000132），只能搭配測試環境（einvoice-stage）使用。
# ECPAY_INVOICE_BASE_URL 換成正式環境時，三個金鑰都必須另外設定，否則啟動失敗，
# 避免正式環境默默用公開的測試金鑰開發票。
ECPAY_INVOICE_BASE_URL = os.getenv("ECPAY_INVOICE_BASE_URL", "https://einvoice-stage.ecpay.com.tw").rstrip("/")
ECPAY_INVOICE_IS_STAGE = "-stage." in ECPAY_INVOICE_BASE_URL
_ECPAY_INVOICE_TEST_CREDENTIALS = {
    "ECPAY_INVOICE_MERCHANT_ID": "2000132",
    "ECPAY_INVOICE_HASH_KEY": "ejCk326UnaZWKisg",
    "ECPAY_INVOICE_HASH_IV": "q9jcZX8Ib9LM8wYk",
}
_missing_invoice_credentials = [name for name in _ECPAY_INVOICE_TEST_CREDENTIALS if not os.getenv(name, "").strip()]
if _missing_invoice_credentials and not ECPAY_INVOICE_IS_STAGE:
    raise ImproperlyConfigured(
        f"綠界電子發票使用正式環境（{ECPAY_INVOICE_BASE_URL}）時必須設定：{', '.join(_missing_invoice_credentials)}"
    )
ECPAY_INVOICE_MERCHANT_ID = os.getenv("ECPAY_INVOICE_MERCHANT_ID", "").strip() or _ECPAY_INVOICE_TEST_CREDENTIALS["ECPAY_INVOICE_MERCHANT_ID"]
ECPAY_INVOICE_HASH_KEY = os.getenv("ECPAY_INVOICE_HASH_KEY", "").strip() or _ECPAY_INVOICE_TEST_CREDENTIALS["ECPAY_INVOICE_HASH_KEY"]
ECPAY_INVOICE_HASH_IV = os.getenv("ECPAY_INVOICE_HASH_IV", "").strip() or _ECPAY_INVOICE_TEST_CREDENTIALS["ECPAY_INVOICE_HASH_IV"]
# 關掉時不呼叫綠界（例如本機沒網路、跑測試），發票狀態會記成 failed 等之後重開
ECPAY_INVOICE_ENABLED = os.getenv("ECPAY_INVOICE_ENABLED", "true").lower() in ["true", "1", "t"]

# 退貨期間從廠商貨款扣除的手續費（含稅、元）。以下是示範值，
# 請換成平台跟綠界簽約的實際價格。
RETURN_SHIPPING_FEE_HOME = int(os.getenv("RETURN_SHIPPING_FEE_HOME", "100"))  # 黑貓宅配退回一件（退貨、拒收退回）
RETURN_SHIPPING_FEE_CVS = int(os.getenv("RETURN_SHIPPING_FEE_CVS", "65"))     # 超商退回一件（交貨便退貨、逾期未取退回）
CREDIT_CARD_FEE_RATE_PERCENT = os.getenv("CREDIT_CARD_FEE_RATE_PERCENT", "2.75")  # 刷卡手續費率（退款不退還）

# Render 在前面處理 HTTPS 再轉給 Django；信任它帶的 X-Forwarded-Proto，
# request.build_absolute_uri()（例如綠界選店的回傳網址）才會是 https
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")

# 要求瀏覽器之後只用 HTTPS 連後端。Render 的後端服務不會自己加這個標頭（靜態前端才有）
SECURE_HSTS_SECONDS = 0 if DEBUG else 31536000
