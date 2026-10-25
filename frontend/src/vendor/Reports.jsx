import React, { useCallback, useEffect, useMemo, useState } from 'react'
import {
  AlertCircle,
  BarChart3,
  Download,
  Loader2,
  Package,
  RefreshCw,
  Truck,
  WalletCards
} from 'lucide-react'

import {
  getVendorReportSummary,
  downloadVendorReportCsv,
  toDateInputValue
} from '../api/vendor'
import { formatCurrency, cn } from './lib/utils'
import { useToast } from './components/ui/Toast'
import { getErrorMessage } from '../errorMessage'

const RANGE_PRESETS = [
  { key: 'last7', label: '近 7 天' },
  { key: 'last30', label: '近 30 天' },
  { key: 'thisMonth', label: '本月' },
  { key: 'lastMonth', label: '上月' },
  { key: 'custom', label: '自訂' }
]

const TABS = [
  { key: 'sales', label: '銷售', icon: BarChart3 },
  { key: 'orders', label: '訂單', icon: Truck },
  { key: 'settlement', label: '結算', icon: WalletCards }
]

// 明細表格在畫面上只列前幾筆，完整資料請匯出 CSV
const TABLE_PREVIEW_LIMIT = 100

function presetRange(key) {
  const today = new Date()
  const end = toDateInputValue(today)

  if (key === 'last7' || key === 'last30') {
    const days = key === 'last7' ? 7 : 30
    const start = new Date(today)
    start.setDate(start.getDate() - (days - 1))
    return { start: toDateInputValue(start), end }
  }

  if (key === 'thisMonth') {
    const start = new Date(today.getFullYear(), today.getMonth(), 1)
    return { start: toDateInputValue(start), end }
  }

  if (key === 'lastMonth') {
    const start = new Date(today.getFullYear(), today.getMonth() - 1, 1)
    const last = new Date(today.getFullYear(), today.getMonth(), 0)
    return { start: toDateInputValue(start), end: toDateInputValue(last) }
  }

  return null
}

const dateText = value => {
  if (!value) return '—'
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return String(value)
  return date.toLocaleDateString('zh-TW', {
    year: 'numeric',
    month: '2-digit',
    day: '2-digit'
  })
}

const monthLabel = value => {
  if (!value) return '—'
  const [year, month] = String(value).split('-')
  return year && month ? `${year} 年 ${Number(month)} 月` : String(value)
}

function Card({ children, className = '' }) {
  return (
    <div
      className={cn(
        'bg-white rounded-[1.5rem] border border-edge shadow-sm',
        className
      )}
    >
      {children}
    </div>
  )
}

function Stat({ label, value, sub, accent = false }) {
  return (
    <Card className="p-4 sm:p-5">
      <div className="text-[11px] sm:text-xs font-bold text-muted truncate">
        {label}
      </div>
      <div
        className={cn(
          'mt-2 text-lg sm:text-2xl font-black tracking-tight truncate',
          accent ? 'text-brand' : 'text-ink'
        )}
      >
        {value}
      </div>
      {sub && (
        <div className="text-[10px] sm:text-xs text-muted mt-1 leading-snug">
          {sub}
        </div>
      )}
    </Card>
  )
}

function ExportButton({ label, busy, onClick }) {
  return (
    <button
      type="button"
      disabled={busy}
      onClick={onClick}
      className="inline-flex items-center justify-center gap-2 px-4 py-2 rounded-full border border-edge bg-white text-xs sm:text-sm font-bold text-ink hover:bg-mist disabled:opacity-50 disabled:cursor-not-allowed whitespace-nowrap"
    >
      {busy ? <Loader2 size={14} className="animate-spin" /> : <Download size={14} />}
      {label}
    </button>
  )
}

function SectionHeader({ title, description, children }) {
  return (
    <div className="flex flex-col sm:flex-row sm:items-end sm:justify-between gap-3 mb-4">
      <div>
        <h2 className="text-base sm:text-lg font-display font-bold text-ink">
          {title}
        </h2>
        {description && (
          <p className="text-[10px] sm:text-xs text-muted mt-1">{description}</p>
        )}
      </div>
      {children && <div className="flex flex-wrap gap-2">{children}</div>}
    </div>
  )
}

// 表格內的長條：讓每日／各狀態的大小一眼可比，數字仍以文字為準
function InlineBar({ value, max }) {
  const width = max > 0 ? Math.max(0, Math.min(100, (value / max) * 100)) : 0
  return (
    <div className="h-2 w-full min-w-[60px] rounded-full bg-mist overflow-hidden">
      <div className="h-full rounded-full bg-brand" style={{ width: `${width}%` }} />
    </div>
  )
}

function EmptyRow({ colSpan, text }) {
  return (
    <tr>
      <td colSpan={colSpan} className="py-10 text-center text-xs sm:text-sm font-bold text-muted">
        {text}
      </td>
    </tr>
  )
}

function SalesSection({ sales, exportingType, onExport }) {
  const totals = sales.totals
  const daily = sales.daily || []
  const products = sales.products || []
  const maxDaily = Math.max(0, ...daily.map(row => row.net_sales))
  const activeDays = daily.filter(row => row.order_count > 0 || row.refund_amount > 0)

  return (
    <div className="space-y-5 sm:space-y-6">
      <div className="grid grid-cols-2 lg:grid-cols-3 xl:grid-cols-6 gap-3 sm:gap-4">
        <Stat label="淨銷售額" value={formatCurrency(totals.net_sales)} accent sub="銷售額 − 退款" />
        <Stat label="銷售額" value={formatCurrency(totals.gross_sales)} />
        <Stat label="退款金額" value={formatCurrency(totals.refund_amount)} />
        <Stat label="訂單數" value={totals.order_count.toLocaleString()} />
        <Stat label="銷售件數" value={totals.quantity.toLocaleString()} />
        <Stat label="平均客單" value={formatCurrency(totals.average_order_value)} sub="銷售額 ÷ 訂單數" />
      </div>

      <Card className="p-4 sm:p-6">
        <SectionHeader
          title="每日銷售"
          description="依下單日統計，只列出有訂單或退款的日期；退款歸在原訂單的下單日"
        >
          <ExportButton
            label="匯出每日銷售"
            busy={exportingType === 'sales_daily'}
            onClick={() => onExport('sales_daily')}
          />
        </SectionHeader>

        <div className="overflow-x-auto -mx-4 sm:mx-0">
          <table className="w-full min-w-[640px] text-[12px] sm:text-sm">
            <thead>
              <tr className="text-left text-[10px] sm:text-xs font-bold text-muted bg-brand-softer">
                <th className="py-2.5 px-4 sm:px-3 rounded-l-lg">日期</th>
                <th className="py-2.5 px-3 text-right">訂單</th>
                <th className="py-2.5 px-3 text-right">件數</th>
                <th className="py-2.5 px-3 text-right">銷售額</th>
                <th className="py-2.5 px-3 text-right">退款</th>
                <th className="py-2.5 px-3 text-right">淨額</th>
                <th className="py-2.5 px-4 sm:px-3 rounded-r-lg w-[22%]" />
              </tr>
            </thead>
            <tbody>
              {activeDays.length === 0 ? (
                <EmptyRow colSpan={7} text="這段期間沒有銷售" />
              ) : (
                activeDays.map(row => (
                  <tr key={row.date} className="border-b border-edge last:border-b-0">
                    <td className="py-3 px-4 sm:px-3 font-bold text-ink whitespace-nowrap">{row.date}</td>
                    <td className="py-3 px-3 text-right text-ink">{row.order_count}</td>
                    <td className="py-3 px-3 text-right text-ink">{row.quantity}</td>
                    <td className="py-3 px-3 text-right text-ink">{formatCurrency(row.gross_sales)}</td>
                    <td className="py-3 px-3 text-right text-muted">
                      {row.refund_amount > 0 ? `− ${formatCurrency(row.refund_amount)}` : '—'}
                    </td>
                    <td className="py-3 px-3 text-right font-bold text-ink">{formatCurrency(row.net_sales)}</td>
                    <td className="py-3 px-4 sm:px-3">
                      <InlineBar value={row.net_sales} max={maxDaily} />
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </Card>

      <Card className="p-4 sm:p-6">
        <SectionHeader title="商品銷售" description="依淨銷售額排序">
          <ExportButton
            label="匯出商品銷售"
            busy={exportingType === 'sales_products'}
            onClick={() => onExport('sales_products')}
          />
        </SectionHeader>

        <div className="overflow-x-auto -mx-4 sm:mx-0">
          <table className="w-full min-w-[640px] text-[12px] sm:text-sm">
            <thead>
              <tr className="text-left text-[10px] sm:text-xs font-bold text-muted bg-brand-softer">
                <th className="py-2.5 px-4 sm:px-3 rounded-l-lg">商品</th>
                <th className="py-2.5 px-3 text-right">訂單</th>
                <th className="py-2.5 px-3 text-right">件數</th>
                <th className="py-2.5 px-3 text-right">銷售額</th>
                <th className="py-2.5 px-3 text-right">退款</th>
                <th className="py-2.5 px-4 sm:px-3 text-right rounded-r-lg">淨額</th>
              </tr>
            </thead>
            <tbody>
              {products.length === 0 ? (
                <EmptyRow colSpan={6} text="這段期間沒有銷售" />
              ) : (
                products.map(row => (
                  <tr key={row.product_id} className="border-b border-edge last:border-b-0">
                    <td className="py-3 px-4 sm:px-3 font-bold text-ink max-w-[260px]">
                      <div className="flex items-center gap-1.5">
                        {row.is_bundle && (
                          <span className="text-[10px] font-bold px-1.5 py-0.5 rounded bg-cream text-ink shrink-0">
                            組合
                          </span>
                        )}
                        <span className="truncate">{row.product_name}</span>
                      </div>
                      <div className="text-[10px] font-medium text-muted mt-0.5">
                        商品編號 {row.product_id}
                      </div>
                    </td>
                    <td className="py-3 px-3 text-right text-ink">{row.order_count}</td>
                    <td className="py-3 px-3 text-right text-ink">{row.quantity}</td>
                    <td className="py-3 px-3 text-right text-ink">{formatCurrency(row.gross_sales)}</td>
                    <td className="py-3 px-3 text-right text-muted">
                      {row.refund_amount > 0 ? `− ${formatCurrency(row.refund_amount)}` : '—'}
                    </td>
                    <td className="py-3 px-4 sm:px-3 text-right font-bold text-ink">
                      {formatCurrency(row.net_sales)}
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </Card>
    </div>
  )
}

function OrdersSection({ orders, exportingType, onExport }) {
  const totals = orders.totals
  const byShipping = orders.by_shipping_status || []
  const maxCount = Math.max(0, ...byShipping.map(row => row.count))

  return (
    <div className="space-y-5 sm:space-y-6">
      <div className="grid grid-cols-2 lg:grid-cols-4 gap-3 sm:gap-4">
        <Stat label="訂單數" value={totals.order_count.toLocaleString()} sub="含未付款、已取消" />
        <Stat
          label="待出貨"
          value={totals.awaiting_shipment.toLocaleString()}
          accent={totals.awaiting_shipment > 0}
          sub="已付款、還沒出貨"
        />
        <Stat
          label="出貨逾期"
          value={totals.overdue_shipment.toLocaleString()}
          accent={totals.overdue_shipment > 0}
          sub={`下單超過 ${totals.overdue_days} 天還沒出貨`}
        />
        <Stat
          label="平均出貨時間"
          value={
            totals.average_ship_hours === null
              ? '—'
              : totals.average_ship_hours >= 24
              ? `${(totals.average_ship_hours / 24).toFixed(1)} 天`
              : `${totals.average_ship_hours} 小時`
          }
          sub="下單到標記出貨"
        />
        <Stat label="買家申請取消" value={totals.cancel_requested.toLocaleString()} />
        <Stat label="已取消" value={totals.cancelled.toLocaleString()} />
        <Stat label="未付款" value={totals.unpaid.toLocaleString()} />
      </div>

      <Card className="p-4 sm:p-6">
        <SectionHeader
          title="出貨狀態分布"
          description="依下單日統計這段期間的訂單目前停在哪個出貨狀態"
        >
          <ExportButton
            label="匯出訂單明細"
            busy={exportingType === 'orders'}
            onClick={() => onExport('orders')}
          />
        </SectionHeader>

        <div className="space-y-3">
          {byShipping.map(row => (
            <div key={row.status} className="grid grid-cols-[80px_1fr_48px] sm:grid-cols-[100px_1fr_60px] items-center gap-3">
              <span className="text-xs sm:text-sm font-bold text-ink">{row.label}</span>
              <InlineBar value={row.count} max={maxCount} />
              <span className="text-xs sm:text-sm font-black text-ink text-right">{row.count}</span>
            </div>
          ))}
        </div>

        <p className="text-[10px] sm:text-xs text-muted mt-4">
          訂單明細 CSV 每個商品一列，包含收件資訊、物流商與物流單號，可直接當出貨清單使用。
        </p>
      </Card>
    </div>
  )
}

function SettlementSection({ settlement, exportingType, onExport }) {
  const totals = settlement.totals
  const buckets = settlement.buckets || []
  const batches = settlement.batches || []
  const receivables = settlement.receivables || []

  return (
    <div className="space-y-5 sm:space-y-6">
      <div className="grid grid-cols-2 lg:grid-cols-4 gap-3 sm:gap-4">
        <Stat label="應撥貨款" value={formatCurrency(totals.amount_due)} accent sub={`${totals.receivable_count} 筆訂單`} />
        <Stat label="已撥款" value={formatCurrency(totals.paid_amount)} />
        <Stat label="尚未撥款" value={formatCurrency(totals.unpaid_amount)} sub="含等待資格、等待月結、待撥款" />
        <Stat label="貨款合計（成本價）" value={formatCurrency(totals.goods_amount)} sub="件數 × 成本價" />
      </div>

      <Card className="p-4 sm:p-6">
        <SectionHeader
          title="貨款狀態"
          description="依訂單完成（開始計算貨款）的日期統計"
        />
        <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-3">
          {buckets.map(bucket => (
            <div key={bucket.key} className="rounded-xl bg-mist p-3">
              <div className="text-[10px] font-bold text-muted">{bucket.label}</div>
              <div className="mt-1 text-sm font-black text-ink">{formatCurrency(bucket.amount)}</div>
              <div className="text-[10px] text-muted mt-0.5">{bucket.count} 筆</div>
            </div>
          ))}
        </div>
      </Card>

      <Card className="p-4 sm:p-6">
        <SectionHeader title="月結單" description="結算期間與所選日期重疊的月結單" />
        <div className="overflow-x-auto -mx-4 sm:mx-0">
          <table className="w-full min-w-[640px] text-[12px] sm:text-sm">
            <thead>
              <tr className="text-left text-[10px] sm:text-xs font-bold text-muted bg-brand-softer">
                <th className="py-2.5 px-4 sm:px-3 rounded-l-lg">月份</th>
                <th className="py-2.5 px-3 text-right">訂單數</th>
                <th className="py-2.5 px-3 text-right">金額</th>
                <th className="py-2.5 px-3">預計撥款</th>
                <th className="py-2.5 px-3">狀態</th>
                <th className="py-2.5 px-4 sm:px-3 rounded-r-lg">實際撥款</th>
              </tr>
            </thead>
            <tbody>
              {batches.length === 0 ? (
                <EmptyRow colSpan={6} text="這段期間沒有月結單" />
              ) : (
                batches.map(batch => (
                  <tr key={batch.batch_id} className="border-b border-edge last:border-b-0">
                    <td className="py-3 px-4 sm:px-3 font-bold text-ink whitespace-nowrap">
                      {monthLabel(batch.month)}
                      <div className="text-[10px] font-medium text-muted mt-0.5">{batch.label}</div>
                    </td>
                    <td className="py-3 px-3 text-right text-ink">{batch.receivable_count}</td>
                    <td className="py-3 px-3 text-right font-bold text-ink">{formatCurrency(batch.amount_due)}</td>
                    <td className="py-3 px-3 text-muted whitespace-nowrap">{dateText(batch.scheduled_payout_date)}</td>
                    <td className="py-3 px-3 font-bold text-ink whitespace-nowrap">{batch.status_label}</td>
                    <td className="py-3 px-4 sm:px-3 text-muted whitespace-nowrap">
                      {batch.paid_at ? dateText(batch.paid_at) : '—'}
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </Card>

      <Card className="p-4 sm:p-6">
        <SectionHeader
          title="貨款明細"
          description={
            receivables.length > TABLE_PREVIEW_LIMIT
              ? `共 ${receivables.length} 筆，畫面只列前 ${TABLE_PREVIEW_LIMIT} 筆，完整資料請匯出`
              : '每張訂單一筆'
          }
        >
          <ExportButton
            label="匯出結算明細"
            busy={exportingType === 'settlement'}
            onClick={() => onExport('settlement')}
          />
        </SectionHeader>

        <div className="overflow-x-auto -mx-4 sm:mx-0">
          <table className="w-full min-w-[720px] text-[12px] sm:text-sm">
            <thead>
              <tr className="text-left text-[10px] sm:text-xs font-bold text-muted bg-brand-softer">
                <th className="py-2.5 px-4 sm:px-3 rounded-l-lg">訂單</th>
                <th className="py-2.5 px-3">完成日</th>
                <th className="py-2.5 px-3 text-right">應撥金額</th>
                <th className="py-2.5 px-3">可結算</th>
                <th className="py-2.5 px-3">狀態</th>
                <th className="py-2.5 px-4 sm:px-3 rounded-r-lg">月結月份</th>
              </tr>
            </thead>
            <tbody>
              {receivables.length === 0 ? (
                <EmptyRow colSpan={6} text="這段期間沒有貨款" />
              ) : (
                receivables.slice(0, TABLE_PREVIEW_LIMIT).map(row => (
                  <tr key={row.receivable_id} className="border-b border-edge last:border-b-0">
                    <td className="py-3 px-4 sm:px-3 font-mono text-[10px] sm:text-xs text-ink max-w-[180px] truncate">
                      {row.order_id}
                    </td>
                    <td className="py-3 px-3 text-muted whitespace-nowrap">{dateText(row.completed_at)}</td>
                    <td className="py-3 px-3 text-right font-bold text-ink">{formatCurrency(row.amount_due)}</td>
                    <td className="py-3 px-3 text-muted whitespace-nowrap">{dateText(row.eligible_at)}</td>
                    <td className="py-3 px-3 font-bold text-ink whitespace-nowrap">{row.status_label}</td>
                    <td className="py-3 px-4 sm:px-3 text-muted whitespace-nowrap">
                      {row.payout_month ? monthLabel(row.payout_month) : '—'}
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </Card>
    </div>
  )
}

export default function Reports() {
  const { toast } = useToast()
  const vendorId = localStorage.getItem('vendor_id')

  const initialRange = useMemo(() => presetRange('last30'), [])
  const [preset, setPreset] = useState('last30')
  const [startDate, setStartDate] = useState(initialRange.start)
  const [endDate, setEndDate] = useState(initialRange.end)
  const [tab, setTab] = useState('sales')

  const [report, setReport] = useState(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [exportingType, setExportingType] = useState('')

  const rangeInvalid = Boolean(startDate && endDate && startDate > endDate)

  const loadReport = useCallback(async () => {
    if (!vendorId) {
      setError('找不到廠商登入資訊，請重新登入後再試一次。')
      setLoading(false)
      return
    }
    if (!startDate || !endDate || rangeInvalid) return

    try {
      setLoading(true)
      setError('')
      const response = await getVendorReportSummary(vendorId, { startDate, endDate })

      if (response.data?.success === false) {
        throw new Error(response.data.err || '報表載入失敗')
      }

      setReport(response.data)
    } catch (requestError) {
      console.error('報表載入失敗：', requestError)
      setError(getErrorMessage(requestError, '報表載入失敗'))
    } finally {
      setLoading(false)
    }
  }, [vendorId, startDate, endDate, rangeInvalid])

  useEffect(() => {
    loadReport()
  }, [loadReport])

  function choosePreset(key) {
    setPreset(key)
    const range = presetRange(key)
    if (range) {
      setStartDate(range.start)
      setEndDate(range.end)
    }
  }

  async function handleExport(type) {
    try {
      setExportingType(type)
      await downloadVendorReportCsv(vendorId, type, { startDate, endDate })
      toast.success('CSV 已下載')
    } catch (exportError) {
      toast.error(getErrorMessage(exportError, 'CSV 匯出失敗'))
    } finally {
      setExportingType('')
    }
  }

  return (
    <div className="space-y-5 sm:space-y-6 animate-in fade-in duration-300 p-4 sm:p-0">
      <Card className="p-4 sm:p-5">
        <div className="flex flex-col lg:flex-row lg:items-center gap-3 lg:gap-4">
          <div className="flex gap-2 p-1 bg-edge/30 rounded-full overflow-x-auto scrollbar-hide shrink-0">
            {RANGE_PRESETS.map(item => (
              <button
                key={item.key}
                type="button"
                onClick={() => choosePreset(item.key)}
                className={cn(
                  'px-4 py-2 rounded-full text-[13px] sm:text-sm font-bold whitespace-nowrap transition-all',
                  preset === item.key
                    ? 'bg-brand text-white shadow-sm'
                    : 'text-muted hover:text-ink'
                )}
              >
                {item.label}
              </button>
            ))}
          </div>

          <div className="flex items-center gap-2">
            <input
              type="date"
              value={startDate}
              max={endDate || undefined}
              onChange={event => {
                setPreset('custom')
                setStartDate(event.target.value)
              }}
              className="flex-1 sm:flex-none bg-mist border border-edge rounded-xl px-3 py-2 text-xs sm:text-sm font-bold text-ink outline-none focus:border-brand"
            />
            <span className="text-muted text-xs">～</span>
            <input
              type="date"
              value={endDate}
              min={startDate || undefined}
              onChange={event => {
                setPreset('custom')
                setEndDate(event.target.value)
              }}
              className="flex-1 sm:flex-none bg-mist border border-edge rounded-xl px-3 py-2 text-xs sm:text-sm font-bold text-ink outline-none focus:border-brand"
            />
          </div>

          <button
            type="button"
            onClick={loadReport}
            disabled={loading || rangeInvalid}
            className="inline-flex items-center justify-center gap-2 px-4 py-2 rounded-full text-xs sm:text-sm font-bold text-muted hover:text-ink disabled:opacity-50 lg:ml-auto"
          >
            <RefreshCw size={14} className={loading ? 'animate-spin' : ''} />
            重新整理
          </button>
        </div>

        {rangeInvalid && (
          <div className="text-[11px] sm:text-xs font-bold text-brand mt-3">
            開始日期不能晚於結束日期
          </div>
        )}
      </Card>

      <div className="flex items-center gap-1 border-b border-edge">
        {TABS.map(item => {
          const Icon = item.icon
          return (
            <button
              key={item.key}
              type="button"
              onClick={() => setTab(item.key)}
              className={cn(
                'inline-flex items-center gap-2 px-4 sm:px-5 py-3 text-sm sm:text-base font-bold transition-colors -mb-px border-b-2',
                tab === item.key
                  ? 'border-brand text-brand'
                  : 'border-transparent text-muted hover:text-ink'
              )}
            >
              <Icon size={16} />
              {item.label}
            </button>
          )
        })}
      </div>

      {error ? (
        <Card className="py-14 px-4 text-center">
          <AlertCircle size={26} className="mx-auto text-red-500 mb-3" />
          <div className="text-sm font-bold text-red-600">{error}</div>
          <button
            type="button"
            onClick={loadReport}
            className="inline-flex items-center gap-2 mt-5 px-5 py-2.5 rounded-full bg-brand text-white text-xs sm:text-sm font-bold hover:bg-brand-dark"
          >
            <RefreshCw size={15} />
            重新載入
          </button>
        </Card>
      ) : loading && !report ? (
        <div className="py-24 text-center">
          <div className="inline-flex items-center gap-2 text-sm font-bold text-muted">
            <Loader2 size={18} className="animate-spin" />
            報表載入中...
          </div>
        </div>
      ) : report ? (
        <div className={cn('transition-opacity', loading ? 'opacity-60' : '')}>
          <div className="flex items-center gap-2 text-[11px] sm:text-xs font-bold text-muted mb-4">
            <Package size={14} />
            {report.start_date} ～ {report.end_date}・只計算您的商品，不含運費與同訂單中其他賣家的商品
          </div>

          {tab === 'sales' && (
            <SalesSection sales={report.sales} exportingType={exportingType} onExport={handleExport} />
          )}
          {tab === 'orders' && (
            <OrdersSection orders={report.orders} exportingType={exportingType} onExport={handleExport} />
          )}
          {tab === 'settlement' && (
            <SettlementSection settlement={report.settlement} exportingType={exportingType} onExport={handleExport} />
          )}
        </div>
      ) : null}
    </div>
  )
}