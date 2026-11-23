"""廠商推廣活動：草稿、建立／修改、下架／重新上架、刪除、列表、活動縮寫推薦"""
import uuid
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework import status, serializers
from django.utils import timezone
from datetime import datetime, time, timedelta
from django.db import transaction

from api.product_options import has_varied_option_prices
from django.db.models import Count
from decimal import Decimal
from api.error_messages import internal_error_message, serializer_error_message
from api.promo_codes import suggest_prefixes
from api.product_description_files import DescriptionFilesField


from api.views.constants import (
    CAMPAIGN_PENDING_DISCOUNT,
    sync_expired_promoting_missions,
)
from api.koc_commission import (
    CommissionChoiceError,
    campaign_commission_summary,
    commission_setting_of,
    platform_commission_setting,
    platform_commission_summary,
    resolve_commission_choice,
    same_commission_choice,
)
from api.models import (
    Vendor, Product, Campaigns, CampaignProduct, Application, KOCMissionNew,
    CouponNew,
)
from api.notifications import create_notification
from api.views.campaign_end import latest_end_requests, serialize_end_request

from api.vendor_serializers import (
    CodePrefixField,
    VendorCampaignCreateSerializer,
    VendorCampaignUpdateSerializer,
)
from api.vendor_pricing import PENDING_PRICE, new_product_pricing
from ._shared import hide_platform_finance
from .products import CAMPAIGN_NON_OCCUPYING_STATUSES, _activate_product_if_needed, _apply_product_description, find_product_campaign_conflict, product_campaign_conflict_message





# ──────────────────────────────────────────────
# Vendor 任務 / Campaign 管理
# ──────────────────────────────────────────────


def _commission_base_rate(commission_tiers):
    """第一層的分潤率，寫進 CampaignProduct.koc_commission_rate 給舊畫面顯示用。"""
    return Decimal(str(commission_tiers[0][1]))


def _commission_choice_from_request(request):
    """
    建立／編輯活動時的 KOC 分潤選擇（廠商端、平台端共用）：
      commission_setting      'platform' 照平台預設／'custom' 自行設定
      custom_commission_rate  自行設定時的分潤率（%）
    回傳 ((commission_mode, commission_tiers) 或 None, 錯誤 Response 或 None)。
    沒帶 commission_setting（舊前端）回傳 (None, None)，由呼叫端決定沿用原設定或用平台預設。
    舊欄位 commission_mode / commission_tiers / koc_commission_rate 一律不吃。
    """
    try:
        choice = resolve_commission_choice(
            request.data.get("commission_setting"),
            request.data.get("custom_commission_rate"),
        )
    except CommissionChoiceError as error:
        return None, Response({
            "success": False,
            "err": {"custom_commission_rate": str(error)}
        }, status=status.HTTP_400_BAD_REQUEST)
    return choice, None


def _campaign_has_koc(campaign):
    """已經有 KOC 接案（建立了任務）的活動，分潤設定鎖定不能再改。"""
    return KOCMissionNew.objects.filter(application__campaign=campaign).exists()


COMMISSION_LOCKED_ERROR = "此活動已有 KOC 接案，分潤設定無法再修改"


def _custom_commission_range():
    from api.koc_commission import custom_commission_limits, format_commission_rate
    minimum, maximum = custom_commission_limits()
    return {"min": format_commission_rate(minimum), "max": format_commission_rate(maximum)}


# ──────────────────────────────────────────────
# 活動草稿
# ──────────────────────────────────────────────
#
# 草稿是「還沒填完」的活動，所以不能套用發佈時的完整驗證：
# 預算、折扣、截止日、商品都允許先空著，發佈時才全部檢查。
# 草稿也不佔用商品（見 CAMPAIGN_NON_OCCUPYING_STATUSES），所以不做檔期衝突檢查。
#
# 資料表欄位不能是空值的部分，存草稿時補預設值：
# - start_date 沒填 → 今天；end_date 沒填 → 同 start_date
# - discount_value 沒填 → 0（前端讀回草稿時把 0 當成沒填）
# - 分潤照表單的選擇（照平台預設／自行設定）；沒選時沿用草稿原本的設定，新草稿用平台預設
# - 沒選商品，或新商品資料沒填完整 → 先不綁商品（不會建立半套商品出現在商城）


class VendorCampaignDraftSerializer(serializers.Serializer):
    vendor_id = serializers.CharField()
    campaign_id = serializers.UUIDField(required=False, allow_null=True)
    name = serializers.CharField(max_length=255)
    description = serializers.CharField(required=False, allow_blank=True, allow_null=True)
    promo_copy = serializers.CharField(required=False, allow_blank=True, allow_null=True, max_length=5000)
    promo_copy_from_description = serializers.BooleanField(required=False, default=False)
    promo_copy_files = DescriptionFilesField()
    product_description = serializers.CharField(required=False, allow_blank=True, allow_null=True, max_length=5000)
    product_description_files = DescriptionFilesField()
    reward_type = serializers.CharField(required=False, allow_blank=True, allow_null=True)
    discount_type = serializers.ChoiceField(choices=["percentage", "fixed"], required=False, allow_null=True)
    discount_value = serializers.DecimalField(max_digits=10, decimal_places=2, min_value=0, required=False, allow_null=True)
    promo_days = serializers.IntegerField(min_value=1, max_value=30, required=False, allow_null=True)
    code_prefix = CodePrefixField()
    start_date = serializers.DateField(required=False, allow_null=True)
    end_date = serializers.DateField(required=False, allow_null=True)
    product_id = serializers.IntegerField(required=False, allow_null=True)
    product = serializers.DictField(required=False, allow_null=True)
    commission_mode = serializers.CharField(required=False, allow_blank=True, allow_null=True)
    commission_tiers = serializers.JSONField(required=False, allow_null=True)
    koc_commission_rate = serializers.JSONField(required=False, allow_null=True)

    def validate(self, data):
        start_date, end_date = data.get("start_date"), data.get("end_date")
        if start_date and end_date and end_date < start_date:
            raise serializers.ValidationError({"end_date": "申請截止日期不能早於任務開始日期"})
        if data.get("discount_type") == "percentage" and (data.get("discount_value") or 0) > 100:
            raise serializers.ValidationError({"discount_value": "百分比折扣不能超過 100%"})
        return data


VARIED_PRICE_FIXED_DISCOUNT_ERROR = "此商品的選項售價不同，活動折扣只能用百分比"


def _draft_new_product(product_data):
    """新商品資料要「名稱、售價、庫存」都有填才建立，否則回傳 None（草稿先不綁商品）。"""
    if not product_data:
        return None

    name = str(product_data.get("product_name") or "").strip()
    try:
        price = int(product_data.get("price"))
        stock = int(product_data.get("stock"))
    except (TypeError, ValueError):
        return None

    if not name or price < 0 or stock < 0:
        return None

    discounted_price = product_data.get("discounted_price")
    try:
        discounted_price = int(discounted_price) if discounted_price not in (None, "") else None
    except (TypeError, ValueError):
        discounted_price = None

    return {
        "product_name": name,
        "description": product_data.get("description") or "",
        "price": price,
        "discounted_price": discounted_price,
        "stock": stock,
        "category": product_data.get("category") or "",
        "image_url": product_data.get("image_url") or "",
    }


def _is_valid_uuid(value):
    try:
        uuid.UUID(str(value))
        return True
    except (TypeError, ValueError):
        return False


def _keep_discount_payload(request_data, campaign_product=None):
    """
    優惠碼折扣由平台出，只有平台能設定（平台端的 admin_campaign_create / update 帶 platform=True）。
    廠商的請求一律不吃折扣欄位，換成活動目前的折扣；新活動先存 0，等平台設定。
    """
    payload = request_data.copy()
    payload["discount_type"] = campaign_product.discount_type if campaign_product else "percentage"
    payload["discount_value"] = campaign_product.discount_value if campaign_product else 0
    return payload


def _save_campaign_draft(request, campaign=None, platform=False):
    serializer = VendorCampaignDraftSerializer(data=request.data)

    if not serializer.is_valid():
        return Response({
            "success": False,
            "err": serializer_error_message(serializer.errors)
        }, status=status.HTTP_400_BAD_REQUEST)

    data = serializer.validated_data
    vendor_id = data["vendor_id"]

    vendor = Vendor.objects.filter(vendor_id=vendor_id).first()
    if not vendor:
        return Response({
            "success": False,
            "err": "Vendor not found"
        }, status=status.HTTP_404_NOT_FOUND)

    # KOC 分潤：照表單選的（照平台預設／自行設定）；沒選時沿用草稿原本的設定，新草稿用平台預設。
    # 草稿不會有 KOC 接案，不用檢查鎖定。
    commission_choice, err = _commission_choice_from_request(request)
    if err:
        return err
    if commission_choice is not None:
        commission_mode, commission_tiers = commission_choice
    elif campaign is not None and campaign.commission_tiers:
        commission_mode, commission_tiers = campaign.commission_mode, campaign.commission_tiers
    else:
        commission_mode, commission_tiers = platform_commission_setting()

    start_date = data.get("start_date") or timezone.localdate()
    end_date = data.get("end_date") or start_date
    start_datetime = timezone.make_aware(datetime.combine(start_date, time.min))
    end_datetime = timezone.make_aware(datetime.combine(end_date, time.max))

    existing_product = None
    new_product_data = None
    product_id = data.get("product_id")

    if product_id:
        existing_product = Product.objects.filter(product_id=product_id, vendor_id=vendor_id).first()
        if existing_product is None:
            return Response({
                "success": False,
                "err": "找不到這個商品，請重新選擇"
            }, status=status.HTTP_404_NOT_FOUND)
    else:
        new_product_data = _draft_new_product(data.get("product"))

    # 有送商品資料，但沒填完整，所以這次沒綁商品；前端據此提示廠商
    product_skipped = bool(data.get("product")) and new_product_data is None and existing_product is None

    discount_type = data.get("discount_type") or "percentage"
    discount_value = data.get("discount_value") or Decimal("0")

    if not platform:
        kept = CampaignProduct.objects.filter(campaign=campaign).first() if campaign else None
        discount_type = kept.discount_type if kept else "percentage"
        discount_value = kept.discount_value if kept else Decimal("0")

    try:
        with transaction.atomic():
            if existing_product is not None:
                product = existing_product
                _apply_product_description(product, data)
            elif new_product_data is not None:
                product = Product.objects.create(
                    vendor_id=vendor.vendor_id,
                    **{**new_product_data, **new_product_pricing(new_product_data, platform)}
                )
                _apply_product_description(product, data)
            else:
                product = None

            if campaign is None:
                campaign = Campaigns(vendor=vendor)

            campaign.name = data["name"].strip()
            campaign.description = data.get("description") or ""
            campaign.promo_copy = (data.get("promo_copy") or "").strip()
            campaign.promo_copy_from_description = bool(data.get("promo_copy_from_description"))
            if data.get("promo_copy_files") is not None:
                campaign.promo_copy_files = data["promo_copy_files"]
            campaign.reward_type = data.get("reward_type") or "commission"
            campaign.promo_days = data.get("promo_days") or 7
            campaign.code_prefix = data.get("code_prefix") or ""
            campaign.start_date = start_datetime
            campaign.end_date = end_datetime
            campaign.status = "draft"
            campaign.commission_mode = commission_mode
            campaign.commission_tiers = commission_tiers
            campaign.save()

            campaign_product = CampaignProduct.objects.filter(campaign=campaign).first()

            if product is None:
                # 表單上目前沒有（完整的）商品，草稿跟著解除綁定
                CampaignProduct.objects.filter(campaign=campaign).delete()
            elif campaign_product:
                campaign_product.product = product
                campaign_product.discount_type = discount_type
                campaign_product.discount_value = discount_value
                campaign_product.koc_commission_rate = _commission_base_rate(commission_tiers)
                campaign_product.save(update_fields=[
                    "product", "discount_type", "discount_value", "koc_commission_rate",
                ])
            else:
                CampaignProduct.objects.create(
                    campaign=campaign,
                    product=product,
                    discount_type=discount_type,
                    discount_value=discount_value,
                    koc_commission_rate=_commission_base_rate(commission_tiers),
                )

    except Exception:
        return Response({
            "success": False,
            "err": internal_error_message("草稿儲存失敗")
        }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    return Response({
        "success": True,
        "err": "",
        "campaign_id": str(campaign.campaign_id),
        "product_id": product.product_id if product else None,
        "product_created": new_product_data is not None,
        "product_skipped": product_skipped,
        "status": campaign.status,
    }, status=status.HTTP_200_OK)


def _vendor_campaign_create_impl(request, platform=False):
    """
    建立任務。

    商品來源二選一：
    1. 傳 product_id：綁定廠商既有商品
    2. 傳 product：建立新商品並綁定

    status=draft 走 _save_campaign_draft（欄位可以先空著）。
    """
    if request.data.get("status") == "draft":
        return _save_campaign_draft(request, platform=platform)

    serializer = VendorCampaignCreateSerializer(
        data=request.data if platform else _keep_discount_payload(request.data)
    )

    if not serializer.is_valid():
        return Response({
            "success": False,
            "err": serializer_error_message(serializer.errors)
        }, status=status.HTTP_400_BAD_REQUEST)

    data = serializer.validated_data

    # 廠商送出後要等平台設定折扣才上線
    if not platform and data["status"] == "active":
        data["status"] = CAMPAIGN_PENDING_DISCOUNT

    vendor_id = data["vendor_id"]
    product_id = data.get("product_id")
    product_data = data.get("product")

    try:
        vendor = Vendor.objects.get(
            vendor_id=vendor_id
        )
    except Vendor.DoesNotExist:
        return Response({
            "success": False,
            "err": "Vendor not found"
        }, status=status.HTTP_404_NOT_FOUND)

    # KOC 分潤：照表單選的（照平台預設／自行設定）；沒選（舊前端）就用平台預設
    commission_choice, err = _commission_choice_from_request(request)
    if err:
        return err
    commission_mode, commission_tiers = commission_choice or platform_commission_setting()

    start_datetime = timezone.make_aware(
        datetime.combine(
            data["start_date"],
            time.min
        )
    )

    end_datetime = timezone.make_aware(
        datetime.combine(
            data["end_date"],
            time.max
        )
    )

    # 先準備商品價格，還不寫入資料庫
    existing_product = None

    if product_id is not None:
        try:
            existing_product = Product.objects.get(
                product_id=product_id,
                vendor_id=vendor_id
            )
        except Product.DoesNotExist:
            return Response({
                "success": False,
                "err": "Product not found or does not belong to this vendor"
            }, status=status.HTTP_404_NOT_FOUND)

        product_price = existing_product.price

    else:
        if not product_data:
            return Response({
                "success": False,
                "err": "請選擇既有商品或提供新商品資料"
            }, status=status.HTTP_400_BAD_REQUEST)

        # 新商品還沒建立，可以直接從 request 資料取得價格
        product_price = product_data["price"]


    # 所有折扣驗證都在寫入資料庫前完成
    if platform and data["discount_value"] <= 0:
        return Response({
            "success": False,
            "err": {
                "discount_value": "折扣數必須大於 0"
            }
        }, status=status.HTTP_400_BAD_REQUEST)

    if (
        platform
        and data["discount_type"] == "fixed"
        and data["discount_value"] > product_price
    ):
        return Response({
            "success": False,
            "err": {
                "discount_value": "直接折價金額不能高於商品原價"
            }
        }, status=status.HTTP_400_BAD_REQUEST)

    if (
        platform
        and data["discount_type"] == "fixed"
        and existing_product is not None
        and has_varied_option_prices(existing_product)
    ):
        return Response({
            "success": False,
            "err": VARIED_PRICE_FIXED_DISCOUNT_ERROR
        }, status=status.HTTP_400_BAD_REQUEST)

    try:
        with transaction.atomic():

            # 既有商品：鎖住商品列再檢查，避免兩個請求同時把同一商品綁進不同活動
            if existing_product is not None:
                product = Product.objects.select_for_update().get(
                    product_id=existing_product.product_id
                )

                conflict = find_product_campaign_conflict(
                    product_id=product.product_id,
                    start_datetime=start_datetime,
                    end_datetime=end_datetime,
                )

                if conflict is not None:
                    return Response({
                        "success": False,
                        "err": product_campaign_conflict_message(conflict)
                    }, status=status.HTTP_400_BAD_REQUEST)

                if data["status"] == "active" and product.status == PENDING_PRICE:
                    return Response({
                        "success": False,
                        "err": f"商品「{product.product_name}」還沒定價，請先在商品管理定價，活動才能上線"
                    }, status=status.HTTP_400_BAD_REQUEST)

                _apply_product_description(product, data)
                _activate_product_if_needed(product)

            # 新商品現在才寫入資料庫
            else:
                product = Product.objects.create(
                    vendor_id=vendor.vendor_id,
                    product_name=product_data["product_name"],
                    description=product_data.get(
                        "description",
                        ""
                    ),
                    stock=product_data["stock"],
                    category=product_data.get(
                        "category",
                        ""
                    ),
                    image_url=product_data.get(
                        "image_url",
                        ""
                    ),
                    **new_product_pricing(product_data, platform)
                )
                _apply_product_description(product, data)

            campaign = Campaigns.objects.create(
                vendor=vendor,
                commission_mode=commission_mode,
                commission_tiers=commission_tiers,
                name=data["name"],
                description=data.get("description", ""),
                promo_copy=(data.get("promo_copy") or "").strip(),
                promo_copy_from_description=bool(data.get("promo_copy_from_description")),
                promo_copy_files=data.get("promo_copy_files") or [],
                reward_type=data.get(
                    "reward_type",
                    "commission"
                ),
                promo_days=data["promo_days"],
                code_prefix=data.get("code_prefix") or "",
                start_date=start_datetime,
                end_date=end_datetime,
                status=data["status"],
                recruit_limit=data.get("recruit_limit")
            )

            CampaignProduct.objects.create(
                campaign=campaign,
                product=product,
                discount_type=data["discount_type"],
                discount_value=data["discount_value"],
                # 分潤方式存在 Campaigns；這裡存第一層的分潤率給舊畫面顯示用
                koc_commission_rate=_commission_base_rate(commission_tiers)
            )

    except Exception:
        return Response({
            "success": False,
            "err": internal_error_message("任務建立失敗")
        }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    return Response({
        "success": True,
        "err": "",
        "campaign_id": str(campaign.campaign_id),
        "product_id": product.product_id,
        "product_created": product_id is None,
        "status": campaign.status
    }, status=status.HTTP_201_CREATED)


@api_view(["POST"])
@permission_classes([AllowAny])
@hide_platform_finance
def vendor_campaign_create(request):
    return _with_vendor_campaign_terms(request, _vendor_campaign_create_impl)


def _with_vendor_campaign_terms(request, impl):
    """
    廠商送出活動（不是存草稿）時，必須同意目前版本的《活動合作條款》，並記錄同意的版本與時間。
    已經同意過目前版本的活動，之後編輯不用再同意一次；條款上線前就已經上線的活動，編輯時也不擋
    （只有新送出、草稿或待平台設定折扣的活動送出時才要同意）。
    """
    from api.views.constants import VENDOR_CAMPAIGN_TERMS_VERSION

    campaign_id = request.data.get("campaign_id")
    existing = (
        Campaigns.objects.filter(campaign_id=campaign_id).only("status", "vendor_terms_version").first()
        if campaign_id and _is_valid_uuid(campaign_id) else None
    )
    submitting = request.data.get("status") != "draft" and (
        existing is None or existing.status in ("draft", CAMPAIGN_PENDING_DISCOUNT)
    )
    already_agreed = bool(existing) and existing.vendor_terms_version == VENDOR_CAMPAIGN_TERMS_VERSION
    if submitting and not already_agreed and request.data.get("campaign_terms_version") != VENDOR_CAMPAIGN_TERMS_VERSION:
        return Response({
            "success": False,
            "err": "請先閱讀並同意最新版的活動合作條款",
            "need_campaign_terms": True,
            "campaign_terms_version": VENDOR_CAMPAIGN_TERMS_VERSION,
        }, status=status.HTTP_409_CONFLICT)

    response = impl(request)
    if submitting and not already_agreed and response.status_code < 300 and response.data.get("campaign_id"):
        Campaigns.objects.filter(campaign_id=response.data["campaign_id"]).update(
            vendor_terms_version=VENDOR_CAMPAIGN_TERMS_VERSION, vendor_terms_agreed_at=timezone.now(),
        )
    return response


def _vendor_campaign_update_impl(request, platform=False):
    """
    修改任務。

    商品來源二選一：
    1. product_id：綁定既有商品
    2. product：建立新商品並重新綁定

    status=draft 走 _save_campaign_draft（欄位可以先空著）；已發佈的活動不能改回草稿。
    """
    if request.data.get("status") == "draft":
        draft = Campaigns.objects.filter(
            campaign_id=request.data.get("campaign_id"),
            vendor_id=request.data.get("vendor_id"),
        ).first() if _is_valid_uuid(request.data.get("campaign_id")) else None

        if draft is None:
            return Response({
                "success": False,
                "err": "Campaign not found"
            }, status=status.HTTP_404_NOT_FOUND)

        if draft.status != "draft":
            return Response({
                "success": False,
                "err": "已發佈的活動不能改回草稿"
            }, status=status.HTTP_400_BAD_REQUEST)

        return _save_campaign_draft(request, campaign=draft, platform=platform)

    payload = request.data
    if not platform:
        kept_campaign = Campaigns.objects.filter(
            campaign_id=request.data.get("campaign_id"),
            vendor_id=request.data.get("vendor_id"),
        ).first() if _is_valid_uuid(request.data.get("campaign_id")) else None
        payload = _keep_discount_payload(
            request.data,
            CampaignProduct.objects.filter(campaign=kept_campaign).first() if kept_campaign else None,
        )
    # 編輯待設定折扣的活動時表單會帶目前的狀態；平台存檔就是上線，廠商存檔下面會維持待設定
    if payload.get("status") == CAMPAIGN_PENDING_DISCOUNT:
        payload = payload.copy()
        payload["status"] = "active"

    serializer = VendorCampaignUpdateSerializer(
        data=payload
    )

    if not serializer.is_valid():
        return Response({
            "success": False,
            "err": serializer_error_message(serializer.errors)
        }, status=status.HTTP_400_BAD_REQUEST)

    data = serializer.validated_data

    campaign_id = data["campaign_id"]
    vendor_id = data["vendor_id"]

    product_id = data.get("product_id")
    product_data = data.get("product")

    try:
        campaign = Campaigns.objects.get(
            campaign_id=campaign_id,
            vendor_id=vendor_id
        )
    except Campaigns.DoesNotExist:
        return Response({
            "success": False,
            "err": "Campaign not found"
        }, status=status.HTTP_404_NOT_FOUND)

    campaign_product = CampaignProduct.objects.filter(
        campaign=campaign
    ).first()

    # 該活動只要有任何優惠碼已被使用過，折扣與綁定商品就鎖定；
    # 避免事後更動讓已發生的訂單/分潤跟畫面顯示對不起來。
    coupon_used = CouponNew.objects.filter(
        kocmission__application__campaign=campaign,
        usage_count__gt=0
    ).exists()

    if not platform:
        if campaign.status in ("draft", CAMPAIGN_PENDING_DISCOUNT):
            data["status"] = CAMPAIGN_PENDING_DISCOUNT
        elif product_data or (
            campaign_product
            and product_id is not None
            and str(campaign_product.product_id) != str(product_id)
        ):
            # 折扣是平台依這個商品設定的，上線後由廠商換商品會讓折扣對不上
            return Response({
                "success": False,
                "err": "活動已上線，如需更換商品請聯繫平台"
            }, status=status.HTTP_400_BAD_REQUEST)

    # KOC 分潤：有帶新的選擇而且跟原本不同才改；已有 KOC 接案的活動鎖定不能改。
    # 沒帶（舊前端）或選的跟原本一樣就維持原設定（照平台預設的舊活動不會被換成現在的級距）。
    commission_choice, err = _commission_choice_from_request(request)
    if err:
        return err
    if commission_choice is not None and same_commission_choice(campaign, *commission_choice):
        commission_choice = None
    if commission_choice is not None and _campaign_has_koc(campaign):
        return Response({
            "success": False,
            "err": COMMISSION_LOCKED_ERROR
        }, status=status.HTTP_400_BAD_REQUEST)

    if coupon_used and campaign_product:
        locked_field_changed = (
            str(campaign_product.discount_type) != str(data["discount_type"])
            or Decimal(str(campaign_product.discount_value)) != Decimal(str(data["discount_value"]))
            or (
                product_id is not None
                and str(campaign_product.product_id) != str(product_id)
            )
        )

        if locked_field_changed:
            return Response({
                "success": False,
                "err": "此活動已有優惠碼被使用，折扣與綁定商品無法再修改"
            }, status=status.HTTP_400_BAD_REQUEST)

    start_datetime = timezone.make_aware(
        datetime.combine(
            data["start_date"],
            time.min
        )
    )

    end_datetime = timezone.make_aware(
        datetime.combine(
            data["end_date"],
            time.max
        )
    )

    existing_product = None

    if product_id is not None:
        try:
            existing_product = Product.objects.get(
                product_id=product_id,
                vendor_id=vendor_id
            )
        except Product.DoesNotExist:
            return Response({
                "success": False,
                "err": "Product not found or does not belong to this vendor"
            }, status=status.HTTP_404_NOT_FOUND)

        product_price = existing_product.price

    else:
        if not product_data:
            return Response({
                "success": False,
                "err": "New product data is required"
            }, status=status.HTTP_400_BAD_REQUEST)

        product_price = product_data["price"]


    if platform and data["discount_value"] <= 0:
        return Response({
            "success": False,
            "err": {
                "discount_value": "折扣數必須大於 0"
            }
        }, status=status.HTTP_400_BAD_REQUEST)

    if (
        platform
        and data["discount_type"] == "fixed"
        and data["discount_value"] > product_price
    ):
        return Response({
            "success": False,
            "err": {
                "discount_value": "直接折價金額不能高於商品原價"
            }
        }, status=status.HTTP_400_BAD_REQUEST)

    # 已發佈的舊活動折扣沒動就放行（單純改名稱、預算不該被擋），草稿發佈時一定要檢查
    keeps_published_fixed_discount = (
        campaign.status == "active"
        and campaign_product is not None
        and existing_product is not None
        and campaign_product.product_id == existing_product.product_id
        and campaign_product.discount_type == "fixed"
        and Decimal(str(campaign_product.discount_value)) == Decimal(str(data["discount_value"]))
    )

    if (
        platform
        and data["discount_type"] == "fixed"
        and existing_product is not None
        and not keeps_published_fixed_discount
        and has_varied_option_prices(existing_product)
    ):
        return Response({
            "success": False,
            "err": VARIED_PRICE_FIXED_DISCOUNT_ERROR
        }, status=status.HTTP_400_BAD_REQUEST)

    try:
        with transaction.atomic():

            if existing_product is not None:
                product = Product.objects.select_for_update().get(
                    product_id=existing_product.product_id
                )

                # 只有「換商品 / 草稿→發佈 / 改日期」才需要重新檢查，
                # 單純改名稱、預算之類不檢查，避免舊資料裡已重疊的活動連改名都改不了。
                product_changed = (
                    campaign_product is None
                    or campaign_product.product_id != product.product_id
                )
                publishing = (
                    campaign.status in CAMPAIGN_NON_OCCUPYING_STATUSES
                    and data["status"] not in CAMPAIGN_NON_OCCUPYING_STATUSES
                )
                period_changed = (
                    campaign.start_date != start_datetime
                    or campaign.end_date != end_datetime
                )

                if product_changed or publishing or period_changed:
                    conflict = find_product_campaign_conflict(
                        product_id=product.product_id,
                        start_datetime=start_datetime,
                        end_datetime=end_datetime,
                        exclude_campaign_id=campaign.campaign_id,
                    )

                    if conflict is not None:
                        return Response({
                            "success": False,
                            "err": product_campaign_conflict_message(conflict)
                        }, status=status.HTTP_400_BAD_REQUEST)

                if data["status"] == "active" and product.status == PENDING_PRICE:
                    return Response({
                        "success": False,
                        "err": f"商品「{product.product_name}」還沒定價，請先在商品管理定價，活動才能上線"
                    }, status=status.HTTP_400_BAD_REQUEST)

                _apply_product_description(product, data)
                _activate_product_if_needed(product)
            else:
                product = Product.objects.create(
                    vendor_id=vendor_id,
                    product_name=product_data["product_name"],
                    description=product_data.get(
                        "description",
                        ""
                    ),
                    stock=product_data["stock"],
                    category=product_data.get(
                        "category",
                        ""
                    ),
                    image_url=product_data.get(
                        "image_url",
                        ""
                    ),
                    **new_product_pricing(product_data, platform)
                )
                _apply_product_description(product, data)

            campaign.name = data["name"]
            campaign.description = data.get(
                "description",
                ""
            )
            campaign.promo_copy = (data.get("promo_copy") or "").strip()
            campaign.promo_copy_from_description = bool(data.get("promo_copy_from_description"))
            if data.get("promo_copy_files") is not None:
                campaign.promo_copy_files = data["promo_copy_files"]
            campaign.reward_type = data.get(
                "reward_type",
                "commission"
            )
            campaign.promo_days = data["promo_days"]
            # 舊前端沒帶這欄時保留原值；已發出去的優惠碼不受影響，只影響之後核准的 KOC
            if "code_prefix" in data:
                campaign.code_prefix = data["code_prefix"] or ""
            campaign.start_date = start_datetime
            campaign.end_date = end_datetime
            campaign.status = data["status"]
            if commission_choice is not None:
                campaign.commission_mode, campaign.commission_tiers = commission_choice
            campaign.save()

            # 第一層的分潤率（舊活動沿用平台級距的基本分潤率），給舊畫面顯示用
            base_commission_rate = Decimal(
                campaign_commission_summary(campaign)["base_rate"]
            )

            campaign_product = CampaignProduct.objects.filter(
                campaign=campaign
            ).first()

            if campaign_product:
                campaign_product.product = product
                campaign_product.discount_type = data[
                    "discount_type"
                ]
                campaign_product.discount_value = data[
                    "discount_value"
                ]
                campaign_product.koc_commission_rate = base_commission_rate

                campaign_product.save(
                    update_fields=[
                        "product",
                        "discount_type",
                        "discount_value",
                        "koc_commission_rate",
                    ]
                )
            else:
                CampaignProduct.objects.create(
                    campaign=campaign,
                    product=product,
                    discount_type=data["discount_type"],
                    discount_value=data["discount_value"],
                    koc_commission_rate=base_commission_rate
                )

    except Exception:
        return Response({
            "success": False,
            "err": internal_error_message("任務更新失敗")
        }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    return Response({
        "success": True,
        "err": "",
        "campaign_id": str(campaign.campaign_id),
        "product_id": product.product_id,
        "product_created": product_id is None,
        "status": campaign.status
    }, status=status.HTTP_200_OK)


@api_view(["POST"])
@permission_classes([AllowAny])
@hide_platform_finance
def vendor_campaign_update(request):
    return _with_vendor_campaign_terms(request, _vendor_campaign_update_impl)


# ==============================================================================
# 活動下架／重新上架：廠商或平台都可以把一個活動暫時下架（商品不佔檔期、消費者看不到），
# 下架當下所有還沒結案的 KOC 任務（不論是上傳作品階段還是推廣中）直接一併移到「已結案」，
# 不算 KOC 違規——這是廠商/平台的決定，不是 KOC 沒做好。重新上架時，只要活動本身還沒
# 真的過期（含 promo_days 寬限期），就把這些任務復原回下架前的階段；真的過期的話就不
# 恢復，維持已結案，呼叫端要把這個狀況用 skipped_mission_count 告訴使用者。
#
# 'delisted' 是全新的狀態值，跟系統自動寫入的 'closed'（到期失效）是分開的語意。
# ==============================================================================

def _delist_campaign_missions(campaign):
    """把活動底下所有還沒結案的任務記下目前階段、改成已結案。冪等（沒有符合條件的任務就是 no-op）。"""
    missions = KOCMissionNew.objects.filter(
        application__campaign=campaign
    ).exclude(stage='completed')

    count = 0
    ended = []
    for mission in missions:
        mission.stage_before_delist = mission.stage
        mission.stage = 'completed'
        mission.end_reason = 'campaign_delisted'
        mission.save(update_fields=['stage_before_delist', 'stage', 'end_reason'])
        count += 1
        ended.append(mission)

    # 提前結束後優惠碼立刻失效；結束前下的訂單仍照常給分潤（見 calculate_order_commission）
    CouponNew.objects.filter(
        kocmission__application__campaign=campaign, status='active',
    ).update(status='inactive', deactivated_at=timezone.now())

    for mission in ended:
        if mission.koc and mission.koc.user:
            create_notification(
                user=mission.koc.user,
                category='koc',
                title='活動已提前結束',
                body=(
                    f'案件「{campaign.name}」已提前結束，優惠碼與推廣連結即日起失效；'
                    '結束前成立的訂單仍會照常計算分潤。這個任務已移到已結案，不會記錄違規。'
                ),
                reference_type='koc_home',
                reference_id=str(mission.kocmission_id),
            )

    return count


def _relist_campaign_missions(campaign):
    """
    把這個活動因為下架而結案的任務復原回原本階段。

    活動如果已經真的過期（超過 end_date + promo_days 寬限期），就不恢復，維持已結案；
    回傳 (restored_count, skipped_count)。
    """
    deadline = campaign.end_date + timedelta(days=campaign.promo_days or 0)
    if timezone.now() > deadline:
        skipped = KOCMissionNew.objects.filter(
            application__campaign=campaign,
            end_reason='campaign_delisted',
            stage_before_delist__isnull=False,
        ).count()
        return 0, skipped

    missions = KOCMissionNew.objects.filter(
        application__campaign=campaign,
        end_reason='campaign_delisted',
        stage_before_delist__isnull=False,
    )

    restored = 0
    promoting_ids = []
    for mission in missions:
        if mission.stage_before_delist == 'promoting':
            promoting_ids.append(mission.kocmission_id)
        mission.stage = mission.stage_before_delist
        mission.stage_before_delist = None
        mission.end_reason = None
        mission.save(update_fields=['stage', 'stage_before_delist', 'end_reason'])
        restored += 1

    # 下架前在推廣中的任務，優惠碼跟著恢復（其他階段本來就還沒啟用優惠碼）
    CouponNew.objects.filter(kocmission_id__in=promoting_ids, status='inactive').update(status='active')

    return restored, 0


def end_campaign_early(campaign):
    """
    提前結束（下架）活動：任務移到已結案、優惠碼停用、通知 KOC。回傳移到已結案的任務數。
    平台直接下架、核准廠商的提前結束申請都走這裡；呼叫端要在 transaction 裡呼叫。
    """
    campaign.status = "delisted"
    campaign.save(update_fields=["status"])
    return _delist_campaign_missions(campaign)


def _get_campaign_for_delist(request, platform):
    campaign_id = request.data.get("campaign_id")
    if not campaign_id:
        return None, Response({
            "success": False,
            "err": "campaign_id is required"
        }, status=status.HTTP_400_BAD_REQUEST)

    qs = Campaigns.objects.all()
    if not platform:
        vendor_id = request.data.get("vendor_id")
        if not vendor_id:
            return None, Response({
                "success": False,
                "err": "vendor_id is required"
            }, status=status.HTTP_400_BAD_REQUEST)
        qs = qs.filter(vendor_id=vendor_id)

    campaign = qs.filter(campaign_id=campaign_id).first()
    if not campaign:
        return None, Response({
            "success": False,
            "err": "找不到這個活動"
        }, status=status.HTTP_404_NOT_FOUND)

    return campaign, None


def _delist_campaign_impl(request, platform=False):
    campaign, err = _get_campaign_for_delist(request, platform)
    if err:
        return err

    if campaign.status not in ("active", CAMPAIGN_PENDING_DISCOUNT):
        return Response({
            "success": False,
            "err": f"活動目前狀態是「{campaign.status}」，不能下架"
        }, status=status.HTTP_400_BAD_REQUEST)

    with transaction.atomic():
        moved_count = end_campaign_early(campaign)

    return Response({
        "success": True,
        "err": "",
        "campaign_id": str(campaign.campaign_id),
        "status": campaign.status,
        "moved_mission_count": moved_count,
    }, status=status.HTTP_200_OK)


def _relist_campaign_impl(request, platform=False):
    campaign, err = _get_campaign_for_delist(request, platform)
    if err:
        return err

    if campaign.status != "delisted":
        return Response({
            "success": False,
            "err": f"活動目前狀態是「{campaign.status}」，不是下架狀態，無法重新上架"
        }, status=status.HTTP_400_BAD_REQUEST)

    with transaction.atomic():
        campaign.status = "active"
        campaign.save(update_fields=["status"])
        restored_count, skipped_count = _relist_campaign_missions(campaign)

    return Response({
        "success": True,
        "err": "",
        "campaign_id": str(campaign.campaign_id),
        "status": campaign.status,
        "restored_mission_count": restored_count,
        "skipped_mission_count": skipped_count,
    }, status=status.HTTP_200_OK)


@api_view(["POST"])
@permission_classes([AllowAny])
def vendor_campaign_delist(request):
    """廠商不能自己下架：要提前結束請走 vendor/campaign/endRequest 送平台審核"""
    return Response({
        "success": False,
        "err": "廠商不能直接下架活動，請填寫理由申請提前結束，由平台審核",
    }, status=status.HTTP_403_FORBIDDEN)


@api_view(["POST"])
@permission_classes([AllowAny])
def vendor_campaign_relist(request):
    """重新上架只能由平台操作：廠商不能自己結束活動，也不能自己恢復"""
    return Response({
        "success": False,
        "err": "活動重新上架要由平台處理，請聯絡客服",
    }, status=status.HTTP_403_FORBIDDEN)


def _vendor_campaign_delete_impl(request):
    """
    刪除任務草稿
    URL: /vendor/campaign/delete
    """
    campaign_id = request.data.get("campaign_id")
    vendor_id = request.data.get("vendor_id")

    if not campaign_id:
        return Response({
            "success": False,
            "err": "campaign_id is required"
        }, status=status.HTTP_400_BAD_REQUEST)

    if not vendor_id:
        return Response({
            "success": False,
            "err": "vendor_id is required"
        }, status=status.HTTP_400_BAD_REQUEST)

    try:
        campaign = Campaigns.objects.get(
            campaign_id=campaign_id,
            vendor_id=vendor_id
        )
    except Campaigns.DoesNotExist:
        return Response({
            "success": False,
            "err": "Campaign not found"
        }, status=status.HTTP_404_NOT_FOUND)

    if campaign.status not in ("draft", CAMPAIGN_PENDING_DISCOUNT):
        return Response({
            "success": False,
            "err": "Only draft campaigns can be deleted"
        }, status=status.HTTP_400_BAD_REQUEST)

    # 刪除 CampaignProduct 關聯，但不刪除原本商品庫中的商品
    CampaignProduct.objects.filter(
        campaign=campaign
    ).delete()

    campaign.delete()

    return Response({
        "success": True,
        "err": "",
        "campaign_id": str(campaign_id)
    }, status=status.HTTP_200_OK)


@api_view(["POST"])
@permission_classes([AllowAny])
def vendor_campaign_delete(request):
    return _vendor_campaign_delete_impl(request)

def _vendor_campaign_getlist_impl(request):
    # 讀取活動列表前先跑一次過期同步，不然 end_date 已過的活動會一直卡在
    # status='active'（後台卡片顯示「招募中」），因為全專案沒有排程會自動
    # 更新這個欄位，只能靠讀取的當下 lazy-write 補上。
    sync_expired_promoting_missions()

    vendor_id = request.GET.get("vendor_id")
    campaign_status = request.GET.get("status")

    if not vendor_id:
        return Response({
            "success": False,
            "err": "vendor_id is required"
        }, status=status.HTTP_400_BAD_REQUEST)

    campaigns = Campaigns.objects.filter(vendor_id=vendor_id)

    if campaign_status:
        campaigns = campaigns.filter(status=campaign_status)

    campaigns = list(campaigns)
    campaign_ids = [campaign.campaign_id for campaign in campaigns]
    end_requests = latest_end_requests(campaign_ids)

    # 下面三樣都一次撈出所有活動的份再分組，不要每個活動各查好幾次資料庫
    campaign_products_by_campaign = {}
    for campaign_product in (
        CampaignProduct.objects
        .filter(campaign_id__in=campaign_ids)
        .select_related("product")
        .order_by("pk")
    ):
        campaign_products_by_campaign.setdefault(
            campaign_product.campaign_id, []
        ).append(campaign_product)

    # 該活動只要有任何一張優惠碼被實際使用過（usage_count > 0），
    # 折扣與分潤條件就視為「鎖定」，避免事後更動讓已發生的訂單/分潤跟畫面對不起來。
    coupon_used_campaign_ids = set(
        CouponNew.objects
        .filter(
            kocmission__application__campaign_id__in=campaign_ids,
            usage_count__gt=0
        )
        .values_list("kocmission__application__campaign_id", flat=True)
    )

    # 已經有 KOC 接案的活動，分潤設定鎖定不能改
    commission_locked_campaign_ids = set(
        KOCMissionNew.objects
        .filter(application__campaign_id__in=campaign_ids)
        .values_list("application__campaign_id", flat=True)
    )

    approved_count_by_campaign = {
        row["campaign_id"]: row["total"]
        for row in (
            Application.objects
            .filter(campaign_id__in=campaign_ids, status="approved")
            .values("campaign_id")
            .annotate(total=Count("pk"))
        )
    }

    campaign_list = []

    for campaign in campaigns:
        campaign_products = campaign_products_by_campaign.get(
            campaign.campaign_id, []
        )
        coupon_used = campaign.campaign_id in coupon_used_campaign_ids
        commission = campaign_commission_summary(campaign)

        products = []

        for campaign_product in campaign_products:
            product = campaign_product.product
            products.append({
                "product_id": product.product_id,
                "product_name": product.product_name,
                "description": product.description,
                "description_files": product.description_files or [],
                "price": product.price,
                "discounted_price": product.discounted_price,
                "stock": product.stock,
                "category": product.category,
                "image_url": product.image_url,
                "status": product.status,
                "is_bundle": product.is_bundle,

                "discount_type": campaign_product.discount_type,
                "discount_value": str(
                    campaign_product.discount_value
                ),
                "koc_commission_rate": commission["base_rate"],
            })

        campaign_list.append({
            "campaign_id": str(campaign.campaign_id),
            "vendor_id": campaign.vendor_id,
            "name": campaign.name,
            "description": campaign.description,
            "promo_copy": campaign.promo_copy,
            "promo_copy_from_description": campaign.promo_copy_from_description,
            "promo_copy_files": campaign.promo_copy_files or [],
            "reward_type": campaign.reward_type,
            "promo_days": campaign.promo_days,
            "code_prefix": campaign.code_prefix,
            "start_date": (
                campaign.start_date.date().isoformat()
                if campaign.start_date
                else None
            ),
            "end_date": (
                campaign.end_date.date().isoformat()
                if campaign.end_date
                else None
            ),
            "status": campaign.status,
            "coupon_used": coupon_used,
            # 分潤方式：mode（platform_tier 舊活動／fixed 固定／progressive 階層式累進）、
            # label（一句話說明）、tiers（各層件數與分潤率）
            "commission": commission,
            "commission_locked": campaign.campaign_id in commission_locked_campaign_ids,
            # 建立活動表單帶回分潤選擇用（廠商端也看得到：只是廠商自己填的選擇，
            # 不含平台預設級距的數字，所以不在 hide_platform_finance 的隱藏欄位裡）
            "commission_setting": commission["setting"],
            "custom_commission_rate": commission["custom_rate"],
            "commission_setting_locked": campaign.campaign_id in commission_locked_campaign_ids,
            "products": products,
            "recruit_limit": campaign.recruit_limit,
            "review_mode": campaign.review_mode,
            "end_request": serialize_end_request(end_requests.get(campaign.campaign_id)),
            "approved_count": approved_count_by_campaign.get(
                campaign.campaign_id, 0
            ),
        })

    return Response({
        "success": True,
        "err": "",
        "campaigns": campaign_list,
        # 平台預設的 KOC 分潤規則（平台端建立活動表單顯示用；廠商端出口會拿掉）
        "platform_commission": platform_commission_summary(),
        # 「自行設定分潤」可以填的範圍（%）；廠商端表單也要用，所以另外放、不會被拿掉
        "custom_commission_range": _custom_commission_range(),
    }, status=status.HTTP_200_OK)


@api_view(["GET"])
@permission_classes([AllowAny])
@hide_platform_finance
def vendor_campaign_getlist(request):
    return _vendor_campaign_getlist_impl(request)


# 活動縮寫推薦：廠商輸入活動/商品名稱後給 3 個建議（不用 AI，見 promo_codes.suggest_prefixes），
# 廠商之前用過的縮寫也會列進來
@api_view(["GET"])
@permission_classes([AllowAny])
def vendor_campaign_code_prefix_suggest(request):
    vendor_id = request.GET.get("vendor_id")
    name = (request.GET.get("name") or "").strip()[:255]
    previous = (
        Campaigns.objects
        .filter(vendor_id=vendor_id)
        .exclude(code_prefix="")
        .order_by("-start_date")
        .values_list("code_prefix", flat=True)[:5]
    )
    return Response({
        "success": True,
        "suggestions": suggest_prefixes(name, previous=list(previous)),
    })