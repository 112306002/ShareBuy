"""KOC 分潤：訂單分潤計算、退貨收回分潤與廠商貨款、KOC 退貨終止任務"""
from decimal import Decimal, ROUND_HALF_UP
from datetime import timedelta

from django.utils import timezone
from django.db import transaction


from api.models import (
    Transactions,
    KOCMissionNew,
    CouponNew,
    Application,
    CampaignProduct,
    Earnings,
    OrderItem,
    KocWallet,
    VendorReceivable,
    VendorPayoutAdjustment,
)

from api.views.constants import EARNINGS_STATUS_CHOICES_MAP
from api.koc_commission import (
    commission_amount_for,
    commission_month_of,
    get_month_quantity,
    quote_new_earning,
)
from .kocs import _notify_mission_parties
from .vendor_finance import _refunded_quantity



# ==============================================================================
# 訂單分潤計算（原本位於 vendor.py，依需求搬移到平台端統一管理）
# ==============================================================================

def _placed_within_promo_period(order, coupon):
    campaign = coupon.kocmission.application.campaign
    deadline = campaign.end_date + timedelta(days=campaign.promo_days or 0)
    return order.created_at <= deadline


def _placed_before_platform_close(order, coupon):
    """平台強制終止任務、活動提前結束前下的訂單：消費者是正常用碼購買，仍要給分潤"""
    mission = coupon.kocmission
    return bool(
        mission and mission.end_reason in ('admin_closed', 'campaign_delisted')
        and coupon.deactivated_at and order.created_at <= coupon.deactivated_at
    )


def _is_fully_refunded(order):
    return (
        order.payment_status == 'refunded'
        or order.return_requests.filter(status='refunded', order_item__isnull=True).exists()
    )


def calculate_order_commission(order):
    """訂單完成後建立 KOC 分潤（見 api/koc_commission.py）。

    訂單完成時直接建立 withdrawable 的 Earnings，並計入 KOCWallet.balance_available，
    解凍時點就是訂單完成。KOC 分潤全部由平台負擔，不向廠商收取。
    分潤基礎只計算該 Campaign 綁定、且屬於該 Campaign Vendor 的商品小計，不含運費。
    分潤率與金額由 quote_new_earning 依活動設定的分潤方式（固定／廠商自訂階層式累進／
    舊活動的平台統一級距）算出，用「當下累計件數」算完就直接定案、永久鎖定：之後同任務
    同月其他訂單讓件數跨級距，只影響「之後才建立」的分潤，不會回頭調整這一筆——因為這
    一筆可能已經解凍、甚至已經被提領走了。
    """
    promotion_code = (order.promotion_code or "").strip()
    if not promotion_code:
        return {"created": False, "earning_id": None, "commission_amount": 0, "message": "訂單未使用優惠碼"}

    try:
        coupon = (CouponNew.objects
                  .select_related("kocmission__koc__user", "kocmission__application__campaign__vendor")
                  .get(promotion_code=promotion_code))
    except CouponNew.DoesNotExist:
        return {"created": False, "earning_id": None, "commission_amount": 0, "message": "找不到優惠碼"}

    # 活動到期（expired）不影響到期前下的訂單：消費者是正常用碼購買，只是活動結束後才完成。
    # 其他非啟用狀態（KOC 退貨、平台終止、核准停用、帳號刪除）是刻意停止，不計分潤
    if coupon.status == "expired":
        if not _placed_within_promo_period(order, coupon):
            return {"created": False, "earning_id": None, "commission_amount": 0, "message": "訂單在優惠碼效期後才成立"}
    elif coupon.status != "active" and not _placed_before_platform_close(order, coupon):
        return {"created": False, "earning_id": None, "commission_amount": 0, "message": "優惠碼尚未啟用"}

    if _is_fully_refunded(order):
        return {"created": False, "earning_id": None, "commission_amount": 0, "message": "訂單已退款"}

    mission = coupon.kocmission
    if not mission or not mission.koc_id or not mission.koc or not mission.koc.user:
        raise ValueError("找不到 KOC 對應資料")

    # 第三層保險：
    # 歷史訂單、直接改資料或其他繞過 checkout 的情況，
    # 只要下單者就是優惠碼所屬 KOC，就不建立 Earnings。
    if (
        order.user_id
        and str(order.user_id) == str(mission.koc.user_id)
    ):
        return {
            "created": False,
            "earning_id": None,
            "commission_amount": 0,
            "message": "KOC 自購訂單不計算分潤",
        }

    existing = Earnings.objects.filter(order=order, kocmission=mission).first()
    if existing:
        return {
            "created": False,
            "earning_id": existing.earnings_id,
            "commission_amount": existing.amount,
            "message": "此訂單已計算過分潤",
        }

    campaign = mission.application.campaign
    campaign_product_ids = set(
        CampaignProduct.objects.filter(campaign=campaign).values_list("product_id", flat=True)
    )
    eligible_items = OrderItem.objects.filter(
        order=order,
        product_id__in=campaign_product_ids,
        product__vendor_id=campaign.vendor_id,
    )
    # 補算舊訂單時可能已經有單品項退款，退掉的件數不算
    commission_base = Decimal('0.00')
    item_quantity = 0
    for item in eligible_items:
        quantity = item.quantity or 0
        kept = quantity - _refunded_quantity(item)
        if kept > 0:
            commission_base += (Decimal(str(item.subtotal)) * kept / quantity).quantize(Decimal('0.01'))
            item_quantity += kept
    if commission_base <= 0:
        return {"created": False, "earning_id": None, "commission_amount": 0, "message": "沒有符合活動的訂單商品"}

    commission_month = commission_month_of(order.completed_at)

    with transaction.atomic():
        # 依活動的分潤方式（固定／階層式累進／舊活動的平台級距）算出這筆的分潤率與金額，
        # 用「當下累計件數」算完就直接定案、永久鎖定。不再呼叫 recalculate_mission_month
        # 整月重算——Earnings 建立時就是 withdrawable，可能已經解凍、甚至已被提領，不能
        # 再回頭調整金額（見 koc_commission 模組 docstring）。
        start_quantity = get_month_quantity(mission, commission_month)
        commission_rate, commission_amount = quote_new_earning(
            mission, commission_month, commission_base, item_quantity
        )

        earning = Earnings.objects.create(
            user=mission.koc.user,
            kocmission=mission,
            order=order,
            amount=commission_amount,
            original_amount=commission_amount,
            status=EARNINGS_STATUS_CHOICES_MAP["withdrawable"],
            commission_base=commission_base,
            item_quantity=item_quantity,
            commission_rate=commission_rate,
            commission_month=commission_month,
            commission_start_quantity=start_quantity,
        )
        wallet, _ = KocWallet.objects.select_for_update().get_or_create(koc=mission.koc)
        wallet.balance_available += commission_amount
        wallet.save(update_fields=["balance_available", "updated_at"])
        Transactions.objects.create(
            koc_wallet=wallet,
            type="reward_withdrawable",
            amount=commission_amount,
            reference_type="earning",
            reference_id=str(earning.earnings_id),
        )
        coupon.usage_count = (coupon.usage_count or 0) + 1
        coupon.save(update_fields=["usage_count"])

    return {
        "created": True,
        "earning_id": earning.earnings_id,
        "commission_amount": earning.amount,
        "commission_base": str(commission_base),
        "commission_rate": str(earning.commission_rate),
        "message": "分潤已建立，可直接提領",
    }


# ==============================================================================
# 退貨退款收回分潤/廠商淨額
#
# 呼叫時機：ReturnRequest 的退款動作完成的當下（退貨審核 API，另外實作，
# 尚未包含在這次的修改範圍）。這支只負責「錢要怎麼收回」，不負責把
# return_request.status 改成 'refunded'——那是呼叫端的責任，順序上應該是
# 先呼叫這支確認錢收回成功，再把 ReturnRequest 狀態落定，避免狀態已經是
# refunded、但錢實際上沒收回成功的不一致。
# ==============================================================================

def _deduct_remuneration_form(earning, delta, results):
    """分潤被收回 delta 元時，同步調整它掛著的勞報單。"""
    # 這筆分潤如果已經掛在某張勞報單上，單上的金額也要跟著往下調，不然會變成
    # 跟 578 vs 559 那次同一種問題：單上寫的金額比錢包裡真的能撥款的還多。
    form = earning.remuneration_form
    if not form:
        return
    if form.status == 'approved':
        # 已核准的單等於 KOC 已經簽名送出的正式文件，不能默默改掉金額；
        # 錢包這邊已經正確扣款、不會多撥，這裡只標記起來讓財務人工覆核
        # （比照下面 Vendor 貨款「已撥款不直接改寫、列入人工覆核」的做法）。
        results['needs_manual_review'].append({
            'remuneration_form_id': form.form_id,
            'koc_id': form.koc_id,
            'reason': (
                f'分潤已因退貨收回 {delta} 元，但掛在已核准的勞報單（單號 '
                f'{form.form_id}，原金額 {form.amount}）上，金額未自動調整，'
                f'需人工確認是否要在下一期撥款扣抵'
            ),
        })
    else:
        form.amount = max(0, form.amount - delta)
        form.save(update_fields=['amount'])


def reverse_earning_and_vendor_income_for_return(return_request):
    """退款完成後收回 KOC 分潤，並依成本價調整平台應撥給 Vendor 的貨款。

    目前既有 Vendor/Admin 實際退款端仍以整張訂單全額退款為主；此函式不再碰 VendorWallet。
    已經撥款或已納入月結單的貨款不改原本的月結單，改建立扣回調整項，下期月結自動扣回。
    """
    order = return_request.order
    if not order:
        return {'success': False, 'message': '此退貨申請沒有關聯的訂單'}
    if return_request.refunded_amount is None:
        return {'success': False, 'message': 'refunded_amount 尚未填寫，無法執行退款帳務'}

    refunded_amount = Decimal(str(return_request.refunded_amount))
    total_amount = Decimal(str(order.total_amount))
    full_refund = refunded_amount == total_amount or return_request.order_item_id is None

    results = {
        'success': True,
        'refund_scope': 'full_order' if full_refund else 'partial_item',
        'earning_adjustment': None,
        'receivable_adjustments': [],
        'clawbacks': [],
        # 已核准的勞報單上的分潤被退貨收回時，金額不自動改，列在這裡給財務人工覆核
        'needs_manual_review': [],
    }

    earning = (Earnings.objects
               .select_related('kocmission__koc')
               .filter(order=order)
               .exclude(status='cancelled')
               .first())
    if earning and earning.kocmission and earning.kocmission.koc:
        wallet, _ = KocWallet.objects.get_or_create(koc=earning.kocmission.koc)
        # 階梯式分潤（commission_base 有值）：部分退款時同步扣掉計算基礎與件數，
        # 分潤金額用「剩下的基礎 × 目前分潤率」重算；舊資料維持按比例扣
        tiered = earning.commission_base is not None and earning.commission_rate is not None
        new_base = new_quantity = None
        if full_refund:
            delta = int(earning.amount)
        else:
            base = sum((Decimal(str(i.subtotal)) for i in OrderItem.objects.filter(order=order)), Decimal('0.00'))
            ratio = min(Decimal('1'), refunded_amount / base) if base > 0 else Decimal('0')
            if tiered:
                new_base = (Decimal(str(earning.commission_base)) * (Decimal('1') - ratio)).quantize(
                    Decimal('0.01'), rounding=ROUND_HALF_UP
                )
                new_quantity = earning.item_quantity or 0
                returned_item = return_request.order_item
                if returned_item and returned_item.product_id and earning.kocmission.application:
                    campaign = earning.kocmission.application.campaign
                    is_campaign_item = CampaignProduct.objects.filter(
                        campaign=campaign, product_id=returned_item.product_id
                    ).exists()
                    if is_campaign_item:
                        new_quantity = max(0, new_quantity - (return_request.quantity or returned_item.quantity or 0))
                delta = earning.amount - commission_amount_for(new_base, earning.commission_rate)
            else:
                delta = int((Decimal(str(earning.amount)) * ratio).quantize(Decimal('1'), rounding=ROUND_HALF_UP))

        if delta > 0:
            with transaction.atomic():
                wallet = KocWallet.objects.select_for_update().get(pk=wallet.pk)
                if earning.status == 'pending':
                    wallet.balance_frozen = max(0, wallet.balance_frozen - delta)
                elif earning.status == 'withdrawable':
                    wallet.balance_available = max(0, wallet.balance_available - delta)
                wallet.save(update_fields=['balance_frozen', 'balance_available', 'updated_at'])
                Transactions.objects.create(
                    koc_wallet=wallet,
                    type='return_deduction',
                    amount=-delta,
                    reference_type='return_request',
                    reference_id=str(return_request.return_id),
                )
                if full_refund or delta >= earning.amount:
                    earning.status = 'cancelled'
                    earning.cancelled_by_return_request = return_request
                    earning.save(update_fields=['status', 'cancelled_by_return_request'])
                else:
                    earning.amount = max(0, earning.amount - delta)
                    update_fields = ['amount']
                    if tiered:
                        earning.commission_base = new_base
                        earning.item_quantity = new_quantity
                        update_fields += ['commission_base', 'item_quantity']
                    earning.save(update_fields=update_fields)

                _deduct_remuneration_form(earning, delta, results)
            results['earning_adjustment'] = {'earnings_id': earning.earnings_id, 'deducted': delta, 'status': earning.status}

    # 同步調整「平台應撥 Vendor 的貨款」：單品項退貨扣「退貨件數 × 當時的成本價」。
    receivables = VendorReceivable.objects.filter(order=order).select_related('vendor')
    if return_request.order_item_id:
        receivables = receivables.filter(
            vendor_id=return_request.order_item.product.vendor_id
        )

    for receivable in receivables:
        confirmed_paid = Decimal(str(receivable.amount_paid))

        if confirmed_paid > 0 or receivable.payout_batch_id:
            # 已經撥款、或已經納入某張月結單：不回頭改那張月結單，
            # 改成建立「退貨扣回貨款」調整項，在下一張月結單自動扣回。
            if full_refund:
                clawback = Decimal(str(receivable.amount_due or 0))
            else:
                returned_item = return_request.order_item
                returned_qty = min(
                    return_request.quantity or returned_item.quantity or 0,
                    returned_item.quantity or 0,
                )
                clawback = Decimal(str(returned_item.unit_cost or 0)) * returned_qty
            if clawback > 0:
                adjustment = VendorPayoutAdjustment.objects.create(
                    vendor=receivable.vendor,
                    adjustment_type='return_clawback',
                    amount=clawback.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP),
                    return_request=return_request,
                    note=f'訂單 {order.order_id} 退貨，扣回已列入月結的貨款',
                )
                results['clawbacks'].append({
                    'vendor_id': receivable.vendor_id,
                    'adjustment_id': adjustment.adjustment_id,
                    'amount': str(adjustment.amount),
                })
            continue

        if full_refund:
            new_goods_amount = Decimal('0.00')
        elif receivable.status == 'cost_missing':
            # 還沒有成本價，貨款本來就還沒算；這筆退貨完成（status='refunded'）後，
            # recalculate_cost_missing_receivables 重算時會自動扣掉退款件數。
            continue
        else:
            returned_item = return_request.order_item
            returned_qty = min(
                return_request.quantity or returned_item.quantity or 0,
                returned_item.quantity or 0,
            )
            unit_cost = Decimal(str(returned_item.unit_cost or 0))
            new_goods_amount = max(
                Decimal('0.00'),
                Decimal(str(receivable.goods_amount)) - unit_cost * returned_qty
            )

        receivable.goods_amount = new_goods_amount
        receivable.amount_due = max(
            Decimal('0.00'),
            new_goods_amount
            + Decimal(str(receivable.shipping_amount or 0))
            + Decimal(str(receivable.adjustment_amount or 0))
        )
        receivable.status = (
            'refunded'
            if receivable.amount_due == 0
            else 'adjusted'
        )
        receivable.save(update_fields=[
            'goods_amount',
            'amount_due',
            'status',
            'updated_at',
        ])

        results['receivable_adjustments'].append({
            'vendor_id': receivable.vendor_id,
            'receivable_id': receivable.receivable_id,
            'goods_amount': str(receivable.goods_amount),
            'amount_due': str(receivable.amount_due),
            'status': receivable.status,
        })

    if full_refund:
        order.payment_status = 'refunded'
        order.save(update_fields=['payment_status'])

    close_missions_for_koc_return(return_request, results)
    return results


# ==============================================================================
# KOC 退貨終止任務
#
# 條款：KOC 申請任務要先買活動商品，用那筆訂單申請。KOC 把這筆訂單退貨的話，用它申請的
# 任務就終止，任務帶來的分潤（KOC 用優惠碼帶來的訂單分潤）全部不發。退貨期限本來就是
# 送達後 RETURN_REQUEST_WINDOW_DAYS 天，所以退得掉的一定是這段期間內申請的任務。
#
# 退款完成時才處理（由上面的 reverse_earning_and_vendor_income_for_return 呼叫）：
# 退貨被拒絕、或 KOC 自己取消退貨的話，任務不受影響。
# ==============================================================================

KOC_RETURN_REJECT_REASON = '已將申請任務時購買的商品退貨，依平台條款不能再接這個任務'


def close_missions_for_koc_return(return_request, results):
    order = return_request.order
    applications = Application.objects.filter(order=order, koc__user_id=order.user_id)
    # 單一品項退貨：只有退的是這個活動的商品才算
    if return_request.order_item_id:
        applications = applications.filter(
            campaign__campaign_products__product_id=return_request.order_item.product_id
        )

    results['closed_missions'] = []
    closed_missions = []
    for application in applications.select_related('campaign').distinct():
        if application.status == 'pending':
            application.status = 'rejected'
            application.reject_reason = KOC_RETURN_REJECT_REASON
            application.save(update_fields=['status', 'reject_reason'])

        missions = (
            KOCMissionNew.objects
            .select_related('koc__user', 'application__campaign__vendor')
            .filter(application=application)
        )
        for mission in missions:
            # 已經逾期或被平台終止的任務保留原本的結案原因；進行中或正常結案的改成退貨終止
            if mission.stage != 'completed' or not mission.end_reason:
                was_open = mission.stage != 'completed'
                mission.stage = 'completed'
                mission.end_reason = 'koc_returned'
                mission.save(update_fields=['stage', 'end_reason'])
                results['closed_missions'].append(mission.kocmission_id)
                if was_open:
                    closed_missions.append(mission)

            # 優惠碼停用後，之後才完成的訂單也不會再產生分潤（見 calculate_order_commission）
            CouponNew.objects.filter(kocmission=mission).update(status='inactive', deactivated_at=timezone.now())

            earnings = (
                Earnings.objects
                .select_related('remuneration_form')
                .filter(kocmission=mission)
                .exclude(status='cancelled')
            )
            for earning in earnings:
                _clawback_earning_for_koc_return(earning, mission, return_request, results)

    if closed_missions:
        def notify():
            for mission in closed_missions:
                _notify_mission_parties(
                    mission,
                    title='任務已因 KOC 退貨終止',
                    body=(
                        f'案件「{mission.application.campaign.name}」的 KOC 已將申請任務時購買的商品退貨，'
                        f'依平台條款，此任務已終止，任務分潤不予發放。'
                    ),
                )
        transaction.on_commit(notify)


def _clawback_earning_for_koc_return(earning, mission, return_request, results):
    if earning.status == 'transferred':
        # 已經轉帳出去的錢沒辦法自動收回，交給財務處理
        results['needs_manual_review'].append({
            'earnings_id': earning.earnings_id,
            'koc_id': mission.koc_id,
            'reason': (
                f'任務 {mission.kocmission_id} 因 KOC 退貨終止，但這筆分潤 {earning.amount} 元已經轉帳，'
                f'需人工向 KOC 追回或在下一期撥款扣抵'
            ),
        })
        return

    delta = int(earning.amount)
    if delta > 0 and mission.koc:
        wallet, _ = KocWallet.objects.select_for_update().get_or_create(koc=mission.koc)
        if earning.status == 'pending':
            wallet.balance_frozen = max(0, wallet.balance_frozen - delta)
        elif earning.status == 'withdrawable':
            wallet.balance_available = max(0, wallet.balance_available - delta)
        wallet.save(update_fields=['balance_frozen', 'balance_available', 'updated_at'])
        Transactions.objects.create(
            koc_wallet=wallet,
            type='return_deduction',
            amount=-delta,
            reference_type='return_request',
            reference_id=str(return_request.return_id),
        )
        _deduct_remuneration_form(earning, delta, results)

    earning.status = 'cancelled'
    earning.cancelled_by_return_request = return_request
    earning.save(update_fields=['status', 'cancelled_by_return_request'])
