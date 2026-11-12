"""KOC 接案申請：列表、KOC 歷史紀錄、審核（含 72 小時自動通過）、建立任務與專屬優惠碼"""
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework import status
from django.utils import timezone
from datetime import timedelta
from django.db import transaction

from api.error_messages import internal_error_message, serializer_error_message
from api.promo_codes import build_promotion_code


from api.views.constants import (
    SUBMISSION_REMINDER_DAYS,
)
from api.koc_commission import (
    campaign_commission_summary,
)
from api.models import (
    Campaigns, CampaignProduct, Application, KOCMissionNew, CouponNew, KOC,
)
from api.notifications import create_notification

from api.vendor_serializers import (
    VendorApplicationReviewSerializer,
)
from ._shared import hide_platform_finance





# ──────────────────────────────────────────────
# Vendor KOC 報名審核
# ──────────────────────────────────────────────

def _vendor_application_getlist_impl(request):
    vendor_id = request.GET.get("vendor_id")
    campaign_id = request.GET.get("campaign_id")
    application_status = request.GET.get("status")

    if not vendor_id:
        return Response({
            "success": False,
            "err": "vendor_id is required"
        }, status=status.HTTP_400_BAD_REQUEST)

    # 超過 72 小時沒審的申請先自動通過，列表上看到的才是最新狀態
    auto_approve_overdue_applications(vendor_id=vendor_id)

    campaigns = Campaigns.objects.filter(vendor_id=vendor_id)

    if campaign_id:
        campaigns = campaigns.filter(campaign_id=campaign_id)

    applications = Application.objects.filter(campaign__in=campaigns)

    if application_status:
        applications = applications.filter(status=application_status)

    # 以下資料都一次撈出所有申請的份再用 dict 對照，
    # 不要每筆申請各查好幾次資料庫（申請一多會慢到二十幾秒）
    # 排序固定下來（同一個活動的申請排在一起、依申請先後），跟改寫前資料庫預設回傳的順序一致
    applications = list(
        applications
        .select_related("campaign", "koc", "koc__user")
        .order_by("campaign_id", "application_id")
    )

    mission_by_application = {}
    for mission in (
        KOCMissionNew.objects
        .filter(application_id__in=[a.application_id for a in applications])
        .order_by("kocmission_id")
    ):
        mission_by_application.setdefault(mission.application_id, mission)

    coupon_by_mission = {}
    for coupon in (
        CouponNew.objects
        .filter(kocmission_id__in=[m.kocmission_id for m in mission_by_application.values()])
        .order_by("coupon_id")
    ):
        coupon_by_mission.setdefault(coupon.kocmission_id, coupon)

    # 折扣/分潤設定要看 CampaignProduct，不是 coupon 自己的欄位
    campaign_product_by_campaign = {}
    for campaign_product in (
        CampaignProduct.objects
        .filter(campaign_id__in={a.campaign_id for a in applications})
        .select_related("product")
        .order_by("pk")
    ):
        campaign_product_by_campaign.setdefault(
            campaign_product.campaign_id, campaign_product
        )

    # 平均一次接案帶來幾筆有效訂單：只算這個 KOC 有進入推廣的任務（stage 為 promoting 或 completed），
    # 跟接案紀錄（_vendor_koc_history_impl）同一個算法；不用金額，避免透露別家廠商的銷售額
    from api.koc_performance import koc_mission_results

    koc_ids = {a.koc_id for a in applications if a.koc_id}
    promoted_missions = list(
        KOCMissionNew.objects
        .filter(koc_id__in=koc_ids, stage__in=["promoting", "completed"])
        .select_related("application__campaign")
    )
    promoted_results = koc_mission_results(promoted_missions)
    promoted_stats_by_koc = {}
    for promoted in promoted_missions:
        stats = promoted_stats_by_koc.setdefault(promoted.koc_id, {"missions": 0, "orders": 0})
        stats["missions"] += 1
        stats["orders"] += promoted_results[promoted.kocmission_id]["orders"]

    application_list = []

    for application in applications:
        mission = mission_by_application.get(application.application_id)
        coupon = coupon_by_mission.get(mission.kocmission_id) if mission else None
        campaign_product = campaign_product_by_campaign.get(application.campaign_id)

        koc_name = ""
        if application.koc and application.koc.user:
            koc_name = (
                application.koc.user.display_name
                or application.koc.user.name
                or ""
            )

        koc_violation_count = application.koc.total_violation_count if application.koc else 0

        promoted_stats = promoted_stats_by_koc.get(application.koc_id)
        koc_avg_orders = (
            promoted_stats["orders"] / promoted_stats["missions"] if promoted_stats else None
        )

        application_list.append({
            "application_id": application.application_id,
            "koc_id": application.koc_id,
            "koc_name": koc_name,
            "koc_violation_count": koc_violation_count,
            "koc_avg_orders": koc_avg_orders,
            "campaign_id": str(
                application.campaign.campaign_id
            ),
            "campaign_name": application.campaign.name,
            # 審核方式：vendor 廠商審核、platform 交給平台（廠商不能拒絕）
            "review_mode": application.campaign.review_mode,
            "product_id": (
                campaign_product.product.product_id
                if campaign_product
                else None
            ),
            "product_name": (
                campaign_product.product.product_name
                if campaign_product
                else None
            ),
            "status": application.status,
            "detail_status": application.status,
            # 待審的申請到這個時間還沒處理就會自動通過
            "auto_approve_at": (
                (application.created_at + timedelta(hours=APPLICATION_AUTO_APPROVE_HOURS)).isoformat()
                if application.status == "pending" and application.created_at else None
            ),
            "reject_reason": application.reject_reason or "",
            "created_at": (
                application.created_at.isoformat()
                if application.created_at
                else None
            ),
            "order_id": (
                str(application.order_id)
                if application.order_id
                else None
            ),

            "kocmission_id": (
                mission.kocmission_id
                if mission
                else None
            ),

            "promotion_code": (
                coupon.promotion_code
                if coupon
                else None
            ),

            "coupon_status": (
                coupon.status
                if coupon
                else None
            ),

            "discount_type": (
                campaign_product.discount_type
                if campaign_product
                else None
            ),

            "discount_value": (
                str(campaign_product.discount_value)
                if campaign_product
                else None
            ),

            "koc_commission_rate": (
                campaign_commission_summary(application.campaign)["base_rate"]
                if campaign_product else None
            ),
            "commission_label": campaign_commission_summary(application.campaign)["label"],
        })

    return Response({
        "success": True,
        "err": "",
        "applications": application_list
    }, status=status.HTTP_200_OK)


@api_view(["GET"])
@permission_classes([AllowAny])
@hide_platform_finance
def vendor_application_getlist(request):
    return _vendor_application_getlist_impl(request)

# 審核頁「接案紀錄」最多列出幾筆過往任務
KOC_HISTORY_MISSION_LIMIT = 30


def _mission_outcome(mission):
    """把任務的 stage / end_reason 轉成審核頁看的結果：進行中、已完成、KOC 取消、逾期未完成、平台終止、KOC 退貨終止。"""
    if mission.stage != "completed":
        return "ongoing"
    return {
        "cancelled": "cancelled",
        "expired": "expired",
        "admin_closed": "admin_closed",
        "koc_returned": "koc_returned",
    }.get(mission.end_reason, "completed")


def _vendor_koc_history_impl(request):
    """
    廠商審核接案申請時查看 KOC 的過往接案紀錄：違規次數、成效（平均一次接案帶來幾筆有效訂單）、每次任務的結果。
    URL: /vendor/koc/history?vendor_id=&koc_id=

    只有收過這位 KOC 申請的廠商可以查看。別家廠商的活動不顯示活動名稱（只顯示「其他廠商的活動」），
    成效只給有效訂單數與售出件數，不給金額：活動日期加上金額就能推出競爭對手的銷售額。
    自家活動另外顯示貨款（成本價 × 件數），不顯示消費者付的售價。
    不提供 KOC 的社群帳號（IG / FB / Threads）：平台希望廠商依帶貨成效決定，而不是依名氣篩選。
    """
    vendor_id = request.GET.get("vendor_id")
    koc_id = request.GET.get("koc_id")

    if not vendor_id or not koc_id:
        return Response({
            "success": False,
            "err": "缺少廠商或 KOC 資訊，請重新整理後再試"
        }, status=status.HTTP_400_BAD_REQUEST)

    if not Application.objects.filter(campaign__vendor_id=vendor_id, koc_id=koc_id).exists():
        return Response({
            "success": False,
            "err": "只能查看申請過您活動的 KOC"
        }, status=status.HTTP_403_FORBIDDEN)

    koc = KOC.objects.select_related("user").filter(koc_id=koc_id).first()
    if not koc:
        return Response({
            "success": False,
            "err": "找不到這位 KOC"
        }, status=status.HTTP_404_NOT_FOUND)

    missions = list(
        KOCMissionNew.objects
        .filter(koc_id=koc_id)
        .select_related("application__campaign")
        .order_by("-kocmission_id")
    )

    from api.koc_performance import koc_mission_results

    # 每個任務的成效：有效訂單數、售出件數；貨款（成本價）只給自家活動看
    results = koc_mission_results(missions)

    outcome_counts = {"ongoing": 0, "completed": 0, "cancelled": 0, "expired": 0, "admin_closed": 0, "koc_returned": 0}
    total_orders = 0
    total_units = 0
    # 平均一次接案帶來幾筆訂單：只算真的有進入推廣的任務（promoting 或 completed），
    # 跟審核列表上「平均接案訂單」同一個算法
    promoted_count = 0
    promoted_orders = 0
    mission_rows = []

    for mission in missions:
        campaign = mission.application.campaign
        outcome = _mission_outcome(mission)
        outcome_counts[outcome] += 1

        result = results[mission.kocmission_id]
        total_orders += result["orders"]
        total_units += result["units"]
        if mission.stage in ("promoting", "completed"):
            promoted_count += 1
            promoted_orders += result["orders"]

        if len(mission_rows) < KOC_HISTORY_MISSION_LIMIT:
            is_own = str(campaign.vendor_id) == str(vendor_id)
            mission_rows.append({
                "kocmission_id": mission.kocmission_id,
                "is_own_campaign": is_own,
                "campaign_name": campaign.name if is_own else "其他廠商的活動",
                "start_date": campaign.start_date.date().isoformat() if campaign.start_date else None,
                "end_date": campaign.end_date.date().isoformat() if campaign.end_date else None,
                "stage": mission.stage,
                "outcome": outcome,
                "missed_publishing_deadline": mission.missed_publishing_deadline,
                "orders": result["orders"],
                "units": result["units"],
                # 別家活動的金額不給：日期加金額就能推出競爭對手賣了多少
                "cost_amount": float(result["cost_amount"]) if is_own else None,
                "cost_complete": result["cost_complete"] if is_own else None,
            })

    user = koc.user
    return Response({
        "success": True,
        "err": "",
        "koc": {
            "koc_id": koc.koc_id,
            "name": (user.display_name or user.name) if user else "",
            # 故意不回傳 IG / FB / Threads 帳號：審核要看的是帶貨成效，
            # 不希望廠商用社群名氣篩人，讓沒有名氣的 KOC 也有機會
            "is_suspended": koc.is_suspended,
        },
        "summary": {
            "total_missions": len(missions),
            "ongoing_count": outcome_counts["ongoing"],
            "completed_count": outcome_counts["completed"],
            "cancelled_count": outcome_counts["cancelled"],
            "expired_count": outcome_counts["expired"],
            "admin_closed_count": outcome_counts["admin_closed"],
            "koc_returned_count": outcome_counts["koc_returned"],
            "violation_count": koc.total_violation_count,
            "missed_publishing_count": sum(1 for m in missions if m.missed_publishing_deadline),
            "total_orders": total_orders,
            "total_units": total_units,
            "avg_orders": (promoted_orders / promoted_count) if promoted_count else None,
        },
        "missions": mission_rows,
        "missions_truncated": len(missions) > KOC_HISTORY_MISSION_LIMIT,
    }, status=status.HTTP_200_OK)


@api_view(["GET"])
@permission_classes([AllowAny])
def vendor_koc_history(request):
    return _vendor_koc_history_impl(request)


# 產生優惠碼：SB-<活動縮寫>-<KOC 推廣代號>-<隨機碼>，格式見 api/promo_codes.py
def generate_promotion_code(koc, campaign):
    prefix = (campaign.code_prefix or '') if campaign else ''
    handle = (koc.promo_handle or '') if koc else ''
    while True:
        code = build_promotion_code(prefix, handle)
        # 不分大小寫比對：消費者輸入的碼也是不分大小寫找
        if not CouponNew.objects.filter(promotion_code__iexact=code).exists():
            return code


def _approve_application_records(application):
    """
    通過接案申請要建立的資料（要在 transaction 裡呼叫）：申請改為 approved、建立 KOC 任務、建立已啟用的優惠碼。
    廠商審核、平台審核、平台審核活動的自動通過共用。回傳 (mission, coupon, mission_created, coupon_created)。
    """
    coupon_created = False
    application.status = "approved"
    application.save(update_fields=["status"])

    # 建立或取得 KOC 任務
    mission, mission_created = (
        KOCMissionNew.objects.get_or_create(
            application=application,
            defaults={
                # koc 是 ForeignKey，
                # 使用 koc_id 指定實際主鍵值
                "koc_id": application.koc_id,
                # 任務建立時直接進入待發佈：KOC 不再提交文案給廠商審核，
                # 自行發文後上傳作品連結即可（對齊 STAGE_CODE_MAP 的 "publishing"）
                "stage": "publishing",
                # 進入 publishing 起算 SUBMISSION_REMINDER_DAYS 天的交件提醒期限
                "submission_deadline_at": timezone.now() + timedelta(days=SUBMISSION_REMINDER_DAYS),
            }
        )
    )

    # 舊資料如果已經有任務，但沒有綁定 KOC，
    # 就補上 KOC 關聯
    mission_fields_to_update = []

    if not mission.koc_id:
        mission.koc_id = application.koc_id
        mission_fields_to_update.append("koc")

    if not mission.stage:
        mission.stage = "publishing"
        mission.submission_deadline_at = timezone.now() + timedelta(days=SUBMISSION_REMINDER_DAYS)
        mission.submission_reminder_sent = False
        mission_fields_to_update.append("stage")
        mission_fields_to_update.append("submission_deadline_at")
        mission_fields_to_update.append("submission_reminder_sent")

    if mission_fields_to_update:
        mission.save(
            update_fields=mission_fields_to_update
        )

    # 建立或取得優惠碼
    coupon = CouponNew.objects.filter(
        kocmission=mission
    ).first()

    if not coupon:
        # 取得這個任務所綁定商品的折扣與分潤設定
        campaign_product = (
            CampaignProduct.objects
            .filter(campaign=application.campaign)
            .first()
        )

        if not campaign_product:
            raise ValueError(
                "Campaign product configuration not found"
            )

        promotion_code = generate_promotion_code(
            application.koc, application.campaign
        )

        coupon = CouponNew.objects.create(
            kocmission=mission,
            promotion_code=promotion_code,
            status="active",
            usage_count=0,
        )

        coupon_created = True

    return mission, coupon, mission_created, coupon_created


def _notify_application_result(application, review_result):
    if application.koc:
        create_notification(
            user=application.koc.user,
            category="koc",
            title="接案申請已確認合作" if review_result == "approved" else "接案申請已被婉拒",
            body=(
                f"您申請的案件「{application.campaign.name}」廠商已確認合作，可以開始接案囉！"
                if review_result == "approved"
                else f"您申請的案件「{application.campaign.name}」很可惜這次廠商婉拒了。"
            ),
            reference_type="koc_home",
        )


def auto_approve_application(application):
    """
    平台審核（review_mode=platform）的活動：KOC 一申請就自動通過。
    名額已滿、申請沒有 KOC 或建立資料失敗時維持 pending，留給平台在「KOC 接案審核」處理。回傳是否通過。
    """
    campaign = application.campaign
    if not application.koc_id or application.status != "pending":
        return False
    try:
        with transaction.atomic():
            if campaign.recruit_limit is not None:
                approved_count = Application.objects.filter(campaign=campaign, status="approved").count()
                if approved_count >= campaign.recruit_limit:
                    return False
            _approve_application_records(application)
    except Exception:
        application.status = "pending"
        return False
    _notify_application_result(application, "approved")
    return True


# 廠商自己審核的活動：KOC 申請超過這麼久廠商都沒處理（沒通過也沒拒絕），就自動通過
APPLICATION_AUTO_APPROVE_HOURS = 72


def auto_approve_overdue_applications(vendor_id=None, koc_id=None):
    """
    平台不設排程：廠商打開審核管理、KOC 看自己的申請時順便處理（lazy job），
    把申請超過 APPLICATION_AUTO_APPROVE_HOURS 小時還在待審的申請自動通過，並通知廠商。
    名額已滿等通不過的維持待審。回傳這次通過幾筆。
    """
    from django.db.models import Q

    cutoff = timezone.now() - timedelta(hours=APPLICATION_AUTO_APPROVE_HOURS)
    overdue = (
        Application.objects
        .filter(status="pending")
        .filter(Q(created_at__lte=cutoff) | Q(created_at__isnull=True))
        .select_related("campaign__vendor", "koc__user")
        .order_by("created_at", "application_id")
    )
    if vendor_id:
        overdue = overdue.filter(campaign__vendor_id=vendor_id)
    if koc_id:
        overdue = overdue.filter(koc_id=koc_id)

    approved = 0
    for application in overdue:
        if not auto_approve_application(application):
            continue
        approved += 1
        koc_user = application.koc.user if application.koc else None
        create_notification(
            vendor=application.campaign.vendor,
            category="koc",
            title="KOC 接案申請已自動通過",
            body=(
                f"{(koc_user.display_name or koc_user.name) if koc_user else 'KOC'} 申請的案件「{application.campaign.name}」"
                f"超過 {APPLICATION_AUTO_APPROVE_HOURS} 小時未確認，系統已自動通過。"
            ),
            reference_type="vendor_review",
            reference_id=str(application.application_id),
        )
    return approved


def _vendor_application_review_impl(request):
    """
    廠商審核 KOC 接案申請
    URL: /vendor/application/review

    活動交給平台審核（review_mode=platform）時，廠商不能拒絕。
    廠商自己審核的活動，申請超過 APPLICATION_AUTO_APPROVE_HOURS 小時沒處理會自動通過（auto_approve_overdue_applications）。

    通過時：
    1. Application 狀態改為 approved
    2. 建立 KOCMissionNew
    3. 建立優惠碼，直接啟用（KOC 不用等上傳作品連結就能先讓粉絲使用）
    4. 自動建立聊天室

    拒絕時：
    1. Application 狀態改為 rejected
    """

    serializer = VendorApplicationReviewSerializer(
        data=request.data
    )

    if not serializer.is_valid():
        return Response({
            "success": False,
            "err": serializer_error_message(serializer.errors)
        }, status=status.HTTP_400_BAD_REQUEST)

    vendor_id = serializer.validated_data["vendor_id"]
    application_id = serializer.validated_data["application_id"]
    review_result = serializer.validated_data["status"]
    reject_reason = serializer.validated_data.get("reject_reason", "")

    if review_result not in ["approved", "rejected"]:
        return Response({
            "success": False,
            "err": "Invalid review result"
        }, status=status.HTTP_400_BAD_REQUEST)

    try:
        application = (
            Application.objects
            .select_related(
                "campaign",
                "koc"
            )
            .get(
                application_id=application_id
            )
        )
    except Application.DoesNotExist:
        return Response({
            "success": False,
            "err": "Application not found"
        }, status=status.HTTP_404_NOT_FOUND)

    # 確認這筆申請屬於目前登入的廠商
    if str(application.campaign.vendor_id) != str(vendor_id):
        return Response({
            "success": False,
            "err": (
                "This application does not belong "
                "to this vendor"
            )
        }, status=status.HTTP_403_FORBIDDEN)

    if review_result == "rejected" and application.campaign.review_mode == "platform":
        return Response({
            "success": False,
            "err": "這個活動的接案申請由平台處理，廠商無法婉拒；如有疑問請聯絡平台客服"
        }, status=status.HTTP_403_FORBIDDEN)

    # 目前新版 Model 中 application.koc 可以為空值
    if review_result == "approved" and not application.koc_id:
        return Response({
            "success": False,
            "err": "This application does not have a KOC"
        }, status=status.HTTP_400_BAD_REQUEST)

    # 招募人數已達上限就不能再通過新申請
    if review_result == "approved" and application.campaign.recruit_limit is not None:
        approved_count = Application.objects.filter(
            campaign=application.campaign,
            status="approved"
        ).exclude(application_id=application.application_id).count()
        if approved_count >= application.campaign.recruit_limit:
            return Response({
                "success": False,
                "err": "此活動招募人數已達上限，無法再通過新的申請"
            }, status=status.HTTP_400_BAD_REQUEST)

    created_mission = None
    created_coupon = None

    mission_created = False
    coupon_created = False

    try:
        with transaction.atomic():
            if review_result == "approved":
                created_mission, created_coupon, mission_created, coupon_created = (
                    _approve_application_records(application)
                )
            else:
                application.status = "rejected"
                application.reject_reason = reject_reason or ""
                application.save(update_fields=["status", "reject_reason"])

    except Exception:
        return Response({
            "success": False,
            "err": internal_error_message("申請確認失敗")
        }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    _notify_application_result(application, review_result)

    return Response({
        "success": True,
        "err": "",

        "application_id": application.application_id,
        "status": application.status,

        "kocmission_id": (
            created_mission.kocmission_id
            if created_mission
            else None
        ),
        "mission_created": mission_created,

        "coupon_id": (
            created_coupon.coupon_id
            if created_coupon
            else None
        ),
        "promotion_code": (
            created_coupon.promotion_code
            if created_coupon
            else None
        ),
        "coupon_status": (
            created_coupon.status
            if created_coupon
            else None
        ),
        "coupon_created": coupon_created,

    }, status=status.HTTP_200_OK)


@api_view(["POST"])
@permission_classes([AllowAny])
def vendor_application_review(request):
    return _vendor_application_review_impl(request)
