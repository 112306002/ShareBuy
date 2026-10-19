import React, { useCallback, useEffect, useMemo, useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { Loader2, RefreshCw } from 'lucide-react'
import { formatCurrency, cn } from '../vendor/lib/utils'
import {
  getAdminVendorList,
  getAdminCampaignList,
  getAdminApplicationList,
  reviewAdminApplication,
} from '../api/platform'
import { useToast } from '../vendor/components/ui/Toast'
import { useConfirm } from '../vendor/components/ui/ConfirmDialog'
import KocHistoryPanel from './AdminKocHistoryPanel'
import { getErrorMessage } from '../errorMessage'

// ======================================================
// KOC 接案申請（審核員）
//
// KOC 報名廠商活動後，由審核員在這裡審核：選廠商 → 看該廠商各活動的申請 →
// 通過（建立任務並啟用優惠碼）或拒絕（附原因）。審核前可以展開 KOC 的過往接案紀錄。
// 上架人員只負責建立活動，不審核申請。
// ======================================================

const STATUS_FILTERS = [
  { key: 'pending', label: '待審核' },
  { key: 'approved', label: '已通過' },
  { key: 'rejected', label: '已拒絕' },
  { key: '', label: '全部' },
]

const STATUS_LABELS = { pending: '待審核', approved: '已通過', rejected: '已拒絕' }

const selectClass =
  'bg-white border border-edge rounded-xl px-4 py-2.5 text-sm text-ink outline-none focus:border-brand focus:ring-4 focus:ring-brand/10 transition-all'

function mapApplication(application) {
  return {
    id: application.application_id,
    applicationId: application.application_id,
    kocId: application.koc_id,
    name: application.koc_name || application.koc_id || '未命名 KOC',
    campaignId: application.campaign_id,
    campaignName: application.campaign_name,
    commissionLabel: application.commission_label,
    status: application.status,
    violationCount: application.koc_violation_count || 0,
    avgSalesAmount: application.koc_avg_sales_amount,
    promotionCode: application.promotion_code || null,
  }
}

export default function AdminApplications() {
  const { toast } = useToast()
  const confirm = useConfirm()
  const [searchParams, setSearchParams] = useSearchParams()
  const adminId = localStorage.getItem('admin_id')

  const [vendors, setVendors] = useState([])
  const [vendorsLoading, setVendorsLoading] = useState(true)
  const [vendorId, setVendorId] = useState(searchParams.get('vendor_id') || '')
  const [campaigns, setCampaigns] = useState([])
  const [campaignId, setCampaignId] = useState('')
  const [statusFilter, setStatusFilter] = useState('pending')

  const [applications, setApplications] = useState([])
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  const [reviewingId, setReviewingId] = useState(null)
  const [historyRowId, setHistoryRowId] = useState(null)
  // 批次通過：打勾選取的待審核申請，以及處理進度（{ done, total }）
  const [selectedIds, setSelectedIds] = useState(() => new Set())
  const [batchProgress, setBatchProgress] = useState(null)

  useEffect(() => {
    let cancelled = false
    getAdminVendorList()
      .then(response => {
        if (cancelled) return
        setVendors((response.data.vendors || []).filter(vendor => vendor.Status === 'approved'))
      })
      .catch(err => {
        if (!cancelled) setError(getErrorMessage(err, '廠商列表載入失敗'))
      })
      .finally(() => {
        if (!cancelled) setVendorsLoading(false)
      })
    return () => { cancelled = true }
  }, [])

  // 換廠商時載入該廠商的活動，給「活動」篩選用
  useEffect(() => {
    if (!vendorId) return
    let cancelled = false
    getAdminCampaignList(adminId, vendorId)
      .then(response => {
        if (!cancelled) setCampaigns(response.data.campaigns || [])
      })
      .catch(() => {
        if (!cancelled) setCampaigns([])
      })
    return () => { cancelled = true }
  }, [adminId, vendorId])

  const loadApplications = useCallback(async () => {
    if (!vendorId) return
    try {
      setLoading(true)
      setError('')
      const response = await getAdminApplicationList(adminId, vendorId, campaignId, statusFilter)
      setApplications((response.data.applications || []).map(mapApplication))
      setSelectedIds(new Set())
    } catch (err) {
      setApplications([])
      setError(getErrorMessage(err, 'KOC 接案申請載入失敗'))
    } finally {
      setLoading(false)
    }
  }, [adminId, vendorId, campaignId, statusFilter])

  useEffect(() => {
    loadApplications()
  }, [loadApplications])

  const handleVendorChange = event => {
    const next = event.target.value
    setVendorId(next)
    setCampaignId('')
    setCampaigns([])
    setApplications([])
    setHistoryRowId(null)
    setSearchParams(next ? { vendor_id: next } : {})
  }

  const handleReview = async (application, reviewStatus) => {
    let rejectReason = ''
    if (reviewStatus === 'rejected') {
      const reason = await confirm({
        title: `拒絕 KOC「${application.name}」的申請？`,
        confirmText: '拒絕申請',
        danger: true,
        requireReason: true,
        reasonLabel: '拒絕原因',
        reasonPlaceholder: '請說明拒絕原因，KOC 會收到這則訊息',
      })
      if (!reason) return
      rejectReason = reason
    } else {
      const confirmed = await confirm({
        title: `確定要通過 KOC「${application.name}」的申請嗎？`,
        description: '通過後系統會建立任務並產生已啟用的優惠碼。',
        confirmText: '通過申請',
      })
      if (!confirmed) return
    }

    try {
      setReviewingId(application.applicationId)
      const response = await reviewAdminApplication({
        Admin_id: adminId,
        vendor_id: vendorId,
        application_id: application.applicationId,
        status: reviewStatus,
        ...(reviewStatus === 'rejected' ? { reject_reason: rejectReason.trim() } : {}),
      })
      if (response.data?.success === false) {
        throw new Error(response.data.err || '審核失敗')
      }
      toast.success(
        reviewStatus === 'approved'
          ? '申請已通過，已建立任務與已啟用優惠碼'
          : '申請已拒絕'
      )
      await loadApplications()
    } catch (err) {
      toast.error(getErrorMessage(err, '審核失敗'))
    } finally {
      setReviewingId(null)
    }
  }

  const pendingApplications = useMemo(
    () => applications.filter(item => item.status === 'pending'),
    [applications]
  )
  const pendingCount = pendingApplications.length
  const allPendingSelected = pendingCount > 0 && pendingApplications.every(item => selectedIds.has(item.applicationId))
  const batchRunning = batchProgress !== null

  const toggleSelected = applicationId => {
    setSelectedIds(previous => {
      const next = new Set(previous)
      if (next.has(applicationId)) next.delete(applicationId)
      else next.add(applicationId)
      return next
    })
  }

  const toggleSelectAll = () => {
    setSelectedIds(allPendingSelected ? new Set() : new Set(pendingApplications.map(item => item.applicationId)))
  }

  // 一筆一筆呼叫原本的「通過」，每筆都照單筆審核的規則檢查（例如招募上限）；
  // 有幾筆失敗不影響其他筆，最後列出失敗的原因
  const handleBatchApprove = async targets => {
    if (!targets.length) return
    const confirmed = await confirm({
      title: `確定要通過 ${targets.length} 筆 KOC 接案申請嗎？`,
      description: '通過後系統會為每一筆建立任務並產生已啟用的優惠碼。',
      confirmText: `通過 ${targets.length} 筆申請`,
    })
    if (!confirmed) return

    const failures = []
    setBatchProgress({ done: 0, total: targets.length })
    for (const [index, application] of targets.entries()) {
      try {
        const response = await reviewAdminApplication({
          Admin_id: adminId,
          vendor_id: vendorId,
          application_id: application.applicationId,
          status: 'approved',
        })
        if (response.data?.success === false) throw new Error(response.data.err || '審核失敗')
      } catch (err) {
        failures.push(`${application.name}（${application.campaignName || '活動'}）：${getErrorMessage(err, '審核失敗')}`)
      }
      setBatchProgress({ done: index + 1, total: targets.length })
    }
    setBatchProgress(null)

    const succeeded = targets.length - failures.length
    if (failures.length) {
      toast.error(`已通過 ${succeeded} 筆，${failures.length} 筆失敗：${failures.join('；')}`)
    } else {
      toast.success(`已通過 ${succeeded} 筆申請，已建立任務與已啟用優惠碼`)
    }
    await loadApplications()
  }

  const selectedApplications = pendingApplications.filter(item => selectedIds.has(item.applicationId))

  return (
    <div className="space-y-6 sm:space-y-8 animate-in fade-in duration-300 p-4 sm:p-0">
      <div className="flex flex-col md:flex-row md:items-end md:justify-between gap-4">
        <div>
          <p className="font-mono text-brand font-medium text-[10px] md:text-xs tracking-[0.25em] mb-2 md:mb-2.5 uppercase">APPLICATIONS</p>
          <h1 className="text-2xl md:text-[28px] font-display font-bold text-ink">KOC 接案申請</h1>
          <p className="text-muted mt-1.5 md:mt-2 text-xs md:text-sm font-medium">
            審核 KOC 報名廠商活動的申請。通過後會建立任務並啟用 KOC 專屬優惠碼。
          </p>
        </div>

        <select
          value={vendorId}
          onChange={handleVendorChange}
          disabled={vendorsLoading}
          className={cn(selectClass, 'md:min-w-[240px]')}
        >
          <option value="">{vendorsLoading ? '廠商載入中...' : '選擇廠商'}</option>
          {vendors.map(vendor => (
            <option key={vendor.Vendor_id} value={vendor.Vendor_id}>
              {vendor.Company_name || vendor.Vendor_id}
            </option>
          ))}
        </select>
      </div>

      {!vendorId ? (
        <div className="py-20 text-center text-sm font-bold text-muted">
          請先在上方選擇廠商
        </div>
      ) : (
        <div className="bg-white border border-edge rounded-[1.5rem] overflow-hidden">
          <div className="flex flex-col gap-3 border-b border-edge bg-mist px-4 sm:px-5 py-4 lg:flex-row lg:items-center lg:justify-between">
            <div className="flex flex-wrap gap-2">
              {STATUS_FILTERS.map(filter => (
                <button
                  key={filter.key || 'all'}
                  type="button"
                  onClick={() => setStatusFilter(filter.key)}
                  className={cn(
                    'px-3.5 py-1.5 rounded-full text-xs font-bold transition-colors',
                    statusFilter === filter.key
                      ? 'bg-brand text-white'
                      : 'bg-white border border-edge text-muted hover:text-ink'
                  )}
                >
                  {filter.label}
                  {filter.key === 'pending' && statusFilter === 'pending' && !loading ? ` (${pendingCount})` : ''}
                </button>
              ))}
            </div>

            <div className="flex items-center gap-2">
              <select
                value={campaignId}
                onChange={event => setCampaignId(event.target.value)}
                className={cn(selectClass, 'py-2 text-xs')}
              >
                <option value="">全部活動</option>
                {campaigns.map(campaign => (
                  <option key={campaign.campaign_id} value={campaign.campaign_id}>
                    {campaign.name}
                  </option>
                ))}
              </select>
              <button
                type="button"
                onClick={loadApplications}
                disabled={loading}
                className="p-2 rounded-xl border border-edge bg-white text-muted hover:text-ink disabled:opacity-50"
                title="重新整理"
              >
                <RefreshCw size={14} className={loading ? 'animate-spin' : ''} />
              </button>
            </div>
          </div>

          {pendingCount > 0 && (
            <div className="flex flex-col gap-2 border-b border-edge px-4 sm:px-5 py-3 sm:flex-row sm:items-center sm:justify-between">
              <span className="text-xs font-bold text-muted">
                {batchRunning
                  ? `處理中 ${batchProgress.done} / ${batchProgress.total}...`
                  : `已選 ${selectedApplications.length} 筆（待審核共 ${pendingCount} 筆）`}
              </span>
              <div className="flex flex-wrap gap-2">
                <button
                  type="button"
                  disabled={batchRunning || selectedApplications.length === 0}
                  onClick={() => handleBatchApprove(selectedApplications)}
                  className="px-3.5 py-1.5 rounded-full border border-brand bg-white text-brand text-xs font-bold hover:bg-brand-soft disabled:opacity-50 disabled:cursor-not-allowed transition-colors whitespace-nowrap"
                >
                  通過所選（{selectedApplications.length}）
                </button>
                <button
                  type="button"
                  disabled={batchRunning}
                  onClick={() => handleBatchApprove(pendingApplications)}
                  className="px-3.5 py-1.5 rounded-full bg-brand text-white text-xs font-bold hover:bg-brand-dark disabled:opacity-50 disabled:cursor-not-allowed transition-colors whitespace-nowrap"
                >
                  全部通過（{pendingCount}）
                </button>
              </div>
            </div>
          )}

          <div className="overflow-x-auto">
            <table className="w-full text-left border-collapse min-w-[860px]">
              <thead>
                <tr className="border-b border-edge">
                  <th className="p-4 sm:p-5 w-10">
                    <input
                      type="checkbox"
                      aria-label="全選待審核申請"
                      checked={allPendingSelected}
                      disabled={pendingCount === 0 || batchRunning}
                      onChange={toggleSelectAll}
                      className="h-4 w-4 cursor-pointer accent-brand disabled:cursor-not-allowed"
                    />
                  </th>
                  {['KOC', '申請活動', '狀態', '歷史違規', '平均接案銷售額', '審核'].map(h => (
                    <th key={h} className="p-4 sm:p-5 text-xs font-bold text-muted tracking-widest whitespace-nowrap">
                      {h}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody className="divide-y divide-edge">
                {loading ? (
                  <tr>
                    <td colSpan={7} className="py-16 text-center text-sm font-bold text-muted">
                      <Loader2 size={18} className="inline animate-spin mr-2" />
                      申請載入中...
                    </td>
                  </tr>
                ) : error ? (
                  <tr>
                    <td colSpan={7} className="py-16 text-center text-sm font-bold text-red-600">{error}</td>
                  </tr>
                ) : applications.length === 0 ? (
                  <tr>
                    <td colSpan={7} className="py-16 text-center text-sm font-bold text-muted">
                      {statusFilter === 'pending' ? '目前沒有待審核的申請' : '沒有符合條件的申請'}
                    </td>
                  </tr>
                ) : (
                  applications.map(koc => (
                    <React.Fragment key={koc.id}>
                      <tr className={cn('hover:bg-mist transition-colors', selectedIds.has(koc.applicationId) && 'bg-brand-soft/40')}>
                        <td className="p-4 sm:p-5 w-10">
                          {koc.status === 'pending' && (
                            <input
                              type="checkbox"
                              aria-label={`選取 ${koc.name}`}
                              checked={selectedIds.has(koc.applicationId)}
                              disabled={batchRunning}
                              onChange={() => toggleSelected(koc.applicationId)}
                              className="h-4 w-4 cursor-pointer accent-brand disabled:cursor-not-allowed"
                            />
                          )}
                        </td>
                        <td className="p-4 sm:p-5">
                          <div className="text-sm font-bold text-ink">{koc.name}</div>
                          <div className="text-[11px] font-bold text-muted">{koc.kocId}</div>
                          <button
                            type="button"
                            onClick={() => setHistoryRowId(previous => (previous === koc.id ? null : koc.id))}
                            className="mt-1 text-[11px] font-bold text-brand hover:underline whitespace-nowrap"
                          >
                            {historyRowId === koc.id ? '收起接案紀錄' : '查看接案紀錄'}
                          </button>
                        </td>

                        <td className="p-4 sm:p-5">
                          <div className="text-sm font-bold text-ink">{koc.campaignName || '—'}</div>
                          {koc.commissionLabel && (
                            <div className="text-[11px] font-bold text-muted">分潤 {koc.commissionLabel}</div>
                          )}
                        </td>

                        <td className="p-4 sm:p-5">
                          <span className={cn(
                            'inline-flex items-center px-2.5 py-1 rounded-full text-[11px] font-bold whitespace-nowrap',
                            koc.status === 'approved' ? 'bg-green-50 text-green-700'
                              : koc.status === 'rejected' ? 'bg-red-50 text-red-600'
                                : 'bg-brand-soft text-brand'
                          )}>
                            {STATUS_LABELS[koc.status] || koc.status}
                          </span>
                          {koc.promotionCode && (
                            <div className="mt-1 text-[10px] font-bold text-muted">優惠碼 {koc.promotionCode}</div>
                          )}
                        </td>

                        <td className="p-4 sm:p-5">
                          <span className={cn(
                            'inline-flex items-center px-2.5 py-1 rounded-full text-[11px] font-bold',
                            koc.violationCount > 0 ? 'bg-brand-soft text-brand' : 'bg-cream text-muted'
                          )}>
                            {koc.violationCount} 次
                          </span>
                        </td>

                        <td className="p-4 sm:p-5 text-sm font-bold text-ink">
                          {koc.avgSalesAmount != null ? formatCurrency(koc.avgSalesAmount) : '—'}
                        </td>

                        <td className="p-4 sm:p-5">
                          {koc.status === 'pending' ? (
                            <div className="flex items-center gap-2">
                              <button
                                type="button"
                                disabled={reviewingId === koc.applicationId || batchRunning}
                                onClick={() => handleReview(koc, 'approved')}
                                className="px-3 py-1.5 rounded-full bg-brand text-white text-xs font-bold hover:bg-brand-dark disabled:opacity-50 disabled:cursor-not-allowed transition-colors whitespace-nowrap"
                              >
                                通過
                              </button>
                              <button
                                type="button"
                                disabled={reviewingId === koc.applicationId || batchRunning}
                                onClick={() => handleReview(koc, 'rejected')}
                                className="px-3 py-1.5 rounded-full border border-edge bg-white text-muted text-xs font-bold hover:text-red-600 hover:border-red-300 disabled:opacity-50 disabled:cursor-not-allowed transition-colors whitespace-nowrap"
                              >
                                拒絕
                              </button>
                            </div>
                          ) : (
                            <span className="text-xs font-bold text-muted whitespace-nowrap">已完成審核</span>
                          )}
                        </td>
                      </tr>
                      {historyRowId === koc.id && (
                        <tr className="bg-mist">
                          <td colSpan={7} className="p-3 sm:p-5">
                            <KocHistoryPanel koc={koc} vendorId={vendorId} />
                          </td>
                        </tr>
                      )}
                    </React.Fragment>
                  ))
                )}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </div>
  )
}
