"""
買家超商包裹未取貨的紀錄與限制。

規則（以最後一筆未取紀錄的不成立日為準）：
- 貨到付款：最後一筆往前 60 天內（含）累積 2 次以上未取 → 暫停貨到付款，最後一筆起 30 天後自動恢復
  （貨到付款功能還沒上線，先把規則與檢查寫好，結帳加入貨到付款時呼叫 ensure_cod_allowed）
- 已付款（刷卡）：比貨到付款寬鬆，最後一筆往前 180 天內累積 3 次以上 → 暫停超商取貨 30 天，
  仍可選宅配、照常購物

未取貨的來源：綠界貨態通知／查詢回報「消費者逾期未取，退回物流中心」（UNCLAIMED_LOGISTICS_CODES），
見 shipping.apply_shipment_logistics_status。
"""
from datetime import timedelta
from decimal import ROUND_HALF_UP, Decimal

from django.utils import timezone

from api.models import UnclaimedPackage

# 綠界物流狀態代碼：7-ELEVEN 消費者七天未取，包裹退回物流中心
UNCLAIMED_LOGISTICS_CODES = {'2074'}

COD_WINDOW_DAYS = 60
COD_THRESHOLD = 2
PREPAID_WINDOW_DAYS = 180
PREPAID_THRESHOLD = 3
RESTRICTION_DAYS = 30


def order_payment_method(order):
    """這張訂單是貨到付款還是已付款。貨到付款上線後 Order 會有 payment_method='cod'，現在都是刷卡。"""
    return 'cod' if getattr(order, 'payment_method', None) == 'cod' else 'prepaid'


def record_unclaimed(order, source='logistics', logistics_code='', when=None):
    """
    記一筆未取貨（同一張訂單只記一次）。回傳 (紀錄, 是不是新記的)。
    新記的話通知買家，讓買家知道累積下去會被限制。
    """
    record, created = UnclaimedPackage.objects.get_or_create(
        order=order,
        defaults={
            'user_id': order.user_id,
            'payment_method': order_payment_method(order),
            'unclaimed_at': when or timezone.now(),
            'source': source,
            'logistics_code': str(logistics_code or '')[:10],
        },
    )
    if created and order.user_id:
        _notify_buyer(order, record)
    return record, created


def _restriction(user_id, payment_method, window_days, threshold, now):
    records = list(
        UnclaimedPackage.objects
        .filter(user_id=user_id, payment_method=payment_method)
        .order_by('-unclaimed_at')
        .values_list('unclaimed_at', flat=True)
    )
    if not records:
        return {'restricted': False, 'until': None, 'count': 0}
    last = records[0]
    count = sum(1 for moment in records if moment >= last - timedelta(days=window_days))
    until = last + timedelta(days=RESTRICTION_DAYS)
    restricted = count >= threshold and now < until
    return {'restricted': restricted, 'until': until if restricted else None, 'count': count}


def buyer_restrictions(user_id, now=None):
    """
    回傳 {'cod': {...}, 'cvs_pickup': {...}}，每項是 {'restricted', 'until', 'count'}：
    cod 是貨到付款、cvs_pickup 是（刷卡）超商取貨。
    """
    now = now or timezone.now()
    if not user_id:
        empty = {'restricted': False, 'until': None, 'count': 0}
        return {'cod': dict(empty), 'cvs_pickup': dict(empty)}
    return {
        'cod': _restriction(user_id, 'cod', COD_WINDOW_DAYS, COD_THRESHOLD, now),
        'cvs_pickup': _restriction(user_id, 'prepaid', PREPAID_WINDOW_DAYS, PREPAID_THRESHOLD, now),
    }


def _until_text(until):
    return timezone.localtime(until).strftime('%Y/%m/%d')


def cvs_pickup_block_message(user_id):
    """暫停超商取貨中回傳要顯示的原因，沒被限制回傳 None。"""
    restriction = buyer_restrictions(user_id)['cvs_pickup']
    if not restriction['restricted']:
        return None
    return (
        f'您近 {PREPAID_WINDOW_DAYS} 天內有 {restriction["count"]} 筆超商包裹未取貨，'
        f'超商取貨暫停使用至 {_until_text(restriction["until"])}，期間請改選宅配。'
    )


def cod_block_message(user_id):
    """暫停貨到付款中回傳要顯示的原因，沒被限制回傳 None（貨到付款上線後結帳時檢查）。"""
    restriction = buyer_restrictions(user_id)['cod']
    if not restriction['restricted']:
        return None
    return (
        f'您近 {COD_WINDOW_DAYS} 天內有 {restriction["count"]} 筆貨到付款包裹未領取，'
        f'貨到付款暫停使用至 {_until_text(restriction["until"])}，期間請改用線上付款。'
    )


def _notify_buyer(order, record):
    from api.notifications import create_notification

    restrictions = buyer_restrictions(order.user_id)
    if record.payment_method == 'cod':
        restriction, window, threshold, feature = restrictions['cod'], COD_WINDOW_DAYS, COD_THRESHOLD, '貨到付款'
    else:
        restriction, window, threshold, feature = (
            restrictions['cvs_pickup'], PREPAID_WINDOW_DAYS, PREPAID_THRESHOLD, '超商取貨'
        )
    if restriction['restricted']:
        tail = f'因累積未取貨，{feature}暫停使用至 {_until_text(restriction["until"])}。'
    else:
        tail = f'{window} 天內累積 {threshold} 次未取貨，將暫停{feature} {RESTRICTION_DAYS} 天。'
    create_notification(
        user=order.user,
        category='order',
        title='超商包裹逾期未取',
        body=f'您的訂單包裹已逾期未取，退回物流中心。{tail}',
        reference_type='order',
        reference_id=order.order_id,
    )


# ==============================================================================
# 平台客服操作：手動登記／刪除未取紀錄、已付款訂單退款
# ==============================================================================

class UnclaimedFlowError(ValueError):
    """流程檢查不通過；訊息可以直接顯示給客服。"""


def _audit(admin, action_type, record, reason, vendor=None):
    from api.models import AdminAuditLogs

    if admin is None:
        return
    AdminAuditLogs.objects.create(
        admin_id=admin, action_type=action_type, vendor=vendor,
        tasks_id=str(record.order_id), action_reason=reason,
    )


def return_shipping_fee(order):
    """包裹退回廠商的運費：超商依超商退回運費、宅配依黑貓的退回運費（設定見 settings.RETURN_SHIPPING_FEE_*）。"""
    from django.conf import settings

    from api.models import ShipmentInfo

    shipment = ShipmentInfo.objects.filter(order=order).first()
    fee = settings.RETURN_SHIPPING_FEE_HOME if shipment and shipment.logistics_type == 'HOME' else settings.RETURN_SHIPPING_FEE_CVS
    return Decimal(str(fee))


def order_vendor(order):
    """訂單的廠商；一張訂單有多家廠商時回 None（未取退款只支援單一廠商訂單）。"""
    from api.models import OrderItem, Vendor

    vendor_ids = set(OrderItem.objects.filter(order=order).values_list('product__vendor_id', flat=True))
    vendor_ids.discard(None)
    if len(vendor_ids) != 1:
        return None
    return Vendor.objects.filter(vendor_id=next(iter(vendor_ids))).first()


def add_manual_record(order_id, admin, note='', when=None):
    """客服手動登記一筆未取（綠界沒回報、或線下得知的情況）。"""
    from api.models import Order

    note = (note or '').strip()
    if not note:
        raise UnclaimedFlowError('請填寫登記原因')
    order = Order.objects.select_related('user').filter(order_id=order_id).first()
    if not order:
        raise UnclaimedFlowError('找不到這張訂單')
    if UnclaimedPackage.objects.filter(order=order).exists():
        raise UnclaimedFlowError('這張訂單已經有未取紀錄')
    record, _created = record_unclaimed(order, source='admin', when=when)
    record.note = note[:2000]
    record.recorded_by = admin
    record.save(update_fields=['note', 'recorded_by'])
    _audit(admin, 'unclaimed_record_add', record, f'手動登記訂單 {order.order_id} 逾期未取：{note}')
    return record


def delete_record(record_id, admin, reason):
    """刪除登記錯誤的未取紀錄（例如買家其實有取貨），限制會跟著重新計算。已經退款的不能刪。"""
    reason = (reason or '').strip()
    if not reason:
        raise UnclaimedFlowError('請填寫刪除原因')
    record = UnclaimedPackage.objects.filter(record_id=record_id).first()
    if not record:
        raise UnclaimedFlowError('找不到這筆未取紀錄')
    if record.refund_status != 'none':
        raise UnclaimedFlowError('這筆訂單已經退款，不能刪除未取紀錄')
    _audit(admin, 'unclaimed_record_delete', record, f'刪除訂單 {record.order_id} 的未取紀錄：{reason}')
    record.delete()


def refund_unclaimed(record_id, admin):
    """
    已付款（刷卡）的未取訂單退款：
    - 買家退款＝訂單金額－去程運費（買家沒取貨，運費不退）
    - 包裹退回廠商的運費、退款的金流手續費都由廠商負擔，記成廠商貨款扣款
      （同退貨的運費與手續費，月結時扣並開手續費發票）
    - 訂單改成取消：未取的訂單從沒送達、不會完成，本來就沒有 KOC 分潤與廠商貨款，取消後也不會再產生
    - 綠界退刷（自動退款開關打開時）；否則標成「待人工退款」，客服到綠界後台退完再回填單號
    回傳 (紀錄, 結果說明)。
    """
    from django.conf import settings
    from django.db import transaction

    from api.models import Order, VendorPayoutAdjustment
    from payments.services import get_order_payment_status, mark_payment_refund_pending, refund_payment

    with transaction.atomic():
        record = UnclaimedPackage.objects.select_for_update().get(record_id=record_id)
        if record.payment_method != 'prepaid':
            raise UnclaimedFlowError('貨到付款訂單沒有收款，不需要退款')
        if record.refund_status != 'none':
            raise UnclaimedFlowError('這筆訂單已經處理過退款')
        order = Order.objects.select_for_update().select_related('user').get(order_id=record.order_id)
        payment = get_order_payment_status(order)
        if order.payment_status != 'paid' and not (payment and payment.status == 'paid'):
            raise UnclaimedFlowError('這張訂單沒有付款成功的紀錄，不能退款')
        vendor = order_vendor(order)
        if not vendor:
            raise UnclaimedFlowError('找不到這張訂單的廠商（未取退款只支援單一廠商訂單），請人工處理')

        shipping_fee = Decimal(str(order.shipping_fee or 0))
        refund_amount = max(Decimal('0.00'), Decimal(str(order.total_amount)) - shipping_fee)
        fee_rate = Decimal(str(settings.CREDIT_CARD_FEE_RATE_PERCENT))
        for fee_type, amount, note in (
            ('return_shipping_fee', return_shipping_fee(order), '買家逾期未取、包裹退回運費'),
            ('payment_fee', refund_amount * fee_rate / Decimal('100'),
             f'逾期未取退款金流手續費（{settings.CREDIT_CARD_FEE_RATE_PERCENT}%）'),
        ):
            amount = amount.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
            if amount > 0:
                VendorPayoutAdjustment.objects.create(
                    vendor=vendor,
                    adjustment_type=fee_type,
                    amount=amount,
                    unclaimed_package=record,
                    note=f'{note}：訂單 {order.order_id}',
                )

        order.order_status = 'cancelled'
        order.shipping_status = 'cancelled'
        order.cancel_reason = '買家逾期未取貨'
        order.save(update_fields=['order_status', 'shipping_status', 'cancel_reason'])

        # 帳務定案就先離開「未退款」，重複按或兩個客服同時按時第二次會被擋下；
        # 萬一下面呼叫綠界途中中斷，這筆會停在「待人工退款」，客服到綠界後台確認後回填即可
        record.refund_amount = refund_amount
        record.shipping_fee_deducted = shipping_fee
        record.refund_status = 'refunding'
        record.refund_method = 'manual'
        record.refund_error = '退款帳務已完成，但沒有收到綠界退款結果，請到綠界後台確認是否已退款'
        record.refunded_by = admin
        record.save(update_fields=[
            'refund_amount', 'shipping_fee_deducted', 'refund_status', 'refund_method', 'refund_error', 'refunded_by',
        ])

    if refund_amount <= 0:
        result, message = 'refunded', '扣除運費後沒有需要退的金額'
    else:
        result, message = refund_payment(payment, refund_amount)

    if result == 'refunded':
        record.refund_status = 'refunded'
        record.refunded_at = timezone.now()
        record.refund_method = 'auto' if refund_amount > 0 else 'none'
        record.refund_error = ''
        _issue_allowance(record, order)
    else:
        record.refund_error = message
        if payment and result == 'manual':
            mark_payment_refund_pending(payment)
    record.save(update_fields=[
        'refund_status', 'refunded_at', 'refund_method', 'refund_error',
        'invoice_allowance_no', 'invoice_allowance_error',
    ])

    _audit(
        admin, 'unclaimed_refund', record,
        f'未取貨退款 NT$ {refund_amount}'
        # 消費者不付運費之後新訂單的運費是 0，只有以前收過運費的舊訂單才有扣
        + (f'（扣去程運費 NT$ {shipping_fee}）' if shipping_fee else '')
        + ('，綠界退刷完成' if result == 'refunded' else '，待人工退款'),
        vendor=vendor,
    )
    if result == 'refunded':
        _notify_refunded(record, order, vendor)
    return record, message


def mark_refunded_manually(record_id, admin, ecpay_refund_trade_no):
    """客服到綠界廠商後台人工退款後，回填退款單號完成。"""
    from django.db import transaction

    from api.models import Order
    from payments.models import PaymentTransaction
    from payments.services import get_order_payment_status, record_payment_refund

    ecpay_refund_trade_no = (ecpay_refund_trade_no or '').strip()
    if not ecpay_refund_trade_no:
        raise UnclaimedFlowError('請填寫綠界退款單號（或退刷的交易識別碼）')
    with transaction.atomic():
        record = UnclaimedPackage.objects.select_for_update().get(record_id=record_id)
        if record.refund_status != 'refunding':
            raise UnclaimedFlowError('這筆不是「待人工退款」狀態')
        order = Order.objects.select_related('user').get(order_id=record.order_id)
        record.refund_status = 'refunded'
        record.refunded_at = timezone.now()
        record.ecpay_refund_trade_no = ecpay_refund_trade_no[:50]
        record.refund_error = ''
        _issue_allowance(record, order)
        record.save(update_fields=[
            'refund_status', 'refunded_at', 'ecpay_refund_trade_no', 'refund_error',
            'invoice_allowance_no', 'invoice_allowance_error',
        ])
        payment = get_order_payment_status(order)
        if payment and payment.status in PaymentTransaction.SETTLED_STATUSES and payment.status != PaymentTransaction.STATUS_REFUNDED:
            record_payment_refund(payment, record.refund_amount)

    _audit(admin, 'unclaimed_manual_refunded', record,
           f'未取貨人工退款完成，綠界單號 {ecpay_refund_trade_no}', vendor=order_vendor(order))
    _notify_refunded(record, order, order_vendor(order))
    return record


def _issue_allowance(record, order):
    """對原銷售發票開折讓（退款金額）；原發票沒開成功就跳過並記原因。呼叫端負責 save。"""
    from api import ecpay_invoice

    if record.invoice_allowance_no or not record.refund_amount:
        return
    if order.invoice_status != 'issued' or not order.invoice_number or not order.invoice_date:
        record.invoice_allowance_error = '原訂單沒有平台開立的銷售發票，無法開折讓'
        return
    ok, data, message = ecpay_invoice.issue_b2c_allowance(order, record.refund_amount, item_name='逾期未取貨退款')
    if ok:
        record.invoice_allowance_no = data.get('IA_Allow_No') or ''
        record.invoice_allowance_error = ''
    else:
        record.invoice_allowance_error = message or '折讓開立失敗'


def _notify_refunded(record, order, vendor):
    from api.notifications import create_notification

    try:
        if order.user_id:
            create_notification(
                user=order.user, category='order', title='逾期未取訂單已退款',
                body=(
                    f'您逾期未取的訂單已退款 NT$ {record.refund_amount:,.0f}'
                    + (f'（已扣除運費 NT$ {record.shipping_fee_deducted:,.0f}）' if record.shipping_fee_deducted else '')
                    + '，會退回原信用卡。'
                ),
                reference_type='order', reference_id=order.order_id,
            )
        if vendor:
            create_notification(
                vendor=vendor, category='order', title='買家逾期未取，訂單已取消',
                body=f'訂單 {order.order_id} 買家逾期未取，包裹退回貴公司，退回運費與退款金流手續費會在月結時從貨款扣除。',
                reference_type='order', reference_id=order.order_id,
            )
    except Exception:
        import logging
        logging.getLogger(__name__).exception('未取貨退款通知寄送失敗（order=%s）', order.order_id)


def serialize_record(record):
    order = record.order
    user = order.user if order else None
    return {
        'record_id': record.record_id,
        'order_id': str(record.order_id),
        'buyer_name': ((user.display_name or user.name) if user else '') or '',
        'buyer_email': user.email if user else '',
        'buyer_phone': user.phone if user else '',
        'payment_method': record.payment_method,
        'unclaimed_at': record.unclaimed_at,
        'source': record.source,
        'logistics_code': record.logistics_code,
        'note': record.note,
        'recorded_by': record.recorded_by.name if record.recorded_by else '',
        'order_total': float(order.total_amount) if order else None,
        'order_shipping_fee': float(order.shipping_fee or 0) if order else None,
        'refund_status': record.refund_status,
        'refund_amount': float(record.refund_amount) if record.refund_amount is not None else None,
        'shipping_fee_deducted': (
            float(record.shipping_fee_deducted) if record.shipping_fee_deducted is not None else None
        ),
        'refund_method': record.refund_method,
        'refund_error': record.refund_error,
        'ecpay_refund_trade_no': record.ecpay_refund_trade_no,
        'refunded_at': record.refunded_at,
        'invoice_allowance_no': record.invoice_allowance_no,
        'invoice_allowance_error': record.invoice_allowance_error,
        'created_at': record.created_at,
    }
