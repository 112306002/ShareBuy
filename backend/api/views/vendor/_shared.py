"""廠商端各 API 共用：在廠商端出口拿掉 KOC 分潤等平台財務欄位"""
import functools









# ──────────────────────────────────────────────
# 廠商端不顯示 KOC 分潤
#
# KOC 分潤全部由平台負擔，屬於平台的成本與收益資訊，不讓廠商知道。
# 商品／活動／接案申請的 _impl 跟平台端（platform.py 的 admin_* wrapper）共用，
# 平台端需要分潤資料，所以不改 _impl，而是在「廠商端」的 API 出口把分潤欄位拿掉。
# ──────────────────────────────────────────────
VENDOR_HIDDEN_FINANCE_KEYS = {
    "commission",
    "commission_label",
    "commission_locked",
    "koc_commission_rate",
    "platform_commission",
    "total_commission",
}


def _strip_finance_keys(value):
    if isinstance(value, dict):
        return {
            key: _strip_finance_keys(item)
            for key, item in value.items()
            if key not in VENDOR_HIDDEN_FINANCE_KEYS
        }
    if isinstance(value, list):
        return [_strip_finance_keys(item) for item in value]
    return value


def hide_platform_finance(view):
    """放在廠商端 API 的 @api_view 底下：回傳前拿掉 KOC 分潤相關欄位。"""
    @functools.wraps(view)
    def wrapped(request, *args, **kwargs):
        response = view(request, *args, **kwargs)
        if isinstance(getattr(response, "data", None), (dict, list)):
            response.data = _strip_finance_keys(response.data)
        return response
    return wrapped
