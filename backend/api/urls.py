from django.urls import path

from . import views
from .views.account_deletion import account_delete, account_deletion_check
from .views.email_change import user_confirm_email_change, vendor_confirm_email_change
from .views.campaign_end import (
    admin_campaign_end_list, admin_campaign_end_review, vendor_campaign_end_request, vendor_campaign_terms,
)
from .views.auth import (
    user_signup, user_login, get_login_history, change_password,
    forgot_password, reset_password, verify_email, resend_verification_code,
)
from .views.admin_auth import (
    admin_forgot_password, admin_reset_password,
    admin_security_info, admin_login_history, admin_change_password,
)
from .views.platform import (
    admin_login,
    admin_create_account,
    get_consumers,
    get_consumer_orders,
    get_payments,
    get_transactions,
    get_audit_logs,
    koc_approve,       
    koc_reject,         
    koc_get_pending_list,  
    koc_get_list,       
    koc_get_detail,     
    admin_force_close_mission,
    admin_revert_mission_stage,
    admin_vendor_list,      
    admin_vendor_detail,    
    admin_vendor_review,    
    admin_vendor_set_shipping_fee_payer,
    admin_overview,
    admin_review_dashboard,
    admin_list_returns,
    admin_list_unclaimed,
    admin_unclaimed_create,
    admin_unclaimed_delete,
    admin_unclaimed_refund,
    admin_unclaimed_manual_refunded,
    admin_return_refund,
    admin_return_manual_refunded,
    admin_return_reject,
    admin_return_retry_logistics,
    admin_support_dashboard,
    admin_retry_order_invoice,
    admin_list_failed_invoices,
    admin_list_orders,
    admin_retry_fee_invoice,
    admin_site_traffic,         
    admin_coupon_usage,     
    admin_coupon_disable_list,
    admin_coupon_disable_review,
    admin_performance,
    get_all_missions,
    get_earnings_tracking,
    admin_list_vendor_receivables,
    admin_list_pending_vendor_adjustments,
    admin_list_finance_vendors,
    admin_list_monthly_payout_ready_vendors,
    admin_generate_vendor_payout_batch,
    admin_list_vendor_payout_batches,
    admin_confirm_vendor_payout_batch,
    admin_export_payout_transfers,
    admin_list_koc_payouts,
    admin_generate_koc_payouts,
    admin_koc_payout_summary,
    admin_confirm_koc_payout,
    admin_list_product_costs,
    admin_koc_performance,
    admin_update_product_cost,
    admin_set_product_price,
    admin_catalog_dashboard,
    admin_list_payout_signatures,
    admin_get_payout_signature,
    admin_get_earnings,
    admin_list_return_disputes,
    admin_resolve_return_dispute,
    admin_get_tax_forms,
    admin_review_tax_form,
    admin_tax_form_file,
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
    admin_campaign_create,
    admin_campaign_update,
    admin_campaign_delete,
    admin_campaign_delist,
    admin_campaign_relist,
)

from .views.consumer import (
    get_products,
    get_vendor_store,
    get_product_detail,
    get_product_description_file,
    get_buyer_order_restrictions,
    get_product_categories,
    create_cart,
    add_cart_item,
    view_cart,
    update_cart_item,
    delete_cart_item,
    add_wishlist,
    view_wishlist,
    delete_wishlist,
    verify_coupon,
    create_guest,
    create_order,
    view_order,
    cron_complete_due_orders,
    create_transaction,
    update_payment,
    payment_result,
    update_order_status,
    get_product_campaign,
    create_return_request,
    get_return_requests,
    dispute_return_request,
    cancel_return_request,
    upload_return_packing_proof,
    cancel_order,
    consumer_upload_image,
)

from .views import koc, vendor
from .views.vendor import vendor_upload_image, vendor_upload_description_file
from .views import shipping
from .views import support
from .views import order_chat
from . import erp_api
from .admin_mfa import admin_login_resend, admin_login_verify
from .views import inquiry
from .views import notifications as notification_views
from .views import vendor_reports

urlpatterns = [
    # KOC 推廣連結：對外分享的是前端網址 /r/<code>，前端落地後打 link/<code>
    # 記點擊、拿商品頁路徑。訪客點的連結，故意不放在 koc/ 底下（koc/ 要登入）。
    path('link/<str:promotion_code>', views.koc_link_resolve, name='koc-link-resolve'),
    # 舊版分享出去的後端短連結，已貼在社群的還要能用。api.urls 同時掛在
    # config/urls.py 的 '/api/' 跟根路徑 ''，所以 /r/<code>/ 跟 /api/r/<code>/ 都會生效。
    path('r/<str:promotion_code>/', views.koc_link_redirect, name='koc-link-redirect'),

    # koc
    path('koc/profile/getProfile', views.get_koc_profile, name='koc-get-profile'),
    path('koc/profile/updateProfile', views.update_koc_profile, name='koc-update-profile'),
    path('koc/profile/promoHandle', views.update_koc_promo_handle, name='koc-update-promo-handle'),
    path('koc/application/getAvailableList', views.get_available_campaign_list, name='get_available_campaign_list'),
    path('koc/application/getAppliedList', views.get_applied_campaign_list, name='koc-get-applied-campaign-list'),
    path('koc/application/applyMission', views.apply_mission, name='apply_mission'),
    path('koc/application/applyTerms', views.mission_apply_terms, name='koc-mission-apply-terms'),
    path('koc/mission/submit', views.mission_submit, name='koc-mission-submit'),
    path('koc/application/getlist', views.get_application_list, name='get-application-list'),
    path('koc/mission/getDetail', views.mission_get_detail, name='koc-mission-get-detail'),
    path('koc/mission/getlist', views.get_mission_list, name='koc-mission-get-list'),
    path('koc/mission/getStageCounts', views.get_mission_stage_counts, name='koc-mission-get-stage-counts'),
    path('koc/mission/markCompletedSeen', views.mark_completed_tasks_seen, name='koc-mission-mark-completed-seen'),
    path('koc/mission/submitTaxFormFile', views.submit_tax_form_file, name='koc-mission-submit-tax-form-file'),
    path('koc/mission/taxFormFile', views.koc_tax_form_file, name='koc-mission-tax-form-file'),
    path('koc/mission/taxFormData', views.get_tax_form_data, name='koc-mission-tax-form-data'),
    path('koc/application/remove/<int:application_id>', views.remove_application, name='koc-application-remove'),
    path('koc/revenue/getTotal', views.get_revenue_total, name='koc-revenue-get-total'),
    path('koc/revenue/getHistory', views.get_revenue_history, name='koc-revenue-get-history'),
    path('koc/revenue/getPayoutRecords', views.get_payout_records, name='koc-revenue-get-payout-records'),
    path('koc/revenue/getRemunerationForms', views.get_remuneration_forms, name='koc-revenue-get-remuneration-forms'),
    # 舊路徑暫時保留給尚未更新的前端；requestPayout 會回 410 Gone。
    path('koc/revenue/requestPayout', views.request_payout, name='koc-revenue-request-payout'),
    path('koc/analytics/getList', views.get_analytics_list, name='koc-analytics-get-list'),
    path('koc/analytics/getDetail', views.get_analytics_detail, name='koc-analytics-get-detail'),
    path('koc/insights/topProducts', views.koc_top_products, name='koc-insights-top-products'),
    path('koc/insights/recommendations', views.koc_recommended_products, name='koc-insights-recommendations'),
    path('koc/aiCheck/terms', views.ai_check_terms, name='koc-ai-check-terms'),
    path('koc/aiCheck/consent', views.ai_check_consent, name='koc-ai-check-consent'),
    path('koc/aiCheck/token', views.ai_check_token, name='koc-ai-check-token'),
    path('koc/apply', views.koc_apply, name='koc-apply'),
    path('koc/profile/updateProfile', views.update_koc_profile, name='update-koc-profile'),
    path('koc/application/getAvailableList', views.get_available_campaign_list, name='get_available_campaign_list'),

    # koc - 聊天室
    path('koc/chat/getOrCreateRoom', support.mission_chat_gone, name='koc-chat-get-or-create-room'),
    path('koc/chat/getHistory', support.mission_chat_gone, name='koc-chat-get-history'),
    path('koc/chat/sendMessage', support.mission_chat_gone, name='koc-chat-send-message'),
    path('koc/chatroom/getlist', support.mission_chat_gone, name='koc-chatroom-getlist'),
    path('koc/chatroom/markRead', support.mission_chat_gone, name='koc-chatroom-mark-read'),

    # platform/038
    path('platform/koc/approve', koc_approve, name='platform-koc-approve'),
    path('platform/koc/reject', koc_reject, name='platform-koc-reject'),
    path('platform/koc/getPendingList', koc_get_pending_list, name='platform-koc-get-pending-list'),
    path('platform/koc/getList', koc_get_list, name='platform-koc-get-list'),
    path('platform/koc/getDetail', koc_get_detail, name='platform-koc-get-detail'),
    path('platform/kocmission/forceClose', admin_force_close_mission, name='platform-kocmission-force-close'),
    path('platform/kocmission/revertStage', admin_revert_mission_stage, name='platform-kocmission-revert-stage'),
    path('platform/mission/getAll', get_all_missions, name='platform-mission-get-all'),
    path('platform/mission/getEarningsTracking', get_earnings_tracking, name='platform-mission-get-earnings-tracking'),

    # Vendor 貨款月結：ShareBuy 依成本價每月撥款給廠商
    path('platform/vendor/receivables', admin_list_vendor_receivables, name='platform-vendor-receivables'),
    path('platform/vendor/payout-adjustments/pending', admin_list_pending_vendor_adjustments, name='platform-vendor-payout-adjustments-pending'),
    path('platform/vendor/finance-list', admin_list_finance_vendors, name='platform-vendor-finance-list'),
    path('platform/vendor/payout-batches/ready', admin_list_monthly_payout_ready_vendors, name='platform-vendor-payout-batches-ready'),
    path('platform/vendor/payout-batch/generate', admin_generate_vendor_payout_batch, name='platform-vendor-payout-batch-generate'),
    path('platform/vendor/payout-batches', admin_list_vendor_payout_batches, name='platform-vendor-payout-batches'),
    path('platform/vendor/payout-batch/confirm', admin_confirm_vendor_payout_batch, name='platform-vendor-payout-batch-confirm'),

    # 舊路徑暫時保留，避免第 8～10 步前端尚未更新時直接 404；內容已經走新結算流程。

    path('platform/koc/payouts', admin_list_koc_payouts, name='platform-koc-payouts'),
    path('platform/koc/payouts/summary', admin_koc_payout_summary, name='platform-koc-payouts-summary'),
    path('platform/koc/payouts/generate', admin_generate_koc_payouts, name='platform-koc-payouts-generate'),
    path('platform/koc/payout/confirm', admin_confirm_koc_payout, name='platform-koc-payout-confirm'),
    path('platform/koc/performance', admin_koc_performance, name='platform-koc-performance'),
    path('platform/products/costs', admin_list_product_costs, name='platform-product-costs'),
    path('platform/products/cost', admin_update_product_cost, name='platform-product-cost-update'),
    path('platform/product/setPrice', admin_set_product_price, name='platform-product-set-price'),
    path('platform/catalog/dashboard', admin_catalog_dashboard, name='platform-catalog-dashboard'),
    path('platform/payouts/export', admin_export_payout_transfers, name='platform-payouts-export'),
    path('platform/payout-signatures', admin_list_payout_signatures, name='platform-payout-signatures'),
    path('platform/payout-signatures/detail', admin_get_payout_signature, name='platform-payout-signature-detail'),
    path('platform/earnings', admin_get_earnings, name='platform-earnings'),
    path('platform/returns/disputes', admin_list_return_disputes, name='platform-returns-disputes'),
    path('platform/returns/disputes/resolve', admin_resolve_return_dispute, name='platform-returns-disputes-resolve'),

    # auth
    path('user/account/deletionCheck', account_deletion_check, name='user-account-deletion-check'),
    path('user/email/confirm', user_confirm_email_change, name='user-email-confirm'),
    path('vendor/email/confirm', vendor_confirm_email_change, name='vendor-email-confirm'),
    path('user/account/delete', account_delete, name='user-account-delete'),
    path('user/signUp', user_signup, name='user-signup'),
    path('user/login', user_login, name='user-login'),
    path('user/password/forgot', forgot_password, name='user-password-forgot'),
    path('user/password/reset', reset_password, name='user-password-reset'),
    path('user/verifyEmail', verify_email, name='user-verify-email'),
    path('user/resendVerification', resend_verification_code, name='user-resend-verification'),
    # platform
    path('platform/login', admin_login, name='platform-login'),
    path('platform/login/verify', admin_login_verify, name='platform-login-verify'),
    path('platform/login/resend', admin_login_resend, name='platform-login-resend'),
    path('platform/password/forgot', admin_forgot_password, name='platform-password-forgot'),
    path('platform/password/reset', admin_reset_password, name='platform-password-reset'),
    path('platform/security/info', admin_security_info, name='platform-security-info'),
    path('platform/security/loginHistory', admin_login_history, name='platform-security-login-history'),
    path('platform/security/changePassword', admin_change_password, name='platform-security-change-password'),
    path('platform/consumers', get_consumers, name='platform-consumers'),
    path('platform/consumer/orders', get_consumer_orders, name='platform-consumer-orders'),
    path('platform/payments', get_payments, name='platform-payments'),
    path('platform/transactions', get_transactions, name='platform-transactions'),
    path('platform/audit/logs', get_audit_logs, name='platform-audit-logs'),
    path('platform/taxForms/getlist', admin_get_tax_forms, name='platform-tax-forms-get-list'),
    path('platform/taxForms/review', admin_review_tax_form, name='platform-tax-forms-review'),
    path('platform/taxForms/file', admin_tax_form_file, name='platform-tax-forms-file'),
    # consumer - 商品
    path('consumer/products', get_products, name='get-products'),
    path('consumer/vendor/store', get_vendor_store, name='consumer-vendor-store'),
    path('consumer/product/categories', get_product_categories, name='get-product-categories'),
    path('consumer/product/detail', get_product_detail, name='get-product-detail'),
    path('consumer/product/descriptionFile', get_product_description_file, name='get-product-description-file'),
    path('consumer/order/restrictions', get_buyer_order_restrictions, name='get-buyer-order-restrictions'),
    # consumer - 購物車
    path('consumer/cart/create', create_cart, name='create-cart'),
    path('consumer/cart/item/add', add_cart_item, name='add-cart-item'),
    path('consumer/cart/view', view_cart, name='view-cart'),
    path('consumer/cart/item/update', update_cart_item, name='update-cart-item'),
    path('consumer/cart/item/delete', delete_cart_item, name='delete-cart-item'),
    # consumer - 收藏
    path('consumer/wishlist/add', add_wishlist, name='add-wishlist'),
    path('consumer/wishlist/view', view_wishlist, name='view-wishlist'),
    path('consumer/wishlist/delete', delete_wishlist, name='delete-wishlist'),
    # consumer - 優惠碼
    path('consumer/coupon/verify', verify_coupon, name='verify-coupon'),
    # consumer - 訪客
    path('consumer/guest/create', create_guest, name='create-guest'),
    # consumer - 訂單
    path('consumer/order/create', create_order, name='create-order'),
    path('consumer/order/view', view_order, name='view-order'),
    # consumer - 交易
    path('consumer/transaction/create', create_transaction, name='create-transaction'),
    # consumer - 付款
    path('consumer/payment/update', update_payment, name='update-payment'),
    path('consumer/payments/result', payment_result, name='payment-result'),
    path('consumer/order/update', update_order_status, name='update-order-status'),
    path('consumer/order/cancel', cancel_order, name='cancel-order'),

    path('consumer/product/campaign', get_product_campaign, name='get-product-campaign'),

    # consumer - 退貨退款
    path('consumer/order/return/create', create_return_request, name='create-return-request'),
    path('consumer/order/return/list', get_return_requests, name='get-return-requests'),
    path('consumer/order/return/dispute', dispute_return_request, name='dispute-return-request'),
    path('consumer/order/return/cancel', cancel_return_request, name='cancel-return-request'),
    path('consumer/order/return/uploadPackingProof', upload_return_packing_proof, name='upload-return-packing-proof'),
    path('consumer/upload-image', consumer_upload_image, name='consumer-upload-image'),
    
    # Vendor 帳號 API
    path('vendor/auth/register', vendor.vendor_register, name='vendor-register'),
    path('vendor/auth/login', vendor.vendor_login, name='vendor-login'),
    path('vendor/auth/verifyEmail', vendor.vendor_verify_email, name='vendor-verify-email'),
    path('vendor/auth/resendVerification', vendor.vendor_resend_verification_code, name='vendor-resend-verification'),
    path('vendor/auth/loginHistory', vendor.vendor_login_history, name='vendor-login-history'),
    path('vendor/auth/changePassword', vendor.vendor_change_password, name='vendor-change-password'),
    path('vendor/auth/password/forgot', vendor.vendor_forgot_password, name='vendor-password-forgot'),
    path('vendor/auth/password/reset', vendor.vendor_reset_password, name='vendor-password-reset'),
    path('vendor/profile/update', vendor.vendor_profile_update, name='vendor-profile-update'),
    path('vendor/profile/get', vendor.vendor_profile_get, name='vendor-profile-get'),

    # Vendor 商品 API
    path('vendor/product/create', vendor.vendor_product_create, name='vendor-product-create'),
    path('vendor/bundle/getlist', vendor.vendor_bundle_getlist, name='vendor-bundle-getlist'),
    path('vendor/bundle/create', vendor.vendor_bundle_create, name='vendor-bundle-create'),
    path('vendor/bundle/update', vendor.vendor_bundle_update, name='vendor-bundle-update'),
    path('vendor/bundle/delete', vendor.vendor_bundle_delete, name='vendor-bundle-delete'),
    path('vendor/product/update', vendor.vendor_product_update, name='vendor-product-update'),
    path('vendor/product/updateStatus', vendor.vendor_product_update_status, name='vendor-product-update-status'),
    path( 'vendor/product/delete', vendor.vendor_product_delete, name="vendor-product-delete"), 
    path('vendor/product/getlist', vendor.vendor_product_getlist, name='vendor-product-getlist'),
    path('vendor/product/upload-image', vendor_upload_image, name='vendor-upload-image'),
    path('vendor/product/upload-description-file', vendor_upload_description_file, name='vendor-upload-description-file'),

    # Vendor 任務 / Campaign API
    path('vendor/campaign/create', vendor.vendor_campaign_create, name='vendor-campaign-create'),
    path('vendor/campaign/update', vendor.vendor_campaign_update, name='vendor-campaign-update'),
    path('vendor/campaign/getlist', vendor.vendor_campaign_getlist, name='vendor-campaign-getlist'),
    path('vendor/campaign/delete', vendor.vendor_campaign_delete, name='vendor-campaign-delete'),
    path('vendor/campaign/delist', vendor.vendor_campaign_delist, name='vendor-campaign-delist'),
    path('vendor/campaign/endRequest', vendor_campaign_end_request, name='vendor-campaign-end-request'),
    path('vendor/campaign/terms', vendor_campaign_terms, name='vendor-campaign-terms'),
    path('vendor/campaign/codePrefixSuggest', vendor.vendor_campaign_code_prefix_suggest, name='vendor-campaign-code-prefix-suggest'),
    path('vendor/campaign/relist', vendor.vendor_campaign_relist, name='vendor-campaign-relist'),

    # Vendor KOC 報名審核 API
    path('vendor/application/getlist', vendor.vendor_application_getlist, name='vendor-application-getlist'),
    path('vendor/koc/history', vendor.vendor_koc_history, name='vendor-koc-history'),
    path('vendor/application/review', vendor.vendor_application_review, name='vendor-application-review'),

    # Vendor 訂單 API
    path('vendor/order/getlist', vendor.vendor_order_getlist, name='vendor-order-getlist'),
    path('vendor/order/getDetail', vendor.vendor_order_get_detail, name='vendor-order-get-detail'),
    path('vendor/order/updateShipping', vendor.vendor_order_update_shipping, name='vendor-order-update-shipping'),
    path('vendor/order/respondCancelRequest', vendor.vendor_order_respond_cancel_request, name='vendor-order-respond-cancel-request'),
    path('vendor/order/uploadInvoice', vendor.vendor_order_upload_invoice, name='vendor-order-upload-invoice'),
    path('vendor/analytics/funnel', vendor.vendor_analytics_funnel, name='vendor-analytics-funnel'),

    # Vendor 報表（銷售／訂單／結算）與 CSV 匯出
    path('vendor/report/summary', vendor_reports.vendor_report_summary, name='vendor-report-summary'),
    path('vendor/report/export', vendor_reports.vendor_report_export, name='vendor-report-export'),

    # Vendor ERP 串接：廠商在設定頁管理 API 金鑰，ERP 用金鑰讀訂單（見 api/erp_api.py）
    path('vendor/apiKey/list', erp_api.vendor_api_key_list, name='vendor-api-key-list'),
    path('vendor/apiKey/create', erp_api.vendor_api_key_create, name='vendor-api-key-create'),
    path('vendor/apiKey/revoke', erp_api.vendor_api_key_revoke, name='vendor-api-key-revoke'),
    path('erp/v1/orders', erp_api.erp_list_orders, name='erp-orders'),
    path('erp/v1/orders/<str:order_id>', erp_api.erp_get_order, name='erp-order-detail'),

    # Vendor 退貨退款 API
    path('vendor/return/getlist', vendor.vendor_return_getlist, name='vendor-return-getlist'),
    path('vendor/return/review', vendor.vendor_return_review, name='vendor-return-review'),
    path('vendor/return/confirmReceived', vendor.vendor_return_confirm_received, name='vendor-return-confirm-received'),
    path('vendor/return/processRefund', vendor.vendor_return_process_refund, name='vendor-return-process-refund'),
    path('vendor/return/raiseDispute', vendor.vendor_return_raise_dispute, name='vendor-return-raise-dispute'),

    # Vendor 優惠碼 API
    path('vendor/coupon/getUsageList', vendor.vendor_coupon_get_usage_list, name='vendor-coupon-get-usage-list'),
    # 已停用：廠商不能再自己改優惠碼狀態，route 保留回傳 403（見 vendor_coupon_update_status）
    path('vendor/coupon/updateStatus', vendor.vendor_coupon_update_status, name='vendor-coupon-update-status'),
    # 停用優惠碼改為送平台審核
    path('vendor/coupon/disableRequest', vendor.vendor_coupon_disable_request, name='vendor-coupon-disable-request'),

    # Vendor 貨款 API（ShareBuy 依成本價月結撥款，廠商不用自行申請）
    path('vendor/receivable/overview', vendor.get_vendor_receivable_overview, name='vendor-receivable-overview'),
    path('vendor/receivable/list', vendor.get_vendor_receivables, name='vendor-receivable-list'),

    # 舊路徑暫時保留給尚未更新的前端；requestPayout 會回 410 Gone。
    path('vendor/finance/requestPayout', vendor.vendor_request_payout, name='vendor-finance-request-payout-legacy'),

    # Vendor 聊天室 API
    path('vendor/chatroom/create', support.mission_chat_gone, name='vendor_chatroom_create'),
    path('vendor/chatroom/getlist', support.mission_chat_gone, name='vendor_chatroom_getlist'),
    path('vendor/chatroom/getMessages', support.mission_chat_gone, name='vendor_chatroom_get_messages'),
    path('vendor/chatroom/sendMessage', support.mission_chat_gone, name='vendor_chatroom_send_message'),
    path('vendor/chatroom/markRead', support.mission_chat_gone, name='vendor_chatroom_mark_read'),

    # Vendor 分析 API
    path('vendor/analytics/overview', vendor.vendor_analytics_overview, name='vendor-analytics-overview'),
    path('vendor/analytics/productPerformance', vendor.vendor_product_performance, name='vendor-product-performance'),

    # Vendor 客服聊天室 API
    path('vendor/support/getOrCreateRoom', support.vendor_support_get_or_create_room, name='vendor-support-get-or-create-room'),
    path('vendor/support/getMessages', support.vendor_support_get_messages, name='vendor-support-get-messages'),
    path('vendor/support/sendMessage', support.vendor_support_send_message, name='vendor-support-send-message'),
    path('vendor/support/unreadCount', support.vendor_support_unread_count, name='vendor-support-unread-count'),
    path('vendor/support/topics', support.vendor_support_topics, name='vendor-support-topics'),

    # 消費者 / KOC 客服聊天室 API（共用同一組 User 帳號）
    path('user/support/getOrCreateRoom', support.user_support_get_or_create_room, name='user-support-get-or-create-room'),
    path('user/support/getMessages', support.user_support_get_messages, name='user-support-get-messages'),
    path('user/support/sendMessage', support.user_support_send_message, name='user-support-send-message'),
    path('user/support/unreadCount', support.user_support_unread_count, name='user-support-unread-count'),
    path('user/support/topics', support.user_support_topics, name='user-support-topics'),

    # 平台客服聊天室 API
    path('platform/support/getRooms', support.admin_support_get_rooms, name='admin-support-get-rooms'),
    path('platform/support/getMessages', support.admin_support_get_messages, name='admin-support-get-messages'),
    path('platform/support/sendMessage', support.admin_support_send_message, name='admin-support-send-message'),
    path('platform/support/markRead', support.admin_support_mark_read, name='admin-support-mark-read'),
    path('platform/support/topicContext', support.admin_support_topic_context, name='admin-support-topic-context'),

    # 站內通知
    path('notifications/list', notification_views.list_notifications, name='notifications-list'),
    path('notifications/markRead', notification_views.mark_notification_read, name='notifications-mark-read'),

    # 訂單聊天室 API（消費者 - 廠商，針對特定訂單直接溝通）
    path('user/orderChat/getMessages', order_chat.user_order_chat_get_messages, name='user-order-chat-get-messages'),
    path('user/orderChat/sendMessage', order_chat.user_order_chat_send_message, name='user-order-chat-send-message'),
    path('user/orderChat/list', order_chat.user_order_chat_list, name='user-order-chat-list'),
    path('vendor/orderChat/getMessages', order_chat.vendor_order_chat_get_messages, name='vendor-order-chat-get-messages'),
    path('vendor/orderChat/sendMessage', order_chat.vendor_order_chat_send_message, name='vendor-order-chat-send-message'),
    path('vendor/orderChat/list', order_chat.vendor_order_chat_list, name='vendor-order-chat-list'),

    # 商品詢問（不用下單的消費者 ↔ 廠商對話）
    path('consumer/inquiry/getMessages', inquiry.consumer_inquiry_get_messages, name='consumer-inquiry-get-messages'),
    path('consumer/inquiry/sendMessage', inquiry.consumer_inquiry_send_message, name='consumer-inquiry-send-message'),
    path('consumer/inquiry/list', inquiry.consumer_inquiry_list, name='consumer-inquiry-list'),
    path('vendor/inquiry/list', inquiry.vendor_inquiry_list, name='vendor-inquiry-list'),
    path('vendor/inquiry/getMessages', inquiry.vendor_inquiry_get_messages, name='vendor-inquiry-get-messages'),
    path('vendor/inquiry/sendMessage', inquiry.vendor_inquiry_send_message, name='vendor-inquiry-send-message'),

    # Admin API
    # Platform Admin 平台端 API
    path('platform/vendors', admin_vendor_list, name='admin-vendor-list'),
    path('platform/vendor/detail', admin_vendor_detail, name='admin-vendor-detail'),
    path('platform/vendor/review', admin_vendor_review, name='admin-vendor-review'),
    path('platform/vendor/shippingFeePayer', admin_vendor_set_shipping_fee_payer, name='admin-vendor-shipping-fee-payer'),
    path('platform/admins/create', admin_create_account, name='admin-create-account'),
    path('platform/overview', admin_overview, name='admin-overview'),
    path('platform/review/dashboard', admin_review_dashboard, name='platform-review-dashboard'),
    path('platform/returns', admin_list_returns, name='platform-returns'),
    path('platform/unclaimed', admin_list_unclaimed, name='platform-unclaimed'),
    path('platform/unclaimed/create', admin_unclaimed_create, name='platform-unclaimed-create'),
    path('platform/unclaimed/delete', admin_unclaimed_delete, name='platform-unclaimed-delete'),
    path('platform/unclaimed/refund', admin_unclaimed_refund, name='platform-unclaimed-refund'),
    path('platform/unclaimed/manual-refunded', admin_unclaimed_manual_refunded, name='platform-unclaimed-manual-refunded'),
    path('platform/returns/refund', admin_return_refund, name='platform-return-refund'),
    path('platform/returns/manual-refunded', admin_return_manual_refunded, name='platform-return-manual-refunded'),
    path('platform/returns/reject', admin_return_reject, name='platform-return-reject'),
    path('platform/returns/retry-logistics', admin_return_retry_logistics, name='platform-return-retry-logistics'),
    path('platform/support/dashboard', admin_support_dashboard, name='platform-support-dashboard'),
    path('platform/orders/invoice/retry', admin_retry_order_invoice, name='platform-order-invoice-retry'),
    path('platform/orders', admin_list_orders, name='platform-orders'),
    path('platform/orders/invoice/failed', admin_list_failed_invoices, name='platform-order-invoice-failed'),
    path('platform/vendor/fee-invoice/retry', admin_retry_fee_invoice, name='platform-fee-invoice-retry'),
    path('platform/analytics/traffic', admin_site_traffic, name='admin-site-traffic'),
    path('platform/coupons', admin_coupon_usage, name='admin-coupon-usage'),
    path('platform/coupon/disableRequests', admin_coupon_disable_list, name='admin-coupon-disable-list'),
    path('platform/coupon/disableRequests/review', admin_coupon_disable_review, name='admin-coupon-disable-review'),
    path('platform/performance', admin_performance, name='admin-performance'),

    # Admin 商品／活動管理 API（代操任一廠商的商品與活動，限 super_admin / reviewer）
    path('platform/product/getlist', admin_product_getlist, name='admin-product-getlist'),
    path('platform/product/create', admin_product_create, name='admin-product-create'),
    path('platform/product/update', admin_product_update, name='admin-product-update'),
    path('platform/product/updateStatus', admin_product_update_status, name='admin-product-update-status'),
    path('platform/product/delete', admin_product_delete, name='admin-product-delete'),
    path('platform/product/upload-image', admin_product_upload_image, name='admin-product-upload-image'),
    path('platform/product/upload-description-file', admin_product_upload_description_file, name='admin-product-upload-description-file'),
    path('platform/bundle/getlist', admin_bundle_getlist, name='admin-bundle-getlist'),
    path('platform/bundle/create', admin_bundle_create, name='admin-bundle-create'),
    path('platform/campaign/getlist', admin_campaign_getlist, name='admin-campaign-getlist'),
    path('platform/campaign/pending-discount', admin_campaign_pending_discount, name='admin-campaign-pending-discount'),
    path('platform/product/discount-suggestion', admin_product_discount_suggestion, name='admin-product-discount-suggestion'),
    path('platform/campaign/create', admin_campaign_create, name='admin-campaign-create'),
    path('platform/campaign/update', admin_campaign_update, name='admin-campaign-update'),
    path('platform/campaign/delete', admin_campaign_delete, name='admin-campaign-delete'),
    path('platform/campaign/delist', admin_campaign_delist, name='admin-campaign-delist'),
    path('platform/campaign/endRequests', admin_campaign_end_list, name='admin-campaign-end-list'),
    path('platform/campaign/endRequests/review', admin_campaign_end_review, name='admin-campaign-end-review'),
    path('platform/campaign/relist', admin_campaign_relist, name='admin-campaign-relist'),


    path('user/loginHistory', get_login_history, name='get-login-history'),
    path('user/changePassword', change_password, name='change-password'),

    # Shipping API
    path('shipping/ecpay/map/', shipping.ecpay_store_map, name='ecpay_store_map'),
    path('shipping/ecpay/map/callback/', shipping.ecpay_store_map_callback, name='ecpay_store_map_callback'),
    path("shipping/ecpay/status/callback/", shipping.ecpay_logistics_status_callback,),
    path("shipping/ecpay/return/callback/", shipping.ecpay_return_logistics_status_callback,),
    path("vendor/order/createLogistics", vendor.vendor_order_create_logistics,),
    path("vendor/order/queryLogistics", vendor.vendor_order_query_logistics,),

    # 給免費外部排程服務呼叫的自動化端點（見 api/views/consumer/orders.py），路徑刻意
    # 不用任何角色前綴，不走 AuthTokenMiddleware 的身分驗證，改用自己的 X-Cron-Token 檢查
    path('cron/completeDueOrders', cron_complete_due_orders, name='cron-complete-due-orders'),

]