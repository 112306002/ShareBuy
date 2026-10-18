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

from api.models import AdminAuditLogs, Admins, OrderItem, ReturnRequest, ShipmentInfo, Vendor, VendorPayoutAdjustment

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


# ── 綠界逆物流狀態代碼 ──
# 出自綠界官方「物流狀態代碼一覽表」（https://developers.ecpay.com.tw/logistics_status/，物流商會不定期新增）。
# 7-ELEVEN 退貨是消費者當寄件人、廠商當取件人的交貨便，所以「賣家已到門市寄件」= 消費者寄出、
# 「買家已到店取貨」= 廠商取件。只有這裡列的代碼代表商品真的寄出了，才把退貨改成「商品退回中」；
# 處理中的代碼不動，其他代碼（寄件逾期、取件失敗、遺失、訂單取消…）記成逆物流異常讓客服處理。
RETURN_SHIPPED_CODES = {
    'cvs': {
        '2030',  # 物流中心驗收成功
        '2041',  # 物流中心理貨中
        '2043',  # 門市指定時間不配送，後續配送中
        '2058',  # 天候不佳，後續配送中
        '2062',  # 包裹門市確認中
        '2067',  # 買家已到店取貨（廠商已取件）
        '2068',  # 賣家已到門市寄件（消費者已寄出）
        '2073',  # 包裹配達取件門市
        '2098',  # 包裹重新配達取件門市
    },
    'home': {
        '3001',  # 轉運中（即集貨，黑貓已收件）
        '3002', '3007', '3008', '3009',  # 配送時收件人不在、休息、地址問題、搬家（已在配送）
        '3003',  # 配完
        '3006',  # 配送中
        '3010', '3011', '3012', '3013', '3014', '3015',  # 轉寄、暫置／到所、營業所間轉運、空運
        '3118', '3119', '3120', '3121',  # 暫置營業所、預備配送中、轉交門市配達
        '5008',  # 退貨配完
    },
}
RETURN_PROCESSING_CODES = {'300', '310', '311', '325'}  # 訂單處理中／上傳物流中／退貨訂單處理中
# 退貨已經到廠商手上：從這時開始算廠商驗收期限
RETURN_DELIVERED_CODES = {
    'cvs': {'2067'},           # 買家已到店取貨（廠商已取件）
    'home': {'3003', '5008'},  # 配完／退貨配完
}
# 廠商收到退貨後要在幾個工作天內確認商品狀況（參考蝦皮：2 個工作天，逾期視為商品正常）
VENDOR_INSPECTION_BUSINESS_DAYS = 2


def inspection_deadline_from(delivered_at):
    """
    送達後第 N 個工作天的當天結束（台灣時間 23:59:59）。工作天只扣週六日，國定假日沒有扣
    （要扣的話得另外維護台灣假日表）。
    """
    from datetime import datetime, time, timedelta

    day = timezone.localtime(delivered_at).date()
    remaining = VENDOR_INSPECTION_BUSINESS_DAYS
    while remaining:
        day += timedelta(days=1)
        if day.weekday() < 5:
            remaining -= 1
    return timezone.make_aware(datetime.combine(day, time(23, 59, 59)))


def classify_return_logistics_status(return_method, code):
    """回傳 'shipped'（已寄出）、'processing'（綠界處理中）或 'problem'（要客服處理）。"""
    code = str(code or '').strip()
    if code in RETURN_SHIPPED_CODES.get(return_method or '', set()):
        return 'shipped'
    if code in RETURN_PROCESSING_CODES:
        return 'processing'
    return 'problem'


def apply_return_logistics_status(return_request, code, message=''):
    """
    記下綠界通知（或主動查詢）的逆物流狀態：
    - 已寄出：還在「已同意」的退貨改成「商品退回中」，清掉之前的異常
    - 處理中：只記錄
    - 其他：記成逆物流異常，客服工作台的「逆物流異常」會列出來
    以前收到任何通知都直接改成「商品退回中」，寄件失敗的通知也被當成已寄出。
    回傳分類結果。
    """
    code = str(code or '').strip()
    kind = classify_return_logistics_status(return_request.return_method, code)
    return_request.return_logistics_status = code[:10] or None
    return_request.return_logistics_status_msg = (message or '')[:200] or None
    return_request.return_logistics_status_at = timezone.now()
    update_fields = ['return_logistics_status', 'return_logistics_status_msg', 'return_logistics_status_at']
    if kind == 'shipped':
        if return_request.status == 'approved':
            return_request.status = 'returning'
            update_fields.append('status')
        if (
            code in RETURN_DELIVERED_CODES.get(return_request.return_method or '', set())
            and return_request.status == 'returning'
            and not return_request.vendor_inspection_deadline
        ):
            return_request.vendor_inspection_deadline = inspection_deadline_from(timezone.now())
            update_fields.append('vendor_inspection_deadline')
        if return_request.return_logistics_error:
            return_request.return_logistics_error = None
            update_fields.append('return_logistics_error')
    elif kind == 'problem' and return_request.status in ('approved', 'returning'):
        return_request.return_logistics_error = f'綠界物流通知 {code}：{message or "（沒有說明）"}'
        update_fields.append('return_logistics_error')
    return_request.save(update_fields=update_fields)
    return kind


def refresh_return_logistics_status(return_request):
    """
    主動向綠界查詢 7-ELEVEN 退貨交貨便目前的狀態並記錄（排程自動取消前確認用，
    避免消費者其實寄了、只是綠界通知沒送到）。宅配退貨沿用原訂單的物流編號，
    查到的是原本出貨的狀態，所以不查。回傳分類結果，查不到回傳 None。
    """
    from api.views.shipping import query_ecpay_logistics_status_raw

    if return_request.return_method != 'cvs' or not return_request.return_logistics_id:
        return None
    try:
        data = query_ecpay_logistics_status_raw(return_request.return_logistics_id)
    except Exception as error:
        logger.warning('查詢退貨交貨便狀態失敗（return=%s）：%s', return_request.return_id, error)
        return None
    code = data.get('LogisticsStatus')
    if not code:
        return None
    return apply_return_logistics_status(return_request, code, data.get('LogisticsStatusName') or '')


CANCELLABLE_STATUSES = ('requested', 'approved')


def cancel_return(return_id, cancelled_by, reason=''):
    """
    取消還沒寄出的退貨申請（status 還在 requested/approved）。
    - consumer：消費者改變主意、不退了
    - system：超過寄件期限沒寄出（expire_return_shipments 排程）
    取消後這筆不再算「處理中」，訂單的廠商貨款可以照常月結；鑑賞期內消費者也可以重新申請。
    已寄出（returning）之後就不能取消，避免商品在路上或已到廠商手上、申請卻不見了。
    """
    with transaction.atomic():
        return_request = (
            ReturnRequest.objects.select_for_update().select_related('order__user').get(return_id=return_id)
        )
        if return_request.status not in CANCELLABLE_STATUSES:
            raise ReturnFlowError(
                f'此退貨目前狀態是「{return_request.get_status_display()}」，商品已寄出或已在處理中，'
                '無法取消，請聯絡平台客服'
            )
        return_request.status = 'cancelled'
        return_request.cancelled_at = timezone.now()
        return_request.cancelled_by = cancelled_by
        return_request.cancel_reason = (reason or '').strip() or None
        update_fields = ['status', 'cancelled_at', 'cancelled_by', 'cancel_reason']
        if cancelled_by == 'system':
            return_request.return_ship_expired = True
            update_fields.append('return_ship_expired')
        return_request.save(update_fields=update_fields)

    vendor = return_vendor(return_request)
    if cancelled_by == 'system':
        _notify(
            return_request, vendor, '退貨申請已自動取消',
            f'您的退貨（訂單 {return_request.order_id}）超過寄件期限沒有寄出，申請已自動取消。'
            '如果還在退貨期限內，可以重新申請；有疑問請聯絡客服。',
            f'訂單 {return_request.order_id} 的退貨超過寄件期限沒有寄出，已自動取消，不需要再確認收貨。',
        )
    else:
        _notify_vendor_only(
            return_request, vendor, '消費者已取消退貨',
            f'訂單 {return_request.order_id} 的消費者已取消退貨申請，商品不會寄回，不需要確認收貨。',
        )
    return return_request


AUTO_ACCEPT_NOTE = '廠商超過驗收期限沒有回報，系統視為商品正常'


def auto_accept_overdue_inspection(return_id):
    """
    廠商超過驗收期限還沒確認收貨：系統視為「收到・商品正常」，直接退款給消費者
    （跟客服按「確認退款」走同一套 execute_refund：收回分潤、扣廠商貨款與手續費、綠界退刷、開折讓）。
    沒開綠界自動退款時會停在「待人工退款」，客服到綠界後台退完再回填。
    回傳 True 代表這次有處理（排程用）。
    """
    with transaction.atomic():
        return_request = ReturnRequest.objects.select_for_update().select_related('order__user').get(return_id=return_id)
        if (
            return_request.status != 'returning'
            or not return_request.vendor_inspection_deadline
            or return_request.vendor_inspection_deadline > timezone.now()
        ):
            return False
        return_request.status = 'received'
        return_request.returned_at = timezone.now()
        return_request.received_by = 'system'
        return_request.received_condition = 'ok'
        return_request.received_note = AUTO_ACCEPT_NOTE
        return_request.save(update_fields=[
            'status', 'returned_at', 'received_by', 'received_condition', 'received_note',
        ])
    _notify_vendor_only(
        return_request, return_vendor(return_request), '退貨已逾期自動驗收',
        f'訂單 {return_request.order_id} 的退貨超過驗收期限沒有回報，系統已視為商品正常並為消費者退款。',
    )
    try:
        execute_refund(return_id, admin=None)
    except ReturnFlowError as error:
        # 例如找不到所屬廠商：停在「已收到退貨」，客服工作台的「待確認退款」會列出來
        logger.warning('驗收逾期自動退款失敗（return=%s）：%s', return_id, error)
    return True


AUTO_CANCEL_CONFIRM_DAYS = 7


def can_confirm_after_auto_cancel(return_request):
    """
    逾期被系統自動取消，但廠商其實收到了退貨（例如黑貓已收件、綠界通知沒送到）：
    取消後 AUTO_CANCEL_CONFIRM_DAYS 天內、這張訂單也沒有其他處理中的退貨，廠商仍然可以確認收貨，
    退貨流程接著走。
    """
    from datetime import timedelta

    from api.views.constants import UNRESOLVED_RETURN_STATUSES

    if return_request.status != 'cancelled' or return_request.cancelled_by != 'system':
        return False
    if not return_request.cancelled_at or (
        return_request.cancelled_at < timezone.now() - timedelta(days=AUTO_CANCEL_CONFIRM_DAYS)
    ):
        return False
    return not ReturnRequest.objects.filter(
        order_id=return_request.order_id, status__in=UNRESOLVED_RETURN_STATUSES,
    ).exclude(pk=return_request.pk).exists()


def record_received(return_request, received_by, condition, note='', photo_urls=None):
    """確認收到退貨並回報商品狀況；宅配和 7-ELEVEN 都是直接回到廠商手上，由廠商回報。"""
    revived = return_request.status == 'cancelled'
    if return_request.status not in ('approved', 'returning') and not can_confirm_after_auto_cancel(return_request):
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
    if condition == 'problem':
        _notify_support_problem_report(return_request)
    if revived:
        # 消費者之前收到「逾期自動取消」的通知，這裡告訴他退貨其實有收到、會繼續處理
        _notify(
            return_request, None, '退貨已送達',
            f'您的退貨（訂單 {return_request.order_id}）廠商已收到，平台會繼續處理退款。',
        )
    return return_request


SUPPORT_NOTIFY_ROLES = ('support', 'super_admin')


def _notify_support_problem_report(return_request):
    """
    廠商回報商品有問題：寄信給平台客服（support／super_admin、沒停用、有信箱）。
    客服工作台也會多一張「廠商回報商品有問題」的卡片；寄信失敗只記 log，不影響廠商的回報。
    """
    from api.auth_tokens import is_admin_disabled
    from api.emails import send_return_problem_report_email
    from api.views.platform import normalize_admin_role

    recipients = [
        admin.email for admin in Admins.objects.exclude(email__isnull=True).exclude(email='')
        if normalize_admin_role(admin.role) in SUPPORT_NOTIFY_ROLES and not is_admin_disabled(admin)
    ]
    if not recipients:
        return
    try:
        send_return_problem_report_email(return_request, recipients)
    except Exception:
        logger.exception('寄送退貨問題通知給客服失敗（return=%s）', return_request.return_id)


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


def _notify_vendor_only(return_request, vendor, title, body_vendor):
    if not vendor:
        return
    try:
        from api.notifications import create_notification
        create_notification(
            vendor=vendor, category='return', title=title, body=body_vendor,
            reference_type='vendor_return', reference_id=str(return_request.return_id),
        )
    except Exception:
        logger.exception('退貨通知寄送失敗（return=%s）', return_request.return_id)


def _audit(admin, action_type, return_request, reason, vendor=None):
    if admin is None:
        # 系統自動處理（例如廠商驗收逾期自動退款），沒有操作的管理員，記在 log
        logger.info('系統自動處理退貨 %s：%s', action_type, reason)
        return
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

        # 帳務一做完就在同一個 transaction 裡離開 received：重複按「退款」或兩個客服同時按時，
        # 第二個請求會被上面的狀態檢查擋下，不會再收回一次分潤、扣一次貨款或再退刷一次。
        # 萬一下面呼叫綠界的途中程式中斷，這筆會停在「待人工退款」，客服到綠界後台確認後回填即可。
        return_request.status = 'refunding'
        return_request.refund_method = 'manual'
        return_request.refund_error = '退款帳務已完成，但沒有收到綠界退款結果，請到綠界後台確認是否已退款'
        return_request.admin = admin
        return_request.save(update_fields=['status', 'refund_method', 'refund_error', 'admin'])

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
    from payments.services import get_order_payment_status, record_payment_refund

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
        if payment and payment.status in PaymentTransaction.SETTLED_STATUSES and payment.status != PaymentTransaction.STATUS_REFUNDED:
            record_payment_refund(payment, return_request.refunded_amount)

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


# ── 退貨期限處理（寄件逾期自動取消、驗收逾期自動退款） ──
# 平台目前不設排程（Render Cron Job 要另外付費），改成廠商退貨頁、平台退貨頁、客服工作台、
# 消費者退貨列表被打開時順便處理，每個伺服器程序最多每 RETURN_DEADLINES_MIN_INTERVAL_SECONDS 秒一次。
# 之後要準時處理，再用排程跑 python manage.py expire_return_shipments 就好（同一套邏輯）。
RETURN_DEADLINES_MIN_INTERVAL_SECONDS = 10 * 60
# 每次最多處理幾筆：7-ELEVEN 退貨取消前要呼叫綠界查詢，一次太多會拖慢打開頁面的速度，剩下的下次再處理
RETURN_DEADLINES_BATCH_SIZE = 20
_last_return_deadlines_run_at = None


def run_return_deadlines(limit=RETURN_DEADLINES_BATCH_SIZE, log=None):
    """處理到期的退貨，回傳 {'cancelled': 筆數, 'shipped': 筆數, 'refunded': 筆數}。"""
    now = timezone.now()
    log = log or (lambda message: None)
    counts = {'cancelled': 0, 'shipped': 0, 'refunded': 0}

    overdue_shipping = ReturnRequest.objects.filter(
        return_ship_deadline__isnull=False, return_ship_deadline__lte=now, status='approved',
    ).order_by('return_ship_deadline')
    for return_request in overdue_shipping[:limit] if limit else overdue_shipping:
        # 消費者其實寄了、只是綠界通知沒送到：查到已寄出就改成退回中，不取消
        if refresh_return_logistics_status(return_request) == 'shipped':
            counts['shipped'] += 1
            log(f'  return_id={return_request.return_id} 綠界查詢已寄出，改成商品退回中、不取消')
            continue
        try:
            cancel_return(return_request.return_id, cancelled_by='system', reason='超過 7 天寄件期限未寄出，系統自動取消')
            counts['cancelled'] += 1
        except ReturnFlowError as error:
            # 處理的同時剛好收到寄件通知（已變成 returning），就不取消
            log(f'  略過 return_id={return_request.return_id}：{error}')

    overdue_inspection = ReturnRequest.objects.filter(
        status='returning', vendor_inspection_deadline__isnull=False, vendor_inspection_deadline__lte=now,
    ).order_by('vendor_inspection_deadline').values_list('return_id', flat=True)
    for return_id in list(overdue_inspection[:limit] if limit else overdue_inspection):
        if auto_accept_overdue_inspection(return_id):
            counts['refunded'] += 1
    return counts


def maybe_run_return_deadlines():
    """節流版：距離上次處理不到 RETURN_DEADLINES_MIN_INTERVAL_SECONDS 秒就跳過；出錯只記 log，不影響頁面。"""
    import sys
    import time

    global _last_return_deadlines_run_at
    # 跑測試時不節流，測試才看得到結果（跟 consumer.sync_auto_completed_orders 一樣）
    throttled = 'test' not in sys.argv[1:2]
    now = time.monotonic()
    if throttled and _last_return_deadlines_run_at is not None and (
        now - _last_return_deadlines_run_at < RETURN_DEADLINES_MIN_INTERVAL_SECONDS
    ):
        return None
    _last_return_deadlines_run_at = now
    try:
        return run_return_deadlines()
    except Exception:
        logger.exception('處理到期退貨失敗')
        return None
