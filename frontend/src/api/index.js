// frontend/src/api/index.js
import axios from 'axios'
import { attachAxiosAuth } from '../authSession'

const api = axios.create({
  baseURL: import.meta.env.VITE_API_URL || 'http://127.0.0.1:8000/api',
  headers: {
    'Content-Type': 'application/json',
  }
})

// 依網址帶上廠商／平台管理員／消費者的登入 token，登入過期時導回登入頁（見 authSession.js）
attachAxiosAuth(api)

export default api
