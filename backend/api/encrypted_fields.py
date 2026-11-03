"""資料庫欄位加密。目前用在 KOC、廠商的銀行帳號（見 api/models.py）。

程式讀寫 model 時拿到的都是原文，只有資料庫裡存的是密文，資料庫或備份外洩也看不到帳號。

金鑰放在環境變數 FIELD_ENCRYPTION_KEY，和資料庫分開保管。金鑰遺失就解不回來，一定要另外備份。
逗號分隔可以放多把：第一把用來加密，全部都可以解密，換金鑰時把新的放最前面。
"""
from functools import lru_cache

from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from django.conf import settings
from django.core.exceptions import FieldError, ImproperlyConfigured
from django.db import models

# 密文的開頭，用來和還沒搬移的舊明文區分
ENCRYPTED_PREFIX = 'enc1:'
# 欄位的實際長度。max_length 留給輸入檢查（原文長度），密文比原文長得多
ENCRYPTED_COLUMN_LENGTH = 512


class FieldDecryptError(Exception):
    """故意不帶欄位內容，避免帳號或密文跑進錯誤紀錄"""


@lru_cache(maxsize=4)
def _build_cipher(keys):
    if not keys:
        raise ImproperlyConfigured('尚未設定 FIELD_ENCRYPTION_KEY，無法讀寫加密欄位')
    return MultiFernet([Fernet(key) for key in keys])


def _cipher():
    return _build_cipher(tuple(settings.FIELD_ENCRYPTION_KEYS))


def is_encrypted(value):
    return bool(value) and value.startswith(ENCRYPTED_PREFIX)


def encrypt_value(value):
    return ENCRYPTED_PREFIX + _cipher().encrypt(value.encode('utf-8')).decode('ascii')


def decrypt_value(value):
    try:
        return _cipher().decrypt(value[len(ENCRYPTED_PREFIX):].encode('ascii')).decode('utf-8')
    except (InvalidToken, UnicodeError):
        # 金鑰錯了或資料損毀。不能當成空值繼續跑，否則撥款可能拿到錯的帳號
        raise FieldDecryptError('加密欄位解密失敗，請檢查 FIELD_ENCRYPTION_KEY') from None


class EncryptedCharField(models.CharField):
    """寫入時加密、讀取時解密的 CharField。

    每次加密結果都不同，所以不能用這個欄位當條件查詢非空值，只能判斷是不是空的。
    還沒搬移的舊明文讀取時原樣回傳；全部搬移完後把 FIELD_ENCRYPTION_ALLOW_PLAINTEXT 設成 False。
    """

    def db_type(self, connection):
        return f'varchar({ENCRYPTED_COLUMN_LENGTH})'

    def from_db_value(self, value, expression, connection):
        if not value:
            return value
        if is_encrypted(value):
            return decrypt_value(value)
        if not settings.FIELD_ENCRYPTION_ALLOW_PLAINTEXT:
            raise FieldDecryptError('加密欄位裡有未加密的資料，請先執行 encrypt_bank_accounts')
        return value

    def get_prep_value(self, value):
        value = super().get_prep_value(value)
        return encrypt_value(value) if value else value

    def get_lookup(self, lookup_name):
        if lookup_name not in ('exact', 'isnull'):
            raise FieldError(f'加密欄位不支援 {lookup_name} 查詢')
        return super().get_lookup(lookup_name)
