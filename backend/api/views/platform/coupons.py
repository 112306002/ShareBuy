"""優惠碼：使用狀況、廠商停用優惠碼申請的審核"""

from django.utils import timezone
from django.db import transaction
from django.db.models import Sum

from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework import status

from api.models import (
    Order,
    CouponNew,
    AdminAuditLogs,
    Earnings,
    CouponDisableRequest,
)

from api.notifications import create_notification
from ._roles import ALL_ADMIN_ROLES, REVIEW_ADMIN_ROLES, admin_role_required, require_admin_role



# ==============================================================================
# Platform Admin - 查看優惠碼使用狀況
# GET /platform/coupons
# ==============================================================================

@api_view(['GET'])
@permission_classes([AllowAny])
@admin_role_required(ALL_ADMIN_ROLES)
def admin_coupon_usage(request):
    promotion_code = request.query_params.get('Promotion_code')
    campaign_id = request.query_params.get('Campaign_id')
    coupon_status = request.query_params.get('Status')


    coupons = CouponNew.objects.select_related(
        'kocmission__application__campaign',
        'kocmission__koc',
    ).all().order_by('-coupon_id')


    # 依優惠碼模糊搜尋
    if promotion_code:
        coupons = coupons.filter(
            promotion_code__icontains=promotion_code
        )

    # 依狀態搜尋：inactive、active、expired
    if coupon_status:
        coupons = coupons.filter(status=coupon_status)

    # 依活動編號搜尋
    if campaign_id:
        coupons = coupons.filter(
            kocmission__application__campaign__campaign_id=campaign_id
        )


    coupons = list(coupons)

    # 🔥 批次查出所有優惠碼對應的訂單，依 promotion_code 分組，避免迴圈內逐一查詢
    promotion_codes = [coupon.promotion_code for coupon in coupons]
    orders_by_code = {}
    for order in Order.objects.filter(promotion_code__in=promotion_codes).order_by('-created_at'):
        orders_by_code.setdefault(order.promotion_code, []).append(order)

    # 🔥 批次查出每個任務(kocmission)累積的分潤總額，避免迴圈內逐一查詢。
    # 不用 coupon.total_commission 這個快取欄位，直接從 Earnings 帳本算才準。
    kocmission_ids = [coupon.kocmission_id for coupon in coupons]
    commission_by_kocmission_id = {
        row['kocmission']: row['total']
        for row in Earnings.objects.filter(kocmission_id__in=kocmission_ids)
        .exclude(status='cancelled')
        .values('kocmission')
        .annotate(total=Sum('amount'))
    }

    data = []

    for coupon in coupons:
        matching_orders = orders_by_code.get(coupon.promotion_code, [])
        latest_order = matching_orders[0] if matching_orders else None
        actual_order_count = len(matching_orders)

        campaign = coupon.kocmission.application.campaign
        koc = coupon.kocmission.koc

        data.append({
            "Coupon_id": coupon.coupon_id,
            "Promotion_code": coupon.promotion_code,
            "Status": coupon.status,
            "Usage_count": coupon.usage_count,
            "Actual_order_count": actual_order_count,
            "Total_commission": commission_by_kocmission_id.get(coupon.kocmission_id, 0),

            "KOCMission_id": coupon.kocmission_id,
            "KOC_id": koc.koc_id if koc else None,

            "Campaign_id": str(campaign.campaign_id),
            "Campaign_name": campaign.name,

            "Latest_order": {
                "Order_id": (
                    str(latest_order.order_id)
                    if latest_order
                    else None
                ),
                "User_id": (
                    latest_order.user_id
                    if latest_order
                    else None
                ),
                "Total_amount": (
                    float(latest_order.total_amount)
                    if latest_order
                    else None
                ),
                "Payment_status": (
                    latest_order.payment_status
                    if latest_order
                    else None
                ),
                "Created_at": (
                    latest_order.created_at
                    if latest_order
                    else None
                ),
            }

        })

    return Response({
        "success": True,
        "err": "",
        "total": len(data),
        "coupons": data,

    }, status=status.HTTP_200_OK)


# ==============================================================================
# 廠商停用 KOC 優惠碼申請（平台審核）
# 廠商不能直接停用優惠碼（等於單方面終止跟 KOC 的合作），要填理由送審：
# - 廠商：vendor.py 的 vendor_coupon_disable_request 送出申請
# - 平台：admin_coupon_disable_list 看申請、admin_coupon_disable_review 核准（優惠碼改 disabled）或退回
# 下面兩個 helper vendor.py 也會用（優惠碼列表附上最新一筆申請狀態）。
# ==============================================================================

COUPON_DISABLE_REASON_MIN = 10
COUPON_DISABLE_REASON_MAX = 500
COUPON_DISABLE_NOTE_MAX = 500

COUPON_DISABLE_STATUS_LABELS = dict(CouponDisableRequest.STATUS_CHOICES)


def _coupon_disable_koc_name(mission):
    koc = mission.koc if mission else None
    if not koc or not koc.user:
        return ''
    return koc.user.display_name or koc.user.name or ''


def serialize_coupon_disable_request(req):
    """廠商端與平台端共用的格式；廠商端用不到的欄位多給也無妨（都是自己的資料）。"""
    if not req:
        return None
    return {
        'request_id': req.request_id,
        'status': req.status,
        'status_label': COUPON_DISABLE_STATUS_LABELS.get(req.status, req.status),
        'reason': req.reason,
        'review_note': req.review_note or '',
        'created_at': req.created_at,
        'reviewed_at': req.reviewed_at,
    }


def latest_coupon_disable_requests(coupon_ids):
    """{coupon_id: 最新一筆停用申請}，給廠商優惠碼列表用（一次查完，不在迴圈裡查）。"""
    latest = {}
    for req in (
        CouponDisableRequest.objects
        .filter(coupon_id__in=list(coupon_ids))
        .order_by('coupon_id', '-created_at', '-request_id')
    ):
        latest.setdefault(req.coupon_id, req)
    return latest


@api_view(['GET'])
@permission_classes([AllowAny])
def admin_coupon_disable_list(request):
    _, err = require_admin_role(request, REVIEW_ADMIN_ROLES, source='query')
    if err:
        return err

    status_filter = (request.query_params.get('status') or 'pending').strip()

    qs = (
        CouponDisableRequest.objects
        .select_related(
            'vendor',
            'reviewed_by',
            'coupon__kocmission__koc__user',
            'coupon__kocmission__application__campaign',
        )
        .order_by('created_at' if status_filter == 'pending' else '-created_at')
    )
    if status_filter != 'all':
        if status_filter not in COUPON_DISABLE_STATUS_LABELS:
            return Response({
                'success': False,
                'err': 'status 必須是 pending、approved、rejected 或 all',
            }, status=status.HTTP_400_BAD_REQUEST)
        qs = qs.filter(status=status_filter)

    rows = []
    for req in qs[:200]:
        coupon = req.coupon
        mission = coupon.kocmission
        campaign = mission.application.campaign if mission and mission.application else None
        row = serialize_coupon_disable_request(req)
        row.update({
            'coupon_id': coupon.coupon_id,
            'promotion_code': coupon.promotion_code,
            'coupon_status': coupon.status,
            'usage_count': coupon.usage_count,
            'vendor_id': req.vendor_id,
            'vendor_name': req.vendor.company_name if req.vendor else '',
            'koc_id': mission.koc_id if mission else '',
            'koc_name': _coupon_disable_koc_name(mission),
            'kocmission_id': mission.kocmission_id if mission else None,
            'mission_stage': mission.stage if mission else '',
            'campaign_id': str(campaign.campaign_id) if campaign else '',
            'campaign_name': campaign.name if campaign else '',
            'campaign_end_date': campaign.end_date if campaign else None,
            'reviewed_by': req.reviewed_by.name if req.reviewed_by else '',
        })
        rows.append(row)

    return Response({
        'success': True,
        'err': '',
        'pending_count': CouponDisableRequest.objects.filter(status='pending').count(),
        'requests': rows,
    }, status=status.HTTP_200_OK)


@api_view(['POST'])
@permission_classes([AllowAny])
def admin_coupon_disable_review(request):
    admin_obj, err = require_admin_role(request, REVIEW_ADMIN_ROLES, source='data')
    if err:
        return err

    request_id = request.data.get('request_id')
    action = (request.data.get('action') or '').strip()
    review_note = (request.data.get('review_note') or '').strip()

    if not request_id:
        return Response({'success': False, 'err': 'request_id is required'}, status=status.HTTP_400_BAD_REQUEST)
    if action not in ('approve', 'reject'):
        return Response({'success': False, 'err': 'action 必須是 approve 或 reject'}, status=status.HTTP_400_BAD_REQUEST)
    if action == 'reject' and not review_note:
        return Response({'success': False, 'err': '退回申請時請填寫退回理由，會通知廠商'}, status=status.HTTP_400_BAD_REQUEST)
    if len(review_note) > COUPON_DISABLE_NOTE_MAX:
        return Response({
            'success': False,
            'err': f'備註最多 {COUPON_DISABLE_NOTE_MAX} 個字',
        }, status=status.HTTP_400_BAD_REQUEST)

    with transaction.atomic():
        req = (
            CouponDisableRequest.objects
            .select_for_update()
            .select_related(
                'vendor',
                'coupon__kocmission__koc__user',
                'coupon__kocmission__application__campaign',
            )
            .filter(request_id=request_id)
            .first()
        )
        if not req:
            return Response({'success': False, 'err': '找不到這筆停用申請'}, status=status.HTTP_404_NOT_FOUND)
        if req.status != 'pending':
            return Response({
                'success': False,
                'err': f'這筆申請{COUPON_DISABLE_STATUS_LABELS.get(req.status, req.status)}，不能重複處理',
            }, status=status.HTTP_400_BAD_REQUEST)

        coupon = CouponNew.objects.select_for_update().get(coupon_id=req.coupon_id)
        mission = coupon.kocmission
        campaign = mission.application.campaign

        coupon_changed = False
        if action == 'approve' and coupon.status == 'active':
            coupon.status = 'disabled'
            coupon.deactivated_at = timezone.now()
            coupon.save(update_fields=['status', 'deactivated_at'])
            coupon_changed = True

        req.status = 'approved' if action == 'approve' else 'rejected'
        req.review_note = review_note
        req.reviewed_by = admin_obj
        req.reviewed_at = timezone.now()
        req.save(update_fields=['status', 'review_note', 'reviewed_by', 'reviewed_at'])

        AdminAuditLogs.objects.create(
            admin_id=admin_obj,
            action_type='approve_coupon_disable' if action == 'approve' else 'reject_coupon_disable',
            tasks_id=str(mission.kocmission_id),
            koc=mission.koc,
            vendor=req.vendor,
            action_reason=(
                f'優惠碼 {coupon.promotion_code}｜廠商理由：{req.reason}'
                + (f'｜備註：{review_note}' if review_note else '')
            ),
        )

    # 通知放在交易外：寫通知失敗不影響審核結果
    if action == 'approve':
        create_notification(
            vendor=req.vendor,
            category='koc',
            title='優惠碼停用申請已核准',
            body=(
                f'活動「{campaign.name}」的優惠碼 {coupon.promotion_code} 已停用。'
                + (f'平台備註：{review_note}' if review_note else '')
            ),
            reference_type='vendor_koc',
            reference_id=str(coupon.coupon_id),
        )
        if coupon_changed and mission.koc and mission.koc.user:
            create_notification(
                user=mission.koc.user,
                category='koc',
                title='優惠碼已停用',
                body=f'案件「{campaign.name}」的優惠碼 {coupon.promotion_code} 已由平台停用，之後的訂單無法再使用這組優惠碼。',
                reference_type='koc_home',
                reference_id=str(mission.kocmission_id),
            )
    else:
        create_notification(
            vendor=req.vendor,
            category='koc',
            title='優惠碼停用申請未通過',
            body=f'活動「{campaign.name}」的優惠碼 {coupon.promotion_code} 維持啟用。平台說明：{review_note}',
            reference_type='vendor_koc',
            reference_id=str(coupon.coupon_id),
        )

    return Response({
        'success': True,
        'err': '',
        'request_id': req.request_id,
        'status': req.status,
        'coupon_id': coupon.coupon_id,
        'coupon_status': coupon.status,
    }, status=status.HTTP_200_OK)
