"""KOC 端共用：只查得到自己任務的篩選條件"""

from django.db.models import Q
from api.auth_tokens import current_user_id



def _own_mission_q(request, prefix=''):
    """
    登入的 KOC（AuthTokenMiddleware 設的 current_user_id(request)）自己的任務。
    任務的 koc 欄位可能是空的（舊資料），這時看報名紀錄上的 KOC。
    只帶 KOCMission_id／room_id 的 API 一律加上這個條件，避免拿別人的任務編號看或改別人的任務。
    """
    user_id = current_user_id(request)
    return (
        Q(**{f'{prefix}koc__user_id': user_id})
        | Q(**{f'{prefix}koc__isnull': True, f'{prefix}application__koc__user_id': user_id})
    )
