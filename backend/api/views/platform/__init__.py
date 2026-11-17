"""
平台管理後台 API，依功能拆成多個檔案：
- _roles：管理員角色權限
- catalog：代廠商上架商品／活動、商品成本價
- earnings：KOC 分潤計算、退貨收回分潤
- vendor_finance：廠商貨款月結、匯出轉帳資訊
- koc_finance：KOC 撥款、電子簽核、勞務報酬單
- kocs：KOC 審核與任務管理
- vendors：廠商管理
- coupons：優惠碼與停用申請
- orders：訂單管理
- support：客服、退貨、逾期未取貨、退貨爭議
- analytics：平台總覽與成效
- admins：管理員帳號與操作紀錄
- consumers：消費者與金流紀錄

這裡把每個檔案的名稱都重新匯出，原本的 `from api.views.platform import ...` 都照常可用。
mock.patch 要指到實際定義的檔案，例如 `api.views.platform.koc_finance.send_tax_form_rejected_email`。
"""

from ._roles import (  # noqa: F401
    FINANCE_ADMIN_ROLES,
    REVIEW_ADMIN_ROLES,
    SUPPORT_ADMIN_ROLES,
    ALL_ADMIN_ROLES,
    VENDOR_LIST_ADMIN_ROLES,
    admin_role_required,
    reject_unless_review_admin,
    normalize_admin_role,
    require_admin_role,
)

from .catalog import (  # noqa: F401
    CATALOG_ADMIN_ROLES,
    _catalog_cost_from_request,
    _catalog_option_costs_from_request,
    _apply_catalog_option_costs,
    _apply_catalog_cost,
    admin_product_getlist,
    admin_product_create,
    admin_product_update,
    admin_product_update_status,
    admin_product_delete,
    admin_product_upload_image,
    admin_product_upload_description_file,
    admin_bundle_getlist,
    admin_bundle_create,
    admin_campaign_getlist,
    admin_campaign_pending_discount,
    admin_product_discount_suggestion,
    _review_mode_from_request,
    _set_campaign_review_mode,
    admin_campaign_create,
    admin_campaign_update,
    admin_campaign_delete,
    admin_campaign_delist,
    admin_campaign_relist,
    _parse_cost_price,
    _set_product_cost,
    admin_list_product_costs,
    admin_update_product_cost,
    _parse_selling_price,
    admin_set_product_price,
    CATALOG_DASHBOARD_LIMIT,
    REVIEW_PREVIEW,
    admin_catalog_dashboard,
)

from .earnings import (  # noqa: F401
    _placed_within_promo_period,
    _placed_before_platform_close,
    _is_fully_refunded,
    calculate_order_commission,
    _deduct_remuneration_form,
    reverse_earning_and_vendor_income_for_return,
    KOC_RETURN_REJECT_REASON,
    close_missions_for_koc_return,
    _clawback_earning_for_koc_return,
)

from .vendor_finance import (  # noqa: F401
    _refunded_quantity,
    _vendor_goods_amount,
    _receivable_status,
    create_vendor_receivables,
    recalculate_cost_missing_receivables,
    _previous_calendar_month,
    _month_bounds,
    _next_month_start,
    _month_datetime_bounds,
    _complete_due_orders,
    _sync_monthly_finance_eligibility,
    ADJUSTMENT_TYPE_LABELS,
    serialize_adjustment,
    payout_batch_deductions,
    _apply_pending_adjustments,
    _next_supplemental_sequence,
    _csv_safe,
    _batch_account_check,
    _export_vendor_payout_transfers,
    admin_export_payout_transfers,
    _sync_vendor_receivable_status,
    admin_list_vendor_receivables,
    admin_list_pending_vendor_adjustments,
    admin_list_finance_vendors,
    admin_list_monthly_payout_ready_vendors,
    admin_generate_vendor_payout_batch,
    admin_list_vendor_payout_batches,
    admin_confirm_vendor_payout_batch,
    admin_create_vendor_receivable_payout,
    admin_confirm_vendor_receivable_payout,
)

from .kocs import (  # noqa: F401
    koc_get_pending_list,
    koc_approve,
    koc_reject,
    koc_get_list,
    koc_get_detail,
    MISSION_ADMIN_ROLES,
    MISSION_STAGE_LABELS,
    MISSION_REVERT_TARGET,
    _get_mission_for_admin_action,
    _notify_mission_parties,
    admin_force_close_mission,
    admin_revert_mission_stage,
    get_all_missions,
)

from .support import (  # noqa: F401
    RETURN_STATUS_LABELS,
    _serialize_platform_return,
    _filter_orders_by_keyword,
    admin_list_returns,
    admin_list_unclaimed,
    _unclaimed_action,
    admin_unclaimed_create,
    admin_unclaimed_delete,
    admin_unclaimed_refund,
    admin_unclaimed_manual_refunded,
    _return_action,
    admin_return_refund,
    admin_return_manual_refunded,
    admin_return_reject,
    admin_return_retry_logistics,
    admin_support_dashboard,
    admin_list_return_disputes,
    admin_resolve_return_dispute,
)

from .orders import (  # noqa: F401
    ORDER_ADMIN_ROLES,
    ORDER_STATUS_LABELS,
    ORDER_PAYMENT_LABELS,
    ORDER_SHIPPING_LABELS,
    _PAID,
    _OPEN_RETURN_STATUSES,
    _order_tab_filters,
    _shipment_of,
    _serialize_admin_order,
    admin_list_orders,
    admin_list_failed_invoices,
    admin_retry_order_invoice,
    admin_retry_fee_invoice,
)

from .koc_finance import (  # noqa: F401
    admin_list_koc_payouts,
    admin_confirm_koc_payout,
    admin_list_payout_signatures,
    admin_get_payout_signature,
    _koc_display_name,
    _koc_payout_state,
    admin_koc_payout_summary,
    admin_generate_koc_payouts,
    admin_get_earnings,
    admin_get_tax_forms,
    admin_review_tax_form,
    admin_tax_form_file,
)

from .analytics import (  # noqa: F401
    admin_koc_performance,
    REVIEW_DASHBOARD_PREVIEW,
    admin_review_dashboard,
    admin_overview,
    TRAFFIC_RANGE_DAYS,
    admin_site_traffic,
    admin_performance,
    get_earnings_tracking,
)

from .vendors import (  # noqa: F401
    admin_vendor_list,
    admin_vendor_detail,
    admin_vendor_review,
    admin_vendor_set_shipping_fee_payer,
)

from .coupons import (  # noqa: F401
    admin_coupon_usage,
    COUPON_DISABLE_REASON_MIN,
    COUPON_DISABLE_REASON_MAX,
    COUPON_DISABLE_NOTE_MAX,
    COUPON_DISABLE_STATUS_LABELS,
    _coupon_disable_koc_name,
    serialize_coupon_disable_request,
    latest_coupon_disable_requests,
    admin_coupon_disable_list,
    admin_coupon_disable_review,
)

from .admins import (  # noqa: F401
    admin_login,
    ADMIN_ACCOUNT_ROLES,
    ADMIN_ROLE_LABELS,
    ADMIN_PASSWORD_MIN_LENGTH,
    admin_create_account,
    AUDIT_ACTION_LABELS,
    LEGACY_AUDIT_ACTION_LABELS,
    AUDIT_TASK_REF_LABELS,
    audit_action_label,
    get_audit_logs,
)

from .consumers import (  # noqa: F401
    get_consumers,
    get_consumer_orders,
    get_payments,
    get_transactions,
)
