import React, { useEffect, useMemo, useState } from 'react'
import {
  X,
  UserCheck,
  FileText,
  AlertCircle,
  Clock,
  CheckCircle2,
  Search
} from 'lucide-react'

import { Avatar } from './components/ui'
import { cn } from './lib/utils'
import { useToast } from './components/ui/Toast'
import { useConfirm } from './components/ui/ConfirmDialog'

import {
  getVendorApplications,
  reviewVendorApplication
} from '../api/vendor'
import { getErrorMessage } from '../errorMessage'
import KocHistoryPanel from './KocHistoryPanel'

// ─── 共用 UI 元件 ─────────────────────────────────────────────

function Card({ children, className = '', ...props }) {
  return (
    <div
      className={`bg-white rounded-[1.5rem] border border-edge shadow-sm overflow-hidden ${className}`}
      {...props}
    >
      {children}
    </div>
  )
}

function StatCard({ label, value, icon: Icon, onClick, active }) {
  const clickable = typeof onClick === 'function'

  return (
    <Card
      onClick={onClick}
      className={cn(
        'p-4 sm:p-5 flex flex-col justify-between transition-colors',
        clickable ? 'cursor-pointer' : '',
        active
          ? 'border-brand ring-2 ring-brand/15'
          : 'hover:border-gold'
      )}
    >
      <div className="flex items-center justify-between mb-2 sm:mb-4">
        <span
          className={cn(
            'text-xs sm:text-sm font-bold tracking-wide',
            active ? 'text-brand' : 'text-muted'
          )}
        >
          {label}
        </span>
        <div className={active ? 'text-brand' : 'text-muted'}>
          <Icon size={18} className="sm:w-5 sm:h-5" strokeWidth={2.5} />
        </div>
      </div>

      <div className="text-xl sm:text-2xl font-black text-ink font-sans">
        {value}
      </div>
    </Card>
  )
}

function Button({ variant = 'default', className, children, ...props }) {
  const variants = {
    brand: 'bg-brand text-white hover:bg-brand-dark shadow-sm',
    outline: 'border border-edge bg-white text-muted hover:text-brand hover:border-brand',
    danger: 'border border-[#FFF0F0] bg-[#FFF0F0] text-[#D93025] hover:bg-[#D93025] hover:text-white',
    warning: 'border border-brand-soft bg-brand-soft text-brand hover:bg-brand hover:text-white',
    default: 'bg-cream text-ink hover:bg-edge'
  }

  return (
    <button
      className={cn(
        `
          inline-flex items-center justify-center
          px-4 py-2.5 rounded-full
          text-[13px] sm:text-sm font-bold transition-all
          disabled:opacity-50
          disabled:cursor-not-allowed whitespace-nowrap
        `,
        variants[variant],
        className
      )}
      {...props}
    >
      {children}
    </button>
  )
}

// ─── 狀態標籤 ────────────────────────────────────────────────

const qualificationBadge = {
  pending: { label: '待審核', cls: 'bg-brand-soft text-brand', dot: 'bg-brand' },
  approved: { label: '已通過', cls: 'bg-cream text-ink', dot: 'bg-brand' },
  rejected: { label: '已拒絕', cls: 'bg-[#FFF0F0] text-[#D93025]', dot: 'bg-[#D93025]' }
}

function Pill({ cfg }) {
  if (!cfg) {
    return (
      <span className="text-[11px] sm:text-xs font-bold text-muted">
        未知狀態
      </span>
    )
  }

  return (
    <span
      className={cn(
        `
          inline-flex items-center gap-1.5
          px-2.5 sm:px-3 py-1 sm:py-1.5 rounded-full
          text-[10px] sm:text-[11px] font-bold tracking-wider whitespace-nowrap
        `,
        cfg.cls
      )}
    >
      <span className={cn('w-1.5 h-1.5 rounded-full shrink-0', cfg.dot)} />
      {cfg.label}
    </span>
  )
}

// ─── Main Component ──────────────────────────────────────────

// 活動的審核方式（平台上架人員設定）：vendor 廠商自己審、platform 交給平台（申請後自動通過，廠商不能拒絕）
const reviewModeBadge = {
  vendor: { label: '廠商審核', cls: 'bg-cream text-ink' },
  platform: { label: '平台審核・自動通過', cls: 'bg-brand-soft text-brand' }
}

// 廠商自己審核的活動：申請超過 72 小時沒處理會自動通過，列表上顯示還剩多久
function autoApproveText(autoApproveAt) {
  if (!autoApproveAt) return ''
  const hours = Math.ceil((new Date(autoApproveAt) - Date.now()) / 3600000)
  if (hours <= 0) return '即將自動通過'
  if (hours < 24) return `${hours} 小時後自動通過`
  return `${Math.floor(hours / 24)} 天 ${hours % 24} 小時後自動通過`
}

function mapApplication(item) {
  return {
    id: item.application_id,
    applicationId: item.application_id,
    kocId: item.koc_id,
    kocName: item.koc_name || item.koc_id || '未命名 KOC',
    campaignId: item.campaign_id,
    campaignName: item.campaign_name || '未命名活動',
    reviewMode: item.review_mode || 'vendor',
    productId: item.product_id || null,
    productName: item.product_name || '—',
    status: item.status || 'pending',
    rejectReason: item.reject_reason || '',
    autoApproveAt: item.auto_approve_at || null,
    appliedAt: item.applied_at || item.created_at || null,
    couponCode: item.promotion_code || '',
    couponStatus: item.coupon_status || '',
    kocMissionId: item.kocmission_id || null,
    violationCount: item.koc_violation_count || 0
  }
}

// ─── Main Component ──────────────────────────────────────────
// 審核管理以「活動」分組：每個活動可能是廠商自己審，或交給平台審（平台審的活動不能拒絕）

export default function ContentReview() {
  const vendorId = localStorage.getItem('vendor_id')

  const { toast } = useToast()
  const confirm = useConfirm()

  const [qualificationFilter, setQualificationFilter] = useState('all')

  const [applications, setApplications] = useState([])
  const [applicationLoading, setApplicationLoading] = useState(false)
  const [applicationError, setApplicationError] = useState('')
  const [reviewingApplicationId, setReviewingApplicationId] = useState(null)
  const [selectedApplicationId, setSelectedApplicationId] = useState(null)
  const [qualificationNote, setQualificationNote] = useState('')
  // 打勾一次通過：勾選的申請、批次進度
  const [checkedIds, setCheckedIds] = useState(() => new Set())
  const [batchProgress, setBatchProgress] = useState(null)
  // 依活動名稱搜尋
  const [campaignKeyword, setCampaignKeyword] = useState('')
  const campaignSearch = campaignKeyword.trim().toLowerCase()
  const matchesCampaign = item => !campaignSearch || item.campaignName.toLowerCase().includes(campaignSearch)
  const batchRunning = Boolean(batchProgress)

  // ─── 載入接案申請 ──────────────────────────────────────────
  async function loadApplications({ silent = false } = {}) {
    if (!vendorId) {
      setApplicationError('尚未登入廠商帳號')
      return
    }

    try {
      if (!silent) setApplicationLoading(true)
      setApplicationError('')

      const response = await getVendorApplications(vendorId)

      if (response.data?.success === false) {
        throw new Error(response.data.err || '接案申請載入失敗')
      }

      setApplications((response.data?.applications || []).map(mapApplication))
    } catch (error) {
      console.error('接案申請載入失敗：', error)
      setApplicationError(getErrorMessage(error, '接案申請載入失敗'))
    } finally {
      if (!silent) setApplicationLoading(false)
    }
  }

  useEffect(() => {
    loadApplications()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [vendorId])

  // ─── 統計資料 ─────────────────────────────────────────────
  const qualificationCounts = {
    pending: applications.filter(item => item.status === 'pending').length,
    approved: applications.filter(item => item.status === 'approved').length,
    rejected: applications.filter(item => item.status === 'rejected').length
  }

  // ─── 依篩選條件過濾後，依活動分組（有待審的活動排前面，同活動內新的申請在前） ───
  const campaignGroups = useMemo(() => {
    const filtered = applications.filter(item =>
      (qualificationFilter === 'all' || item.status === qualificationFilter) && matchesCampaign(item)
    )
    const groups = new Map()
    for (const application of filtered) {
      if (!groups.has(application.campaignId)) {
        groups.set(application.campaignId, {
          campaignId: application.campaignId,
          campaignName: application.campaignName,
          reviewMode: application.reviewMode,
          applications: []
        })
      }
      groups.get(application.campaignId).applications.push(application)
    }
    const list = [...groups.values()]
    for (const group of list) {
      group.applications.sort((a, b) => new Date(b.appliedAt) - new Date(a.appliedAt))
      group.pending = group.applications.filter(item => item.status === 'pending')
      group.latestAt = group.applications[0]?.appliedAt || ''
    }
    return list.sort((a, b) =>
      (b.pending.length > 0) - (a.pending.length > 0) || new Date(b.latestAt) - new Date(a.latestAt)
    )
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [applications, qualificationFilter, campaignSearch])

  // 搜尋活動時，「全部通過」只通過搜尋結果裡的待審申請
  const pendingApplications = applications.filter(item => item.status === 'pending' && matchesCampaign(item))
  const checkedApplications = pendingApplications.filter(item => checkedIds.has(item.applicationId))

  const toggleChecked = applicationId => {
    setCheckedIds(previous => {
      const next = new Set(previous)
      if (next.has(applicationId)) next.delete(applicationId)
      else next.add(applicationId)
      return next
    })
  }

  const toggleCampaign = group => {
    const ids = group.pending.map(item => item.applicationId)
    const allChecked = ids.length > 0 && ids.every(id => checkedIds.has(id))
    setCheckedIds(previous => {
      const next = new Set(previous)
      ids.forEach(id => (allChecked ? next.delete(id) : next.add(id)))
      return next
    })
  }

  // ─── 目前選取資料 ──────────────────────────────────────────
  const selectedApplication = selectedApplicationId
    ? applications.find(item => item.applicationId === selectedApplicationId)
    : null
  const selectedIsPlatformReview = selectedApplication?.reviewMode === 'platform'
  const selectedIsPending = selectedApplication?.status === 'pending'

  const closeModal = () => {
    setSelectedApplicationId(null)
    setQualificationNote('')
  }

  // ─── 一次通過多筆 ─────────────────────────────────────────
  async function handleBatchApprove(targets) {
    if (!targets.length) return
    const confirmed = await confirm({
      title: `確定要通過 ${targets.length} 筆 KOC 接案申請嗎？`,
      description: '通過後系統會為每一筆建立 KOC 任務並產生已啟用的優惠碼。',
      confirmText: `通過 ${targets.length} 筆申請`
    })
    if (!confirmed) return

    const failures = []
    setBatchProgress({ done: 0, total: targets.length })
    for (const [index, application] of targets.entries()) {
      try {
        const response = await reviewVendorApplication({
          vendor_id: vendorId,
          application_id: application.applicationId,
          status: 'approved',
          reject_reason: ''
        })
        if (response.data?.success === false) throw new Error(response.data.err || '審核失敗')
      } catch (error) {
        failures.push(`${application.kocName}（${application.campaignName}）：${getErrorMessage(error, '審核失敗')}`)
      }
      setBatchProgress({ done: index + 1, total: targets.length })
    }
    setBatchProgress(null)
    setCheckedIds(new Set())

    const succeeded = targets.length - failures.length
    if (failures.length) {
      toast.error(`已通過 ${succeeded} 筆，${failures.length} 筆失敗：${failures.join('；')}`)
    } else {
      toast.success(`已通過 ${succeeded} 筆申請，任務與已啟用優惠碼已建立`)
    }
    await loadApplications({ silent: true })
  }

  // ─── 單筆審核 ────────────────────────────────────
  async function handleReviewApplication(application, reviewStatus) {
    if (!application) return

    if (reviewStatus === 'rejected' && !qualificationNote.trim()) {
      toast.error('拒絕申請時請填寫原因')
      return
    }

    const actionText =
      reviewStatus === 'approved'
        ? '通過這筆接案申請'
        : '拒絕這筆接案申請'

    const confirmed = await confirm({
      title: `確定要${actionText}嗎？`,
      description:
        reviewStatus === 'approved'
          ? '通過後系統會建立 KOC 任務並產生已啟用的優惠碼。'
          : 'KOC 會收到拒絕通知，此動作無法復原。',
      confirmText: reviewStatus === 'approved' ? '通過申請' : '拒絕申請',
      danger: reviewStatus === 'rejected'
    })

    if (!confirmed) return

    try {
      setReviewingApplicationId(application.applicationId)
      setApplicationError('')

      const response = await reviewVendorApplication({
        vendor_id: vendorId,
        application_id: application.applicationId,
        status: reviewStatus,
        reject_reason: qualificationNote.trim()
      })

      if (response.data?.success === false) {
        throw new Error(response.data.err || '接案申請審核失敗')
      }

      setApplications(previous =>
        previous.map(item =>
          item.applicationId === application.applicationId
            ? {
                ...item,
                status: response.data?.status || reviewStatus,
                couponCode: response.data?.promotion_code || item.couponCode,
                couponStatus:
                  response.data?.coupon_status ||
                  (reviewStatus === 'approved' ? 'active' : item.couponStatus),
                kocMissionId: response.data?.kocmission_id || null
              }
            : item
        )
      )
      setCheckedIds(previous => {
        const next = new Set(previous)
        next.delete(application.applicationId)
        return next
      })

      toast.success(
        reviewStatus === 'approved'
          ? '接案申請已通過，任務與已啟用優惠碼已建立'
          : '接案申請已拒絕'
      )

      closeModal()
    } catch (error) {
      console.error('接案申請審核失敗：', error)
      toast.error(getErrorMessage(error, '接案申請審核失敗'))
    } finally {
      setReviewingApplicationId(null)
    }
  }

  // ─── Render ────────────────────────────────────────────────

  return (
    <div className="space-y-6 sm:space-y-8 animate-in fade-in duration-300 p-4 sm:p-0">
      <div className="grid grid-cols-2 sm:grid-cols-4 gap-4 sm:gap-6">
        <StatCard
          label="全部"
          value={applications.length}
          icon={FileText}
          active={qualificationFilter === 'all'}
          onClick={() => setQualificationFilter('all')}
        />
        <StatCard
          label="待審資格"
          value={qualificationCounts.pending}
          icon={Clock}
          active={qualificationFilter === 'pending'}
          onClick={() => setQualificationFilter('pending')}
        />
        <StatCard
          label="已通過"
          value={qualificationCounts.approved}
          icon={CheckCircle2}
          active={qualificationFilter === 'approved'}
          onClick={() => setQualificationFilter('approved')}
        />
        <StatCard
          label="已拒絕"
          value={qualificationCounts.rejected}
          icon={X}
          active={qualificationFilter === 'rejected'}
          onClick={() => setQualificationFilter('rejected')}
        />
      </div>

      {/* 依活動名稱搜尋 */}
      <div className="relative w-full sm:w-72">
        <Search size={15} className="absolute left-3.5 top-1/2 -translate-y-1/2 text-muted" />
        <input
          type="text"
          value={campaignKeyword}
          onChange={e => setCampaignKeyword(e.target.value)}
          placeholder="搜尋活動名稱..."
          className="w-full pl-10 pr-4 py-2.5 bg-white border border-edge rounded-full text-xs sm:text-sm outline-none focus:border-brand focus:ring-2 focus:ring-brand/10 transition-all shadow-sm"
        />
      </div>

      {/* 打勾一次通過 */}
      {pendingApplications.length > 0 && (
        <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3 bg-white border border-edge rounded-2xl px-4 sm:px-5 py-3 shadow-sm">
          <div className="text-xs sm:text-sm font-bold text-muted">
            {batchRunning
              ? `審核中… ${batchProgress.done} / ${batchProgress.total}`
              : checkedApplications.length > 0
                ? `已勾選 ${checkedApplications.length} 筆待審申請`
                : '勾選申請可以一次通過；每個活動標題的勾選框可以全選該活動。申請超過 72 小時未處理會自動通過'}
          </div>
          <div className="flex gap-2">
            <Button
              variant="outline"
              disabled={batchRunning || checkedApplications.length === 0}
              onClick={() => handleBatchApprove(checkedApplications)}
             
            >
              通過所選（{checkedApplications.length}）
            </Button>
            <Button
              variant="brand"
              disabled={batchRunning}
              onClick={() => handleBatchApprove(pendingApplications)}
             
            >
              全部通過（{pendingApplications.length}）
            </Button>
          </div>
        </div>
      )}

      {applicationLoading ? (
        <Card className="py-16 text-center text-xs sm:text-sm font-bold text-muted">接案申請載入中...</Card>
      ) : applicationError ? (
        <Card className="py-16 px-4 text-center text-xs sm:text-sm font-bold text-red-600">{applicationError}</Card>
      ) : campaignGroups.length === 0 ? (
        <Card className="py-16 text-center text-xs sm:text-sm font-bold text-muted">
          {campaignSearch
            ? `找不到名稱包含「${campaignKeyword.trim()}」的活動`
            : qualificationFilter === 'all' ? '目前沒有 KOC 接案申請' : '這個分類目前沒有資料'}
        </Card>
      ) : (
        campaignGroups.map(group => {
          const mode = reviewModeBadge[group.reviewMode] || reviewModeBadge.vendor
          const groupIds = group.pending.map(item => item.applicationId)
          const groupAllChecked = groupIds.length > 0 && groupIds.every(id => checkedIds.has(id))
          return (
            <Card key={group.campaignId}>
              <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3 px-4 sm:px-5 py-4 bg-mist border-b border-edge">
                <div className="flex items-center gap-3 min-w-0">
                  <input
                    type="checkbox"
                    checked={groupAllChecked}
                    disabled={!groupIds.length || batchRunning}
                    onChange={() => toggleCampaign(group)}
                    className="h-4 w-4 accent-[var(--color-brand,#000)] disabled:opacity-30"
                    aria-label={`全選「${group.campaignName}」的待審申請`}
                  />
                  <div className="min-w-0">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="text-sm sm:text-base font-bold text-ink truncate">{group.campaignName}</span>
                      <span className={cn('px-2 py-0.5 rounded-md text-[10px] sm:text-[11px] font-bold', mode.cls)}>{mode.label}</span>
                    </div>
                    <div className="text-[11px] sm:text-xs font-bold text-muted mt-0.5">
                      {group.applications.length} 筆申請・待審 {group.pending.length} 筆
                      {group.reviewMode === 'platform' && '・此活動由平台審核，KOC 申請後會自動通過'}
                    </div>
                  </div>
                </div>
                {group.pending.length > 0 && (
                  <Button
                    variant="outline"
                    disabled={batchRunning}
                    onClick={() => handleBatchApprove(group.pending)}
                    className="self-start sm:self-auto"
                  >
                    通過此活動全部待審（{group.pending.length}）
                  </Button>
                )}
              </div>

              <div className="overflow-x-auto w-full">
                <table className="w-full min-w-[720px]">
                  <thead>
                    <tr className="border-b border-edge">
                      <th className="p-4 sm:p-5 w-10" />
                      {['KOC 資訊', '申請商品', '申請時間', '審核狀態', '優惠碼'].map(header => (
                        <th
                          key={header}
                          className="p-4 sm:p-5 text-left text-[11px] sm:text-xs font-bold text-muted uppercase tracking-widest whitespace-nowrap"
                        >
                          {header}
                        </th>
                      ))}
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-edge">
                    {group.applications.map(application => {
                      const canReview = application.status === 'pending'
                      return (
                        <tr
                          key={application.applicationId}
                          onClick={() => {
                            // 不論有沒有審核過都可以點開，看 KOC 的接案紀錄與成效
                            setSelectedApplicationId(application.applicationId)
                            setQualificationNote('')
                          }}
                          className="transition-colors hover:bg-mist cursor-pointer"
                        >
                          <td className="p-4 sm:p-5" onClick={event => event.stopPropagation()}>
                            {canReview && (
                              <input
                                type="checkbox"
                                checked={checkedIds.has(application.applicationId)}
                                disabled={batchRunning}
                                onChange={() => toggleChecked(application.applicationId)}
                                className="h-4 w-4 accent-[var(--color-brand,#000)]"
                                aria-label={`勾選 ${application.kocName} 的申請`}
                              />
                            )}
                          </td>
                          <td className="p-4 sm:p-5">
                            <div className="flex items-center gap-2 sm:gap-3">
                              <Avatar name={application.kocName || '?'} size="sm" />
                              <div>
                                <div className="text-[13px] sm:text-sm font-bold text-ink">{application.kocName}</div>
                                <div className="text-[9px] sm:text-[10px] font-bold text-muted font-mono mt-0.5">{application.kocId}</div>
                              </div>
                            </div>
                          </td>
                          <td className="p-4 sm:p-5 text-[11px] sm:text-xs font-medium text-muted max-w-[150px] sm:max-w-none truncate">
                            {application.productName}
                          </td>
                          <td className="p-4 sm:p-5 text-[11px] sm:text-xs font-medium text-muted whitespace-nowrap">
                            {application.appliedAt ? new Date(application.appliedAt).toLocaleString('zh-TW') : '—'}
                            {canReview && application.autoApproveAt && (
                              <div className="mt-1 flex items-center gap-1 text-[10px] sm:text-[11px] font-bold text-brand">
                                <Clock size={11} /> {autoApproveText(application.autoApproveAt)}
                              </div>
                            )}
                          </td>
                          <td className="p-4 sm:p-5">
                            <Pill cfg={qualificationBadge[application.status]} />
                          </td>
                          <td className="p-4 sm:p-5">
                            {application.couponCode ? (
                              <div>
                                <div className="text-[11px] sm:text-xs font-mono font-bold text-brand">{application.couponCode}</div>
                                <div className="text-[9px] sm:text-[10px] font-bold text-muted mt-1">
                                  {application.couponStatus === 'active' ? '已啟用' : '尚未啟用'}
                                </div>
                              </div>
                            ) : (
                              <span className="text-xs text-edge font-bold">—</span>
                            )}
                          </td>
                        </tr>
                      )
                    })}
                  </tbody>
                </table>
              </div>
            </Card>
          )
        })
      )}

      {/* 接案審核 Modal：待審的可以審核；已通過／已拒絕的只看資料與 KOC 成效 */}
      {selectedApplication && (
        <div className="fixed inset-0 z-[100] flex items-center justify-center bg-ink/40 backdrop-blur-sm p-2 sm:p-4">
          <div className="relative w-full max-w-3xl bg-white rounded-[1.5rem] sm:rounded-[2.5rem] p-5 sm:p-8 shadow-2xl border border-edge max-h-[95vh] overflow-y-auto">
            <div className="flex justify-between items-start mb-6 sm:mb-8">
              <div className="flex items-center gap-3">
                <h3 className="text-xl sm:text-2xl font-display font-bold text-ink">
                  {selectedIsPending ? '審核接案申請' : '接案申請資料'}
                </h3>
                <Pill cfg={qualificationBadge[selectedApplication.status]} />
              </div>
              <button
                type="button"
                onClick={closeModal}
                className="p-1.5 sm:p-2 text-muted hover:text-ink hover:bg-cream rounded-full transition-colors -mr-2 sm:mr-0"
              >
                <X size={20} />
              </button>
            </div>

            <div className="space-y-4 sm:space-y-6">
              <div className="flex items-center gap-3 sm:gap-4 pb-4 sm:pb-6 border-b border-edge">
                <Avatar name={selectedApplication.kocName || '?'} size="md" />
                <div className="flex-1">
                  <div className="font-bold text-base sm:text-lg text-ink">
                    {selectedApplication.kocName}
                  </div>
                  <div className="text-xs sm:text-sm font-bold text-muted mt-0.5 sm:mt-1">
                    {selectedApplication.kocId}
                  </div>
                </div>

                <span
                  className={`relative group px-3 py-1.5 sm:px-4 sm:py-2 rounded-xl text-[11px] sm:text-xs font-bold whitespace-nowrap cursor-help ${
                    selectedApplication.violationCount > 0
                      ? 'bg-brand-soft text-brand'
                      : 'bg-cream text-muted'
                  }`}
                >
                  過往違規次數：{selectedApplication.violationCount}
                  <div className="hidden group-hover:block absolute right-0 top-full mt-2 w-64 bg-ink text-white text-[11px] font-medium normal-case whitespace-normal tracking-normal leading-relaxed rounded-xl px-3 py-2 shadow-lg z-20">
                    任務逾期未完成（沒交文案或作品連結）的累計次數
                  </div>
                </span>
              </div>

              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 sm:gap-4">
                <div className="bg-mist rounded-xl sm:rounded-2xl p-3 sm:p-4 border border-edge">
                  <div className="text-[10px] sm:text-[11px] font-bold text-muted uppercase mb-1">
                    申請活動
                  </div>
                  <div className="text-xs sm:text-sm font-bold text-ink">
                    {selectedApplication.campaignName}
                  </div>
                </div>
                <div className="bg-mist rounded-xl sm:rounded-2xl p-3 sm:p-4 border border-edge">
                  <div className="text-[10px] sm:text-[11px] font-bold text-muted uppercase mb-1">
                    申請商品
                  </div>
                  <div className="text-xs sm:text-sm font-bold text-ink">
                    {selectedApplication.productName}
                  </div>
                </div>
              </div>

              {/* 審核前直接看這位 KOC 的過往接案紀錄：違規與履約、成效（平均一次接案賣出多少）、每次任務結果 */}
              <KocHistoryPanel
                koc={{ kocId: selectedApplication.kocId, name: selectedApplication.kocName }}
              />

              {selectedApplication.status === 'approved' && (
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 sm:gap-4">
                  <div className="bg-mist rounded-xl sm:rounded-2xl p-3 sm:p-4 border border-edge">
                    <div className="text-[10px] sm:text-[11px] font-bold text-muted uppercase mb-1">專屬優惠碼</div>
                    <div className="text-xs sm:text-sm font-mono font-bold text-brand">{selectedApplication.couponCode || '—'}</div>
                  </div>
                  <div className="bg-mist rounded-xl sm:rounded-2xl p-3 sm:p-4 border border-edge">
                    <div className="text-[10px] sm:text-[11px] font-bold text-muted uppercase mb-1">優惠碼狀態</div>
                    <div className="text-xs sm:text-sm font-bold text-ink">
                      {selectedApplication.couponCode ? (selectedApplication.couponStatus === 'active' ? '已啟用' : '尚未啟用') : '—'}
                    </div>
                  </div>
                </div>
              )}

              {selectedApplication.status === 'rejected' && (
                <div className="bg-[#FFF0F0] rounded-xl sm:rounded-2xl p-3 sm:p-4 border border-[#FFE0E0]">
                  <div className="text-[10px] sm:text-[11px] font-bold text-[#D93025] uppercase mb-1">拒絕原因</div>
                  <div className="text-xs sm:text-sm font-bold text-ink whitespace-pre-wrap">{selectedApplication.rejectReason || '—'}</div>
                </div>
              )}

              {selectedIsPending && (
              <div className="bg-brand-soft rounded-xl px-4 sm:px-5 py-3 sm:py-4 text-[11px] sm:text-xs font-bold text-brand flex items-start gap-2 sm:gap-3">
                <AlertCircle size={16} className="shrink-0 mt-0.5" />
                {selectedIsPlatformReview
                  ? '這個活動的接案申請由平台審核，廠商無法拒絕；如有疑問請聯絡平台客服。通過後系統會建立 KOC 任務並產生已啟用的優惠碼。'
                  : `審核通過後，系統會建立 KOC 任務並產生已啟用的優惠碼，KOC 不需要等上傳作品連結就能先讓粉絲使用。申請超過 72 小時未處理會自動通過${selectedApplication.autoApproveAt ? `（${autoApproveText(selectedApplication.autoApproveAt)}）` : ''}。`}
              </div>
              )}

              {selectedIsPending && !selectedIsPlatformReview && (
                <div className="flex flex-col gap-1.5 sm:gap-2">
                  <label className="text-[10px] sm:text-xs font-bold text-muted uppercase tracking-widest">
                    審核備註
                  </label>
                  <textarea
                    rows={4}
                    value={qualificationNote}
                    onChange={e => setQualificationNote(e.target.value)}
                    placeholder="拒絕申請時請填寫原因..."
                    className="w-full bg-mist border border-edge rounded-xl sm:rounded-2xl px-4 sm:px-5 py-3 sm:py-4 text-[13px] sm:text-sm text-ink outline-none focus:border-brand focus:ring-4 focus:ring-brand/10 resize-none"
                  />
                </div>
              )}
            </div>

            <div className="flex flex-col sm:flex-row gap-3 sm:gap-4 pt-6 sm:pt-8 mt-4 border-t border-edge">
              <Button
                variant="outline"
                onClick={closeModal}
                className="w-full sm:flex-1 order-3 sm:order-1"
              >
                {selectedIsPending ? '取消' : '關閉'}
              </Button>
              {/* 交給平台審核的活動不能拒絕 */}
              {selectedIsPending && !selectedIsPlatformReview && (
                <Button
                  variant="danger"
                  onClick={() => handleReviewApplication(selectedApplication, 'rejected')}
                  disabled={
                    !qualificationNote.trim() ||
                    reviewingApplicationId === selectedApplication.applicationId
                  }
                  className="w-full sm:flex-1 gap-2 order-2"
                >
                  <X size={16} />
                  拒絕申請
                </Button>
              )}
              {selectedIsPending && (
                <Button
                  variant="brand"
                  onClick={() => handleReviewApplication(selectedApplication, 'approved')}
                  disabled={reviewingApplicationId === selectedApplication.applicationId}
                  className="w-full sm:flex-[2] gap-2 order-1 sm:order-3"
                >
                  <UserCheck size={16} />
                  通過接案申請
                </Button>
              )}
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
