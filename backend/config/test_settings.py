"""
跑測試專用的設定，一律不會碰到正式資料庫：

    python manage.py test api payments --settings=config.test_settings

預設用 SQLite（本機不用裝 MySQL）。CI 設定 TEST_DB_HOST 後會改用 MySQL，
跟正式環境相同的資料庫才抓得到欄位長度、資料列鎖等 SQLite 不會出現的問題。
"""
import os

from config.settings import *  # noqa: F401,F403

if os.getenv('TEST_DB_HOST'):
    DATABASES = {
        'default': {
            'ENGINE': 'django.db.backends.mysql',
            'NAME': os.getenv('TEST_DB_NAME', 'sharebuy'),
            'USER': os.getenv('TEST_DB_USER', 'root'),
            'PASSWORD': os.getenv('TEST_DB_PASSWORD', ''),
            'HOST': os.environ['TEST_DB_HOST'],
            'PORT': os.getenv('TEST_DB_PORT', '3306'),
            'OPTIONS': {'charset': 'utf8mb4'},
            'TEST': {'CHARSET': 'utf8mb4', 'COLLATION': 'utf8mb4_unicode_ci'},
        }
    }
else:
    DATABASES = {'default': {'ENGINE': 'django.db.backends.sqlite3', 'NAME': ':memory:'}}
