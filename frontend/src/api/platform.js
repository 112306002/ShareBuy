// frontend/src/api/platform.js
import baseApi from './index'

// 平台端的請求一律帶上目前登入的管理員 ID（Admin_id），後端靠它檢查角色權限；
// 呼叫端自己有帶 Admin_id 時以呼叫端為準。
const currentAdminId = () => localStorage.getItem('admin_id') || undefined

const withAdminData = (data) => {
  const adminId = currentAdminId()
  if (!adminId) return data
  if (data instanceof FormData) {
    if (!data.has('Admin_id')) data.append('Admin_id', adminId)
    return data
  }
  return { Admin_id: adminId, ...(data || {}) }
}

const api = {
  get: (url, config = {}) =>
    baseApi.get(url, {
      ...config,
      params: { Admin_id: currentAdminId(), ...(config.params || {}) },
    }),
  post: (url, data, config) => baseApi.post(url, withAdminData(data), config),
  patch: (url, data, config) => baseApi.patch(url, withAdminData(data), config),
}

// ======================================================
// KOC 管理
// ======================================================

// 獲取待審核 KOC 列表
export const getKOCPendingList = () => {
  return api.get('/platform/koc/getPendingList')
}

// 審核通過 KOC
export const approveKOC = (data) => {
  return api.post('/platform/koc/approve', data)
}

// 審核拒絕 KOC
export const rejectKOC = (data) => {
  return api.post('/platform/koc/reject', data)
}

// 獲取所有 KOC 列表
export const getKOCList = () => {
  return api.get('/platform/koc/getList')
}

// 獲取 KOC 詳情
export const getKOCDetail = (params) => {
  return api.get('/platform/koc/getDetail', { params })
}

// KOC 任務例外處理（階段平常由流程自動推進）
// data: { Admin_id, KOCMission_id, Reason }
export const forceCloseKOCMission = (data) => {
  return api.post('/platform/kocmission/forceClose', data)
}

export const revertKOCMissionStage = (data) => {
  return api.post('/platform/kocmission/revertStage', data)
}

// ======================================================
// 廠商管理
// ======================================================

// 取得廠商列表
export const getAdminVendorList = (params = {}) => {
  return api.get('/platform/vendors', { params })
}

// 取得廠商詳細資料
export const getAdminVendorDetail = (vendorId) => {
  return api.get('/platform/vendor/detail', {
    params: {
      Vendor_id: vendorId,
    },
  })
}

// 審核廠商申請
export const reviewAdminVendor = (data) => {
  return api.patch('/platform/vendor/review', data)
}

// 設定廠商的出貨運費由誰付：{ Admin_id, Vendor_id, shipping_fee_payer: 'consumer' | 'vendor' }
export const setAdminVendorShippingFeePayer = (data) => {
  return api.post('/platform/vendor/shippingFeePayer', data)
}

// ======================================================
// 商品管理（admin 代操任一廠商的商品／組合商品）
// ======================================================

// includeBundles：商品管理頁也列出組合商品（組合一樣要平台定價）
export const getAdminProductList = (adminId, vendorId, status, includeBundles = false) => {
  return api.get('/platform/product/getlist', {
    params: {
      Admin_id: adminId,
      vendor_id: vendorId,
      status,
      ...(includeBundles ? { include_bundles: 1 } : {}),
    },
  })
}

export const createAdminProduct = (data) => {
  return api.post('/platform/product/create', data)
}

export const updateAdminProduct = (data) => {
  return api.post('/platform/product/update', data)
}

export const deleteAdminProduct = (data) => {
  return api.post('/platform/product/delete', data)
}

export const updateAdminProductStatus = (data) => {
  return api.post('/platform/product/updateStatus', data)
}

// 商品定價（售價由平台決定，廠商只填建議售價）；待定價的商品定價後直接上架
export const setAdminProductPrice = (data) => {
  return api.post('/platform/product/setPrice', data)
}

// 上架工作台：所有廠商的待定價商品、待設定折扣的活動
export const getCatalogDashboard = () => {
  return api.get('/platform/catalog/dashboard')
}

export const uploadAdminProductImage = (formData) => {
  return api.post('/platform/product/upload-image', formData, {
    headers: {
      'Content-Type': 'multipart/form-data',
    },
  })
}

export const getAdminBundleList = (adminId, vendorId, status) => {
  return api.get('/platform/bundle/getlist', {
    params: {
      Admin_id: adminId,
      vendor_id: vendorId,
      status,
    },
  })
}

export const createAdminBundle = (data) => {
  return api.post('/platform/bundle/create', data)
}

// ======================================================
// 活動管理（admin 代操任一廠商的活動／KOC 報名審核）
// ======================================================

// 廠商申請提前結束活動：平台審核，核准就下架
export const getCampaignEndRequests = (adminId, status = 'pending') => {
  return api.get('/platform/campaign/endRequests', { params: { Admin_id: adminId, status } })
}

export const reviewCampaignEndRequest = (data) => {
  return api.post('/platform/campaign/endRequests/review', data)
}

export const getAdminPendingDiscountCampaigns = (adminId) => {
  return api.get('/platform/campaign/pending-discount', { params: { Admin_id: adminId } })
}

export const getProductDiscountSuggestion = (adminId, productId) => {
  return api.get('/platform/product/discount-suggestion', { params: { Admin_id: adminId, product_id: productId } })
}

export const getAdminCampaignList = (adminId, vendorId, status) => {
  return api.get('/platform/campaign/getlist', {
    params: {
      Admin_id: adminId,
      vendor_id: vendorId,
      status,
    },
  })
}

export const createAdminCampaign = (data) => {
  return api.post('/platform/campaign/create', data)
}

export const updateAdminCampaign = (data) => {
  return api.post('/platform/campaign/update', data)
}

export const deleteAdminCampaign = (data) => {
  return api.post('/platform/campaign/delete', data)
}

// 下架：還沒結案的 KOC 任務會一併移到已結案，不算 KOC 違規
export const delistAdminCampaign = (data) => {
  return api.post('/platform/campaign/delist', data)
}

// 重新上架：如果活動還沒真的過期，下架時移走的任務會復原回原本階段
export const relistAdminCampaign = (data) => {
  return api.post('/platform/campaign/relist', data)
}

// ======================================================
// 平台資料查詢
// ======================================================

// 取得平台總覽
export const getAdminOverview = () => {
  return api.get('/platform/overview')
}

// ======================================================
// 平台客服：退貨處理（退貨由平台處理，商品寄回廠商或平台門市）
// ======================================================

// 客服工作台：待確認收貨、待退款、待人工退款、逆物流失敗、發票失敗、未讀訊息
export const getSupportDashboard = () => {
  return api.get('/platform/support/dashboard')
}

// 退貨列表；params: { status: 'received' 或 'approved,returning', method: 'home' | 'cvs' }
export const getPlatformReturns = (params = {}) => {
  return api.get('/platform/returns', { params })
}

// 買家逾期未取貨：列表（refund_status、q）、手動登記、刪除、退款、人工退款回填
export const getUnclaimedPackages = (params = {}) => {
  return api.get('/platform/unclaimed', { params })
}

export const createUnclaimedPackage = (data) => {
  return api.post('/platform/unclaimed/create', data)
}

export const deleteUnclaimedPackage = (data) => {
  return api.post('/platform/unclaimed/delete', data)
}

export const refundUnclaimedPackage = (data) => {
  return api.post('/platform/unclaimed/refund', data)
}

export const markUnclaimedRefunded = (data) => {
  return api.post('/platform/unclaimed/manual-refunded', data)
}

// 確認退款（帳務＋手續費＋綠界退刷；沒開自動退款時變成待人工退款）
export const refundPlatformReturn = (data) => {
  return api.post('/platform/returns/refund', data)
}

// 人工退款完成後回填綠界退款單號 { return_id, ecpay_refund_trade_no }
export const markPlatformReturnRefunded = (data) => {
  return api.post('/platform/returns/manual-refunded', data)
}

// 商品有問題、不予退款 { return_id, note }
export const rejectPlatformReturn = (data) => {
  return api.post('/platform/returns/reject', data)
}

// 重新建立逆物流 { return_id }
export const retryPlatformReturnLogistics = (data) => {
  return api.post('/platform/returns/retry-logistics', data)
}

// 訂單管理：{ tab, q, page, page_size } → { orders, counts, total }
export const getPlatformOrders = (params) => {
  return api.get('/platform/orders', { params })
}

// 銷售發票開立失敗的訂單
export const getFailedInvoices = (params = {}) => {
  return api.get('/platform/orders/invoice/failed', { params })
}

// 重開銷售發票 { order_id }
export const retryOrderInvoice = (data) => {
  return api.post('/platform/orders/invoice/retry', data)
}

// 重開手續費發票 { batch_id }
export const retryFeeInvoice = (data) => {
  return api.post('/platform/vendor/fee-invoice/retry', data)
}

// 審核工作台：各類待處理事項的數量與等最久的前幾筆（審核員／super_admin）
export const getReviewDashboard = () => {
  return api.get('/platform/review/dashboard')
}

// 取得管理員操作紀錄
export const getAdminAuditLogs = (params = {}) => {
  return api.get('/platform/audit/logs', { params })
}

// 取得優惠碼使用狀況
export const getAdminCouponUsage = (params = {}) => {
  return api.get('/platform/coupons', { params })
}

// 廠商停用優惠碼申請（super_admin / reviewer）
// status：pending / approved / rejected / all
export const getCouponDisableRequests = (status = 'pending') => {
  return api.get('/platform/coupon/disableRequests', { params: { status } })
}

// 審核停用申請；data: { request_id, action: 'approve' | 'reject', review_note }（退回時 review_note 必填）
export const reviewCouponDisableRequest = (data) => {
  return api.post('/platform/coupon/disableRequests/review', data)
}

// 取得成效分析
export const getAdminPerformance = (params = {}) => {
  return api.get('/platform/performance', { params })
}

// 取得所有任務列表
export const getAllMissions = (params = {}) => {
  return api.get('/platform/mission/getAll', { params })
}

// 取得收益追蹤
export const getEarningsTracking = (params = {}) => {
  return api.get('/platform/mission/getEarningsTracking', { params })
}

// ======================================================
// Vendor 貨款月結：ShareBuy → Vendor
// ======================================================

// 逐訂單貨款明細
export const getAdminVendorReceivables = (params = {}) => {
  return api.get('/platform/vendor/receivables', { params })
}

// 還沒被扣的廠商扣款項（退貨扣回貨款等），會在廠商下一次產生月結單時扣除；
// Stuck 標示該廠商目前沒有排隊等撥款的訂單，這筆扣款可能永遠扣不到
export const getPendingVendorAdjustments = (params = {}) => {
  return api.get('/platform/vendor/payout-adjustments/pending', { params })
}

// 財務頁「指定廠商」篩選用的精簡廠商清單（平台上所有廠商，不限於已有貨款資料的）
export const getFinanceVendorList = (params = {}) => {
  return api.get('/platform/vendor/finance-list', { params })
}

// 指定月份可產生貨款月結的 Vendor
// params: { Admin_id, month?: 'YYYY-MM' }
export const getMonthlyPayoutReadyVendors = (params = {}) => {
  return api.get('/platform/vendor/payout-batches/ready', { params })
}

// 產生貨款月結單
// data: { Admin_id, vendor_id?, month?: 'YYYY-MM' }
export const generateVendorPayoutBatch = (data) => {
  return api.post('/platform/vendor/payout-batch/generate', data)
}

// 貨款月結單列表
// params: { Admin_id, vendor_id?, status?, month? }
export const getVendorPayoutBatches = (params = {}) => {
  return api.get('/platform/vendor/payout-batches', { params })
}

// 確認整張貨款月結單已完成匯款
export const confirmVendorPayoutBatch = (data) => {
  return api.post('/platform/vendor/payout-batch/confirm', data)
}

// ======================================================
// 商品收貨成本價：貨款依「件數 × 成本價」月結撥給廠商
// ======================================================

// KOC 合作成效（平台角度：ROAS、平台毛利）；params: { Admin_id, vendor_id? }
export const getKocPerformance = (params = {}) => {
  return api.get('/platform/koc/performance', { params })
}

// 商品成本價列表；params: { Admin_id, vendor_id?, missing_only? }
export const getProductCosts = (params = {}) => {
  return api.get('/platform/products/costs', { params })
}

// 設定單一商品成本價；data: { Admin_id, product_id, cost_price }
export const updateProductCost = (data) => {
  return api.post('/platform/products/cost', data)
}

// ======================================================
// KOC 財務
// ======================================================

// KOC 撥款申請列表
export const getAdminKocPayouts = (params = {}) => {
  return api.get('/platform/koc/payouts', { params })
}

// KOC 分潤摘要：可產生撥款、勞報單審核中、被退回、尚未申報的金額
export const getKocPayoutSummary = (params = {}) => {
  return api.get('/platform/koc/payouts/summary', { params })
}

// 產生本期 KOC 撥款：勞報單都核准、金額達最低撥款金額的 KOC 各產生一筆待撥款
export const generateKocPayouts = (data = {}) => {
  return api.post('/platform/koc/payouts/generate', data)
}

// Admin 確認 KOC 撥款結果
export const confirmAdminKocPayout = (data) => {
  return api.post('/platform/koc/payout/confirm', data)
}

// 撥款電子簽核紀錄列表（不含簽名圖）
export const getPayoutSignatures = (params = {}) => {
  return api.get('/platform/payout-signatures', { params })
}

// 單筆撥款電子簽核紀錄（含簽名圖與 hash 驗證結果）
export const getPayoutSignatureDetail = (params = {}) => {
  return api.get('/platform/payout-signatures/detail', { params })
}

// KOC 銀行批次轉帳 CSV
export const exportVendorPayoutTransfers = (params = {}) => {
  return api.get('/platform/payouts/export', {
    params: {
      type: 'vendor',
      ...params,
    },
    responseType: 'blob',
  })
}

export const exportKocPayoutTransfers = (params = {}) => {
  return api.get('/platform/payouts/export', {
    params: {
      type: 'koc',
      ...params,
    },
    responseType: 'blob',
  })
}

// ======================================================
// 客服聊天室
// ======================================================

// 取得聊天室列表
export const getAdminSupportRooms = (participantType) => {
  return api.get('/platform/support/getRooms', {
    params: {
      participant_type: participantType,
    },
  })
}

// 客服點開訊息上的問題主題，看那個任務／活動／訂單的資料（任務會附上舊的廠商-KOC 聊天紀錄）
export const getAdminSupportTopicContext = (roomId, topic) => {
  return api.get('/platform/support/topicContext', {
    params: { room_id: roomId, topic_type: topic.type, topic_id: topic.id },
  })
}

// 取得聊天室訊息
export const getAdminSupportMessages = (roomId) => {
  return api.get('/platform/support/getMessages', {
    params: {
      room_id: roomId,
    },
  })
}

// 客服發送訊息
export const sendAdminSupportMessage = (data) => {
  return api.post('/platform/support/sendMessage', data)
}

// 標記已讀
// thread 有給就只標那個對話分頁
export const markAdminSupportRead = (roomId, thread) => {
  return api.post('/platform/support/markRead', {
    room_id: roomId,
    ...(thread ? { thread } : {}),
  })
}

// ======================================================
// 勞務報酬單
// ======================================================

// 取得勞報單列表
export const getAdminTaxForms = (status) => {
  return api.get('/platform/taxForms/getlist', {
    params: status
      ? {
          status,
        }
      : {},
  })
}

// 審核勞報單
export const reviewAdminTaxForm = (data) => {
  return api.post('/platform/taxForms/review', data)
}

// 取得網站流量趨勢（GA4）：range = 7d | 30d | year
export const getAdminSiteTraffic = (range = '7d') => {
  return api.get('/platform/analytics/traffic', { params: { range } })
}

// 新增管理員帳號（只有 super_admin 可以）
export const createAdminAccount = (data) => {
  return api.post('/platform/admins/create', data)
}
