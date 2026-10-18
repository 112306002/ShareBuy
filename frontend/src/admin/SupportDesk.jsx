import React, { useCallback, useEffect, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { AlertTriangle, ArrowRight, Banknote, FileWarning, Headset, Loader2, PackageCheck, RefreshCw } from 'lucide-react'
import { getSupportDashboard } from '../api/platform'
import { getErrorMessage } from '../errorMessage'

// ======================================================
// 客服工作台：平台客服首頁最上方的待辦清單，點卡片直接到對應頁面處理。
// ======================================================

const SECTIONS = [
  { key: 'problem_reports', title: '廠商回報商品有問題', hint: '看說明與照片，判斷退款或不予退款', icon: AlertTriangle, path: '/admin/returns?tab=problem' },
  { key: 'awaiting_refund', title: '待確認退款', hint: '已收到退貨、等客服確認退款', icon: PackageCheck, path: '/admin/returns' },
  { key: 'manual_refund', title: '待人工退款', hint: '要到綠界後台退刷，再回填單號', icon: Banknote, path: '/admin/returns' },
  { key: 'logistics_errors', title: '逆物流異常', hint: '建立失敗、寄件逾期、取件失敗或遺失', icon: AlertTriangle, path: '/admin/returns' },
  { key: 'invoice_failed', title: '銷售發票開立失敗', hint: '付款成功但發票沒開成功的訂單', icon: FileWarning, path: '/admin/returns?tab=invoices' },
  { key: 'unread_support', title: '客服未讀訊息', hint: '廠商、消費者與 KOC 傳來的訊息', icon: Headset, path: '/admin/support' },
]

export default function SupportDesk() {
  const navigate = useNavigate()
  const [counts, setCounts] = useState({})
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')

  const load = useCallback(async () => {
    try {
      setLoading(true)
      setError('')
      const response = await getSupportDashboard()
      setCounts(response.data.counts || {})
    } catch (err) {
      setError(getErrorMessage(err, '客服工作台載入失敗'))
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    load()
  }, [load])

  const total = SECTIONS.reduce((sum, section) => sum + (counts[section.key] || 0), 0)

  return (
    <section className="bg-white border border-edge rounded-[1.5rem] p-4 sm:p-6 shadow-sm">
      <div className="flex items-start justify-between gap-3 mb-4 sm:mb-5">
        <div>
          <h2 className="text-base sm:text-lg font-display font-bold text-ink">客服工作台</h2>
          <p className="text-[11px] sm:text-xs text-muted mt-1">
            {loading ? '待辦事項載入中...' : total === 0 ? '目前沒有待處理的事項 🎉' : `共有 ${total} 件待處理事項，點卡片前往處理`}
          </p>
        </div>
        <button
          type="button"
          onClick={load}
          disabled={loading}
          className="p-2 rounded-xl border border-edge text-muted hover:text-ink disabled:opacity-50"
          title="重新整理"
        >
          {loading ? <Loader2 size={14} className="animate-spin" /> : <RefreshCw size={14} />}
        </button>
      </div>

      {error ? (
        <p className="py-8 text-center text-xs font-bold text-red-600">{error}</p>
      ) : (
        <div className="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-3 gap-3 sm:gap-4">
          {SECTIONS.map(section => {
            const Icon = section.icon
            const count = counts[section.key] || 0
            return (
              <button
                key={section.key}
                type="button"
                onClick={() => navigate(section.path)}
                className={`group text-left rounded-2xl border p-4 transition-colors ${
                  count > 0 ? 'border-brand/30 bg-brand-soft/40' : 'border-edge bg-mist'
                }`}
              >
                <div className="flex items-center justify-between">
                  <span className="flex items-center gap-1.5 text-xs font-bold text-ink">
                    <Icon size={14} className={count > 0 ? 'text-brand' : 'text-muted'} />
                    {section.title}
                  </span>
                  <ArrowRight size={12} className="text-muted group-hover:text-brand transition-colors" />
                </div>
                <div className={`mt-2 text-2xl font-black ${count > 0 ? 'text-brand' : 'text-muted'}`}>
                  {loading ? '—' : count}
                </div>
                <p className="mt-1 text-[10px] text-muted leading-relaxed">{section.hint}</p>
              </button>
            )
          })}
        </div>
      )}
    </section>
  )
}
