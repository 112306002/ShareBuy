// 廠商登入狀態：vendor_id 給畫面用，vendor_token 給後端驗證身分用。
// token 由 authSession.js 依網址自動帶上；這裡只是廠商頁面常用的幾個捷徑。
import { clearSession, getToken, handleUnauthorized, setToken } from './authSession'

export const getVendorToken = () => getToken('vendor')

export const saveVendorSession = (vendorId, token) => {
  localStorage.setItem('vendor_id', vendorId)
  setToken('vendor', token)
}

export const updateVendorToken = (token) => setToken('vendor', token)

export const clearVendorSession = () => clearSession('vendor')

export const vendorAuthHeaders = () => {
  const token = getVendorToken()
  return token ? { Authorization: `Bearer ${token}` } : {}
}

export const handleVendorUnauthorized = () => handleUnauthorized('vendor')

// 給 fetch 用：回應是「要重新登入」時處理掉並回傳 true
export const checkVendorUnauthorized = (res, data) => {
  if (res.status === 401 && data?.login_required) {
    handleVendorUnauthorized()
    return true
  }
  return false
}
