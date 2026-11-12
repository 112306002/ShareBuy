"""
廠商端 API，依功能拆成多個檔案：
- account：帳號、登入、密碼、個人資料
- products：商品、商品與活動的檔期衝突、商品下架連動任務、圖片與附件上傳
- bundles：組合商品
- campaigns：推廣活動
- applications：KOC 接案申請審核、建立任務與優惠碼
- orders：訂單與出貨
- returns：退貨退款與取消訂單
- coupons：KOC 優惠碼
- analytics：成效分析
- finance：月結財務
- _shared：各檔案共用的工具

這裡把每個檔案的名稱都重新匯出，原本的 `from api.views.vendor import ...` 和
urls.py 的 `vendor.xxx` 都照常可用。mock.patch 要指到實際定義的檔案，
例如 `api.views.vendor.products.upload_image_to_r2`。
"""

from ._shared import (  # noqa: F401
    VENDOR_HIDDEN_FINANCE_KEYS,
    _strip_finance_keys,
    hide_platform_finance,
)

from .account import (  # noqa: F401
    VENDOR_VERIFICATION_CODE_TTL_MINUTES,
    VENDOR_PASSWORD_RESET_CODE_TTL_MINUTES,
    VENDOR_PASSWORD_MIN_LENGTH,
    VENDOR_LOGIN_HISTORY_KEEP,
    VENDOR_LOGIN_HISTORY_SHOWN,
    _generate_vendor_verification_code,
    vendor_register,
    vendor_verify_email,
    vendor_resend_verification_code,
    vendor_login,
    vendor_login_history,
    vendor_change_password,
    _find_vendor_by_email,
    vendor_forgot_password,
    vendor_reset_password,
    vendor_profile_get,
    vendor_profile_update,
)

from .products import (  # noqa: F401
    _vendor_product_create_impl,
    vendor_product_create,
    _vendor_product_update_impl,
    vendor_product_update,
    _vendor_product_update_status_impl,
    vendor_product_update_status,
    _vendor_product_delete_impl,
    vendor_product_delete,
    _vendor_product_getlist_impl,
    vendor_product_getlist,
    CAMPAIGN_NON_OCCUPYING_STATUSES,
    _campaign_occupied_until,
    find_product_campaign_conflict,
    find_running_fixed_discount_campaign,
    product_campaign_conflict_message,
    _bound_campaigns_by_product,
    _activate_product_if_needed,
    _apply_product_description,
    _delist_missions_for_product,
    _relist_missions_for_product,
    _vendor_upload_image_impl,
    vendor_upload_image,
    _upload_description_file_impl,
    vendor_upload_description_file,
)

from .bundles import (  # noqa: F401
    _bundle_contents_map,
    _order_item_bundle_contents,
    _validate_bundle_components,
    _bundle_return_policy,
    _bundle_ad_category,
    _serialize_bundle,
    _vendor_bundle_getlist_impl,
    vendor_bundle_getlist,
    _vendor_bundle_create_impl,
    vendor_bundle_create,
    vendor_bundle_update,
    vendor_bundle_delete,
)

from .campaigns import (  # noqa: F401
    _commission_base_rate,
    VendorCampaignDraftSerializer,
    VARIED_PRICE_FIXED_DISCOUNT_ERROR,
    _draft_new_product,
    _is_valid_uuid,
    _keep_discount_payload,
    _save_campaign_draft,
    _vendor_campaign_create_impl,
    vendor_campaign_create,
    _with_vendor_campaign_terms,
    _vendor_campaign_update_impl,
    vendor_campaign_update,
    _delist_campaign_missions,
    _relist_campaign_missions,
    end_campaign_early,
    _get_campaign_for_delist,
    _delist_campaign_impl,
    _relist_campaign_impl,
    vendor_campaign_delist,
    vendor_campaign_relist,
    _vendor_campaign_delete_impl,
    vendor_campaign_delete,
    _vendor_campaign_getlist_impl,
    vendor_campaign_getlist,
    vendor_campaign_code_prefix_suggest,
)

from .applications import (  # noqa: F401
    _vendor_application_getlist_impl,
    vendor_application_getlist,
    KOC_HISTORY_MISSION_LIMIT,
    _mission_outcome,
    _vendor_koc_history_impl,
    vendor_koc_history,
    generate_promotion_code,
    _approve_application_records,
    _notify_application_result,
    auto_approve_application,
    APPLICATION_AUTO_APPROVE_HOURS,
    auto_approve_overdue_applications,
    _vendor_application_review_impl,
    vendor_application_review,
)

from .orders import (  # noqa: F401
    TRACKING_NUMBER_PATTERN,
    vendor_order_getlist,
    vendor_order_create_logistics,
    vendor_order_query_logistics,
    vendor_order_get_detail,
    _create_manual_shipment,
    vendor_order_update_shipping,
)

from .returns import (  # noqa: F401
    _get_return_request_for_vendor,
    vendor_return_getlist,
    vendor_return_review,
    vendor_return_confirm_received,
    vendor_order_respond_cancel_request,
    vendor_return_process_refund,
    vendor_return_raise_dispute,
    vendor_order_upload_invoice,
)

from .coupons import (  # noqa: F401
    vendor_coupon_get_usage_list,
    vendor_coupon_update_status,
    vendor_coupon_disable_request,
)

from .analytics import (  # noqa: F401
    _vendor_koc_performance,
    vendor_analytics_overview,
    vendor_product_performance,
    _resolve_ga4_date,
    _attach_link_clicks,
    _db_coupon_checkout_stats,
    _apply_db_checkout_stats,
    vendor_analytics_funnel,
)

from .finance import (  # noqa: F401
    _vendor_receivable_legacy_paid_amount,
    _vendor_batch_paid_amount,
    get_vendor_receivable_overview,
    _vendor_receivable_items,
    get_vendor_receivables,
    vendor_request_payout,
)
