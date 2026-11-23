"""
KOC 端 API，依功能拆成多個檔案：
- account：個人資料、推廣代號、申請成為 KOC
- applications：可申請的活動、申請任務（含條款）、申請紀錄、撤回申請
- missions：交作品連結、任務詳情與列表、各階段數量
- tax_forms：勞務報酬單
- earnings：收益與撥款紀錄
- analytics：戰報
- links：推廣連結
- _shared：各檔案共用的工具

這裡把每個檔案的名稱都重新匯出，原本的 `from api.views.koc import ...` 都照常可用。
mock.patch 要指到實際定義的檔案，例如 `api.views.koc.tax_forms.store_tax_form_file`。
"""

from ._shared import (  # noqa: F401
    _own_mission_q,
)

from .account import (  # noqa: F401
    get_koc_profile,
    update_koc_promo_handle,
    update_koc_profile,
    koc_apply,
)

from .applications import (  # noqa: F401
    get_available_campaign_list,
    _auto_approve_overdue_for_user,
    get_applied_campaign_list,
    _client_ip,
    _is_true,
    mission_apply_terms,
    apply_mission,
    get_application_list,
    remove_application,
)

from .missions import (  # noqa: F401
    mission_submit,
    mission_get_detail,
    _mission_coupon_discount,
    _mission_promo_copy,
    get_mission_list,
    get_mission_stage_counts,
    mark_completed_tasks_seen,
)

from .tax_forms import (  # noqa: F401
    _get_pending_inspection_amount,
    _get_undeclared_amount,
    _get_unapproved_declared_amount,
    _get_open_form,
    get_tax_form_data,
    submit_tax_form_file,
    koc_tax_form_file,
    get_remuneration_forms,
)

from .earnings import (  # noqa: F401
    get_revenue_total,
    request_payout,
    get_revenue_history,
    get_payout_records,
)

from .analytics import (  # noqa: F401
    get_analytics_list,
    get_analytics_detail,
)

from .links import (  # noqa: F401
    _resolve_koc_link_path,
    koc_link_resolve,
    koc_link_redirect,
)
