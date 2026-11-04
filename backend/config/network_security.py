"""正式環境的連線白名單與資料庫 TLS 設定，由 settings.py 讀取。

獨立成一個檔案是為了能直接測：settings.py 只在啟動時執行一次，測試改不了環境變數。
"""
import os
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured

# 目前部署在 Render 上的前後端。sharebuy-* 是正式站，g15-* 是舊部署；
# 之後換網域或加網域，用環境變數 CORS_ALLOWED_ORIGINS / ALLOWED_HOSTS 補上就好（逗號分隔）
DEFAULT_FRONTEND_ORIGINS = [
    "https://sharebuy.onrender.com",
    "https://g15-frontend.onrender.com",
]
DEFAULT_BACKEND_HOSTS = [
    "sharebuy-backend.onrender.com",
    "g15-backend.onrender.com",
]


def _env_list(env, name):
    return [item.strip() for item in env.get(name, "").split(",") if item.strip()]


def _unique(items):
    return list(dict.fromkeys(items))


def allowed_hosts(debug, env=os.environ):
    # 本機開發會用 ngrok、區網 IP 連進來，不擋
    if debug:
        return ["*"]
    # Render 會自動設定 RENDER_EXTERNAL_HOSTNAME，它的健康檢查和綠界回呼都是打這個網域
    render_host = env.get("RENDER_EXTERNAL_HOSTNAME", "").strip()
    return _unique(DEFAULT_BACKEND_HOSTS + ([render_host] if render_host else []) + _env_list(env, "ALLOWED_HOSTS"))


def cors_allowed_origins(debug, env=os.environ):
    if debug:
        return ["http://localhost:5173", "http://127.0.0.1:5173"]
    # django-cors-headers 不接受結尾有斜線的來源，FRONTEND_BASE_URL 可能會帶
    frontend = env.get("FRONTEND_BASE_URL", "").strip().rstrip("/")
    return _unique(DEFAULT_FRONTEND_ORIGINS + ([frontend] if frontend else []) + _env_list(env, "CORS_ALLOWED_ORIGINS"))


def database_ssl_options(base_dir, env=os.environ):
    """回傳給 PyMySQL 的 ssl 參數。

    DB_SSL_CA 是資料庫服務商 CA 憑證檔的路徑（絕對路徑，或相對於 backend/）。
    有設定就驗證憑證和主機名稱；檔案找不到要直接啟動失敗，不能默默退回不驗證。
    還沒設定時維持「有加密但不驗證」，連線不會中斷。不能回傳空 dict，PyMySQL 會當成不用 TLS。
    """
    ca = env.get("DB_SSL_CA", "").strip()
    if not ca:
        return {"check_hostname": False}
    ca_path = Path(ca) if Path(ca).is_absolute() else Path(base_dir) / ca
    if not ca_path.is_file():
        raise ImproperlyConfigured(f"DB_SSL_CA 指定的憑證檔不存在：{ca_path}")
    return {"ca": str(ca_path), "check_hostname": True, "verify_mode": True}
