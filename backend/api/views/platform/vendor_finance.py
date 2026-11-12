"""廠商貨款月結：貨款明細、月結單產生與撥款確認、匯出轉帳資訊"""
import logging
import csv
import io
from django.conf import settings
from django.http import HttpResponse
from decimal import Decimal, ROUND_HALF_UP
from datetime import date, timedelta

from django.utils import timezone
from django.db import transaction
from django.db.models import Sum

from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework import status

from api.models import (
    Vendor,
    AdminAuditLogs,
    OrderItem,
    VendorReceivable,
    VendorPayoutBatch,
    VendorPayoutAdjustment,
    VendorFeeInvoice,
    Payouts,
)

from api.views.constants import RETURN_REQUEST_WINDOW_DAYS, has_unresolved_return_request
from api.payout_signature import (
    create_payout_signature,
    store_signature_image,
    validate_signature_request,
)
from ._roles import FINANCE_ADMIN_ROLES, require_admin_role

logger = logging.getLogger(__name__)


# ==============================================================================
# Vendor 貨款（ShareBuy → Vendor）
#
# 金流：消費者付款全部由 ShareBuy 代收；ShareBuy 依「跟廠商談好的收貨成本價」
# 每月結算撥給廠商（VendorReceivable → VendorPayoutBatch），不再向廠商收服務費。
#
#   VendorReceivable.goods_amount = Σ（品項件數 − 已退款件數）× 成本價
#
# 成本價在訂單完成、建立貨款當下快照到 OrderItem.unit_cost，之後平台調整
# Product.cost_price 不影響已賣出的訂單。商品還沒設定成本價時，貨款先記成
# 'cost_missing'（待設定成本價）不進月結；平台補上成本價後由
# recalculate_cost_missing_receivables 重算。
# 運費目前不納入 Vendor 貨款，shipping_amount 先記 0。
# ==============================================================================

def _refunded_quantity(order_item):
    """這個品項已經退款完成的件數（單品項退貨）；整張訂單退款另外由貨款狀態處理。"""
    total = 0
    for rr in order_item.return_requests.filter(status='refunded'):
        total += rr.quantity or order_item.quantity or 0
    return min(total, order_item.quantity or 0)


def _vendor_goods_amount(items):
    """
    依成本價計算一個 Vendor 在這張訂單的貨款，並把成本價快照寫進 OrderItem.unit_cost。
    回傳 (goods_amount, cost_missing)；有任何品項沒有成本價時 cost_missing=True、金額記 0。
    """
    cost_missing = False
    goods_amount = Decimal('0.00')
    from api.product_options import option_or_product_cost

    for item in items:
        # 選項有自己的成本價就用選項的（例如大尺寸成本較高），否則用商品的
        cost = option_or_product_cost(item.product, item.option if item.option_id else None)
        if item.unit_cost is None and cost is not None:
            item.unit_cost = cost
            item.save(update_fields=['unit_cost'])
        if item.unit_cost is None:
            cost_missing = True
            continue
        quantity = max(0, (item.quantity or 0) - _refunded_quantity(item))
        goods_amount += Decimal(str(item.unit_cost)) * quantity
    if cost_missing:
        return Decimal('0.00'), True
    return goods_amount.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP), False


def _receivable_status(order, eligible_at, cost_missing, now=None):
    if cost_missing:
        return 'cost_missing'
    now = now or timezone.now()
    is_eligible = bool(
        eligible_at
        and eligible_at <= now
        and order.payment_status != 'refunded'
        and not has_unresolved_return_request(order)
    )
    return 'eligible' if is_eligible else 'pending'


def create_vendor_receivables(order):
    """訂單完成時，依成本價建立/更新平台應撥給各 Vendor 的貨款。"""
    order_items = list(
        OrderItem.objects
        .filter(order=order)
        .select_related("product")
    )
    if not order_items:
        return []

    items_by_vendor = {}
    for item in order_items:
        if not item.product or not item.product.vendor_id:
            continue
        items_by_vendor.setdefault(item.product.vendor_id, []).append(item)

    eligible_at = (
        order.delivered_at + timedelta(days=RETURN_REQUEST_WINDOW_DAYS)
        if order.delivered_at
        else None
    )

    results = []

    for vendor_id, items in items_by_vendor.items():
        vendor = Vendor.objects.filter(vendor_id=vendor_id).first()
        if not vendor:
            results.append({
                'vendor_id': vendor_id,
                'created': False,
                'message': '找不到廠商',
            })
            continue

        goods_amount, cost_missing = _vendor_goods_amount(items)
        shipping_amount = Decimal('0.00')
        adjustment_amount = Decimal('0.00')
        amount_due = (
            goods_amount + shipping_amount + adjustment_amount
        ).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)

        receivable, created = VendorReceivable.objects.update_or_create(
            vendor=vendor,
            order=order,
            defaults={
                'goods_amount': goods_amount,
                'shipping_amount': shipping_amount,
                'adjustment_amount': adjustment_amount,
                'amount_due': amount_due,
                'eligible_at': eligible_at,
                'status': _receivable_status(order, eligible_at, cost_missing),
            },
        )

        results.append({
            'vendor_id': vendor_id,
            'created': created,
            'receivable_id': receivable.receivable_id,
            'goods_amount': str(receivable.goods_amount),
            'shipping_amount': str(receivable.shipping_amount),
            'adjustment_amount': str(receivable.adjustment_amount),
            'amount_due': str(receivable.amount_due),
            'eligible_at': (
                receivable.eligible_at.isoformat()
                if receivable.eligible_at
                else None
            ),
            'status': receivable.status,
            'message': (
                '商品尚未設定成本價，貨款待平台補上成本價後計算'
                if cost_missing
                else ('已建立平台應撥 Vendor 貨款' if created else '平台應撥 Vendor 貨款已存在並更新')
            ),
        })

    return results


def recalculate_cost_missing_receivables(product):
    """
    平台幫商品設定成本價後呼叫：把含有這個商品、還停在「待設定成本價」的貨款重算。
    同一張訂單其他商品若還是沒有成本價，會繼續維持 cost_missing。
    回傳重算後不再缺成本價的貨款數。
    """
    receivables = (
        VendorReceivable.objects
        .select_related('order')
        .filter(
            status='cost_missing',
            payout_batch__isnull=True,
            vendor_id=product.vendor_id,
            order__items__product=product,
        )
        .distinct()
    )
    resolved = 0
    for receivable in receivables:
        items = list(
            OrderItem.objects
            .filter(order=receivable.order, product__vendor_id=receivable.vendor_id)
            .select_related('product')
        )
        goods_amount, cost_missing = _vendor_goods_amount(items)
        receivable.goods_amount = goods_amount
        receivable.amount_due = max(
            Decimal('0.00'),
            goods_amount
            + Decimal(str(receivable.shipping_amount or 0))
            + Decimal(str(receivable.adjustment_amount or 0))
        )
        receivable.status = _receivable_status(receivable.order, receivable.eligible_at, cost_missing)
        receivable.save(update_fields=['goods_amount', 'amount_due', 'status', 'updated_at'])
        if not cost_missing:
            resolved += 1
    return resolved


# ==============================================================================
# 貨款月結共用工具：月份區間計算、貨款結算資格同步
# ==============================================================================


def _previous_calendar_month():
    """回傳上個曆月的第一天與最後一天。"""
    today = timezone.localdate()
    this_month_start = today.replace(day=1)
    previous_month_end = this_month_start - timedelta(days=1)
    previous_month_start = previous_month_end.replace(day=1)
    return previous_month_start, previous_month_end


def _month_bounds(month_value=None):
    """
    將 YYYY-MM 轉成該月第一天、最後一天。

    若未帶 month，預設使用上個曆月。
    例如 2026-10-01 執行時，預設結算 2026-09。
    """
    if not month_value:
        return _previous_calendar_month()

    try:
        year_text, month_text = str(month_value).strip().split('-', 1)
        year = int(year_text)
        month = int(month_text)

        if month < 1 or month > 12:
            raise ValueError

        period_start = date(year, month, 1)

        if month == 12:
            next_month_start = date(year + 1, 1, 1)
        else:
            next_month_start = date(year, month + 1, 1)

        period_end = next_month_start - timedelta(days=1)
        return period_start, period_end
    except Exception:
        raise ValueError('month 格式必須為 YYYY-MM，例如 2026-09')


def _next_month_start(period_end):
    return period_end + timedelta(days=1)


def _month_datetime_bounds(period_start, period_end):
    """
    eligible_at 是 DateTimeField，所以月結篩選使用：
        >= 本月第一天 00:00
        <  下月第一天 00:00
    """
    tz = timezone.get_current_timezone()
    start_dt = timezone.make_aware(
        timezone.datetime.combine(period_start, timezone.datetime.min.time()),
        tz
    )
    next_month = period_end + timedelta(days=1)
    end_dt = timezone.make_aware(
        timezone.datetime.combine(next_month, timezone.datetime.min.time()),
        tz
    )
    return start_dt, end_dt


def _complete_due_orders():
    """
    先把送達滿 7 天、該自動完成的訂單完成。訂單完成時才會建立廠商貨款（VendorReceivable）
    與 KOC 分潤（Earnings），而自動完成平常只在消費者打開「我的訂單」時順便做；
    月結、KOC 撥款前一定要先做，否則消費者沒回來看過的訂單，貨款與分潤不會算進去。
    """
    from api.views.consumer import sync_auto_completed_orders

    sync_auto_completed_orders(force=True)


def _sync_monthly_finance_eligibility():
    """
    將已過退貨風險期、無退款／未結退貨的貨款明細同步成 eligible。
    「待設定成本價」（cost_missing）的貨款不在這裡處理，要等成本價補上後重算。

    只做資格同步，不建立月結單。
    """
    _complete_due_orders()
    now = timezone.now()

    receivables = (
        VendorReceivable.objects
        .select_related('order')
        .filter(
            payout_batch__isnull=True,
            status__in=['pending', 'eligible']
        )
    )

    for receivable in receivables:
        if (
            receivable.eligible_at
            and receivable.eligible_at <= now
            and receivable.order.payment_status != 'refunded'
            and not has_unresolved_return_request(receivable.order)
        ):
            if receivable.status != 'eligible':
                receivable.status = 'eligible'
                receivable.save(update_fields=['status', 'updated_at'])


ADJUSTMENT_TYPE_LABELS = dict(VendorPayoutAdjustment.TYPE_CHOICES)


def serialize_adjustment(adjustment):
    return {
        'adjustment_id': adjustment.adjustment_id,
        'type': adjustment.adjustment_type,
        'type_label': ADJUSTMENT_TYPE_LABELS.get(adjustment.adjustment_type, adjustment.adjustment_type),
        'amount': float(adjustment.amount),
        'note': adjustment.note,
        'order_id': str(adjustment.return_request.order_id) if adjustment.return_request_id else None,
        'created_at': adjustment.created_at,
    }


def payout_batch_deductions(batch):
    """月結單扣了哪些（退貨扣回、退貨運費、金流手續費）以及手續費發票，廠商端與財務端共用。"""
    fee_invoice = VendorFeeInvoice.objects.filter(batch=batch).first()
    return {
        'Deductions': [
            serialize_adjustment(adjustment)
            for adjustment in batch.adjustments.select_related('return_request').order_by('created_at')
        ],
        'Fee_invoice': (
            {
                'status': fee_invoice.status,
                'invoice_number': fee_invoice.invoice_number,
                'total_amount': float(fee_invoice.total_amount),
                'error_message': fee_invoice.error_message,
            }
            if fee_invoice else None
        ),
    }


def _apply_pending_adjustments(batch):
    """
    把廠商還沒扣的調整項扣進這張月結單；呼叫端要在 transaction.atomic() 裡。
    依建立先後扣，扣到不夠就停，剩下的留給下一期。回傳這期總共扣了多少。
    """
    remaining = Decimal(str(batch.amount_due))
    deducted = Decimal('0.00')
    applied_ids = []
    for adjustment in (
        VendorPayoutAdjustment.objects
        .select_for_update()
        .filter(vendor=batch.vendor, applied_batch__isnull=True)
        .order_by('created_at', 'adjustment_id')
    ):
        if adjustment.amount > remaining:
            break
        remaining -= adjustment.amount
        deducted += adjustment.amount
        applied_ids.append(adjustment.adjustment_id)
    if applied_ids:
        VendorPayoutAdjustment.objects.filter(adjustment_id__in=applied_ids).update(applied_batch=batch)
        batch.adjustment_amount = Decimal(str(batch.adjustment_amount)) - deducted
        batch.amount_due = remaining
        batch.save(update_fields=['adjustment_amount', 'amount_due', 'updated_at'])
    return deducted


def _next_supplemental_sequence(model_cls, vendor, period_start, period_end, type_field):
    filter_kwargs = {
        'vendor': vendor,
        'period_start': period_start,
        'period_end': period_end,
        type_field: 'supplemental',
    }

    latest = (
        model_cls.objects
        .filter(**filter_kwargs)
        .order_by('-sequence')
        .first()
    )

    return (latest.sequence + 1) if latest else 1


# ==============================================================================
# 匯出轉帳資訊：結算完之後，財務要實際去銀行系統把錢匯出去，這支把「目前所有
# 還沒處理的撥款申請」匯出成 CSV，包含銀行帳戶資訊跟金額，財務可以直接拿去
# 對照銀行的批次匯款作業。
#
# 廠商跟 KOC 分開匯出（各自的銀行欄位結構本來就不完全一樣：廠商有獨立的
# bank_account_name「戶名」欄位，KOC 沒有；財務實際作業上兩邊送的銀行批次
# 範本也大概率不同），用 type 參數區分，各自產生獨立檔案，不會混在同一份。
#
# 注意：這支只是「匯出」，不會改變任何撥款申請的狀態。匯款實際做完之後，
# 還是要回來個別簽核「確認已匯款」（KOC 走 admin_confirm_koc_payout）。
#
# GET /platform/payouts/export?type=vendor|koc&status=pending
# （status 預設 KOC 是 pending、廠商是 ready，也可以帶其他狀態匯出歷史紀錄；type 為必填）
# 廠商匯出的是貨款月結單（VendorPayoutBatch），匯款後走 admin_confirm_vendor_payout_batch。
# ==============================================================================

def _csv_safe(value):
    # 名稱是使用者自己填的，開頭是這些符號時 Excel 會當成公式執行
    text = str(value or '')
    return f"'{text}" if text.startswith(('=', '+', '-', '@', '\t', '\r')) else text


def _batch_account_check(batch):
    # 月結單只留產生當下的帳戶快照（末五碼，舊單是末四碼），完整帳號一律是廠商現在的帳號。
    # 廠商之後改過帳號要讓財務知道，不然簽核的帳戶和實際匯款的會對不上
    vendor = batch.vendor
    if not vendor.bank_account:
        return '未設定帳戶'
    last_digits = batch.destination_account_last5 or ''
    unchanged = (
        vendor.bank_code == batch.destination_bank_code
        and bool(last_digits)
        and vendor.bank_account[-len(last_digits):] == last_digits
        and vendor.bank_account_name == batch.destination_account_name
    )
    return '一致' if unchanged else '月結單產生後已變更，請先確認'


def _export_vendor_payout_transfers(admin_obj, export_status, vendor_id=None):
    batches = (
        VendorPayoutBatch.objects.select_related('vendor')
        .filter(status=export_status)
        .order_by('scheduled_payout_date', 'batch_id')
    )
    if vendor_id:
        batches = batches.filter(vendor_id=vendor_id)
    fieldnames = ['月結單號', '廠商編號', '廠商名稱', '銀行代碼', '帳戶號碼', '戶名', '金額', '預計撥款日', '帳戶檢核']
    rows = [{
        '月結單號': batch.batch_id,
        '廠商編號': batch.vendor_id,
        '廠商名稱': _csv_safe(batch.vendor.company_name),
        '銀行代碼': batch.vendor.bank_code or '',
        '帳戶號碼': batch.vendor.bank_account or '',
        '戶名': _csv_safe(batch.vendor.bank_account_name),
        '金額': batch.amount_due,
        '預計撥款日': batch.scheduled_payout_date,
        '帳戶檢核': _batch_account_check(batch),
    } for batch in batches]
    # 這裡拿得到完整銀行帳號，要留紀錄
    AdminAuditLogs.objects.create(
        admin_id=admin_obj,
        action_type='export_vendor_payout_transfers',
        action_reason=f'status={export_status}，共 {len(rows)} 筆',
    )
    output = io.StringIO()
    writer = csv.DictWriter(output, fieldnames=fieldnames)
    writer.writeheader()
    writer.writerows(rows)
    response = HttpResponse('\ufeff' + output.getvalue(), content_type='text/csv; charset=utf-8')
    response['Content-Disposition'] = f'attachment; filename="payout_transfers_vendor_{timezone.localdate()}.csv"'
    return response


@api_view(['GET'])
@permission_classes([AllowAny])
def admin_export_payout_transfers(request):
    """匯出 KOC 撥款或廠商貨款月結的匯款資料，這是唯一拿得到完整銀行帳號的地方。"""
    admin_obj, err = require_admin_role(request, FINANCE_ADMIN_ROLES, source='query')
    if err:
        return err
    export_type = request.query_params.get('type')
    if export_type == 'vendor':
        return _export_vendor_payout_transfers(
            admin_obj,
            request.query_params.get('status', 'ready'),
            vendor_id=request.query_params.get('vendor_id'),
        )
    export_status = request.query_params.get('status', 'pending')
    if export_type != 'koc':
        return Response({'success': False, 'err': "type 請使用 'koc' 或 'vendor'"}, status=status.HTTP_400_BAD_REQUEST)
    fieldnames = ['撥款單號','KOC用戶ID','KOC名稱','銀行代碼','帳戶號碼','戶名','金額','申請日期']
    rows=[]
    # 銀行代碼/帳號是這筆撥款產生當下的快照（見 admin_generate_koc_payouts），
    # 不是即時讀 KOC 個人資料——避免 KOC 後來改掉帳戶，匯出的 CSV 卻用新帳戶
    # 轉帳到跟審核通過當下不同的地方。
    payouts=(Payouts.objects.select_related('koc').filter(status=export_status).order_by('payout_date'))
    for p in payouts:
        user=p.koc
        rows.append({'撥款單號':p.payout_id,'KOC用戶ID':user.user_id,'KOC名稱':_csv_safe(user.display_name or user.name),
                     '銀行代碼':p.bank_code or '','帳戶號碼':p.bank_account or '',
                     '戶名':_csv_safe(user.name),'金額':p.amount,'申請日期':p.payout_date})
    # 這裡拿得到完整銀行帳號，要留紀錄
    AdminAuditLogs.objects.create(
        admin_id=admin_obj,
        action_type='export_koc_payout_transfers',
        action_reason=f'status={export_status}，共 {len(rows)} 筆',
    )
    output=io.StringIO(); writer=csv.DictWriter(output,fieldnames=fieldnames); writer.writeheader(); writer.writerows(rows)
    response=HttpResponse('\ufeff'+output.getvalue(),content_type='text/csv; charset=utf-8')
    response['Content-Disposition']=f'attachment; filename="payout_transfers_koc_{timezone.localdate()}.csv"'
    return response


# ==============================================================================
# Vendor 貨款月結：ShareBuy → Vendor
#
# VendorReceivable：
#   每張訂單、每個 Vendor 的貨款明細。
#
# VendorPayoutBatch：
#   依 eligible_at 所屬月份彙整成一張 Vendor 貨款月結單。
#
# 月結月份以「取得結算資格的月份」為準，不是 Order 建立月份。
# 撥給 Vendor 的金額是成本價合計（件數 × 成本價），ShareBuy 不再向 Vendor 收服務費。
# ==============================================================================


def _sync_vendor_receivable_status(receivable):
    """
    同步 VendorReceivable 狀態。

    新月結制：
    - 尚未過退貨風險期：pending
    - 已符合資格、尚未進月結：eligible
    - 已加入 VendorPayoutBatch：included
    - 該月結已完成：paid

    舊 VendorReceivablePayout 僅保留相容既有資料。
    """
    if receivable.status in ('refunded', 'cancelled'):
        return receivable

    due = Decimal(
        str(receivable.amount_due or 0)
    )

    if due <= 0:
        receivable.status = 'refunded'
        receivable.paid_at = None

    elif receivable.payout_batch_id:
        batch = receivable.payout_batch

        if batch.status == 'paid':
            receivable.status = 'paid'
            receivable.paid_at = (
                batch.paid_at
                or receivable.paid_at
                or timezone.now()
            )
        else:
            receivable.status = 'included'
            receivable.paid_at = None

    else:
        # 相容 0052 之前／月結切換前已存在的單筆撥款紀錄。
        legacy_paid = (
            receivable.payouts
            .filter(status='confirmed')
            .aggregate(total=Sum('amount'))['total']
            or Decimal('0.00')
        )

        if legacy_paid >= due:
            receivable.status = 'paid'

            if not receivable.paid_at:
                receivable.paid_at = timezone.now()

        elif (
            receivable.eligible_at
            and receivable.eligible_at <= timezone.now()
            and receivable.order.payment_status != 'refunded'
            and not has_unresolved_return_request(receivable.order)
        ):
            receivable.status = 'eligible'
            receivable.paid_at = None

        else:
            receivable.status = 'pending'
            receivable.paid_at = None

    receivable.save(
        update_fields=[
            'status',
            'paid_at',
            'updated_at',
        ]
    )

    return receivable


@api_view(['GET'])
@permission_classes([AllowAny])
def admin_list_vendor_receivables(request):
    """
    保留逐訂單貨款明細查詢，供稽核／明細頁使用。

    新月結流程不再從此 API 對單筆 receivable 建立撥款。
    """
    _admin_obj, err = require_admin_role(
        request,
        FINANCE_ADMIN_ROLES,
        source='query'
    )
    if err:
        return err

    vendor_id = request.query_params.get(
        'vendor_id'
    )

    requested_status = request.query_params.get(
        'status'
    )

    qs = (
        VendorReceivable.objects
        .select_related(
            'vendor',
            'order',
            'payout_batch',
        )
        .prefetch_related('payouts')
        .order_by('-created_at')
    )

    if vendor_id:
        qs = qs.filter(
            vendor_id=vendor_id
        )

    rows = []

    for receivable in qs[:500]:
        _sync_vendor_receivable_status(
            receivable
        )

        if (
            requested_status
            and receivable.status != requested_status
        ):
            continue

        batch = receivable.payout_batch

        rows.append({
            'Receivable_id': receivable.receivable_id,
            'Vendor_id': receivable.vendor_id,
            'Vendor_name': receivable.vendor.company_name,
            'Order_id': str(receivable.order_id),

            'Goods_amount': float(
                receivable.goods_amount or 0
            ),

            'Shipping_amount': float(
                receivable.shipping_amount or 0
            ),

            'Adjustment_amount': float(
                receivable.adjustment_amount or 0
            ),

            'Amount_due': float(
                receivable.amount_due or 0
            ),

            'Amount_paid': float(
                receivable.amount_paid or 0
            ),

            'Outstanding_amount': float(
                receivable.outstanding_amount or 0
            ),

            'Eligible_at': receivable.eligible_at,
            'Paid_at': receivable.paid_at,
            'Status': receivable.status,

            'Payout_batch_id': (
                batch.batch_id
                if batch else None
            ),

            'Payout_batch_status': (
                batch.status
                if batch else None
            ),

            'Payout_month': (
                batch.period_start.strftime('%Y-%m')
                if batch else None
            ),

            'Created_at': receivable.created_at,
        })

    return Response({
        'success': True,
        'err': '',
        'receivables': rows,
    }, status=status.HTTP_200_OK)


@api_view(['GET'])
@permission_classes([AllowAny])
def admin_list_pending_vendor_adjustments(request):
    """
    列出還沒被扣的廠商扣款項（退貨扣回貨款、退貨運費、金流手續費）。

    這些項目會在廠商「下一次」產生貨款月結單時被自動扣除；如果廠商之後
    沒有任何符合資格的訂單（例如唯一一筆訂單就被退貨），這筆扣款會永遠
    停在待扣狀態，廠商等於實質上欠平台這筆錢。這支 API 讓財務可以看到
    這些卡住的扣款，`Stuck` 標示該廠商目前沒有排隊等撥款的訂單。

    GET:
      /platform/vendor/payout-adjustments/pending
        ?Admin_id=1
        &vendor_id=<可選>
    """
    _admin_obj, err = require_admin_role(
        request,
        FINANCE_ADMIN_ROLES,
        source='query'
    )
    if err:
        return err

    vendor_id = request.query_params.get('vendor_id')

    qs = (
        VendorPayoutAdjustment.objects
        .filter(applied_batch__isnull=True)
        .select_related('vendor', 'return_request')
        .order_by('vendor_id', 'created_at')
    )

    if vendor_id:
        qs = qs.filter(vendor_id=vendor_id)

    adjustments = list(qs[:500])

    vendor_ids = {item.vendor_id for item in adjustments}

    vendors_with_eligible_receivable = set(
        VendorReceivable.objects
        .filter(
            vendor_id__in=vendor_ids,
            payout_batch__isnull=True,
            status='eligible',
        )
        .values_list('vendor_id', flat=True)
        .distinct()
    )

    rows = []

    for adjustment in adjustments:
        row = serialize_adjustment(adjustment)
        row['Vendor_id'] = adjustment.vendor_id
        row['Vendor_name'] = adjustment.vendor.company_name
        row['Stuck'] = adjustment.vendor_id not in vendors_with_eligible_receivable
        rows.append(row)

    return Response({
        'success': True,
        'err': '',
        'adjustments': rows,
    }, status=status.HTTP_200_OK)


@api_view(['GET'])
@permission_classes([AllowAny])
def admin_list_finance_vendors(request):
    """
    財務頁「指定廠商」篩選用的精簡廠商清單：列出平台上所有廠商（不限於已經有
    貨款資料的），只回傳挑選用的最少欄位。完整廠商資料請用 /platform/vendors
    （那支只開放 super_admin/reviewer/catalog，財務角色沒有權限）。
    """
    _admin_obj, err = require_admin_role(
        request,
        FINANCE_ADMIN_ROLES,
        source='query'
    )
    if err:
        return err

    vendors = [
        {
            'Vendor_id': vendor.vendor_id,
            'Vendor_name': vendor.company_name,
        }
        for vendor in Vendor.objects.all().order_by('company_name')
    ]

    return Response({
        'success': True,
        'err': '',
        'vendors': vendors,
    }, status=status.HTTP_200_OK)


@api_view(['GET'])
@permission_classes([AllowAny])
def admin_list_monthly_payout_ready_vendors(request):
    """
    列出指定月份可產生「貨款月結單」的 Vendor。

    GET:
      /platform/vendor/payout-batches/ready
        ?Admin_id=1
        &month=2026-09
    """
    _admin_obj, err = require_admin_role(
        request,
        FINANCE_ADMIN_ROLES,
        source='query'
    )
    if err:
        return err

    try:
        period_start, period_end = _month_bounds(
            request.query_params.get('month')
        )
    except ValueError as exc:
        return Response({
            'success': False,
            'err': str(exc)
        }, status=status.HTTP_400_BAD_REQUEST)

    _sync_monthly_finance_eligibility()

    start_dt, end_dt = _month_datetime_bounds(
        period_start,
        period_end
    )

    qs = (
        VendorReceivable.objects
        .select_related('vendor', 'order')
        .filter(
            payout_batch__isnull=True,
            status='eligible',
            eligible_at__gte=start_dt,
            eligible_at__lt=end_dt,
        )
        .order_by('vendor_id', 'eligible_at')
    )

    by_vendor = {}

    for receivable in qs:
        if (
            receivable.order.payment_status == 'refunded'
            or has_unresolved_return_request(
                receivable.order
            )
        ):
            continue

        entry = by_vendor.setdefault(
            receivable.vendor_id,
            {
                'Vendor_id': receivable.vendor_id,
                'Vendor_name': receivable.vendor.company_name,
                'Receivable_count': 0,
                'Goods_amount': Decimal('0.00'),
                'Shipping_amount': Decimal('0.00'),
                'Adjustment_amount': Decimal('0.00'),
                'Amount_due': Decimal('0.00'),
                'Bank_code': receivable.vendor.bank_code or '',
                'Bank_account_last5': (
                    receivable.vendor.bank_account[-5:]
                    if receivable.vendor.bank_account
                    else ''
                ),
                'Bank_account_name': (
                    receivable.vendor.bank_account_name
                    or ''
                ),
                'Has_bank_account': bool(
                    receivable.vendor.bank_account
                ),
            }
        )

        entry['Receivable_count'] += 1
        entry['Goods_amount'] += (
            receivable.goods_amount
            or Decimal('0.00')
        )
        entry['Shipping_amount'] += (
            receivable.shipping_amount
            or Decimal('0.00')
        )
        entry['Adjustment_amount'] += (
            receivable.adjustment_amount
            or Decimal('0.00')
        )
        entry['Amount_due'] += (
            receivable.amount_due
            or Decimal('0.00')
        )

    result = []

    for entry in by_vendor.values():
        entry['Month'] = (
            period_start.strftime('%Y-%m')
        )
        entry['Period_start'] = period_start
        entry['Period_end'] = period_end

        for key in (
            'Goods_amount',
            'Shipping_amount',
            'Adjustment_amount',
            'Amount_due',
        ):
            entry[key] = float(entry[key])

        result.append(entry)

    result.sort(
        key=lambda row: row['Amount_due'],
        reverse=True
    )

    return Response({
        'success': True,
        'err': '',
        'month': period_start.strftime('%Y-%m'),
        'period_start': period_start,
        'period_end': period_end,
        'vendors': result,
    }, status=status.HTTP_200_OK)


@api_view(['POST'])
@permission_classes([AllowAny])
def admin_generate_vendor_payout_batch(request):
    """
    產生 ShareBuy → Vendor 的貨款月結單。

    POST body:
      {
        "Admin_id": 1,
        "vendor_id": "V00001",   # 可選；不帶則該月全部 Vendor
        "month": "2026-09"       # 可選；預設上個月
      }
    """
    admin_obj = None

    if request.data.get('Admin_id'):
        admin_obj, err = require_admin_role(
            request,
            FINANCE_ADMIN_ROLES,
            source='data'
        )
        if err:
            return err
    else:
        cron_token = request.headers.get(
            'X-Cron-Token'
        )

        expected_token = getattr(
            settings,
            'VENDOR_PAYOUT_CRON_TOKEN',
            None
        )

        if (
            not expected_token
            or cron_token != expected_token
        ):
            return Response({
                'success': False,
                'err': (
                    '未授權：需要有效的 '
                    'Admin_id 或 X-Cron-Token'
                )
            }, status=status.HTTP_403_FORBIDDEN)

    target_vendor_id = request.data.get(
        'vendor_id'
    )

    try:
        period_start, period_end = _month_bounds(
            request.data.get('month')
        )
    except ValueError as exc:
        return Response({
            'success': False,
            'err': str(exc)
        }, status=status.HTTP_400_BAD_REQUEST)

    _sync_monthly_finance_eligibility()

    start_dt, end_dt = _month_datetime_bounds(
        period_start,
        period_end
    )

    qs = (
        VendorReceivable.objects
        .select_related('vendor', 'order')
        .filter(
            payout_batch__isnull=True,
            status='eligible',
            eligible_at__gte=start_dt,
            eligible_at__lt=end_dt,
        )
        .order_by('vendor_id', 'eligible_at')
    )

    if target_vendor_id:
        qs = qs.filter(
            vendor_id=target_vendor_id
        )

    by_vendor = {}

    for receivable in qs:
        if (
            receivable.order.payment_status == 'refunded'
            or has_unresolved_return_request(
                receivable.order
            )
        ):
            continue

        by_vendor.setdefault(
            receivable.vendor_id,
            []
        ).append(receivable)

    created_batches = []

    for vendor_id, receivables in by_vendor.items():
        vendor = receivables[0].vendor

        regular_batch = VendorPayoutBatch.objects.filter(
            vendor=vendor,
            period_start=period_start,
            period_end=period_end,
            batch_type='regular',
            sequence=1,
        ).first()

        if regular_batch:
            batch_type = 'supplemental'
            sequence = _next_supplemental_sequence(
                VendorPayoutBatch,
                vendor,
                period_start,
                period_end,
                'batch_type',
            )
        else:
            batch_type = 'regular'
            sequence = 1

        if not vendor.bank_account:
            created_batches.append({
                'vendor_id': vendor_id,
                'vendor_name': vendor.company_name,
                'error': (
                    'Vendor 尚未設定收款銀行帳戶'
                ),
                'already_existed': False,
                'skipped': True,
            })
            continue

        goods_amount = sum(
            (
                item.goods_amount
                for item in receivables
            ),
            Decimal('0.00')
        )

        shipping_amount = sum(
            (
                item.shipping_amount
                for item in receivables
            ),
            Decimal('0.00')
        )

        adjustment_amount = sum(
            (
                item.adjustment_amount
                for item in receivables
            ),
            Decimal('0.00')
        )

        amount_due = sum(
            (
                item.amount_due
                for item in receivables
            ),
            Decimal('0.00')
        )

        # 先定為次月 5 日預計撥款。
        scheduled_payout_date = (
            _next_month_start(period_end)
            + timedelta(days=4)
        )

        with transaction.atomic():
            batch = VendorPayoutBatch.objects.create(
                vendor=vendor,
                period_start=period_start,
                period_end=period_end,
                batch_type=batch_type,
                sequence=sequence,
                goods_amount=goods_amount,
                shipping_amount=shipping_amount,
                adjustment_amount=adjustment_amount,
                amount_due=amount_due,
                status='ready',
                payout_method='bank_transfer',
                destination_bank_code=(
                    vendor.bank_code or ''
                ),
                destination_account_last5=(
                    vendor.bank_account[-5:]
                    if vendor.bank_account
                    else ''
                ),
                destination_account_name=(
                    vendor.bank_account_name
                    or ''
                ),
                scheduled_payout_date=(
                    scheduled_payout_date
                ),
            )

            VendorReceivable.objects.filter(
                pk__in=[
                    item.pk
                    for item in receivables
                ]
            ).update(
                payout_batch=batch,
                status='included'
            )

            # 扣掉還沒扣的調整項（退貨扣回貨款、退貨運費、金流手續費），先來的先扣；
            # 本期貨款不夠扣的留到下一期，月結單金額不會變成負數。
            deducted = _apply_pending_adjustments(batch)

        # 這期有扣手續費就開一張 B2B 手續費發票給廠商；開立失敗不影響月結單，財務可以重開
        fee_invoice = None
        try:
            from api.invoicing import issue_batch_fee_invoice
            fee_invoice = issue_batch_fee_invoice(batch)
        except Exception:
            logger.exception('手續費發票開立失敗（batch=%s）', batch.batch_id)
        amount_due = batch.amount_due

        created_batches.append({
            'batch_id': batch.batch_id,
            'deducted_amount': str(deducted),
            'fee_invoice_status': fee_invoice.status if fee_invoice else None,
            'vendor_id': vendor_id,
            'vendor_name': vendor.company_name,
            'batch_type': batch.batch_type,
            'sequence': batch.sequence,
            'display_label': (
                '正式月結'
                if batch.batch_type == 'regular'
                else f'補結算 #{batch.sequence}'
            ),
            'receivable_count': len(
                receivables
            ),
            'goods_amount': str(
                goods_amount
            ),
            'amount_due': str(
                amount_due
            ),
            'scheduled_payout_date': (
                scheduled_payout_date
            ),
            'status': batch.status,
            'already_existed': False,
            'skipped': False,
        })

        if admin_obj:
            AdminAuditLogs.objects.create(
                admin_id=admin_obj,
                action_type=(
                    'generate_vendor_monthly_payout_batch'
                ),
                vendor=vendor,
                tasks_id=str(
                    batch.batch_id
                ),
                action_reason=(
                    f'建立 {period_start:%Y-%m} 月 '
                    f'Vendor 貨款月結單 '
                    f'#{batch.batch_id}，'
                    f'{len(receivables)} 筆貨款，'
                    f'應撥 NT$ {amount_due}'
                ),
            )

    return Response({
        'success': True,
        'err': '',
        'month': period_start.strftime('%Y-%m'),
        'period_start': period_start,
        'period_end': period_end,
        'batches': created_batches,
    }, status=status.HTTP_201_CREATED)


@api_view(['GET'])
@permission_classes([AllowAny])
def admin_list_vendor_payout_batches(request):
    """
    列出 Vendor 貨款月結單。
    """
    _admin_obj, err = require_admin_role(
        request,
        FINANCE_ADMIN_ROLES,
        source='query'
    )
    if err:
        return err

    vendor_id = request.query_params.get(
        'vendor_id'
    )

    requested_status = request.query_params.get(
        'status'
    )

    month_value = request.query_params.get(
        'month'
    )

    qs = (
        VendorPayoutBatch.objects
        .select_related(
            'vendor',
            'confirmed_by',
        )
        .prefetch_related(
            'receivables__order'
        )
        .order_by(
            '-period_start',
            '-created_at',
        )
    )

    if vendor_id:
        qs = qs.filter(
            vendor_id=vendor_id
        )

    if requested_status:
        qs = qs.filter(
            status=requested_status
        )

    if month_value:
        try:
            period_start, period_end = (
                _month_bounds(month_value)
            )
        except ValueError as exc:
            return Response({
                'success': False,
                'err': str(exc)
            }, status=status.HTTP_400_BAD_REQUEST)

        qs = qs.filter(
            period_start=period_start,
            period_end=period_end,
        )

    rows = []

    for batch in qs[:300]:
        rows.append({
            'Batch_id': batch.batch_id,
            'Vendor_id': batch.vendor_id,
            'Vendor_name': batch.vendor.company_name,
            'Batch_type': batch.batch_type,
            'Sequence': batch.sequence,
            'Display_label': (
                '正式月結'
                if batch.batch_type == 'regular'
                else f'補結算 #{batch.sequence}'
            ),

            'Month': batch.period_start.strftime(
                '%Y-%m'
            ),

            'Period_start': batch.period_start,
            'Period_end': batch.period_end,

            'Receivable_count': (
                batch.receivables.count()
            ),

            'Goods_amount': float(
                batch.goods_amount or 0
            ),

            'Shipping_amount': float(
                batch.shipping_amount or 0
            ),

            'Adjustment_amount': float(
                batch.adjustment_amount or 0
            ),

            'Amount_due': float(
                batch.amount_due or 0
            ),

            'Amount_paid': float(
                batch.amount_paid or 0
            ),

            'Outstanding_amount': float(
                batch.outstanding_amount or 0
            ),

            'Status': batch.status,

            'Scheduled_payout_date': (
                batch.scheduled_payout_date
            ),

            'Paid_at': batch.paid_at,

            'Bank_code': (
                batch.destination_bank_code
                or ''
            ),

            'Bank_account_last5': (
                batch.destination_account_last5
                or ''
            ),

            'Bank_account_name': (
                batch.destination_account_name
                or ''
            ),

            'Transaction_reference': (
                batch.transaction_reference
                or ''
            ),

            'Created_at': batch.created_at,
            **payout_batch_deductions(batch),
        })

    return Response({
        'success': True,
        'err': '',
        'batches': rows,
    }, status=status.HTTP_200_OK)


@api_view(['POST'])
@permission_classes([AllowAny])
def admin_confirm_vendor_payout_batch(request):
    """
    確認一張 Vendor 貨款月結單是否已完成匯款。

    POST:
      {
        "Admin_id": 1,
        "batch_id": 123,
        "status": "completed",
        "transaction_reference": "BANK-...",
        "Password": "...",
        "Agree": true,
        "Signature_image": "data:image/png;base64,..."
      }

    必須完成電子簽核（Password / Agree / Signature_image）。
    """
    admin_obj, err = require_admin_role(
        request,
        FINANCE_ADMIN_ROLES,
        source='data'
    )
    if err:
        return err

    signature_png, err = validate_signature_request(
        request,
        admin_obj
    )
    if err:
        return err

    batch_id = request.data.get(
        'batch_id'
    )

    new_status = request.data.get(
        'status'
    )

    transaction_reference = (
        request.data.get(
            'transaction_reference'
        )
        or request.data.get(
            'reference_no'
        )
        or ''
    ).strip()

    action_reason = (
        request.data.get(
            'Action_reason'
        )
        or ''
    )

    if not batch_id:
        return Response({
            'success': False,
            'err': 'batch_id 為必填'
        }, status=status.HTTP_400_BAD_REQUEST)

    status_map = {
        'completed': 'paid',
        'confirmed': 'paid',
        'paid': 'paid',
        'failed': 'failed',
        'cancelled': 'cancelled',
    }

    target_status = status_map.get(
        new_status
    )

    if not target_status:
        return Response({
            'success': False,
            'err': (
                'status 必須是 '
                'completed/confirmed/paid、'
                'failed 或 cancelled'
            )
        }, status=status.HTTP_400_BAD_REQUEST)

    stored_image, err = store_signature_image(
        signature_png,
        'vendor_payout_batch',
        batch_id
    )
    if err:
        return err

    try:
        with transaction.atomic():
            batch = (
                VendorPayoutBatch.objects
                .select_for_update()
                .select_related('vendor')
                .get(batch_id=batch_id)
            )

            if batch.status == 'paid':
                return Response({
                    'success': False,
                    'err': '此貨款月結單已完成撥款'
                }, status=status.HTTP_400_BAD_REQUEST)

            if transaction_reference:
                batch.transaction_reference = (
                    transaction_reference
                )

            previous_status = batch.status
            batch.status = target_status

            if target_status == 'paid':
                batch.paid_at = timezone.now()
                batch.confirmed_by = admin_obj

            else:
                batch.paid_at = None

            batch.note = action_reason

            batch.save(update_fields=[
                'status',
                'transaction_reference',
                'paid_at',
                'confirmed_by',
                'note',
                'updated_at',
            ])

            if target_status == 'paid':
                batch.receivables.update(
                    status='paid',
                    paid_at=batch.paid_at,
                )

            elif target_status in (
                'failed',
                'cancelled',
            ):
                # 月結單仍保留供稽核；
                # 明細也仍掛在原批次，不重新進其他月份。
                batch.receivables.update(
                    status='included',
                    paid_at=None,
                )

            signature = create_payout_signature(
                request,
                admin_obj,
                payout_type='vendor_payout_batch',
                payout_ref_id=batch.batch_id,
                action=(
                    'completed'
                    if target_status == 'paid'
                    else target_status
                ),
                amount=batch.amount_due,
                payee_name=batch.vendor.company_name,
                payload={
                    'batch_id': batch.batch_id,
                    'vendor_id': batch.vendor_id,
                    'vendor_name': batch.vendor.company_name,
                    'period_start': str(batch.period_start),
                    'period_end': str(batch.period_end),
                    'batch_type': batch.batch_type,
                    'sequence': batch.sequence,
                    'goods_amount': str(batch.goods_amount),
                    'shipping_amount': str(batch.shipping_amount),
                    'adjustment_amount': str(batch.adjustment_amount),
                    'amount_due': str(batch.amount_due),
                    'payout_method': batch.payout_method,
                    'destination_bank_code': batch.destination_bank_code or '',
                    'destination_account_last5': batch.destination_account_last5 or '',
                    'destination_account_name': batch.destination_account_name or '',
                    'transaction_reference': batch.transaction_reference or '',
                    'previous_status': previous_status,
                    'new_status': target_status,
                    'note': action_reason,
                },
                stored_image=stored_image,
            )

            AdminAuditLogs.objects.create(
                admin_id=admin_obj,
                action_type=(
                    'confirm_vendor_monthly_payout'
                    if target_status == 'paid'
                    else 'vendor_monthly_payout_failed'
                ),
                vendor=batch.vendor,
                tasks_id=str(
                    batch.batch_id
                ),
                action_reason=(
                    (
                        action_reason
                        or (
                            f'Vendor 貨款月結單 '
                            f'#{batch.batch_id} '
                            f'標記為 {target_status}，'
                            f'金額 NT$ {batch.amount_due}'
                        )
                    )
                    + f'（電子簽核 #{signature.signature_id}）'
                ),
            )

        return Response({
            'success': True,
            'err': '',
            'batch_id': batch.batch_id,
            'status': batch.status,
            'amount_due': float(
                batch.amount_due
            ),
            'paid_at': batch.paid_at,
            'transaction_reference': (
                batch.transaction_reference
            ),
            'signature_id': signature.signature_id,
        }, status=status.HTTP_200_OK)

    except VendorPayoutBatch.DoesNotExist:
        return Response({
            'success': False,
            'err': '找不到此 Vendor 貨款月結單'
        }, status=status.HTTP_404_NOT_FOUND)


# --------------------------------------------------------------------------
# 舊 0052 單筆撥款 API：保留名稱避免舊前端暫時 404，但停止建立新單筆撥款。
# --------------------------------------------------------------------------

@api_view(['POST'])
@permission_classes([AllowAny])
def admin_create_vendor_receivable_payout(request):
    return Response({
        'success': False,
        'err': (
            '貨款已改為月結制，'
            '請使用 VendorPayoutBatch 月結功能，'
            '不再逐筆建立 VendorReceivablePayout。'
        )
    }, status=status.HTTP_410_GONE)


@api_view(['POST'])
@permission_classes([AllowAny])
def admin_confirm_vendor_receivable_payout(request):
    return Response({
        'success': False,
        'err': (
            '貨款已改為月結制。'
            '舊單筆 VendorReceivablePayout '
            '僅保留歷史資料。'
        )
    }, status=status.HTTP_410_GONE)
