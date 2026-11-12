"""KOC 任務：交作品連結、任務詳情與列表、各階段數量、已結案已讀"""
from datetime import timedelta

from django.utils import timezone
from django.db.models import Count, Sum
from rest_framework.decorators import api_view, permission_classes
from rest_framework.response import Response
from rest_framework.permissions import AllowAny   # 引入「允許任何人」
from rest_framework import status as http_status
from ...serializers import (
    MissionSubmitSerializer,
)
from api.error_messages import serializer_error_message
from api.models import CampaignProduct, Application, KOC, KOCMissionNew, Submissions, CouponNew, Earnings
from ..constants import (
    APPLICATION_STATUS_CODE_MAP,
    STAGE_CODE_MAP,
    SUBMISSION_TYPE_MAP,
    SUBMISSION_STATUS_CODE_MAP,
    STAGE_ALLOWED_SUBMISSION_TYPE,
    sync_expired_promoting_missions,
    exclude_hidden_missions,
    is_mission_hidden,
)
from ._shared import _own_mission_q
from .applications import _auto_approve_overdue_for_user



#繳交、修改文案/作品
@api_view(['POST'])
@permission_classes([AllowAny])
def mission_submit(request):
    serializer = MissionSubmitSerializer(data=request.data)
    if not serializer.is_valid():
        return Response({
            "success": False,
            "err": serializer_error_message(serializer.errors)
        }, status=http_status.HTTP_400_BAD_REQUEST)

    data = serializer.validated_data

    try:
        mission = KOCMissionNew.objects.filter(_own_mission_q(request)).get(pk=data['KOCMission_id'])
    except KOCMissionNew.DoesNotExist:
        return Response({
            "success": False,
            "err": "找不到對應的 KOC 任務"
        }, status=http_status.HTTP_404_NOT_FOUND)

    submission_type_db = SUBMISSION_TYPE_MAP[data['submission_type']]
    if submission_type_db == 'text':
        return Response({
            "success": False,
            "err": "已不需要提交文案給廠商確認，請直接發佈貼文並上傳作品連結"
        }, status=http_status.HTTP_400_BAD_REQUEST)

    # 驗證目前 stage 是否允許這種提交類型
    allowed_type = STAGE_ALLOWED_SUBMISSION_TYPE.get(mission.stage)
    if allowed_type is None:
        return Response({
            "success": False,
            "err": "目前任務階段不允許提交"
        }, status=http_status.HTTP_400_BAD_REQUEST)
    if submission_type_db != allowed_type:
        return Response({
            "success": False,
            "err": "提交類型與目前任務階段不符"
        }, status=http_status.HTTP_400_BAD_REQUEST)

    # 防止重複提交：審核中或已通過時不可再次提交
    existing = Submissions.objects.filter(
        kocmission=mission,
        submission_type=submission_type_db,
        status__in=['pending', 'approved']
    ).exists()
    if existing:
        return Response({
            "success": False,
            "err": "請勿重複提交"
        }, status=http_status.HTTP_400_BAD_REQUEST)
    submission = Submissions.objects.create(
        kocmission=mission,
        submission_type=submission_type_db,
        text_content=data.get('text_content'),
        content_url=data.get('content_url'),
        status='pending',
        submitted_time=timezone.now(),
    )

    # 依提交類型，推進任務 stage（文案已不再提交，只剩作品連結）
    if submission_type_db == 'link':
        # 連結提交後，優惠碼立刻啟用(解法一：不等廠商審核)
        try:
            coupon = CouponNew.objects.get(kocmission=mission)
            if coupon.status == 'inactive':
                coupon.status = 'active'
                coupon.save()
        except CouponNew.DoesNotExist:
            # 這個任務沒有對應的優惠碼，跳過(不報錯，繼續正常回傳)
            pass
        # 連結提交後進入推廣中，等活動截止日到期才會自動轉為已結案
        mission.stage = 'promoting'
        mission.save()

    return Response({
        "success": True,
        "err": "",
        "submission_id": str(submission.submission_id),
        "status": SUBMISSION_STATUS_CODE_MAP[submission.status]
    }, status=http_status.HTTP_200_OK)


#獲取任務不同階段內容
@api_view(['GET'])
@permission_classes([AllowAny])
def mission_get_detail(request):
    sync_expired_promoting_missions()

    mission_id = request.query_params.get('KOCMission_id')

    if not mission_id:
        return Response({
            "success": False,
            "err": "KOCMission_id 為必填"
        }, status=http_status.HTTP_400_BAD_REQUEST)

    try:
        mission = KOCMissionNew.objects.filter(_own_mission_q(request)).select_related('application__campaign').get(pk=mission_id)
    except KOCMissionNew.DoesNotExist:
        return Response({
            "success": False,
            "err": "找不到對應的任務"
        }, status=http_status.HTTP_404_NOT_FOUND)

    # 已結束超過 30 天的任務不再顯示詳情（軟隱藏，資料庫仍保留）
    if is_mission_hidden(mission):
        return Response({
            "success": False,
            "err": "此任務已超過顯示期限"
        }, status=http_status.HTTP_404_NOT_FOUND)

    #latest_submission = Submissions.objects.filter(kocmission=mission).order_by('-submitted_time').first()
    latest_submission = Submissions.objects.filter(
        kocmission=mission,
        status__in=['pending', 'revising', 'approved']
    ).order_by('-submission_id').first()

    # 查詢這個任務對應的優惠碼
    coupon = CouponNew.objects.filter(kocmission=mission).first()

    earnings_total = 0
    if mission.stage in ('promoting', 'completed'):
        earnings_total = Earnings.objects.filter(
            kocmission=mission,
            status__in=['pending', 'withdrawable', 'transferred']
        ).aggregate(total=Sum('amount'))['total'] or 0

    return Response({
        "success": True,
        "err": "",
        "KOCMission_id": str(mission.kocmission_id),
        "campaign_name": mission.application.campaign.name,
        "campaign_description": mission.application.campaign.description,
        # 推廣文案：廠商勾選「直接使用商品簡介」時，改給活動商品的簡介文字與說明圖／PDF
        **_mission_promo_copy(mission.application.campaign),
        "stage": STAGE_CODE_MAP[mission.stage],
        "end_reason": mission.end_reason,
        "text_content": latest_submission.text_content if latest_submission else None,
        "file_url": latest_submission.content_url if latest_submission else None,
        "vendor_feedback": latest_submission.vendor_feedback if latest_submission else None,
        "promotion_code": coupon.promotion_code if coupon else None,
        "coupon_status": coupon.status if coupon else None,
        # 這組優惠碼的折扣（平台設定），任務頁顯示給 KOC 推廣時參考
        **_mission_coupon_discount(mission),
        "earnings_total": earnings_total,
    }, status=http_status.HTTP_200_OK)

def _mission_coupon_discount(mission):
    rule = CampaignProduct.objects.filter(campaign_id=mission.application.campaign_id).order_by("pk").first()
    return {
        "discount_type": rule.discount_type if rule else None,
        "discount_value": float(rule.discount_value) if rule else None,
    }


def _mission_promo_copy(campaign):
    """
    KOC 任務頁的推廣文案（文字與廠商另外附的素材圖／PDF）。廠商沒另外寫、勾選「直接使用商品簡介」時，用活動商品當下的
    商品簡介（Product.description 與 description_files），商品簡介改了這裡會跟著變。
    回傳 promo_copy（文字）、promo_copy_files（附件）、promo_copy_source（campaign / product_description）。
    """
    if not campaign.promo_copy_from_description:
        return {
            "promo_copy": campaign.promo_copy,
            "promo_copy_files": campaign.promo_copy_files or [],
            "promo_copy_source": "campaign",
        }

    products = [
        cp.product
        for cp in CampaignProduct.objects.filter(campaign=campaign).select_related("product").order_by("pk")
    ]
    texts = [(product.description or "").strip() for product in products]
    return {
        "promo_copy": "\n\n".join(text for text in texts if text),
        "promo_copy_files": [file for product in products for file in (product.description_files or [])],
        "promo_copy_source": "product_description",
    }


#獲取任務完整狀態
@api_view(['GET'])
@permission_classes([AllowAny])
def get_mission_list(request):
    sync_expired_promoting_missions()

    user_id = request.query_params.get('User_id')
    stage_param = request.query_params.get('stage')

    if not user_id:
        return Response({
            "success": False,
            "err": "User_id 為必填"
        }, status=http_status.HTTP_400_BAD_REQUEST)

    try:
        koc = KOC.objects.get(user_id=user_id)
    except KOC.DoesNotExist:
        return Response({
            "success": False,
            "err": "找不到對應的 KOC"
        }, status=http_status.HTTP_404_NOT_FOUND)

    missions = exclude_hidden_missions(
        KOCMissionNew.objects.filter(koc=koc).select_related('application__campaign__vendor')
    )

    # stage 是可選參數：如果有帶，篩出特定階段；沒帶就回全部階段（給前端自己分組用）
    if stage_param is not None:
        stage_reverse_map = {v: k for k, v in STAGE_CODE_MAP.items()}
        try:
            db_stage = stage_reverse_map[int(stage_param)]
        except (ValueError, KeyError):
            return Response({
                "success": False,
                "err": "stage 參數不正確"
            }, status=http_status.HTTP_400_BAD_REQUEST)
        missions = missions.filter(stage=db_stage)

    missions = list(missions)

    # 🔥 批次查出所有任務對應活動的商品圖片，避免迴圈內逐一查詢
    campaign_ids = [mission.application.campaign_id for mission in missions]
    campaign_products = CampaignProduct.objects.filter(
        campaign_id__in=campaign_ids
    ).select_related('product')
    image_map = {}
    for cp in campaign_products:
        if cp.campaign_id not in image_map and cp.product:
            image_map[cp.campaign_id] = cp.product.image_url

    # 🔥 批次查出所有推廣中／已結案任務的分潤總額，避免迴圈內逐一查詢
    earning_visible_mission_ids = [
        mission.kocmission_id for mission in missions
        if mission.stage in ('promoting', 'completed')
    ]
    earnings_totals = (
        Earnings.objects.filter(
            kocmission_id__in=earning_visible_mission_ids,
            status__in=['pending','withdrawable', 'transferred']
        )
        .values('kocmission_id')
        .annotate(total=Sum('amount'))
    )
    earnings_map = {row['kocmission_id']: row['total'] for row in earnings_totals}

    # 🔥 批次查出「文案被退回、還沒重新提交」的任務，讓撰寫文案分頁能顯示「文案退回，請修改」
    # 而不是跟全新任務一樣顯示「撰寫中」。同一個任務可能被退回過好幾次，只留最新一筆的意見。
    writing_mission_ids = [
        mission.kocmission_id for mission in missions
        if mission.stage == 'writing'
    ]
    revising_feedback_map = {}
    revising_submissions = Submissions.objects.filter(
        kocmission_id__in=writing_mission_ids,
        submission_type='text',
        status='revising'
    ).order_by('kocmission_id', '-submission_id')
    for submission in revising_submissions:
        if submission.kocmission_id not in revising_feedback_map:
            revising_feedback_map[submission.kocmission_id] = submission.vendor_feedback

    today = timezone.localdate()

    result = []
    for mission in missions:
        campaign = mission.application.campaign
        campaign_image = image_map.get(campaign.campaign_id)
        vendor_feedback = revising_feedback_map.get(mission.kocmission_id)

        # 任務是否已過期：不管卡在哪個階段，只要現在日期超過「活動截止日 + 推廣寬限天數」
        # 就算過期。已結案(completed)代表任務本身有正常跑完，不算過期；
        # promoting 階段另外有 sync_expired_promoting_missions 用 end_date（不含寬限期）
        # 提早轉成 completed，所以實務上這裡主要會抓到卡在撰寫/審核/上傳階段沒完成的任務。
        is_expired = (
            mission.stage != 'completed'
            and campaign.end_date is not None
            and today > (campaign.end_date + timedelta(days=campaign.promo_days or 0)).date()
        )

        result.append({
            "KOCMission_id": str(mission.kocmission_id),
            "campaign_name": campaign.name,
            "campaign_image": campaign_image,
            "stage": STAGE_CODE_MAP[mission.stage],
            "vendor_name": campaign.vendor.company_name,
            "deadline": campaign.end_date.strftime('%Y-%m-%d') if campaign.end_date else None,
            "earnings_total": earnings_map.get(mission.kocmission_id, 0) if mission.stage in ('promoting', 'completed') else 0,
            "is_revising": vendor_feedback is not None,
            "vendor_feedback": vendor_feedback,
            "is_expired": is_expired,
            "end_reason": mission.end_reason,
        })

    return Response({
        "success": True,
        "err": "",
        "missions": result
    }, status=http_status.HTTP_200_OK)


#計算任務次數
@api_view(['GET'])
@permission_classes([AllowAny])
def get_mission_stage_counts(request):
    sync_expired_promoting_missions()

    user_id = request.query_params.get('User_id')
    # 跟 get_application_list 用同一套前置處理，不然徽章數字會把「已經超時自動
    # 核准、只是還沒被任何列表 API 觸發轉換」的申請也算進去，跟列表對不起來
    _auto_approve_overdue_for_user(user_id)

    if not user_id:
        return Response({
            "success": False,
            "err": "User_id 為必填"
        }, status=http_status.HTTP_400_BAD_REQUEST)

    try:
        koc = KOC.objects.get(user_id=user_id)
    except KOC.DoesNotExist:
        return Response({
            "success": False,
            "err": "找不到對應的 KOC"
        }, status=http_status.HTTP_404_NOT_FOUND)

    # 1. 查 Application，依 status 分組計算數量
    application_counts_qs = (
        Application.objects
        .filter(koc=koc)
        .values('status')
        .annotate(count=Count('application_id'))
    )
    application_result = {status_key: 0 for status_key in APPLICATION_STATUS_CODE_MAP.keys()}
    for row in application_counts_qs:
        application_result[row['status']] = row['count']

    # 2. 查 KOCMissionNew，依 stage 分組計算數量（已結束超過顯示期限的要濾掉，
    # 不然徽章數字會跟列表頁實際看到的筆數對不起來）
    mission_counts_qs = (
        exclude_hidden_missions(KOCMissionNew.objects.filter(koc=koc))
        .values('stage')
        .annotate(count=Count('kocmission_id'))
    )
    mission_result = {stage_key: 0 for stage_key in STAGE_CODE_MAP.keys()}
    for row in mission_counts_qs:
        mission_result[row['stage']] = row['count']

    # 「資格審核」徽章 = 審核中 + 已退件但尚未被使用者移除的申請
    qualification_count = application_result['pending'] + application_result['rejected']

    # 「已結案」徽章 = 只算上次看過這個分頁之後才結案的任務（未讀數），不是歷史結案
    # 總數——不然看過一次之後紅點還是會一直留著。從沒看過（completed_tasks_seen_at
    # 是 null）就全部算未讀，跟 mission_result['completed'] 一致。
    if koc.completed_tasks_seen_at:
        completed_count = exclude_hidden_missions(
            KOCMissionNew.objects.filter(
                koc=koc,
                stage='completed',
                updated_at__gt=koc.completed_tasks_seen_at,
            )
        ).count()
    else:
        completed_count = mission_result['completed']

    return Response({
        "success": True,
        "err": "",
        "qualification": qualification_count,
        "writing": mission_result['writing'],
        "reviewing": mission_result['reviewing'],
        "publishing": mission_result['publishing'],
        "promoting": mission_result['promoting'],
        "completed": completed_count,
    }, status=http_status.HTTP_200_OK)


@api_view(['POST'])
@permission_classes([AllowAny])
def mark_completed_tasks_seen(request):
    """
    KOC 打開首頁「已結案」分頁時呼叫，把 completed_tasks_seen_at 更新成現在時間，
    下次 get_mission_stage_counts 算的未讀數就不會再把這之前結案的任務算進去。
    URL: /koc/mission/markCompletedSeen
    data: { User_id }
    """
    user_id = request.data.get('User_id')
    if not user_id:
        return Response({'success': False, 'err': 'User_id 為必填'}, status=http_status.HTTP_400_BAD_REQUEST)

    try:
        koc = KOC.objects.get(user_id=user_id)
    except KOC.DoesNotExist:
        return Response({'success': False, 'err': '找不到對應的 KOC'}, status=http_status.HTTP_404_NOT_FOUND)

    koc.completed_tasks_seen_at = timezone.now()
    koc.save(update_fields=['completed_tasks_seen_at'])

    return Response({
        'success': True,
        'err': '',
    }, status=http_status.HTTP_200_OK)
