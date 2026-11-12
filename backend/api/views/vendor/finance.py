"""廠商月結財務：貨款明細、月結單"""
from api.bank_accounts import mask_bank_account
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework import status

from api.product_options import item_display_name
from django.db.models import Sum
from decimal import Decimal


from api.models import (
    Vendor, VendorReceivable, VendorPayoutBatch, VendorPayoutAdjustment,
)
from ..platform import (
    _refunded_quantity,
    payout_batch_deductions,
    serialize_adjustment,
)






# ==============================================================================
# Vendor 月結財務
#
# ShareBuy 代收消費者貨款，依跟廠商談好的成本價每月撥款給廠商：
#   VendorReceivable      = 每張訂單貨款明細（件數 × 成本價）
#   VendorPayoutBatch     = 每月貨款月結單
# 不向廠商收服務費。
# ==============================================================================


def _vendor_receivable_legacy_paid_amount(receivable):
    """
    相容 0052 前後已存在的舊單筆 VendorReceivablePayout。
    新月結資料不再建立新的單筆 payout。
    """
    return (
        receivable.payouts
        .filter(status='confirmed')
        .aggregate(total=Sum('amount'))['total']
        or Decimal('0.00')
    )


def _vendor_batch_paid_amount(batch):
    return (
        Decimal(str(batch.amount_due or 0))
        if batch.status == 'paid'
        else Decimal('0.00')
    )


@api_view(["GET"])
@permission_classes([AllowAny])
def get_vendor_receivable_overview(request):
    """
    Vendor 貨款月結總覽。

    舊 Finance.jsx 仍會讀：
      pending_goods_amount
      eligible_goods_amount
      payout_pending_amount
      paid_goods_amount

    所以先保留這些欄位，但語意改成月結制：
      pending_goods_amount:
          尚未取得月結資格的貨款
      eligible_goods_amount:
          已取得資格、尚未被納入月結批次的貨款
      payout_pending_amount:
          已產生月結單、平台尚未完成匯款的貨款
      paid_goods_amount:
          已完成月結匯款的貨款
    """
    vendor_id = request.query_params.get("vendor_id")

    if not vendor_id:
        return Response({
            "success": False,
            "err": "vendor_id is required"
        }, status=status.HTTP_400_BAD_REQUEST)

    try:
        vendor = Vendor.objects.get(vendor_id=vendor_id)
    except Vendor.DoesNotExist:
        return Response({
            "success": False,
            "err": "Vendor not found"
        }, status=status.HTTP_404_NOT_FOUND)

    receivables = (
        VendorReceivable.objects
        .filter(vendor=vendor)
        .select_related('payout_batch', 'order')
        .prefetch_related('payouts')
        .order_by('-created_at')
    )

    pending_amount = Decimal('0.00')
    eligible_amount = Decimal('0.00')
    paid_amount = Decimal('0.00')

    pending_count = 0
    eligible_count = 0

    for receivable in receivables:
        amount_due = Decimal(str(receivable.amount_due or 0))

        # 已經納入月結批次的 receivable，金額統一由下方
        # VendorPayoutBatch 彙總，避免 paid batch 被重複計算兩次。
        if receivable.payout_batch_id:
            continue

        legacy_paid = _vendor_receivable_legacy_paid_amount(
            receivable
        )

        if legacy_paid > 0:
            paid_amount += min(
                amount_due,
                legacy_paid
            )

        outstanding = max(
            Decimal('0.00'),
            amount_due - legacy_paid
        )

        if outstanding <= 0:
            continue

        if receivable.status in ('eligible', 'adjusted'):
            eligible_amount += outstanding
            eligible_count += 1
        elif receivable.status not in (
            'refunded',
            'cancelled',
            'paid',
        ):
            pending_amount += outstanding
            pending_count += 1

    payout_batches = (
        VendorPayoutBatch.objects
        .filter(vendor=vendor)
        .order_by('-period_start', '-created_at')
    )

    payout_pending_amount = Decimal('0.00')
    payout_pending_count = 0
    batch_paid_amount = Decimal('0.00')

    for batch in payout_batches:
        amount_due = Decimal(
            str(batch.amount_due or 0)
        )

        if batch.status == 'paid':
            batch_paid_amount += amount_due

        elif batch.status in (
            'draft',
            'ready',
            'failed',
            'adjusted',
        ):
            payout_pending_amount += amount_due
            payout_pending_count += 1

    # 已進 batch 的 receivable 在上面的 receivable loop 全部略過，
    # 因此 paid 金額只由 batch 統一計算一次。
    paid_amount = (
        paid_amount
        + batch_paid_amount
    )

    latest_batch = payout_batches.first()

    return Response({
        "success": True,
        "err": "",

        # 舊版前端相容欄位
        "pending_goods_amount": float(
            pending_amount
        ),
        "eligible_goods_amount": float(
            eligible_amount
        ),
        "payout_pending_amount": float(
            payout_pending_amount
        ),
        "paid_goods_amount": float(
            paid_amount
        ),
        "pending_count": pending_count,
        "eligible_count": eligible_count,
        "payout_pending_count": payout_pending_count,

        # 月結版欄位
        "monthly_payout_enabled": True,
        "latest_batch_id": (
            latest_batch.batch_id
            if latest_batch else None
        ),
        "latest_batch_month": (
            latest_batch.period_start.strftime('%Y-%m')
            if latest_batch else None
        ),
        "latest_batch_status": (
            latest_batch.status
            if latest_batch else None
        ),
        "latest_batch_amount": (
            float(latest_batch.amount_due or 0)
            if latest_batch else 0
        ),
        "latest_scheduled_payout_date": (
            latest_batch.scheduled_payout_date
            if latest_batch else None
        ),

        "hasBankAccount": bool(
            vendor.bank_account
        ),
        "bank_display": (
            f"{vendor.bank_code} {mask_bank_account(vendor.bank_account)}"
            if vendor.bank_account
            else "未設定"
        ),
        "bank_account_name": (
            vendor.bank_account_name
            or ""
        ),
    }, status=status.HTTP_200_OK)


def _vendor_receivable_items(receivable):
    """
    一筆貨款的計算明細：這張訂單裡屬於該廠商的每個品項 件數 × 成本價。
    廠商用來核對每月撥款；成本價是訂單完成當下的快照（OrderItem.unit_cost）。
    """
    rows = []
    for item in receivable.order.items.all():
        if not item.product or item.product.vendor_id != receivable.vendor_id:
            continue
        refunded = _refunded_quantity(item)
        quantity = max(0, (item.quantity or 0) - refunded)
        unit_cost = item.unit_cost
        rows.append({
            "product_name": item_display_name(item),
            "quantity": item.quantity or 0,
            "refunded_quantity": refunded,
            "unit_cost": float(unit_cost) if unit_cost is not None else None,
            "line_amount": float(unit_cost * quantity) if unit_cost is not None else None,
        })
    return rows


@api_view(["GET"])
@permission_classes([AllowAny])
def get_vendor_receivables(request):
    """
    Vendor 貨款月結與訂單明細。

    新前端主要使用 `batches`。
    `receivables` 保留逐訂單明細，用於展開某一期月結或歷史稽核。
    """
    vendor_id = request.query_params.get("vendor_id")

    if not vendor_id:
        return Response({
            "success": False,
            "err": "vendor_id is required"
        }, status=status.HTTP_400_BAD_REQUEST)

    try:
        vendor = Vendor.objects.get(
            vendor_id=vendor_id
        )
    except Vendor.DoesNotExist:
        return Response({
            "success": False,
            "err": "Vendor not found"
        }, status=status.HTTP_404_NOT_FOUND)

    batches = (
        VendorPayoutBatch.objects
        .filter(vendor=vendor)
        .prefetch_related(
            'receivables__order__items__product',
            'receivables__order__items__return_requests',
        )
        .order_by(
            '-period_start',
            '-created_at',
        )
    )

    batch_rows = []

    for batch in batches:
        detail_rows = []

        for receivable in (
            batch.receivables
            .all()
            .order_by('-eligible_at')
        ):
            detail_rows.append({
                "receivable_id": (
                    receivable.receivable_id
                ),
                "order_id": str(
                    receivable.order_id
                ),
                "goods_amount": float(
                    receivable.goods_amount or 0
                ),
                "shipping_amount": float(
                    receivable.shipping_amount or 0
                ),
                "adjustment_amount": float(
                    receivable.adjustment_amount or 0
                ),
                "amount_due": float(
                    receivable.amount_due or 0
                ),
                "eligible_at": (
                    receivable.eligible_at
                ),
                "status": (
                    receivable.status
                ),
                "items": _vendor_receivable_items(receivable),
            })

        batch_rows.append({
            "batch_id": batch.batch_id,
            "month": (
                batch.period_start.strftime(
                    '%Y-%m'
                )
            ),
            "period_start": batch.period_start,
            "period_end": batch.period_end,
            "receivable_count": len(
                detail_rows
            ),
            "goods_amount": float(
                batch.goods_amount or 0
            ),
            "shipping_amount": float(
                batch.shipping_amount or 0
            ),
            "adjustment_amount": float(
                batch.adjustment_amount or 0
            ),
            "amount_due": float(
                batch.amount_due or 0
            ),
            "amount_paid": float(
                _vendor_batch_paid_amount(
                    batch
                )
            ),
            "outstanding_amount": (
                0.0
                if batch.status == 'paid'
                else float(
                    batch.amount_due or 0
                )
            ),
            "status": batch.status,
            "scheduled_payout_date": (
                batch.scheduled_payout_date
            ),
            "paid_at": batch.paid_at,
            "transaction_reference": (
                batch.transaction_reference
            ),
            "bank_code": (
                batch.destination_bank_code
                or ''
            ),
            "bank_account_last5": (
                batch.destination_account_last5
                or ''
            ),
            "bank_account_name": (
                batch.destination_account_name
                or ''
            ),
            "created_at": batch.created_at,
            "receivables": detail_rows,
            # 這期扣了哪些（退貨扣回貨款、退貨運費、金流手續費）與手續費發票
            **{key.lower(): value for key, value in payout_batch_deductions(batch).items()},
        })

    # 尚未納入月結的逐訂單貨款
    unbatched = (
        VendorReceivable.objects
        .filter(
            vendor=vendor,
            payout_batch__isnull=True,
        )
        .select_related('order')
        .prefetch_related(
            'payouts',
            'order__items__product',
            'order__items__return_requests',
        )
        .order_by('-created_at')
    )

    receivable_rows = []

    for receivable in unbatched:
        legacy_paid = (
            _vendor_receivable_legacy_paid_amount(
                receivable
            )
        )

        outstanding = max(
            Decimal('0.00'),
            Decimal(
                str(
                    receivable.amount_due
                    or 0
                )
            ) - legacy_paid
        )

        receivable_rows.append({
            "receivable_id": (
                receivable.receivable_id
            ),
            "order_id": str(
                receivable.order_id
            ),
            "goods_amount": float(
                receivable.goods_amount or 0
            ),
            "shipping_amount": float(
                receivable.shipping_amount or 0
            ),
            "adjustment_amount": float(
                receivable.adjustment_amount or 0
            ),
            "amount_due": float(
                receivable.amount_due or 0
            ),
            "amount_paid": float(
                legacy_paid
            ),
            "outstanding_amount": float(
                outstanding
            ),
            "eligible_at": (
                receivable.eligible_at
            ),
            "paid_at": receivable.paid_at,
            "status": receivable.status,
            "created_at": (
                receivable.created_at
            ),
            "items": _vendor_receivable_items(receivable),
        })

    # 還沒扣的調整項：會在下一張月結單扣除
    pending_adjustments = [
        serialize_adjustment(adjustment)
        for adjustment in (
            VendorPayoutAdjustment.objects
            .filter(vendor=vendor, applied_batch__isnull=True)
            .select_related('return_request')
            .order_by('created_at')
        )
    ]

    return Response({
        "success": True,
        "err": "",
        "monthly_payout_enabled": True,
        "batches": batch_rows,
        "receivables": receivable_rows,
        "pending_adjustments": pending_adjustments,
    }, status=status.HTTP_200_OK)


@api_view(["POST"])
@permission_classes([AllowAny])
def vendor_request_payout(request):
    """
    舊 API 相容端點。

    貨款已改成月結制：
    Vendor 不需要，也不能自行提出貨款提領申請。
    """
    return Response({
        "success": False,
        "err": (
            "貨款採月結制，由 ShareBuy 依每月貨款月結單主動撥付；"
            "廠商不需自行申請提領。"
        )
    }, status=status.HTTP_410_GONE)
