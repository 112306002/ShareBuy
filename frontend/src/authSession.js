// 三種登入身分（廠商／平台管理員／消費者與 KOC）的 token 管理。
// 後端每個需要登入的 API 都會檢查 Authorization: Bearer <token>（見 backend/api/auth_tokens.py），
// 這裡依網址自動帶上對應身分的 token，所以各頁面的 fetch／axios 不用一個一個改。
import { API_BASE_URL } from './config'

export const ROLES = {
  vendor: {
    tokenKey: 'vendor_token',
    storageKeys: ['vendor_id', 'vendor_token'],
    loginPath: '/vendor-login',
  },
  admin: {
    tokenKey: 'admin_token',
    storageKeys: ['admin_token', 'admin_email', 'admin_id', 'admin_role', 'admin_name'],
    loginPath: '/admin-login',
  },
  user: {
    tokenKey: 'token',
    storageKeys: ['token', 'userId', 'role'],
    loginPath: '/login',
  },
}

const safeGet = (key) => {
  try { return localStorage.getItem(key) } catch { return null }
}

export const getToken = (role) => safeGet(ROLES[role].tokenKey)

export const setToken = (role, token) => {
  if (token) localStorage.setItem(ROLES[role].tokenKey, token)
}

export const clearSession = (role) => {
  ROLES[role].storageKeys.forEach(key => localStorage.removeItem(key))
}

// 從網址判斷這個 API 屬於哪種身分；跟後端 auth_tokens.RULES 對應
const API_ORIGINS = [API_BASE_URL, import.meta.env.VITE_API_URL].filter(Boolean).map(base => {
  try { return new URL(base, window.location.origin).origin } catch { return null }
}).filter(Boolean)

const apiPath = (url) => {
  let parsed
  try { parsed = new URL(url, window.location.origin) } catch { return null }
  if (parsed.origin !== window.location.origin && !API_ORIGINS.includes(parsed.origin)) return null
  return { path: parsed.pathname.replace(/^\/+/, '').replace(/^api\//, ''), search: parsed.searchParams }
}

const bodyHasField = (body, field) => {
  if (!body) return false
  if (typeof body === 'string') {
    try { return Boolean(JSON.parse(body)?.[field]) } catch { return false }
  }
  if (body instanceof FormData) return Boolean(body.get(field))
  return Boolean(body[field])
}

export const roleForRequest = (url, body) => {
  const info = apiPath(url)
  if (!info) return null
  const { path, search } = info
  if (path.startsWith('vendor/')) return 'vendor'
  if (path.startsWith('platform/')) return 'admin'
  if (/^(consumer|koc|user|payments)\//.test(path)) return 'user'
  if (path.startsWith('notifications/')) {
    return search.get('vendor_id') || bodyHasField(body, 'vendor_id') ? 'vendor' : 'user'
  }
  return null
}

// 後端回 401 + login_required：token 過期或失效（例如在別台改了密碼），清掉該身分的登入狀態並導回登入頁
export const handleUnauthorized = (role) => {
  if (!ROLES[role]) return
  clearSession(role)
  const { loginPath } = ROLES[role]
  if (window.location.pathname !== loginPath) window.location.assign(loginPath)
}

const handleUnauthorizedResponse = async (response) => {
  if (response.status !== 401) return
  try {
    const data = await response.clone().json()
    if (data?.login_required) handleUnauthorized(data.login_role)
  } catch {
    // 不是 JSON 的 401（不是我們的登入檢查），交給呼叫端處理
  }
}

// 全域包一層 fetch：依網址帶上 token，並處理登入過期
export const installAuthFetch = () => {
  if (window.__authFetchInstalled) return
  window.__authFetchInstalled = true
  const originalFetch = window.fetch.bind(window)

  window.fetch = async (input, init = {}) => {
    const url = typeof input === 'string' ? input : input?.url
    const role = url ? roleForRequest(url, init.body) : null
    const token = role ? getToken(role) : null
    if (token) {
      // 一律用目前存的 token：頁面自己帶的可能是舊的或 "Bearer null"
      const headers = new Headers(init.headers || (typeof input !== 'string' ? input.headers : undefined))
      headers.set('Authorization', `Bearer ${token}`)
      init = { ...init, headers }
    }
    const response = await originalFetch(input, init)
    handleUnauthorizedResponse(response)
    return response
  }
}

// 給 axios（api/index.js）用
export const attachAxiosAuth = (api) => {
  api.interceptors.request.use((config) => {
    const url = (config.baseURL || '').replace(/\/+$/, '') + '/' + (config.url || '').replace(/^\/+/, '')
    const body = config.data || config.params
    const role = roleForRequest(url, { ...(config.params || {}), ...(typeof body === 'object' && !(body instanceof FormData) ? body : {}) })
    const token = role ? getToken(role) : null
    if (token) config.headers.Authorization = `Bearer ${token}`
    return config
  })
  api.interceptors.response.use(
    response => response,
    (error) => {
      const data = error.response?.data
      if (error.response?.status === 401 && data?.login_required) handleUnauthorized(data.login_role)
      return Promise.reject(error)
    }
  )
}
