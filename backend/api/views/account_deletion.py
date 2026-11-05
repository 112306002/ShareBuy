import logging

from django.contrib.auth.hashers import check_password
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from api.account_deletion import deletion_blockers, delete_account, has_financial_records
from api.emails import send_account_deleted_email
from api.models import User
from api.rate_limit import _hit, _wait_message

logger = logging.getLogger(__name__)

# 前端要使用者親手打這幾個字，避免誤按
CONFIRM_TEXT = '刪除帳號'
PASSWORD_ATTEMPT_LIMIT = 10
PASSWORD_ATTEMPT_SECONDS = 10 * 60


def _active_user(user_id):
    return User.objects.filter(user_id=user_id, deleted_at__isnull=True).first()


@api_view(['GET'])
@permission_classes([AllowAny])
def account_deletion_check(request):
    """
    刪除帳號前先告訴使用者能不能刪、哪些資料會保留
    URL: /user/account/deletionCheck?user_id=xxx
    """
    user = _active_user(request.query_params.get('user_id'))
    if not user:
        return Response({'success': False, 'err': '找不到對應的使用者'}, status=status.HTTP_404_NOT_FOUND)
    return Response({
        'success': True,
        'err': '',
        'blockers': deletion_blockers(user),
        'financial_records': has_financial_records(user),
        'confirm_text': CONFIRM_TEXT,
    }, status=status.HTTP_200_OK)


@api_view(['POST'])
@permission_classes([AllowAny])
def account_delete(request):
    """
    刪除自己的帳號（去識別化，見 api/account_deletion.py），無法復原
    URL: /user/account/delete
    """
    user = _active_user(request.data.get('user_id'))
    if not user:
        return Response({'success': False, 'err': '找不到對應的使用者'}, status=status.HTTP_404_NOT_FOUND)
    if request.data.get('confirm_text') != CONFIRM_TEXT:
        return Response({'success': False, 'err': f'請輸入「{CONFIRM_TEXT}」確認'}, status=status.HTTP_400_BAD_REQUEST)

    # 登入有次數限制，這裡沒有的話拿到 token 的人可以改打這支 API 猜密碼
    wait = _hit('account-delete', 'account', user.user_id, PASSWORD_ATTEMPT_LIMIT, PASSWORD_ATTEMPT_SECONDS)
    if wait:
        return Response(
            {'success': False, 'err': _wait_message(wait)},
            status=status.HTTP_429_TOO_MANY_REQUESTS, headers={'Retry-After': str(wait)},
        )
    password = request.data.get('password')
    if not isinstance(password, str) or not check_password(password, user.password):
        return Response({'success': False, 'err': '目前密碼不正確'}, status=status.HTTP_401_UNAUTHORIZED)

    # 刪除後就查不到信箱了，先記下來寄確認信
    name, email = user.display_name or user.name, user.email
    blockers, _ = delete_account(user.user_id)
    if blockers:
        return Response(
            {'success': False, 'err': blockers[0], 'blockers': blockers}, status=status.HTTP_409_CONFLICT,
        )

    try:
        send_account_deleted_email(name, email)
    except Exception:
        logger.exception('帳號刪除確認信寄送失敗（user_id=%s）', user.user_id)
    return Response({'success': True, 'err': ''}, status=status.HTTP_200_OK)
