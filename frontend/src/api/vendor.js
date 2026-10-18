import api from './index'

// ======================================================
// 廠商帳號
// ======================================================

// 廠商註冊
export const registerVendor = (data) => {
  return api.post('/vendor/auth/register', data)
}

// 廠商登入
export const loginVendor = (data) => {
  return api.post('/vendor/auth/login', data)
}

// 廠商後台「登入與安全性」：登入記錄、上次更新密碼時間
export const getVendorLoginHistory = (vendorId) => {
  return api.get('/vendor/auth/loginHistory', { params: { vendor_id: vendorId } })
}

// 廠商後台更新密碼（要帶目前密碼）
export const changeVendorPassword = (data) => {
  return api.post('/vendor/auth/changePassword', data)
}

// 廠商忘記密碼：寄驗證碼到信箱
export const forgotVendorPassword = (data) => {
  return api.post('/vendor/auth/password/forgot', data)
}

// 廠商忘記密碼：憑驗證碼重設密碼
export const resetVendorPassword = (data) => {
  return api.post('/vendor/auth/password/reset', data)
}

// 廠商註冊信箱驗證
export const verifyVendorEmail = (data) => {
  return api.post('/vendor/auth/verifyEmail', data)
}

// 重新寄送廠商註冊驗證碼
export const resendVendorVerification = (data) => {
  return api.post('/vendor/auth/resendVerification', data)
}

// ======================================================
// 廠商個人資料
// ======================================================

export const getVendorProfile = (vendorId) => {
  return api.get('/vendor/profile/get', {
    params: {
      vendor_id: vendorId,
    },
  })
}

export const updateVendorProfile = (data) => {
  return api.post('/vendor/profile/update', data)
}

// ======================================================
// 商品
// ======================================================

export const getVendorProducts = (vendorId, status) => {
  return api.get('/vendor/product/getlist', {
    params: {
      vendor_id: vendorId,
      status,
    },
  })
}

export const createVendorProduct = (data) => {
  return api.post('/vendor/product/create', data)
}

export const updateVendorProduct = (data) => {
  return api.post('/vendor/product/update', data)
}

export const deleteVendorProduct = (data) => {
  return api.post('/vendor/product/delete', data)
}

export const updateVendorProductStatus = (data) => {
  return api.post('/vendor/product/updateStatus', data)
}

// ======================================================
// 組合商品（例：A 商品 x2 + B 商品 x1）
// 上架 / 下架沿用 updateVendorProductStatus（組合本身也是一筆商品）
// ======================================================

export const getVendorBundles = (vendorId, status) => {
  return api.get('/vendor/bundle/getlist', {
    params: {
      vendor_id: vendorId,
      status,
    },
  })
}

export const createVendorBundle = (data) => {
  return api.post('/vendor/bundle/create', data)
}

export const updateVendorBundle = (data) => {
  return api.post('/vendor/bundle/update', data)
}

export const deleteVendorBundle = (data) => {
  return api.post('/vendor/bundle/delete', data)
}

// ======================================================
// 活動 / Campaign
// ======================================================

export const getVendorCampaigns = (vendorId, status) => {
  return api.get('/vendor/campaign/getlist', {
    params: {
      vendor_id: vendorId,
      status,
    },
  })
}

export const createVendorCampaign = (data) => {
  return api.post('/vendor/campaign/create', data)
}

export const updateVendorCampaign = (data) => {
  return api.post('/vendor/campaign/update', data)
}

export const deleteVendorCampaign = (data) => {
  return api.post('/vendor/campaign/delete', data)
}

// ======================================================
// KOC 報名
// ======================================================

export const getVendorApplications = (
  vendorId,
  campaignId = '',
  applicationStatus = ''
) => {
  const params = {
    vendor_id: vendorId,
  }

  if (campaignId) {
    params.campaign_id = campaignId
  }

  if (applicationStatus) {
    params.status = applicationStatus
  }

  return api.get('/vendor/application/getlist', {
    params,
  })
}

export const reviewVendorApplication = (data) => {
  return api.post('/vendor/application/review', data)
}

// ======================================================
// 訂單
// ======================================================

export const getVendorOrders = (vendorId) => {
  return api.get('/vendor/order/getlist', {
    params: {
      vendor_id: vendorId,
    },
  })
}

export const getVendorOrderDetail = (
  vendorId,
  orderId
) => {
  return api.get('/vendor/order/getDetail', {
    params: {
      vendor_id: vendorId,
      order_id: orderId,
    },
  })
}

export const updateVendorShipping = (data) => {
  return api.post('/vendor/order/updateShipping', data)
}

export const createVendorLogistics = (data) => {
  return api.post('/vendor/order/createLogistics', data)
}

export const respondVendorCancelRequest = (data) => {
  return api.post('/vendor/order/respondCancelRequest', data)
}

export const queryVendorLogistics = (data) => {
  return api.post('/vendor/order/queryLogistics', data)
}

// ======================================================
// 退貨退款
// ======================================================

export const getVendorReturns = (
  vendorId,
  status = ''
) => {
  const params = {
    vendor_id: vendorId,
  }

  if (status) {
    params.status = status
  }

  return api.get('/vendor/return/getlist', {
    params,
  })
}

// 退貨由平台處理：廠商只要確認收到退貨（宅配寄回倉庫／7-ELEVEN 退貨門市取件）並回報商品狀況
// data: { vendor_id, return_id, condition: 'ok' | 'problem', note, photo_urls?: string[]（最多 5 張） }
export const confirmVendorReturnReceived = (data) => {
  return api.post('/vendor/return/confirmReceived', data)
}

export const uploadVendorImage = (formData) => {
  return api.post('/vendor/product/upload-image', formData, {
    headers: {
      'Content-Type': 'multipart/form-data',
    },
  })
}

// ======================================================
// 優惠碼
// ======================================================

export const getVendorCouponUsage = (
  vendorId,
  campaignId,
  status
) => {
  return api.get('/vendor/coupon/getUsageList', {
    params: {
      vendor_id: vendorId,
      campaign_id: campaignId,
      status,
    },
  })
}

export const updateVendorCouponStatus = (data) => {
  return api.post('/vendor/coupon/updateStatus', data)
}

// ======================================================
// 聊天室
// ======================================================

export const createVendorChatroom = (data) => {
  return api.post('/vendor/chatroom/create', data)
}

export const getVendorChatrooms = (vendorId) => {
  return api.get('/vendor/chatroom/getlist', {
    params: {
      vendor_id: vendorId,
    },
  })
}

export const getVendorChatMessages = (
  vendorId,
  roomId
) => {
  return api.get('/vendor/chatroom/getMessages', {
    params: {
      vendor_id: vendorId,
      room_id: roomId,
    },
  })
}

export const sendVendorChatMessage = (data) => {
  return api.post('/vendor/chatroom/sendMessage', data)
}

export const markVendorChatroomRead = (data) => {
  return api.post('/vendor/chatroom/markRead', data)
}

// ======================================================
// 客服
// ======================================================

export const getOrCreateVendorSupportRoom = (
  vendorId
) => {
  return api.post('/vendor/support/getOrCreateRoom', {
    vendor_id: vendorId,
  })
}

export const getVendorSupportMessages = (vendorId) => {
  return api.get('/vendor/support/getMessages', {
    params: {
      vendor_id: vendorId,
    },
  })
}

export const sendVendorSupportMessage = (data) => {
  return api.post('/vendor/support/sendMessage', data)
}

export const getVendorSupportUnreadCount = (
  vendorId
) => {
  return api.get('/vendor/support/unreadCount', {
    params: {
      vendor_id: vendorId,
    },
  })
}

// ======================================================
// 訂單聊天室
// ======================================================

export const getVendorOrderChatMessages = (
  orderId,
  vendorId
) => {
  return api.get('/vendor/orderChat/getMessages', {
    params: {
      order_id: orderId,
      vendor_id: vendorId,
    },
  })
}

export const sendVendorOrderChatMessage = (data) => {
  return api.post('/vendor/orderChat/sendMessage', data)
}

// 廠商所有有訊息的訂單聊天（統一聊天室「訂單訊息」分頁、訂單列表未讀紅點）
export const getVendorOrderChatList = (vendorId) => {
  return api.get('/vendor/orderChat/list', { params: { vendor_id: vendorId } })
}

// ======================================================
// 商品詢問（不用下單的消費者 ↔ 廠商對話）
// ======================================================

export const getVendorInquiryList = (vendorId) => {
  return api.get('/vendor/inquiry/list', { params: { vendor_id: vendorId } })
}

export const getVendorInquiryMessages = (vendorId, roomId) => {
  return api.get('/vendor/inquiry/getMessages', {
    params: { vendor_id: vendorId, room_id: roomId }
  })
}

export const sendVendorInquiryMessage = (data) => {
  return api.post('/vendor/inquiry/sendMessage', data)
}

// ======================================================
// 成效分析
// ======================================================

export const getVendorAnalyticsOverview = (
  vendorId
) => {
  return api.get('/vendor/analytics/overview', {
    params: {
      vendor_id: vendorId,
    },
  })
}

export const getVendorProductPerformance = (
  vendorId,
  campaignId,
  startDate,
  endDate
) => {
  return api.get('/vendor/analytics/productPerformance', {
    params: {
      vendor_id: vendorId,
      campaign_id: campaignId,
      start_date: startDate,
      end_date: endDate,
    },
  })
}

// KOC 優惠碼電商漏斗（資料來源：GA4）
export const getVendorAnalyticsFunnel = (
  vendorId,
  params = {}
) => {
  return api.get('/vendor/analytics/funnel', {
    params: {
      vendor_id: vendorId,
      ...params,
    },
  })
}

// ======================================================
// Vendor 貨款月結：ShareBuy → Vendor
// ======================================================

// 貨款總覽
export const getVendorReceivableOverview = (
  vendorId
) => {
  return api.get('/vendor/receivable/overview', {
    params: {
      vendor_id: vendorId,
    },
  })
}

// 貨款月結單 + 尚未納入月結的訂單明細
export const getVendorReceivables = (
  vendorId
) => {
  return api.get('/vendor/receivable/list', {
    params: {
      vendor_id: vendorId,
    },
  })
}

// ======================================================
// 舊名稱相容
// ======================================================

// 貨款已改為平台主動月結
export const requestVendorPayout = (data) => {
  return api.post('/vendor/finance/requestPayout', data)
}

// 審核接案申請時查看 KOC 的過往接案紀錄（違規次數、成效、每次任務結果）
export const getVendorKocHistory = (vendorId, kocId) => {
  return api.get('/vendor/koc/history', { params: { vendor_id: vendorId, koc_id: kocId } })
}

// ======================================================
// 報表（銷售／訂單／結算）、CSV 匯出、出貨回填
// ======================================================

// 報表：銷售／訂單／結算一次回來
export const getVendorReportSummary = (vendorId, { startDate, endDate } = {}) => {
  return api.get('/vendor/report/summary', {
    params: {
      vendor_id: vendorId,
      start_date: startDate || undefined,
      end_date: endDate || undefined,
    },
  })
}

// 出貨回填：shippingStatus 可省略（只存單號、不改狀態）
export const fillVendorShipment = ({
  vendorId,
  orderId,
  shippingStatus,
  shippingCarrier,
  trackingNumber,
}) => {
  const data = { vendor_id: vendorId, order_id: orderId }
  if (shippingStatus) data.shipping_status = shippingStatus
  if (shippingCarrier !== undefined) data.shipping_carrier = shippingCarrier
  if (trackingNumber !== undefined) data.tracking_number = trackingNumber
  return api.post('/vendor/order/updateShipping', data)
}

// CSV 匯出並直接觸發下載。type：sales_daily / sales_products / orders / settlement
export const downloadVendorReportCsv = async (
  vendorId,
  type,
  { startDate, endDate, shippingStatus } = {}
) => {
  let response
  try {
    response = await api.get('/vendor/report/export', {
      params: {
        vendor_id: vendorId,
        type,
        start_date: startDate || undefined,
        end_date: endDate || undefined,
        shipping_status: shippingStatus || undefined,
      },
      responseType: 'blob',
    })
  } catch (error) {
    // responseType 是 blob 時，後端回的 {success, err} 也會變成 Blob，
    // 轉回 JSON，getErrorMessage 才讀得到 err
    const blob = error?.response?.data
    if (blob instanceof Blob) {
      try {
        error.response.data = JSON.parse(await blob.text())
      } catch {
        // 不是 JSON（例如 500 的 HTML 頁），交給 getErrorMessage 用預設訊息
      }
    }
    throw error
  }

  const disposition = response.headers?.['content-disposition'] || ''
  const match = disposition.match(/filename="?([^";]+)"?/)
  const dateSuffix = [startDate, endDate].filter(Boolean).join('_').replaceAll('-', '')
  const filename = match
    ? match[1]
    : `${type}${dateSuffix ? `_${dateSuffix}` : ''}.csv`

  const url = URL.createObjectURL(response.data)
  const link = document.createElement('a')
  link.href = url
  link.download = filename
  document.body.appendChild(link)
  link.click()
  link.remove()
  setTimeout(() => URL.revokeObjectURL(url), 1000)
  return filename
}

// 給日期輸入框用：本地日期 YYYY-MM-DD
export const toDateInputValue = (date) => {
  const y = date.getFullYear()
  const m = String(date.getMonth() + 1).padStart(2, '0')
  const d = String(date.getDate()).padStart(2, '0')
  return `${y}-${m}-${d}`
}
// ======================================================
// ERP 串接：API 金鑰（完整金鑰只在建立時回傳一次）
// ======================================================

export const getVendorApiKeys = (vendorId) => {
  return api.get('/vendor/apiKey/list', { params: { vendor_id: vendorId } })
}

export const createVendorApiKey = (data) => {
  return api.post('/vendor/apiKey/create', data)
}

export const revokeVendorApiKey = (data) => {
  return api.post('/vendor/apiKey/revoke', data)
}
