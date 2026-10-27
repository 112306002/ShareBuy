import React, { useCallback, useEffect, useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { AlertCircle, Loader2, RefreshCw, RotateCcw, Search, Store, Truck } from 'lucide-react'
import { formatCurrency, cn } from '../vendor/lib/utils'
import {
  getFailedInvoices,
  getPlatformReturns,
  retryOrderInvoice,
  markPlatformReturnRefunded,
  refundPlatformReturn,
  rejectPlatformReturn,
  retryPlatformReturnLogistics,
} from '../api/platform'
import { useToast } from '../vendor/components/ui/Toast'
import { useConfirm } from '../vendor/components/ui/ConfirmDialog'
import { getErrorMessage } from '../errorMessage'
import AdminUnclaimed from './AdminUnclaimed'

// ======================================================
// 退貨處理（平台客服）
//
// 平台買進再賣：退貨由平台處理，商品在廠商那裡。
// - 宅配訂單：黑貓到府收件、直接寄回廠商倉庫，廠商確認收貨並回報狀況
// - 7-ELEVEN 訂單：消費者用交貨便寄到廠商選的退貨門市，廠商取件後確認收貨
// 收到退貨後由客服確認退款；沒開綠界自動退款時會變成「待人工退款」，
// 到綠界廠商後台退款後再回填退款單號。
// ======================================================

const TABS = [
  { key: 'todo', label: '待處理', status: 'approved,returning,received,refunding' },
  { key: 'shipping', label: '寄回廠商中', status: 'approved,returning' },
  { key: 'received', label: '待確認退款', status: 'received' },
  { key: 'problem', label: '廠商回報有問題', status: 'received', condition: 'problem' },
  { key: 'refunding', label: '待人工退款', status: 'refunding' },
  { key: 'done', label: '已完成', status: 'refunded,rejected' },
  { key: 'all', label: '全部', status: '' },
  { key: 'invoices', label: '發票異常' },
  { key: 'unclaimed', label: '逾期未取' },
]

const STATUS_STYLES = {
  approved: 'bg-brand-soft text-brand',
  returning: 'bg-brand-soft text-brand',
  received: 'bg-gold-soft text-gold-ink',
  refunding: 'bg-brand-soft text-brand',
  refunded: 'bg-green-50 text-green-700',
  rejected: 'bg-red-50 text-red-600',
}

const METHOD_LABELS = {
  home: { label: '宅配寄回廠商', icon: Truck },
  cvs: { label: '7-ELEVEN 寄到廠商門市', icon: Store },
}

const dateText = value => (value ? new Date(value).toLocaleString('zh-TW', {
  month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit',
}) : '—')

function Field({ label, children }) {
  return (
    <div>
      <div className="text-[10px] font-bold text-muted">{label}</div>
      <div className="mt-0.5 text-xs font-bold text-ink break-all">{children || '—'}</div>
    </div>
  )
}

function ActionButton({ children, onClick, disabled, tone = 'default' }) {
  const styles = {
    primary: 'bg-brand text-white hover:bg-brand-dark border-brand',
    danger: 'bg-white text-red-600 border-red-200 hover:bg-red-50',
    default: 'bg-white text-ink border-edge hover:bg-mist',
  }
  return (
    <button
      type="button"
      onClick={onClick}
      disabled={disabled}
      className={cn('px-3.5 py-2 rounded-full border text-xs font-bold transition-colors disabled:opacity-50 disabled:cursor-not-allowed whitespace-nowrap', styles[tone])}
    >
      {children}
    </button>
  )
}

function ReturnCard({ item, busy, onAction }) {
  const method = METHOD_LABELS[item.return_method]
  const MethodIcon = method?.icon || Truck
  // 逆物流異常：建立失敗，或綠界通知寄件逾期、取件失敗、遺失等；還沒寄出的可以重新建立
  const logisticsProblem = ['approved', 'returning'].includes(item.status) && item.return_logistics_error
  const logisticsFailed = item.status === 'approved' && item.return_logistics_error

  return (
    <div className="bg-white border border-edge rounded-[1.5rem] p-4 sm:p-5 space-y-4">
      <div className="flex flex-col sm:flex-row sm:items-start sm:justify-between gap-3">
        <div>
          <div className="flex flex-wrap items-center gap-2">
            <span className={cn('px-2.5 py-1 rounded-full text-[11px] font-bold', STATUS_STYLES[item.status] || 'bg-mist text-muted')}>
              {item.status_label}
            </span>
            {method && (
              <span className="inline-flex items-center gap-1 px-2.5 py-1 rounded-full bg-mist text-[11px] font-bold text-muted">
                <MethodIcon size={12} /> {method.label}
              </span>
            )}
            {item.received_condition === 'problem' && (
              <span className="px-2.5 py-1 rounded-full bg-red-50 text-[11px] font-bold text-red-600">回報商品有問題</span>
            )}
          </div>
          <div className="mt-2 text-sm font-bold text-ink">
            {item.items.map(row => `${row.product_name}${row.option_name ? `（${row.option_name}）` : ''} × ${row.quantity}`).join('、') || '—'}
          </div>
          <div className="text-[11px] text-muted">
            訂單 {item.order_id}・{item.consumer_name}・{item.vendor_name || item.vendor_id}
          </div>
        </div>
        <div className="sm:text-right">
          <div className="text-[10px] font-bold text-muted">退款金額</div>
          <div className="text-lg font-black text-ink">{formatCurrency(item.refunded_amount ?? item.requested_amount)}</div>
        </div>
      </div>

      <div className="grid grid-cols-2 lg:grid-cols-4 gap-3 bg-mist rounded-2xl p-3 sm:p-4">
        <Field label="退貨原因">{item.reason_label}{item.description ? `：${item.description}` : ''}</Field>
        <Field label="申請時間">{dateText(item.requested_at)}</Field>
        <Field label="退貨寄件">
          {item.return_method === 'home' ? '黑貓到府收件' : item.ecpay_return_order_no ? `交貨便 ${item.ecpay_return_order_no}` : ''}
          {item.return_logistics_status_msg ? `・${item.return_logistics_status_msg}` : ''}
        </Field>
        <Field label="收到退貨">
          {item.returned_at
            ? `${dateText(item.returned_at)}（${{ vendor: '廠商', system: '廠商逾期未驗收，系統視為正常' }[item.received_by] || '平台'}）`
            : item.vendor_inspection_deadline ? `已送達，廠商驗收期限 ${dateText(item.vendor_inspection_deadline)}` : ''}
        </Field>
        {item.received_note && <div className="col-span-2 lg:col-span-4"><Field label="商品狀況說明">{item.received_note}</Field></div>}
        {item.received_photo_urls?.length > 0 && (
          <div className="col-span-2 lg:col-span-4">
            <div className="text-[10px] font-bold text-muted mb-1">廠商附的商品照片</div>
            <div className="flex flex-wrap gap-2">
              {item.received_photo_urls.map(url => (
                <a key={url} href={url} target="_blank" rel="noreferrer" className="block h-16 w-16 overflow-hidden rounded-xl border border-edge bg-white">
                  <img src={url} alt="退貨商品狀況" className="h-full w-full object-cover" />
                </a>
              ))}
            </div>
          </div>
        )}
        {item.status === 'cancelled' && (
          <div className="col-span-2 lg:col-span-4">
            <Field label="取消">
              {`${dateText(item.cancelled_at)}・${item.cancelled_by === 'system' ? '逾期未寄出，系統自動取消' : '消費者自行取消'}${item.cancel_reason && item.cancelled_by !== 'system' ? `：${item.cancel_reason}` : ''}`}
            </Field>
          </div>
        )}
        {item.refund_error && item.status === 'refunding' && (
          <div className="col-span-2 lg:col-span-4"><Field label="待人工退款原因">{item.refund_error}</Field></div>
        )}
        <Field label="銷售發票">{item.invoice_number}</Field>
        <Field label="折讓單號">{item.invoice_allowance_no || item.invoice_allowance_error}</Field>
        <Field label="綠界退款單號">{item.ecpay_refund_trade_no}</Field>
        <Field label="退款完成">{item.refunded_at ? dateText(item.refunded_at) : ''}</Field>
      </div>

      {logisticsProblem && (
        <div className="flex items-start gap-2 rounded-xl bg-red-50 px-3 py-2 text-[11px] font-bold text-red-600">
          <AlertCircle size={14} className="shrink-0 mt-0.5" />
          逆物流異常：{item.return_logistics_error}
        </div>
      )}

      <div className="flex flex-wrap justify-end gap-2">
        {logisticsFailed && (
          <ActionButton disabled={busy} onClick={() => onAction('retry', item)}>
            <RotateCcw size={12} className="inline mr-1" />重新建立逆物流
          </ActionButton>
        )}
        {item.return_method && !logisticsFailed && ['approved', 'returning'].includes(item.status) && (
          <span className="text-[11px] font-bold text-muted self-center">等待廠商確認收到退貨</span>
        )}
        {item.status === 'received' && (
          <>
            <ActionButton disabled={busy} tone="danger" onClick={() => onAction('reject', item)}>不予退款</ActionButton>
            <ActionButton disabled={busy} tone="primary" onClick={() => onAction('refund', item)}>確認退款</ActionButton>
          </>
        )}
        {item.status === 'refunding' && (
          <ActionButton disabled={busy} tone="primary" onClick={() => onAction('manual-refunded', item)}>回填綠界退款單號</ActionButton>
        )}
      </div>
    </div>
  )
}

export default function AdminReturns() {
  const { toast } = useToast()
  const confirm = useConfirm()
  const [searchParams] = useSearchParams()
  const initialTab = searchParams.get('tab')
  const [tab, setTab] = useState(TABS.some(item => item.key === initialTab) ? initialTab : 'todo')
  const [searchInput, setSearchInput] = useState('')
  const [query, setQuery] = useState('')
  const [returns, setReturns] = useState([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [busyId, setBusyId] = useState(null)

  const [failedInvoices, setFailedInvoices] = useState([])

  const load = useCallback(async () => {
    const current = TABS.find(item => item.key === tab)
    try {
      setLoading(true)
      setError('')
      if (tab === 'unclaimed') return
      if (tab === 'invoices') {
        const response = await getFailedInvoices(query ? { q: query } : {})
        setFailedInvoices(response.data.orders || [])
        return
      }
      const response = await getPlatformReturns({
        ...(current.status ? { status: current.status } : {}),
        ...(current.condition ? { condition: current.condition } : {}),
        ...(current.method ? { method: current.method } : {}),
        ...(query ? { q: query } : {}),
      })
      setReturns(response.data.returns || [])
    } catch (err) {
      setReturns([])
      setError(getErrorMessage(err, '退貨資料載入失敗'))
    } finally {
      setLoading(false)
    }
  }, [tab, query])

  useEffect(() => {
    load()
  }, [load])

  const handleSearch = event => {
    event.preventDefault()
    setQuery(searchInput.trim())
  }

  const handleRetryInvoice = async order => {
    try {
      setBusyId(order.order_id)
      await retryOrderInvoice({ order_id: order.order_id })
      toast.success('銷售發票已重新開立')
      await load()
    } catch (err) {
      toast.error(getErrorMessage(err, '銷售發票開立失敗'))
    } finally {
      setBusyId(null)
    }
  }

  const handleAction = async (action, item) => {
    const base = { return_id: item.return_id }
    let request = null
    let success = ''

    if (action === 'refund') {
      const ok = await confirm({
        title: `確認退款 ${formatCurrency(item.requested_amount)}？`,
        description: '會收回 KOC 分潤、調整廠商貨款並扣退貨運費與金流手續費；沒有開綠界自動退款時，會變成待人工退款。',
        confirmText: '確認退款',
      })
      if (!ok) return
      request = () => refundPlatformReturn(base)
      success = '退款已送出'
    } else if (action === 'reject') {
      const note = await confirm({
        title: '不予退款？',
        description: '會通知消費者與廠商，商品要另外寄回給消費者。',
        confirmText: '不予退款',
        danger: true,
        requireReason: true,
        reasonLabel: '原因（會通知消費者）',
        reasonPlaceholder: '例如：商品已使用過半，不符合鑑賞期退貨',
      })
      if (!note) return
      request = () => rejectPlatformReturn({ ...base, note })
      success = '已標記不予退款'
    } else if (action === 'manual-refunded') {
      const refundNo = await confirm({
        title: '回填綠界退款單號',
        description: '請先到綠界廠商後台完成退刷，再填入退款單號。',
        confirmText: '完成退款',
        requireReason: true,
        reasonLabel: '綠界退款單號',
        reasonPlaceholder: '綠界後台的退刷交易識別碼',
      })
      if (!refundNo) return
      request = () => markPlatformReturnRefunded({ ...base, ecpay_refund_trade_no: refundNo })
      success = '退款已完成'
    } else if (action === 'retry') {
      request = () => retryPlatformReturnLogistics(base)
      success = '已重新建立逆物流'
    }
    if (!request) return

    try {
      setBusyId(item.return_id)
      const response = await request()
      const status = response.data?.return?.status
      toast.success(status === 'refunding' ? '已確認退款，請到綠界後台完成退刷後回填單號' : success)
      await load()
    } catch (err) {
      toast.error(getErrorMessage(err, '操作失敗'))
    } finally {
      setBusyId(null)
    }
  }

  return (
    <div className="space-y-6 sm:space-y-8 animate-in fade-in duration-300 p-4 sm:p-0">
      <div className="flex flex-col md:flex-row md:items-end md:justify-between gap-4">
        <div>
          <p className="font-mono text-brand font-medium text-[10px] md:text-xs tracking-[0.25em] mb-2 md:mb-2.5 uppercase">RETURNS</p>
          <h1 className="text-2xl md:text-[28px] font-display font-bold text-ink">退貨處理</h1>
          <p className="text-muted mt-1.5 md:mt-2 text-xs md:text-sm font-medium">
            鑑賞期內的退貨會自動核准。宅配退貨由黑貓寄回廠商倉庫，7-ELEVEN 退貨用交貨便寄到廠商選的門市；兩種都由廠商確認收貨，平台只負責退款。
          </p>
        </div>
        <button
          type="button"
          onClick={load}
          disabled={loading}
          className="self-start md:self-auto inline-flex items-center gap-1.5 px-4 py-2 rounded-full border border-edge bg-white text-xs font-bold text-muted hover:text-ink disabled:opacity-50"
        >
          <RefreshCw size={14} className={loading ? 'animate-spin' : ''} /> 重新整理
        </button>
      </div>

      <form onSubmit={handleSearch} className="flex gap-2">
        <div className="relative flex-1">
          <Search size={16} className="absolute left-4 top-1/2 -translate-y-1/2 text-muted" />
          <input
            value={searchInput}
            onChange={event => setSearchInput(event.target.value)}
            placeholder="搜尋訂單編號、消費者姓名／Email／手機、收件人、退貨商品、退貨物流單號"
            className="w-full bg-white border border-edge rounded-full pl-10 pr-4 py-2.5 text-sm outline-none focus:border-brand focus:ring-4 focus:ring-brand/10"
          />
        </div>
        <button type="submit" className="px-5 py-2.5 rounded-full bg-brand hover:bg-brand-dark text-white text-xs font-bold whitespace-nowrap transition-colors">搜尋</button>
        {query && (
          <button
            type="button"
            onClick={() => { setSearchInput(''); setQuery('') }}
            className="px-4 py-2.5 rounded-full border border-edge bg-white text-xs font-bold text-muted whitespace-nowrap"
          >
            清除
          </button>
        )}
      </form>

      <div className="flex gap-2 overflow-x-auto pb-1">
        {TABS.map(item => (
          <button
            key={item.key}
            type="button"
            onClick={() => setTab(item.key)}
            className={cn(
              'px-3.5 py-1.5 rounded-full text-xs font-bold whitespace-nowrap transition-colors',
              tab === item.key ? 'bg-brand text-white' : 'bg-white border border-edge text-muted hover:text-ink'
            )}
          >
            {item.label}
          </button>
        ))}
      </div>

      {tab === 'unclaimed' ? (
        <AdminUnclaimed query={query} />
      ) : loading ? (
        <div className="py-20 text-center text-sm font-bold text-muted">
          <Loader2 size={18} className="inline animate-spin mr-2" />退貨資料載入中...
        </div>
      ) : error ? (
        <div className="py-20 text-center text-sm font-bold text-red-600">{error}</div>
      ) : tab === 'invoices' ? (
        failedInvoices.length === 0 ? (
          <div className="py-20 text-center text-sm font-bold text-muted">
            {query ? `找不到符合「${query}」的開立失敗發票` : '目前沒有開立失敗的銷售發票'}
          </div>
        ) : (
          <div className="space-y-3">
            {failedInvoices.map(order => (
              <div key={order.order_id} className="bg-white border border-edge rounded-[1.5rem] p-4 sm:p-5 flex flex-col sm:flex-row sm:items-center gap-3 justify-between">
                <div>
                  <div className="text-sm font-bold text-ink">訂單 {order.order_id}</div>
                  <div className="text-[11px] text-muted">
                    {order.consumer_name}・{order.consumer_email}・{formatCurrency(order.total_amount)}
                  </div>
                  <div className="mt-1 text-[11px] font-bold text-red-600">{order.invoice_error || '開立失敗'}</div>
                </div>
                <ActionButton tone="primary" disabled={busyId === order.order_id} onClick={() => handleRetryInvoice(order)}>
                  重新開立發票
                </ActionButton>
              </div>
            ))}
          </div>
        )
      ) : returns.length === 0 ? (
        <div className="py-20 text-center text-sm font-bold text-muted">
          {query ? `找不到符合「${query}」的退貨` : '目前沒有符合的退貨'}
        </div>
      ) : (
        <div className="space-y-4">
          {returns.map(item => (
            <ReturnCard key={item.return_id} item={item} busy={busyId === item.return_id} onAction={handleAction} />
          ))}
        </div>
      )}
    </div>
  )
}
