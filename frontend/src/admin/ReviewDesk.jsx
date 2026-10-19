import React, { useCallback, useEffect, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import {
  AlarmClock, ArrowRight, ClipboardCheck, Loader2, RefreshCw, Store, Ban, UserCheck,
} from 'lucide-react'
import { getReviewDashboard } from '../api/platform'
import { getErrorMessage } from '../errorMessage'

// ======================================================
// 審核工作台：審核員登入後首頁最上方的待辦清單
// 每張卡片是一類待處理事項，點卡片直接到對應頁面處理；下方列出等最久的幾筆。
// ======================================================

const dateText = value => {
  if (!value) return '—'
  const date = new Date(value)
  return Number.isNaN(date.getTime())
    ? '—'
    : date.toLocaleDateString('zh-TW', { month: '2-digit', day: '2-digit' })
}

// 已經等了幾天（今天送出的顯示「今天」）
const waitingText = value => {
  if (!value) return ''
  const days = Math.floor((Date.now() - new Date(value).getTime()) / 86400000)
  if (!Number.isFinite(days) || days < 0) return ''
  return days === 0 ? '今天' : `等了 ${days} 天`
}

const STAGE_LABELS = { writing: '待交文案', publishing: '待交作品連結' }

export default function ReviewDesk() {
  const navigate = useNavigate()
  const [data, setData] = useState(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')

  const load = useCallback(async () => {
    try {
      setLoading(true)
      setError('')
      const response = await getReviewDashboard()
      setData(response.data)
    } catch (err) {
      setError(getErrorMessage(err, '審核工作台載入失敗'))
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    load()
  }, [load])

  const counts = data?.counts || {}

  const sections = [
    {
      key: 'pending_vendors',
      title: '待審廠商',
      hint: '申請入駐、等待核准的廠商',
      icon: Store,
      path: '/admin/vendors',
      rows: (data?.pending_vendors || []).map(item => ({
        id: item.vendor_id,
        main: item.name,
        sub: `${dateText(item.since)} 申請`,
        tag: waitingText(item.since),
        path: `/admin/vendors/${item.vendor_id}`,
      })),
    },
    {
      key: 'pending_kocs',
      title: '待審 KOC',
      hint: '註冊成為 KOC、等待核准',
      icon: UserCheck,
      path: '/admin/koc/pending',
      rows: (data?.pending_kocs || []).map(item => ({
        id: item.koc_id,
        main: item.name,
        sub: `${dateText(item.since)} 註冊`,
        tag: waitingText(item.since),
        path: '/admin/koc/pending',
      })),
    },
    {
      key: 'pending_applications',
      title: '待審接案申請',
      hint: 'KOC 報名廠商活動，等待審核',
      icon: ClipboardCheck,
      path: '/admin/applications',
      rows: (data?.pending_applications || []).map(item => ({
        id: item.application_id,
        main: item.koc_name || '—',
        sub: `${item.vendor_name || item.vendor_id}・${item.campaign_name || '—'}`,
        tag: waitingText(item.since),
        path: `/admin/applications?vendor_id=${encodeURIComponent(item.vendor_id)}`,
      })),
    },
    {
      key: 'overdue_missions',
      title: '逾期未交件任務',
      hint: '超過交件期限、還沒交文案或作品連結',
      icon: AlarmClock,
      path: '/admin/missions',
      rows: (data?.overdue_missions || []).map(item => ({
        id: item.kocmission_id,
        main: item.koc_name || '—',
        sub: `${item.campaign_name || '—'}・${STAGE_LABELS[item.stage] || item.stage}`,
        tag: `期限 ${dateText(item.deadline)}`,
        path: '/admin/missions',
      })),
    },
    {
      key: 'pending_coupon_disables',
      title: '停用優惠碼申請',
      hint: '廠商申請停用 KOC 優惠碼，等待審核',
      icon: Ban,
      path: '/admin/missions?tab=coupon_disable',
      rows: (data?.pending_coupon_disables || []).map(item => ({
        id: item.request_id,
        main: item.promotion_code,
        sub: `${item.vendor_name || '—'}・${item.koc_name || '—'}`,
        tag: waitingText(item.since),
        path: '/admin/missions?tab=coupon_disable',
      })),
    },
  ]

  const totalPending = sections.reduce((sum, section) => sum + (counts[section.key] || 0), 0)

  return (
    <section className="bg-white border border-edge rounded-[1.5rem] p-4 sm:p-6 shadow-sm">
      <div className="flex items-start justify-between gap-3 mb-4 sm:mb-5">
        <div>
          <h2 className="text-base sm:text-lg font-display font-bold text-ink">審核工作台</h2>
          <p className="text-[11px] sm:text-xs text-muted mt-1">
            {loading
              ? '待辦事項載入中...'
              : totalPending === 0
                ? '目前沒有待處理的事項 🎉'
                : `共有 ${totalPending} 件待處理事項，點卡片前往處理`}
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
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-5 gap-3 sm:gap-4">
          {sections.map(section => {
            const Icon = section.icon
            const count = counts[section.key] || 0
            return (
              <div
                key={section.key}
                className={`flex flex-col rounded-2xl border p-4 transition-colors ${
                  count > 0 ? 'border-brand/30 bg-brand-soft/40' : 'border-edge bg-mist'
                }`}
              >
                <button
                  type="button"
                  onClick={() => navigate(section.path)}
                  className="text-left group"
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

                {section.rows.length > 0 && (
                  <ul className="mt-3 space-y-1.5 border-t border-edge pt-3">
                    {section.rows.map(row => (
                      <li key={row.id}>
                        <button
                          type="button"
                          onClick={() => navigate(row.path)}
                          className="w-full text-left rounded-lg px-2 py-1.5 hover:bg-white transition-colors"
                        >
                          <div className="flex items-center justify-between gap-2">
                            <span className="truncate text-[11px] font-bold text-ink">{row.main}</span>
                            {row.tag && (
                              <span className="shrink-0 text-[9px] font-bold text-brand">{row.tag}</span>
                            )}
                          </div>
                          <div className="truncate text-[10px] text-muted">{row.sub}</div>
                        </button>
                      </li>
                    ))}
                  </ul>
                )}
              </div>
            )
          })}
        </div>
      )}
    </section>
  )
}
