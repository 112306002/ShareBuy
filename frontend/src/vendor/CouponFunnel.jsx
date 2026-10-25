import React, { useEffect, useState } from 'react'
import { Loader2, AlertCircle, X } from 'lucide-react'
import { getVendorAnalyticsFunnel } from '../api/vendor'
import { getErrorMessage } from '../errorMessage'

const RANGE_OPTIONS = [
  { value: '7daysAgo', label: '近 7 天' },
  { value: '30daysAgo', label: '近 30 天' },
  { value: '90daysAgo', label: '近 90 天' },
]

const SOURCE_TABS = [
  { value: 'coupon', label: '手動輸入優惠碼' },
  { value: 'link', label: '推廣連結' },
]

const fmtNumber = n => Number(n || 0).toLocaleString()
// 套用次數來自 GA4，GA4 讀不到時後端回傳 null，顯示「—」而不是 0
const fmtMaybe = n => (n === null || n === undefined ? '—' : fmtNumber(n))
const fmtPercent = n =>
  n === null || n === undefined ? '—' : `${(n * 100).toFixed(1)}%`

function StatCard({ label, value, hint }) {
  return (
    <div className="bg-mist border border-edge rounded-2xl p-4 sm:p-5">
      <div className="text-xs font-bold text-muted mb-2">{label}</div>
      <div className="text-2xl sm:text-3xl font-black text-ink">{value}</div>
      {hint && <div className="text-[11px] text-muted mt-1">{hint}</div>}
    </div>
  )
}

export default function CouponFunnel({ open, onClose, campaignId, campaignName }) {
  const vendorId = localStorage.getItem('vendor_id')
  const [range, setRange] = useState('30daysAgo')
  const [source, setSource] = useState('coupon')
  const [data, setData] = useState(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')

  useEffect(() => {
    if (!vendorId || !open) return
    let cancelled = false

    const load = async () => {
      setLoading(true)
      setError('')
      try {
        const response = await getVendorAnalyticsFunnel(vendorId, {
          start_date: range,
          end_date: 'today',
          campaign_id: campaignId || undefined,
        })
        if (cancelled) return
        if (response.data?.success === false) {
          throw new Error(response.data.err || '讀取失敗')
        }
        setData(response.data)
      } catch (err) {
        if (cancelled) return
        setError(
          getErrorMessage(err, '電商漏斗資料讀取失敗')
        )
      } finally {
        if (!cancelled) setLoading(false)
      }
    }

    load()
    return () => {
      cancelled = true
    }
  }, [vendorId, range, open, campaignId])

  const isLink = source === 'link'
  const view = isLink ? data?.link : data
  const summary = view?.summary
  const linkError = isLink && data && !data.link ? data.link_error : ''

  if (!open) return null

  return (
    <div className="fixed inset-0 z-[160] flex items-center justify-center p-4">
      <div
        className="absolute inset-0 bg-ink/50 backdrop-blur-sm"
        onClick={onClose}
      />
      <div className="relative w-full max-w-4xl max-h-[90vh] overflow-y-auto bg-white border border-edge rounded-[2rem] shadow-2xl p-5 sm:p-8">
      <button
        type="button"
        onClick={onClose}
        className="absolute top-4 right-4 sm:top-6 sm:right-6 p-2 text-muted hover:text-ink bg-mist hover:bg-edge rounded-full transition-colors"
      >
        <X size={18} />
      </button>
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3 mb-6 pr-12">
        <div>
          <h2 className="text-base sm:text-lg font-display font-bold text-ink">
            優惠碼流量轉換分析
          </h2>
          <p className="text-xs text-muted mt-1">
            {campaignName ? `目前檢視活動：${campaignName}` : '目前檢視：全部活動'}
            {' '}｜ 追蹤消費者使用 KOC 優惠碼後的結帳表現
          </p>
        </div>

        <select
          value={range}
          onChange={e => setRange(e.target.value)}
          className="bg-mist border border-edge rounded-xl px-4 py-2 text-sm font-bold outline-none focus:border-brand"
        >
          {RANGE_OPTIONS.map(option => (
            <option key={option.value} value={option.value}>
              {option.label}
            </option>
          ))}
        </select>
      </div>

      <div className="flex gap-2 mb-5">
        {SOURCE_TABS.map(tab => (
          <button
            key={tab.value}
            type="button"
            onClick={() => setSource(tab.value)}
            className={`px-4 py-2 rounded-xl text-xs sm:text-sm font-bold border transition-colors ${
              source === tab.value
                ? 'bg-brand text-white border-brand'
                : 'bg-mist text-muted border-edge hover:text-ink'
            }`}
          >
            {tab.label}
          </button>
        ))}
      </div>

      {loading ? (
        <div className="py-12 flex items-center justify-center text-muted gap-2">
          <Loader2 size={18} className="animate-spin" />
          <span className="text-sm font-bold">讀取中...</span>
        </div>
      ) : error || linkError ? (
        <div className="py-8 flex items-center justify-center text-brand gap-2">
          <AlertCircle size={18} />
          <span className="text-sm font-bold">{error || linkError}</span>
        </div>
      ) : (
        <>
          {!isLink && data?.ga4_error && (
            <div className="mb-4 flex items-start gap-2 rounded-xl bg-gold-soft border border-edge px-3 py-2.5 text-xs font-bold text-gold-ink">
              <AlertCircle size={14} className="shrink-0 mt-0.5" />
              <span>{data.ga4_error}。優惠碼套用次數暫時無法顯示，開始結帳與購買數字不受影響。</span>
            </div>
          )}
          <div className="grid grid-cols-2 lg:grid-cols-3 gap-3 sm:gap-4 mb-6">
            {isLink ? (
              <>
                <StatCard
                  label="連結點擊"
                  value={fmtNumber(summary.clicks)}
                  hint="點擊推廣短連結的次數（伺服器記錄）"
                />
                <StatCard
                  label="進站"
                  value={fmtNumber(summary.landings)}
                  hint="透過連結抵達商品頁的次數（GA4）"
                />
              </>
            ) : (
              <StatCard
                label="使用優惠碼人數"
                value={fmtMaybe(summary.promotion_uses)}
                hint="成功套用優惠碼的人數（同一人重複套用只算一次）"
              />
            )}
            <StatCard
              label="開始結帳人數"
              value={fmtNumber(summary.begin_checkout_users)}
              hint={`${isLink ? '點連結後 30 天內' : ''}共建立 ${fmtNumber(summary.begin_checkout_events)} 筆訂單`}
            />
            <StatCard
              label="完成購買人數"
              value={fmtNumber(summary.purchase_users)}
              hint={`${fmtNumber(summary.purchases)} 筆訂單｜營收 NT$ ${fmtNumber(summary.revenue)}`}
            />
            <StatCard
              label="結帳轉換率"
              value={fmtPercent(summary.checkout_cvr)}
              hint="完成購買人數 ÷ 開始結帳人數"
            />
            <StatCard
              label="結帳未完成率"
              value={fmtPercent(summary.abandonment_rate)}
              hint="開始結帳但沒有完成付款的人數比例"
            />
          </div>

          {view.by_code?.length > 0 && (
            <div className="overflow-x-auto">
              <table className="w-full text-left">
                <thead>
                  <tr className="border-b border-edge text-xs font-bold text-muted">
                    <th className="pb-3 pr-4">優惠碼</th>
                    {isLink ? (
                      <>
                        <th className="pb-3 px-4 text-right">連結點擊</th>
                        <th className="pb-3 px-4 text-right">進站</th>
                      </>
                    ) : (
                      <th className="pb-3 px-4 text-right">使用人數</th>
                    )}
                    <th className="pb-3 px-4 text-right">開始結帳（人）</th>
                    <th className="pb-3 px-4 text-right">完成購買（人）</th>
                    <th className="pb-3 pl-4 text-right">營收</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-edge">
                  {view.by_code.map(row => (
                    <tr key={row.code} className="text-sm">
                      <td className="py-3 pr-4 font-mono font-bold text-ink">
                        {row.code}
                      </td>
                      {isLink ? (
                        <>
                          <td className="py-3 px-4 text-right font-bold">
                            {fmtNumber(row.clicks)}
                          </td>
                          <td className="py-3 px-4 text-right font-bold">
                            {fmtNumber(row.landings)}
                          </td>
                        </>
                      ) : (
                        <td className="py-3 px-4 text-right font-bold">
                          {fmtMaybe(row.promotion_uses)}
                        </td>
                      )}
                      <td className="py-3 px-4 text-right font-bold">
                        {fmtNumber(row.begin_checkout_users)}
                      </td>
                      <td className="py-3 px-4 text-right font-bold">
                        {fmtNumber(row.purchase_users)}
                      </td>
                      <td className="py-3 pl-4 text-right font-black text-brand">
                        NT$ {fmtNumber(row.revenue)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}

          <p className="text-[11px] text-muted mt-4">
            {isLink
              ? '資料來源：Google Analytics，可能有數小時延遲；人數以裝置（瀏覽器）計算。連結點擊由伺服器記錄、不受廣告攔截器影響，通常會比 GA4 的進站數多。'
              : '開始結帳、完成購買與營收來自平台訂單資料（即時，人數以會員帳號計算，同一人重新結帳只算一次）；優惠碼套用次數來自 Google Analytics，可能有數小時延遲。'}
          </p>
        </>
      )}
      </div>
    </div>
  )
}
