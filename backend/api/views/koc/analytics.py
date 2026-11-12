"""KOC 戰報：任務成效列表與明細"""

from api.coupon_usage import UNPAID_PAYMENT_STATUSES
from django.db.models import Count, Sum
from django.db.models.functions import TruncDate
from rest_framework.decorators import api_view, permission_classes
from rest_framework.response import Response
from rest_framework.permissions import AllowAny   # 引入「允許任何人」
from rest_framework import status as http_status
from api.koc_commission import get_mission_tier_progress
from api.models import Order, CampaignProduct, KOC, KOCMissionNew, CouponNew, KocLinkClickDaily, Earnings
from ._shared import _own_mission_q



# 獲取成效分析總表
@api_view(['GET'])
@permission_classes([AllowAny])
def get_analytics_list(request):
    user_id = request.query_params.get('user_id')

    if not user_id:
        return Response({
            "success": False,
            "err": "user_id 為必填"
        }, status=http_status.HTTP_400_BAD_REQUEST)

    try:
        koc = KOC.objects.get(user_id=user_id)
    except KOC.DoesNotExist:
        return Response({
            "success": False,
            "err": "找不到對應的 KOC"
        }, status=http_status.HTTP_404_NOT_FOUND)

    # 只撈有優惠碼的任務(代表已經進到 publishing 以後的階段)
    missions = list(KOCMissionNew.objects.filter(
        koc=koc
    ).select_related('application__campaign'))

    # 🔥 批次查出所有任務的優惠碼，避免迴圈內逐一查詢
    coupons = CouponNew.objects.filter(kocmission__in=missions)
    coupon_map = {}
    for coupon in coupons:
        if coupon.kocmission_id not in coupon_map:
            coupon_map[coupon.kocmission_id] = coupon

    # 🔥 批次查出所有活動的商品圖片，避免迴圈內逐一查詢
    campaign_ids = [mission.application.campaign_id for mission in missions]
    campaign_products = CampaignProduct.objects.filter(
        campaign_id__in=campaign_ids
    ).select_related('product')
    image_map = {}
    for cp in campaign_products:
        if cp.campaign_id not in image_map and cp.product:
            image_map[cp.campaign_id] = cp.product.image_url

    # 🔥 批次查出已結案任務裡「還有分潤沒結算」的任務，避免迴圈內逐一查詢
    # 已結案且分潤已經結算完成（後台按過「結算分潤」，錢已經存進 koc_wallet）的任務，
    # 就不用再顯示在成效分析裡了
    completed_mission_ids = [
        mission.kocmission_id for mission in missions
        if mission.stage == 'completed'
    ]
    unsettled_mission_ids = set(
        Earnings.objects.filter(
            kocmission_id__in=completed_mission_ids,
            status='pending'
        ).values_list('kocmission_id', flat=True)
    )

    # 🔥 批次查出每個任務的累積分潤與「有效帶貨數量」，避免迴圈內逐一查詢。
    # 有效帶貨數量＝這個任務底下還沒被 cancelled 的分潤筆數（退貨全額退款會把
    # 對應的 Earnings 標成 cancelled，見 platform.py 的退貨處理），不是直接讀
    # coupon.usage_count——那個欄位是終身累計、退貨也不會扣回去，廠商後台的
    # 優惠碼統計還在用它，所以不能直接改那個欄位，只在這裡另外算一份給戰報用。
    commission_map = {}
    usage_count_map = {}
    for row in Earnings.objects.filter(
        kocmission_id__in=[m.kocmission_id for m in missions]
    ).exclude(status='cancelled').values('kocmission_id').annotate(
        total=Sum('amount'), count=Count('earnings_id')
    ):
        commission_map[row['kocmission_id']] = row['total']
        usage_count_map[row['kocmission_id']] = row['count']

    result = []
    for mission in missions:
        # 取得優惠碼(一個任務對應一個優惠碼)
        coupon = coupon_map.get(mission.kocmission_id)

        # 沒有優惠碼的任務不顯示在成效分析(還沒到 publishing 階段)
        if not coupon:
            continue

        # 已結案且分潤已結算完成的任務，不用再顯示在成效分析
        if mission.stage == 'completed' and mission.kocmission_id not in unsettled_mission_ids:
            continue

        # 取商品圖片
        campaign = mission.application.campaign
        campaign_image = image_map.get(campaign.campaign_id)

        # 戰報 EPC：這個任務累積分潤 / 短連結累積點擊數，見 koc_link_redirect
        click_count = coupon.click_count or 0
        commission = commission_map.get(mission.kocmission_id) or 0
        epc = round(commission / click_count, 2) if click_count else 0

        result.append({
            "KOCMission_id": str(mission.kocmission_id),
            "campaign_image": campaign_image,
            "campaign_name": campaign.name,
            "usage_count": usage_count_map.get(mission.kocmission_id, 0),
            "click_count": click_count,
            "epc": epc,
        })

    return Response({
        "success": True,
        "err": "",
        "analytics": result
    }, status=http_status.HTTP_200_OK)

# 獲取分析圖表
@api_view(['GET'])
@permission_classes([AllowAny])
def get_analytics_detail(request):
    mission_id = request.query_params.get('KOCMission_id')
    period = request.query_params.get('period')

    if not mission_id or not period:
        return Response({
            "success": False,
            "err": "KOCMission_id 與 period 為必填"
        }, status=http_status.HTTP_400_BAD_REQUEST)

    if period not in ['week', 'month']:
        return Response({
            "success": False,
            "err": "period 只能是 week 或 month"
        }, status=http_status.HTTP_400_BAD_REQUEST)

    try:
        mission = KOCMissionNew.objects.filter(_own_mission_q(request)).select_related(
            'application__campaign'
        ).get(pk=mission_id)
    except KOCMissionNew.DoesNotExist:
        return Response({
            "success": False,
            "err": "找不到對應的任務"
        }, status=http_status.HTTP_404_NOT_FOUND)

    # 取得這個任務的優惠碼
    coupon = CouponNew.objects.filter(kocmission=mission).first()
    if not coupon:
        return Response({
            "success": False,
            "err": "此任務尚未產生優惠碼"
        }, status=http_status.HTTP_404_NOT_FOUND)

    # 取得活動資訊
    campaign = mission.application.campaign
    campaign_product = CampaignProduct.objects.filter(
        campaign=campaign
    ).select_related('product').first()
    campaign_image = campaign_product.product.image_url if campaign_product else None

    # 依 period 決定分組方式
    if period == 'week':
        trunc_fn = TruncDate('created_at')  # 依日期分組(週視圖每天一個點)
        label_format = '%m/%d'
    else:
        trunc_fn = TruncDate('created_at')  # 依日期分組(月視圖每天一個點)
        label_format = '%m/%d'

    # 查詢使用這個優惠碼的訂單，依日期分組統計筆數
    from django.utils import timezone
    now = timezone.now()

    if period == 'week':
        # 最近 7 天
        start_date = now - timezone.timedelta(days=6)
    else:
        # 最近 30 天
        start_date = now - timezone.timedelta(days=29)

    # 排除取消訂單跟還沒付款成功的訂單（含付款失敗、放棄結帳留下的 pending），
    # 不然每次重新結帳都會多算一筆，跟 has_used_coupon() 的排除條件一致。
    orders_by_date = (
        Order.objects
        .filter(
            promotion_code=coupon.promotion_code,
            created_at__gte=start_date
        )
        .exclude(order_status='cancelled')
        .exclude(payment_status__in=UNPAID_PAYMENT_STATUSES)
        .annotate(date=TruncDate('created_at'))
        .values('date')
        .annotate(count=Count('order_id'))
        .order_by('date')
    )

    # 把查詢結果轉成 dict 方便查找
    orders_dict = {
        row['date']: row['count']
        for row in orders_by_date
    }

    # 補齊每一天(沒有訂單的日期填 0)
    chart_data = []
    for i in range((now - start_date).days + 1):
        day = (start_date + timezone.timedelta(days=i)).date()
        chart_data.append({
            "x_label": day.strftime(label_format),
            "y_value": orders_dict.get(day, 0),
        })

    # 直接從 Earnings 表加總這個任務(kocmission)的分潤，
    # 不用 coupon.total_commission 這個快取計數欄位，避免兩邊資料不同步。
    # 要排除 status='cancelled'——這是訂單全額退款後被收回的分潤，
    # 不能算進 KOC 自己看到的總分潤裡，不然退貨後這個數字還是虛高。
    # 同一支查詢順便算「有效帶貨數量」（未被 cancelled 的分潤筆數），
    # 不用 coupon.usage_count——那個欄位是終身累計、退貨不會扣回去，
    # 廠商後台的優惠碼統計還在用它，這裡只另外算一份給戰報用，不動原欄位。
    earnings_summary = Earnings.objects.filter(
        kocmission=mission
    ).exclude(status='cancelled').aggregate(total=Sum('amount'), count=Count('earnings_id'))
    mission_commission = earnings_summary['total'] or 0
    valid_usage_count = earnings_summary['count'] or 0

    # 戰報 EPC = 這個任務累積分潤 / 短連結累積點擊數（見 koc_link_redirect）。
    # click_count 是功能上線後才開始累積的終身計數，上線前的舊優惠碼一律是 0，
    # 這裡顯示成 epc=0（而不是拿舊資料回溯估算），避免除以 0。
    click_count = coupon.click_count or 0
    epc = round(mission_commission / click_count, 2) if click_count else 0

    # 點擊走勢圖：KocLinkClickDaily 本身已經是按日聚合過的資料，不用再
    # TruncDate/annotate，直接照日期讀 click_count、比照 chart_data 補零即可。
    daily_clicks = KocLinkClickDaily.objects.filter(
        coupon=coupon,
        click_date__gte=start_date.date(),
    )
    clicks_dict = {row.click_date: row.click_count for row in daily_clicks}
    click_chart_data = []
    for i in range((now - start_date).days + 1):
        day = (start_date + timezone.timedelta(days=i)).date()
        click_chart_data.append({
            "x_label": day.strftime(label_format),
            "y_value": clicks_dict.get(day, 0),
        })

    return Response({
        "success": True,
        "err": "",
        "campaign_image": campaign_image,
        "campaign_name": campaign.name,
        "usage_count": valid_usage_count,
        "total_commision": mission_commission,
        "chart_data": chart_data,
        "click_count": click_count,
        "epc": epc,
        "click_chart_data": click_chart_data,
        # 階梯式月結分潤：這個任務本月的級距與升級進度
        "commission_tier": get_mission_tier_progress(mission),
    }, status=http_status.HTTP_200_OK)
