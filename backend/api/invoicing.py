"""
平台的兩種發票（綠界 API 見 api/ecpay_invoice.py）：

1. 銷售發票（B2C）：消費者付款成功後由平台開立（issue_order_sales_invoice），
   退款時對原發票開折讓（issue_return_allowance）。
2. 手續費發票（B2B）：產生貨款月結單時，把這期扣的退貨運費／金流手續費合計，開給廠商
   （issue_batch_fee_invoice）。

開發票失敗不影響付款、退款或月結本身：失敗會記在狀態欄位，客服／財務可以在平台端重開。
"""
import logging
from decimal import Decimal

from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from api import ecpay_invoice
from api.models import Order, VendorFeeInvoice, VendorPayoutAdjustment

logger = logging.getLogger(__name__)


def issue_order_sales_invoice(order_id):
    """開銷售發票；已經開過就不重開。回傳 (success, message)。"""
    with transaction.atomic():
        order = Order.objects.select_for_update().select_related('user').get(order_id=order_id)
        if order.invoice_status == 'issued' and order.invoice_number:
            return True, '發票已開立'
        if order.payment_status not in ('paid', 'completed'):
            return False, '訂單尚未付款，不能開發票'

        ok, data, message = ecpay_invoice.issue_b2c_sales_invoice(order)
        now = timezone.now()
        if ok:
            order.invoice_number = data.get('InvoiceNo')
            order.invoice_random_number = data.get('RandomNumber') or None
            order.invoice_date = now
            order.invoice_uploaded_at = now
            order.invoice_status = 'issued'
            order.invoice_error = None
        else:
            order.invoice_status = 'failed'
            order.invoice_error = message
        order.save(update_fields=[
            'invoice_number', 'invoice_random_number', 'invoice_date',
            'invoice_uploaded_at', 'invoice_status', 'invoice_error',
        ])

    if ok:
        try:
            from api.emails import send_invoice_notification_email
            send_invoice_notification_email(order)
        except Exception:
            logger.exception('銷售發票通知信寄送失敗（order=%s）', order_id)
    else:
        logger.warning('銷售發票開立失敗（order=%s）：%s', order_id, message)
    return ok, message


def issue_return_allowance(return_request):
    """
    退款完成後對原銷售發票開折讓；原發票沒開成功（舊訂單、開立失敗）就跳過並記下原因。
    呼叫端負責 save return_request。
    """
    order = return_request.order
    if return_request.invoice_allowance_no:
        return True, '已開立折讓'
    if order.invoice_status != 'issued' or not order.invoice_number or not order.invoice_date:
        return_request.invoice_allowance_error = '原訂單沒有平台開立的銷售發票，無法開折讓'
        return False, return_request.invoice_allowance_error

    ok, data, message = ecpay_invoice.issue_b2c_allowance(order, return_request.refunded_amount)
    if ok:
        return_request.invoice_allowance_no = data.get('IA_Allow_No')
        return_request.invoice_allowance_error = None
    else:
        return_request.invoice_allowance_error = message
    return ok, message


def issue_batch_fee_invoice(batch):
    """
    這張貨款月結單有扣手續費（退貨運費、金流手續費）時，開一張 B2B 手續費發票給廠商。
    同一張月結單只開一張；之前開失敗的可以重開。回傳 VendorFeeInvoice 或 None（這期沒有手續費）。
    """
    total = (
        VendorPayoutAdjustment.objects
        .filter(applied_batch=batch, adjustment_type__in=VendorPayoutAdjustment.FEE_TYPES)
        .aggregate(total=Sum('amount'))['total']
        or Decimal('0.00')
    )
    if total <= 0:
        return None

    sales, tax = ecpay_invoice.split_tax_inclusive(total)
    fee_invoice, _ = VendorFeeInvoice.objects.get_or_create(
        batch=batch,
        defaults={
            'vendor': batch.vendor,
            'relate_number': f'FEE{batch.batch_id:08d}{timezone.now().strftime("%y%m%d%H%M%S")}',
            'total_amount': total,
            'sales_amount': sales,
            'tax_amount': tax,
            'status': 'failed',
        },
    )
    if fee_invoice.status == 'issued':
        return fee_invoice

    if not batch.vendor.tax_id:
        fee_invoice.status = 'failed'
        fee_invoice.error_message = '廠商沒有統一編號，無法開立 B2B 發票'
    else:
        ok, data, message = ecpay_invoice.issue_b2b_fee_invoice(
            fee_invoice.relate_number, batch.vendor.tax_id, total,
        )
        fee_invoice.status = 'issued' if ok else 'failed'
        fee_invoice.invoice_number = data.get('InvoiceNumber') if ok else None
        fee_invoice.error_message = None if ok else message
    fee_invoice.save(update_fields=['status', 'invoice_number', 'error_message', 'updated_at'])
    return fee_invoice
