"""KOC 推廣連結：記點擊並導向商品頁"""
from urllib.parse import urlencode

from django.conf import settings
from django.http import HttpResponseRedirect
from django.utils import timezone
from django.db.models import F
from rest_framework.decorators import api_view, permission_classes
from rest_framework.response import Response
from rest_framework.permissions import AllowAny   # 引入「允許任何人」
from api.models import CampaignProduct, CouponNew, KocLinkClickDaily
from ..constants import (
    is_probably_bot_click,
)



# 戰報短連結：KOC 分享的是前端網址 /r/<優惠碼>（見 frontend RedirectKocLink），
# 前端落地後呼叫 koc_link_resolve 記錄點擊、拿到要去的商品頁路徑再換頁。
# 點擊會記在 coupon.click_count（終身累積）和 KocLinkClickDaily（近期走勢圖用的
# 每日拆分）。查無優惠碼、或活動查無商品時一律導去 /shop，不能讓這種公開分享的
# 連結顯示 404/500。回傳的是前端路徑（不含網域）。
def _resolve_koc_link_path(request, promotion_code):
    coupon = CouponNew.objects.select_related(
        'kocmission__application__campaign'
    ).filter(promotion_code__iexact=promotion_code.strip()).first()

    if not coupon:
        return '/shop'

    campaign = coupon.kocmission.application.campaign
    campaign_product = CampaignProduct.objects.filter(
        campaign=campaign
    ).select_related('product').first()

    if not campaign_product:
        return '/shop'

    # 社群平台幫忙產生預覽圖的機器人請求：一樣正常導轉，但不計入點擊數，
    # 避免 KOC 一貼出連結就被灌水一次點擊，拉低 EPC。
    user_agent = request.META.get('HTTP_USER_AGENT', '')
    if not is_probably_bot_click(user_agent):
        coupon.click_count = (coupon.click_count or 0) + 1
        coupon.save(update_fields=['click_count'])

        today = timezone.localdate()
        daily_row, _created = KocLinkClickDaily.objects.get_or_create(
            coupon=coupon, click_date=today
        )
        # 同一天同一組優惠碼有機會被短時間內大量點擊（貼文爆紅），這裡用
        # F() 做原子累加，避免 read-modify-write 在高並發下漏算。
        KocLinkClickDaily.objects.filter(pk=daily_row.pk).update(
            click_count=F('click_count') + 1
        )

    # ref：前端落地時記下是哪組優惠碼的連結，後續結帳/購買事件帶給 GA4 做歸因；
    # utm_*：讓 GA4 的流量來源報表也能直接看出是 KOC 推廣連結帶來的工作階段。
    query = urlencode({
        'koc_id': coupon.kocmission.koc_id,
        'ref': coupon.promotion_code,
        'utm_source': 'koc',
        'utm_medium': 'promo_link',
        'utm_campaign': campaign.campaign_id,
        'utm_content': coupon.promotion_code,
    })
    return f"/product/{campaign_product.product_id}?{query}"


# 前端 /r/<優惠碼> 落地頁呼叫：記錄點擊並回傳要換去的前端路徑
@api_view(['GET'])
@permission_classes([AllowAny])
def koc_link_resolve(request, promotion_code):
    return Response({'path': _resolve_koc_link_path(request, promotion_code)})


# 舊版分享出去的後端網址（<後端>/r/<優惠碼>/）：已經貼在社群上的連結還要能用，
# 一樣記點擊後 302 導去前端
@api_view(['GET'])
@permission_classes([AllowAny])
def koc_link_redirect(request, promotion_code):
    path = _resolve_koc_link_path(request, promotion_code)
    return HttpResponseRedirect(f"{settings.FRONTEND_BASE_URL}{path}")
