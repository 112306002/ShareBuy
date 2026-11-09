# api/views/__init__.py
from .koc import (
    get_koc_profile,
    update_koc_profile,
    get_available_campaign_list,
    get_applied_campaign_list,
    apply_mission,
    mission_apply_terms,
    mission_submit,
    get_application_list,
    mission_get_detail,
    get_mission_list,
    get_mission_stage_counts,
    mark_completed_tasks_seen,
    remove_application,
    get_revenue_total,
    get_revenue_history,
    get_payout_records,
    get_remuneration_forms,
    request_payout,
    get_analytics_list,
    get_analytics_detail,
    koc_link_redirect,
    koc_link_resolve,
    update_koc_promo_handle,
    save_draft,
    koc_apply,
    submit_tax_form_file,
    koc_tax_form_file,
    get_tax_form_data,
)
# 有新寫的 function 就要補進來

from .koc_insights import (
    koc_top_products,
    koc_recommended_products,
)

from .ai_check import (
    ai_check_terms,
    ai_check_consent,
    ai_check_token,
)

from .platform import (
    koc_approve, 
    koc_reject,
    koc_get_pending_list,
    koc_get_list,
    koc_get_detail,
    admin_force_close_mission,
    admin_revert_mission_stage,
    admin_list_return_disputes,
    admin_resolve_return_dispute,
    admin_coupon_disable_list,
    admin_coupon_disable_review,
)

from .admin_auth import (
    admin_forgot_password,
    admin_reset_password,
    admin_security_info,
    admin_login_history,
    admin_change_password,
)