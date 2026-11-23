import re
from rest_framework import serializers

from api.bank_accounts import validate_bank_account_input, validate_bank_code_input
from api.product_description_files import DescriptionFilesField
from api.promo_codes import clean_prefix
from .models import Vendor, Product, Campaigns, CampaignProduct, Application, KOCMissionNew, Submissions
from .views.constants import PRODUCT_CATEGORY_CODES


class CodePrefixField(serializers.CharField):
    """活動縮寫（組進 KOC 優惠碼），選填；驗證規則見 promo_codes.clean_prefix，存大寫。"""

    def __init__(self, **kwargs):
        kwargs.setdefault('required', False)
        kwargs.setdefault('allow_blank', True)
        kwargs.setdefault('allow_null', True)
        kwargs.setdefault('max_length', 20)
        super().__init__(**kwargs)

    def to_internal_value(self, data):
        prefix, error = clean_prefix(super().to_internal_value(data))
        if error:
            raise serializers.ValidationError(error)
        return prefix


class VendorRegisterSerializer(serializers.ModelSerializer):
    class Meta:
        model = Vendor
        fields = [
            "vendor_id",
            "company_name",
            "contact_name",
            "email",
            "password",
            "tax_id",
        ]
        read_only_fields = ["vendor_id"]
        extra_kwargs = {
            "password": {"write_only": True}
        }


class VendorLoginSerializer(serializers.Serializer):
    # 登入改用 Email。vendor_id 保留給還沒改的舊呼叫端（兩者擇一即可）
    email = serializers.CharField(required=False, allow_blank=True)
    vendor_id = serializers.CharField(required=False, allow_blank=True)
    password = serializers.CharField()

    def validate(self, attrs):
        attrs["email"] = (attrs.get("email") or "").strip()
        attrs["vendor_id"] = (attrs.get("vendor_id") or "").strip()
        if not attrs["email"] and not attrs["vendor_id"]:
            raise serializers.ValidationError({"email": "請輸入 Email"})
        return attrs


class VendorProfileUpdateSerializer(serializers.ModelSerializer):
    vendor_id = serializers.CharField()

    class Meta:
        model = Vendor
        fields = [
            "vendor_id",
            "company_name",
            "contact_name",
            "email",
            "tax_id",

            "sender_name",
            "sender_phone",
            "sender_postal_code",
            "sender_city",
            "sender_district",
            "sender_address",

            # 7-ELEVEN 退貨收件門市與取件人
            "return_store_id",
            "return_store_name",
            "return_store_address",
            "return_receiver_name",
            "return_receiver_phone",

            "bank_code",
            "bank_account",
            "bank_account_name",

            # 出貨運費由誰付（consumer／vendor），見 api/shipping_fee.py
            "shipping_fee_payer",
        ]

    def validate_bank_code(self, value):
        return validate_bank_code_input(value)

    def validate_bank_account(self, value):
        return validate_bank_account_input(value)

    def validate_return_receiver_name(self, value):
        from .views.shipping import is_valid_ecpay_cvs_receiver_name
        value = (value or "").strip()
        if value and not is_valid_ecpay_cvs_receiver_name(value):
            raise serializers.ValidationError("退貨取件人姓名：中文需 2～5 個字，英文需 4～10 個半形英文字母")
        return value

    def validate_return_receiver_phone(self, value):
        value = (value or "").strip()
        if value and not (len(value) == 10 and value.startswith("09") and value.isdigit()):
            raise serializers.ValidationError("退貨取件人手機必須為 09 開頭的 10 碼手機號碼")
        return value

    def update(self, instance, validated_data):
        validated_data.pop("vendor_id", None)

        for field, value in validated_data.items():
            setattr(instance, field, value)

        instance.save()
        return instance
    



# 綠界物流 GoodsName 不允許的特殊符號
ECPAY_GOODS_NAME_FORBIDDEN_PATTERN = re.compile(
    r"""[\^'`!@#%&*+\\\"<>|_\[\]]"""
)


def validate_ecpay_goods_name(value):
    value = (value or "").strip()

    if not value:
        raise serializers.ValidationError(
            "商品名稱不能為空"
        )

    if ECPAY_GOODS_NAME_FORBIDDEN_PATTERN.search(value):
        raise serializers.ValidationError(
            '商品名稱不可包含 ^ \' ` ! @ # % & * + \\\\ " < > | _ [ ] 等特殊符號'
        )

    return value


# ──────────────────────────────────────────────
# Vendor 商品管理
# ──────────────────────────────────────────────

class VendorProductCreateSerializer(serializers.ModelSerializer):
    def validate_product_name(self, value):
        return validate_ecpay_goods_name(value)

    def validate_vendor_sku(self, value):
        return (value or "").strip() or None

    def validate_category(self, value):
        if value and value not in PRODUCT_CATEGORY_CODES:
            raise serializers.ValidationError("不是有效的商品分類")
        return value

    def validate(self, data):
        # 選「不可退」時，依消保法規定必須指定屬於法定例外情況的哪一種原因；
        # 選「可退」時則不需要（也不該）帶原因，避免資料不一致。
        is_returnable = data.get("is_returnable", True)
        if not is_returnable and not data.get("non_returnable_reason"):
            raise serializers.ValidationError(
                {"non_returnable_reason": "選擇不適用七天鑑賞期退貨時，必須指定法定例外原因"}
            )
        if is_returnable:
            data["non_returnable_reason"] = None
        return data

    class Meta:
        model = Product
        fields = [
            "product_id",
            "vendor_id",
            "product_name",
            "description",
            "price",
            "discounted_price",
            "stock",
            "category",
            "ad_category",
            "image_url",
            "status",
            "is_returnable",
            "non_returnable_reason",
            "vendor_sku",
            "min_order_quantity",
        ]
        read_only_fields = ["product_id"]


class VendorProductUpdateSerializer(serializers.ModelSerializer):
    def validate_product_name(self, value):
        return validate_ecpay_goods_name(value)

    def validate_vendor_sku(self, value):
        return (value or "").strip() or None

    def validate_category(self, value):
        if value and value not in PRODUCT_CATEGORY_CODES:
            raise serializers.ValidationError("不是有效的商品分類")
        return value

    def validate(self, data):
        is_returnable = data.get("is_returnable", getattr(self.instance, "is_returnable", True))
        if not is_returnable and not data.get(
            "non_returnable_reason", getattr(self.instance, "non_returnable_reason", None)
        ):
            raise serializers.ValidationError(
                {"non_returnable_reason": "選擇不適用七天鑑賞期退貨時，必須指定法定例外原因"}
            )
        if is_returnable:
            data["non_returnable_reason"] = None
        return data

    class Meta:
        model = Product
        fields = [
            "product_id",
            "vendor_id",
            "product_name",
            "description",
            "price",
            "discounted_price",
            "stock",
            "category",
            "ad_category",
            "image_url",
            "status",
            "is_returnable",
            "non_returnable_reason",
            "vendor_sku",
            "min_order_quantity",
        ]
        read_only_fields = ["product_id", "vendor_id"]


class VendorProductStatusSerializer(serializers.Serializer):
    vendor_id = serializers.CharField()
    product_id = serializers.IntegerField()
    status = serializers.CharField()


# ──────────────────────────────────────────────
# Vendor 組合商品
# ──────────────────────────────────────────────

class VendorBundleItemSerializer(serializers.Serializer):
    product_id = serializers.IntegerField()
    quantity = serializers.IntegerField(min_value=1, max_value=99)


class VendorBundleSaveSerializer(serializers.Serializer):
    """建立 / 修改組合共用；修改時多帶 bundle_id"""

    vendor_id = serializers.CharField()
    bundle_id = serializers.IntegerField(required=False)
    product_name = serializers.CharField(max_length=200)
    description = serializers.CharField(required=False, allow_blank=True, allow_null=True)
    price = serializers.IntegerField(min_value=1)
    category = serializers.CharField(required=False, allow_blank=True, allow_null=True)
    image_url = serializers.CharField(required=False, allow_blank=True, allow_null=True, max_length=500)
    items = VendorBundleItemSerializer(many=True)

    def validate_product_name(self, value):
        return validate_ecpay_goods_name(value)

    def validate_category(self, value):
        if value and value not in PRODUCT_CATEGORY_CODES:
            raise serializers.ValidationError("不是有效的商品分類")
        return value

    def validate_items(self, items):
        product_ids = [item["product_id"] for item in items]

        if len(product_ids) != len(set(product_ids)):
            raise serializers.ValidationError("同一個商品請合併成一列，用數量表示")

        # 組合至少要有兩種商品，或一種商品數量 2 以上，不然跟單品沒差別
        if not items or (len(items) == 1 and items[0]["quantity"] < 2):
            raise serializers.ValidationError("組合至少要有兩種商品，或單一商品數量 2 個以上")

        return items


# ──────────────────────────────────────────────
# Vendor 任務 / Campaign 管理
# ──────────────────────────────────────────────

class VendorCampaignProductSerializer(serializers.Serializer):
    product_name = serializers.CharField(max_length=200)

    def validate_product_name(self, value):
        return validate_ecpay_goods_name(value)

    description = serializers.CharField(
        required=False,
        allow_blank=True,
        allow_null=True
    )

    price = serializers.IntegerField(min_value=0)

    discounted_price = serializers.IntegerField(
        required=False,
        allow_null=True,
        min_value=0
    )

    stock = serializers.IntegerField(min_value=0)

    category = serializers.CharField(
        required=False,
        allow_blank=True,
        allow_null=True
    )

    def validate_category(self, value):
        if value and value not in PRODUCT_CATEGORY_CODES:
            raise serializers.ValidationError("不是有效的商品分類")
        return value

    image_url = serializers.CharField(
        required=False,
        allow_blank=True,
        allow_null=True
    )


class VendorCampaignCreateSerializer(serializers.Serializer):
    vendor_id = serializers.CharField()
    name = serializers.CharField(max_length=255)

    description = serializers.CharField(
        required=False,
        allow_blank=True,
        allow_null=True
    )

    # 制式推廣文案（給 KOC）
    promo_copy = serializers.CharField(
        required=False,
        allow_blank=True,
        allow_null=True,
        max_length=5000
    )

    # 勾選「直接使用商品簡介」當推廣文案
    promo_copy_from_description = serializers.BooleanField(required=False, default=False)
    # 推廣文案的附件（素材圖、PDF）
    promo_copy_files = DescriptionFilesField()

    # 選既有商品 / 組合時，順便更新該商品的商品簡介（Product.description）
    product_description = serializers.CharField(
        required=False,
        allow_blank=True,
        allow_null=True,
        max_length=5000
    )

    # 商品簡介附件（說明圖、型錄 PDF），寫回活動綁定的商品（Product.description_files）
    product_description_files = DescriptionFilesField()

    reward_type = serializers.ChoiceField(
        choices=["commission", "fixed", "product"],
        required=False,
        default="commission"
    )

    recruit_limit = serializers.IntegerField(
        required=False,
        allow_null=True,
        min_value=1
    )

    discount_type = serializers.ChoiceField(
        choices=["percentage", "fixed"]
    )

    discount_value = serializers.DecimalField(
        max_digits=10,
        decimal_places=2,
        min_value=0
    )

    # KOC 分潤（commission_setting：platform 照平台預設／custom 自行設定，
    # custom_commission_rate：自行設定的 %）不在這裡驗證，由 views/vendor/campaigns.py 的
    # _commission_choice_from_request 處理；舊前端帶來的 commission_mode 等舊欄位會被忽略。

    promo_days = serializers.IntegerField(
        min_value=1,
        max_value=30
    )
    code_prefix = CodePrefixField()

    start_date = serializers.DateField()
    end_date = serializers.DateField()

    status = serializers.ChoiceField(
        choices=["draft", "active"],
        default="draft"
    )

    # 選擇既有商品時傳這個
    product_id = serializers.IntegerField(
        required=False,
        allow_null=True
    )

    # 建立新商品時傳這個
    product = VendorCampaignProductSerializer(
        required=False,
        allow_null=True
    )

    def validate(self, data):
        product_id = data.get("product_id")
        product_data = data.get("product")

        if product_id is None and not product_data:
            raise serializers.ValidationError({
                "product": "請選擇既有商品或建立新商品"
            })

        if product_id is not None and product_data:
            raise serializers.ValidationError({
                "product": "product_id 與 product 只能擇一傳入"
            })

        if data["end_date"] < data["start_date"]:
            raise serializers.ValidationError({
                "end_date": "申請截止日期不能早於任務開始日期"
            })

        discount_type = data.get("discount_type")
        discount_value = data.get("discount_value")

        if (
            discount_type == "percentage"
            and discount_value > 100
        ):
            raise serializers.ValidationError({
                "discount_value": "百分比折扣不能超過 100%"
            })

        if product_data:
            discounted_price = product_data.get(
                "discounted_price"
            )

            product_price = product_data.get("price")

            if (
                discounted_price is not None
                and product_price is not None
                and discounted_price > product_price
            ):
                raise serializers.ValidationError({
                    "product": {
                        "discounted_price": "優惠價不能高於商品原價"
                    }
                })

            if (
                discount_type == "fixed"
                and product_price is not None
                and discount_value > product_price
            ):
                raise serializers.ValidationError({
                    "discount_value": "直接折價金額不能高於商品原價"
                })

        return data


class VendorCampaignUpdateSerializer(serializers.Serializer):
    campaign_id = serializers.UUIDField()
    vendor_id = serializers.CharField()

    name = serializers.CharField(max_length=255)

    description = serializers.CharField(
        required=False,
        allow_blank=True,
        allow_null=True
    )

    # 制式推廣文案（給 KOC）
    promo_copy = serializers.CharField(
        required=False,
        allow_blank=True,
        allow_null=True,
        max_length=5000
    )

    # 勾選「直接使用商品簡介」當推廣文案
    promo_copy_from_description = serializers.BooleanField(required=False, default=False)
    # 推廣文案的附件（素材圖、PDF）
    promo_copy_files = DescriptionFilesField()

    # 選既有商品 / 組合時，順便更新該商品的商品簡介（Product.description）
    product_description = serializers.CharField(
        required=False,
        allow_blank=True,
        allow_null=True,
        max_length=5000
    )

    # 商品簡介附件（說明圖、型錄 PDF），寫回活動綁定的商品（Product.description_files）
    product_description_files = DescriptionFilesField()

    reward_type = serializers.ChoiceField(
        choices=["commission", "fixed", "product"],
        required=False,
        default="commission"
    )

    recruit_limit = serializers.IntegerField(
        required=False,
        allow_null=True,
        min_value=1
    )

    discount_type = serializers.ChoiceField(
        choices=["percentage", "fixed"]
    )

    discount_value = serializers.DecimalField(
        max_digits=10,
        decimal_places=2,
        min_value=0
    )

    # KOC 分潤（commission_setting：platform 照平台預設／custom 自行設定，
    # custom_commission_rate：自行設定的 %）不在這裡驗證，由 views/vendor/campaigns.py 的
    # _commission_choice_from_request 處理；舊前端帶來的 commission_mode 等舊欄位會被忽略。

    promo_days = serializers.IntegerField(
        min_value=1,
        max_value=30
    )
    code_prefix = CodePrefixField()

    start_date = serializers.DateField()
    end_date = serializers.DateField()

    status = serializers.ChoiceField(
        choices=["draft", "active"]
    )

    # 選擇商品庫中的既有商品
    product_id = serializers.IntegerField(
        required=False,
        allow_null=True
    )

    # 建立新的商品並改綁到活動
    product = VendorCampaignProductSerializer(
        required=False,
        allow_null=True
    )

    def validate(self, data):
        product_id = data.get("product_id")
        product_data = data.get("product")

        if product_id is None and not product_data:
            raise serializers.ValidationError({
                "product": "請選擇既有商品或提供新商品資料"
            })

        if product_id is not None and product_data:
            raise serializers.ValidationError({
                "product": "product_id 與 product 只能擇一傳入"
            })

        if data["end_date"] < data["start_date"]:
            raise serializers.ValidationError({
                "end_date": "申請截止日期不能早於任務開始日期"
            })

        discount_type = data.get("discount_type")
        discount_value = data.get("discount_value")

        if (
            discount_type == "percentage"
            and discount_value > 100
        ):
            raise serializers.ValidationError({
                "discount_value": "百分比折扣不能超過 100%"
            })

        if product_data:
            discounted_price = product_data.get(
                "discounted_price"
            )

            product_price = product_data.get("price")

            if (
                discounted_price is not None
                and product_price is not None
                and discounted_price > product_price
            ):
                raise serializers.ValidationError({
                    "product": {
                        "discounted_price": "優惠價不能高於商品原價"
                    }
                })

            if (
                discount_type == "fixed"
                and product_price is not None
                and discount_value > product_price
            ):
                raise serializers.ValidationError({
                    "discount_value": "直接折價金額不能高於商品原價"
                })

        return data


# ──────────────────────────────────────────────
# Vendor KOC 報名審核
# ──────────────────────────────────────────────

class VendorApplicationReviewSerializer(serializers.Serializer):
    vendor_id = serializers.CharField()
    application_id = serializers.IntegerField()
    status = serializers.CharField()
    reject_reason = serializers.CharField(required=False, allow_blank=True)