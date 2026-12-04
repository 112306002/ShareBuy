// 操作紀錄 action_type 的中文名稱。後端 platform/admins.py 的 AUDIT_ACTION_LABELS 也有一份並會
// 回傳 Action_label；這裡是前端備援，也是「操作類型」篩選選單的選項。
// 新增操作類型時兩邊要一起加，順序也一樣；不一致的話後端測試 api/test_audit_action_labels.py 會失敗。

// 目前還會寫入的操作類型：「操作類型」篩選選單只列這些
export const AUDIT_ACTION_LABELS = {
  approve_koc: '核准 KOC 申請',
  reject_koc: '退回 KOC 申請',
  approve_vendor: '核准廠商入駐',
  reject_vendor: '退回廠商申請',
  review_vendor: '更新廠商確認狀態',
  export_koc_payout_transfers: '匯出 KOC 撥款帳號 CSV',
  export_vendor_payout_transfers: '匯出廠商貨款帳號 CSV',
  generate_vendor_monthly_payout_batch: '產生廠商月撥款批次',
  confirm_vendor_monthly_payout: '確認廠商月撥款',
  vendor_monthly_payout_failed: '廠商月撥款失敗',
  generate_koc_payouts: '產生 KOC 撥款',
  confirm_koc_payout_completed: '確認 KOC 撥款完成',
  confirm_koc_payout_failed: 'KOC 撥款失敗',
  resolve_return_dispute_approve: '退貨爭議：同意退款',
  resolve_return_dispute_reject: '退貨爭議：維持拒絕',
  create_admin: '新增管理員帳號',
  update_product_cost: '設定商品成本價',
  set_product_price: '設定商品售價',
  return_refund: '確認退貨退款',
  return_manual_refunded: '人工退款完成',
  return_reject: '退貨不予退款',
  admin_close_mission: '強制結案 KOC 任務',
  approve_coupon_disable: '核准廠商停用優惠碼',
  reject_coupon_disable: '退回廠商停用優惠碼申請',
  admin_revert_mission_stage: '退回 KOC 任務階段',
  unclaimed_record_add: '登記買家逾期未取',
  unclaimed_record_delete: '刪除買家未取紀錄',
  unclaimed_refund: '逾期未取訂單退款',
  unclaimed_manual_refunded: '逾期未取人工退款完成',
  update_vendor_shipping_fee_payer: '變更廠商運費負擔方',
  approve_campaign_end: '核准廠商提前結束活動',
  reject_campaign_end: '退回廠商提前結束活動申請',
};

// 舊功能留下的紀錄：已經不會再寫入，只用來把舊紀錄顯示成中文，不列在篩選選單
const LEGACY_AUDIT_ACTION_LABELS = {
  generate_vendor_monthly_settlement: '產生廠商貨款月結單（舊）',
  confirm_vendor_settlement_paid: '確認廠商貨款已撥付（舊）',
  confirm_vendor_settlement_failed: '廠商貨款撥付失敗（舊）',
  reject_vendor_settlement_payment: '退回廠商貨款撥付（舊）',
  confirm_vendor_remittance_issued: '確認廠商匯款已開立（舊）',
  confirm_vendor_payout_completed: '確認廠商撥款完成（舊）',
  run_monthly_vendor_payouts: '執行廠商月撥款（舊）',
  settle_vendor_earnings: '結算廠商收入（舊）',
  settle_campaign_earnings: '結算活動分潤（舊）',
  notify_vendor_review_overdue: '提醒廠商確認逾期（舊）',
  return_confirm_received: '平台確認收到退貨（舊）',
};

// 找不到中文名稱時顯示這個，不把 update_xxx 這種程式代碼直接給管理員看
const UNKNOWN_AUDIT_ACTION_LABEL = '其他操作';

export const getAuditActionLabel = (log) =>
  log.Action_label ||
  AUDIT_ACTION_LABELS[log.Action_type] ||
  LEGACY_AUDIT_ACTION_LABELS[log.Action_type] ||
  UNKNOWN_AUDIT_ACTION_LABEL;
