from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from api.account_security import confirm_email_change
from api.auth_tokens import issue_user_token, issue_vendor_token
from api.models import User, Vendor


def _confirm(account, name, code, issue_token):
    error, _ = confirm_email_change(account, code, name)
    if error:
        return Response({'success': False, 'err': error}, status=status.HTTP_400_BAD_REQUEST)
    # 其他裝置的登入已經失效，目前這台換新 token 繼續使用
    return Response({'success': True, 'err': '', 'email': account.email, 'token': issue_token(account)})


@api_view(['POST'])
@permission_classes([AllowAny])
def user_confirm_email_change(request):
    """
    輸入寄到新信箱的驗證碼，完成變更 Email
    URL: /user/email/confirm  {user_id, code}
    """
    user = User.objects.filter(user_id=request.data.get('user_id'), deleted_at__isnull=True).first()
    if not user:
        return Response({'success': False, 'err': '找不到對應的使用者'}, status=status.HTTP_404_NOT_FOUND)
    return _confirm(user, user.display_name or user.name, request.data.get('code'), issue_user_token)


@api_view(['POST'])
@permission_classes([AllowAny])
def vendor_confirm_email_change(request):
    """
    輸入寄到新信箱的驗證碼，完成變更 Email
    URL: /vendor/email/confirm  {vendor_id, code}
    """
    vendor = Vendor.objects.filter(vendor_id=request.data.get('vendor_id')).first()
    if not vendor:
        return Response({'success': False, 'err': '找不到廠商資料'}, status=status.HTTP_404_NOT_FOUND)
    return _confirm(vendor, vendor.contact_name or vendor.company_name, request.data.get('code'), issue_vendor_token)
