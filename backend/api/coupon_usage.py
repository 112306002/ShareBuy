"""
同一個消費者、同一組優惠碼限用一次（跨訂單累計）。用 Order.promotion_code 直接查歷史訂單，
不用另外開一張使用紀錄表。

已取消、還沒付款成功的訂單不算用過：下單後才去綠界付款，刷卡失敗或中途離開要能再用同一組碼重新下單。
訂單是分開建立的，所以輸入優惠碼（verify_coupon）、下單（create_order）、建立付款（create_payment）都要檢查。
"""
from api.models import Order

COUPON_ALREADY_USED_ERROR = '您已經使用過此優惠碼，每組優惠碼限用一次'

UNPAID_PAYMENT_STATUSES = ('unpaid', 'pending', 'failed')


def has_used_coupon(user_id, promotion_code, exclude_order_id=None):
    orders = Order.objects.filter(
        user_id=user_id,
        promotion_code=promotion_code,
    ).exclude(order_status='cancelled').exclude(payment_status__in=UNPAID_PAYMENT_STATUSES)
    if exclude_order_id is not None:
        orders = orders.exclude(order_id=exclude_order_id)
    return orders.exists()
