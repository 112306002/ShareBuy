import React, { useId, useState } from 'react'
import { ChevronDown, Loader2, RefreshCw } from 'lucide-react'

// ======================================================
// 平台營運總覽的工作台外框（審核、客服、上架共用）：可以收合，收合時標題列仍顯示待辦件數。
//
// 展開或收合：
// - 管理員自己按過，就照他上次的選擇（存在這台瀏覽器，每位管理員、每個工作台分開記）
// - 沒按過：有待辦或載入失敗就展開，沒有待辦就收合，避免把下面的營運數據推得太遠
// ======================================================

const storageKey = deskKey => `admin_desk_open:${localStorage.getItem('admin_id') || ''}:${deskKey}`

function readSavedOpen(deskKey) {
  try {
    const saved = localStorage.getItem(storageKey(deskKey))
    return saved === null ? null : saved === 'true'
  } catch {
    return null
  }
}

export default function CollapsibleDesk({ deskKey, title, total, loading, error, emptyText, pendingText, onRefresh, children }) {
  const contentId = useId()
  const [savedOpen, setSavedOpen] = useState(() => readSavedOpen(deskKey))
  // 沒按過的話，第一次載入完成後依有沒有待辦決定一次（null＝還沒決定，載入中先收合）；
  // 之後輪詢更新件數不會自動開合。在 render 時設定，不用 effect，避免多跑一輪 render
  const [autoOpen, setAutoOpen] = useState(null)
  if (autoOpen === null && !loading) {
    setAutoOpen(Boolean(error) || total > 0)
  }

  const open = savedOpen ?? Boolean(autoOpen)

  const toggle = () => {
    const next = !open
    setSavedOpen(next)
    try {
      localStorage.setItem(storageKey(deskKey), String(next))
    } catch {
      // 無痕模式等存不了就算了，這次照樣開合
    }
  }

  let summary
  if (loading) summary = '待辦事項載入中...'
  else if (error) summary = '載入失敗'
  else if (total === 0) summary = emptyText || '目前沒有待處理的事項 🎉'
  else summary = pendingText || `共有 ${total} 件待處理事項，點卡片前往處理`

  return (
    <section className="bg-white border border-edge rounded-[1.5rem] shadow-sm">
      <div className="flex items-center justify-between gap-3 p-4 sm:px-6 sm:py-5">
        <button
          type="button"
          onClick={toggle}
          aria-expanded={open}
          aria-controls={contentId}
          className="flex min-w-0 flex-1 items-center gap-2 sm:gap-3 text-left group"
        >
          <ChevronDown
            size={18}
            className={`shrink-0 text-muted group-hover:text-ink transition-transform duration-200 ${open ? '' : '-rotate-90'}`}
          />
          <div className="min-w-0">
            <h2 className="flex items-center gap-2 text-base sm:text-lg font-display font-bold text-ink">
              {title}
              {/* 收合時也要看得到有幾件待辦 */}
              {!loading && !error && total > 0 && (
                <span className="rounded-full bg-brand px-2 py-0.5 text-[10px] sm:text-[11px] font-bold font-sans text-white">
                  {total} 件待處理
                </span>
              )}
            </h2>
            <p className={`text-[11px] sm:text-xs mt-1 truncate ${error ? 'font-bold text-red-600' : 'text-muted'}`}>
              {summary}
            </p>
          </div>
        </button>
        <button
          type="button"
          onClick={onRefresh}
          disabled={loading}
          className="shrink-0 p-2 rounded-xl border border-edge text-muted hover:text-ink disabled:opacity-50"
          title="重新整理"
          aria-label={`重新整理${title}`}
        >
          {loading ? <Loader2 size={14} className="animate-spin" /> : <RefreshCw size={14} />}
        </button>
      </div>

      {open && (
        <div id={contentId} className="px-4 pb-4 sm:px-6 sm:pb-6">
          {error ? <p className="py-8 text-center text-xs font-bold text-red-600">{error}</p> : children}
        </div>
      )}
    </section>
  )
}
