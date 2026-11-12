"""消費者端共用：活動是否進行中、優惠碼折扣計算、是不是自己的 KOC 優惠碼"""
from decimal import Decimal, ROUND_HALF_UP
from datetime import timedelta

from django.utils import timezone
from api.models import CampaignProduct


def _has_active_campaign(product_id):
    """
    商品是否還能透過活動被看到／加入購物車：活動在 start_date ~ end_date 之間（狀態
    'active'），或活動剛結束、狀態已被排程工作轉成 'closed'，但還在 promo_days 寬限期內
    （跟 checkout 套用優惠碼時的 _is_campaign_promo_expired 用同一套規則——優惠碼在寬限期
    內都還能用，商品本身卻在這段期間就查不到的話，KOC 推廣連結跟已發出的優惠碼在寬限期內
    會直接失效，跟原本「寬限期內仍可推廣/折抵」的設計互相矛盾）。
    """
    now = timezone.now()
    candidates = CampaignProduct.objects.filter(
        product_id=product_id,
        campaign__status__in=['active', 'closed'],
        campaign__start_date__lte=now,
    ).select_related('campaign')
    return any(not _is_campaign_promo_expired(cp.campaign) for cp in candidates)


def _is_campaign_promo_expired(campaign):
    """活動是否已經超過優惠碼效期（活動結束日 + promo_days 寬限期）"""
    deadline = campaign.end_date + timedelta(days=campaign.promo_days or 0)
    return timezone.now() > deadline


def _apply_fixed_discount(lines, discount_value):
    """
    固定金額折扣每筆訂單只折一次：同一個商品有多行（不同選項）時按小計比例攤到各行，
    尾差留給最後一行。退貨、分潤都看品項的 subtotal，所以要攤到每一行。
    """
    total = sum((line['base_subtotal'] for line in lines), Decimal('0'))
    remaining = min(discount_value, total)
    for index, line in enumerate(lines):
        if index == len(lines) - 1:
            share = remaining
        else:
            share = (line['base_subtotal'] * min(discount_value, total) / total).quantize(
                Decimal('1'), rounding=ROUND_HALF_UP
            )
        line['final_subtotal'] = line['base_subtotal'] - share
        remaining -= share


def _get_coupon_owner_user_id(coupon):
    """
    取得優惠碼所屬 KOC 的 User.user_id。

    CouponNew -> KOCMissionNew -> KOC -> User

    若舊資料關聯不完整，回傳 None，避免檢查本身造成 500。
    """
    try:
        mission = coupon.kocmission
        koc = mission.koc if mission else None

        if not koc:
            return None

        return str(koc.user_id) if koc.user_id else None

    except Exception:
        return None


def _is_own_koc_coupon(coupon, user_id):
    """目前登入會員是否就是這張優惠碼所屬 KOC。"""
    if not user_id:
        return False

    owner_user_id = _get_coupon_owner_user_id(coupon)

    return (
        owner_user_id is not None
        and str(owner_user_id) == str(user_id)
    )
