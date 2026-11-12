"""KOC 優惠碼：使用明細、啟用狀態、停用申請"""
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework import status
from django.db import transaction

from django.db.models import Sum


from api.views.constants import (
    sync_expired_promoting_missions,
)
from api.koc_commission import (
    campaign_commission_summary,
)
from api.models import (
    Vendor, CampaignProduct, Submissions, CouponNew, Earnings, CouponDisableRequest,
)
from ..platform import (
    latest_coupon_disable_requests,
    serialize_coupon_disable_request,
    COUPON_DISABLE_REASON_MIN,
    COUPON_DISABLE_REASON_MAX,
)
from ._shared import hide_platform_finance






@api_view(["GET"])
@permission_classes([AllowAny])
@hide_platform_finance
def vendor_coupon_get_usage_list(request):
    sync_expired_promoting_missions()

    vendor_id = request.GET.get("vendor_id")
    campaign_id = request.GET.get("campaign_id")
    status_filter = request.GET.get("status")

    if not vendor_id:
        return Response({
            "success": False,
            "err": "vendor_id is required"
        }, status=status.HTTP_400_BAD_REQUEST)

    coupons = CouponNew.objects.filter(
        kocmission__application__campaign__vendor_id=vendor_id
    ).select_related(
        "kocmission",
        "kocmission__application",
        "kocmission__application__campaign"
    )

    if campaign_id:
        coupons = coupons.filter(
            kocmission__application__campaign__campaign_id=campaign_id
        )

    # 後台的「已到期」分頁：活動結束自動到期（expired）和廠商手動停用（disabled）都算
    if status_filter == "expired":
        coupons = coupons.filter(status__in=["expired", "disabled"])
    elif status_filter:
        coupons = coupons.filter(status=status_filter)

    coupons = list(coupons)

    # 每張優惠碼最新一筆停用申請（審核中／已核准／已退回），前端顯示審核狀態用
    disable_requests = latest_coupon_disable_requests(coupon.coupon_id for coupon in coupons)

    # 折扣/分潤設定要看 CampaignProduct，不是 coupon 自己的欄位；
    # total_commission 也不用 coupon 上的快取欄位，直接從 Earnings 帳本算。
    campaign_ids = {
        coupon.kocmission.application.campaign_id for coupon in coupons
    }
    campaign_product_by_campaign_id = {}
    for cp in CampaignProduct.objects.filter(campaign_id__in=campaign_ids):
        campaign_product_by_campaign_id.setdefault(cp.campaign_id, cp)

    kocmission_ids = [coupon.kocmission_id for coupon in coupons]
    commission_by_kocmission_id = {
        row['kocmission']: row['total']
        for row in Earnings.objects.filter(kocmission_id__in=kocmission_ids)
        .values('kocmission')
        .annotate(total=Sum('amount'))
    }

    coupon_list = []

    for coupon in coupons:
        mission = coupon.kocmission
        application = mission.application
        campaign = application.campaign
        campaign_product = campaign_product_by_campaign_id.get(campaign.campaign_id)
        link_submission = (
            Submissions.objects
            .filter(
                kocmission=mission,
                submission_type="link"
            )
            .order_by("-submitted_time")
            .first()
        )

        coupon_list.append({
            "coupon_id": coupon.coupon_id,
            "promotion_code": coupon.promotion_code,
            "discount_type": (
                campaign_product.discount_type if campaign_product else None
            ),
            "discount_value": (
                str(campaign_product.discount_value) if campaign_product else None
            ),
            "koc_commission_rate": (
                campaign_commission_summary(campaign)["base_rate"] if campaign_product else None
            ),
            "commission_label": campaign_commission_summary(campaign)["label"],
            "status": coupon.status,
            "usage_count": coupon.usage_count,
            "total_commission": commission_by_kocmission_id.get(mission.kocmission_id, 0),
            "disable_request": serialize_coupon_disable_request(disable_requests.get(coupon.coupon_id)),

            "kocmission_id": mission.kocmission_id,
            "koc_id": mission.koc_id,
            "stage": mission.stage,

            "application_id": application.application_id,
            "campaign_id": str(campaign.campaign_id),
            "campaign_name": campaign.name,
            "campaign_end_date": campaign.end_date,
            "vendor_id": campaign.vendor_id,

            "content_url": (
                link_submission.content_url
                if link_submission
                else None
            ),

            "link_submission_status": (
                link_submission.status
                if link_submission
                else None
            ),

            "link_submitted_time": (
                link_submission.submitted_time
                if link_submission
                else None
            )
        })

    return Response({
        "success": True,
        "err": "",
        "coupons": coupon_list
    }, status=status.HTTP_200_OK)


# ──────────────────────────────────────────────
# 聊天室 api
# ──────────────────────────────────────────────

@api_view(["POST"])
@permission_classes([AllowAny])
def vendor_coupon_update_status(request):
    """
    已停用：廠商不能再直接停用／啟用 KOC 優惠碼（等於單方面終止合作）。
    要停用請走 vendor/coupon/disableRequest 填理由送平台審核（見下方 vendor_coupon_disable_request）；
    啟用不需要廠商操作，核准接案時就會自動啟用。route 保留，舊前端呼叫會拿到明確的錯誤訊息。
    """
    return Response({
        "success": False,
        "err": "廠商不能直接變更優惠碼狀態，停用請填寫理由送平台確認",
    }, status=status.HTTP_403_FORBIDDEN)


# 廠商停用 KOC 優惠碼：填理由送平台審核（審核在 platform.py 的 admin_coupon_disable_review）
@api_view(['POST'])
@permission_classes([AllowAny])
def vendor_coupon_disable_request(request):
    vendor_id = request.data.get('vendor_id')
    coupon_id = request.data.get('coupon_id')
    reason = (request.data.get('reason') or '').strip()

    if not vendor_id:
        return Response({'success': False, 'err': 'vendor_id is required'}, status=status.HTTP_400_BAD_REQUEST)
    if not coupon_id:
        return Response({'success': False, 'err': 'coupon_id is required'}, status=status.HTTP_400_BAD_REQUEST)
    if len(reason) < COUPON_DISABLE_REASON_MIN:
        return Response({
            'success': False,
            'err': f'請填寫停用理由（至少 {COUPON_DISABLE_REASON_MIN} 個字），平台會依理由確認',
        }, status=status.HTTP_400_BAD_REQUEST)
    if len(reason) > COUPON_DISABLE_REASON_MAX:
        return Response({
            'success': False,
            'err': f'停用理由最多 {COUPON_DISABLE_REASON_MAX} 個字',
        }, status=status.HTTP_400_BAD_REQUEST)

    vendor = Vendor.objects.filter(vendor_id=vendor_id).first()
    if not vendor:
        return Response({'success': False, 'err': 'Vendor not found'}, status=status.HTTP_404_NOT_FOUND)

    with transaction.atomic():
        coupon = (
            CouponNew.objects
            .select_for_update()
            .select_related('kocmission__application__campaign', 'kocmission__koc__user')
            .filter(coupon_id=coupon_id)
            .first()
        )
        if not coupon:
            return Response({'success': False, 'err': 'Coupon not found'}, status=status.HTTP_404_NOT_FOUND)

        campaign = coupon.kocmission.application.campaign
        if str(campaign.vendor_id) != str(vendor.vendor_id):
            return Response({
                'success': False,
                'err': 'This coupon does not belong to this vendor',
            }, status=status.HTTP_403_FORBIDDEN)

        if coupon.status != 'active':
            return Response({
                'success': False,
                'err': '只有啟用中的優惠碼可以申請停用',
            }, status=status.HTTP_400_BAD_REQUEST)

        if CouponDisableRequest.objects.filter(coupon=coupon, status='pending').exists():
            return Response({
                'success': False,
                'err': '這張優惠碼已經有停用申請在確認中',
            }, status=status.HTTP_400_BAD_REQUEST)

        req = CouponDisableRequest.objects.create(
            coupon=coupon,
            vendor=vendor,
            reason=reason,
        )

    return Response({
        'success': True,
        'err': '',
        'coupon_id': coupon.coupon_id,
        'disable_request': serialize_coupon_disable_request(req),
    }, status=status.HTTP_201_CREATED)
