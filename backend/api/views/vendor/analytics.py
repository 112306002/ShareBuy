"""廠商成效分析：KOC 合作成效、總覽、商品成效、優惠碼轉換漏斗"""
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework import status
from django.utils import timezone
from datetime import datetime, time, timedelta

from django.db.models import Sum
from api.error_messages import internal_error_message


from api.koc_performance import koc_campaign_performance, vendor_view
from api.models import (
    Campaigns, Application, Submissions, Order, OrderItem, CouponNew,
    Earnings, KocLinkClickDaily,
)




from api.views.vendor_reports import parse_optional_date_range, build_product_performance
from ._shared import hide_platform_finance


# ==============================================================================
# KOC 合作成效（計算邏輯見 api/koc_performance.py）。廠商端只看銷售成效，
# 成本、平台毛利與 ROAS 在平台端（admin_koc_performance）。
# ==============================================================================


def _vendor_koc_performance(vendor_id):
    total, breakdown = koc_campaign_performance(vendor_id)
    return vendor_view(total), [vendor_view(row) for row in breakdown]


@api_view(["GET"])
@permission_classes([AllowAny])
@hide_platform_finance
def vendor_analytics_overview(request):
    vendor_id = request.GET.get("vendor_id")

    if not vendor_id:
        return Response({
            "success": False,
            "err": "vendor_id is required"
        }, status=status.HTTP_400_BAD_REQUEST)

    # 1. 活動總數
    total_campaigns = Campaigns.objects.filter(
        vendor_id=vendor_id
    ).count()

    # 2. 這個廠商商品相關的訂單明細（只計算已付款訂單，未付款/未完成付款不算實際銷售）
    order_items = OrderItem.objects.filter(
        product__vendor_id=vendor_id,
        order__payment_status__in=["paid", "completed"]
    ).select_related("order", "product")

    # 3. 訂單總數，不重複計算同一張訂單
    total_orders = order_items.values("order_id").distinct().count()

    # 4. 商品銷售金額：用 OrderItem subtotal 加總
    revenue_result = order_items.aggregate(
        total_revenue=Sum("subtotal")
    )
    total_revenue = revenue_result["total_revenue"] or 0

    # 5. 優惠碼資料
    coupons = CouponNew.objects.filter(
        kocmission__application__campaign__vendor_id=vendor_id
    )

    coupon_usage_result = coupons.aggregate(
        total_coupon_usage=Sum("usage_count"),
    )

    total_coupon_usage = coupon_usage_result["total_coupon_usage"] or 0

    # 不用 coupon.total_commission 這個快取欄位，直接從 Earnings 帳本算才準
    total_commission = Earnings.objects.filter(
        kocmission__application__campaign__vendor_id=vendor_id
    ).aggregate(total=Sum("amount"))["total"] or 0

    # 6. KOC 報名數
    total_applications = Application.objects.filter(
        campaign__vendor_id=vendor_id
    ).count()

    # 7. 投稿數
    total_submissions = Submissions.objects.filter(
        kocmission__application__campaign__vendor_id=vendor_id
    ).count()

    # 8. KOC 合作成效（GMV / 淨營業額 / ROAS）
    koc_performance, campaign_breakdown = _vendor_koc_performance(vendor_id)

    return Response({
        "success": True,
        "err": "",
        "analytics": {
            "vendor_id": vendor_id,
            "koc_performance": koc_performance,
            "campaign_breakdown": campaign_breakdown,
            "total_campaigns": total_campaigns,
            "total_applications": total_applications,
            "total_submissions": total_submissions,
            "total_orders": total_orders,
            "total_revenue": str(total_revenue),
            "total_coupon_usage": total_coupon_usage,
            "total_commission": total_commission
        }
    }, status=status.HTTP_200_OK)


@api_view(["GET"])
@permission_classes([AllowAny])
@hide_platform_finance
def vendor_product_performance(request):
    """
    成效分析：各商品銷售與 KOC 優惠碼成效
    URL: /vendor/analytics/productPerformance?vendor_id=&campaign_id=&start_date=&end_date=

    銷售量、訂單數、銷售額跟報表（vendor_reports.py）共用同一套定義：
    已取消的訂單不算、退款要扣掉，total_sales 是淨銷售額。
    total_commission 只算日期區間內、這些訂單實際產生的 KOC 分潤，依小計攤到各商品。
    """
    vendor_id = request.GET.get("vendor_id")

    if not vendor_id:
        return Response({
            "success": False,
            "err": "vendor_id is required"
        }, status=status.HTTP_400_BAD_REQUEST)

    try:
        start_dt, end_dt = parse_optional_date_range(
            request.GET.get("start_date"),
            request.GET.get("end_date"),
        )
    except ValueError as exc:
        return Response({
            "success": False,
            "err": str(exc)
        }, status=status.HTTP_400_BAD_REQUEST)

    products = build_product_performance(
        vendor_id,
        start_dt=start_dt,
        end_dt=end_dt,
        campaign_id=request.GET.get("campaign_id") or None,
    )

    return Response({
        "success": True,
        "err": "",
        "products": products
    }, status=status.HTTP_200_OK)


def _resolve_ga4_date(value):
    """把 GA4 的日期寫法（today / yesterday / NdaysAgo / YYYY-MM-DD）轉成 date。"""
    today = timezone.localdate()
    if value == "today":
        return today
    if value == "yesterday":
        return today - timedelta(days=1)
    if value.endswith("daysAgo"):
        return today - timedelta(days=int(value[:-len("daysAgo")]))
    return datetime.strptime(value, "%Y-%m-%d").date()


def _attach_link_clicks(funnel, coupon_qs, start_date, end_date):
    """
    把後端記錄的短連結點擊數（KocLinkClickDaily，已濾掉社群預覽機器人）
    併進連結漏斗。點擊數由伺服器端計算，不受廣告攔截器影響，
    所以通常會比 GA4 的落地事件數多一些。
    """
    link = funnel.get("link")
    if not link:
        return

    rows = (
        KocLinkClickDaily.objects
        .filter(
            coupon__in=coupon_qs,
            click_date__gte=_resolve_ga4_date(start_date),
            click_date__lte=_resolve_ga4_date(end_date),
        )
        .values("coupon__promotion_code")
        .annotate(total=Sum("click_count"))
    )
    clicks = {row["coupon__promotion_code"]: row["total"] or 0 for row in rows}

    for row in link["by_code"]:
        row["clicks"] = clicks.get(row["code"], 0)
    link["summary"]["clicks"] = sum(clicks.values())


def _db_coupon_checkout_stats(codes, start_date, end_date):
    """
    從資料庫統計每組優惠碼的「開始結帳」與「完成購買」（不靠 GA4）：
    - 開始結帳：期間內用這組優惠碼建立的訂單（不論後來有沒有付款），與 GA4 begin_checkout 同一時機
    - 完成購買：其中付款狀態為已付款的訂單（已退款不算），營收為這些訂單的總金額
    GA4 只收得到瀏覽器送出的事件，被廣告攔截器擋掉、或不是走網站結帳流程的訂單都會漏算；
    這兩步改用資料庫才會跟 KOC 分潤、廠商帳務對得上。
    回傳 {優惠碼: {begin_checkout_events, begin_checkout_users, purchases, purchase_users, revenue}}
    """
    if not codes:
        return {}

    tz = timezone.get_current_timezone()
    start_dt = timezone.make_aware(datetime.combine(_resolve_ga4_date(start_date), time.min), tz)
    end_dt = timezone.make_aware(
        datetime.combine(_resolve_ga4_date(end_date) + timedelta(days=1), time.min), tz
    )

    stats = {}
    orders = Order.objects.filter(
        promotion_code__in=codes,
        created_at__gte=start_dt,
        created_at__lt=end_dt,
    ).values('promotion_code', 'user_id', 'payment_status', 'total_amount')

    for order in orders:
        row = stats.setdefault(order['promotion_code'], {
            'begin_checkout_events': 0,
            'checkout_users': set(),
            'purchases': 0,
            'purchase_user_set': set(),
            'revenue': 0.0,
        })
        row['begin_checkout_events'] += 1
        row['checkout_users'].add(order['user_id'])
        if order['payment_status'] in ('paid', 'completed'):
            row['purchases'] += 1
            row['purchase_user_set'].add(order['user_id'])
            row['revenue'] += float(order['total_amount'] or 0)

    return {
        code: {
            'begin_checkout_events': row['begin_checkout_events'],
            'begin_checkout_users': len(row['checkout_users']),
            'purchases': row['purchases'],
            'purchase_users': len(row['purchase_user_set']),
            'revenue': row['revenue'],
        }
        for code, row in stats.items()
    }


def _apply_db_checkout_stats(funnel, codes, db_stats):
    """用資料庫的結帳／購買數字覆蓋優惠碼漏斗，並重算總計與轉換率。套用次數仍來自 GA4。"""
    keys = ('begin_checkout_events', 'begin_checkout_users', 'purchases', 'purchase_users', 'revenue')
    rows_by_code = {row['code']: row for row in funnel.get('by_code', [])}
    by_code = []
    for code in codes:
        row = rows_by_code.get(code, {'code': code, 'promotion_uses': None})
        stat = db_stats.get(code, {})
        for key in keys:
            row[key] = stat.get(key, 0.0 if key == 'revenue' else 0)
        by_code.append(row)

    summary = funnel.setdefault('summary', {})
    for key in keys:
        summary[key] = sum(row[key] for row in by_code)
    checkout_users = summary['begin_checkout_users']
    summary['checkout_cvr'] = (
        min(summary['purchase_users'] / checkout_users, 1.0) if checkout_users else None
    )
    summary['abandonment_rate'] = (
        1 - summary['checkout_cvr'] if summary['checkout_cvr'] is not None else None
    )
    funnel['by_code'] = by_code


@api_view(["GET"])
@permission_classes([AllowAny])
def vendor_analytics_funnel(request):
    """
    廠商的 KOC 優惠碼電商漏斗。
    - 套用優惠碼次數、推廣連結漏斗：GA4 Data API
    - 開始結帳、完成購買、營收：資料庫（見 _db_coupon_checkout_stats）
    GA4 讀取失敗時仍回傳資料庫的數字，套用次數為 null，並附上 ga4_error。
    URL: GET /vendor/analytics/funnel?vendor_id=...&start_date=...&end_date=...

    只追蹤「KOC 優惠碼帶來的流量」：先查出這個廠商所有活動底下的優惠碼，
    再用優惠碼去 GA4 篩選 select_promotion / begin_checkout / purchase 事件。
    另外回傳 link：從推廣連結（/r/<優惠碼>）進站的漏斗，點擊數來自後端記錄。
    """
    from api.ga4_client import get_coupon_funnel, GA4NotConfigured, friendly_error

    vendor_id = request.GET.get("vendor_id")
    campaign_id = request.GET.get("campaign_id")
    start_date = request.GET.get("start_date") or "30daysAgo"
    end_date = request.GET.get("end_date") or "today"

    if not vendor_id:
        return Response({
            "success": False,
            "err": "vendor_id is required"
        }, status=status.HTTP_400_BAD_REQUEST)

    coupon_qs = CouponNew.objects.filter(
        kocmission__application__campaign__vendor_id=vendor_id
    )
    if campaign_id:
        coupon_qs = coupon_qs.filter(
            kocmission__application__campaign_id=campaign_id
        )
    codes = list(coupon_qs.values_list("promotion_code", flat=True))

    ga4_error = ""
    try:
        funnel = get_coupon_funnel(codes, start_date, end_date)
    except GA4NotConfigured as error:
        funnel, ga4_error = None, str(error)
    except Exception as error:
        funnel, ga4_error = None, friendly_error(error, "優惠碼")
    if funnel is None:
        # GA4 讀不到時，資料庫的結帳／購買數字照樣顯示，套用次數與推廣連結漏斗留空
        funnel = {"summary": {"promotion_uses": None}, "by_code": [], "link": None, "link_error": ga4_error}

    try:
        _apply_db_checkout_stats(funnel, codes, _db_coupon_checkout_stats(codes, start_date, end_date))
        _attach_link_clicks(funnel, coupon_qs, start_date, end_date)
    except Exception:
        return Response({
            "success": False,
            "err": internal_error_message("優惠碼成效讀取失敗")
        }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    return Response({
        "success": True,
        "err": "",
        "coupon_count": len(codes),
        "ga4_error": ga4_error,
        **funnel,
    }, status=status.HTTP_200_OK)
