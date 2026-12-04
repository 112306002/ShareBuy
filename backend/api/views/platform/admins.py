"""管理員帳號：登入、建立帳號、操作紀錄"""
from django.contrib.auth.hashers import check_password, make_password

from django.db import transaction

from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework import status

from api.models import (
    Admins,
    AdminAuditLogs,
)

from ._roles import ALL_ADMIN_ROLES, admin_role_required, normalize_admin_role, require_admin_role



# ── 平台管理員登入（第一步：帳號密碼）──
# 第二步驗證碼見 api/admin_mfa.py
@api_view(['POST'])
@permission_classes([AllowAny])
def admin_login(request):
    email = request.data.get('Email')
    password = request.data.get('Password')

    if not email or not password:
        return Response(
            {'success': False, 'err': 'Email 和 Password 為必填'},
            status=status.HTTP_400_BAD_REQUEST
        )

    try:
        admin = Admins.objects.get(email=email)
    except Admins.DoesNotExist:
        return Response(
            {'success': False, 'err': '帳號或密碼錯誤'},
            status=status.HTTP_401_UNAUTHORIZED
        )

    if not check_password(password, admin.password):
        return Response(
            {'success': False, 'err': '帳號或密碼錯誤'},
            status=status.HTTP_401_UNAUTHORIZED
        )

    from django.conf import settings

    # 在函式裡 import：api.admin_mfa 會 import api.views，放最上面會循環 import
    from api.admin_mfa import login_success_response, start_login_challenge
    from api.auth_tokens import is_admin_disabled

    if is_admin_disabled(admin):
        return Response(
            {'success': False, 'err': '此管理員帳號已停用'},
            status=status.HTTP_403_FORBIDDEN
        )

    # 兩步驟驗證打開時，密碼正確還不能登入：寄 email 驗證碼，輸入正確（platform/login/verify）才發 token
    if settings.ADMIN_MFA_ENABLED:
        return start_login_challenge(admin, request)
    return login_success_response(admin, request)


# ── 新增管理員帳號（只有 super_admin 可以） ──
# POST /platform/admins/create
# Body: Admin_id（操作者）, Name, Email, Password, Role（reviewer / finance / catalog / support / super_admin）
ADMIN_ACCOUNT_ROLES = {'reviewer', 'finance', 'catalog', 'support', 'super_admin'}
ADMIN_ROLE_LABELS = {'reviewer': '營運專員', 'finance': '財務管理', 'catalog': '上架人員', 'support': '平台客服', 'super_admin': '超級管理員'}
ADMIN_PASSWORD_MIN_LENGTH = 8


@api_view(['POST'])
@permission_classes([AllowAny])
def admin_create_account(request):
    operator, err = require_admin_role(request, {'super_admin'}, source='data')
    if err:
        return err

    name = (request.data.get('Name') or '').strip()
    email = (request.data.get('Email') or '').strip().lower()
    password = request.data.get('Password') or ''
    role = normalize_admin_role(request.data.get('Role'))

    if not name or not email or not password:
        return Response({
            'success': False,
            'err': '姓名、信箱與初始密碼皆為必填'
        }, status=status.HTTP_400_BAD_REQUEST)
    if role not in ADMIN_ACCOUNT_ROLES:
        return Response({
            'success': False,
            'err': '請選擇有效的管理員角色'
        }, status=status.HTTP_400_BAD_REQUEST)
    if len(password) < ADMIN_PASSWORD_MIN_LENGTH:
        return Response({
            'success': False,
            'err': f'初始密碼至少需要 {ADMIN_PASSWORD_MIN_LENGTH} 個字元'
        }, status=status.HTTP_400_BAD_REQUEST)
    if Admins.objects.filter(email__iexact=email).exists():
        return Response({
            'success': False,
            'err': '這個信箱已經是管理員帳號'
        }, status=status.HTTP_400_BAD_REQUEST)

    with transaction.atomic():
        new_admin = Admins.objects.create(
            name=name,
            email=email,
            password=make_password(password),
            role=role,
            status='active',
        )
        AdminAuditLogs.objects.create(
            admin_id=operator,
            action_type='create_admin',
            action_reason=f'建立{ADMIN_ROLE_LABELS[role]}帳號：{name}（{email}）',
        )

    return Response({
        'success': True,
        'err': '',
        'Admin_id': new_admin.admin_id,
        'Name': new_admin.name,
        'Email': new_admin.email,
        'Role': new_admin.role,
    }, status=status.HTTP_201_CREATED)


# 操作紀錄 action_type 的中文名稱（平台總覽「最新系統動態」、操作紀錄頁顯示用）
# 目前還會寫入的操作類型（篩選選單只列這些）。新增操作類型時，前端 admin/auditActionLabels.js 要一起加；
# 漏加的話 api/test_audit_action_labels.py 會失敗。
AUDIT_ACTION_LABELS = {
    'approve_koc': '核准 KOC 申請',
    'reject_koc': '退回 KOC 申請',
    'approve_vendor': '核准廠商入駐',
    'reject_vendor': '退回廠商申請',
    'review_vendor': '更新廠商確認狀態',
    'export_koc_payout_transfers': '匯出 KOC 撥款帳號 CSV',
    'export_vendor_payout_transfers': '匯出廠商貨款帳號 CSV',
    'generate_vendor_monthly_payout_batch': '產生廠商月撥款批次',
    'confirm_vendor_monthly_payout': '確認廠商月撥款',
    'vendor_monthly_payout_failed': '廠商月撥款失敗',
    'generate_koc_payouts': '產生 KOC 撥款',
    'confirm_koc_payout_completed': '確認 KOC 撥款完成',
    'confirm_koc_payout_failed': 'KOC 撥款失敗',
    'resolve_return_dispute_approve': '退貨爭議：同意退款',
    'resolve_return_dispute_reject': '退貨爭議：維持拒絕',
    'create_admin': '新增管理員帳號',
    'update_product_cost': '設定商品成本價',
    'set_product_price': '設定商品售價',
    'return_refund': '確認退貨退款',
    'return_manual_refunded': '人工退款完成',
    'return_reject': '退貨不予退款',
    'admin_close_mission': '強制結案 KOC 任務',
    'approve_coupon_disable': '核准廠商停用優惠碼',
    'reject_coupon_disable': '退回廠商停用優惠碼申請',
    'admin_revert_mission_stage': '退回 KOC 任務階段',
    'unclaimed_record_add': '登記買家逾期未取',
    'unclaimed_record_delete': '刪除買家未取紀錄',
    'unclaimed_refund': '逾期未取訂單退款',
    'unclaimed_manual_refunded': '逾期未取人工退款完成',
    'update_vendor_shipping_fee_payer': '變更廠商運費負擔方',
    'approve_campaign_end': '核准廠商提前結束活動',
    'reject_campaign_end': '退回廠商提前結束活動申請',
}

# 舊功能留下的紀錄：程式已經不會再寫入，只用來把舊紀錄顯示成中文，不列在篩選選單裡
LEGACY_AUDIT_ACTION_LABELS = {
    'generate_vendor_monthly_settlement': '產生廠商貨款月結單（舊）',
    'confirm_vendor_settlement_paid': '確認廠商貨款已撥付（舊）',
    'confirm_vendor_settlement_failed': '廠商貨款撥付失敗（舊）',
    'reject_vendor_settlement_payment': '退回廠商貨款撥付（舊）',
    'confirm_vendor_remittance_issued': '確認廠商匯款已開立（舊）',
    'confirm_vendor_payout_completed': '確認廠商撥款完成（舊）',
    'run_monthly_vendor_payouts': '執行廠商月撥款（舊）',
    'settle_vendor_earnings': '結算廠商收入（舊）',
    'settle_campaign_earnings': '結算活動分潤（舊）',
    'notify_vendor_review_overdue': '提醒廠商確認逾期（舊）',
    'return_confirm_received': '平台確認收到退貨（舊）',
}

# tasks_id 欄位依操作類型存不同東西（撥款批次、商品、任務、退貨單…），顯示時要用對應的名稱
AUDIT_TASK_REF_LABELS = {
    'generate_vendor_monthly_payout_batch': '撥款批次',
    'confirm_vendor_monthly_payout': '撥款批次',
    'vendor_monthly_payout_failed': '撥款批次',
    'confirm_koc_payout_completed': 'KOC 撥款單',
    'confirm_koc_payout_failed': 'KOC 撥款單',
    'update_product_cost': '商品',
    'set_product_price': '商品',
    'admin_close_mission': 'KOC 任務',
    'admin_revert_mission_stage': 'KOC 任務',
    'approve_coupon_disable': 'KOC 任務',
    'reject_coupon_disable': 'KOC 任務',
    'return_refund': '退貨單',
    'return_manual_refunded': '退貨單',
    'return_reject': '退貨單',
    'unclaimed_record_add': '訂單',
    'unclaimed_record_delete': '訂單',
    'unclaimed_refund': '訂單',
    'unclaimed_manual_refunded': '訂單',
}


# 找不到中文名稱時顯示這個，不把 update_xxx 這種程式代碼直接給管理員看
UNKNOWN_AUDIT_ACTION_LABEL = '其他操作'


def audit_action_label(action_type):
    return (
        AUDIT_ACTION_LABELS.get(action_type)
        or LEGACY_AUDIT_ACTION_LABELS.get(action_type)
        or UNKNOWN_AUDIT_ACTION_LABEL
    )


# ── 查看管理員操作紀錄 ──
# 超級管理員看得到所有管理員的紀錄，可再用 Operator_id（某位管理員）、Operator_role（某種角色）篩選；
# 其他角色只看得到自己的操作。Admin_id 是登入者本人（權限檢查用），不是篩選條件。
# 選填 Action_type、Vendor_id、Influencer_id；limit：只取最新 N 筆（平台總覽用）
@api_view(['GET'])
@permission_classes([AllowAny])
@admin_role_required(ALL_ADMIN_ROLES)
def get_audit_logs(request):
    viewer, _err = require_admin_role(request, ALL_ADMIN_ROLES, source='query')
    action_type = request.query_params.get('Action_type', None)
    vendor_id = request.query_params.get('Vendor_id', None)
    influencer_id = request.query_params.get('Influencer_id', None)
    limit = request.query_params.get('limit', None)

    logs = AdminAuditLogs.objects.select_related('admin_id', 'vendor', 'koc__user').order_by('-created_at')

    if normalize_admin_role(viewer.role) == 'super_admin':
        operator_id = request.query_params.get('Operator_id')
        if operator_id:
            logs = logs.filter(admin_id=operator_id)
        operator_role = normalize_admin_role(request.query_params.get('Operator_role'))
        if operator_role:
            # 舊資料的 role 可能存成 "Super Admin"，所以先撈出該角色的管理員再篩
            logs = logs.filter(admin_id__in=[
                a.admin_id for a in Admins.objects.only('admin_id', 'role')
                if normalize_admin_role(a.role) == operator_role
            ])
    else:
        logs = logs.filter(admin_id=viewer.admin_id)

    if action_type:
        logs = logs.filter(action_type=action_type)
    if vendor_id:
        logs = logs.filter(vendor_id=vendor_id)
    if influencer_id:
        logs = logs.filter(koc_id=influencer_id)
    if limit and limit.isdigit():
        logs = logs[:int(limit)]

    result = []
    for log in logs:
        operator_role = normalize_admin_role(log.admin_id.role)
        targets = []
        if log.vendor_id:
            targets.append({'label': '廠商', 'value': log.vendor.company_name if log.vendor else log.vendor_id})
        if log.koc_id:
            koc_user = log.koc.user if log.koc else None
            targets.append({
                'label': 'KOC',
                'value': ((koc_user.display_name or koc_user.name) if koc_user else '') or log.koc_id,
            })
        if log.tasks_id:
            targets.append({'label': AUDIT_TASK_REF_LABELS.get(log.action_type, '編號'), 'value': log.tasks_id})
        if log.submission_id:
            targets.append({'label': '投稿', 'value': log.submission_id})
        result.append({
            'Log_id': log.log_id,
            'Admin_id': log.admin_id.admin_id,
            'Admin_name': log.admin_id.name,
            'Admin_role': operator_role,
            'Admin_role_label': ADMIN_ROLE_LABELS.get(operator_role, log.admin_id.role or ''),
            'Action_type': log.action_type,
            'Action_label': audit_action_label(log.action_type),
            'Is_legacy_action': log.action_type not in AUDIT_ACTION_LABELS,
            'Submission_id': log.submission_id,
            'Tasks_id': log.tasks_id,
            'Influencer_id': log.koc_id,
            'Vendor_id': log.vendor_id,
            'Targets': targets,
            'Action_reason': log.action_reason,
            'created_at': log.created_at,
        })

    return Response(result, status=status.HTTP_200_OK)
