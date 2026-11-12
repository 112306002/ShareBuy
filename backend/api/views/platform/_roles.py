"""管理員角色權限：各類 admin API 允許的角色與檢查工具"""
import functools


from rest_framework.response import Response
from rest_framework import status

from api.models import (
    Admins,
)

from api.auth_tokens import current_id



# ==============================================================================
# 財務相關 admin API 的共用權限檢查
#
# 背景：AdminLogin.jsx 的「登入身分權限」選單有 Super Admin / Reviewer / Finance
# 三種角色，Finance 的定位是「財務員，僅看帳與審核」。但底下這些會動到金流的
# admin API 原本完全沒檢查角色，只要帶得出存在的 Admin_id 就能呼叫——代表一個
# Reviewer 帳號一樣能結算分潤、確認撥款。這支統一補上角色檢查。
#
# 目前只針對「金流」相關的 admin API 做角色限制（Admins.role 必須是
# 'Super Admin' 或 'Finance' 才放行），KOC/廠商審核那些非金流的 admin API
# 這次沒有動，範圍限定在這次討論的 AdminFinance.jsx 相關端點。
# ==============================================================================

FINANCE_ADMIN_ROLES = {'super_admin', 'finance'}

# 撥款（廠商貨款月結、KOC 分潤撥款）同樣由 finance / super_admin 處理，
# 但每次確認撥款都必須完成電子簽核（見 api/payout_signature.py）。

# KOC / 廠商的核准、退回只有 super_admin / reviewer 能做（finance 不負責審核）。
REVIEW_ADMIN_ROLES = {'super_admin', 'reviewer'}

# 平台客服（support）：退貨處理，以及廠商／消費者／KOC 的客服聊天室
SUPPORT_ADMIN_ROLES = {'super_admin', 'support'}
# 每個管理員角色都能用的頁面（平台總覽、操作紀錄等）
ALL_ADMIN_ROLES = {'super_admin', 'reviewer', 'finance', 'catalog', 'support'}
# 廠商列表：審核員管理廠商、上架人員選擇要代哪家廠商上架都會用到
VENDOR_LIST_ADMIN_ROLES = {'super_admin', 'reviewer', 'catalog'}


def admin_role_required(allowed_roles):
    """
    放在 @api_view 底下的權限裝飾器：GET 從 query string、其他方法從 body 讀 Admin_id，
    角色不在 allowed_roles 就直接回 400／403／404，不會執行 view 本身。
    """
    def decorator(view):
        @functools.wraps(view)
        def wrapped(request, *args, **kwargs):
            source = 'query' if request.method == 'GET' else 'data'
            _admin_obj, err = require_admin_role(request, allowed_roles, source=source)
            if err:
                return err
            return view(request, *args, **kwargs)
        return wrapped
    return decorator


def reject_unless_review_admin(admin_obj):
    """審核類 API 已經自己取到 admin_obj 時用；角色不對回傳 403 Response，通過回傳 None。"""
    if normalize_admin_role(admin_obj.role) in REVIEW_ADMIN_ROLES:
        return None
    return Response({
        'success': False,
        'err': f'此帳號角色「{admin_obj.role}」無權限執行此操作'
    }, status=status.HTTP_403_FORBIDDEN)


def normalize_admin_role(value):
    """把 Super Admin / super admin / super_admin 統一成 super_admin。"""
    return (
        (value or '')
        .strip()
        .lower()
        .replace(' ', '_')
    )


def require_admin_role(request, allowed_roles, source='data'):
    """
    共用權限檢查：確認這個請求帶的 Admin_id 存在，且該管理員的 role 在允許清單裡。
    source='data'：從 POST body 抓 Admin_id（給寫入類 API 用）
    source='query'：從 query string 抓 Admin_id（給 GET 類 API 用）

    回傳 (admin_obj, None) 代表通過檢查；
    回傳 (None, Response) 代表沒通過，呼叫端要直接把這個 Response 回傳給前端、
    不能繼續往下執行。
    """
    params = request.data if source == 'data' else request.query_params
    # 沒帶 Admin_id 就用登入 token 的管理員（AuthTokenMiddleware 已確認兩者一致），
    # 角色檢查不會因為少帶參數就被跳過
    admin_id = params.get('Admin_id') or params.get('admin_id') or current_id(request, 'admin')

    if not admin_id:
        return None, Response({
            'success': False,
            'err': 'Admin_id is required'
        }, status=status.HTTP_400_BAD_REQUEST)

    try:
        admin_obj = Admins.objects.get(admin_id=admin_id)
    except Admins.DoesNotExist:
        return None, Response({
            'success': False,
            'err': 'Admin not found'
        }, status=status.HTTP_404_NOT_FOUND)

    # 比對時忽略大小寫跟前後空白，避免手動建立的測試資料（例如 "super admin"
    # 或 "Super Admin " 多一個空格）誤判成沒有權限。allowed_roles 也用同一套
    # 正規化處理，所以呼叫端傳 {'Super Admin', 'Finance'} 這種原始寫法即可。
    normalized_role = normalize_admin_role(admin_obj.role)
    normalized_allowed = {
        normalize_admin_role(role)
        for role in allowed_roles
    }

    if normalized_role not in normalized_allowed:
        return None, Response({
            'success': False,
            'err': f'此帳號角色「{admin_obj.role}」無權限執行此操作'
        }, status=status.HTTP_403_FORBIDDEN)

    return admin_obj, None
