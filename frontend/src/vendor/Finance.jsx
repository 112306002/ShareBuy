import React, {
  useCallback,
  useEffect,
  useMemo,
  useState,
} from 'react'

import {
  AlertCircle,
  ArrowDownLeft,
  CalendarClock,
  CheckCircle2,
  Clock3,
  Download,
  Landmark,
  Loader2,
  WalletCards,
  X,
} from 'lucide-react'

import { useToast } from './components/ui/Toast'

import {
  getVendorReceivableOverview,
  getVendorReceivables,
  downloadVendorReportCsv,
  toDateInputValue,
} from '../api/vendor'
import { getErrorMessage } from '../errorMessage'


// 匯出貨款明細 CSV：日期依「訂單完成、開始計算貨款」的時間，後端單次最多 366 天
const EXPORT_MAX_DAYS = 366

const SETTLEMENT_EXPORT_GROUPS = [
  { key: 'all', label: '全部貨款' },
  { key: 'unpaid', label: '尚未撥款' },
  { key: 'paid', label: '已撥款' },
  { key: 'refunded', label: '已退款／取消' },
]

const defaultExportRange = () => {
  const today = new Date()
  const start = new Date(today.getFullYear(), today.getMonth(), 1)
  return { start: toDateInputValue(start), end: toDateInputValue(today) }
}


// 金流頁的匯出列：選日期區間與貨款狀態，匯出每張訂單一列的貨款明細
function SettlementExport({ vendorId }) {
  const { toast } = useToast()
  const initial = useMemo(defaultExportRange, [])
  const [startDate, setStartDate] = useState(initial.start)
  const [endDate, setEndDate] = useState(initial.end)
  const [group, setGroup] = useState('all')
  const [exporting, setExporting] = useState(false)

  const spanDays =
    startDate && endDate
      ? Math.round(
          (new Date(`${endDate}T00:00:00`) - new Date(`${startDate}T00:00:00`)) / 86400000
        ) + 1
      : 0
  const invalid = !startDate || !endDate || startDate > endDate
  const tooLong = spanDays > EXPORT_MAX_DAYS

  const handleExport = async () => {
    if (invalid || tooLong) return
    try {
      setExporting(true)
      await downloadVendorReportCsv(vendorId, 'settlement', {
        startDate,
        endDate,
        statusGroup: group === 'all' ? '' : group,
      })
      toast.success('貨款明細 CSV 已下載')
    } catch (err) {
      toast.error(getErrorMessage(err, 'CSV 匯出失敗'))
    } finally {
      setExporting(false)
    }
  }

  return (
    <div className="rounded-[1.5rem] border border-edge bg-white p-4 sm:p-5">
      <div className="flex flex-col gap-3 lg:flex-row lg:items-end">
        <div className="lg:mr-auto">
          <p className="text-sm font-black text-ink">匯出貨款明細</p>
          <p className="mt-1 text-[10px] text-muted sm:text-[11px]">
            依訂單完成（開始計算貨款）的日期篩選，每張訂單一列，含月結月份與撥款時間
          </p>
        </div>

        <div className="flex items-center gap-2">
          <input
            type="date"
            value={startDate}
            max={endDate || undefined}
            onChange={event => setStartDate(event.target.value)}
            className="flex-1 rounded-xl border border-edge bg-mist px-3 py-2 text-xs font-bold text-ink outline-none focus:border-brand sm:flex-none sm:text-sm"
          />
          <span className="text-xs text-muted">～</span>
          <input
            type="date"
            value={endDate}
            min={startDate || undefined}
            onChange={event => setEndDate(event.target.value)}
            className="flex-1 rounded-xl border border-edge bg-mist px-3 py-2 text-xs font-bold text-ink outline-none focus:border-brand sm:flex-none sm:text-sm"
          />
        </div>

        <div className="flex items-center gap-2">
          <select
            value={group}
            onChange={event => setGroup(event.target.value)}
            className="flex-1 rounded-xl border border-edge bg-mist px-3 py-2 text-xs font-bold text-ink outline-none focus:border-brand sm:flex-none sm:text-sm"
          >
            {SETTLEMENT_EXPORT_GROUPS.map(item => (
              <option key={item.key} value={item.key}>
                {item.label}
              </option>
            ))}
          </select>

          <button
            type="button"
            disabled={exporting || invalid || tooLong}
            onClick={handleExport}
            className="inline-flex shrink-0 items-center justify-center gap-2 rounded-full border border-edge bg-white px-4 py-2 text-xs font-bold text-ink hover:bg-cream disabled:cursor-not-allowed disabled:opacity-50 sm:text-sm"
          >
            {exporting ? <Loader2 size={14} className="animate-spin" /> : <Download size={14} />}
            匯出 CSV
          </button>
        </div>
      </div>

      {(invalid || tooLong) && (
        <p className="mt-2 text-[10px] font-bold text-brand sm:text-[11px]">
          {tooLong ? `日期區間最長 ${EXPORT_MAX_DAYS} 天` : '請選擇正確的日期區間（開始日期不能晚於結束日期）'}
        </p>
      )}
    </div>
  )
}


const money = value =>
  `NT$ ${Number(value || 0).toLocaleString(
    'zh-TW',
    {
      minimumFractionDigits: 0,
      maximumFractionDigits: 2,
    }
  )}`


const dateText = value => {
  if (!value) return '—'

  const date = new Date(value)

  if (Number.isNaN(date.getTime())) {
    return String(value)
  }

  return date.toLocaleDateString('zh-TW', {
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
  })
}


const dateTimeText = value => {
  if (!value) return '—'

  const date = new Date(value)

  if (Number.isNaN(date.getTime())) {
    return String(value)
  }

  return date.toLocaleString('zh-TW', {
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
  })
}


const monthLabel = value => {
  if (!value) return '—'

  const [year, month] =
    String(value).split('-')

  if (!year || !month) {
    return String(value)
  }

  return `${year} 年 ${Number(month)} 月`
}


const BATCH_STATUS = {
  draft: {
    label: '月結建立中',
    style:
      'bg-mist text-muted',
  },

  ready: {
    label: '待撥款',
    style:
      'bg-cream text-gold-ink',
  },

  paid: {
    label: '已撥款',
    style:
      'bg-[#EEF7F0] text-[#2F6F45]',
  },

  failed: {
    label: '撥款失敗',
    style:
      'bg-[#FFF0F0] text-[#D93025]',
  },

  cancelled: {
    label: '已取消',
    style:
      'bg-mist text-muted',
  },

  adjusted: {
    label: '已調整',
    style:
      'bg-mist text-muted',
  },
}


const RECEIVABLE_STATUS = {
  pending: {
    label: '等待結算資格',
    style:
      'bg-white border border-edge text-muted',
  },

  cost_missing: {
    label: '待平台設定成本價',
    style:
      'bg-brand-soft text-brand',
  },

  eligible: {
    label: '等待月結',
    style:
      'bg-cream text-gold-ink',
  },

  included: {
    label: '已納入月結',
    style:
      'bg-brand-soft text-brand',
  },

  paid: {
    label: '已撥款',
    style:
      'bg-[#EEF7F0] text-[#2F6F45]',
  },

  refunded: {
    label: '已退款',
    style:
      'bg-[#FFF0F0] text-[#D93025]',
  },

  cancelled: {
    label: '已取消',
    style:
      'bg-mist text-muted',
  },

  adjusted: {
    label: '已調整',
    style:
      'bg-mist text-muted',
  },
}


// 一筆貨款怎麼算出來的：每個品項 件數 × 成本價（訂單完成當下的成本價）
function ReceivableItems({ items }) {
  if (!items?.length) return null

  return (
    <div className="mt-2 space-y-1">
      {items.map((line, index) => {
        const billedQty = Math.max(0, line.quantity - (line.refunded_quantity || 0))
        return (
          <div
            key={`${line.product_name}-${index}`}
            className="flex flex-wrap items-baseline gap-x-2 text-[10px] text-muted"
          >
            <span className="min-w-0 font-bold text-ink [overflow-wrap:anywhere]">{line.product_name}</span>
            {line.unit_cost === null ? (
              <span className="font-bold text-brand">成本價待平台設定</span>
            ) : (
              <span>
                {billedQty} 件 × {money(line.unit_cost)} = {money(line.line_amount)}
              </span>
            )}
            {line.refunded_quantity > 0 && (
              <span className="text-[#D93025]">（已退 {line.refunded_quantity} 件）</span>
            )}
          </div>
        )
      })}
    </div>
  )
}


// 貨款扣除項目：退貨扣回貨款、退貨運費、金流手續費
function DeductionList({ items }) {
  return (
    <div className="divide-y divide-edge">
      {items.map(item => (
        <div key={item.adjustment_id} className="flex items-center justify-between gap-4 px-5 py-3">
          <div className="min-w-0">
            <p className="text-[11px] font-bold text-ink">{item.type_label}</p>
            <p className="truncate text-[10px] text-muted">{item.note}</p>
          </div>
          <p className="shrink-0 text-xs font-black text-[#D93025]">
            − {money(item.amount)}
          </p>
        </div>
      ))}
    </div>
  )
}


function Badge({
  status,
  type = 'batch',
}) {
  let map = BATCH_STATUS

  if (type === 'receivable') {
    map = RECEIVABLE_STATUS
  }

  const config =
    map[status] || {
      label: status || '未知',
      style:
        'bg-mist text-muted',
    }

  return (
    <span
      className={`inline-flex items-center rounded-full px-2.5 py-1 text-[10px] font-bold whitespace-nowrap ${config.style}`}
    >
      {config.label}
    </span>
  )
}


function SummaryCard({
  label,
  value,
  hint,
  icon: Icon,
  emphasis = false,
}) {
  return (
    <div
      className={`min-w-0 rounded-[1.5rem] border p-5 ${
        emphasis
          ? 'border-edge bg-cream'
          : 'border-edge bg-white'
      }`}
    >
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <p className="text-[10px] font-bold tracking-wider text-muted sm:text-xs">
            {label}
          </p>

          <p className="mt-2 text-xl font-black text-ink [overflow-wrap:anywhere] sm:text-2xl">
            {money(value)}
          </p>
        </div>

        <div
          className={`flex h-10 w-10 shrink-0 items-center justify-center rounded-xl ${
            emphasis
              ? 'bg-white text-brand'
              : 'bg-cream text-gold'
          }`}
        >
          <Icon size={18} />
        </div>
      </div>

      {hint && (
        <p className="mt-3 text-[10px] leading-relaxed text-muted sm:text-[11px]">
          {hint}
        </p>
      )}
    </div>
  )
}


function SectionTitle({
  icon: Icon,
  title,
  description,
  direction,
}) {
  return (
    <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
      <div className="flex min-w-0 items-start gap-3">
        <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-cream text-brand">
          <Icon size={18} />
        </div>

        <div className="min-w-0">
          <h2 className="text-base font-display font-black text-ink sm:text-lg">
            {title}
          </h2>

          <p className="mt-1 text-[11px] leading-relaxed text-muted sm:text-xs">
            {description}
          </p>
        </div>
      </div>

      {direction && (
        <span className="inline-flex self-start rounded-full border border-edge bg-mist px-3 py-1.5 text-[10px] font-bold text-muted">
          {direction}
        </span>
      )}
    </div>
  )
}


function EmptyState({ text }) {
  return (
    <div className="py-12 text-center text-xs font-bold text-muted sm:text-sm">
      {text}
    </div>
  )
}


export default function Finance() {
  const { toast } = useToast()

  const vendorId =
    localStorage.getItem('vendor_id')

  const [loading, setLoading] =
    useState(true)

  const [
    receivableOverview,
    setReceivableOverview,
  ] = useState({
    pending_goods_amount: 0,
    eligible_goods_amount: 0,
    payout_pending_amount: 0,
    paid_goods_amount: 0,

    latest_batch_month: null,
    latest_batch_status: null,
    latest_batch_amount: 0,
    latest_scheduled_payout_date: null,

    hasBankAccount: false,
    bank_display: '未設定',
    bank_account_name: '',
  })

  const [batches, setBatches] =
    useState([])

  const [
    unbatchedReceivables,
    setUnbatchedReceivables,
  ] = useState([])

  const [
    selectedBatch,
    setSelectedBatch,
  ] = useState(null)

  // 還沒扣的調整項（退貨扣回貨款、退貨運費、金流手續費），會在下一張月結單扣除
  const [
    pendingAdjustments,
    setPendingAdjustments,
  ] = useState([])

  const loadData =
    useCallback(async () => {
      if (!vendorId) return

      setLoading(true)

      try {
        const [
          receivableOverviewRes,
          receivableListRes,
        ] = await Promise.all([
          getVendorReceivableOverview(
            vendorId
          ),

          getVendorReceivables(
            vendorId
          ),
        ])

        if (
          receivableOverviewRes.data
            ?.success
        ) {
          setReceivableOverview(
            receivableOverviewRes.data
          )
        }

        if (
          receivableListRes.data
            ?.success
        ) {
          setBatches(
            receivableListRes.data
              .batches || []
          )

          setUnbatchedReceivables(
            receivableListRes.data
              .receivables || []
          )

          setPendingAdjustments(
            receivableListRes.data
              .pending_adjustments || []
          )
        }

      } catch (err) {
        console.error(
          '載入廠商財務資料失敗',
          err
        )

        toast.error(
          err.response?.data?.err ||
            '讀取財務資料失敗，請稍後再試'
        )
      } finally {
        setLoading(false)
      }
    }, [vendorId, toast])


  useEffect(() => {
    loadData()
  }, [loadData])


  const pendingGoodsTotal =
    useMemo(() => {
      return (
        Number(
          receivableOverview
            .pending_goods_amount || 0
        ) +
        Number(
          receivableOverview
            .eligible_goods_amount || 0
        )
      )
    }, [receivableOverview])


  const currentGoodsBatch =
    useMemo(() => {
      if (!batches.length) {
        return null
      }

      return batches[0]
    }, [batches])


  if (!vendorId) {
    return (
      <div className="p-4 sm:p-0">
        <div className="flex items-center gap-2 rounded-2xl border border-[#FFD7D2] bg-[#FFF0F0] p-4 text-sm font-bold text-[#D93025] sm:p-5">
          <AlertCircle
            size={18}
            className="shrink-0"
          />

          找不到廠商登入資訊，請重新登入後再試一次。
        </div>
      </div>
    )
  }


  if (loading) {
    return (
      <div className="flex min-h-[420px] flex-col items-center justify-center gap-3 text-muted">
        <Loader2
          size={28}
          className="animate-spin text-brand"
        />

        <p className="text-sm font-bold">
          財務資料載入中...
        </p>
      </div>
    )
  }


  return (
    <div className="relative space-y-6 p-4 animate-in fade-in duration-300 sm:space-y-8 sm:p-0">
      {/* Header */}
      <div>
        <p className="text-[11px] leading-relaxed text-muted sm:text-xs">
          消費者付款由 ShareBuy 代收，ShareBuy 依跟您談好的商品收貨成本價，
          每月將賣出商品的貨款（件數 × 成本價）匯入您的收款帳戶，不另外收取平台服務費。
        </p>
      </div>

      <SettlementExport vendorId={vendorId} />


      {/* ==================================================
          A. 貨款
      ================================================== */}
      <section className="space-y-5">
        <SectionTitle
          icon={ArrowDownLeft}
          title="貨款"
          description="ShareBuy 依月結單，將符合資格訂單的貨款（件數 × 成本價）撥付給您。"
          direction="ShareBuy → 廠商"
        />

        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
          <SummaryCard
            label="尚待月結貨款"
            value={pendingGoodsTotal}
            hint="包含仍在退貨風險期及已取得資格、等待納入月結的貨款"
            icon={Clock3}
          />

          <SummaryCard
            label="已產生待撥貨款"
            value={
              receivableOverview
                .payout_pending_amount
            }
            hint={
              currentGoodsBatch
                ? `${monthLabel(
                    currentGoodsBatch.month
                  )}目前狀態：${
                    BATCH_STATUS[
                      currentGoodsBatch.status
                    ]?.label ||
                    currentGoodsBatch.status
                  }`
                : '目前尚無待撥月結單'
            }
            icon={WalletCards}
            emphasis
          />

          <SummaryCard
            label="累計已撥貨款"
            value={
              receivableOverview
                .paid_goods_amount
            }
            hint="平台已完成撥付的貨款"
            icon={CheckCircle2}
          />

          <SummaryCard
            label="收款帳戶"
            value={0}
            hint={
              receivableOverview
                .hasBankAccount
                ? `${receivableOverview.bank_display}${
                    receivableOverview
                      .bank_account_name
                      ? `｜${receivableOverview.bank_account_name}`
                      : ''
                  }`
                : '尚未設定收款帳戶，請先至設定頁補充銀行資料'
            }
            icon={Landmark}
          />
        </div>


        {/* 貨款月結列表 */}
        <div className="overflow-hidden rounded-[1.5rem] border border-edge bg-white">
          <div className="border-b border-edge bg-mist px-5 py-4">
            <h3 className="text-sm font-black text-ink">
              貨款月結紀錄
            </h3>

            <p className="mt-1 text-[10px] text-muted">
              每個月份會產生一張貨款月結單，點擊「查看明細」可查看本期包含的訂單。
            </p>
          </div>

          {batches.length === 0 ? (
            <EmptyState
              text="目前尚無貨款月結紀錄"
            />
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full min-w-[880px]">
                <thead className="border-b border-edge">
                  <tr className="text-left text-[10px] font-bold text-muted">
                    <th className="px-5 py-3">
                      月份
                    </th>

                    <th className="px-5 py-3">
                      訂單數
                    </th>

                    <th className="px-5 py-3">
                      本期貨款
                    </th>

                    <th className="px-5 py-3">
                      預計撥款日
                    </th>

                    <th className="px-5 py-3">
                      狀態
                    </th>

                    <th className="px-5 py-3">
                      實際撥款
                    </th>

                    <th className="px-5 py-3">
                      操作
                    </th>
                  </tr>
                </thead>

                <tbody className="divide-y divide-edge">
                  {batches.map(batch => (
                    <tr
                      key={batch.batch_id}
                    >
                      <td className="px-5 py-4 text-xs font-black text-ink">
                        {monthLabel(
                          batch.month
                        )}
                      </td>

                      <td className="px-5 py-4 text-xs font-bold text-ink">
                        {
                          batch.receivable_count
                        }{' '}
                        筆
                      </td>

                      <td className="px-5 py-4 text-xs font-black text-brand">
                        {money(
                          batch.amount_due
                        )}
                      </td>

                      <td className="px-5 py-4 text-[10px] text-muted">
                        {dateText(
                          batch.scheduled_payout_date
                        )}
                      </td>

                      <td className="px-5 py-4">
                        <Badge
                          status={
                            batch.status
                          }
                        />
                      </td>

                      <td className="px-5 py-4 text-[10px] text-muted">
                        {batch.status ===
                        'paid' ? (
                          <>
                            <p>
                              {dateTimeText(
                                batch.paid_at
                              )}
                            </p>

                            {batch.transaction_reference && (
                              <p className="mt-1">
                                交易編號：
                                {
                                  batch.transaction_reference
                                }
                              </p>
                            )}
                          </>
                        ) : (
                          '—'
                        )}
                      </td>

                      <td className="px-5 py-4">
                        <button
                          type="button"
                          onClick={() =>
                            setSelectedBatch(
                              batch
                            )
                          }
                          className="rounded-xl border border-edge bg-white px-3 py-2 text-[10px] font-bold text-ink hover:bg-cream"
                        >
                          查看明細
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>


        {/* 下期將扣除 */}
        {pendingAdjustments.length > 0 && (
          <div className="overflow-hidden rounded-[1.5rem] border border-edge bg-white">
            <div className="border-b border-edge bg-mist px-5 py-4">
              <h3 className="text-sm font-black text-ink">
                下期月結將扣除
              </h3>
              <p className="mt-1 text-[10px] text-muted">
                退貨商品的成本、退貨運費與金流手續費，會在下一張貨款月結單扣除；手續費部分平台會開立發票給您。
              </p>
            </div>
            <DeductionList items={pendingAdjustments} />
          </div>
        )}


        {/* 尚未納入月結 */}
        <div className="overflow-hidden rounded-[1.5rem] border border-edge bg-white">
          <div className="border-b border-edge bg-mist px-5 py-4">
            <h3 className="text-sm font-black text-ink">
              尚未納入月結
            </h3>

            <p className="mt-1 text-[10px] text-muted">
              這些訂單尚在退貨風險期，或已取得資格、等待下一次月結產生。
            </p>
          </div>

          {unbatchedReceivables.length ===
          0 ? (
            <EmptyState
              text="目前沒有等待月結的貨款"
            />
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full min-w-[760px]">
                <thead className="border-b border-edge">
                  <tr className="text-left text-[10px] font-bold text-muted">
                    <th className="px-5 py-3">
                      訂單／品項（件數 × 成本價）
                    </th>

                    <th className="px-5 py-3">
                      貨款
                    </th>

                    <th className="px-5 py-3">
                      可結算時間
                    </th>

                    <th className="px-5 py-3">
                      狀態
                    </th>
                  </tr>
                </thead>

                <tbody className="divide-y divide-edge">
                  {unbatchedReceivables.map(
                    item => (
                      <tr
                        key={
                          item.receivable_id
                        }
                      >
                        <td className="px-5 py-4 text-[10px] font-bold text-ink">
                          {String(
                            item.order_id
                          )}
                          <ReceivableItems items={item.items} />
                        </td>

                        <td className="px-5 py-4 text-xs font-black text-ink">
                          {money(
                            item.amount_due
                          )}
                        </td>

                        <td className="px-5 py-4 text-[10px] text-muted">
                          {dateTimeText(
                            item.eligible_at
                          )}
                        </td>

                        <td className="px-5 py-4">
                          <Badge
                            status={
                              item.status
                            }
                            type="receivable"
                          />
                        </td>
                      </tr>
                    )
                  )}
                </tbody>
              </table>
            </div>
          )}
        </div>
      </section>


      <section className="space-y-5">
        {/* 說明 */}
        <div className="rounded-[1.5rem] border border-edge bg-cream p-5">
          <div className="flex gap-3">
            <CalendarClock
              size={18}
              className="mt-0.5 shrink-0 text-brand"
            />

            <div className="text-[10px] leading-relaxed text-muted sm:text-[11px]">
              <p className="font-black text-ink">
                月結說明
              </p>

              <p className="mt-1">
                訂單送達並過了退貨期限、沒有處理中的退貨申請後，貨款才會納入當月月結。退貨退款的商品，會從貨款中扣除對應件數的成本價。商品成本價由平台跟您議定後設定，若顯示「待平台設定成本價」，代表平台還在設定該商品的成本價，設定完成後會自動計算。
              </p>
            </div>
          </div>
        </div>
      </section>


      {/* ==================================================
          貨款月結明細 Modal
      ================================================== */}
      {selectedBatch && (
        <div
          className="fixed inset-0 z-[100] flex items-center justify-center bg-ink/50 p-4 backdrop-blur-sm"
          onClick={() =>
            setSelectedBatch(null)
          }
        >
          <div
            className="max-h-[88vh] w-full max-w-2xl overflow-y-auto rounded-[1.5rem] border border-edge bg-white"
            onClick={event =>
              event.stopPropagation()
            }
          >
            <div className="sticky top-0 z-10 flex items-start justify-between gap-4 border-b border-edge bg-white px-5 py-4">
              <div>
                <p className="text-[10px] font-bold text-muted">
                  貨款月結
                </p>

                <h3 className="mt-1 text-lg font-black text-ink">
                  {monthLabel(
                    selectedBatch.month
                  )}
                </h3>
              </div>

              <button
                type="button"
                onClick={() =>
                  setSelectedBatch(null)
                }
                className="flex h-9 w-9 items-center justify-center rounded-xl border border-edge text-muted hover:bg-mist"
              >
                <X size={17} />
              </button>
            </div>

            <div className="space-y-5 p-5">
              <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
                <div className="min-w-0 rounded-xl bg-mist p-3">
                  <p className="text-[9px] font-bold text-muted">
                    本期貨款
                  </p>

                  <p className="mt-1 text-sm font-black text-ink [overflow-wrap:anywhere]">
                    {money(
                      selectedBatch.amount_due
                    )}
                  </p>
                </div>

                <div className="min-w-0 rounded-xl bg-mist p-3">
                  <p className="text-[9px] font-bold text-muted">
                    訂單數
                  </p>

                  <p className="mt-1 text-sm font-black text-ink [overflow-wrap:anywhere]">
                    {
                      selectedBatch.receivable_count
                    }{' '}
                    筆
                  </p>
                </div>

                <div className="min-w-0 rounded-xl bg-mist p-3">
                  <p className="text-[9px] font-bold text-muted">
                    預計撥款
                  </p>

                  <p className="mt-1 text-sm font-black text-ink [overflow-wrap:anywhere]">
                    {dateText(
                      selectedBatch.scheduled_payout_date
                    )}
                  </p>
                </div>

                <div className="min-w-0 rounded-xl bg-mist p-3">
                  <p className="text-[9px] font-bold text-muted">
                    狀態
                  </p>

                  <div className="mt-1">
                    <Badge
                      status={
                        selectedBatch.status
                      }
                    />
                  </div>
                </div>
              </div>

              <div className="rounded-xl border border-edge p-4">
                <p className="text-xs font-black text-ink">
                  收款帳戶
                </p>

                <p className="mt-2 text-[10px] leading-relaxed text-muted">
                  {
                    selectedBatch.bank_code ||
                    '—'
                  }{' '}
                  ****
                  {
                    selectedBatch.bank_account_last5 ||
                    '—'
                  }
                  <br />
                  戶名：
                  {
                    selectedBatch.bank_account_name ||
                    '—'
                  }
                </p>
              </div>

              {selectedBatch.deductions?.length > 0 && (
                <div>
                  <p className="text-xs font-black text-ink">
                    本期扣除
                  </p>
                  <div className="mt-3 rounded-xl border border-edge">
                    <DeductionList items={selectedBatch.deductions} />
                  </div>
                  {selectedBatch.fee_invoice && (
                    <p className="mt-2 text-[10px] text-muted">
                      手續費發票：
                      {selectedBatch.fee_invoice.status === 'issued'
                        ? `${selectedBatch.fee_invoice.invoice_number}（${money(selectedBatch.fee_invoice.total_amount)}）`
                        : '平台開立中'}
                    </p>
                  )}
                </div>
              )}

              <div>
                <p className="text-xs font-black text-ink">
                  本期訂單明細
                </p>

                {selectedBatch
                  .receivables?.length ? (
                  <div className="mt-3 space-y-2">
                    {selectedBatch.receivables.map(
                      item => (
                        <div
                          key={
                            item.receivable_id
                          }
                          className="flex items-center justify-between gap-4 rounded-xl border border-edge p-4"
                        >
                          <div className="min-w-0">
                            <p className="text-[10px] font-bold text-ink break-all">
                              訂單{' '}
                              {
                                item.order_id
                              }
                            </p>

                            <p className="mt-1 text-[9px] text-muted">
                              取得資格：
                              {dateTimeText(
                                item.eligible_at
                              )}
                            </p>

                            <ReceivableItems items={item.items} />
                          </div>

                          <p className="shrink-0 text-xs font-black text-ink">
                            {money(
                              item.amount_due
                            )}
                          </p>
                        </div>
                      )
                    )}
                  </div>
                ) : (
                  <p className="mt-3 rounded-xl bg-mist py-6 text-center text-xs font-bold text-muted">
                    尚無訂單明細
                  </p>
                )}
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
