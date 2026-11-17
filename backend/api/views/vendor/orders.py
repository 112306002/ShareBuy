"""廠商訂單：列表、明細、物流單建立與查詢、出貨回填"""
import re
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework import status
from django.utils import timezone
from django.db import transaction

from api.shipping_fee import VENDOR as SHIPPING_VENDOR, VENDOR_SHIPS_ERROR
from api.product_options import item_vendor_sku
from decimal import Decimal
from api.error_messages import internal_error_message


from api.models import (
    Order, OrderItem, Address, User, ShipmentInfo, ReturnRequest,
)
from api.erp_api import item_cost_amount, item_unit_cost
from payments.services import get_order_payment_status, is_payment_effectively_failed, pick_relevant_payment


from api.views.shipping import (
    create_ecpay_logistics_order,
    query_ecpay_logistics_order
)


from api.views.vendor_reports import parse_optional_date_range
from .bundles import _bundle_contents_map, _order_item_bundle_contents


# 出貨回填的物流單號：各家物流單號只會有英數字與「-」
TRACKING_NUMBER_PATTERN = re.compile(r"[A-Za-z0-9-]{4,50}")


@api_view(["GET"])
@permission_classes([AllowAny])
def vendor_order_getlist(request):
    vendor_id = request.GET.get("vendor_id")

    if not vendor_id:
        return Response({
            "success": False,
            "err": "vendor_id is required"
        }, status=status.HTTP_400_BAD_REQUEST)

    # 綠界物流的寄出／送達通知沒送到時，順便向綠界查一次（每張物流單 15 分鐘最多一次）
    from api.views.shipping import refresh_open_ecpay_shipments
    refresh_open_ecpay_shipments(Order.objects.filter(items__product__vendor_id=vendor_id).distinct())

    # 可選的下單日期區間（YYYY-MM-DD，台灣時間，含頭含尾）
    try:
        created_from, created_to = parse_optional_date_range(
            request.GET.get("start_date"),
            request.GET.get("end_date"),
        )
    except ValueError as exc:
        return Response({
            "success": False,
            "err": str(exc)
        }, status=status.HTTP_400_BAD_REQUEST)

    # 只撈這個廠商自己的商品；同一張訂單裡其他廠商的品項一律不會出現在這裡
    # 品項依商品編號、同商品再依選項順序排，每次列出來的順序才一致（order_item_id 是 UUID，不能拿來排）
    order_items_qs = OrderItem.objects.filter(
        product__vendor_id=vendor_id
    ).select_related("order", "product").order_by("product_id", "option__sort_order", "option_id")

    if created_from:
        order_items_qs = order_items_qs.filter(order__created_at__gte=created_from)
    if created_to:
        order_items_qs = order_items_qs.filter(order__created_at__lt=created_to)

    order_items = list(order_items_qs)

    order_ids = {
        item.order_id
        for item in order_items
    }

    # 訂單裡還有別家廠商的商品：前端要提示「出貨狀態是整張訂單共用」
    multi_vendor_order_ids = set(
        OrderItem.objects
        .filter(order_id__in=order_ids)
        .exclude(product__vendor_id=vendor_id)
        .values_list("order_id", flat=True)
    )

    # 付款失敗（或形同失敗）的訂單不該出現在廠商的訂單管理裡，
    # 跟消費者「我的訂單」用同一套判斷（is_payment_effectively_failed）。
    orders_with_transactions = Order.objects.filter(
        order_id__in=order_ids
    ).prefetch_related("payment_transactions")

    failed_order_ids = set()
    payment_status_by_order = {}
    for order in orders_with_transactions:
        payment_tx = pick_relevant_payment(order.payment_transactions.all())
        if payment_tx and is_payment_effectively_failed(payment_tx):
            failed_order_ids.add(order.order_id)
        elif payment_tx:
            payment_status_by_order[order.order_id] = payment_tx.status

    order_items = [
        item for item in order_items
        if item.order_id not in failed_order_ids
    ]

    order_ids = order_ids - failed_order_ids

    shipment_by_order = {
        shipment.order_id: shipment
        for shipment in ShipmentInfo.objects.filter(
            order_id__in=order_ids
        )
    }

    bundle_map = _bundle_contents_map([item.product_id for item in order_items])

    order_map = {}

    for item in order_items:
        order = item.order
        shipment = shipment_by_order.get(order.order_id)

        if order.order_id not in order_map:
            order_map[order.order_id] = {
                "order_id": str(order.order_id),
                "user_id": order.user_id,
                "guest_id": order.guest_id,
                # 平台買進再賣：廠商端只看成本價計算的貨款，不顯示消費者付的售價、運費、
                # 優惠碼與平台開給消費者的發票（跟 ERP API 同一套原則，見 api/erp_api.py）。
                # vendor_cost_amount 是這張訂單裡自家商品的「成本價 × 件數」，有品項還沒設定成本價時是 None
                "vendor_cost_amount": Decimal("0.00"),
                "is_multi_vendor": order.order_id in multi_vendor_order_ids,
                "order_status": order.order_status,
                # 退款只會更新付款交易（已退款／部分退款／待退款），Order.payment_status 不會跟著變，
                # 有付款交易時以交易狀態為準；轉帳/貨到付款的舊訂單沒有交易，才看 Order.payment_status
                "payment_status": payment_status_by_order.get(order.order_id, order.payment_status),
                "shipping_status": order.shipping_status,
                # vendor：運費由廠商付、廠商自己安排物流，不能用平台的綠界物流開單
                "shipping_fee_payer": order.shipping_fee_payer,
                "cancel_reason": order.cancel_reason,
                "shipping_carrier": (
                    shipment.carrier
                    if shipment
                    else None
                ),
                "tracking_number": (
                    shipment.tracking_number
                    if shipment
                    else None
                ),
                "shipped_at": (
                    shipment.shipped_at.isoformat()
                    if shipment and shipment.shipped_at
                    else None
                ),
                "ecpay_logistics_id": (
                    shipment.ecpay_logistics_id
                    if shipment
                    else None
                ),

                # 宅配才需要實際地址。
                # CVS 即使 detail_address 是空字串，也不能被視為「缺少配送資訊」。
                "has_address": bool(order.address_id),
                "has_shipping_info": bool(
                    (shipment and shipment.logistics_type == "CVS" and shipment.store_id)
                    or order.address_id
                ),

                "logistics_type": (
                    shipment.logistics_type
                    if shipment
                    else None
                ),
                "logistics_sub_type": (
                    shipment.logistics_sub_type
                    if shipment
                    else None
                ),
                "store_name": (
                    shipment.store_name
                    if shipment
                    else None
                ),
                "shipment_status": (
                    shipment.shipping_status
                    if shipment
                    else None
                ),

                "created_at": (
                    order.created_at.isoformat()
                    if order.created_at
                    else None
                ),
                "items": []
            }

        cost_amount = item_cost_amount(item)
        if cost_amount is None or order_map[order.order_id]["vendor_cost_amount"] is None:
            order_map[order.order_id]["vendor_cost_amount"] = None
        else:
            order_map[order.order_id]["vendor_cost_amount"] += cost_amount

        unit_cost = item_unit_cost(item)
        order_map[order.order_id]["items"].append({
            "order_item_id": str(item.order_item_id),
            "product_id": item.product.product_id,
            "vendor_sku": item_vendor_sku(item),
            "product_name": item.product.product_name,
            "option_name": item.option_name,
            "quantity": item.quantity,
            "unit_cost": str(unit_cost) if unit_cost is not None else None,
            "cost_amount": str(cost_amount) if cost_amount is not None else None,
            "apply_status": item.apply_status,
            "is_bundle": item.product.is_bundle,
            "bundle_items": _order_item_bundle_contents(item, bundle_map),
        })

    orders = list(order_map.values())
    for order_data in orders:
        if order_data["vendor_cost_amount"] is not None:
            order_data["vendor_cost_amount"] = str(order_data["vendor_cost_amount"])

    return Response({
        "success": True,
        "err": "",
        "orders": orders
    }, status=status.HTTP_200_OK)

@api_view(["POST"])
@permission_classes([AllowAny])
def vendor_order_create_logistics(request):
    vendor_id = request.data.get(
        "vendor_id"
    )

    order_id = request.data.get(
        "order_id"
    )

    if not vendor_id or not order_id:
        return Response(
            {
                "success": False,
                "err":
                    "vendor_id、order_id 為必填"
            },
            status=status.HTTP_400_BAD_REQUEST
        )

    order_items = (
        OrderItem.objects
        .filter(
            order_id=order_id,
            product__vendor_id=vendor_id
        )
        .select_related("order")
    )

    if not order_items.exists():
        return Response(
            {
                "success": False,
                "err":
                    "訂單不存在或不屬於此廠商"
            },
            status=status.HTTP_404_NOT_FOUND
        )

    order = order_items[0].order

    if order.payment_status not in (
        "paid",
        "completed"
    ):
        return Response(
            {
                "success": False,
                "err":
                    "訂單尚未付款，不能建立物流單"
            },
            status=status.HTTP_400_BAD_REQUEST
        )

    # 運費由廠商付的訂單（消費者免運）由廠商自己安排物流，不能用平台的綠界物流開單，
    # 不然運費會變成平台付（見 api/shipping_fee.py）
    if order.shipping_fee_payer == SHIPPING_VENDOR:
        return Response(
            {"success": False, "err": VENDOR_SHIPS_ERROR},
            status=status.HTTP_400_BAD_REQUEST
        )

    try:
        result = (
            create_ecpay_logistics_order(
                order
            )
        )

        shipment = result["shipment"]

        return Response(
            {
                "success": True,

                "already_created":
                    result["already_created"],

                "order_id":
                    str(order.order_id),

                "merchant_trade_no":
                    shipment.merchant_trade_no,

                "ecpay_logistics_id":
                    shipment.ecpay_logistics_id,

                "booking_note":
                    shipment.booking_note,

                "shipment_status":
                    shipment.shipping_status,
            },
            status=status.HTTP_200_OK
        )

    except ValueError as error:
        return Response(
            {
                "success": False,
                "err": str(error)
            },
            status=status.HTTP_400_BAD_REQUEST
        )

    except Exception:
        return Response(
            {
                "success": False,
                "err":
                    internal_error_message("建立物流單失敗")
            },
            status=status.HTTP_500_INTERNAL_SERVER_ERROR
        )



@api_view(["POST"])
@permission_classes([AllowAny])
def vendor_order_query_logistics(request):
    vendor_id = request.data.get("vendor_id")
    order_id = request.data.get("order_id")

    if not vendor_id or not order_id:
        return Response(
            {
                "success": False,
                "err": "vendor_id、order_id 為必填"
            },
            status=status.HTTP_400_BAD_REQUEST
        )

    order_items = (
        OrderItem.objects
        .filter(
            order_id=order_id,
            product__vendor_id=vendor_id
        )
        .select_related("order")
    )

    if not order_items.exists():
        return Response(
            {
                "success": False,
                "err": "訂單不存在或不屬於此廠商"
            },
            status=status.HTTP_404_NOT_FOUND
        )

    order = order_items[0].order

    shipment = (
        ShipmentInfo.objects
        .filter(order=order)
        .first()
    )

    if not shipment:
        return Response(
            {
                "success": False,
                "err": "找不到物流資料"
            },
            status=status.HTTP_404_NOT_FOUND
        )

    if not shipment.ecpay_logistics_id:
        return Response(
            {
                "success": False,
                "err": "此訂單尚未建立綠界物流單"
            },
            status=status.HTTP_400_BAD_REQUEST
        )

    try:
        result = query_ecpay_logistics_order(
            shipment
        )

        return Response(
            {
                "success": True,
                "ecpay_logistics_id":
                    shipment.ecpay_logistics_id,

                "cvs_payment_no":
                    result["cvs_payment_no"],

                "cvs_validation_no":
                    result["cvs_validation_no"],

                "delivery_code":
                    result["delivery_code"],

                "booking_note":
                    result["booking_note"],

                "logistics_status":
                    result["logistics_status"],
            },
            status=status.HTTP_200_OK
        )

    except ValueError as error:
        return Response(
            {
                "success": False,
                "err": str(error)
            },
            status=status.HTTP_400_BAD_REQUEST
        )

    except Exception:
        return Response(
            {
                "success": False,
                "err": internal_error_message("查詢物流失敗")
            },
            status=status.HTTP_500_INTERNAL_SERVER_ERROR
        )



@api_view(["GET"])
@permission_classes([AllowAny])
def vendor_order_get_detail(request):
    vendor_id = request.GET.get("vendor_id")
    order_id = request.GET.get("order_id")

    if not vendor_id:
        return Response({
            "success": False,
            "err": "vendor_id is required"
        }, status=status.HTTP_400_BAD_REQUEST)

    if not order_id:
        return Response({
            "success": False,
            "err": "order_id is required"
        }, status=status.HTTP_400_BAD_REQUEST)

    order_items = OrderItem.objects.filter(
        order_id=order_id,
        product__vendor_id=vendor_id
    ).select_related("order", "product")

    if not order_items.exists():
        return Response({
            "success": False,
            "err": "Order not found or does not belong to this vendor"
        }, status=status.HTTP_404_NOT_FOUND)

    order = order_items[0].order

    payment_tx = get_order_payment_status(order)

    # 跟訂單列表一致：付款失敗（或形同失敗）的訂單不該讓廠商看到，
    # 直接連結過來也視為找不到，而不是顯示一筆付款失敗的訂單。
    if payment_tx and is_payment_effectively_failed(payment_tx):
        return Response({
            "success": False,
            "err": "Order not found or does not belong to this vendor"
        }, status=status.HTTP_404_NOT_FOUND)

    shipment = ShipmentInfo.objects.filter(
        order_id=order_id
    ).first()

    # ── 收件資訊 ──
    recipient_name = None
    recipient_phone = None
    address_data = None

    if order.user_id:
        member = User.objects.filter(
            user_id=order.user_id
        ).first()

        if member:
            recipient_name = (
                member.display_name
                or member.name
            )
            recipient_phone = member.phone

    if order.address_id:
        address = Address.objects.filter(
            address_id=order.address_id
        ).first()

        if address:
            address_data = {
                "address_id": address.address_id,
                "phone": address.phone,
                "city": address.city,
                "district": address.district,
                "detail_address": address.detail_address,
                "postal_code": address.postal_code,
            }

            if address.phone:
                recipient_phone = address.phone

            if address.recipient_name:
                recipient_name = address.recipient_name

    shipping_info = {
        "recipient_name": recipient_name,
        "recipient_phone": recipient_phone,
        "address": address_data,
    }

    shipment_data = None

    if shipment:
        shipment_data = {
            "shipment_id": shipment.shipment_id,
            "provider": shipment.provider,
            "logistics_type": shipment.logistics_type,
            "logistics_sub_type": shipment.logistics_sub_type,
            "store_id": shipment.store_id,
            "store_name": shipment.store_name,
            "store_address": shipment.store_address,
            "merchant_trade_no": shipment.merchant_trade_no,
            "cvs_payment_no": shipment.cvs_payment_no,
            "cvs_validation_no": shipment.cvs_validation_no,
            "ecpay_logistics_id": shipment.ecpay_logistics_id,
            "booking_note": shipment.booking_note,
            "shipping_status": shipment.shipping_status,
        }

    bundle_map = _bundle_contents_map([item.product_id for item in order_items])

    is_multi_vendor = (
        OrderItem.objects
        .filter(order_id=order_id)
        .exclude(product__vendor_id=vendor_id)
        .exists()
    )

    items = []
    vendor_cost_amount = Decimal("0.00")

    for item in order_items:
        unit_cost = item_unit_cost(item)
        cost_amount = item_cost_amount(item)
        if cost_amount is None or vendor_cost_amount is None:
            vendor_cost_amount = None
        else:
            vendor_cost_amount += cost_amount
        items.append({
            "order_item_id": str(item.order_item_id),
            "product_id": item.product.product_id,
            "vendor_sku": item_vendor_sku(item),
            "product_name": item.product.product_name,
            "option_name": item.option_name,
            "quantity": item.quantity,
            "unit_cost": str(unit_cost) if unit_cost is not None else None,
            "cost_amount": str(cost_amount) if cost_amount is not None else None,
            "apply_status": item.apply_status,
            "is_bundle": item.product.is_bundle,
            "bundle_items": _order_item_bundle_contents(item, bundle_map),
        })

    # 舊版 Payment model 只有走過綠界前的模擬結帳流程才會有紀錄，改成一律從
    # Order + PaymentTransaction 組資料：有 PaymentTransaction（綠界訂單）就用那筆的資訊，
    # 沒有的話（轉帳/貨到付款走的是舊流程，只會寫 Order.payment_status，不會建立 PaymentTransaction）
    # 退回顯示 Order.payment_status，付款方式留空由前端顯示「—」。
    # 注意：轉帳/貨到付款曾經記錄在 Payment.payment_method 的方式名稱（"轉帳"/"貨到付款"）
    # 目前沒有其他地方存了，這裡拿不到、也顯示不出來。
    # 廠商只需要知道付款狀態（決定能不能出貨），交易編號、優惠碼屬於平台的銷售資訊，不給廠商
    payment_data = {
        "payment_method": "信用卡" if payment_tx else None,
        "payment_status": payment_tx.status if payment_tx else order.payment_status,
    }

    # 退貨不會改 Order.order_status（見 ReturnRequest 的說明），廠商要從這裡看到訂單有沒有被退貨。
    # 跟訂單其他欄位一樣不給金額：退款金額是消費者付的售價，屬於平台的銷售資訊
    returns_data = [
        {
            "return_id": str(r.return_id),
            "status": r.status,
            "reason": r.reason,
            "description": r.description,
            "order_item_id": str(r.order_item_id) if r.order_item_id else None,
            "product_name": r.order_item.product.product_name if r.order_item_id else None,
            "quantity": r.quantity,
            "received_condition": r.received_condition,
            "requested_at": r.requested_at,
            "returned_at": r.returned_at,
            "refunded_at": r.refunded_at,
        }
        for r in ReturnRequest.objects.filter(order_id=order_id)
        .select_related("order_item__product")
        .order_by("-requested_at")
        # 只看自家商品的退貨；整張訂單層級的舊退貨（沒有 order_item）也算
        if not r.order_item_id or r.order_item.product.vendor_id == vendor_id
    ]

    return Response({
        "success": True,
        "err": "",
        "order": {
            "order_id": str(order.order_id),
            "user_id": order.user_id,
            "guest_id": order.guest_id,
            # 這張訂單自家商品的貨款（成本價 × 件數）；有品項還沒設定成本價時是 None
            "vendor_cost_amount": str(vendor_cost_amount) if vendor_cost_amount is not None else None,
            "is_multi_vendor": is_multi_vendor,
            "order_status": order.order_status,
            "payment_status": payment_data["payment_status"],
            "shipping_status": order.shipping_status,
            # vendor：運費由廠商付、廠商自己安排物流，不能用平台的綠界物流開單
            "shipping_fee_payer": order.shipping_fee_payer,
            "cancel_reason": order.cancel_reason,
            "address_id": order.address_id,
            "shipping_carrier": (
                shipment.carrier
                if shipment
                else None
            ),
            "tracking_number": (
                shipment.tracking_number
                if shipment
                else None
            ),
            "shipped_at": (
                shipment.shipped_at.isoformat()
                if shipment and shipment.shipped_at
                else None
            ),
            "delivered_at": (
                order.delivered_at.isoformat()
                if order.delivered_at
                else None
            ),

            # 原本收件資料保留
            "shipping_info": shipping_info,

            # 新增：物流詳細資料
            "shipment": shipment_data,

            "created_at": (
                order.created_at.isoformat()
                if order.created_at
                else None
            ),
            "items": items,
            "payment": payment_data,
            "returns": returns_data,
        }
    }, status=status.HTTP_200_OK)



def _create_manual_shipment(order):
    """
    早期訂單在 create_order 補上 ShipmentInfo 之前建立，沒有物流資料。
    廠商回填單號時才補建一筆：有宅配地址就記成 HOME；沒有地址就記成 MANUAL，
    不能用模型預設的 CVS，否則畫面會把它當成超商取貨、去找不存在的門市。
    """
    if order.address_id:
        logistics_type, logistics_sub_type = "HOME", "TCAT"
    else:
        logistics_type, logistics_sub_type = "MANUAL", ""

    return ShipmentInfo.objects.create(
        order=order,
        logistics_type=logistics_type,
        logistics_sub_type=logistics_sub_type,
        shipping_status="pending",
    )


@api_view(["POST"])
@permission_classes([AllowAny])
def vendor_order_update_shipping(request):
    """
    更新出貨狀態，同時可回填物流商與物流單號。
    URL: /vendor/order/updateShipping
    body: {
        vendor_id, order_id,
        shipping_status,            # 可省略：只回填單號、不改狀態
        shipping_carrier,           # 可省略
        tracking_number,            # 可省略；改成「已出貨」時必須有單號（或已建立綠界物流單）
    }
    """
    vendor_id = request.data.get("vendor_id")
    order_id = request.data.get("order_id")
    shipping_status = request.data.get("shipping_status")

    # None 代表這次沒帶這個欄位（維持原值）；空字串代表要清掉
    raw_carrier = request.data.get("shipping_carrier")
    raw_tracking = request.data.get("tracking_number")
    carrier = None if raw_carrier is None else str(raw_carrier).strip()
    tracking_number = None if raw_tracking is None else str(raw_tracking).strip()

    if not vendor_id:
        return Response({
            "success": False,
            "err": "vendor_id is required"
        }, status=status.HTTP_400_BAD_REQUEST)

    if not order_id:
        return Response({
            "success": False,
            "err": "order_id is required"
        }, status=status.HTTP_400_BAD_REQUEST)

    if not shipping_status and carrier is None and tracking_number is None:
        return Response({
            "success": False,
            "err": "shipping_status is required"
        }, status=status.HTTP_400_BAD_REQUEST)

    if carrier is not None and len(carrier) > 30:
        return Response({
            "success": False,
            "err": "物流商名稱最多 30 個字"
        }, status=status.HTTP_400_BAD_REQUEST)

    if tracking_number is not None and tracking_number and not TRACKING_NUMBER_PATTERN.fullmatch(tracking_number):
        return Response({
            "success": False,
            "err": "物流單號只能包含英文、數字與「-」，長度 4～50 字"
        }, status=status.HTTP_400_BAD_REQUEST)

    valid_status = [
        "unshipped",
        "preparing",
        "shipped",
        "delivered",
        "cancelled"
    ]

    if shipping_status and shipping_status not in valid_status:
        return Response({
            "success": False,
            "err": "Invalid shipping_status"
        }, status=status.HTTP_400_BAD_REQUEST)

    order_items = OrderItem.objects.filter(
        order_id=order_id,
        product__vendor_id=vendor_id
    ).select_related("order", "product")

    if not order_items.exists():
        return Response({
            "success": False,
            "err": "Order not found or does not belong to this vendor"
        }, status=status.HTTP_404_NOT_FOUND)

    order = order_items[0].order

    # 沒帶 shipping_status 代表只回填單號，狀態維持不變
    previous_shipping_status = order.shipping_status
    if not shipping_status:
        shipping_status = previous_shipping_status

    if order.order_status == "cancelled" and shipping_status != "cancelled":
        return Response({
            "success": False,
            "err": "此訂單已取消，無法更新出貨資料"
        }, status=status.HTTP_400_BAD_REQUEST)

    if (
        shipping_status in ("shipped", "delivered")
        and order.payment_status not in ("paid", "completed")
    ):
        return Response({
            "success": False,
            "err": "訂單尚未完成付款，不能標記為已出貨或已送達"
        }, status=status.HTTP_400_BAD_REQUEST)

    existing_shipment = ShipmentInfo.objects.filter(order=order).first()
    has_ecpay_logistics = bool(
        existing_shipment and existing_shipment.ecpay_logistics_id
    )
    effective_tracking = (
        tracking_number
        if tracking_number is not None
        else ((existing_shipment.tracking_number if existing_shipment else "") or "")
    )

    # 改成「已出貨」一定要能追蹤：自行出貨要填單號，走綠界的已經有綠界物流編號
    if (
        shipping_status == "shipped"
        and previous_shipping_status != "shipped"
        and not effective_tracking
        and not has_ecpay_logistics
    ):
        return Response({
            "success": False,
            "err": "標記為已出貨前，請先填寫物流單號"
        }, status=status.HTTP_400_BAD_REQUEST)

    # Order 與 ShipmentInfo 使用不同的初始狀態名稱：
    # Order: unshipped
    # ShipmentInfo: pending
    shipment_status_map = {
        "unshipped": "pending",
        "preparing": "preparing",
        "shipped": "shipped",
        "delivered": "delivered",
        "cancelled": "cancelled",
    }

    status_changed = shipping_status != previous_shipping_status
    needs_shipped_at = shipping_status in ("shipped", "delivered") and not (
        existing_shipment and existing_shipment.shipped_at
    )

    with transaction.atomic():
        order.shipping_status = shipping_status

        update_fields = ["shipping_status"]

        # 第一次轉成 delivered 才寫入 delivered_at，這是廠商鑑賞期結算的起算點，
        # 不能因為之後又被重複呼叫同一個狀態而被覆蓋掉。
        if shipping_status == "delivered" and not order.delivered_at:
            order.delivered_at = timezone.now()
            update_fields.append("delivered_at")

        order.save(update_fields=update_fields)

        shipment = existing_shipment
        shipment_created = False

        # 物流資料統一存在 ShipmentInfo。要寫單號／出貨時間但這張訂單沒有
        # ShipmentInfo（早期建立的舊訂單）時才補建一筆。
        if shipment is None and (
            carrier is not None or tracking_number is not None or needs_shipped_at
        ):
            shipment = _create_manual_shipment(order)
            shipment_created = True

        if shipment is not None:
            shipment_fields = []

            # 補建的那筆也要跟訂單目前的出貨狀態對齊
            if status_changed or shipment_created:
                shipment.shipping_status = shipment_status_map[shipping_status]
                shipment_fields.append("shipping_status")

            if carrier is not None:
                shipment.carrier = carrier or None
                shipment_fields.append("carrier")

            if tracking_number is not None:
                shipment.tracking_number = tracking_number or None
                shipment_fields.append("tracking_number")

            # 第一次轉成 shipped 才寫入 shipped_at（報表與匯出用），之後不覆蓋。
            # 直接從待出貨跳到已送達也補一個出貨時間，報表才不會缺。
            if needs_shipped_at:
                shipment.shipped_at = timezone.now()
                shipment_fields.append("shipped_at")

            if shipment_fields:
                shipment.save(update_fields=shipment_fields + ["updated_at"])

    # 只有狀態真的有變才通知消費者；單純回填/修正單號不重複推播
    if status_changed:
        from api.views.shipping import notify_shipping_status
        notify_shipping_status(order, shipping_status, shipment)

    return Response({
        "success": True,
        "err": "",
        "order_id": str(order.order_id),
        "shipping_status": order.shipping_status,
        "shipping_carrier": shipment.carrier if shipment else None,
        "tracking_number": shipment.tracking_number if shipment else None,
        "shipped_at": (
            shipment.shipped_at.isoformat()
            if shipment and shipment.shipped_at
            else None
        ),
        "shipment_status": (
            shipment.shipping_status
            if shipment
            else None
        )
    }, status=status.HTTP_200_OK)
