"""廠商組合商品（例：A 商品 x2 + B 商品 x1）"""
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework import status
from django.db import transaction

from django.db.models import Sum
from api.error_messages import internal_error_message, serializer_error_message


from api.views.constants import (
    resync_bundle_stock,
)
from api.models import (
    Vendor, Product, CampaignProduct, OrderItem, ProductBundleItem,
)

from api.vendor_serializers import (
    VendorBundleSaveSerializer,
)
from api.vendor_pricing import PENDING_PRICE, parse_suggested_price, without_vendor_prices
from .products import _activate_product_if_needed, _bound_campaigns_by_product





# ──────────────────────────────────────────────
# Vendor 組合商品（例：A 商品 x2 + B 商品 x1）
# ──────────────────────────────────────────────
#
# 組合本身是一筆 Product（is_bundle=True），所以購物車、訂單、活動綁定、優惠碼、
# 月結、「一個商品一次只能綁一個活動」都直接沿用一般商品的流程。
# 組成內容記在 ProductBundleItem；庫存規則見 constants.py「庫存（含組合商品）」。


def _bundle_contents_map(product_ids):
    """{bundle_id: [(組成商品 Product, 每組數量)]}，給訂單明細展開組合內容用"""
    contents = {}
    for bundle_item in (
        ProductBundleItem.objects
        .filter(bundle_id__in=list(set(product_ids)))
        .select_related("component")
        .order_by("bundle_item_id")
    ):
        contents.setdefault(bundle_item.bundle_id, []).append(
            (bundle_item.component, bundle_item.quantity)
        )
    return contents


def _order_item_bundle_contents(order_item, bundle_map):
    """
    訂單品項若是組合，回傳出貨時要裝的內容（數量已乘上購買組數）：
    買 2 組「防曬乳 x2 + 卸妝油 x1」→ 防曬乳 x4、卸妝油 x2
    """
    if not order_item.product.is_bundle:
        return []
    return [
        {
            "product_id": component.product_id,
            "vendor_sku": component.vendor_sku,
            "product_name": component.product_name,
            "quantity_per_bundle": per_bundle,
            "quantity": per_bundle * order_item.quantity,
        }
        for component, per_bundle in bundle_map.get(order_item.product_id, [])
    ]


def _validate_bundle_components(vendor_id, items):
    """
    確認組成商品都是這個廠商的一般商品（不能放別人的商品，也不能組合裡再放組合）。
    回傳 (錯誤訊息 or None, {product_id: Product})
    """
    product_ids = [item["product_id"] for item in items]

    components = {
        product.product_id: product
        for product in Product.objects.filter(
            product_id__in=product_ids,
            vendor_id=vendor_id,
            is_bundle=False
        )
    }

    if len(components) != len(product_ids):
        return "組合只能選擇自己商品庫中的一般商品（不能放入其他組合）", components

    # 有選項的商品各選項分開記庫存，組合不知道要扣哪個選項
    with_options = [p.product_name for p in components.values() if p.option_label]
    if with_options:
        return f"有選項的商品不能放進組合：{'、'.join(with_options)}", components

    return None, components


def _bundle_return_policy(components):
    """組成商品只要有一個不適用七天鑑賞期，整組就不適用，原因沿用該商品的原因。"""
    for product in components:
        if not product.is_returnable:
            return False, product.non_returnable_reason
    return True, None


def _bundle_ad_category(components):
    """組成商品廣告類別都一樣就沿用，不一樣就歸類為 other。"""
    categories = {product.ad_category for product in components}
    return categories.pop() if len(categories) == 1 else "other"


def _serialize_bundle(bundle, bundle_items, bound_campaign_map, sold_info, has_orders):
    items = [
        {
            "product_id": bundle_item.component.product_id,
            "product_name": bundle_item.component.product_name,
            "price": bundle_item.component.price,
            "stock": bundle_item.component.stock,
            "status": bundle_item.component.status,
            "image_url": bundle_item.component.image_url,
            "quantity": bundle_item.quantity,
        }
        for bundle_item in bundle_items
    ]

    return {
        "bundle_id": bundle.product_id,
        "product_id": bundle.product_id,
        "product_name": bundle.product_name,
        "description": bundle.description,
        "description_files": bundle.description_files or [],
        "price": bundle.price,
        "discounted_price": bundle.discounted_price,
        "suggested_price": bundle.suggested_price,
        "image_url": bundle.image_url,
        "category": bundle.category,
        "status": bundle.status,
        "is_bundle": True,
        # 可售組數（由組成商品庫存換算）
        "stock": bundle.stock,
        "items": items,
        "items_total_price": sum(item["price"] * item["quantity"] for item in items),
        # 已有訂單的組合不能再改組成內容，否則舊訂單取消時會加回錯的庫存
        "items_locked": has_orders,
        "quantity_sold": sold_info["quantity_sold"],
        "total_sales": int(sold_info["total_sales"]),
        "bound_campaigns": bound_campaign_map.get(bundle.product_id, []),
    }


def _vendor_bundle_getlist_impl(request):
    """
    組合商品清單
    URL: /vendor/bundle/getlist?vendor_id=&status=
    """
    vendor_id = request.GET.get("vendor_id")
    bundle_status = request.GET.get("status")

    if not vendor_id:
        return Response({
            "success": False,
            "err": "vendor_id is required"
        }, status=status.HTTP_400_BAD_REQUEST)

    bundles = Product.objects.filter(vendor_id=vendor_id, is_bundle=True).order_by("-product_id")

    if bundle_status:
        bundles = bundles.filter(status=bundle_status)

    bundles = list(bundles)
    bundle_ids = [bundle.product_id for bundle in bundles]

    items_by_bundle = {}
    for bundle_item in (
        ProductBundleItem.objects
        .filter(bundle_id__in=bundle_ids)
        .select_related("component")
        .order_by("bundle_item_id")
    ):
        items_by_bundle.setdefault(bundle_item.bundle_id, []).append(bundle_item)

    ordered_bundle_ids = set(
        OrderItem.objects
        .filter(product_id__in=bundle_ids)
        .values_list("product_id", flat=True)
    )

    sold_map = {
        row["product_id"]: {
            "quantity_sold": row["quantity_sold"] or 0,
            "total_sales": row["total_sales"] or 0,
        }
        for row in (
            OrderItem.objects
            .filter(
                product_id__in=bundle_ids,
                order__payment_status__in=["paid", "completed"]
            )
            .values("product_id")
            .annotate(quantity_sold=Sum("quantity"), total_sales=Sum("subtotal"))
        )
    }

    bound_campaign_map = _bound_campaigns_by_product(vendor_id)

    return Response({
        "success": True,
        "err": "",
        "bundles": [
            _serialize_bundle(
                bundle,
                items_by_bundle.get(bundle.product_id, []),
                bound_campaign_map,
                sold_map.get(bundle.product_id, {"quantity_sold": 0, "total_sales": 0}),
                bundle.product_id in ordered_bundle_ids,
            )
            for bundle in bundles
        ]
    }, status=status.HTTP_200_OK)


@api_view(["GET"])
@permission_classes([AllowAny])
def vendor_bundle_getlist(request):
    return _vendor_bundle_getlist_impl(request)


def _vendor_bundle_create_impl(request, platform=False):
    """
    建立組合商品
    URL: /vendor/bundle/create
    body: { vendor_id, product_name, description, price, category, image_url,
            items: [{ product_id, quantity }, ...] }

    廠商建立的組合是待定價：送來的價格（suggested_price，舊前端是 price）只當建議售價，
    等平台定價後才上架（見 api/vendor_pricing.py）。平台端（platform=True）照填的價格上架。
    """
    payload = request.data
    if not platform:
        suggested_price, error = parse_suggested_price(request.data, required=True)
        if error:
            return Response({"success": False, "err": error}, status=status.HTTP_400_BAD_REQUEST)
        payload = without_vendor_prices(request.data)
        payload["price"] = suggested_price

    serializer = VendorBundleSaveSerializer(data=payload)

    if not serializer.is_valid():
        return Response({
            "success": False,
            "err": serializer_error_message(serializer.errors)
        }, status=status.HTTP_400_BAD_REQUEST)

    data = serializer.validated_data
    vendor_id = data["vendor_id"]

    if not Vendor.objects.filter(vendor_id=vendor_id).exists():
        return Response({
            "success": False,
            "err": "Vendor not found"
        }, status=status.HTTP_404_NOT_FOUND)

    err, components = _validate_bundle_components(vendor_id, data["items"])
    if err:
        return Response({"success": False, "err": err}, status=status.HTTP_400_BAD_REQUEST)

    is_returnable, non_returnable_reason = _bundle_return_policy(components.values())

    try:
        with transaction.atomic():
            bundle = Product.objects.create(
                vendor_id=vendor_id,
                product_name=data["product_name"],
                description=data.get("description") or "",
                price=data["price"],
                discounted_price=None,
                suggested_price=None if platform else data["price"],
                stock=0,
                category=data.get("category") or None,
                image_url=data.get("image_url") or None,
                status="active" if platform else PENDING_PRICE,
                is_bundle=True,
                ad_category=_bundle_ad_category(components.values()),
                is_returnable=is_returnable,
                non_returnable_reason=non_returnable_reason,
            )

            ProductBundleItem.objects.bulk_create([
                ProductBundleItem(
                    bundle=bundle,
                    component=components[item["product_id"]],
                    quantity=item["quantity"],
                )
                for item in data["items"]
            ])

            # 組成品沒上架的話，組合商品算出來的可售組數永遠是 0，所以組成品一併自動上架
            for component in components.values():
                _activate_product_if_needed(component)

            resync_bundle_stock(bundle_ids=[bundle.product_id])

    except Exception:
        return Response({
            "success": False,
            "err": internal_error_message("組合商品建立失敗")
        }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    return Response({
        "success": True,
        "err": "",
        "bundle_id": bundle.product_id,
    }, status=status.HTTP_201_CREATED)


@api_view(["POST"])
@permission_classes([AllowAny])
def vendor_bundle_create(request):
    return _vendor_bundle_create_impl(request)


@api_view(["POST"])
@permission_classes([AllowAny])
def vendor_bundle_update(request):
    """
    修改組合商品（名稱、建議售價、說明、圖片、組成內容）
    URL: /vendor/bundle/update
    已有訂單的組合只能改名稱/建議售價/說明/圖片，組成內容不能改。
    售價由平台決定（見 api/vendor_pricing.py），這裡只更新建議售價。
    """
    suggested_price, error = parse_suggested_price(request.data, required=True)
    if error:
        return Response({"success": False, "err": error}, status=status.HTTP_400_BAD_REQUEST)
    payload = without_vendor_prices(request.data)
    payload["price"] = suggested_price
    serializer = VendorBundleSaveSerializer(data=payload)

    if not serializer.is_valid():
        return Response({
            "success": False,
            "err": serializer_error_message(serializer.errors)
        }, status=status.HTTP_400_BAD_REQUEST)

    data = serializer.validated_data
    vendor_id = data["vendor_id"]
    bundle_id = data.get("bundle_id")

    if not bundle_id:
        return Response({
            "success": False,
            "err": "bundle_id is required"
        }, status=status.HTTP_400_BAD_REQUEST)

    try:
        bundle = Product.objects.get(product_id=bundle_id, vendor_id=vendor_id, is_bundle=True)
    except Product.DoesNotExist:
        return Response({
            "success": False,
            "err": "找不到這個組合商品"
        }, status=status.HTTP_404_NOT_FOUND)

    err, components = _validate_bundle_components(vendor_id, data["items"])
    if err:
        return Response({"success": False, "err": err}, status=status.HTTP_400_BAD_REQUEST)

    current_items = {
        bundle_item.component_id: bundle_item.quantity
        for bundle_item in ProductBundleItem.objects.filter(bundle=bundle)
    }
    new_items = {item["product_id"]: item["quantity"] for item in data["items"]}
    items_changed = current_items != new_items

    if items_changed and OrderItem.objects.filter(product=bundle).exists():
        return Response({
            "success": False,
            "err": "此組合已有訂單，組成內容不能再修改（名稱、建議售價、說明、圖片可以改）；要換內容請另建新組合"
        }, status=status.HTTP_400_BAD_REQUEST)

    is_returnable, non_returnable_reason = _bundle_return_policy(components.values())

    try:
        with transaction.atomic():
            bundle.product_name = data["product_name"]
            bundle.description = data.get("description") or ""
            bundle.suggested_price = suggested_price
            bundle.category = data.get("category") or None
            bundle.image_url = data.get("image_url") or None
            bundle.ad_category = _bundle_ad_category(components.values())
            bundle.is_returnable = is_returnable
            bundle.non_returnable_reason = non_returnable_reason
            bundle.save()

            if items_changed:
                ProductBundleItem.objects.filter(bundle=bundle).delete()
                ProductBundleItem.objects.bulk_create([
                    ProductBundleItem(
                        bundle=bundle,
                        component=components[item["product_id"]],
                        quantity=item["quantity"],
                    )
                    for item in data["items"]
                ])

            # 組成品沒上架的話，組合商品算出來的可售組數永遠是 0，所以組成品一併自動上架
            for component in components.values():
                _activate_product_if_needed(component)

            resync_bundle_stock(bundle_ids=[bundle.product_id])

    except Exception:
        return Response({
            "success": False,
            "err": internal_error_message("組合商品更新失敗")
        }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    return Response({
        "success": True,
        "err": "",
        "bundle_id": bundle.product_id,
    }, status=status.HTTP_200_OK)


@api_view(["POST"])
@permission_classes([AllowAny])
def vendor_bundle_delete(request):
    """
    刪除組合商品（規則同一般商品：沒綁活動、沒訂單才能刪；否則請下架）
    URL: /vendor/bundle/delete
    上架 / 下架沿用 /vendor/product/updateStatus。
    """
    vendor_id = request.data.get("vendor_id")
    bundle_id = request.data.get("bundle_id")

    if not vendor_id or not bundle_id:
        return Response({
            "success": False,
            "err": "vendor_id 與 bundle_id 為必填"
        }, status=status.HTTP_400_BAD_REQUEST)

    try:
        bundle = Product.objects.get(product_id=bundle_id, vendor_id=vendor_id, is_bundle=True)
    except Product.DoesNotExist:
        return Response({
            "success": False,
            "err": "找不到這個組合商品"
        }, status=status.HTTP_404_NOT_FOUND)

    if CampaignProduct.objects.filter(product=bundle).exists():
        return Response({
            "success": False,
            "err": "此組合已綁定活動，無法刪除；請改為下架"
        }, status=status.HTTP_400_BAD_REQUEST)

    if OrderItem.objects.filter(product=bundle).exists():
        return Response({
            "success": False,
            "err": "此組合已有訂單紀錄，無法刪除；請改為下架"
        }, status=status.HTTP_400_BAD_REQUEST)

    # ProductBundleItem.bundle 是 CASCADE，組成明細會一起刪掉
    bundle.delete()

    return Response({
        "success": True,
        "err": "",
        "bundle_id": int(bundle_id),
    }, status=status.HTTP_200_OK)
