"""
平台處理退貨（平台買進再賣：消費者是跟平台買的，退貨退款由平台負責；商品在廠商那裡）。

流程：
1. 消費者申請：鑑賞期內、商品可退貨就自動通過（不符合的在申請時就擋下），
   同時建立逆物流（start_return_logistics）：
   - 宅配訂單（HOME/TCAT）：黑貓到府收件，直接寄回廠商倉庫 → 廠商確認收貨
   - 7-ELEVEN 訂單：開一張交貨便，消費者到 ibon 寄到廠商選的退貨門市 → 廠商取件後確認收貨
2. 收到退貨的人回報商品狀況（record_received）：正常／有問題＋說明。
3. 平台客服確認後退款（execute_refund）：
   a. 帳務：收回 KOC 分潤、扣廠商貨款（還沒撥款直接扣；已撥款或已列入月結單就下期扣回）
   b. 手續費：退貨運費、金流手續費記成廠商貨款的扣款，月結時開手續費發票給廠商
   c. 退款：綠界退刷（自動退款開關打開時）；否則標成「待人工退款」，客服到綠界後台退完再回填
   d. 銷售發票開折讓
4. 商品有問題時，客服也可以拒絕退款（reject_return），商品由平台／廠商另行寄回給消費者。
"""
import logging
from decimal import Decimal, ROUND_HALF_UP

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from api.models import AdminAuditLogs, OrderItem, ReturnRequest, ShipmentInfo, Vendor, VendorPayoutAdjustment

logger = logging.getLogger(__name__)


class ReturnFlowError(ValueError):
    """流程檢查不通過；訊息可以直接顯示給使用者。"""


def return_shipment(return_request):
    return ShipmentInfo.objects.filter(order=return_request.order).first()


def expected_return_method(return_request):
    """依原訂單的運送方式決定退貨怎麼寄：宅配寄回廠商倉庫、7-ELEVEN 寄到廠商的退貨門市。"""
    shipment = return_shipment(return_request)
    if not shipment:
        return None
    if shipment.logistics_type == 'HOME':
        return 'home'
    if shipment.logistics_type == 'CVS' and shipment.logistics_sub_type == 'UNIMARTC2C':
        return 'cvs'
    return None


def return_vendor(return_request):
    """這筆退貨屬於哪個廠商（整張退貨只支援單一廠商訂單；單品項退貨就是那個商品的廠商）。"""
    if return_request.order_item_id:
        item = return_request.order_item
        return Vendor.objects.filter(vendor_id=item.product.vendor_id).first() if item.product else None
    vendor_ids = set(
        OrderItem.objects.filter(order=return_request.order).values_list('product__vendor_id', flat=True)
    )
    if len(vendor_ids) != 1:
        return None
    return Vendor.objects.filter(vendor_id=next(iter(vendor_ids))).first()


def start_return_logistics(return_request):
    """
    建立逆物流並記下寄回方式。失敗不丟例外：退貨申請本身仍成立，
    錯誤記在 return_logistics_error，平台客服可以重試（retry 時再呼叫一次）。
    """
    from api.views.shipping import create_ecpay_return_c2c_order, create_ecpay_return_home_order

    method = expected_return_method(return_request)
    return_request.return_method = method
    try:
        if method == 'home':
            info = create_ecpay_return_home_order(return_request)
        elif method == 'cvs':
            info = create_ecpay_return_c2c_order(return_request)
        else:
            raise ValueError('這張訂單的運送方式不支援自動退貨，請聯絡平台客服')
        return_request.return_logistics_error = None
    except Exception as error:
        logger.warning('建立逆物流失敗（return=%s）：%s', return_request.return_id, error)
        info = None
        return_request.return_logistics_error = str(error)
    return_request.save(update_fields=['return_method', 'return_logistics_error'])
    return info


def record_received(return_request, received_by, condition, note='', photo_urls=None):
    """確認收到退貨並回報商品狀況；宅配和 7-ELEVEN 都是直接回到廠商手上，由廠商回報。"""
    if return_request.status not in ('approved', 'returning'):
        raise ReturnFlowError(f'此退貨目前狀態是「{return_request.get_status_display()}」，不能確認收貨')
    if received_by != 'vendor':
        raise ReturnFlowError('退貨商品直接寄回廠商，請由廠商確認收貨')
    if condition not in ('ok', 'problem'):
        raise ReturnFlowError('請選擇商品狀況：正常或有問題')
    if condition == 'problem' and not (note or '').strip():
        raise ReturnFlowError('商品有問題時請說明狀況，平台客服會依說明判斷')

    return_request.status = 'received'
    return_request.returned_at = timezone.now()
    return_request.received_by = received_by
    return_request.received_condition = condition
    return_request.received_note = (note or '').strip()
    return_request.received_photo_urls = list(photo_urls or [])[:5]
    return_request.save(update_fields=[
        'status', 'returned_at', 'received_by', 'received_condition', 'received_note', 'received_photo_urls',
    ])
    return return_request


def _fee_amount(value):
    return Decimal(str(value)).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)


def apply_return_fees(return_request, vendor):
    """退貨期間的運費與金流手續費，記成廠商貨款的扣款（月結時扣、並開手續費發票）。"""
    shipping_fee = (
        settings.RETURN_SHIPPING_FEE_HOME if return_request.return_method == 'home'
        else settings.RETURN_SHIPPING_FEE_CVS
    )
    payment_fee = (
        Decimal(str(return_request.refunded_amount or 0))
        * Decimal(str(settings.CREDIT_CARD_FEE_RATE_PERCENT)) / Decimal('100')
    )
    created = []
    for fee_type, amount, note in (
        ('return_shipping_fee', shipping_fee, '退貨物流運費'),
        ('payment_fee', payment_fee, f'退款金流手續費（{settings.CREDIT_CARD_FEE_RATE_PERCENT}%）'),
    ):
        amount = _fee_amount(amount)
        if amount > 0:
            created.append(VendorPayoutAdjustment.objects.create(
                vendor=vendor,
                adjustment_type=fee_type,
                amount=amount,
                return_request=return_request,
                note=f'{note}：訂單 {return_request.order_id}',
            ))
    return created


def _notify(return_request, vendor, title, body_consumer, body_vendor=None):
    try:
        from api.notifications import create_notification
        create_notification(
            user=return_request.order.user, category='return', title=title, body=body_consumer,
            reference_type='return_request', reference_id=str(return_request.return_id),
        )
        if vendor and body_vendor:
            create_notification(
                vendor=vendor, category='return', title=title, body=body_vendor,
                reference_type='vendor_return', reference_id=str(return_request.return_id),
            )
    except Exception:
        logger.exception('退貨通知寄送失敗（return=%s）', return_request.return_id)


def _audit(admin, action_type, return_request, reason, vendor=None):
    AdminAuditLogs.objects.create(
        admin_id=admin, action_type=action_type, vendor=vendor,
        tasks_id=str(return_request.return_id), action_reason=reason,
    )


def execute_refund(return_id, admin):
    """平台客服確認退款。回傳更新後的 ReturnRequest 與退款結果說明。"""
    from api.invoicing import issue_return_allowance
    from api.views.platform import reverse_earning_and_vendor_income_for_return
    from payments.services import get_order_payment_status, refund_payment

    with transaction.atomic():
        return_request = (
            ReturnRequest.objects.select_for_update()
            .select_related('order__user', 'order_item__product')
            .get(return_id=return_id)
        )
        if return_request.status != 'received':
            raise ReturnFlowError('退貨商品還沒確認收到，不能退款')
        vendor = return_vendor(return_request)
        if not vendor:
            raise ReturnFlowError('找不到這筆退貨所屬的廠商（整張退貨只支援單一廠商訂單）')

        return_request.refunded_amount = return_request.requested_amount
        return_request.save(update_fields=['refunded_amount'])

        reversal = reverse_earning_and_vendor_income_for_return(return_request)
        if not reversal.get('success'):
            raise ReturnFlowError(reversal.get('message') or '退款帳務處理失敗')
        apply_return_fees(return_request, vendor)

    # 帳務已經定案，接著真的退錢給消費者（呼叫綠界，不放在 transaction 裡）
    payment = get_order_payment_status(return_request.order)
    result, message = refund_payment(payment, return_request.refunded_amount)
    now = timezone.now()
    if result == 'refunded':
        return_request.status = 'refunded'
        return_request.refunded_at = now
        return_request.refund_method = 'auto'
        return_request.refund_error = None
        issue_return_allowance(return_request)
    else:
        return_request.status = 'refunding'
        return_request.refund_method = 'manual'
        return_request.refund_error = message
        if payment and result == 'manual':
            from payments.services import mark_payment_refund_pending
            mark_payment_refund_pending(payment)
    return_request.admin = admin
    return_request.save(update_fields=[
        'status', 'refunded_at', 'refund_method', 'refund_error', 'admin',
        'invoice_allowance_no', 'invoice_allowance_error',
    ])

    _audit(
        admin, 'return_refund', return_request,
        f'退貨 {return_request.return_id} 退款 NT$ {return_request.refunded_amount}'
        + ('（綠界退刷完成）' if result == 'refunded' else '（待人工退款）'),
        vendor=vendor,
    )
    if result == 'refunded':
        _notify(
            return_request, vendor, '退款已完成',
            f'您的退貨（訂單 {return_request.order_id}）已退款 NT$ {return_request.refunded_amount}，會退回原信用卡。',
            f'訂單 {return_request.order_id} 的退貨已完成退款，對應貨款與手續費會在月結時調整。',
        )
    return return_request, message


def mark_refunded_manually(return_id, admin, ecpay_refund_trade_no):
    """客服到綠界廠商後台人工退款後，回填退款單號完成退貨。"""
    from api.invoicing import issue_return_allowance
    from payments.models import PaymentTransaction
    from payments.services import get_order_payment_status

    ecpay_refund_trade_no = (ecpay_refund_trade_no or '').strip()
    if not ecpay_refund_trade_no:
        raise ReturnFlowError('請填寫綠界退款單號（或退刷的交易識別碼）')
    with transaction.atomic():
        return_request = (
            ReturnRequest.objects.select_for_update().select_related('order__user').get(return_id=return_id)
        )
        if return_request.status != 'refunding':
            raise ReturnFlowError('這筆退貨不是「待人工退款」狀態')
        return_request.status = 'refunded'
        return_request.refunded_at = timezone.now()
        return_request.ecpay_refund_trade_no = ecpay_refund_trade_no[:50]
        return_request.refund_error = None
        issue_return_allowance(return_request)
        return_request.save(update_fields=[
            'status', 'refunded_at', 'ecpay_refund_trade_no', 'refund_error',
            'invoice_allowance_no', 'invoice_allowance_error',
        ])
        payment = get_order_payment_status(return_request.order)
        if payment and payment.status == PaymentTransaction.STATUS_REFUND_PENDING:
            payment.status = PaymentTransaction.STATUS_REFUNDED
            payment.save(update_fields=['status', 'updated_at'])

    vendor = return_vendor(return_request)
    _audit(admin, 'return_manual_refunded', return_request,
           f'退貨 {return_request.return_id} 已人工退款，綠界單號 {ecpay_refund_trade_no}', vendor=vendor)
    _notify(
        return_request, vendor, '退款已完成',
        f'您的退貨（訂單 {return_request.order_id}）已退款 NT$ {return_request.refunded_amount}，會退回原信用卡。',
    )
    return return_request


def reject_return(return_id, admin, note):
    """商品有問題（例如人為損壞、缺件）不予退款；商品另行寄回給消費者。"""
    note = (note or '').strip()
    if not note:
        raise ReturnFlowError('請填寫不予退款的原因，會通知消費者')
    with transaction.atomic():
        return_request = ReturnRequest.objects.select_for_update().select_related('order__user').get(return_id=return_id)
        if return_request.status not in ('received',):
            raise ReturnFlowError('只有已收到退貨、還沒退款的申請可以拒絕退款')
        return_request.status = 'rejected'
        return_request.rejected_at = timezone.now()
        return_request.admin = admin
        return_request.admin_note = note
        return_request.save(update_fields=['status', 'rejected_at', 'admin', 'admin_note'])

    vendor = return_vendor(return_request)
    _audit(admin, 'return_reject', return_request, f'退貨 {return_request.return_id} 不予退款：{note}', vendor=vendor)
    _notify(
        return_request, vendor, '退貨未通過',
        f'您的退貨（訂單 {return_request.order_id}）經檢查不予退款：{note}。商品會寄回給您，有疑問請聯絡客服。',
        f'訂單 {return_request.order_id} 的退貨經平台判定不予退款，請將商品寄回給消費者。',
    )
    return return_request
