"""
撥款電子簽核（PayoutSignature）的共用邏輯。

流程：財務管理員在前端按「確認已匯款／匯款失敗」→ 跳出簽核視窗，重新輸入密碼、
勾選聲明、在手寫板簽名 → 前端把 Password / Signature_image / Agree 跟原本的撥款
參數一起送到確認撥款 API → API 先呼叫 validate_signature_request 驗證，通過後在
同一個 transaction 裡更新撥款狀態並呼叫 create_payout_signature 留下紀錄。
撥款狀態跟簽核紀錄要嘛一起成功、要嘛一起 rollback，不會出現「已撥款但沒有簽核」。

簽名圖（PNG）上傳到 R2，資料庫只記 object key 跟圖檔 SHA-256，不組公開網址；
查看時由後端從 R2 讀回、比對 SHA-256 後再以 data URL 回給前端，key 不會外流。

record_hash 是把簽核當下所有內容（含簽名圖的 key 與 SHA-256）排序後做 SHA-256，
verify_payout_signature 重算一次就能知道紀錄有沒有被直接改過資料庫；
verify_signature_image 則確認 R2 上的圖檔沒有被換掉。
"""
import base64
import binascii
import hashlib
import json
import logging
import uuid
from decimal import Decimal

from django.contrib.auth.hashers import check_password
from django.utils import timezone
from rest_framework import status
from rest_framework.response import Response

from api.bank_accounts import mask_bank_account
from api.models import PayoutSignature
from api.r2_storage import download_private_bytes, upload_private_bytes

logger = logging.getLogger(__name__)

SIGNATURE_IMAGE_PREFIX = 'data:image/png;base64,'
# 手寫板輸出的 PNG 通常 10~60KB，留一點空間；太大的直接擋掉
SIGNATURE_IMAGE_MAX_BYTES = 300 * 1024
PNG_MAGIC = b'\x89PNG\r\n\x1a\n'

PAYOUT_TYPE_LABELS = dict(PayoutSignature.PAYOUT_TYPE_CHOICES)
SIGNER_ROLE_LABELS = {
    'finance': '財務管理員',
    'super_admin': '超級管理員',
}
ACTION_LABELS = {
    'completed': '確認已完成匯款',
    'failed': '標記為匯款失敗',
    'cancelled': '取消撥款',
}


def _get_client_ip(request):
    # 跟 views/admin_auth.py 同一套邏輯；不直接 import 是為了避免 api.views 的循環匯入
    forwarded = request.META.get('HTTP_X_FORWARDED_FOR', '')
    if forwarded:
        return forwarded.split(',')[0].strip()
    return request.META.get('REMOTE_ADDR', '')


def _money_text(amount):
    return f"{Decimal(str(amount)):.2f}"


def build_signature_statement(admin, payout_type, payout_ref_id, action, amount, payee_name):
    """簽署聲明文字由後端產生並存檔，不採用前端傳來的文字。"""
    return (
        f"本人 {admin.name}（{admin.email}）以{SIGNER_ROLE_LABELS.get(admin.role, admin.role)}身分，"
        f"就{PAYOUT_TYPE_LABELS.get(payout_type, payout_type)} #{payout_ref_id}"
        f"（收款人：{payee_name or '—'}，金額：NT$ {_money_text(amount)}）"
        f"{ACTION_LABELS.get(action, action)}。"
        f"本人已核對上述撥款內容無誤，並同意以此電子簽章作為本次撥款之簽核依據。"
    )


def validate_signature_request(request, admin_obj):
    """
    檢查電子簽核必要欄位：Agree（同意聲明）、Password（重新驗證身分）、Signature_image（手寫簽名）。
    回傳 (簽名圖 PNG bytes, None) 代表通過；(None, Response) 代表沒通過，呼叫端直接回傳。
    """
    agree = request.data.get('Agree')
    if agree not in (True, 'true', 'True', 1, '1'):
        return None, Response({
            'success': False,
            'err': '請先勾選同意簽署聲明'
        }, status=status.HTTP_400_BAD_REQUEST)

    password = request.data.get('Password') or ''
    if not password:
        return None, Response({
            'success': False,
            'err': '電子簽核需要重新輸入密碼'
        }, status=status.HTTP_400_BAD_REQUEST)
    if not check_password(password, admin_obj.password):
        logger.warning("撥款簽核密碼驗證失敗（admin_id=%s）", admin_obj.admin_id)
        return None, Response({
            'success': False,
            'err': '密碼錯誤，簽核未完成'
        }, status=status.HTTP_403_FORBIDDEN)

    signature_image = request.data.get('Signature_image') or ''
    if not signature_image.startswith(SIGNATURE_IMAGE_PREFIX):
        return None, Response({
            'success': False,
            'err': '請在簽名欄完成手寫簽名'
        }, status=status.HTTP_400_BAD_REQUEST)
    try:
        raw = base64.b64decode(signature_image[len(SIGNATURE_IMAGE_PREFIX):], validate=True)
    except (binascii.Error, ValueError):
        raw = b''
    if not raw.startswith(PNG_MAGIC):
        return None, Response({
            'success': False,
            'err': '簽名圖格式錯誤，請重新簽名'
        }, status=status.HTTP_400_BAD_REQUEST)
    if len(raw) > SIGNATURE_IMAGE_MAX_BYTES:
        return None, Response({
            'success': False,
            'err': '簽名圖檔案過大，請清除後重新簽名'
        }, status=status.HTTP_400_BAD_REQUEST)

    return raw, None


def _hash_fields(sig):
    return {
        'admin_id': sig.admin_id,
        'signer_name': sig.signer_name,
        'signer_email': sig.signer_email,
        'signer_role': sig.signer_role,
        'payout_type': sig.payout_type,
        'payout_ref_id': str(sig.payout_ref_id),
        'action': sig.action,
        'amount': _money_text(sig.amount),
        'payee_name': sig.payee_name,
        'payload': sig.payload,
        'statement': sig.statement,
        'signature_image_key': sig.signature_image_key,
        'signature_image_sha256': sig.signature_image_sha256,
        'auth_method': sig.auth_method,
        'ip_address': sig.ip_address,
        'user_agent': sig.user_agent,
        'signed_at': sig.signed_at.isoformat(),
    }


def compute_record_hash(sig):
    canonical = json.dumps(_hash_fields(sig), sort_keys=True, ensure_ascii=False, separators=(',', ':'))
    return hashlib.sha256(canonical.encode('utf-8')).hexdigest()


def store_signature_image(signature_png, payout_type, payout_ref_id):
    """
    把簽名圖上傳到 R2。請在 transaction.atomic() 之前呼叫，避免拿著資料列鎖等網路。
    回傳 ({'key', 'sha256'}, None) 代表成功；(None, Response) 代表上傳失敗，呼叫端直接回傳，
    撥款狀態不會被改。上傳成功但後面撥款被擋下（例如已被別人處理）時，R2 會留下一個
    沒人引用的圖檔，不影響資料正確性。
    """
    try:
        key = upload_private_bytes(
            signature_png,
            f"payout-signatures/{payout_type}/{payout_ref_id}/{uuid.uuid4().hex}.png",
            'image/png',
        )
    except Exception:
        logger.exception("撥款簽名圖上傳 R2 失敗（%s #%s）", payout_type, payout_ref_id)
        return None, Response({
            'success': False,
            'err': '簽名圖儲存失敗，撥款未完成，請稍後再試'
        }, status=status.HTTP_502_BAD_GATEWAY)
    return {'key': key, 'sha256': hashlib.sha256(signature_png).hexdigest()}, None


def create_payout_signature(request, admin_obj, payout_type, payout_ref_id, action,
                            amount, payee_name, payload, stored_image):
    """
    建立簽核紀錄；請在跟撥款狀態更新同一個 transaction.atomic() 裡呼叫。
    stored_image 是 store_signature_image 的回傳值。
    payload 只放字串／整數，避免 float 或日期在 JSON 存取前後長得不一樣讓 hash 對不上。
    """
    sig = PayoutSignature(
        admin=admin_obj,
        signer_name=admin_obj.name,
        signer_email=admin_obj.email,
        signer_role=admin_obj.role,
        payout_type=payout_type,
        payout_ref_id=str(payout_ref_id),
        action=action,
        amount=Decimal(_money_text(amount)),
        payee_name=(payee_name or '')[:200],
        payload=payload,
        statement=build_signature_statement(admin_obj, payout_type, payout_ref_id, action, amount, payee_name),
        signature_image_key=stored_image['key'],
        signature_image_sha256=stored_image['sha256'],
        auth_method='password',
        ip_address=_get_client_ip(request)[:50],
        user_agent=request.META.get('HTTP_USER_AGENT', '')[:255],
        # 去掉微秒，避免資料庫欄位精度不同讓重算的 hash 對不上
        signed_at=timezone.now().replace(microsecond=0),
    )
    sig.record_hash = compute_record_hash(sig)
    sig.save()
    return sig


def verify_payout_signature(sig):
    return compute_record_hash(sig) == sig.record_hash


def load_signature_image(sig):
    """
    從 R2 讀回簽名圖並比對 SHA-256。
    回傳 (data_url, image_valid)；讀取失敗時回傳 (None, False)。
    """
    try:
        raw = download_private_bytes(sig.signature_image_key)
    except Exception:
        logger.exception("讀取撥款簽名圖失敗（signature_id=%s）", sig.signature_id)
        return None, False
    image_valid = hashlib.sha256(raw).hexdigest() == sig.signature_image_sha256
    return SIGNATURE_IMAGE_PREFIX + base64.b64encode(raw).decode('ascii'), image_valid


def _masked_payload(payload):
    # 舊的簽核紀錄存了完整帳號，紀錄本身不能改（會對不上 record_hash），只在輸出時遮蔽
    if isinstance(payload, dict) and payload.get('bank_account'):
        return {**payload, 'bank_account': mask_bank_account(payload['bank_account'])}
    return payload


def serialize_payout_signature(sig, include_image=False):
    data = {
        'Signature_id': sig.signature_id,
        'Admin_id': sig.admin_id,
        'Signer_name': sig.signer_name,
        'Signer_email': sig.signer_email,
        'Signer_role': sig.signer_role,
        'Payout_type': sig.payout_type,
        'Payout_type_label': PAYOUT_TYPE_LABELS.get(sig.payout_type, sig.payout_type),
        'Payout_ref_id': sig.payout_ref_id,
        'Action': sig.action,
        'Action_label': ACTION_LABELS.get(sig.action, sig.action),
        'Amount': float(sig.amount),
        'Payee_name': sig.payee_name,
        'Payload': _masked_payload(sig.payload),
        'Statement': sig.statement,
        'Auth_method': sig.auth_method,
        'Ip_address': sig.ip_address,
        'User_agent': sig.user_agent,
        'Signed_at': sig.signed_at,
        'Record_hash': sig.record_hash,
        'Is_valid': verify_payout_signature(sig),
    }
    if include_image:
        image, image_valid = load_signature_image(sig)
        data['Signature_image'] = image
        data['Image_valid'] = image_valid
        data['Is_valid'] = data['Is_valid'] and image_valid
    return data
