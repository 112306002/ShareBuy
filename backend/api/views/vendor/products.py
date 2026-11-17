"""廠商商品：新增／修改／上下架／刪除、商品與活動的檔期衝突、商品下架連動 KOC 任務、圖片與簡介附件上傳"""
import logging
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework import status
from django.utils import timezone
from datetime import timedelta
from django.db import transaction

from api.product_options import has_varied_option_prices
from api.vendor_pricing import (
    PENDING_PRICE, PENDING_PRICE_ERROR, keep_option_prices, notify_vendor_priced, parse_suggested_price,
    without_vendor_prices,
)
from django.db.models import Sum
from api.error_messages import internal_error_message, serializer_error_message
from api.r2_storage import upload_image_to_r2
from api.product_description_files import DescriptionFileError, upload_description_file

logger = logging.getLogger(__name__)

from api.views.constants import (
    resync_bundle_stock,
)
from api.models import (
    Vendor, Product, CampaignProduct, KOCMissionNew, OrderItem, ProductBundleItem,
)

from api.vendor_serializers import (
    VendorProductCreateSerializer,
    VendorProductUpdateSerializer,
    VendorProductStatusSerializer,
)





def _vendor_product_create_impl(request, platform=False):
    """
    新增商品
    URL: /vendor/product/create

    廠商新增的商品是待定價：送來的價格只當建議售價，選項售價、買多優惠不吃，
    等平台定價後才上架（見 api/vendor_pricing.py）。平台端（platform=True）照填的價格。
    """
    from api.product_options import (
        ProductOptionError, apply_images, apply_options, parse_image_urls, parse_options, parse_quantity_prices,
        validate_quantity_prices,
    )

    data = request.data.copy()

    if not data.get("status"):
        data["status"] = "active"

    suggested_price = None
    if not platform:
        suggested_price, error = parse_suggested_price(request.data, required=True)
        if error:
            return Response({"success": False, "err": error}, status=status.HTTP_400_BAD_REQUEST)
        data = without_vendor_prices(data)
        # 待定價期間先放建議售價（price 不能是空的），平台定價時會改掉
        data["price"] = suggested_price
        data["status"] = PENDING_PRICE

    serializer = VendorProductCreateSerializer(data=data)

    if not serializer.is_valid():
        return Response({
            "success": False,
            "err": serializer_error_message(serializer.errors)
        }, status=status.HTTP_400_BAD_REQUEST)

    vendor_id = serializer.validated_data.get("vendor_id")

    if not Vendor.objects.filter(vendor_id=vendor_id).exists():
        return Response({
            "success": False,
            "err": "Vendor not found"
        }, status=status.HTTP_404_NOT_FOUND)

    # 多張照片與選項（見 api/product_options.py）：先全部驗證，有錯就不建立商品
    try:
        image_urls = parse_image_urls(request.data)
        parsed_options = parse_options(request.data)
        quantity_prices = parse_quantity_prices(request.data)
    except ProductOptionError as error:
        return Response({"success": False, "err": str(error)}, status=status.HTTP_400_BAD_REQUEST)
    if not platform:
        quantity_prices = None
        if parsed_options is not None:
            keep_option_prices(None, parsed_options[1])
    if image_urls is None and data.get("image_url"):
        image_urls = [data.get("image_url")]

    try:
        with transaction.atomic():
            product = serializer.save()
            if suggested_price is not None:
                product.suggested_price = suggested_price
                product.save(update_fields=["suggested_price"])
            if image_urls is not None:
                apply_images(product, image_urls)
            if parsed_options is not None:
                apply_options(product, *parsed_options)
            if quantity_prices is not None:
                product.quantity_prices = quantity_prices
                product.save(update_fields=['quantity_prices'])
            validate_quantity_prices(product)
    except ProductOptionError as error:
        return Response({"success": False, "err": str(error)}, status=status.HTTP_400_BAD_REQUEST)

    return Response({
        "success": True,
        "err": "",
        "product_id": product.product_id,
        "status": product.status
    }, status=status.HTTP_201_CREATED)


@api_view(["POST"])
@permission_classes([AllowAny])
def vendor_product_create(request):
    return _vendor_product_create_impl(request, platform=False)


def _vendor_product_update_impl(request, platform=False):
    """
    修改商品資料
    URL: /vendor/product/update

    廠商不能改售價、優惠價、選項售價、買多優惠，只能改建議售價；待定價的商品廠商也不能自己上架。
    平台端（platform=True）存檔時，待定價的商品就算定價完成，改成上架（除非同時指定下架）。
    """
    product_id = request.data.get("product_id")
    vendor_id = request.data.get("vendor_id")

    if not product_id:
        return Response({
            "success": False,
            "err": "product_id is required"
        }, status=status.HTTP_400_BAD_REQUEST)

    if not vendor_id:
        return Response({
            "success": False,
            "err": "vendor_id is required"
        }, status=status.HTTP_400_BAD_REQUEST)

    try:
        product = Product.objects.get(product_id=product_id, vendor_id=vendor_id)
    except Product.DoesNotExist:
        return Response({
            "success": False,
            "err": "Product not found"
        }, status=status.HTTP_404_NOT_FOUND)

    # 組合商品的庫存是算出來的，不能從一般商品編輯直接改
    if product.is_bundle:
        return Response({
            "success": False,
            "err": "組合商品請到「組合商品」頁面修改"
        }, status=status.HTTP_400_BAD_REQUEST)

    from api.product_options import (
        ProductOptionError, apply_images, apply_options, parse_image_urls, parse_options, parse_quantity_prices,
        validate_quantity_prices,
    )

    data = request.data
    suggested_price = None
    if not platform:
        suggested_price, error = parse_suggested_price(request.data, required=False)
        if error:
            return Response({"success": False, "err": error}, status=status.HTTP_400_BAD_REQUEST)
        data = without_vendor_prices(request.data)
        if product.status == PENDING_PRICE or data.get("status") not in (None, "active", "inactive"):
            data.pop("status", None)

    serializer = VendorProductUpdateSerializer(
        product,
        data=data,
        partial=True
    )

    if not serializer.is_valid():
        return Response({
            "success": False,
            "err": serializer_error_message(serializer.errors)
        }, status=status.HTTP_400_BAD_REQUEST)

    try:
        image_urls = parse_image_urls(request.data)
        parsed_options = parse_options(request.data)
        quantity_prices = parse_quantity_prices(request.data)
    except ProductOptionError as error:
        return Response({"success": False, "err": str(error)}, status=status.HTTP_400_BAD_REQUEST)
    if not platform:
        quantity_prices = None
        if parsed_options is not None:
            keep_option_prices(product, parsed_options[1])

    # 已經是不同售價的舊資料不擋，才不會連改庫存都改不了
    had_varied_prices = has_varied_option_prices(product)
    previous_status = product.status

    try:
        with transaction.atomic():
            serializer.save()
            if suggested_price is not None:
                product.suggested_price = suggested_price
                product.save(update_fields=["suggested_price"])
            priced_now = platform and product.status == PENDING_PRICE
            if priced_now:
                product.status = "active"
                product.save(update_fields=["status"])
            if image_urls is not None:
                apply_images(product, image_urls)
            if parsed_options is not None:
                apply_options(product, *parsed_options)
            if quantity_prices is not None:
                product.quantity_prices = quantity_prices
                product.save(update_fields=['quantity_prices'])
            validate_quantity_prices(product)
            if not had_varied_prices and has_varied_option_prices(product):
                fixed_campaign = find_running_fixed_discount_campaign(product.product_id)
                if fixed_campaign is not None:
                    raise ProductOptionError(
                        f"此商品參加的活動「{fixed_campaign.name}」是固定金額折扣，選項不能設定不同售價；"
                        "請先把活動折扣改成百分比，已有優惠碼被使用的活動要等活動結束後再調整"
                    )
    except ProductOptionError as error:
        return Response({"success": False, "err": str(error)}, status=status.HTTP_400_BAD_REQUEST)

    if priced_now:
        notify_vendor_priced(product, first_time=True)

    # 單品庫存變了，用到它的組合可售組數也要跟著更新
    resync_bundle_stock(component_ids=[product.product_id])

    # 商品下架/上架連動用這個商品推廣的 KOC 任務（見 _delist_missions_for_product）
    moved_count = 0
    restored_count = 0
    skipped_count = 0
    if previous_status == "active" and product.status == "inactive":
        moved_count = _delist_missions_for_product(product)
    elif previous_status == "inactive" and product.status == "active":
        restored_count, skipped_count = _relist_missions_for_product(product)

    return Response({
        "success": True,
        "err": "",
        "product_id": product.product_id,
        "moved_mission_count": moved_count,
        "restored_mission_count": restored_count,
        "skipped_mission_count": skipped_count,
    }, status=status.HTTP_200_OK)


@api_view(["POST"])
@permission_classes([AllowAny])
def vendor_product_update(request):
    return _vendor_product_update_impl(request, platform=False)


def _vendor_product_update_status_impl(request, platform=False):
    """
    商品上架 / 下架
    URL: /vendor/product/updateStatus
    """
    serializer = VendorProductStatusSerializer(data=request.data)

    if not serializer.is_valid():
        return Response({
            "success": False,
            "err": serializer_error_message(serializer.errors)
        }, status=status.HTTP_400_BAD_REQUEST)

    product_id = serializer.validated_data["product_id"]
    vendor_id = serializer.validated_data["vendor_id"]
    new_status = serializer.validated_data["status"]

    if new_status not in ["active", "inactive"]:
        return Response({
            "success": False,
            "err": "Invalid status"
        }, status=status.HTTP_400_BAD_REQUEST)

    try:
        product = Product.objects.get(product_id=product_id, vendor_id=vendor_id)
    except Product.DoesNotExist:
        return Response({
            "success": False,
            "err": "Product not found"
        }, status=status.HTTP_404_NOT_FOUND)

    if not platform and product.status == PENDING_PRICE:
        return Response({"success": False, "err": PENDING_PRICE_ERROR}, status=status.HTTP_400_BAD_REQUEST)

    previous_status = product.status
    product.status = new_status
    product.save()

    # 組成商品下架時，用到它的組合可售組數會變 0；重新上架再算回來
    if not product.is_bundle:
        resync_bundle_stock(component_ids=[product.product_id])

    # 商品下架/上架連動用這個商品推廣的 KOC 任務：下架時還沒結案的任務先移到已結案
    # （不算違規）；重新上架時，如果活動還沒真的過期就復原回原本階段。
    moved_count = 0
    restored_count = 0
    skipped_count = 0
    if previous_status == "active" and new_status == "inactive":
        moved_count = _delist_missions_for_product(product)
    elif previous_status == "inactive" and new_status == "active":
        restored_count, skipped_count = _relist_missions_for_product(product)

    return Response({
        "success": True,
        "err": "",
        "product_id": product.product_id,
        "status": product.status,
        "moved_mission_count": moved_count,
        "restored_mission_count": restored_count,
        "skipped_mission_count": skipped_count,
    }, status=status.HTTP_200_OK)


@api_view(["POST"])
@permission_classes([AllowAny])
def vendor_product_update_status(request):
    return _vendor_product_update_status_impl(request, platform=False)


def _vendor_product_delete_impl(request):
    """
    刪除商品
    URL: /vendor/product/delete

    只有未被活動綁定、且沒有訂單紀錄的商品可以刪除。
    """
    vendor_id = request.data.get("vendor_id")
    product_id = request.data.get("product_id")

    if not vendor_id:
        return Response({
            "success": False,
            "err": "vendor_id is required"
        }, status=status.HTTP_400_BAD_REQUEST)

    if not product_id:
        return Response({
            "success": False,
            "err": "product_id is required"
        }, status=status.HTTP_400_BAD_REQUEST)

    try:
        product = Product.objects.get(
            product_id=product_id,
            vendor_id=vendor_id
        )
    except Product.DoesNotExist:
        return Response({
            "success": False,
            "err": "Product not found"
        }, status=status.HTTP_404_NOT_FOUND)

    # 已綁定活動，不允許刪除
    if CampaignProduct.objects.filter(
        product=product
    ).exists():
        return Response({
            "success": False,
            "err": "此商品已綁定活動，無法刪除；請改為下架商品"
        }, status=status.HTTP_400_BAD_REQUEST)

    # 被組合商品用到，不允許刪除（組合內容會憑空少一項）
    if ProductBundleItem.objects.filter(
        component=product
    ).exists():
        return Response({
            "success": False,
            "err": "此商品已被組合商品使用，請先從組合中移除，或改為下架商品"
        }, status=status.HTTP_400_BAD_REQUEST)

    # 已有訂單紀錄，不允許刪除
    if OrderItem.objects.filter(
        product=product
    ).exists():
        return Response({
            "success": False,
            "err": "此商品已有訂單紀錄，無法刪除；請改為下架商品"
        }, status=status.HTTP_400_BAD_REQUEST)

    deleted_product_id = product.product_id
    product.delete()

    return Response({
        "success": True,
        "err": "",
        "product_id": deleted_product_id
    }, status=status.HTTP_200_OK)


@api_view(["POST"])
@permission_classes([AllowAny])
def vendor_product_delete(request):
    return _vendor_product_delete_impl(request)


def _vendor_product_getlist_impl(request):
    """
    獲取商品清單
    URL: /vendor/product/getlist
    """
    vendor_id = request.GET.get("vendor_id")
    product_status = request.GET.get("status")
    # 預設只列一般商品；組合商品有自己的頁面（/vendor/bundle/getlist）
    include_bundles = request.GET.get("include_bundles") in ("1", "true", "True")

    if not vendor_id:
        return Response({
            "success": False,
            "err": "vendor_id is required"
        }, status=status.HTTP_400_BAD_REQUEST)

    products = Product.objects.filter(vendor_id=vendor_id)

    if not include_bundles:
        products = products.filter(is_bundle=False)

    if product_status:
        products = products.filter(status=product_status)

    # 透過 OrderItem 加總每個商品「實際」賣出的數量與銷售額，
    # 而不是讓前端顯示寫死的 0。
    sold_data = (
        OrderItem.objects
        .filter(
            product__vendor_id=vendor_id,
            order__payment_status__in=["paid", "completed"]
        )
        .values("product_id")
        .annotate(
            quantity_sold=Sum("quantity"),
            total_sales=Sum("subtotal")
        )
    )

    sold_map = {
        row["product_id"]: {
            "quantity_sold": row["quantity_sold"] or 0,
            "total_sales": row["total_sales"] or 0
        }
        for row in sold_data
    }

    # 「推廣中」要看商品是否真的掛在一個「進行中」的活動上
    # （活動狀態為 active，且現在時間落在 start_date ~ end_date 之間），
    # 不是單純看商品自己的上架/下架狀態。
    now = timezone.now()

    promoting_product_ids = set(
        CampaignProduct.objects
        .filter(
            product__vendor_id=vendor_id,
            campaign__status="active",
            campaign__start_date__lte=now,
            campaign__end_date__gte=now
        )
        .values_list("product_id", flat=True)
    )

    bound_campaign_map = _bound_campaigns_by_product(vendor_id)

    from api.product_options import product_image_urls, serialize_options

    product_list = []

    for product in products.prefetch_related('options'):
        sold_info = sold_map.get(
            product.product_id,
            {"quantity_sold": 0, "total_sales": 0}
        )

        product_list.append({
            "product_id": product.product_id,
            "product_name": product.product_name,
            "description": product.description,
            "description_files": product.description_files or [],
            "image_url": product.image_url,
            "price": product.price,
            "discounted_price": product.discounted_price,
            # 廠商填的建議售價；status 是 pending_price 時 price 還只是建議售價，平台還沒定價
            "suggested_price": product.suggested_price,
            "stock": product.stock,
            "quantity_sold": sold_info["quantity_sold"],
            "total_sales": int(sold_info["total_sales"]),
            "is_promoting": product.product_id in promoting_product_ids,
            "bound_campaigns": bound_campaign_map.get(product.product_id, []),
            "is_bundle": product.is_bundle,
            # 跟平台談好的收貨成本價（唯讀，由平台設定）；null 代表平台還沒設定
            "cost_price": float(product.cost_price) if product.cost_price is not None else None,
            "vendor_sku": product.vendor_sku,
            "min_order_quantity": product.min_order_quantity,
            "category": product.category,
            "status": product.status,
            "image_urls": product_image_urls(product),
            # 商品選項（例如顏色），每個選項各自的庫存；沒有選項是 null／[]
            "option_label": product.option_label,
            "option_label2": product.option_label2,
            "options": serialize_options(product, include_sku=True),
            "quantity_prices": product.quantity_prices or [],
        })

    return Response({
        "success": True,
        "err": "",
        "products": product_list
    }, status=status.HTTP_200_OK)


@api_view(["GET"])
@permission_classes([AllowAny])
def vendor_product_getlist(request):
    return _vendor_product_getlist_impl(request)



# ──────────────────────────────────────────────
# 商品 ↔ 活動 綁定限制：同一商品同一時間只能綁一個活動
# ──────────────────────────────────────────────
#
# 「佔用期間」= 活動 start_date ~ end_date。
# 不加 promo_days：constants.sync_expired_promoting_missions() 在 end_date 一過
# 就會把該活動的優惠碼改成 expired、任務轉 completed、活動轉 closed，
# 實際上 end_date 之後折扣碼已經不能用，商品也就不再被這個活動推廣。
#
# 不佔用商品的狀態：
# - draft：兩個草稿可以選同一商品，先發佈的佔住，後發佈的在發佈時被擋。
# - closed：只會由 sync 在 end_date 過後寫入（沒有手動結案流程），代表已結束。

CAMPAIGN_NON_OCCUPYING_STATUSES = ("draft", "closed")


def _campaign_occupied_until(campaign):
    return campaign.end_date


def find_product_campaign_conflict(
    product_id,
    start_datetime,
    end_datetime,
    exclude_campaign_id=None,
):
    """
    回傳與 [start_datetime, end_datetime] 期間重疊、
    且已綁定同一商品的其他已發佈活動；沒有衝突回傳 None。
    """
    new_until = end_datetime

    campaign_products = (
        CampaignProduct.objects
        .filter(product_id=product_id)
        .exclude(campaign__status__in=CAMPAIGN_NON_OCCUPYING_STATUSES)
        .select_related("campaign")
    )

    if exclude_campaign_id is not None:
        campaign_products = campaign_products.exclude(
            campaign_id=exclude_campaign_id
        )

    for campaign_product in campaign_products:
        other = campaign_product.campaign
        if (
            other.start_date <= new_until
            and start_datetime <= _campaign_occupied_until(other)
        ):
            return other

    return None


def find_running_fixed_discount_campaign(product_id):
    """商品目前參加中、折扣是固定金額的已發佈活動；沒有回傳 None。"""
    campaign_product = (
        CampaignProduct.objects
        .filter(product_id=product_id, discount_type="fixed", campaign__end_date__gte=timezone.now())
        .exclude(campaign__status__in=CAMPAIGN_NON_OCCUPYING_STATUSES)
        .select_related("campaign")
        .first()
    )
    return campaign_product.campaign if campaign_product else None


def product_campaign_conflict_message(campaign):
    occupied_until = timezone.localtime(
        _campaign_occupied_until(campaign)
    ).date().isoformat()
    start = timezone.localtime(campaign.start_date).date().isoformat()

    return (
        f"此商品已綁定活動「{campaign.name}」"
        f"（{start} ~ {occupied_until}），"
        f"同一商品同一時間只能參加一個活動，請調整活動日期或改選其他商品"
    )


def _bound_campaigns_by_product(vendor_id):
    """
    {product_id: [目前或之後會佔用該商品的已發佈活動（依開始日排序）]}
    給建立活動精靈判斷「選的日期是否跟既有活動重疊」用，一般商品與組合商品共用。
    """
    now = timezone.now()
    bound_campaign_map = {}

    for campaign_product in (
        CampaignProduct.objects
        .filter(product__vendor_id=vendor_id)
        .exclude(campaign__status__in=CAMPAIGN_NON_OCCUPYING_STATUSES)
        .select_related("campaign")
    ):
        campaign = campaign_product.campaign
        occupied_until = _campaign_occupied_until(campaign)

        if occupied_until < now:
            continue

        bound_campaign_map.setdefault(campaign_product.product_id, []).append({
            "campaign_id": str(campaign.campaign_id),
            "name": campaign.name,
            "start_date": timezone.localtime(campaign.start_date).date().isoformat(),
            "occupied_until": timezone.localtime(occupied_until).date().isoformat(),
        })

    for bound_list in bound_campaign_map.values():
        bound_list.sort(key=lambda item: item["start_date"])

    return bound_campaign_map


def _activate_product_if_needed(product):
    """
    商品被綁進活動、或被選為組合商品的組成品時，自動把它改成上架（active）。
    廠商／平台之後仍可以手動把它下架，這裡只是省去「先手動上架才能綁活動」這一步。
    待定價的商品不會被自動上架，要等平台定價。
    """
    if product.status not in ("active", PENDING_PRICE):
        product.status = "active"
        product.save(update_fields=["status"])


def _apply_product_description(product, data):
    """
    活動精靈裡的商品簡介寫回活動綁定的商品（商城商品頁同一份）：
    product_description 是文字（選既有商品／組合時才帶；新商品的文字在 product.description），
    product_description_files 是附件（新舊商品都帶在最外層）。沒帶的欄位不更動。
    """
    update_fields = []

    description = data.get("product_description")
    if description is not None:
        description = description.strip()
        if description != (product.description or ""):
            product.description = description
            update_fields.append("description")

    files = data.get("product_description_files")
    if files is not None and files != (product.description_files or []):
        product.description_files = files
        update_fields.append("description_files")

    if update_fields:
        product.save(update_fields=update_fields)


# ==============================================================================
# 商品下架／重新上架連動 KOC 任務：道理跟上面活動下架一樣，但觸發點是「商品」本身
# 被下架，不是整個活動被下架——活動狀態不動，只動商品底下那些活動的任務。
# 一個活動目前實務上都只綁一個商品（CampaignProduct 雖然設計成多對多，但現有資料
# 每個活動都剛好一個商品），所以商品一下架，等於底下活動也沒有商品可以推廣了。
# ==============================================================================

def _delist_missions_for_product(product):
    """商品下架：把推廣這個商品的活動底下還沒結案的任務記下階段、改成已結案。冪等。"""
    campaign_ids = CampaignProduct.objects.filter(product=product).values_list('campaign_id', flat=True)

    missions = KOCMissionNew.objects.filter(
        application__campaign_id__in=list(campaign_ids)
    ).exclude(stage='completed')

    count = 0
    for mission in missions:
        mission.stage_before_delist = mission.stage
        mission.stage = 'completed'
        mission.end_reason = 'product_delisted'
        mission.save(update_fields=['stage_before_delist', 'stage', 'end_reason'])
        count += 1

    return count


def _relist_missions_for_product(product):
    """
    商品重新上架：把因為這個商品下架而結案的任務復原回原本階段。

    活動如果已經真的過期（超過 end_date + promo_days 寬限期），就不恢復，維持已結案；
    回傳 (restored_count, skipped_count)。
    """
    campaign_ids = CampaignProduct.objects.filter(product=product).values_list('campaign_id', flat=True)

    missions = KOCMissionNew.objects.filter(
        application__campaign_id__in=list(campaign_ids),
        end_reason='product_delisted',
        stage_before_delist__isnull=False,
    ).select_related('application__campaign')

    restored = 0
    skipped = 0
    now = timezone.now()

    for mission in missions:
        campaign = mission.application.campaign
        deadline = campaign.end_date + timedelta(days=campaign.promo_days or 0)

        if now > deadline:
            skipped += 1
            continue

        mission.stage = mission.stage_before_delist
        mission.stage_before_delist = None
        mission.end_reason = None
        mission.save(update_fields=['stage', 'stage_before_delist', 'end_reason'])
        restored += 1

    return restored, skipped


def _vendor_upload_image_impl(request):
    """
    上傳商品圖片到 R2，回傳圖片網址
    URL: /vendor/product/upload-image
    """
    file_obj = request.FILES.get('image')

    if not file_obj:
        return Response({
            "success": False,
            "err": "請提供圖片檔案（欄位名稱：image）"
        }, status=status.HTTP_400_BAD_REQUEST)

    try:
        image_url = upload_image_to_r2(file_obj, file_obj.name)
        return Response({
            "success": True,
            "image_url": image_url
        }, status=status.HTTP_200_OK)
    except Exception as e:
        return Response({
            "success": False,
            "err": internal_error_message("圖片上傳失敗")
        }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


@api_view(["POST"])
@permission_classes([AllowAny])
def vendor_upload_image(request):
    return _vendor_upload_image_impl(request)


def _upload_description_file_impl(request):
    """
    上傳商品簡介附件（說明圖或型錄 PDF）到 R2，回傳 {url, name, kind, size}；
    存檔要等活動精靈送出時，跟著 product_description_files 一起寫回商品。
    URL: /vendor/product/upload-description-file（multipart，欄位 file）
    """
    try:
        file_info = upload_description_file(request.FILES.get("file"))
    except DescriptionFileError as error:
        return Response({"success": False, "err": str(error)}, status=status.HTTP_400_BAD_REQUEST)
    except Exception:
        logger.exception("商品簡介附件上傳失敗")
        return Response({
            "success": False,
            "err": internal_error_message("檔案上傳失敗")
        }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
    return Response({"success": True, "err": "", "file": file_info}, status=status.HTTP_200_OK)


@api_view(["POST"])
@permission_classes([AllowAny])
def vendor_upload_description_file(request):
    return _upload_description_file_impl(request)
