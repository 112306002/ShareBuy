// Gemini API 中繼站：把 ad-checker 的請求從美國轉送給 Gemini。
//
// 為什麼需要：ad-checker 部署在 Render 新加坡，Google 會以「User location is not supported」
// 拒絕從那裡送出的 Gemini API 請求（付費專案也一樣）。中繼站部署在 Vercel 美國區，
// 請求改從美國送出就能使用。
//
// 驗證方式：ad-checker 把 RELAY_SECRET 當成 API 金鑰送來（x-goog-api-key header 或 ?key=），
// 中繼站比對正確後，換成真正的 GEMINI_API_KEY 再轉給 Google。真正的金鑰只放在 Vercel。
// 只轉送 Gemini API 的路徑（v1beta/、v1/ 開頭），其他一律拒絕，不能被拿來當開放式代理。
import { timingSafeEqual } from 'node:crypto'

const GEMINI_ORIGIN = 'https://generativelanguage.googleapis.com'
const ALLOWED_PATH = /^v1(beta)?\/[A-Za-z0-9._\-/:]+$/
// 只轉這些 header 給 Google，其餘（含 Vercel、Cloudflare 自己加的）都不帶
const FORWARD_HEADERS = ['content-type', 'accept', 'x-goog-api-client', 'x-goog-request-params']

function secretMatches(given) {
  const expected = process.env.RELAY_SECRET || ''
  if (!expected || !given) return false
  const a = Buffer.from(given)
  const b = Buffer.from(expected)
  return a.length === b.length && timingSafeEqual(a, b)
}

function jsonError(status, message) {
  return new Response(JSON.stringify({ error: { code: status, message } }), {
    status,
    headers: { 'content-type': 'application/json' },
  })
}

async function relay(request) {
  const url = new URL(request.url)
  const path = (url.searchParams.get('path') || '').replace(/^\/+/, '')
  const givenSecret = request.headers.get('x-goog-api-key') || url.searchParams.get('key')

  if (!secretMatches(givenSecret)) return jsonError(401, 'relay: invalid secret')
  if (!ALLOWED_PATH.test(path) || path.includes('..')) return jsonError(404, 'relay: path not allowed')
  if (!process.env.GEMINI_API_KEY) return jsonError(500, 'relay: GEMINI_API_KEY is not set')

  // 原本的查詢參數照帶（例如 $alt=json），但拿掉我們自己的 path、key
  const target = new URL(`${GEMINI_ORIGIN}/${path}`)
  for (const [name, value] of url.searchParams) {
    if (name !== 'path' && name !== 'key') target.searchParams.append(name, value)
  }

  const headers = new Headers({ 'x-goog-api-key': process.env.GEMINI_API_KEY })
  for (const name of FORWARD_HEADERS) {
    const value = request.headers.get(name)
    if (value) headers.set(name, value)
  }

  const upstream = await fetch(target, {
    method: request.method,
    headers,
    body: request.method === 'GET' ? undefined : await request.arrayBuffer(),
  })

  return new Response(upstream.body, {
    status: upstream.status,
    headers: { 'content-type': upstream.headers.get('content-type') || 'application/json' },
  })
}

export const GET = relay
export const POST = relay
