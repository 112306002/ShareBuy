"""Email 驗證碼、重設密碼驗證碼的雜湊。

資料庫只存雜湊，資料庫外洩時才不能直接拿驗證碼去重設別人的密碼。驗證碼只有 6 位數，
一般雜湊全部試一遍很快就算得出來，所以用 HMAC，沒有 SECRET_KEY 就試不出來。
"""
from django.utils.crypto import salted_hmac

KEY_SALT = 'api.verification_codes'
# SHA-256 的十六進位長度
CODE_HASH_LENGTH = 64


def hash_code(code):
    return salted_hmac(KEY_SALT, str(code), algorithm='sha256').hexdigest()
