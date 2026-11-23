"""
消費者端 API（商城、購物車、結帳、訂單、退貨），依功能拆成多個檔案：
- products：商品分類、商品列表、店家頁、商品詳情
- cart：購物車
- wishlist：收藏清單
- checkout：驗證優惠碼、訪客資料、建立訂單
- orders：查看、完成、取消訂單，付款紀錄
- returns：退貨與爭議
- _shared：各檔案共用的活動與優惠碼工具

這裡把每個檔案的名稱都重新匯出，原本的 `from api.views.consumer import ...` 都照常可用。
mock.patch 要指到實際定義的檔案，例如 `api.views.consumer.checkout.xxx`。
"""

from ._shared import (  # noqa: F401
    _has_active_campaign,
    _is_campaign_promo_expired,
    _apply_fixed_discount,
    _get_coupon_owner_user_id,
    _is_own_koc_coupon,
)

from .products import (  # noqa: F401
    get_product_categories,
    get_products,
    _shop_listed_products,
    _bundle_items_map,
    _serialize_shop_product,
    get_vendor_store,
    get_buyer_order_restrictions,
    get_product_description_file,
    get_product_detail,
    get_product_campaign,
)

from .cart import (  # noqa: F401
    create_cart,
    add_cart_item,
    _resolve_product_option,
    view_cart,
    update_cart_item,
    delete_cart_item,
)

from .wishlist import (  # noqa: F401
    add_wishlist,
    view_wishlist,
    delete_wishlist,
)

from .checkout import (  # noqa: F401
    verify_coupon,
    _verify_coupon,
    create_guest,
    create_order,
)
from api.shipping_fee import SHIPPING_FEE_HOME, SHIPPING_FEE_CVS  # noqa: F401

from .orders import (  # noqa: F401
    _complete_order_with_finance,
    SYNC_AUTO_COMPLETE_MIN_INTERVAL_SECONDS,
    _last_sync_auto_complete_at,
    sync_auto_completed_orders,
    _sync_auto_completed_orders,
    cron_complete_due_orders,
    view_order,
    create_transaction,
    CLIENT_PAYMENT_UPDATE_GONE,
    update_payment,
    payment_result,
    update_order_status,
    cancel_order,
)

from .returns import (  # noqa: F401
    _check_order_ownership,
    create_return_request,
    upload_return_packing_proof,
    get_return_requests,
    cancel_return_request,
    dispute_return_request,
    consumer_upload_image,
)
