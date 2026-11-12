"""KOC 管理：申請審核、KOC 列表與任務詳情、任務強制結案／退回、全平台任務"""
import logging
from datetime import timedelta

from django.utils import timezone
from django.db import transaction

from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework import status
from rest_framework import status as http_status

from api.error_messages import serializer_error_message
from api.models import (
    KOCMissionNew,
    CouponNew,
    Admins,
    AdminAuditLogs,
    KOC,
    Application,
    CampaignProduct,
    Submissions,
)

from api.serializers import KOCApproveSerializer, KOCRejectSerializer
from api.views.constants import ROLE_CODE_MAP, STAGE_CODE_MAP, SUBMISSION_REMINDER_DAYS, sync_expired_promoting_missions
from api.emails import send_koc_approval_email
from api.notifications import create_notification
from ._roles import REVIEW_ADMIN_ROLES, admin_role_required, reject_unless_review_admin, require_admin_role

logger = logging.getLogger(__name__)


# 顯示待審核koc名單
@api_view(['GET'])
@permission_classes([AllowAny])
@admin_role_required(REVIEW_ADMIN_ROLES)
def koc_get_pending_list(request):
    # 查所有 approval_status='pending' 的 KOC
    pending_kocs = KOC.objects.filter(
        approval_status='pending'
    ).select_related('user').order_by('koc_id')

    result = []
    for koc in pending_kocs:
        result.append({
            "koc_id": koc.koc_id,
            "user_id": koc.user.user_id,
            "name": koc.user.name,
            "email": koc.user.email,
            "ig_account": koc.ig_account,
            "ig_url": koc.ig_url,
            "fb_account": koc.fb_account,
            "fb_url": koc.fb_url,
            "threads_account": koc.threads_account,
            "threads_url": koc.threads_url,
            "user_role": ROLE_CODE_MAP.get(koc.user.role, -1), 
            "applied_at": koc.user.created_at.strftime('%Y-%m-%d %H:%M') if koc.user.created_at else None,
        })

    return Response({
        "success": True,
        "err": "",
        "pending_list": result,
        "total": len(result)
    }, status=status.HTTP_200_OK)


# 同意koc申請
@api_view(['POST'])
@permission_classes([AllowAny])
def koc_approve(request):
    serializer = KOCApproveSerializer(data=request.data)
    if not serializer.is_valid():
        return Response({
            "success": False,
            "err": serializer_error_message(serializer.errors)
        }, status=http_status.HTTP_400_BAD_REQUEST)

    data = serializer.validated_data

    try:
        admin = Admins.objects.get(pk=data['admin_id'])
    except Admins.DoesNotExist:
        return Response({
            "success": False,
            "err": "找不到對應的管理員"
        }, status=http_status.HTTP_404_NOT_FOUND)

    role_err = reject_unless_review_admin(admin)
    if role_err:
        return role_err

    try:
        koc = KOC.objects.select_related('user').get(pk=data['koc_id'])
    except KOC.DoesNotExist:
        return Response({
            "success": False,
            "err": "找不到對應的 KOC 申請"
        }, status=http_status.HTTP_404_NOT_FOUND)

    if koc.approval_status != 'pending':
        return Response({
            "success": False,
            "err": f"此申請目前狀態為「{koc.get_approval_status_display()}」，無法處理"
        }, status=http_status.HTTP_400_BAD_REQUEST)

    # 更新 KOC 審核狀態
    koc.approval_status = 'approved'
    koc.reject_reason = None
    koc.save()

    # 同步更新 User.role
    user = koc.user
    user.role = '1'
    user.save()

    # 寫入 AdminAuditLogs
    AdminAuditLogs.objects.create(
        admin_id=admin,
        action_type='approve_koc',
        koc=koc,
        action_reason=None,
    )

    # 寄送審核通過通知信；寄信失敗不影響審核結果，只記錄下來
    try:
        send_koc_approval_email(user)
    except Exception as email_error:
        logger.warning(f"寄送 KOC 審核通過通知信失敗（koc_id={koc.koc_id}）: {email_error}")

    return Response({
        "success": True,
        "err": "",
        "koc_id": koc.koc_id,
        "message": "已確認通過"
    }, status=http_status.HTTP_200_OK)


# 否決koc申請
@api_view(['POST'])
@permission_classes([AllowAny])
def koc_reject(request):
    serializer = KOCRejectSerializer(data=request.data)
    if not serializer.is_valid():
        return Response({
            "success": False,
            "err": serializer_error_message(serializer.errors)
        }, status=http_status.HTTP_400_BAD_REQUEST)

    data = serializer.validated_data

    try:
        admin = Admins.objects.get(pk=data['admin_id'])
    except Admins.DoesNotExist:
        return Response({
            "success": False,
            "err": "找不到對應的管理員"
        }, status=http_status.HTTP_404_NOT_FOUND)

    role_err = reject_unless_review_admin(admin)
    if role_err:
        return role_err

    try:
        koc = KOC.objects.select_related('user').get(pk=data['koc_id'])
    except KOC.DoesNotExist:
        return Response({
            "success": False,
            "err": "找不到對應的 KOC 申請"
        }, status=http_status.HTTP_404_NOT_FOUND)

    if koc.approval_status != 'pending':
        return Response({
            "success": False,
            "err": f"此申請目前狀態為「{koc.get_approval_status_display()}」，無法處理"
        }, status=http_status.HTTP_400_BAD_REQUEST)

    # 更新 KOC 審核狀態
    koc.approval_status = 'rejected'
    koc.reject_reason = data['reject_reason']
    koc.save()

    # 寫入 AdminAuditLogs
    AdminAuditLogs.objects.create(
        admin_id=admin,
        action_type='reject_koc',
        koc=koc,
        action_reason=data['reject_reason'],
    )

    # TODO: 寄送審核拒絕通知(信件或簡訊)，告知拒絕原因
    # send_rejection_notification(user, data['reject_reason'])

    return Response({
        "success": True,
        "err": "",
        "koc_id": koc.koc_id,
        "message": "已拒絕此申請"
    }, status=http_status.HTTP_200_OK)

# 顯示koc列表
@api_view(['GET'])
@permission_classes([AllowAny])
@admin_role_required(REVIEW_ADMIN_ROLES)
def koc_get_list(request):
    # 只列出審核通過的 KOC
    kocs = KOC.objects.filter(
        approval_status='approved'
    ).select_related('user').order_by('koc_id')

    result = []
    for koc in kocs:
        result.append({
            "koc_id": koc.koc_id,
            "name": koc.user.name,
            "ig_account": koc.ig_account,
            "ig_url": koc.ig_url,
            "fb_account": koc.fb_account,
            "fb_url": koc.fb_url,
            "threads_account": koc.threads_account,
            "threads_url": koc.threads_url,
            "status": 1 if koc.is_suspended else 0,  # 0:已啟用, 1:已停權
        })

    return Response({
        "success": True,
        "err": "",
        "koc_list": result,
        "total": len(result)
    }, status=http_status.HTTP_200_OK)

# 獲取koc任務詳情
@api_view(['GET'])
@permission_classes([AllowAny])
@admin_role_required(REVIEW_ADMIN_ROLES)
def koc_get_detail(request):
    sync_expired_promoting_missions()

    koc_id = request.query_params.get('koc_id')
    user_id = request.query_params.get('User_id')
    application_id = request.query_params.get('Application_id')
    kocmission_id = request.query_params.get('KOCMisson_id')
    status_param = request.query_params.get('Status')

    # 至少要有一個參數
    if not any([koc_id, user_id, application_id, kocmission_id]):
        return Response({
            "success": False,
            "err": "請至少提供一個查詢參數"
        }, status=http_status.HTTP_400_BAD_REQUEST)

    # 先找到 KOC
    try:
        if koc_id:
            koc = KOC.objects.select_related('user').get(pk=koc_id)
        elif user_id:
            koc = KOC.objects.select_related('user').get(user_id=user_id)
        else:
            koc = None
    except KOC.DoesNotExist:
        return Response({
            "success": False,
            "err": "找不到對應的 KOC"
        }, status=http_status.HTTP_404_NOT_FOUND)

    # 查詢 Application
    applications = Application.objects.filter(
        koc=koc
    ).select_related('campaign__vendor') if koc else Application.objects.none()

    if application_id:
        applications = applications.filter(application_id=application_id)
    if status_param:
        applications = applications.filter(status=status_param)

    applications = list(applications)

    # 🔥 批次查出所有活動的商品，避免迴圈內逐一查詢
    campaign_ids = [app.campaign_id for app in applications]
    campaign_products = CampaignProduct.objects.filter(
        campaign_id__in=campaign_ids
    ).select_related('product')
    product_id_map = {}
    for cp in campaign_products:
        if cp.campaign_id not in product_id_map and cp.product:
            product_id_map[cp.campaign_id] = cp.product.product_id

    # 🔥 批次查出所有申請對應的任務，依 application_id 分組，避免迴圈內逐一查詢
    missions_qs = KOCMissionNew.objects.filter(application__in=applications)
    if kocmission_id:
        missions_qs = missions_qs.filter(kocmission_id=kocmission_id)
    missions_qs = list(missions_qs)

    missions_by_application = {}
    for mission in missions_qs:
        missions_by_application.setdefault(mission.application_id, []).append(mission)

    # 🔥 批次查出所有任務對應的優惠碼，避免迴圈內逐一查詢
    coupons = CouponNew.objects.filter(kocmission__in=missions_qs)
    coupon_map = {}
    for coupon in coupons:
        if coupon.kocmission_id not in coupon_map:
            coupon_map[coupon.kocmission_id] = coupon

    result = []
    for app in applications:
        campaign = app.campaign
        vendor = campaign.vendor

        product_id = product_id_map.get(campaign.campaign_id)

        for mission in missions_by_application.get(app.application_id, []):
            # 取得優惠碼
            coupon = coupon_map.get(mission.kocmission_id)

            result.append({
                # Application 層級
                "Application_id": str(app.application_id),
                "User_id": koc.user.user_id if koc else None,
                "Brand_id": str(vendor.vendor_id),
                "Mission_id": str(campaign.campaign_id),
                "Status": app.status,

                # KOCMission 層級
                "KOCMisson_id": str(mission.kocmission_id),
                "Product_id": str(product_id) if product_id else None,
                "Promotion_code": coupon.promotion_code if coupon else None,
                "Stage": STAGE_CODE_MAP.get(mission.stage),
                "Tasks_id": str(mission.kocmission_id),
                "Deadline": campaign.end_date.strftime('%Y-%m-%d %H:%M') if campaign.end_date else None,
            })

    return Response({
        "success": True,
        "err": "",
        "total": len(result),
        "data": result
    }, status=http_status.HTTP_200_OK)
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework import status
from api.models import Admins, AdminAuditLogs

# ==============================================================================
# KOC 任務的管理員例外處理
#
# 任務階段平常由流程自動推進（廠商核准申請 → 撰寫文案 → KOC 交文案 → 審核中 →
# 廠商通過 → 待發佈 → KOC 交連結 → 推廣中 → 活動結束自動結案），管理員不能再
# 任意指定階段，只保留兩種例外操作，且都必須填寫原因並寫入操作紀錄：
#   POST /platform/kocmission/forceClose   強制結案（違規、廠商要求終止等）
#   POST /platform/kocmission/revertStage  退回上一階段（更正誤操作）
# Body: Admin_id, KOCMission_id, Reason
# ==============================================================================

MISSION_ADMIN_ROLES = {'super_admin', 'reviewer'}
MISSION_STAGE_LABELS = {
    'writing': '撰寫文案',
    'reviewing': '文案確認中',
    'publishing': '待發佈',
    'promoting': '推廣中',
    'completed': '已結案',
}
# 可以退回的階段 → 退回後的階段。
# KOC 不再提交文案給廠商審核（任務核准後直接進入待發佈），所以只剩推廣中可以退回待發佈。
MISSION_REVERT_TARGET = {
    'promoting': 'publishing',
}


def _get_mission_for_admin_action(request):
    """共用檢查：管理員角色、任務存在、原因必填。回傳 (admin, mission, reason, err)。"""
    admin_obj, err = require_admin_role(request, MISSION_ADMIN_ROLES, source='data')
    if err:
        return None, None, None, err

    reason = (request.data.get('Reason') or '').strip()
    if not reason:
        return None, None, None, Response({
            'success': False,
            'err': '請填寫處理原因'
        }, status=http_status.HTTP_400_BAD_REQUEST)

    try:
        mission = KOCMissionNew.objects.select_related(
            'application__campaign__vendor', 'koc__user'
        ).get(pk=request.data.get('KOCMission_id'))
    except (KOCMissionNew.DoesNotExist, ValueError, TypeError):
        return None, None, None, Response({
            'success': False,
            'err': '找不到對應的 KOC 任務'
        }, status=http_status.HTTP_404_NOT_FOUND)

    return admin_obj, mission, reason, None


def _notify_mission_parties(mission, title, body):
    """通知任務的 KOC 與廠商；通知失敗不影響操作本身。"""
    campaign = mission.application.campaign
    if mission.koc and mission.koc.user:
        create_notification(
            user=mission.koc.user,
            category='koc',
            title=title,
            body=body,
            reference_type='koc_home',
            reference_id=str(mission.kocmission_id),
        )
    if campaign.vendor:
        create_notification(
            vendor=campaign.vendor,
            category='koc',
            title=title,
            body=body,
        )


@api_view(['POST'])
@permission_classes([AllowAny])
def admin_force_close_mission(request):
    sync_expired_promoting_missions()

    admin_obj, mission, reason, err = _get_mission_for_admin_action(request)
    if err:
        return err

    if mission.stage == 'completed':
        return Response({
            'success': False,
            'err': '這個任務已經結束了'
        }, status=http_status.HTTP_400_BAD_REQUEST)

    previous_stage = mission.stage
    campaign = mission.application.campaign

    with transaction.atomic():
        mission.stage = 'completed'
        mission.end_reason = 'admin_closed'
        mission.save(update_fields=['stage', 'end_reason'])

        # 結案後優惠碼與推廣連結不能再使用；終止前下的訂單仍會給分潤
        CouponNew.objects.filter(kocmission=mission).update(status='inactive', deactivated_at=timezone.now())

        AdminAuditLogs.objects.create(
            admin_id=admin_obj,
            action_type='admin_close_mission',
            tasks_id=str(mission.kocmission_id),
            koc=mission.koc,
            vendor=campaign.vendor,
            action_reason=f'{MISSION_STAGE_LABELS.get(previous_stage, previous_stage)} → 強制結案：{reason}',
        )

    _notify_mission_parties(
        mission,
        title='任務已由平台終止',
        body=f'案件「{campaign.name}」的任務已由平台終止，原因：{reason}',
    )

    return Response({
        'success': True,
        'err': '',
        'KOCMission_id': mission.kocmission_id,
        'Stage': STAGE_CODE_MAP.get(mission.stage),
    }, status=http_status.HTTP_200_OK)


@api_view(['POST'])
@permission_classes([AllowAny])
def admin_revert_mission_stage(request):
    sync_expired_promoting_missions()

    admin_obj, mission, reason, err = _get_mission_for_admin_action(request)
    if err:
        return err

    previous_stage = mission.stage
    target_stage = MISSION_REVERT_TARGET.get(previous_stage)
    if not target_stage:
        return Response({
            'success': False,
            'err': f'「{MISSION_STAGE_LABELS.get(previous_stage, previous_stage)}」階段的任務無法退回'
        }, status=http_status.HTTP_400_BAD_REQUEST)

    campaign = mission.application.campaign
    submissions = Submissions.objects.filter(kocmission=mission).order_by('-submitted_time')
    platform_feedback = f'平台退回：{reason}'

    with transaction.atomic():
        update_fields = ['stage']
        mission.stage = target_stage

        if previous_stage == 'promoting':
            # 推廣中 → 待發佈：作品連結標成退回，KOC 要重新提交連結；
            # 優惠碼是在提交連結時啟用的，一起停用，重新提交連結後會再啟用
            latest_link = submissions.filter(submission_type='link').first()
            if latest_link:
                latest_link.status = 'revising'
                latest_link.vendor_feedback = platform_feedback
                latest_link.save(update_fields=['status', 'vendor_feedback'])
            CouponNew.objects.filter(kocmission=mission).update(status='inactive', deactivated_at=timezone.now())

        # 回到需要 KOC 交件的階段時，比照正常流程重新起算交件提醒期限
        if target_stage in ('writing', 'publishing'):
            mission.submission_deadline_at = timezone.now() + timedelta(days=SUBMISSION_REMINDER_DAYS)
            mission.submission_reminder_sent = False
            update_fields += ['submission_deadline_at', 'submission_reminder_sent']

        mission.save(update_fields=update_fields)

        AdminAuditLogs.objects.create(
            admin_id=admin_obj,
            action_type='admin_revert_mission_stage',
            tasks_id=str(mission.kocmission_id),
            koc=mission.koc,
            vendor=campaign.vendor,
            action_reason=(
                f'{MISSION_STAGE_LABELS[previous_stage]} → '
                f'{MISSION_STAGE_LABELS[target_stage]}：{reason}'
            ),
        )

    _notify_mission_parties(
        mission,
        title='任務階段已由平台調整',
        body=(
            f'案件「{campaign.name}」的任務已由平台退回到'
            f'「{MISSION_STAGE_LABELS[target_stage]}」，原因：{reason}'
        ),
    )

    return Response({
        'success': True,
        'err': '',
        'KOCMission_id': mission.kocmission_id,
        'Stage': STAGE_CODE_MAP.get(mission.stage),
    }, status=http_status.HTTP_200_OK)


# 查看全平台所有 KOC 任務
@api_view(['GET'])
@permission_classes([AllowAny])
@admin_role_required(REVIEW_ADMIN_ROLES)
def get_all_missions(request):
    from api.support_topics import campaign_status_label

    sync_expired_promoting_missions()

    # 🔥 用 select_related 一次帶出 koc/user/活動/廠商，避免迴圈內逐一查詢
    missions = KOCMissionNew.objects.select_related(
        'koc__user',
        'application__campaign__vendor'
    ).order_by('-kocmission_id')

    result = []
    for mission in missions:
        campaign = mission.application.campaign

        result.append({
            "kocmission_id": str(mission.kocmission_id),
            "koc_id": mission.koc.koc_id if mission.koc else None,
            "koc_name": mission.koc.user.name if mission.koc else None,
            "vendor_name": campaign.vendor.company_name,
            "stage": STAGE_CODE_MAP.get(mission.stage),
            "deadline": campaign.end_date.strftime('%Y-%m-%d') if campaign.end_date else None,
            # 前端「任務與活動追蹤」依活動分組顯示
            "campaign_id": str(campaign.campaign_id),
            "campaign_name": campaign.name,
            "campaign_status_label": campaign_status_label(campaign),
            "campaign_start": campaign.start_date.strftime('%Y-%m-%d') if campaign.start_date else None,
        })

    return Response({
        "success": True,
        "err": "",
        "missions": result,
        "total": len(result)
    }, status=http_status.HTTP_200_OK)
