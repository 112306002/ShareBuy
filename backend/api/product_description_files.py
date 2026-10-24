"""
商品簡介附件：廠商在活動精靈的「商品簡介」上傳的商品說明圖或型錄 PDF。

存在 Product.description_files（跟文字簡介 Product.description 一樣是商品層級，顯示在
商城商品頁）：[{url, name, kind, size}]，kind 是 image 或 pdf。

- 檔案是公開行銷素材，放在 R2 公開 bucket（r2_storage.upload_public_bytes）
- 上傳時檢查副檔名與檔頭（magic bytes），不信任瀏覽器給的 Content-Type
- 存檔時只接受我們自己 R2 公開網址底下的檔案，避免被塞進任意外部連結
"""
import os
import re
import uuid

from rest_framework import serializers

from api.r2_storage import download_public_bytes, public_url_for, upload_public_bytes

MAX_DESCRIPTION_FILES = 10
MAX_DESCRIPTION_FILE_BYTES = 10 * 1024 * 1024

# 副檔名 -> (kind, Content-Type, 檔頭)
DESCRIPTION_FILE_TYPES = {
    'jpg': ('image', 'image/jpeg', (b'\xff\xd8\xff',)),
    'jpeg': ('image', 'image/jpeg', (b'\xff\xd8\xff',)),
    'png': ('image', 'image/png', (b'\x89PNG\r\n\x1a\n',)),
    'webp': ('image', 'image/webp', (b'RIFF',)),
    'pdf': ('pdf', 'application/pdf', (b'%PDF-',)),
}
KINDS = {'image', 'pdf'}


class DescriptionFileError(Exception):
    """訊息可以直接顯示給使用者。"""


def upload_description_file(file_obj):
    """驗證並上傳一個商品簡介附件，回傳 {url, name, kind, size}。不符合規定丟 DescriptionFileError。"""
    if not file_obj:
        raise DescriptionFileError('請選擇要上傳的圖片或 PDF')
    if file_obj.size > MAX_DESCRIPTION_FILE_BYTES:
        raise DescriptionFileError('檔案太大，請上傳 10 MB 以內的檔案')

    name = os.path.basename(file_obj.name or '')[:120] or 'file'
    ext = name.rsplit('.', 1)[-1].lower() if '.' in name else ''
    if ext not in DESCRIPTION_FILE_TYPES:
        raise DescriptionFileError('只接受 JPG、PNG、WEBP 圖片或 PDF 檔')

    kind, content_type, signatures = DESCRIPTION_FILE_TYPES[ext]
    data = file_obj.read()
    if not data or not any(data.startswith(signature) for signature in signatures):
        raise DescriptionFileError('檔案內容跟副檔名不符，請確認是圖片或 PDF 檔')

    url = upload_public_bytes(data, f"product-descriptions/{uuid.uuid4().hex}.{ext}", content_type)
    return {'url': url, 'name': name, 'kind': kind, 'size': len(data)}


def _our_public_prefix():
    # 我們 R2 公開檔案的網址開頭（用一個假的 key 組出來再去掉）
    return public_url_for('product-descriptions/')


class DescriptionFilesField(serializers.ListField):
    """
    活動精靈送來的附件清單（商品簡介、推廣文案共用）。沒帶這個欄位代表不更動；空陣列代表全部移除。
    只保留我們需要的欄位，並確認網址是我們自己上傳的檔案。
    """

    def __init__(self, **kwargs):
        kwargs.setdefault('required', False)
        kwargs.setdefault('allow_null', True)
        kwargs.setdefault('child', serializers.DictField())
        super().__init__(**kwargs)

    def to_internal_value(self, data):
        raw = super().to_internal_value(data)
        if len(raw) > MAX_DESCRIPTION_FILES:
            raise serializers.ValidationError(f'附件最多 {MAX_DESCRIPTION_FILES} 個')
        prefix = _our_public_prefix()
        cleaned = []
        for item in raw:
            url = str(item.get('url') or '').strip()
            kind = item.get('kind')
            if not url.startswith(prefix) or kind not in KINDS:
                raise serializers.ValidationError('附件格式不正確，請重新上傳')
            try:
                size = max(0, int(item.get('size') or 0))
            except (TypeError, ValueError):
                size = 0
            cleaned.append({
                'url': url[:500],
                'name': str(item.get('name') or '').strip()[:120] or url.rsplit('/', 1)[-1],
                'kind': kind,
                'size': size,
            })
        return cleaned


# 商品簡介附件的 object key（upload_description_file 產生的格式），轉送端點只接受這種 key
DESCRIPTION_FILE_KEY_PATTERN = re.compile(r'^product-descriptions/[0-9a-f]{32}\.(?:pdf|jpg|jpeg|png|webp)$')


def key_from_description_url(url):
    """商品簡介附件網址 -> object key；不是我們上傳的附件回傳 None。"""
    prefix = public_url_for('')
    if not url or not url.startswith(prefix):
        return None
    key = url[len(prefix):]
    return key if DESCRIPTION_FILE_KEY_PATTERN.match(key) else None


def read_description_file(url):
    """讀回商品簡介附件，回傳 (bytes, content_type)；不是我們的附件丟 DescriptionFileError。"""
    key = key_from_description_url(url)
    if key is None:
        raise DescriptionFileError('找不到這個檔案')
    data, content_type = download_public_bytes(key)
    ext = key.rsplit('.', 1)[-1]
    return data, DESCRIPTION_FILE_TYPES[ext][1] or content_type
