# api/views/vendor_reports.py
"""
廠商端報表與 CSV 匯出。

GET /vendor/report/summary?vendor_id=&start_date=&end_date=
    一次回傳銷售、訂單、結算三個報表（日期區間預設最近 30 天）
GET /vendor/report/export?vendor_id=&type=&start_date=&end_date=[&...]
    匯出 CSV，type：
    - sales_daily / sales_products（可加 campaign_id）：成效分析頁的匯出
    - product_performance（可加 campaign_id，日期可不帶 = 不限）：成效分析頁「商品成效明細」
    - orders（可加 shipping_status 或 shipping_group=unshipped/shipped）：訂單管理頁的匯出
    - settlement（可加 status_group=unpaid/paid/refunded）：金流管理頁的匯出
    原本獨立的「報表」頁已拿掉，匯出功能分散回各自的頁面。

日期依據：
- 銷售、訂單：訂單建立時間（Order.created_at，台灣時間）。退款也歸在原訂單的日期，
  這樣同一個區間的「銷售額 − 退款 = 淨額」才對得起來。
- 結算：貨款建立時間（VendorReceivable.created_at = 訂單完成、開始計算貨款的時間）；
  月結單則列出結算期間跟日期區間有重疊的那幾張。

所有金額都只算這個廠商自己的商品（OrderItem.subtotal），不含運費、不含同一張訂單裡
其他廠商的商品。付款失敗（或形同失敗）的訂單跟訂單列表一樣直接排除。

這支檔案刻意不 import api.views.vendor（vendor.py 反過來 import 這裡的日期工具），
避免 circular import。
"""
import csv
import io
from collections import OrderedDict, defaultdict
from datetime import datetime, time, timedelta
from decimal import Decimal

from django.core.exceptions import ValidationError as DjangoValidationError
from django.http import HttpResponse
from django.utils import timezone
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from api.models import (
    Address,
    CampaignProduct,
    Campaigns,
    Earnings,
    Order,
    OrderItem,
    ProductBundleItem,
    ReturnRequest,
    ShipmentInfo,
    Vendor,
    VendorPayoutBatch,
    VendorReceivable,
)
from api.erp_api import item_cost_amount, item_unit_cost
from api.views.constants import has_unresolved_return_request
from payments.services import is_payment_effectively_failed, pick_relevant_payment
from api.product_options import item_display_name, item_vendor_sku


REPORT_DEFAULT_DAYS = 30
REPORT_MAX_DAYS = 366
# 已付款但超過這麼多天還沒出貨，報表上標成「出貨逾期」
SHIPPING_OVERDUE_DAYS = 3

# 曾經付款成功的狀態（refunded 代表付過錢、後來退款）
PAID_PAYMENT_STATUSES = ("paid", "completed", "refunded")

ZERO = Decimal("0.00")

SHIPPING_STATUS_LABELS = {
    "unshipped": "待出貨",
    "preparing": "備貨中",
    "shipped": "已出貨",
    "delivered": "已送達",
    "cancelled": "已取消",
}

PAYMENT_STATUS_LABELS = {
    "pending": "待付款",
    "unpaid": "未付款",
    "paid": "已付款",
    "completed": "已付款",
    "failed": "付款失敗",
    "refunded": "已退款",
    "refund_pending": "待退款",
    "cancelled": "已取消",
}

ORDER_STATUS_LABELS = {
    "pending": "處理中",
    "processing": "處理中",
    "cancel_requested": "買家申請取消",
    "completed": "已完成",
    "cancelled": "已取消",
}

RECEIVABLE_STATUS_LABELS = {
    "pending": "等待結算資格",
    "cost_missing": "待平台設定成本價",
    "eligible": "等待月結",
    "adjusted": "等待月結（已調整）",
    "included": "已納入月結",
    "payout_pending": "月結撥款處理中",
    "partially_paid": "部分撥款",
    "paid": "已撥款",
    "refunded": "已退款",
    "cancelled": "已取消",
}

BATCH_STATUS_LABELS = {
    "draft": "月結建立中",
    "ready": "待撥款",
    "paid": "已撥款",
    "failed": "撥款失敗",
    "cancelled": "已取消",
    "adjusted": "已調整",
}

EXPORT_TYPES = {
    "sales_daily": "銷售日報",
    "sales_products": "商品銷售",
    "product_performance": "商品成效",
    "orders": "訂單明細",
    "settlement": "結算明細",
}

# 訂單匯出的出貨分類（訂單管理頁「匯出 CSV」的選項）
# - unshipped：還要出貨的訂單（待出貨＋備貨中），只含已付款、沒被取消的，可直接當出貨清單
# - shipped：已經寄出的訂單（已出貨＋已送達）
SHIPPING_GROUPS = {
    "unshipped": ("unshipped", "preparing"),
    "shipped": ("shipped", "delivered"),
}

# 結算匯出的狀態分類（金流管理頁「匯出 CSV」的選項）
SETTLEMENT_STATUS_GROUPS = {
    "unpaid": lambda status_value: status_value not in ("paid", "refunded", "cancelled"),
    "paid": lambda status_value: status_value == "paid",
    "refunded": lambda status_value: status_value in ("refunded", "cancelled"),
}


# ──────────────────────────────────────────────
# 日期區間
# ──────────────────────────────────────────────

def _parse_date(value, field_label):
    try:
        return datetime.strptime(str(value).strip(), "%Y-%m-%d").date()
    except (TypeError, ValueError):
        raise ValueError(f"{field_label}格式必須為 YYYY-MM-DD")


def _day_start(day):
    return timezone.make_aware(
        datetime.combine(day, time.min),
        timezone.get_current_timezone(),
    )


def parse_optional_date_range(start_value, end_value):
    """
    給訂單列表用：兩個都沒帶就不篩選，回傳 (None, None)。
    有帶的話回傳 (起始時間, 結束日隔天 00:00)，查詢用 >= 起始、< 結束（含頭含尾）。
    只帶其中一邊也可以（例如只篩「某天以後」）。
    """
    start_value = (start_value or "").strip()
    end_value = (end_value or "").strip()

    start_day = _parse_date(start_value, "開始日期") if start_value else None
    end_day = _parse_date(end_value, "結束日期") if end_value else None

    if start_day and end_day and start_day > end_day:
        raise ValueError("開始日期不能晚於結束日期")

    return (
        _day_start(start_day) if start_day else None,
        _day_start(end_day + timedelta(days=1)) if end_day else None,
    )


def parse_report_date_range(start_value, end_value):
    """
    給報表用：沒帶就是最近 REPORT_DEFAULT_DAYS 天（含今天），區間最長 REPORT_MAX_DAYS 天。
    回傳 (start_day, end_day, start_dt, end_dt_exclusive)。
    """
    today = timezone.localdate()

    start_value = (start_value or "").strip()
    end_value = (end_value or "").strip()

    end_day = _parse_date(end_value, "結束日期") if end_value else today
    start_day = (
        _parse_date(start_value, "開始日期")
        if start_value
        else end_day - timedelta(days=REPORT_DEFAULT_DAYS - 1)
    )

    if start_day > end_day:
        raise ValueError("開始日期不能晚於結束日期")

    if (end_day - start_day).days + 1 > REPORT_MAX_DAYS:
        raise ValueError(f"日期區間最長 {REPORT_MAX_DAYS} 天")

    return (
        start_day,
        end_day,
        _day_start(start_day),
        _day_start(end_day + timedelta(days=1)),
    )


# ──────────────────────────────────────────────
# 共用資料
# ──────────────────────────────────────────────

def _money(value):
    return Decimal(str(value or 0))


def _local_date(value):
    return timezone.localtime(value).date() if value else None


def _iso(value):
    return value.isoformat() if value else None


def _vendor_items_in_range(vendor_id, start_dt, end_dt, shipping_status=None, product_ids=None):
    """
    這個廠商在日期區間內下單的品項（只有自家商品），已排除付款失敗的訂單。
    start_dt / end_dt 可以是 None（不限）；product_ids 可限定商品（例如某個活動綁定的商品）。
    shipping_status 可以是單一狀態字串，或多個狀態的 list/tuple。
    回傳 (items, orders_by_id)，orders_by_id 依下單時間由新到舊排序。
    """
    items_qs = (
        OrderItem.objects
        .filter(product__vendor_id=vendor_id)
        .select_related("order", "product")
        # 同一張訂單裡的品項依商品編號、選項順序排（跟廠商訂單列表一致），匯出的順序才固定
        .order_by("-order__created_at", "order_id", "product_id", "option__sort_order", "option_id")
    )

    if start_dt:
        items_qs = items_qs.filter(order__created_at__gte=start_dt)
    if end_dt:
        items_qs = items_qs.filter(order__created_at__lt=end_dt)
    if shipping_status:
        if isinstance(shipping_status, str):
            items_qs = items_qs.filter(order__shipping_status=shipping_status)
        else:
            items_qs = items_qs.filter(order__shipping_status__in=list(shipping_status))
    if product_ids is not None:
        items_qs = items_qs.filter(product_id__in=list(product_ids))

    items = list(items_qs)
    order_ids = {item.order_id for item in items}

    failed_order_ids = set()
    for order in (
        Order.objects
        .filter(order_id__in=order_ids)
        .prefetch_related("payment_transactions")
    ):
        payment_tx = pick_relevant_payment(order.payment_transactions.all())
        if payment_tx and is_payment_effectively_failed(payment_tx):
            failed_order_ids.add(order.order_id)

    items = [item for item in items if item.order_id not in failed_order_ids]

    orders_by_id = OrderedDict()
    for item in items:
        orders_by_id.setdefault(item.order_id, item.order)

    return items, orders_by_id


def _refund_by_item(vendor_id, items, orders_by_id):
    """
    {order_item_id: 已退款金額}，只算這個廠商的商品，金額不會超過該品項小計。

    - 單品項退貨（ReturnRequest.order_item 有值）：直接記在那個品項上。
    - 整張訂單退款（order_item 為空）或訂單 payment_status 已是 refunded：
      依品項小計比例分攤到這個廠商的品項，總額不超過廠商在這張訂單的小計
      （所以運費、其他廠商的商品不會算進來）。
    """
    items_by_order = defaultdict(list)
    for item in items:
        items_by_order[item.order_id].append(item)

    refunds = defaultdict(lambda: ZERO)
    whole_order_refund = defaultdict(lambda: ZERO)

    for return_request in (
        ReturnRequest.objects
        .filter(order_id__in=list(orders_by_id), status="refunded")
        .select_related("order_item__product")
    ):
        amount = _money(return_request.refunded_amount)
        if amount <= 0:
            continue

        if return_request.order_item_id:
            order_item = return_request.order_item
            if order_item and order_item.product and order_item.product.vendor_id == vendor_id:
                refunds[order_item.order_item_id] += amount
        else:
            whole_order_refund[return_request.order_id] += amount

    for order_id, order in orders_by_id.items():
        order_items = items_by_order[order_id]
        vendor_subtotal = sum((_money(item.subtotal) for item in order_items), ZERO)
        if vendor_subtotal <= 0:
            continue

        to_allocate = whole_order_refund.get(order_id, ZERO)
        if order.payment_status == "refunded":
            # 整張訂單已退款但沒有對應的退貨單（例如平台判定爭議後退款），視為全額退款
            to_allocate = vendor_subtotal
        to_allocate = min(to_allocate, vendor_subtotal)

        if to_allocate > 0:
            allocated = ZERO
            for index, item in enumerate(order_items):
                if index == len(order_items) - 1:
                    share = to_allocate - allocated
                else:
                    share = (to_allocate * _money(item.subtotal) / vendor_subtotal).quantize(Decimal("0.01"))
                allocated += share
                refunds[item.order_item_id] += share

        for item in order_items:
            refunds[item.order_item_id] = min(refunds[item.order_item_id], _money(item.subtotal))

    return refunds


def _counts_as_sale(order):
    """付過款、而且沒被取消的訂單才算銷售。"""
    return (
        order.payment_status in PAID_PAYMENT_STATUSES
        and order.order_status != "cancelled"
    )


# ──────────────────────────────────────────────
# 報表計算
# ──────────────────────────────────────────────

def build_sales_report(vendor_id, start_day, end_day, items, orders_by_id):
    refunds = _refund_by_item(vendor_id, items, orders_by_id)

    daily = OrderedDict()
    day = start_day
    while day <= end_day:
        daily[day] = {
            "date": day.isoformat(),
            "order_ids": set(),
            "quantity": 0,
            "gross_sales": ZERO,
            "refund_amount": ZERO,
        }
        day += timedelta(days=1)

    products = OrderedDict()

    for item in items:
        order = item.order
        if not _counts_as_sale(order):
            continue

        subtotal = _money(item.subtotal)
        refund = refunds.get(item.order_item_id, ZERO)
        order_day = _local_date(order.created_at)

        row = daily.get(order_day)
        if row is not None:
            row["order_ids"].add(order.order_id)
            row["quantity"] += item.quantity or 0
            row["gross_sales"] += subtotal
            row["refund_amount"] += refund

        product_row = products.setdefault(item.product_id, {
            "product_id": item.product_id,
            "product_name": item.product.product_name,
            "is_bundle": bool(item.product.is_bundle),
            "order_ids": set(),
            "quantity": 0,
            "gross_sales": ZERO,
            "refund_amount": ZERO,
        })
        product_row["order_ids"].add(order.order_id)
        product_row["quantity"] += item.quantity or 0
        product_row["gross_sales"] += subtotal
        product_row["refund_amount"] += refund

    def finish(row):
        net = row["gross_sales"] - row["refund_amount"]
        result = {key: value for key, value in row.items() if key != "order_ids"}
        result["order_count"] = len(row["order_ids"])
        result["gross_sales"] = float(row["gross_sales"])
        result["refund_amount"] = float(row["refund_amount"])
        result["net_sales"] = float(net)
        return result

    daily_rows = [finish(row) for row in daily.values()]
    product_rows = sorted(
        (finish(row) for row in products.values()),
        key=lambda row: row["net_sales"],
        reverse=True,
    )

    sale_order_ids = set()
    for row in daily.values():
        sale_order_ids |= row["order_ids"]

    gross = sum((row["gross_sales"] for row in daily.values()), ZERO)
    refund = sum((row["refund_amount"] for row in daily.values()), ZERO)
    order_count = len(sale_order_ids)

    return {
        "totals": {
            "order_count": order_count,
            "quantity": sum(row["quantity"] for row in daily.values()),
            "gross_sales": float(gross),
            "refund_amount": float(refund),
            "net_sales": float(gross - refund),
            "average_order_value": float(
                (gross / order_count).quantize(Decimal("0.01")) if order_count else ZERO
            ),
        },
        "daily": daily_rows,
        "products": product_rows,
    }


def _shipments_by_order(order_ids):
    return {
        shipment.order_id: shipment
        for shipment in ShipmentInfo.objects.filter(order_id__in=list(order_ids))
    }


def build_orders_report(orders_by_id, shipments=None):
    now = timezone.now()
    overdue_before = now - timedelta(days=SHIPPING_OVERDUE_DAYS)

    by_shipping = OrderedDict((key, 0) for key in SHIPPING_STATUS_LABELS)
    by_payment = defaultdict(int)

    cancel_requested = 0
    cancelled = 0
    unpaid = 0
    awaiting_shipment = 0
    overdue_shipment = 0
    ship_hours = []

    for order in orders_by_id.values():
        by_shipping[order.shipping_status] = by_shipping.get(order.shipping_status, 0) + 1
        by_payment[order.payment_status] += 1

        if order.order_status == "cancel_requested":
            cancel_requested += 1
        if order.order_status == "cancelled" or order.shipping_status == "cancelled":
            cancelled += 1
            continue
        if order.payment_status not in PAID_PAYMENT_STATUSES:
            unpaid += 1
            continue

        if order.shipping_status in ("unshipped", "preparing"):
            awaiting_shipment += 1
            if order.created_at and order.created_at < overdue_before:
                overdue_shipment += 1

        shipment = (shipments or {}).get(order.order_id)
        shipped_at = shipment.shipped_at if shipment else None
        if shipped_at and order.created_at:
            ship_hours.append((shipped_at - order.created_at).total_seconds() / 3600)

    return {
        "totals": {
            "order_count": len(orders_by_id),
            "awaiting_shipment": awaiting_shipment,
            "overdue_shipment": overdue_shipment,
            "overdue_days": SHIPPING_OVERDUE_DAYS,
            "cancel_requested": cancel_requested,
            "cancelled": cancelled,
            "unpaid": unpaid,
            "average_ship_hours": (
                round(sum(ship_hours) / len(ship_hours), 1) if ship_hours else None
            ),
        },
        "by_shipping_status": [
            {"status": key, "label": SHIPPING_STATUS_LABELS.get(key, key), "count": count}
            for key, count in by_shipping.items()
        ],
        "by_payment_status": [
            {"status": key, "label": PAYMENT_STATUS_LABELS.get(key, key), "count": count}
            for key, count in sorted(by_payment.items())
        ],
    }


def _commission_by_item(sale_items):
    """
    {order_item_id: KOC 分潤}。

    分潤（Earnings）是一張訂單、一個 KOC 任務一筆，計算基礎是該任務活動綁定的商品小計
    （見 platform.calculate_order_commission）。這裡把每筆分潤依小計比例攤回那張訂單裡
    屬於該活動、又是這個廠商的品項，所以：
    - 只算日期區間內、真的算進銷售的訂單（日期篩選有效）
    - 同一筆分潤只會攤一次，不會因為一個活動有好幾個商品就重複加總
    - 已被退款取消的分潤（status=cancelled）不算；部分退款後的 amount 已經是扣完的金額
    """
    items_by_order = defaultdict(list)
    for item in sale_items:
        items_by_order[item.order_id].append(item)

    coupon_order_ids = [
        order_id for order_id, items in items_by_order.items()
        if (items[0].order.promotion_code or "").strip()
    ]
    if not coupon_order_ids:
        return {}

    earnings = list(
        Earnings.objects
        .filter(order_id__in=coupon_order_ids)
        .exclude(status="cancelled")
        .select_related("kocmission__application")
    )

    campaign_ids = {
        earning.kocmission.application.campaign_id
        for earning in earnings
        if earning.kocmission and earning.kocmission.application
    }
    campaign_products = defaultdict(set)
    for campaign_id, product_id in (
        CampaignProduct.objects
        .filter(campaign_id__in=campaign_ids)
        .values_list("campaign_id", "product_id")
    ):
        campaign_products[campaign_id].add(product_id)

    commissions = defaultdict(lambda: ZERO)

    for earning in earnings:
        amount = _money(earning.amount)
        if amount <= 0 or not earning.kocmission or not earning.kocmission.application:
            continue

        eligible_products = campaign_products.get(earning.kocmission.application.campaign_id, set())
        eligible = [
            item for item in items_by_order.get(earning.order_id, [])
            if item.product_id in eligible_products
        ]
        base = sum((_money(item.subtotal) for item in eligible), ZERO)
        if not eligible or base <= 0:
            # 這筆分潤是同一張訂單裡其他廠商商品帶出來的，跟這個廠商無關
            continue

        allocated = ZERO
        for index, item in enumerate(eligible):
            if index == len(eligible) - 1:
                share = amount - allocated
            else:
                share = (amount * _money(item.subtotal) / base).quantize(Decimal("0.01"))
            allocated += share
            commissions[item.order_item_id] += share

    return commissions


def build_product_performance(vendor_id, start_dt=None, end_dt=None, campaign_id=None):
    """
    成效分析頁（/vendor/analytics/productPerformance）的商品成效。
    銷售量、訂單數、銷售額的定義跟報表的「商品銷售」完全一樣（共用 _counts_as_sale、
    _refund_by_item），兩個頁面同一段日期看到的數字才會一致。
    total_sales 是淨銷售額（銷售額 − 退款）。
    """
    product_ids = None
    if campaign_id:
        product_ids = set(
            CampaignProduct.objects
            .filter(campaign_id=campaign_id)
            .values_list("product_id", flat=True)
        )

    items, orders_by_id = _vendor_items_in_range(
        vendor_id, start_dt, end_dt, product_ids=product_ids
    )
    sale_items = [item for item in items if _counts_as_sale(item.order)]
    refunds = _refund_by_item(vendor_id, items, orders_by_id)
    commissions = _commission_by_item(sale_items)

    products = OrderedDict()
    for item in sale_items:
        row = products.setdefault(item.product_id, {
            "product_id": str(item.product_id),
            "product_name": item.product.product_name,
            "is_bundle": bool(item.product.is_bundle),
            "quantity_sold": 0,
            "gross_sales": ZERO,
            "refund_amount": ZERO,
            "order_ids": set(),
            "coupon_order_ids": set(),
            "total_commission": ZERO,
        })
        row["quantity_sold"] += item.quantity or 0
        row["gross_sales"] += _money(item.subtotal)
        row["refund_amount"] += refunds.get(item.order_item_id, ZERO)
        row["order_ids"].add(item.order_id)
        if (item.order.promotion_code or "").strip():
            row["coupon_order_ids"].add(item.order_id)
        row["total_commission"] += commissions.get(item.order_item_id, ZERO)

    result = []
    for row in products.values():
        net = row["gross_sales"] - row["refund_amount"]
        result.append({
            "product_id": row["product_id"],
            "product_name": row["product_name"],
            "is_bundle": row["is_bundle"],
            "quantity_sold": row["quantity_sold"],
            "gross_sales": float(row["gross_sales"]),
            "refund_amount": float(row["refund_amount"]),
            "total_sales": float(net),
            "total_orders": len(row["order_ids"]),
            "coupon_orders": len(row["coupon_order_ids"]),
            "total_commission": float(row["total_commission"]),
        })

    result.sort(key=lambda row: row["total_sales"], reverse=True)
    return result


def _receivable_display_status(receivable, now):
    """
    資料庫裡的 status 要等平台跑月結同步才會從 pending 轉 eligible；
    報表上先依同一套條件顯示「實際上已經可以月結」，不在這裡寫回資料庫。
    """
    if (
        receivable.status == "pending"
        and not receivable.payout_batch_id
        and receivable.eligible_at
        and receivable.eligible_at <= now
        and receivable.order.payment_status != "refunded"
        and not has_unresolved_return_request(receivable.order)
    ):
        return "eligible"

    if receivable.payout_batch_id and receivable.payout_batch:
        if receivable.payout_batch.status == "paid":
            return "paid"
        if receivable.status not in ("refunded", "cancelled"):
            return "included"

    return receivable.status


def _settlement_rows(vendor_id, start_dt, end_dt):
    now = timezone.now()
    receivables = (
        VendorReceivable.objects
        .filter(vendor_id=vendor_id, created_at__gte=start_dt, created_at__lt=end_dt)
        .select_related("order", "payout_batch")
        .order_by("-created_at")
    )

    rows = []
    for receivable in receivables:
        batch = receivable.payout_batch
        display_status = _receivable_display_status(receivable, now)
        rows.append({
            "receivable_id": receivable.receivable_id,
            "order_id": str(receivable.order_id),
            "completed_at": _iso(receivable.order.completed_at),
            "created_at": _iso(receivable.created_at),
            "goods_amount": float(receivable.goods_amount or 0),
            "adjustment_amount": float(receivable.adjustment_amount or 0),
            "amount_due": float(receivable.amount_due or 0),
            "eligible_at": _iso(receivable.eligible_at),
            "status": display_status,
            "status_label": RECEIVABLE_STATUS_LABELS.get(display_status, display_status),
            "payout_month": batch.period_start.strftime("%Y-%m") if batch else None,
            "batch_id": batch.batch_id if batch else None,
            "batch_status": batch.status if batch else None,
            "paid_at": _iso(batch.paid_at if batch and batch.paid_at else receivable.paid_at),
            "transaction_reference": (batch.transaction_reference or "") if batch else "",
        })
    return rows


def build_settlement_report(vendor_id, start_day, end_day, start_dt, end_dt):
    rows = _settlement_rows(vendor_id, start_dt, end_dt)

    buckets = OrderedDict([
        ("pending", {"label": "等待結算資格", "statuses": ("pending",)}),
        ("cost_missing", {"label": "待平台設定成本價", "statuses": ("cost_missing",)}),
        ("eligible", {"label": "等待月結", "statuses": ("eligible", "adjusted")}),
        ("included", {"label": "已納入月結、待撥款", "statuses": ("included", "payout_pending", "partially_paid")}),
        ("paid", {"label": "已撥款", "statuses": ("paid",)}),
        ("refunded", {"label": "已退款／取消", "statuses": ("refunded", "cancelled")}),
    ])

    totals = OrderedDict(
        (key, {"key": key, "label": bucket["label"], "count": 0, "amount": 0.0})
        for key, bucket in buckets.items()
    )
    for row in rows:
        for key, bucket in buckets.items():
            if row["status"] in bucket["statuses"]:
                totals[key]["count"] += 1
                totals[key]["amount"] += row["amount_due"]
                break

    batches = (
        VendorPayoutBatch.objects
        .filter(vendor_id=vendor_id, period_start__lte=end_day, period_end__gte=start_day)
        .order_by("-period_start", "-created_at")
    )
    batch_rows = [
        {
            "batch_id": batch.batch_id,
            "month": batch.period_start.strftime("%Y-%m"),
            "label": "正式月結" if batch.batch_type == "regular" else f"補結算 #{batch.sequence}",
            "receivable_count": batch.receivables.count(),
            "amount_due": float(batch.amount_due or 0),
            "status": batch.status,
            "status_label": BATCH_STATUS_LABELS.get(batch.status, batch.status),
            "scheduled_payout_date": _iso(batch.scheduled_payout_date),
            "paid_at": _iso(batch.paid_at),
            "transaction_reference": batch.transaction_reference or "",
        }
        for batch in batches
    ]

    return {
        "totals": {
            "receivable_count": len(rows),
            "goods_amount": round(sum(row["goods_amount"] for row in rows), 2),
            "amount_due": round(sum(row["amount_due"] for row in rows), 2),
            "unpaid_amount": round(
                sum(row["amount_due"] for row in rows if row["status"] not in ("paid", "refunded", "cancelled")),
                2,
            ),
            "paid_amount": totals["paid"]["amount"],
        },
        "buckets": list(totals.values()),
        "receivables": rows,
        "batches": batch_rows,
    }


# ──────────────────────────────────────────────
# API
# ──────────────────────────────────────────────

def _get_vendor_or_error(vendor_id):
    if not vendor_id:
        return None, Response({
            "success": False,
            "err": "vendor_id is required"
        }, status=status.HTTP_400_BAD_REQUEST)

    vendor = Vendor.objects.filter(vendor_id=vendor_id).first()
    if not vendor:
        return None, Response({
            "success": False,
            "err": "Vendor not found"
        }, status=status.HTTP_404_NOT_FOUND)

    return vendor, None


@api_view(["GET"])
@permission_classes([AllowAny])
def vendor_report_summary(request):
    vendor, err = _get_vendor_or_error(request.GET.get("vendor_id"))
    if err:
        return err

    try:
        start_day, end_day, start_dt, end_dt = parse_report_date_range(
            request.GET.get("start_date"),
            request.GET.get("end_date"),
        )
    except ValueError as exc:
        return Response({"success": False, "err": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

    items, orders_by_id = _vendor_items_in_range(vendor.vendor_id, start_dt, end_dt)

    return Response({
        "success": True,
        "err": "",
        "start_date": start_day.isoformat(),
        "end_date": end_day.isoformat(),
        "sales": build_sales_report(vendor.vendor_id, start_day, end_day, items, orders_by_id),
        "orders": build_orders_report(orders_by_id, _shipments_by_order(orders_by_id)),
        "settlement": build_settlement_report(vendor.vendor_id, start_day, end_day, start_dt, end_dt),
    }, status=status.HTTP_200_OK)


# ──────────────────────────────────────────────
# CSV 匯出
# ──────────────────────────────────────────────

CSV_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def _csv_cell(value):
    """
    文字欄位開頭是 = + - @ 時，Excel 會當成公式執行（CSV injection）。
    商品名稱、收件人這些欄位是使用者輸入的，一律在前面加 ' 讓 Excel 當純文字。
    數字不處理，退款這類負數才能正常加總。
    """
    if value is None:
        return ""
    if isinstance(value, (int, float, Decimal)):
        return value
    text = str(value)
    if text.startswith(CSV_FORMULA_PREFIXES):
        return "'" + text
    return text


def _local_text(value):
    return timezone.localtime(value).strftime("%Y-%m-%d %H:%M") if value else ""


def _csv_response(filename, header, rows):
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(header)
    for row in rows:
        writer.writerow([_csv_cell(value) for value in row])

    # 開頭加 BOM，Excel 直接開才不會中文亂碼（跟平台端匯出撥款 CSV 同一種做法）
    response = HttpResponse("﻿" + output.getvalue(), content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    # 前後端不同網域時，瀏覽器預設不讓 JS 讀 Content-Disposition，前端拿不到檔名
    response["Access-Control-Expose-Headers"] = "Content-Disposition"
    return response


class ExportParamError(ValueError):
    """匯出參數不合法，vendor_report_export 會轉成 400。"""


def _vendor_campaign_id(vendor, request):
    """讀 campaign_id 並確認是這個廠商的活動；沒帶回傳 None，格式錯或不是自己的活動回傳 400。"""
    campaign_id = (request.GET.get("campaign_id") or "").strip()
    if not campaign_id:
        return None
    try:
        exists = Campaigns.objects.filter(campaign_id=campaign_id, vendor_id=vendor.vendor_id).exists()
    except (ValueError, DjangoValidationError):
        exists = False
    if not exists:
        raise ExportParamError("找不到這個活動")
    return campaign_id


def _campaign_product_ids(vendor, request):
    """
    成效分析頁有選活動時，只匯出該活動綁定的商品（跟頁面上的篩選一致）。
    沒帶 campaign_id 回傳 None（不限商品）；活動不是這個廠商的回傳 400。
    """
    campaign_id = _vendor_campaign_id(vendor, request)
    if not campaign_id:
        return None
    return set(
        CampaignProduct.objects
        .filter(campaign_id=campaign_id)
        .values_list("product_id", flat=True)
    )


def _export_sales_daily(vendor, start_day, end_day, start_dt, end_dt, request):
    items, orders_by_id = _vendor_items_in_range(
        vendor.vendor_id, start_dt, end_dt, product_ids=_campaign_product_ids(vendor, request)
    )
    report = build_sales_report(vendor.vendor_id, start_day, end_day, items, orders_by_id)
    header = ["日期", "訂單數", "銷售件數", "銷售額", "退款金額", "淨銷售額"]
    rows = [
        [row["date"], row["order_count"], row["quantity"], row["gross_sales"], row["refund_amount"], row["net_sales"]]
        for row in report["daily"]
    ]
    totals = report["totals"]
    rows.append(["合計", totals["order_count"], totals["quantity"], totals["gross_sales"], totals["refund_amount"], totals["net_sales"]])
    return header, rows


def _export_sales_products(vendor, start_day, end_day, start_dt, end_dt, request):
    items, orders_by_id = _vendor_items_in_range(
        vendor.vendor_id, start_dt, end_dt, product_ids=_campaign_product_ids(vendor, request)
    )
    report = build_sales_report(vendor.vendor_id, start_day, end_day, items, orders_by_id)
    header = ["商品編號", "商品名稱", "類型", "訂單數", "銷售件數", "銷售額", "退款金額", "淨銷售額"]
    rows = [
        [
            row["product_id"], row["product_name"], "組合" if row["is_bundle"] else "一般",
            row["order_count"], row["quantity"], row["gross_sales"], row["refund_amount"], row["net_sales"],
        ]
        for row in report["products"]
    ]
    return header, rows


def _export_product_performance(vendor, start_day, end_day, start_dt, end_dt, request):
    """成效分析頁「商品成效明細」：數字跟頁面一樣用 build_product_performance 算。KOC 分潤不給廠商看。"""
    campaign_id = _vendor_campaign_id(vendor, request)

    header = [
        "商品編號", "商品名稱", "類型", "銷售件數", "訂單數",
        "銷售額", "退款金額", "淨銷售額", "優惠碼訂單", "優惠碼占比(%)",
    ]
    rows = []
    for row in build_product_performance(vendor.vendor_id, start_dt, end_dt, campaign_id=campaign_id):
        total_orders = row["total_orders"]
        rows.append([
            row["product_id"],
            row["product_name"],
            "組合" if row["is_bundle"] else "一般",
            row["quantity_sold"],
            total_orders,
            row["gross_sales"],
            row["refund_amount"],
            row["total_sales"],
            row["coupon_orders"],
            round(row["coupon_orders"] / total_orders * 100, 1) if total_orders else 0,
        ])
    return header, rows


def _shipping_method_text(shipment):
    if not shipment:
        return ""
    if shipment.logistics_type == "CVS":
        return "7-ELEVEN 超商取貨" if shipment.logistics_sub_type == "UNIMARTC2C" else "超商取貨"
    if shipment.logistics_type == "HOME":
        return "宅配"
    if shipment.logistics_type == "MANUAL":
        return "自行寄送"
    return shipment.logistics_type or ""


def _export_orders(vendor, start_day, end_day, start_dt, end_dt, request):
    shipping_group = (request.GET.get("shipping_group") or "").strip()
    shipping_status = (request.GET.get("shipping_status") or "").strip()

    if shipping_group and shipping_group != "all":
        if shipping_group not in SHIPPING_GROUPS:
            raise ExportParamError(f"shipping_group 必須是 {'、'.join(SHIPPING_GROUPS)} 其中之一")
        shipping_status = SHIPPING_GROUPS[shipping_group]
    elif shipping_status == "all" or shipping_status not in SHIPPING_STATUS_LABELS:
        shipping_status = None

    items, orders_by_id = _vendor_items_in_range(vendor.vendor_id, start_dt, end_dt, shipping_status)

    if shipping_group == "unshipped":
        # 出貨清單只要真的該寄的：已付款、沒被取消（未付款或已取消的訂單停在待出貨不用處理）
        items = [
            item for item in items
            if _counts_as_sale(item.order) and item.order.payment_status != "refunded"
        ]
        orders_by_id = OrderedDict(
            (order_id, order) for order_id, order in orders_by_id.items()
            if any(item.order_id == order_id for item in items)
        )
    order_ids = list(orders_by_id)

    shipments = {
        shipment.order_id: shipment
        for shipment in ShipmentInfo.objects.filter(order_id__in=order_ids)
    }
    addresses = {
        address.address_id: address
        for address in Address.objects.filter(
            address_id__in={order.address_id for order in orders_by_id.values() if order.address_id}
        )
    }

    bundle_ids = {item.product_id for item in items if item.product.is_bundle}
    bundle_contents = defaultdict(list)
    for bundle_item in (
        ProductBundleItem.objects
        .filter(bundle_id__in=bundle_ids)
        .select_related("component")
        .order_by("bundle_item_id")
    ):
        bundle_contents[bundle_item.bundle_id].append(bundle_item)

    header = [
        "訂單編號", "下單時間", "付款狀態", "訂單狀態", "出貨狀態",
        "配送方式", "取貨門市", "收件人", "收件電話", "收件地址",
        "物流商", "物流單號", "綠界物流編號", "出貨時間", "送達時間",
        "商品編號", "廠商料號", "商品名稱", "組合內容", "數量", "成本價", "貨款小計",
    ]

    rows = []
    for item in items:
        order = item.order
        shipment = shipments.get(order.order_id)
        address = addresses.get(order.address_id) if order.address_id else None

        if shipment and shipment.logistics_type == "CVS":
            store_text = " ".join(filter(None, [shipment.store_name, shipment.store_address]))
            address_text = ""
        else:
            store_text = ""
            address_text = (
                "".join(filter(None, [address.postal_code, address.city, address.district, address.detail_address]))
                if address else ""
            )

        unit_cost = item_unit_cost(item)
        cost_amount = item_cost_amount(item)
        bundle_text = "、".join(
            f"{bundle_item.component.product_name} x{bundle_item.quantity * (item.quantity or 0)}"
            for bundle_item in bundle_contents.get(item.product_id, [])
        )

        rows.append([
            str(order.order_id),
            _local_text(order.created_at),
            PAYMENT_STATUS_LABELS.get(order.payment_status, order.payment_status),
            ORDER_STATUS_LABELS.get(order.order_status, order.order_status),
            SHIPPING_STATUS_LABELS.get(order.shipping_status, order.shipping_status),
            _shipping_method_text(shipment),
            store_text,
            address.recipient_name if address else "",
            address.phone if address else "",
            address_text,
            (shipment.carrier or "") if shipment else "",
            (shipment.tracking_number or "") if shipment else "",
            (shipment.ecpay_logistics_id or "") if shipment else "",
            _local_text(shipment.shipped_at) if shipment else "",
            _local_text(order.delivered_at),
            item.product_id,
            item_vendor_sku(item) or "",
            item_display_name(item),
            bundle_text,
            item.quantity,
            # 平台買進再賣：廠商看到的是成本價與貨款，不是消費者付的售價（見 api/erp_api.py）
            "" if unit_cost is None else float(unit_cost),
            "" if cost_amount is None else float(cost_amount),
        ])

    return header, rows


def _export_settlement(vendor, start_day, end_day, start_dt, end_dt, request):
    status_group = (request.GET.get("status_group") or "").strip()
    if status_group and status_group != "all" and status_group not in SETTLEMENT_STATUS_GROUPS:
        raise ExportParamError(f"status_group 必須是 {'、'.join(SETTLEMENT_STATUS_GROUPS)} 其中之一")
    keep = SETTLEMENT_STATUS_GROUPS.get(status_group, lambda status_value: True)

    header = [
        "訂單編號", "訂單完成時間", "貨款建立時間", "貨款金額", "調整金額", "應撥金額",
        "可結算時間", "狀態", "月結月份", "月結單編號", "撥款時間", "交易編號",
    ]
    rows = [
        [
            row["order_id"],
            _local_text(datetime.fromisoformat(row["completed_at"])) if row["completed_at"] else "",
            _local_text(datetime.fromisoformat(row["created_at"])) if row["created_at"] else "",
            row["goods_amount"],
            row["adjustment_amount"],
            row["amount_due"],
            _local_text(datetime.fromisoformat(row["eligible_at"])) if row["eligible_at"] else "",
            row["status_label"],
            row["payout_month"] or "",
            row["batch_id"] or "",
            _local_text(datetime.fromisoformat(row["paid_at"])) if row["paid_at"] else "",
            row["transaction_reference"],
        ]
        for row in _settlement_rows(vendor.vendor_id, start_dt, end_dt)
        if keep(row["status"])
    ]
    return header, rows


EXPORTERS = {
    "sales_daily": _export_sales_daily,
    "sales_products": _export_sales_products,
    "product_performance": _export_product_performance,
    "orders": _export_orders,
    "settlement": _export_settlement,
}


@api_view(["GET"])
@permission_classes([AllowAny])
def vendor_report_export(request):
    vendor, err = _get_vendor_or_error(request.GET.get("vendor_id"))
    if err:
        return err

    export_type = (request.GET.get("type") or "").strip()
    if export_type not in EXPORTERS:
        return Response({
            "success": False,
            "err": f"type 必須是 {'、'.join(EXPORTERS)} 其中之一"
        }, status=status.HTTP_400_BAD_REQUEST)

    try:
        if export_type == "product_performance":
            # 跟成效分析頁一樣：日期沒帶就是不限（全部期間），也不受 366 天限制
            start_dt, end_dt = parse_optional_date_range(
                request.GET.get("start_date"),
                request.GET.get("end_date"),
            )
            start_day = _local_date(start_dt) if start_dt else None
            end_day = (_local_date(end_dt) - timedelta(days=1)) if end_dt else None
        else:
            start_day, end_day, start_dt, end_dt = parse_report_date_range(
                request.GET.get("start_date"),
                request.GET.get("end_date"),
            )
    except ValueError as exc:
        return Response({"success": False, "err": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

    try:
        header, rows = EXPORTERS[export_type](vendor, start_day, end_day, start_dt, end_dt, request)
    except ExportParamError as exc:
        return Response({"success": False, "err": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

    # 檔名只用英數字，避免 Content-Disposition 的中文檔名在部分瀏覽器變亂碼
    suffix_parts = [
        (request.GET.get("shipping_group") or request.GET.get("status_group") or "").strip(),
    ]
    suffix = "".join(f"_{part}" for part in suffix_parts if part and part != "all" and part.isalnum())
    range_text = (
        f"{start_day:%Y%m%d}-{end_day:%Y%m%d}" if start_day and end_day
        else f"{start_day:%Y%m%d}-" if start_day
        else f"-{end_day:%Y%m%d}" if end_day
        else "all"
    )
    filename = f"{export_type}{suffix}_{vendor.vendor_id}_{range_text}.csv"
    return _csv_response(filename, header, rows)