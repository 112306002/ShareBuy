"""KOC 帳號：個人資料、推廣代號、申請成為 KOC"""
import logging

from api.account_security import email_changed, email_in_use, require_password, start_email_change
from api.bank_accounts import (
    bank_info_changed, mask_bank_account, notify_bank_change,
)
from django.db import IntegrityError
from rest_framework.decorators import api_view, permission_classes
from rest_framework.response import Response
from rest_framework.permissions import AllowAny   # 引入「允許任何人」
from rest_framework import status as http_status
from ...serializers import (
    UpdateKOCProfileSerializer,
    KOCApplySerializer,
)
from api.promo_codes import clean_handle
from api.error_messages import serializer_error_message
from api.models import User, KOC

logger = logging.getLogger(__name__)


# 獲取koc個人資料
@api_view(['GET'])
@permission_classes([AllowAny])
def get_koc_profile(request):
    user_id = request.query_params.get('user_id')

    if not user_id:
        return Response({
            "success": False,
            "err": "user_id 為必填"
        }, status=http_status.HTTP_400_BAD_REQUEST)

    try:
        user = User.objects.select_related('koc_profile').get(pk=user_id)
    except User.DoesNotExist:
        return Response({
            "success": False,
            "err": "找不到對應的使用者"
        }, status=http_status.HTTP_404_NOT_FOUND)

    try:
        koc = user.koc_profile
    except KOC.DoesNotExist:
        koc = None

    return Response({
        "success": True,
        "err": "",
        "display_name": user.display_name,
        "real_name": user.name,
        "phone": user.phone,
        "email": user.email,
        "password_updated_at": user.password_updated_at,
        "koc_id": koc.koc_id if koc else None,
        "approval_status": koc.approval_status if koc else None,
        "reject_reason": koc.reject_reason if koc else None,
        "address": koc.address if koc else None,
        "bank_account_masked": mask_bank_account(koc.bank_account) if koc else '',
        "bank_number": koc.bank_number if koc else None,
        "ig_account": koc.ig_account if koc else None,
        "fb_account": koc.fb_account if koc else None,
        "fb_url": koc.fb_url if koc else None,
        "threads_account": koc.threads_account if koc else None,
        "promo_handle": (koc.promo_handle or '') if koc else '',
    }, status=http_status.HTTP_200_OK)


# 設定推廣代號（組進之後核准任務的專屬優惠碼，例如 SB-TEA-AMY-3X）。
# 已經發出去的優惠碼不會跟著改，避免 KOC 貼文裡的碼失效。空字串代表取消代號。
@api_view(['POST'])
@permission_classes([AllowAny])
def update_koc_promo_handle(request):
    handle, error = clean_handle(request.data.get('promo_handle'))
    if error:
        return Response({"success": False, "err": error}, status=http_status.HTTP_400_BAD_REQUEST)

    koc = KOC.objects.filter(user_id=request.data.get('user_id')).first()
    if koc is None:
        return Response({"success": False, "err": "此使用者尚未成為 KOC"}, status=http_status.HTTP_404_NOT_FOUND)

    if handle and KOC.objects.filter(promo_handle=handle).exclude(pk=koc.pk).exists():
        return Response({"success": False, "err": "這個代號已經有人使用，請換一個"}, status=http_status.HTTP_400_BAD_REQUEST)

    koc.promo_handle = handle or None
    try:
        koc.save(update_fields=['promo_handle'])
    except IntegrityError:
        # 兩個人同時搶同一個代號
        return Response({"success": False, "err": "這個代號已經有人使用，請換一個"}, status=http_status.HTTP_400_BAD_REQUEST)
    return Response({"success": True, "promo_handle": koc.promo_handle or ''})


# 修改KOC資料 
@api_view(['POST'])
@permission_classes([AllowAny])
def update_koc_profile(request):
    serializer = UpdateKOCProfileSerializer(data=request.data)
    if not serializer.is_valid():
        return Response({
            "success": False,
            "err": serializer_error_message(serializer.errors)
        }, status=http_status.HTTP_400_BAD_REQUEST)

    data = serializer.validated_data

    try:
        user = User.objects.select_related('koc_profile').get(pk=data['user_id'])
    except User.DoesNotExist:
        return Response({
            "success": False,
            "err": "找不到對應的使用者"
        }, status=http_status.HTTP_404_NOT_FOUND)

    try:
        koc = user.koc_profile
    except KOC.DoesNotExist:
        return Response({
            "success": False,
            "err": "此使用者尚未成為 KOC"
        }, status=http_status.HTTP_404_NOT_FOUND)

    # 要先檢查，密碼錯就整筆都不存
    previous_email = user.email
    bank_changed = bank_info_changed({"bank_account": koc.bank_account, "bank_number": koc.bank_number}, data)
    email_was_changed = email_changed(previous_email, data.get('email'))
    if bank_changed or email_was_changed:
        action = '變更 Email' if email_was_changed and not bank_changed else '變更銀行帳戶'
        denied = require_password(f"koc:{koc.koc_id}", user.password, data.get('current_password'), action)
        if denied:
            return denied

    # 更新 User 表欄位
    if data.get('user_name'):
        user.name = data['user_name']
    if data.get('display_name') is not None:
        user.display_name = data['display_name']
    if data.get('phone'):
        user.phone = data['phone']
    # Email 不在這裡直接變更：驗證碼寄到新信箱，輸入後才生效（見 api/account_security.py）
    email_pending = None
    if email_was_changed:
        if email_in_use(user, data['email']):
            return Response({
                "success": False,
                "err": "此 email 已被使用"
            }, status=http_status.HTTP_400_BAD_REQUEST)
        try:
            email_pending = start_email_change(user, user.display_name or user.name, data['email'])
        except Exception:
            logger.exception('變更 Email 驗證碼寄送失敗（user_id=%s）', user.user_id)
            return Response({
                "success": False,
                "err": "驗證碼寄送失敗，請稍後再試；這次的修改都沒有儲存"
            }, status=http_status.HTTP_502_BAD_GATEWAY)
    user.save()

    # 更新 KOC 表欄位
    if data.get('bank_account') is not None:
        koc.bank_account = data['bank_account']
    if data.get('bank_number') is not None:
        koc.bank_number = data['bank_number']
    if data.get('address') is not None:
        koc.address = data['address']
    if data.get('fb_account') is not None:      # 新增
        koc.fb_account = data['fb_account']
    if data.get('fb_url') is not None:
        koc.fb_url = data['fb_url']
    if data.get('ig_account') is not None:      # 新增
        koc.ig_account = data['ig_account']
    if data.get('threads_account') is not None:  # 新增
        koc.threads_account = data['threads_account']
    koc.save()

    if bank_changed:
        notify_bank_change(
            user.display_name or user.name, [previous_email, user.email], koc.bank_number, koc.bank_account,
        )
    return Response({
        "success": True,
        "err": "",
        "user_id": user.user_id,
        "email_pending": email_pending,
    }, status=http_status.HTTP_200_OK)


# 一般使用者申請成為koc
@api_view(['POST'])
@permission_classes([AllowAny])
def koc_apply(request):
    serializer = KOCApplySerializer(data=request.data)
    if not serializer.is_valid():
        return Response({
            "success": False,
            "err": serializer_error_message(serializer.errors)
        }, status=http_status.HTTP_400_BAD_REQUEST)

    data = serializer.validated_data

    try:
        user = User.objects.get(pk=data['user_id'])
    except User.DoesNotExist:
        return Response({
            "success": False,
            "err": "找不到對應的使用者"
        }, status=http_status.HTTP_404_NOT_FOUND)

    # 申請表單也能改 Email，一樣要驗證密碼，否則 token 被偷的人可以從這裡接管帳號
    previous_email = user.email
    email_was_changed = email_changed(previous_email, data.get('email'))
    if email_was_changed:
        denied = require_password(f"user:{user.user_id}", user.password, data.get('current_password'), '變更 Email')
        if denied:
            return denied

    # 如果有填 name 或 email，直接更新 User 表
    user_updated = False
    if data.get('name'):
        user.display_name = data['name']
        user_updated = True
    # Email 不在這裡直接變更：驗證碼寄到新信箱，輸入後才生效
    if email_was_changed and email_in_use(user, data['email']):
        return Response({
            "success": False,
            "err": "此電子郵件已被使用"
        }, status=http_status.HTTP_400_BAD_REQUEST)
    if user_updated:
        user.save()

    existing_koc = KOC.objects.filter(user=user).first()

    email_pending = None
    already_applied = existing_koc and existing_koc.approval_status in ['pending', 'approved']
    if email_was_changed and not already_applied:
        try:
            email_pending = start_email_change(user, user.display_name or user.name, data['email'])
        except Exception:
            logger.exception('變更 Email 驗證碼寄送失敗（user_id=%s）', user.user_id)
            return Response({
                "success": False,
                "err": "驗證碼寄送失敗，請稍後再試"
            }, status=http_status.HTTP_502_BAD_GATEWAY)

    if existing_koc:
        if existing_koc.approval_status in ['pending', 'approved']:
            status_display = '確認中' if existing_koc.approval_status == 'pending' else '已通過'
            return Response({
                "success": False,
                "err": f"您的申請目前狀態為「{status_display}」，無法重複申請"
            }, status=http_status.HTTP_400_BAD_REQUEST)

        elif existing_koc.approval_status == 'rejected':
            # 被拒絕過，允許重新申請
            existing_koc.fb_account = data.get('fb_account') or ''
            existing_koc.fb_url = data.get('fb_url') or ''
            existing_koc.ig_account = data.get('ig_account') or ''
            existing_koc.ig_url = data.get('ig_url') or ''
            existing_koc.threads_account = data.get('threads_account') or ''
            existing_koc.threads_url = data.get('threads_url') or ''
            existing_koc.approval_status = 'pending'
            existing_koc.reject_reason = None
            existing_koc.save()

            return Response({
                "success": True,
                "err": "",
                "email_pending": email_pending,
                "koc_id": existing_koc.koc_id,
                "message": "已重新提交申請，請等待確認"
            }, status=http_status.HTTP_200_OK)

    # 第一次申請
    koc = KOC.objects.create(
        user=user,
        fb_account=data.get('fb_account') or '',
        fb_url=data.get('fb_url') or '',
        ig_account=data.get('ig_account') or '',
        ig_url=data.get('ig_url') or '',
        threads_account=data.get('threads_account') or '',
        threads_url=data.get('threads_url') or '',
        bank_number='',
        bank_account='',
        address=None,
        approval_status='pending',
    )

    return Response({
        "success": True,
        "err": "",
        "email_pending": email_pending,
        "koc_id": koc.koc_id,
        "message": "申請已送出，請等待確認"
    }, status=http_status.HTTP_200_OK)


# ==============================================================================
# 聊天室
# ==============================================================================
