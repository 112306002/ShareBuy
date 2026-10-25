import { createRoot } from 'react-dom/client'
import { BrowserRouter } from 'react-router-dom'
import './index.css'
import App from './App.jsx'
import { installAuthFetch } from './authSession'
import { ToastProvider } from './vendor/components/ui/Toast'
import { ConfirmProvider } from './vendor/components/ui/ConfirmDialog'

// 所有 API 請求依網址自動帶上登入 token（廠商／平台管理員／消費者），見 authSession.js
installAuthFetch()

// GTM/GA4 只做行銷維度（流量來源、裝置、地區）的輔助呈現，戰報上的
// 點擊數/EPC 一律以後端 CouponNew.click_count 為準，兩套資料源不要混用
// ——沒設定 VITE_GTM_ID 時完全不動 DOM，本地開發預設是 no-op。
const gtmId = import.meta.env.VITE_GTM_ID
if (gtmId) {
  window.dataLayer = window.dataLayer || []
  window.dataLayer.push({ 'gtm.start': Date.now(), event: 'gtm.js' })
  const script = document.createElement('script')
  script.async = true
  script.src = `https://www.googletagmanager.com/gtm.js?id=${gtmId}`
  document.head.appendChild(script)
}

createRoot(document.getElementById('root')).render(
  <BrowserRouter>
    {/* 全站共用的提示訊息與確認彈窗（取代瀏覽器內建的 alert／confirm） */}
    <ToastProvider>
      <ConfirmProvider>
        <App />
      </ConfirmProvider>
    </ToastProvider>
  </BrowserRouter>,
)
