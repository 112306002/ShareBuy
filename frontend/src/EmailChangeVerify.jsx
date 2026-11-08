import { useState } from 'react'

// 變更 Email 時，驗證碼寄到新信箱，輸入正確後才真的變更。
// onConfirm(code) 呼叫各身分的確認 API，失敗時丟出錯誤訊息
export default function EmailChangeVerify({ pendingEmail, onConfirm, onCancel }) {
  const [code, setCode] = useState('')
  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState('')

  const handleConfirm = async () => {
    setSubmitting(true)
    setError('')
    try {
      await onConfirm(code.trim())
    } catch (err) {
      setError(err.message || '驗證失敗，請稍後再試')
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <div className="rounded-xl border border-brand/30 bg-brand-soft p-4 space-y-3 text-xs sm:text-sm">
      <div className="font-bold text-ink">請驗證新的 Email</div>
      <p className="text-muted">
        驗證碼已寄到 <span className="font-bold text-ink break-all">{pendingEmail}</span>，10 分鐘內有效。
        輸入後 Email 才會變更，其他裝置也會被登出。
      </p>
      <div className="flex flex-col sm:flex-row gap-2">
        <input
          type="text"
          inputMode="numeric"
          autoComplete="one-time-code"
          maxLength={6}
          value={code}
          onChange={event => setCode(event.target.value.replace(/\D/g, ''))}
          placeholder="6 位數驗證碼"
          className="flex-1 rounded-xl border border-edge bg-white px-4 py-2.5 outline-none focus:border-brand"
        />
        <button
          type="button"
          onClick={handleConfirm}
          disabled={submitting || code.trim().length !== 6}
          className="rounded-xl bg-brand px-5 py-2.5 font-bold text-white disabled:opacity-50"
        >
          {submitting ? '驗證中...' : '確認變更'}
        </button>
        {onCancel && (
          <button type="button" onClick={onCancel} className="rounded-xl border border-edge bg-white px-4 py-2.5 font-bold text-muted">
            先不要
          </button>
        )}
      </div>
      {error && <p className="font-bold text-[#D93025]">{error}</p>}
      <p className="text-[11px] text-muted">沒收到信？確認信箱有沒有打錯，再重新儲存一次就會寄出新的驗證碼。</p>
    </div>
  )
}
