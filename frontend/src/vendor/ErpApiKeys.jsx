import React, { useCallback, useEffect, useState } from 'react'
import { AlertCircle, BookOpen, Copy, ExternalLink, KeyRound, Loader2, Plus } from 'lucide-react'
import { API_BASE_URL } from '../config'
import { createVendorApiKey, getVendorApiKeys, revokeVendorApiKey } from '../api/vendor'
import { useToast } from './components/ui/Toast'
import { useConfirm } from './components/ui/ConfirmDialog'
import { getErrorMessage } from '../errorMessage'

// ======================================================
// ERP 串接金鑰（設定頁）
//
// 廠商的 ERP 用這把金鑰呼叫 /api/erp/v1/orders 讀訂單（見 backend/api/erp_api.py）。
// 完整金鑰只在產生當下顯示一次，之後列表只看得到開頭幾碼。
// ======================================================

const dateText = value => (value ? new Date(value).toLocaleString('zh-TW', {
  year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit',
}) : '—')

export default function ErpApiKeys({ vendorId }) {
  const { toast } = useToast()
  const confirm = useConfirm()
  const [keys, setKeys] = useState([])
  const [loading, setLoading] = useState(true)
  const [name, setName] = useState('')
  const [creating, setCreating] = useState(false)
  const [newKey, setNewKey] = useState('')
  const [error, setError] = useState('')

  const ordersUrl = `${API_BASE_URL}/api/erp/v1/orders`

  const load = useCallback(async () => {
    try {
      setLoading(true)
      const response = await getVendorApiKeys(vendorId)
      setKeys(response.data.keys || [])
      setError('')
    } catch (err) {
      setError(getErrorMessage(err, 'API 金鑰載入失敗'))
    } finally {
      setLoading(false)
    }
  }, [vendorId])

  useEffect(() => {
    if (vendorId) load()
  }, [vendorId, load])

  const handleCreate = async () => {
    try {
      setCreating(true)
      const response = await createVendorApiKey({ vendor_id: vendorId, name: name.trim() || 'ERP' })
      setNewKey(response.data.api_key)
      setName('')
      await load()
    } catch (err) {
      toast.error(getErrorMessage(err, '產生金鑰失敗'))
    } finally {
      setCreating(false)
    }
  }

  const handleRevoke = async key => {
    const ok = await confirm({
      title: `撤銷金鑰「${key.name}」？`,
      description: '撤銷後使用這把金鑰的 ERP 會立刻無法讀取訂單，而且不能復原。',
      confirmText: '撤銷',
      danger: true,
    })
    if (!ok) return
    try {
      await revokeVendorApiKey({ vendor_id: vendorId, key_id: key.key_id })
      toast.success('金鑰已撤銷')
      await load()
    } catch (err) {
      toast.error(getErrorMessage(err, '撤銷金鑰失敗'))
    }
  }

  const copy = async text => {
    try {
      await navigator.clipboard.writeText(text)
      toast.success('已複製')
    } catch {
      toast.error('無法複製，請手動選取')
    }
  }

  const activeKeys = keys.filter(key => key.is_active)

  return (
    <div className="bg-white rounded-[1.5rem] sm:rounded-[2rem] border border-edge shadow-sm p-5 sm:p-8 md:p-10 space-y-6 sm:space-y-8">
      <div className="flex flex-col gap-1 border-b border-edge/60 pb-3 sm:pb-4">
        <h2 className="text-base sm:text-lg font-bold text-ink flex items-center gap-2">
          <KeyRound size={18} className="sm:w-5 sm:h-5 text-brand" />
          ERP 串接
        </h2>
        <p className="text-[10px] sm:text-xs font-bold text-muted ml-6 sm:ml-7">
          提供貴公司 ERP 系統自動讀取 ShareBuy 出貨訂單資訊，涵蓋收件資料、商品明細、進貨成本及退貨狀態
        </p>
      </div>

      {newKey && (
        <div className="rounded-2xl border border-[#E8D9B5] bg-[#FFF8E7] p-4 sm:p-5 space-y-3">
          <div className="flex items-start gap-2 text-xs sm:text-sm font-bold text-[#7A5A1E]">
            <AlertCircle size={16} className="shrink-0 mt-0.5" />
            這是唯一一次看到完整金鑰，請立刻複製並交給 ERP 工程師保存。關掉之後就看不到了。
          </div>
          <div className="flex flex-col sm:flex-row gap-2">
            <code className="flex-1 min-w-0 break-all rounded-xl bg-white border border-edge px-3 py-2.5 text-xs font-mono text-ink">{newKey}</code>
            <button
              type="button"
              onClick={() => copy(newKey)}
              className="inline-flex items-center justify-center gap-1.5 rounded-xl bg-brand hover:bg-brand-dark px-4 py-2.5 text-xs font-bold text-white transition-colors"
            >
              <Copy size={14} /> 複製
            </button>
          </div>
          <button type="button" onClick={() => setNewKey('')} className="text-xs font-bold text-muted hover:text-ink">
            我已經保存好了
          </button>
        </div>
      )}

      <div className="flex flex-col sm:flex-row gap-2">
        <input
          value={name}
          onChange={event => setName(event.target.value.slice(0, 50))}
          placeholder="金鑰名稱，例如：正式 ERP"
          className="flex-1 bg-mist border border-edge rounded-xl sm:rounded-2xl px-4 py-3 text-sm outline-none focus:border-brand focus:bg-white"
        />
        <button
          type="button"
          onClick={handleCreate}
          disabled={creating || activeKeys.length >= 5}
          className="inline-flex items-center justify-center gap-1.5 rounded-xl sm:rounded-2xl bg-brand px-5 py-3 text-sm font-bold text-white hover:bg-brand-dark disabled:opacity-50"
        >
          {creating ? <Loader2 size={15} className="animate-spin" /> : <Plus size={15} />}
          產生金鑰
        </button>
      </div>

      {loading ? (
        <div className="py-6 text-center text-sm font-bold text-muted">
          <Loader2 size={16} className="inline animate-spin mr-2" />載入中...
        </div>
      ) : error ? (
        <div className="text-sm font-bold text-red-600">{error}</div>
      ) : keys.length === 0 ? (
        <div className="text-sm font-bold text-muted">還沒有任何金鑰</div>
      ) : (
        <div className="rounded-2xl border border-edge divide-y divide-edge">
          {keys.map(key => (
            <div key={key.key_id} className="flex flex-col sm:flex-row sm:items-center gap-2 sm:gap-4 px-4 py-3">
              <div className="flex-1 min-w-0">
                <div className="text-sm font-bold text-ink">
                  {key.name}
                  <span className="ml-2 font-mono text-xs text-muted">{key.prefix}…</span>
                </div>
                <div className="text-[11px] text-muted">
                  建立 {dateText(key.created_at)}・最後使用 {dateText(key.last_used_at)}
                </div>
              </div>
              {key.is_active ? (
                <button
                  type="button"
                  onClick={() => handleRevoke(key)}
                  className="self-start sm:self-auto rounded-full border border-red-200 px-3.5 py-1.5 text-xs font-bold text-red-600 hover:bg-red-50"
                >
                  撤銷
                </button>
              ) : (
                <span className="self-start sm:self-auto text-xs font-bold text-muted">已撤銷 {dateText(key.revoked_at)}</span>
              )}
            </div>
          ))}
        </div>
      )}

      <div className="rounded-2xl border border-edge bg-mist p-4 sm:p-5 space-y-3">
        <div className="text-xs sm:text-sm font-bold text-ink">給 ERP 工程師</div>
        <div className="space-y-1.5">
          <div className="text-[10px] sm:text-[11px] font-bold tracking-wider text-muted">API 網址</div>
          <div className="flex items-center gap-2 rounded-xl border border-edge bg-white p-1.5 pl-3">
            <code className="min-w-0 flex-1 truncate font-mono text-xs text-ink" title={ordersUrl}>{ordersUrl}</code>
            <button
              type="button"
              onClick={() => copy(ordersUrl)}
              className="inline-flex shrink-0 items-center gap-1 rounded-lg bg-brand px-3 py-1.5 text-[11px] font-bold text-white hover:bg-brand-dark"
            >
              <Copy size={12} /> 複製
            </button>
          </div>
        </div>
        <p className="text-[11px] sm:text-xs leading-relaxed text-muted">
          把金鑰和網址交給工程師，呼叫時在標頭帶 <code className="font-mono text-ink">Authorization: Bearer &lt;金鑰&gt;</code>。
          完整的參數、欄位與同步方式請看說明文件。
        </p>
        <a
          href="/developers/erp"
          target="_blank"
          rel="noreferrer"
          className="inline-flex items-center gap-1.5 rounded-xl border border-brand/30 bg-white px-4 py-2 text-xs sm:text-sm font-bold text-brand hover:bg-brand-soft transition-colors"
        >
          <BookOpen size={15} /> 查看 API 說明文件
          <ExternalLink size={13} />
        </a>
      </div>
    </div>
  )
}
