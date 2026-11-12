"""平台總覽與成效：審核工作台、平台總覽、網站流量、KOC 合作成效、每月成效、分潤追蹤"""
from datetime import date, timedelta

from django.utils import timezone
from django.db.models import Sum

from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework import status
from rest_framework import status as http_status

from api.models import (
    User,
    Vendor,
    Campaigns,
    Order,
    ServiceTickets,
    KOCMissionNew,
    CouponNew,
    KOC,
    Earnings,
    CouponDisableRequest,
)

from api.koc_performance import koc_campaign_performance
from ._roles import ALL_ADMIN_ROLES, FINANCE_ADMIN_ROLES, REVIEW_ADMIN_ROLES, admin_role_required, require_admin_role



# ==============================================================================
# KOC 合作成效（平台角度）：KOC 分潤是平台出的錢，所以 ROAS 與毛利放在平台端
# GET /platform/koc/performance?Admin_id=1&vendor_id=V00001（vendor_id 可省略）
# 計算方式見 api/koc_performance.py
# ==============================================================================

@api_view(['GET'])
@permission_classes([AllowAny])
def admin_koc_performance(request):
    _admin_obj, err = require_admin_role(request, FINANCE_ADMIN_ROLES, source='query')
    if err:
        return err

    total, breakdown = koc_campaign_performance(request.query_params.get('vendor_id') or None)
    return Response({
        'success': True,
        'err': '',
        'total': total,
        'campaigns': breakdown,
    }, status=status.HTTP_200_OK)


# 列出「有可提領分潤」的活動，並標出是否已經過了 end_date + promo_days，
# 可以讓前端知道要顯示可結算還是要等待。
#
# 注意：calculate_order_commission 現在建立 Earnings 時就直接是 withdrawable，
# 正常流程不會再產生 pending 分潤，這支 API（以及下面的 admin_settle_campaign_earnings）
# 只當作補算舊資料或例外情況的手動工具保留，不是主要結算路徑。
# ==============================================================================
# Platform Admin - 平台總覽
# GET /platform_admin/overview
# ==============================================================================

# ==============================================================================
# 審核工作台（審核員首頁）：各類待處理事項的數量，以及每類等最久的前幾筆
# GET /platform/review/dashboard?Admin_id=1
# ==============================================================================

REVIEW_DASHBOARD_PREVIEW = 5


@api_view(['GET'])
@permission_classes([AllowAny])
@admin_role_required(REVIEW_ADMIN_ROLES)
def admin_review_dashboard(request):
    now = timezone.now()

    pending_vendors = Vendor.objects.filter(status='pending').order_by('created_at')
    pending_kocs = (
        KOC.objects.filter(approval_status='pending')
        .select_related('user')
        .order_by('user__created_at')
    )
    # 跟「逾期未交件」提醒同一套規則：停在待交文案／待交作品連結，而且已經超過交件期限
    overdue_missions = (
        KOCMissionNew.objects.filter(
            stage__in=['writing', 'publishing'],
            submission_deadline_at__lt=now,
        )
        .select_related('koc__user', 'application__campaign')
        .order_by('submission_deadline_at')
    )
    # 廠商申請停用 KOC 優惠碼，等平台審核（見 admin_coupon_disable_list）
    pending_coupon_disables = (
        CouponDisableRequest.objects.filter(status='pending')
        .select_related('vendor', 'coupon__kocmission__koc__user')
        .order_by('created_at')
    )
    preview = REVIEW_DASHBOARD_PREVIEW
    return Response({
        'success': True,
        'err': '',
        'counts': {
            'pending_vendors': pending_vendors.count(),
            'pending_kocs': pending_kocs.count(),
            'overdue_missions': overdue_missions.count(),
            'pending_coupon_disables': pending_coupon_disables.count(),
        },
        'pending_vendors': [
            {
                'vendor_id': vendor.vendor_id,
                'name': vendor.company_name,
                'since': vendor.created_at,
            }
            for vendor in pending_vendors[:preview]
        ],
        'pending_kocs': [
            {
                'koc_id': koc.koc_id,
                'name': koc.user.display_name or koc.user.name if koc.user else koc.koc_id,
                'since': koc.user.created_at if koc.user else None,
            }
            for koc in pending_kocs[:preview]
        ],
        'overdue_missions': [
            {
                'kocmission_id': mission.kocmission_id,
                'koc_name': (
                    (mission.koc.user.display_name or mission.koc.user.name)
                    if mission.koc and mission.koc.user else ''
                ),
                'campaign_name': (
                    mission.application.campaign.name
                    if mission.application and mission.application.campaign else ''
                ),
                'stage': mission.stage,
                'deadline': mission.submission_deadline_at,
            }
            for mission in overdue_missions[:preview]
        ],
        'pending_coupon_disables': [
            {
                'request_id': req.request_id,
                'promotion_code': req.coupon.promotion_code,
                'vendor_name': req.vendor.company_name if req.vendor else '',
                'koc_name': (
                    (req.coupon.kocmission.koc.user.display_name or req.coupon.kocmission.koc.user.name)
                    if req.coupon.kocmission.koc and req.coupon.kocmission.koc.user else ''
                ),
                'since': req.created_at,
            }
            for req in pending_coupon_disables[:preview]
        ],
    }, status=status.HTTP_200_OK)


@api_view(['GET'])
@permission_classes([AllowAny])
@admin_role_required(ALL_ADMIN_ROLES)
def admin_overview(request):
    user_count = User.objects.count()
    vendor_count = Vendor.objects.count()
    order_count = Order.objects.count()
    campaign_count = Campaigns.objects.count()
    # 舊版 Payment model 只有走過模擬結帳流程才會有紀錄，改成直接數 Order.payment_status='paid'
    # 的筆數 —— 這是綠界（PaymentTransaction）跟舊版轉帳/貨到付款流程都會寫入的共同欄位
    payment_count = Order.objects.filter(payment_status='paid').count()
    ticket_count = ServiceTickets.objects.count()
    kocmission_count = KOCMissionNew.objects.count()
    # 總覽卡片右上角的成長標籤：近 30 天新增的會員與廠商
    recent_since = timezone.now() - timedelta(days=30)
    new_user_count = User.objects.filter(created_at__gte=recent_since).count()
    new_vendor_count = Vendor.objects.filter(created_at__gte=recent_since).count()

    return Response({
        "success": True,
        "overview": {
            "User_count": user_count,
            "Vendor_count": vendor_count,
            "Order_count": order_count,
            "Campaign_count": campaign_count,
            "KOCMission_count": kocmission_count,
            "Payment_count": payment_count,
            "Ticket_count": ticket_count,
            "New_user_count_30d": new_user_count,
            "New_vendor_count_30d": new_vendor_count,
        }
    }, status=status.HTTP_200_OK)


# ==============================================================================
# Platform Admin - 網站流量趨勢（資料來源：GA4）
# GET /platform/analytics/traffic?range=7d|30d|year
# ==============================================================================

TRAFFIC_RANGE_DAYS = {"7d": 7, "30d": 30}


@api_view(['GET'])
@permission_classes([AllowAny])
@admin_role_required(ALL_ADMIN_ROLES)
def admin_site_traffic(request):
    from api.ga4_client import get_site_traffic, GA4NotConfigured, friendly_error

    range_key = request.GET.get("range") or "7d"
    today = timezone.localdate()
    if range_key == "year":
        start_date = date(today.year, 1, 1)
    elif range_key in TRAFFIC_RANGE_DAYS:
        # 「近 7 天」含今天共 7 天
        start_date = today - timedelta(days=TRAFFIC_RANGE_DAYS[range_key] - 1)
    else:
        return Response({
            "success": False,
            "err": "不支援的時間範圍"
        }, status=status.HTTP_400_BAD_REQUEST)

    try:
        traffic = get_site_traffic(start_date, today)
    except GA4NotConfigured as error:
        return Response({
            "success": False,
            "err": str(error)
        }, status=status.HTTP_503_SERVICE_UNAVAILABLE)
    except Exception as error:
        return Response({
            "success": False,
            "err": friendly_error(error, "網站流量")
        }, status=status.HTTP_502_BAD_GATEWAY)

    return Response({
        "success": True,
        "err": "",
        "range": range_key,
        **traffic,
    }, status=status.HTTP_200_OK)


# ==============================================================================
# Platform Admin - 查看每月成效追蹤資料
# GET /platform/performance
# 可選參數：Year、Month、Campaign_id、Promotion_code
# ==============================================================================

@api_view(['GET'])
@permission_classes([AllowAny])
@admin_role_required(ALL_ADMIN_ROLES)
def admin_performance(request):
    now = timezone.localtime()

    # 沒有帶 Year、Month 時，預設查詢本月
    try:
        year = int(
            request.query_params.get('Year', now.year)
        )
        month = int(
            request.query_params.get('Month', now.month)
        )
    except (TypeError, ValueError):
        return Response({
            "success": False,
            "err": "Year 和 Month 必須是整數"
        }, status=status.HTTP_400_BAD_REQUEST)

    if month < 1 or month > 12:
        return Response({
            "success": False,
            "err": "Month 必須介於 1 到 12"
        }, status=status.HTTP_400_BAD_REQUEST)

    campaign_id = request.query_params.get('Campaign_id')
    promotion_code = request.query_params.get('Promotion_code')

    coupons = CouponNew.objects.select_related(
        'kocmission__application__campaign',
        'kocmission__koc',
    ).all().order_by('-coupon_id')

    if campaign_id:
        coupons = coupons.filter(
            kocmission__application__campaign__campaign_id=campaign_id
        )

    if promotion_code:
        coupons = coupons.filter(
            promotion_code__icontains=promotion_code
        )

    coupons = list(coupons)

    # 🔥 批次查出每個任務(kocmission)歷史累積的分潤總額，避免迴圈內逐一查詢。
    # 不用 coupon.total_commission 這個快取欄位，直接從 Earnings 帳本算才準。
    kocmission_ids = [coupon.kocmission_id for coupon in coupons]
    all_time_commission_by_kocmission_id = {
        row['kocmission']: row['total']
        for row in Earnings.objects.filter(kocmission_id__in=kocmission_ids)
        .exclude(status='cancelled')
        .values('kocmission')
        .annotate(total=Sum('amount'))
    }

    performance_data = []

    total_actual_orders = 0
    total_completed_orders = 0
    total_revenue = 0
    total_commission = 0
    coupons_used_this_month = 0

    for coupon in coupons:
        campaign = coupon.kocmission.application.campaign
        koc = coupon.kocmission.koc

        # 只查指定月份使用此優惠碼的訂單
        monthly_orders = Order.objects.filter(
            promotion_code=coupon.promotion_code,
            created_at__year=year,
            created_at__month=month,
        )

        # 只把付款完成的訂單算入營收
        completed_orders = monthly_orders.filter(
            payment_status__in=['completed', 'paid']
        )

        actual_order_count = monthly_orders.count()
        completed_order_count = completed_orders.count()

        if actual_order_count > 0:
            coupons_used_this_month += 1

        monthly_revenue = sum(
            float(order.total_amount or 0)
            for order in completed_orders
        )

        average_order_amount = (
            monthly_revenue / completed_order_count
            if completed_order_count > 0
            else 0
        )

        # 從 Earnings 計算這個月實際產生的分潤
        monthly_earnings = Earnings.objects.filter(
            kocmission=coupon.kocmission,
            order__in=completed_orders,
            created_at__year=year,
            created_at__month=month,
        ).exclude(status='cancelled')

        monthly_commission = sum(
            float(earning.amount or 0)
            for earning in monthly_earnings
        )

        total_actual_orders += actual_order_count
        total_completed_orders += completed_order_count
        total_revenue += monthly_revenue
        total_commission += monthly_commission

        performance_data.append({
            "Coupon_id": coupon.coupon_id,
            "Promotion_code": coupon.promotion_code,
            "Coupon_status": coupon.status,

            "KOCMission_id": coupon.kocmission_id,
            "KOC_id": koc.koc_id if koc else None,

            "Campaign_id": str(campaign.campaign_id),
            "Campaign_name": campaign.name,

            # 本月資料
            "Usage_count": actual_order_count,
            "Actual_order_count": actual_order_count,
            "Completed_order_count": completed_order_count,
            "Revenue": round(monthly_revenue, 2),
            "Average_order_amount": round(
                average_order_amount,
                2
            ),
            "Total_commission": round(
                monthly_commission,
                2
            ),

            # 額外保留原本 Coupon 表的累計資料
            "Usage_count_all_time": coupon.usage_count,
            "Total_commission_all_time": float(
                all_time_commission_by_kocmission_id.get(coupon.kocmission_id, 0)
            ),
        })

    overall_average_order_amount = (
        total_revenue / total_completed_orders
        if total_completed_orders > 0
        else 0
    )

    return Response({
        "success": True,
        "err": "",

        "period": {
            "Year": year,
            "Month": month,
            "Label": f"{year}-{month:02d}",
        },

        "summary": {
            "Total_coupons": len(coupons),
            "Coupons_used_this_month": coupons_used_this_month,

            # 保留原本欄位名稱，前端不用大改
            "Total_usage_count": total_actual_orders,
            "Total_actual_orders": total_actual_orders,
            "Total_completed_orders": total_completed_orders,
            "Total_revenue": round(total_revenue, 2),
            "Average_order_amount": round(
                overall_average_order_amount,
                2
            ),
            "Total_commission": round(
                total_commission,
                2
            ),
        },

        "performance": performance_data,
    }, status=status.HTTP_200_OK)


# 查看使用推薦碼的訂單與對應分潤資料
@api_view(['GET'])
@permission_classes([AllowAny])
@admin_role_required(REVIEW_ADMIN_ROLES)
def get_earnings_tracking(request):
    # 只撈訂單有帶推薦碼、且已經產生分潤紀錄的 Earnings
    earnings_list = list(
        Earnings.objects.filter(order__isnull=False)
        .exclude(order__promotion_code__isnull=True)
        .exclude(order__promotion_code='')
        .select_related('order')
        .order_by('-created_at')
    )

    # 批次查出推薦碼對應的 KOC 與任務（CouponNew -> KOCMissionNew -> KOC / 活動），
    # 前端依 KOC → 任務 → 訂單分組顯示；避免迴圈內逐一查詢
    promotion_codes = {earning.order.promotion_code for earning in earnings_list}
    coupons = CouponNew.objects.filter(
        promotion_code__in=promotion_codes
    ).select_related(
        'kocmission__koc__user',
        'kocmission__application__campaign__vendor',
    )

    coupon_info_map = {}
    for coupon in coupons:
        if coupon.promotion_code in coupon_info_map:
            continue
        mission = coupon.kocmission
        koc_user = mission.koc.user if mission and mission.koc else None
        campaign = (
            mission.application.campaign
            if mission and mission.application else None
        )
        coupon_info_map[coupon.promotion_code] = {
            "koc_user_id": koc_user.user_id if koc_user else None,
            "koc_name": (koc_user.display_name or koc_user.name) if koc_user else None,
            "kocmission_id": mission.kocmission_id if mission else None,
            "campaign_name": campaign.name if campaign else None,
            "vendor_name": (
                campaign.vendor.company_name
                if campaign and campaign.vendor else None
            ),
        }

    result = []
    for earning in earnings_list:
        promotion_code = earning.order.promotion_code
        info = coupon_info_map.get(promotion_code, {})
        result.append({
            "promotion_code": promotion_code,
            # 推薦碼查不到對應任務時（舊資料），KOC 改用分潤紀錄本身的 user
            "koc_user_id": info.get("koc_user_id") or earning.user_id,
            "koc_name": info.get("koc_name"),
            "kocmission_id": info.get("kocmission_id"),
            "campaign_name": info.get("campaign_name"),
            "vendor_name": info.get("vendor_name"),
            "order_id": str(earning.order.order_id),
            "order_total": float(earning.order.total_amount),
            "order_created_at": earning.order.created_at,
            "amount": earning.amount,
            # 舊資料沒有 original_amount，以 amount 代替；部分退款時兩者會不同
            "original_amount": (
                earning.original_amount
                if earning.original_amount is not None
                else earning.amount
            ),
            "status": earning.status,
        })

    return Response({
        "success": True,
        "err": "",
        "tracking": result,
        "total": len(result)
    }, status=http_status.HTTP_200_OK)
