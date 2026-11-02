"""
同一個消費者、同一個活動的優惠碼限用一次（跨訂單累計）：同活動每位 KOC 各有一組碼，
換一組碼也算用過，不然分開下單就能每單都折。用 Order.promotion_code 直接查歷史訂單，
不用另外開一張使用紀錄表。

已取消、還沒付款成功的訂單不算用過：下單後才去綠界付款，刷卡失敗或中途離開要能再用同一組碼重新下單。
訂單是分開建立的，所以輸入優惠碼（verify_coupon）、下單（create_order）、建立付款（create_payment）都要檢查。
"""
from api.models import CouponNew, Order

COUPON_ALREADY_USED_ERROR = '您已經使用過此活動的優惠碼，每人每個活動限用一次'

UNPAID_PAYMENT_STATUSES = ('unpaid', 'pending', 'failed')


def _campaign_promotion_codes(promotion_code):
    """跟這組碼同一個活動的所有優惠碼；舊資料查不到活動時只看這組碼本身。"""
    coupon = (
        CouponNew.objects
        .select_related('kocmission__application')
        .filter(promotion_code=promotion_code)
        .first()
    )
    application = coupon.kocmission.application if coupon and coupon.kocmission else None
    if application is None or application.campaign_id is None:
        return [promotion_code]
    return list(
        CouponNew.objects
        .filter(kocmission__application__campaign_id=application.campaign_id)
        .values_list('promotion_code', flat=True)
    )


def has_used_coupon(user_id, promotion_code, exclude_order_id=None):
    orders = Order.objects.filter(
        user_id=user_id,
        promotion_code__in=_campaign_promotion_codes(promotion_code),
    ).exclude(order_status='cancelled').exclude(payment_status__in=UNPAID_PAYMENT_STATUSES)
    if exclude_order_id is not None:
        orders = orders.exclude(order_id=exclude_order_id)
    return orders.exists()
