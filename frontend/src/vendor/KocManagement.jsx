import React, { useEffect, useMemo, useState } from 'react'

import {
  Search,
  Copy,
  Check,
  ChevronDown,
  ChevronUp,
  X,
  Ticket,
  Users,
  ShoppingBag,
  Loader2,
  PowerOff,
  Clock,
  AlertCircle
} from 'lucide-react'

import {
  getVendorCouponUsage,
  requestVendorCouponDisable
} from '../api/vendor'

import { Avatar } from './components/ui'
import { useToast } from './components/ui/Toast'
import { formatCurrency, cn } from './lib/utils'
import { getErrorMessage } from '../errorMessage'

// 「已到期」分頁包含活動結束自動到期（expired）與平台核准停用（disabled）的優惠碼，
// 兩種都是不能再使用的優惠碼。優惠碼在核准接案時就會自動啟用，所以不另外列「尚未啟用」分頁。
// 廠商不能直接停用或啟用優惠碼（等於單方面終止跟 KOC 的合作），停用要填理由送平台審核。

// 停用理由長度限制，跟後端 views/coupon_disable.py 一致
const DISABLE_REASON_MIN = 10
const DISABLE_REASON_MAX = 500
const couponStatusFilters = ['all', 'active', 'expired']

const couponStatusLabels = {
  all: '全部',
  active: '啟用中',
  expired: '已到期'
}

const missionStageLabels = {
  pending: '等待開始',
  writing: '撰寫文案',
  reviewing: '文案確認中',
  publishing: '等待發布',
  promoting: '推廣中',
  completed: '任務完成'
}

function CouponBadge({ status }) {
  const config = {
    active: {
      label: '啟用中',
      cls: 'bg-brand-soft text-brand',
      dot: 'bg-brand'
    },
    inactive: {
      label: '尚未啟用',
      cls: 'bg-cream text-muted',
      dot: 'bg-muted'
    },
    expired: {
      label: '已到期',
      cls: 'bg-red-50 text-red-600',
      dot: 'bg-red-500'
    },
    disabled: {
      label: '已停用（平台核准）',
      cls: 'bg-red-50 text-red-600',
      dot: 'bg-red-500'
    }
  }

  const current = config[status] || {
    label: status || '未知',
    cls: 'bg-mist text-muted',
    dot: 'bg-muted/50'
  }

  return (
    <span
      className={cn(
        `
          inline-flex items-center gap-1.5
          px-2.5 sm:px-3 py-1 sm:py-1.5 rounded-full
          text-[10px] sm:text-[11px] font-bold whitespace-nowrap
        `,
        current.cls
      )}
    >
      <span className={cn('w-1.5 h-1.5 rounded-full', current.dot)} />
      {current.label}
    </span>
  )
}

function MissionStageBadge({ stage }) {
  const config = {
    pending: 'bg-mist text-muted',
    writing: 'bg-[#FFF8E7] text-[#9A6700]',
    reviewing: 'bg-brand-soft text-brand',
    publishing: 'bg-cream text-ink',
    promoting: 'bg-brand-soft text-brand',
    completed: 'bg-green-50 text-green-700'
  }

  return (
    <span
      className={cn(
        `
          inline-flex px-2 sm:px-2.5 py-1
          rounded-md text-[10px]
          font-bold tracking-wider whitespace-nowrap
        `,
        config[stage] || 'bg-mist text-muted'
      )}
    >
      {missionStageLabels[stage] || stage || '未知'}
    </span>
  )
}

function SummaryCard({ icon: Icon, label, value, compact = false }) {
  return (
    <div
      className={cn(
        'bg-white border border-edge shadow-sm flex flex-col justify-between',
        compact ? 'rounded-xl p-3 sm:p-4' : 'rounded-2xl p-4 sm:p-5'
      )}
    >
      <div
        className={cn(
          'flex items-center gap-1.5 font-bold text-muted',
          compact
            ? 'text-[10px] sm:text-[11px] mb-1.5 sm:mb-2'
            : 'text-[11px] sm:text-xs gap-2 mb-2 sm:mb-3'
        )}
      >
        <Icon size={compact ? 13 : 15} className="shrink-0" />
        <span className="truncate">{label}</span>
      </div>

      <div
        className={cn(
          'font-black text-ink truncate',
          compact ? 'text-base sm:text-lg' : 'text-xl sm:text-2xl'
        )}
      >
        {value}
      </div>
    </div>
  )
}

// 停用申請的審核狀態（列表上的小標籤與詳情內的說明共用）
function DisableRequestTag({ request }) {
  if (!request || request.status !== 'pending') return null
  return (
    <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full bg-[#FFF8E7] text-[#9A6700] text-[10px] font-bold whitespace-nowrap">
      <Clock size={11} />
      停用確認中
    </span>
  )
}

function DisableRequestStatus({ request }) {
  if (!request) return null

  const tone = {
    pending: 'bg-[#FFF8E7] border-[#F3D58A] text-[#9A6700]',
    approved: 'bg-red-50 border-red-200 text-red-700',
    rejected: 'bg-mist border-edge text-ink'
  }[request.status] || 'bg-mist border-edge text-ink'

  const title = {
    pending: '停用申請確認中',
    approved: '平台已核准停用',
    rejected: '平台未核准停用，優惠碼維持啟用'
  }[request.status] || request.status_label

  return (
    <div className={cn('border rounded-xl px-4 py-3 space-y-1.5', tone)}>
      <div className="flex items-center justify-between gap-3">
        <span className="text-xs sm:text-sm font-black">{title}</span>
        <span className="text-[10px] font-bold opacity-70 shrink-0">
          {request.created_at
            ? new Date(request.created_at).toLocaleString('zh-TW')
            : ''}
        </span>
      </div>
      <div className="text-[11px] sm:text-xs font-bold leading-relaxed break-words">
        您的停用理由：{request.reason}
      </div>
      {request.review_note && (
        <div className="text-[11px] sm:text-xs font-bold leading-relaxed break-words">
          平台說明：{request.review_note}
        </div>
      )}
    </div>
  )
}

function DisableRequestForm({ submitting, onCancel, onSubmit }) {
  const [reason, setReason] = useState('')
  const trimmed = reason.trim()
  const tooShort = trimmed.length < DISABLE_REASON_MIN

  return (
    <div className="border border-red-200 bg-red-50/60 rounded-2xl p-4 space-y-3">
      <div>
        <div className="text-sm font-black text-ink">申請停用優惠碼</div>
        <p className="text-[11px] sm:text-xs font-bold text-muted mt-1 leading-relaxed">
          停用優惠碼等於終止與這位 KOC 的推廣合作，需要平台確認。請具體說明原因（例如內容有損企業形象），
          平台確認後優惠碼才會停用，確認期間優惠碼仍可使用。
        </p>
      </div>

      <textarea
        value={reason}
        onChange={event => setReason(event.target.value.slice(0, DISABLE_REASON_MAX))}
        rows={4}
        placeholder={`停用理由（至少 ${DISABLE_REASON_MIN} 個字）`}
        className="w-full bg-white border border-edge rounded-xl px-3 py-2.5 text-sm text-ink outline-none focus:border-brand resize-y"
      />

      <div className="flex items-center justify-between gap-3">
        <span className={cn('text-[10px] font-bold', tooShort ? 'text-muted' : 'text-brand')}>
          {trimmed.length} / {DISABLE_REASON_MAX}
        </span>
        <div className="flex gap-2">
          <button
            type="button"
            onClick={onCancel}
            disabled={submitting}
            className="px-4 py-2 rounded-full border border-edge bg-white text-xs sm:text-sm font-bold text-ink hover:bg-cream disabled:opacity-50"
          >
            取消
          </button>
          <button
            type="button"
            disabled={submitting || tooShort}
            onClick={() => onSubmit(trimmed)}
            className="inline-flex items-center gap-2 px-4 py-2 rounded-full bg-red-600 text-white text-xs sm:text-sm font-bold hover:bg-red-700 disabled:opacity-50"
          >
            {submitting ? <Loader2 size={14} className="animate-spin" /> : <PowerOff size={14} />}
            送出申請
          </button>
        </div>
      </div>
    </div>
  )
}

function CouponDetailModal({
  coupon,
  updating,
  requestFormOpen,
  onOpenRequestForm,
  onCloseRequestForm,
  onClose,
  onRequestDisable,
  onCopy,
  copied
}) {
  if (!coupon) return null

  const pendingRequest = coupon.disableRequest?.status === 'pending'
  const canRequestDisable = coupon.status === 'active' && !pendingRequest

  return (
    <div className="fixed inset-0 z-[100] flex items-center justify-center p-2 sm:p-4">
      <div
        className="absolute inset-0 bg-ink/50 backdrop-blur-sm"
        onClick={onClose}
      />

      <div className="relative w-full max-w-2xl max-h-[95vh] sm:max-h-[90vh] overflow-y-auto bg-white rounded-[1.5rem] sm:rounded-[2rem] border border-edge shadow-2xl">
        <div className="sticky top-0 z-10 flex items-start justify-between gap-3 px-4 sm:px-6 py-4 sm:py-5 bg-mist border-b border-edge">
          <div className="min-w-0">
            <h2 className="text-lg sm:text-xl font-display font-bold text-ink">
              優惠碼詳細資訊
            </h2>

            <div className="text-[11px] sm:text-sm font-bold text-muted mt-0.5 sm:mt-1 truncate max-w-[200px] sm:max-w-[400px]">
              {coupon.campaignName}
            </div>
          </div>

          <button
            type="button"
            onClick={onClose}
            className="p-2 rounded-full text-muted hover:bg-edge hover:text-ink -mr-2 sm:mr-0 shrink-0"
          >
            <X size={19} />
          </button>
        </div>

        <div className="p-4 sm:p-6 space-y-4 sm:space-y-5">
          <div className="bg-brand-soft border border-brand/20 rounded-2xl p-4">
            <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2 sm:gap-3 mb-3">
              <span className="text-[11px] sm:text-xs font-bold text-brand uppercase tracking-widest">
                優惠碼
              </span>

              <div className="flex flex-wrap items-center gap-2">
                <CouponBadge status={coupon.status} />
                <MissionStageBadge stage={coupon.stage} />
              </div>
            </div>

            <button
              type="button"
              onClick={() => onCopy(coupon.promotionCode)}
              className="flex items-center justify-between gap-4 w-full bg-white border border-edge hover:border-brand rounded-xl px-3 sm:px-4 py-2.5 sm:py-3 transition-colors"
            >
              <span className="text-base sm:text-lg font-mono font-black text-ink">
                {coupon.promotionCode}
              </span>

              {copied === coupon.promotionCode ? (
                <Check size={17} className="text-brand shrink-0" />
              ) : (
                <Copy size={17} className="text-muted shrink-0" />
              )}
            </button>
          </div>

          <div className="border border-edge rounded-2xl divide-y divide-edge overflow-hidden">
            <div className="grid grid-cols-1 sm:grid-cols-2 sm:divide-x divide-y sm:divide-y-0 divide-edge">
              <div className="min-w-0 px-4 py-3 flex items-center justify-between gap-3">
                <span className="text-[11px] sm:text-xs font-bold text-muted shrink-0">
                  KOC
                </span>
                <span className="text-xs sm:text-sm font-bold text-ink truncate">
                  {coupon.kocId}
                </span>
              </div>

              <div className="min-w-0 px-4 py-3 flex items-center justify-between gap-3">
                <span className="text-[11px] sm:text-xs font-bold text-muted shrink-0">
                  活動
                </span>
                <span className="text-xs sm:text-sm font-bold text-ink truncate">
                  {coupon.campaignName}
                </span>
              </div>
            </div>

            <div className="px-4 py-3 flex items-center justify-between gap-3">
              <span className="text-[11px] sm:text-xs font-bold text-muted shrink-0">
                優惠碼到期日
              </span>

              {coupon.campaignEndDate ? (
                <span
                  className={cn(
                    'text-xs sm:text-sm font-bold',
                    new Date(coupon.campaignEndDate) < new Date()
                      ? 'text-[#D93025]'
                      : 'text-ink'
                  )}
                >
                  {new Date(coupon.campaignEndDate).toLocaleDateString(
                    'zh-TW'
                  )}
                  {new Date(coupon.campaignEndDate) < new Date() &&
                    '（已過期）'}
                </span>
              ) : (
                <span className="text-xs sm:text-sm font-bold text-muted">
                  —
                </span>
              )}
            </div>

            <div className="px-4 py-3">
              <div className="text-[11px] sm:text-xs font-bold text-muted mb-1 sm:mb-2">
                KOC 發布連結
              </div>

              {coupon.contentUrl ? (
                <a
                  href={coupon.contentUrl}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="block text-xs sm:text-sm font-bold text-brand break-all hover:underline"
                >
                  {coupon.contentUrl}
                </a>
              ) : (
                <div className="text-xs sm:text-sm font-bold text-muted">
                  KOC 尚未提交發布連結
                </div>
              )}

              {coupon.linkSubmittedTime && (
                <div className="mt-1.5 sm:mt-2 text-[10px] sm:text-[11px] font-bold text-muted">
                  提交時間：
                  {new Date(coupon.linkSubmittedTime).toLocaleString(
                    'zh-TW'
                  )}
                </div>
              )}
            </div>
          </div>

          <div className="grid grid-cols-2 gap-3 sm:gap-4">
            <SummaryCard
              compact
              icon={Ticket}
              label="優惠類型"
              value={
                coupon.discountType === 'fixed'
                  ? formatCurrency(coupon.discountValue)
                  : `${coupon.discountValue}%`
              }
            />

            <SummaryCard
              compact
              icon={ShoppingBag}
              label="使用次數"
              value={coupon.usageCount}
            />
          </div>

          <DisableRequestStatus request={coupon.disableRequest} />

          {requestFormOpen && canRequestDisable && (
            <DisableRequestForm
              submitting={updating}
              onCancel={onCloseRequestForm}
              onSubmit={reason => onRequestDisable(coupon, reason)}
            />
          )}

          <div className="bg-mist border border-edge rounded-xl px-4 py-3 text-[10px] sm:text-xs font-bold text-muted leading-relaxed flex gap-2">
            <AlertCircle size={14} className="shrink-0 mt-0.5" />
            <span>
              優惠碼在廠商核准接案申請時即會自動啟用，KOC 不需要等上傳作品連結。
              若需停用，請送出停用申請由平台確認，廠商無法直接停用或重新啟用。
            </span>
          </div>
        </div>

        <div className="px-4 sm:px-6 py-4 sm:py-5 border-t border-edge bg-mist flex flex-col sm:flex-row sm:flex-wrap justify-end gap-2 sm:gap-3 shrink-0">
          <button
            type="button"
            onClick={onClose}
            className="px-5 py-2.5 rounded-full border border-edge bg-white text-sm font-bold text-ink hover:bg-cream w-full sm:w-auto order-3 sm:order-1"
          >
            關閉
          </button>

          {canRequestDisable && !requestFormOpen && (
            <button
              type="button"
              disabled={updating}
              onClick={onOpenRequestForm}
              className="inline-flex items-center justify-center gap-2 px-5 py-2.5 rounded-full border border-red-200 bg-red-50 text-sm font-bold text-red-600 hover:bg-red-600 hover:text-white disabled:opacity-50 w-full sm:w-auto order-2"
            >
              <PowerOff size={15} />
              申請停用優惠碼
            </button>
          )}
        </div>
      </div>
    </div>
  )
}

export default function KocManagement() {
  const { toast } = useToast()

  const vendorId = localStorage.getItem('vendor_id')

  const [coupons, setCoupons] = useState([])
  const [search, setSearch] = useState('')
  const [statusFilter, setStatusFilter] = useState('all')
  const [expanded, setExpanded] = useState({})
  const [copied, setCopied] = useState(null)
  const [selectedCoupon, setSelectedCoupon] = useState(null)
  const [loading, setLoading] = useState(true)
  const [updating, setUpdating] = useState(false)
  const [requestFormOpen, setRequestFormOpen] = useState(false)
  const [error, setError] = useState('')

  useEffect(() => {
    async function loadCoupons() {
      if (!vendorId) {
        setError('尚未登入廠商帳號')
        setLoading(false)
        return
      }

      try {
        setLoading(true)
        setError('')

        const response = await getVendorCouponUsage(
          vendorId,
          '',
          statusFilter === 'all' ? '' : statusFilter
        )

        if (response.data?.success === false) {
          throw new Error(response.data.err || '優惠碼資料載入失敗')
        }

        setCoupons(
          (response.data?.coupons || []).map(coupon => ({
            couponId: coupon.coupon_id,
            promotionCode: coupon.promotion_code,
            discountType: coupon.discount_type || 'percentage',
            discountValue: Number(coupon.discount_value || 0),
            status: coupon.status,
            usageCount: Number(coupon.usage_count || 0),
            kocMissionId: coupon.kocmission_id,
            kocId: coupon.koc_id,
            stage: coupon.stage,
            contentUrl: coupon.content_url || '',
            linkSubmissionStatus: coupon.link_submission_status || '',
            linkSubmittedTime: coupon.link_submitted_time || null,
            applicationId: coupon.application_id,
            campaignId: coupon.campaign_id,
            campaignName: coupon.campaign_name || '未命名活動',
            campaignEndDate: coupon.campaign_end_date || null,
            // 最新一筆停用申請（沒有申請過是 null）
            disableRequest: coupon.disable_request || null
          }))
        )
      } catch (error) {
        console.error('優惠碼資料載入失敗：', error)
        setError(
          getErrorMessage(error, '優惠碼資料載入失敗')
        )
      } finally {
        setLoading(false)
      }
    }

    loadCoupons()
  }, [vendorId, statusFilter])

  const groupedKocs = useMemo(() => {
    const groupMap = {}

    coupons.forEach(coupon => {
      const kocId = coupon.kocId || '未知 KOC'

      if (!groupMap[kocId]) {
        groupMap[kocId] = {
          kocId,
          name: kocId,
          coupons: [],
          totalUsage: 0,
          activeCouponCount: 0
        }
      }

      groupMap[kocId].coupons.push(coupon)
      groupMap[kocId].totalUsage += coupon.usageCount

      if (coupon.status === 'active') {
        groupMap[kocId].activeCouponCount += 1
      }
    })

    return Object.values(groupMap).filter(koc => {
      const keyword = search.trim().toLowerCase()

      if (!keyword) return true

      const matchesKoc = koc.kocId.toLowerCase().includes(keyword)

      const matchesCoupon = koc.coupons.some(
        coupon =>
          coupon.promotionCode?.toLowerCase().includes(keyword) ||
          coupon.campaignName?.toLowerCase().includes(keyword)
      )

      return matchesKoc || matchesCoupon
    })
  }, [coupons, search])

  const totals = useMemo(
    () => ({
      kocs: groupedKocs.length,
      coupons: coupons.length,
      usage: coupons.reduce((sum, coupon) => sum + coupon.usageCount, 0)
    }),
    [coupons, groupedKocs]
  )

  function toggleExpand(kocId) {
    setExpanded(previous => ({
      ...previous,
      [kocId]: !previous[kocId]
    }))
  }

  async function copyCode(code) {
    try {
      await navigator.clipboard.writeText(code)
    } catch {
      // 瀏覽器不支援時不阻擋操作
    }

    setCopied(code)

    setTimeout(() => {
      setCopied(null)
    }, 1500)
  }

  function openCoupon(coupon) {
    setRequestFormOpen(false)
    setSelectedCoupon(coupon)
  }

  async function handleRequestDisable(coupon, reason) {
    try {
      setUpdating(true)
      setError('')

      const response = await requestVendorCouponDisable({
        vendor_id: vendorId,
        coupon_id: coupon.couponId,
        reason
      })

      if (response.data?.success === false) {
        throw new Error(response.data.err || '停用申請送出失敗')
      }

      const disableRequest = response.data?.disable_request || {
        status: 'pending',
        reason,
        review_note: '',
        created_at: new Date().toISOString()
      }

      setCoupons(previous =>
        previous.map(item =>
          item.couponId === coupon.couponId
            ? { ...item, disableRequest }
            : item
        )
      )

      setSelectedCoupon(previous =>
        previous && previous.couponId === coupon.couponId
          ? { ...previous, disableRequest }
          : previous
      )

      setRequestFormOpen(false)
      toast.success('已送出停用申請，平台確認後會通知您')
    } catch (error) {
      toast.error(
        getErrorMessage(error, '停用申請送出失敗')
      )
    } finally {
      setUpdating(false)
    }
  }

  if (loading) {
    return (
      <div className="py-24 text-center">
        <div className="inline-flex items-center gap-2 text-sm font-bold text-muted">
          <Loader2 size={18} className="animate-spin" />
          KOC 與優惠碼資料載入中...
        </div>
      </div>
    )
  }

  return (
    <div className="space-y-6 sm:space-y-8 animate-in fade-in duration-300 p-4 sm:p-0">
      
      {/* 頂部數據卡片 */}
      <div className="grid grid-cols-1 sm:grid-cols-3 gap-3 sm:gap-4">
        <SummaryCard icon={Users} label="KOC 數量" value={totals.kocs} />
        <SummaryCard icon={Ticket} label="優惠碼數量" value={totals.coupons} />
        <SummaryCard icon={ShoppingBag} label="使用次數" value={totals.usage} />
      </div>

      {/* 搜尋與過濾列 */}
      <div className="flex flex-col sm:flex-row items-start sm:items-center gap-3 sm:gap-4 flex-wrap w-full">
        {/* 手機版橫向滾動頁籤 */}
        <div className="flex gap-2 p-1 bg-edge/30 rounded-full w-full sm:w-auto overflow-x-auto scrollbar-hide shrink-0">
          {couponStatusFilters.map(status => (
            <button
              key={status}
              type="button"
              onClick={() => setStatusFilter(status)}
              className={cn(
                `
                  px-4 sm:px-5 py-2 rounded-full
                  text-[13px] sm:text-sm font-bold
                  whitespace-nowrap transition-all
                `,
                statusFilter === status
                  ? 'bg-brand text-white shadow-sm'
                  : 'text-muted hover:text-ink'
              )}
            >
              {couponStatusLabels[status]}
            </button>
          ))}
        </div>

        <div className="flex items-center gap-2 sm:gap-3 bg-white border border-edge rounded-full px-4 sm:px-5 py-2.5 w-full sm:w-72 sm:ml-auto focus-within:border-brand shadow-sm">
          <Search size={16} className="text-muted shrink-0" />
          <input
            value={search}
            onChange={event => setSearch(event.target.value)}
            placeholder="搜尋 KOC、活動或優惠碼…"
            className="bg-transparent text-sm text-ink placeholder:text-muted/60 outline-none w-full font-bold"
          />
        </div>
      </div>

      {error && (
        <div className="bg-red-50 border border-red-200 rounded-2xl px-5 py-4 text-sm font-bold text-red-600">
          {error}
        </div>
      )}

      {/* 優惠碼表格 */}
      <div className="bg-white rounded-[1.5rem] sm:rounded-[2rem] border border-edge shadow-sm overflow-hidden w-full">
        <div className="overflow-x-auto w-full">
          <table className="w-full text-left border-collapse min-w-[800px]">
            <thead>
              <tr className="bg-mist border-b border-edge">
                {[
                  'KOC',
                  '參與任務',
                  '優惠碼',
                  '總使用次數',
                  '推廣狀態',
                  ''
                ].map(header => (
                  <th
                    key={header}
                    className="p-4 sm:p-5 text-[11px] sm:text-xs font-bold text-muted tracking-widest whitespace-nowrap"
                  >
                    {header}
                  </th>
                ))}
              </tr>
            </thead>

            <tbody className="divide-y divide-edge">
              {groupedKocs.length > 0 ? (
                groupedKocs.map(koc => {
                  const isExpanded = expanded[koc.kocId]

                  return (
                    <React.Fragment key={koc.kocId}>
                      {/* 母資料列 (KOC) */}
                      <tr
                        onClick={() => toggleExpand(koc.kocId)}
                        className={cn(
                          `
                            cursor-pointer transition-colors hover:bg-mist
                          `,
                          isExpanded ? 'bg-cream/50' : ''
                        )}
                      >
                        <td className="p-4 sm:p-5">
                          <div className="flex items-center gap-3 sm:gap-4">
                            <Avatar name={koc.name} size="sm" />
                            <div>
                              <div className="text-sm font-bold text-ink">
                                {koc.name}
                              </div>
                              <div className="text-[10px] font-bold text-muted font-mono mt-1">
                                {koc.kocId}
                              </div>
                            </div>
                          </div>
                        </td>

                        <td className="p-4 sm:p-5">
                          <span className="px-2.5 sm:px-3 py-1 sm:py-1.5 rounded-md font-bold text-[11px] sm:text-xs bg-brand-soft text-brand whitespace-nowrap">
                            {koc.coupons.length} 個任務
                          </span>
                        </td>

                        <td className="p-4 sm:p-5 text-sm font-black text-ink">
                          {koc.coupons.length}
                        </td>

                        <td className="p-4 sm:p-5 text-sm font-black text-ink">
                          {koc.totalUsage}
                        </td>

                        <td className="p-4 sm:p-5">
                          <span
                            className={cn(
                              `
                                inline-flex items-center px-2.5 sm:px-3 py-1 sm:py-1.5
                                rounded-full text-[10px] sm:text-[11px] font-bold whitespace-nowrap
                              `,
                              koc.activeCouponCount > 0
                                ? 'bg-brand-soft text-brand'
                                : 'bg-cream text-muted'
                            )}
                          >
                            {koc.activeCouponCount > 0 ? '推廣中' : '未推廣'}
                          </span>
                        </td>

                        <td className="p-4 sm:p-5 text-muted">
                          <div className="p-1.5 rounded-full w-fit hover:bg-edge">
                            {isExpanded ? (
                              <ChevronUp size={16} />
                            ) : (
                              <ChevronDown size={16} />
                            )}
                          </div>
                        </td>
                      </tr>

                      {/* 子資料列 (各個優惠碼/任務) */}
                      {isExpanded &&
                        koc.coupons.map(coupon => (
                          <tr
                            key={coupon.couponId}
                            className="bg-mist/80"
                          >
                            <td className="p-3 sm:p-4 pl-12 sm:pl-20">
                              <div className="text-[11px] sm:text-xs font-bold text-ink truncate max-w-[150px] sm:max-w-xs">
                                {coupon.campaignName}
                              </div>
                              <div className="text-[9px] sm:text-[10px] font-mono text-muted mt-1">
                                任務 #{coupon.kocMissionId}
                              </div>
                            </td>

                            <td className="p-3 sm:p-4">
                              <MissionStageBadge stage={coupon.stage} />
                            </td>

                            <td className="p-3 sm:p-4">
                              <button
                                type="button"
                                onClick={() => openCoupon(coupon)}
                                className="flex items-center justify-between gap-2 sm:gap-3 bg-white border border-edge hover:border-brand rounded-xl px-3 sm:px-4 py-1.5 sm:py-2 text-[11px] sm:text-xs font-mono font-bold text-ink transition-all shadow-sm w-full sm:w-auto"
                              >
                                <span>{coupon.promotionCode}</span>
                                <Ticket
                                  size={14}
                                  className="text-brand shrink-0"
                                />
                              </button>
                            </td>

                            <td className="p-3 sm:p-4 text-xs sm:text-sm font-bold text-ink">
                              {coupon.usageCount}
                            </td>

                            <td className="p-3 sm:p-4">
                              <div className="flex flex-col items-start gap-1">
                                <CouponBadge status={coupon.status} />
                                <DisableRequestTag request={coupon.disableRequest} />
                              </div>
                            </td>

                            <td className="p-3 sm:p-4">
                              <button
                                type="button"
                                onClick={() => openCoupon(coupon)}
                                className="text-[11px] sm:text-xs font-bold text-brand hover:underline whitespace-nowrap"
                              >
                                查看詳情
                              </button>
                            </td>
                          </tr>
                        ))}
                    </React.Fragment>
                  )
                })
              ) : (
                <tr>
                  <td
                    colSpan={6}
                    className="py-20 text-center text-xs sm:text-sm font-bold text-muted"
                  >
                    目前沒有符合條件的 KOC 或優惠碼資料
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </div>

      <CouponDetailModal
        coupon={selectedCoupon}
        updating={updating}
        copied={copied}
        onCopy={copyCode}
        requestFormOpen={requestFormOpen}
        onOpenRequestForm={() => setRequestFormOpen(true)}
        onCloseRequestForm={() => setRequestFormOpen(false)}
        onClose={() => {
          setRequestFormOpen(false)
          setSelectedCoupon(null)
        }}
        onRequestDisable={handleRequestDisable}
      />
    </div>
  )
}