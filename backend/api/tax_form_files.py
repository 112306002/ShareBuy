"""
勞務報酬單檔案：KOC 上傳簽好的勞報單（PDF 或照片），存在 R2 私有空間。

- 只收 PDF / JPG / PNG，10 MB 以內，並檢查檔頭（magic bytes），不只看副檔名
- 上傳只回 object key，不產生公開網址；讀取由後端驗權限後代為取回（見 file_response）
- 勞報單有身分證字號、地址、銀行帳號，回應一律 no-store，避免被瀏覽器或代理快取
"""
import hashlib
import logging
import os
import uuid
from urllib.parse import quote

from django.http import HttpResponse

from api.r2_storage import download_private_bytes, upload_private_bytes

logger = logging.getLogger(__name__)

MAX_TAX_FORM_FILE_BYTES = 10 * 1024 * 1024

# 副檔名 -> (Content-Type, 檔頭)
ALLOWED_TAX_FORM_TYPES = {
    'pdf': ('application/pdf', (b'%PDF-',)),
    'jpg': ('image/jpeg', (b'\xff\xd8\xff',)),
    'jpeg': ('image/jpeg', (b'\xff\xd8\xff',)),
    'png': ('image/png', (b'\x89PNG\r\n\x1a\n',)),
}


class TaxFormFileError(Exception):
    """檔案不符合規定；訊息可以直接顯示給 KOC。"""


def read_tax_form_upload(file_obj):
    """
    驗證上傳的檔案，回傳 (data, ext, content_type, file_name)。不符合就丟 TaxFormFileError。
    """
    if not file_obj:
        raise TaxFormFileError('請選擇要上傳的勞務報酬單檔案')
    if file_obj.size > MAX_TAX_FORM_FILE_BYTES:
        raise TaxFormFileError('檔案太大，請上傳 10 MB 以內的檔案')

    file_name = os.path.basename(file_obj.name or '')[:255] or 'tax-form'
    ext = file_name.rsplit('.', 1)[-1].lower() if '.' in file_name else ''
    if ext not in ALLOWED_TAX_FORM_TYPES:
        raise TaxFormFileError('只接受 PDF、JPG、PNG 檔')

    data = file_obj.read()
    content_type, signatures = ALLOWED_TAX_FORM_TYPES[ext]
    if not data:
        raise TaxFormFileError('檔案是空的，請重新選擇')
    if not any(data.startswith(signature) for signature in signatures):
        raise TaxFormFileError('檔案內容跟副檔名不符，請確認是 PDF、JPG 或 PNG 檔')
    return data, ext, content_type, file_name


def store_tax_form_file(data, ext, koc_id):
    """
    上傳到 R2 私有空間，回傳 {'key', 'sha256', 'size'}。請在 transaction.atomic() 之前呼叫，
    避免拿著資料列鎖等網路；上傳成功但後面申報被擋下時，R2 會留下沒人引用的檔案，不影響資料正確性。
    上傳失敗丟出原本的例外，由呼叫端回 502。
    """
    key = upload_private_bytes(
        data,
        f"remuneration-forms/{koc_id}/{uuid.uuid4().hex}.{ext}",
        ALLOWED_TAX_FORM_TYPES[ext][0],
    )
    return {'key': key, 'sha256': hashlib.sha256(data).hexdigest(), 'size': len(data)}


def file_response(file_record):
    """
    讀回檔案並直接回傳給瀏覽器（inline 開啟）。讀取失敗回 None，由呼叫端回錯誤。
    檔案跟上傳時的 SHA-256 對不上時仍然回傳，但記 log 並在 header 標示，前端可以提醒。
    """
    try:
        raw = download_private_bytes(file_record.file_key)
    except Exception:
        logger.exception('讀取勞報單檔案失敗（file_id=%s）', file_record.file_id)
        return None

    response = HttpResponse(raw, content_type=file_record.content_type)
    response['Content-Disposition'] = f"inline; filename*=UTF-8''{quote(file_record.file_name)}"
    response['Cache-Control'] = 'private, no-store'
    response['X-Content-Type-Options'] = 'nosniff'
    intact = hashlib.sha256(raw).hexdigest() == file_record.sha256
    if not intact:
        logger.error('勞報單檔案雜湊不符（file_id=%s）', file_record.file_id)
    response['X-File-Intact'] = 'true' if intact else 'false'
    return response


def serialize_tax_form_file(file_record):
    return {
        'file_id': file_record.file_id,
        'file_name': file_record.file_name,
        'content_type': file_record.content_type,
        'size': file_record.size,
        'amount': file_record.amount,
        'submitted_at': file_record.submitted_at,
        'review_status': file_record.review_status,
        'reject_reason': file_record.reject_reason,
        'reviewed_at': file_record.reviewed_at,
    }
