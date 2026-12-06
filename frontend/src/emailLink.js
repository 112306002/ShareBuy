// 驗證碼信件裡的連結（後端 api/emails.py 的 email_link 產生）：打開頁面就直接跳到輸入驗證碼那一步。
//   /login#verify=信箱            註冊驗證（廠商 /vendor-login）
//   /login#reset=信箱             忘記密碼（廠商 /vendor-login、管理員 /admin-login）
//   /profile#email-change=新信箱  變更 Email（廠商 /vendor/settings）
// 信箱放在 # 後面：不會送到伺服器，GA 記錄的網址也不含這段。

export function readEmailFromLink(action) {
  const prefix = `#${action}=`
  if (!window.location.hash.startsWith(prefix)) return ''
  try {
    return decodeURIComponent(window.location.hash.slice(prefix.length)).trim()
  } catch {
    return ''
  }
}

// 讀完就把 # 這段從網址拿掉：重新整理不會再跳一次，信箱也不會留在網址列
export function clearEmailLink() {
  if (/^#(verify|reset|email-change)=/.test(window.location.hash)) {
    window.history.replaceState(window.history.state, '', window.location.pathname + window.location.search)
  }
}
