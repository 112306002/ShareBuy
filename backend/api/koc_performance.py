"""
KOC 合作成效（依活動彙總）：GMV / 淨營業額 / 訂單數 / KOC 分潤 / 商品成本 / 平台毛利 / ROAS。

廠商端（vendor_analytics_overview）只看自己的銷售成效；平台端（admin_koc_performance）
看全平台，並計算平台角度的 ROAS 與毛利——KOC 分潤是平台出的錢。

歸屬規則跟 KOC 端爆款榜（koc_insights.py）一致：Order.promotion_code 對到某個活動的
CouponNew，且只算該活動 CampaignProduct 裡、屬於該活動廠商的商品。

- GMV：曾經付款成功的訂單（paid / completed / refunded），含之後被取消或退款的部分
- 淨營業額：GMV 扣掉已取消（order_status='cancelled'）與已退款
  （payment_status='refunded' 或有 status='refunded' 的 ReturnRequest）的訂單
- KOC 分潤：Earnings 排除 status='cancelled'（退款被收回的分潤不算）；全部由平台負擔
- 商品成本：淨營業額那些品項的 件數 × 成本價。訂單完成時快照的 OrderItem.unit_cost 優先，
  還沒完成的訂單用商品目前的 Product.cost_price；都沒有時 cost_complete=False，
  毛利不會把缺的成本當成 0 而算得偏高，前端要提示「成本不完整」。
- 平台毛利 = 淨營業額 − 商品成本 − KOC 分潤
- ROAS = 淨營業額 ÷ KOC 分潤（分潤為 0 時是 None）
"""
from decimal import Decimal, ROUND_HALF_UP

from django.db.models import Sum

from api.models import Campaigns, CampaignProduct, CouponNew, Earnings, Order, OrderItem, ReturnRequest, Vendor

KOC_GMV_PAYMENT_STATUSES = ["paid", "completed", "refunded"]


def _int(value):
    return int(Decimal(str(value)).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def koc_campaign_performance(vendor_id=None):
    """
    回傳 (total, breakdown)。vendor_id 有值時只算該廠商的活動。
    breakdown 每列是一個活動，依淨營業額由高到低排序。
    """
    campaigns = Campaigns.objects.all()
    if vendor_id:
        campaigns = campaigns.filter(vendor_id=vendor_id)
    campaign_info = {
        cid: {"name": name, "vendor_id": vid}
        for cid, name, vid in campaigns.values_list("campaign_id", "name", "vendor_id")
    }
    if not campaign_info:
        return _summarize({}), []

    code_campaign = dict(
        CouponNew.objects
        .filter(kocmission__application__campaign_id__in=list(campaign_info))
        .values_list("promotion_code", "kocmission__application__campaign_id")
    )

    campaign_products = {}
    for cid, pid in CampaignProduct.objects.filter(
        campaign_id__in=list(campaign_info)
    ).values_list("campaign_id", "product_id"):
        campaign_products.setdefault(cid, set()).add(pid)

    orders = {}
    if code_campaign:
        for row in Order.objects.filter(
            promotion_code__in=list(code_campaign.keys()),
            payment_status__in=KOC_GMV_PAYMENT_STATUSES,
        ).values("order_id", "promotion_code", "order_status", "payment_status"):
            orders[row["order_id"]] = row

    refunded_order_ids = set(
        ReturnRequest.objects.filter(
            order_id__in=list(orders.keys()), status="refunded"
        ).values_list("order_id", flat=True)
    ) if orders else set()

    stats = {}

    def _bucket(cid):
        return stats.setdefault(cid, {
            "gmv": Decimal("0"),
            "net_sales": Decimal("0"),
            "cost": Decimal("0"),
            "cost_complete": True,
            "orders": set(),
            "net_orders": set(),
            "commission": 0,
        })

    if orders:
        items = OrderItem.objects.filter(
            order_id__in=list(orders.keys()),
        ).values(
            "order_id", "product_id", "product__vendor_id", "quantity", "subtotal",
            "unit_cost", "product__cost_price", "option__cost_price",
        )

        for it in items:
            order = orders[it["order_id"]]
            cid = code_campaign.get(order["promotion_code"])
            if (
                cid is None
                or it["product_id"] not in campaign_products.get(cid, ())
                or it["product__vendor_id"] != campaign_info[cid]["vendor_id"]
            ):
                continue

            amount = Decimal(str(it["subtotal"] or 0))
            b = _bucket(cid)
            b["gmv"] += amount
            b["orders"].add(it["order_id"])

            is_lost = (
                order["order_status"] == "cancelled"
                or order["payment_status"] == "refunded"
                or it["order_id"] in refunded_order_ids
            )
            if is_lost:
                continue
            b["net_sales"] += amount
            b["net_orders"].add(it["order_id"])

            # 成本：訂單完成時的快照 → 選項成本價 → 商品成本價
            unit_cost = next((c for c in (it["unit_cost"], it["option__cost_price"], it["product__cost_price"]) if c is not None), None)
            if unit_cost is None:
                b["cost_complete"] = False
            else:
                b["cost"] += Decimal(str(unit_cost)) * (it["quantity"] or 0)

    for row in (
        Earnings.objects.filter(kocmission__application__campaign_id__in=list(campaign_info))
        .exclude(status="cancelled")
        .values("kocmission__application__campaign_id")
        .annotate(total=Sum("amount"))
    ):
        _bucket(row["kocmission__application__campaign_id"])["commission"] = row["total"] or 0

    vendor_names = dict(
        Vendor.objects
        .filter(vendor_id__in={info["vendor_id"] for info in campaign_info.values()})
        .values_list("vendor_id", "company_name")
    )

    breakdown = []
    for cid, b in stats.items():
        row = _summarize({cid: b})
        info = campaign_info.get(cid, {})
        row["campaign_id"] = str(cid)
        row["campaign_name"] = info.get("name", "")
        row["vendor_id"] = info.get("vendor_id", "")
        row["vendor_name"] = vendor_names.get(info.get("vendor_id"), "")
        breakdown.append(row)
    breakdown.sort(key=lambda r: (r["net_sales"], r["gmv"]), reverse=True)

    return _summarize(stats), breakdown


def _summarize(stats):
    buckets = list(stats.values())
    gmv = sum((b["gmv"] for b in buckets), Decimal("0"))
    net_sales = sum((b["net_sales"] for b in buckets), Decimal("0"))
    cost = sum((b["cost"] for b in buckets), Decimal("0"))
    commission = sum(int(b["commission"]) for b in buckets)
    cost_complete = all(b["cost_complete"] for b in buckets)
    orders = set().union(*(b["orders"] for b in buckets)) if buckets else set()
    net_orders = set().union(*(b["net_orders"] for b in buckets)) if buckets else set()
    return {
        "gmv": _int(gmv),
        "net_sales": _int(net_sales),
        "order_count": len(orders),
        "net_order_count": len(net_orders),
        "commission": commission,
        "cost": _int(cost),
        "cost_complete": cost_complete,
        "gross_profit": _int(net_sales - cost - commission),
        "roas": round(float(net_sales / commission), 2) if commission > 0 else None,
    }


def vendor_view(row):
    """廠商端只看銷售成效：拿掉 KOC 分潤與平台的成本、毛利、ROAS。"""
    hidden = {"commission", "cost", "cost_complete", "gross_profit", "roas", "vendor_id", "vendor_name"}
    return {key: value for key, value in row.items() if key not in hidden}


def koc_mission_results(missions):
    """
    每個任務的帶貨成效，給廠商審核接案申請時看 KOC 的過往紀錄用（見 vendor._vendor_koc_history_impl）。

    回傳 {kocmission_id: {"orders": 有效訂單數, "units": 售出件數, "cost_amount": 貨款, "cost_complete": bool}}。
    有效訂單的規則跟上面的「淨營業額」一致：曾經付款成功、只算該活動商品裡屬於活動廠商的品項，
    排除已取消、已退款的訂單。不回傳售價金額：消費者付的售價是平台的銷售資訊，廠商只看成本價算的貨款，
    而且貨款只該給活動自己的廠商看（由呼叫端決定要不要顯示）。
    missions 需要 select_related("application__campaign")。
    """
    results = {
        m.kocmission_id: {"orders": 0, "units": 0, "cost_amount": Decimal("0"), "cost_complete": True}
        for m in missions
    }
    if not missions:
        return results

    mission_by_code = {}
    for kocmission_id, promotion_code in (
        CouponNew.objects
        .filter(kocmission_id__in=list(results))
        .order_by("coupon_id")
        .values_list("kocmission_id", "promotion_code")
    ):
        mission_by_code.setdefault(promotion_code, kocmission_id)
    if not mission_by_code:
        return results

    campaign_by_mission = {m.kocmission_id: m.application.campaign for m in missions}
    campaign_products = {}
    for cid, pid in CampaignProduct.objects.filter(
        campaign_id__in={c.campaign_id for c in campaign_by_mission.values()}
    ).values_list("campaign_id", "product_id"):
        campaign_products.setdefault(cid, set()).add(pid)

    orders = {
        row["order_id"]: row
        for row in Order.objects.filter(
            promotion_code__in=list(mission_by_code),
            payment_status__in=KOC_GMV_PAYMENT_STATUSES,
        ).exclude(order_status="cancelled").exclude(payment_status="refunded")
        .values("order_id", "promotion_code")
    }
    refunded_order_ids = set(
        ReturnRequest.objects.filter(order_id__in=list(orders), status="refunded").values_list("order_id", flat=True)
    ) if orders else set()

    counted_orders = {}
    for it in OrderItem.objects.filter(
        order_id__in=[oid for oid in orders if oid not in refunded_order_ids],
    ).values("order_id", "product_id", "product__vendor_id", "quantity", "unit_cost", "product__cost_price",
             "option__cost_price"):
        kocmission_id = mission_by_code[orders[it["order_id"]]["promotion_code"]]
        campaign = campaign_by_mission[kocmission_id]
        if (
            it["product_id"] not in campaign_products.get(campaign.campaign_id, ())
            or it["product__vendor_id"] != campaign.vendor_id
        ):
            continue
        row = results[kocmission_id]
        row["units"] += it["quantity"] or 0
        counted_orders.setdefault(kocmission_id, set()).add(it["order_id"])
        unit_cost = next((c for c in (it["unit_cost"], it["option__cost_price"], it["product__cost_price"]) if c is not None), None)
        if unit_cost is None:
            row["cost_complete"] = False
        else:
            row["cost_amount"] += Decimal(str(unit_cost)) * (it["quantity"] or 0)

    for kocmission_id, order_ids in counted_orders.items():
        results[kocmission_id]["orders"] = len(order_ids)
    return results
