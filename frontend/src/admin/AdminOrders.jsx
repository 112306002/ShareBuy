import React, { useCallback, useEffect, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { ChevronDown, ChevronLeft, ChevronRight, Loader2, RefreshCw, Search } from 'lucide-react'
import { formatCurrency, cn } from '../vendor/lib/utils'
import { getPlatformOrders } from '../api/platform'
import { getErrorMessage } from '../errorMessage'

// ======================================================
// 訂單管理（平台客服、財務）
//
// 平台買進再賣：消費者是跟平台買的，付款、銷售發票、退款都由平台負責，
// 廠商只負責出貨。這頁列出全部訂單，客服回答「我的訂單呢」、財務對帳都在這裡查。
// ======================================================

const TABS = [
  { key: 'all', label: '全部' },
  { key: 'unpaid', label: '未付款' },
  { key: 'to_ship', label: '待出貨' },
  { key: 'shipping', label: '運送中' },
  { key: 'delivered', label: '已送達' },
  { key: 'completed', label: '已完成' },
  { key: 'cancelled', label: '取消' },
  { key: 'returns', label: '退貨中' },
  { key: 'invoice_failed', label: '發票異常' },
]

const PAGE_SIZE = 20

// 品項原價小計（單價 × 數量）；後端的 subtotal 是扣掉優惠碼後的實付金額
const itemOriginalSubtotal = item => Number(item.unit_price || 0) * Number(item.quantity || 0)
// 整張訂單的優惠碼折扣 = 原價合計 − 實付合計
const orderDiscount = order => Math.max(0, Math.round(
  order.items.reduce((sum, item) => sum + itemOriginalSubtotal(item) - Number(item.subtotal || 0), 0)
))

const PAYMENT_STYLES = {
  paid: 'bg-green-50 text-green-700',
  completed: 'bg-green-50 text-green-700',
  failed: 'bg-red-50 text-red-600',
  refund_pending: 'bg-brand-soft text-brand',
  partially_refunded: 'bg-mist text-muted',
  refunded: 'bg-mist text-muted',
}

const SHIPPING_STYLES = {
  unshipped: 'bg-brand-soft text-brand',
  preparing: 'bg-[#FFF8E7] text-[#9A6700]',
  shipped: 'bg-cream text-ink',
  delivered: 'bg-green-50 text-green-700',
  cancelled: 'bg-red-50 text-red-600',
}

const dateText = value => (value ? new Date(value).toLocaleString('zh-TW', {
  year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit',
}) : '—')

const shortId = id => (id ? id.slice(0, 8).toUpperCase() : '')

function Badge({ className, children }) {
  return <span className={cn('px-2.5 py-1 rounded-full text-[11px] font-bold whitespace-nowrap', className)}>{children}</span>
}

function Field({ label, children }) {
  return (
    <div>
      <div className="text-[10px] font-bold text-muted">{label}</div>
      <div className="mt-0.5 text-xs font-bold text-ink break-all">{children || '—'}</div>
    </div>
  )
}

function Section({ title, children }) {
  return (
    <div className="space-y-2">
      <div className="text-[11px] font-black text-muted tracking-wider">{title}</div>
      <div className="grid grid-cols-2 lg:grid-cols-4 gap-3 bg-mist rounded-2xl p-3 sm:p-4">{children}</div>
    </div>
  )
}

function OrderCard({ order }) {
  const navigate = useNavigate()
  const [open, setOpen] = useState(false)
  const openReturn = order.returns.find(item => !['refunded', 'rejected', 'cancelled'].includes(item.status))

  return (
    <div className="bg-white border border-edge rounded-[1.5rem] overflow-hidden">
      <button
        type="button"
        onClick={() => setOpen(value => !value)}
        className="w-full text-left p-4 sm:p-5 flex flex-col sm:flex-row sm:items-center gap-3 hover:bg-mist/40 transition-colors"
      >
        <div className="flex-1 min-w-0 space-y-1.5">
          <div className="flex flex-wrap items-center gap-2">
            <span className="font-mono text-sm font-black text-ink">#{shortId(order.order_id)}</span>
            <Badge className={PAYMENT_STYLES[order.payment_status] || 'bg-mist text-muted'}>{order.payment_status_label}</Badge>
            <Badge className={SHIPPING_STYLES[order.shipping_status] || 'bg-mist text-muted'}>{order.shipping_status_label}</Badge>
            {['completed', 'cancelled', 'cancel_requested'].includes(order.order_status) && (
              <Badge className={order.order_status === 'completed' ? 'bg-green-50 text-green-700' : 'bg-red-50 text-red-600'}>
                {order.order_status_label}
              </Badge>
            )}
            {openReturn && <Badge className="bg-brand-soft text-brand">退貨：{openReturn.status_label}</Badge>}
            {order.invoice_status === 'failed' && <Badge className="bg-red-50 text-red-600">發票開立失敗</Badge>}
          </div>
          <div className="text-xs text-muted truncate">
            {dateText(order.created_at)}・{order.consumer_name || '—'}・{order.vendors.map(v => v.name).join('、') || '—'}
          </div>
          <div className="text-xs font-bold text-ink truncate">
            {order.items.map(item => `${item.product_name}${item.option_name ? `（${item.option_name}）` : ''} × ${item.quantity}`).join('、') || '—'}
          </div>
        </div>
        <div className="flex items-center justify-between sm:justify-end gap-3 shrink-0">
          <span className="text-lg font-black text-ink">{formatCurrency(order.total_amount)}</span>
          <ChevronDown size={18} className={cn('text-muted transition-transform', open && 'rotate-180')} />
        </div>
      </button>

      {open && (
        <div className="border-t border-edge p-4 sm:p-5 space-y-4">
          <div className="text-[11px] text-muted">訂單編號 <span className="font-mono text-ink">{order.order_id}</span></div>

          <Section title="消費者與收件人">
            <Field label="消費者">{order.consumer_name}</Field>
            <Field label="Email">{order.consumer_email}</Field>
            <Field label="收件人">{[order.recipient_name, order.recipient_phone].filter(Boolean).join('・')}</Field>
            <Field label="收件地址">{order.shipping_method === '7-ELEVEN 取貨' ? '' : order.recipient_address}</Field>
          </Section>

          <div className="space-y-2">
            <div className="text-[11px] font-black text-muted tracking-wider">商品</div>
            <div className="rounded-2xl border border-edge divide-y divide-edge">
              {/* 品項顯示原價小計；優惠碼折扣另外一行（品項的 subtotal 是已扣折扣的實付金額，原價 − 實付 = 折扣） */}
              {order.items.map((item, index) => (
                <div key={index} className="flex items-center justify-between gap-3 px-4 py-2.5 text-xs">
                  <span className="font-bold text-ink">{item.product_name}{item.option_name ? `（${item.option_name}）` : ''}</span>
                  <span className="text-muted whitespace-nowrap">
                    {formatCurrency(item.unit_price)} × {item.quantity}
                    <span className="ml-3 font-bold text-ink">{formatCurrency(itemOriginalSubtotal(item))}</span>
                  </span>
                </div>
              ))}
              {orderDiscount(order) > 0 && (
                <div className="flex justify-between gap-3 px-4 py-2.5 text-xs text-muted">
                  <span>優惠碼折扣{order.promotion_code ? `（${order.promotion_code}）` : ''}</span>
                  <span className="font-bold text-brand whitespace-nowrap">-{formatCurrency(orderDiscount(order))}</span>
                </div>
              )}
              <div className="flex justify-between px-4 py-2.5 text-xs text-muted">
                <span>運費</span><span>{formatCurrency(order.shipping_fee)}</span>
              </div>
              <div className="flex justify-between px-4 py-2.5 text-xs font-black text-ink">
                <span>訂單金額</span>
                <span>{formatCurrency(order.total_amount)}</span>
              </div>
            </div>
          </div>

          <Section title="付款與發票">
            <Field label="付款狀態">{order.payment_status_label}</Field>
            <Field label="綠界交易編號">{order.payment_trade_no}</Field>
            <Field label="銷售發票">{order.invoice_number}</Field>
            <Field label="發票狀態">
              {order.invoice_status === 'issued' ? '已開立' : order.invoice_status === 'failed' ? `開立失敗：${order.invoice_error || ''}` : ''}
            </Field>
          </Section>

          <Section title="出貨物流">
            <Field label="廠商">{order.vendors.map(v => v.name).join('、')}</Field>
            <Field label="運送方式">{order.shipping_method}</Field>
            <Field label="取貨門市">{order.store_name}</Field>
            <Field label="物流編號">{[order.logistics_id, order.cvs_payment_no].filter(Boolean).join('・')}</Field>
            <Field label="出貨狀態">{order.shipping_status_label}</Field>
            <Field label="送達時間">{order.delivered_at ? dateText(order.delivered_at) : ''}</Field>
            <Field label="完成時間">{order.completed_at ? dateText(order.completed_at) : ''}</Field>
            <Field label="取消原因">{order.cancel_reason}</Field>
          </Section>

          {order.returns.length > 0 && (
            <div className="space-y-2">
              <div className="text-[11px] font-black text-muted tracking-wider">退貨</div>
              <div className="rounded-2xl border border-edge divide-y divide-edge">
                {order.returns.map(item => (
                  <div key={item.return_id} className="flex flex-wrap items-center justify-between gap-2 px-4 py-2.5 text-xs">
                    <span className="font-bold text-ink">{item.status_label}・{formatCurrency(item.requested_amount)}</span>
                    <span className="text-muted">{dateText(item.requested_at)}</span>
                  </div>
                ))}
              </div>
              <div className="flex justify-end">
                <button
                  type="button"
                  onClick={() => navigate('/admin/returns?tab=all')}
                  className="text-xs font-bold text-brand hover:underline"
                >
                  到退貨處理查看
                </button>
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  )
}

export default function AdminOrders() {
  const [tab, setTab] = useState('all')
  const [searchInput, setSearchInput] = useState('')
  const [query, setQuery] = useState('')
  const [page, setPage] = useState(1)
  const [data, setData] = useState({ orders: [], counts: {}, total: 0 })
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')

  const load = useCallback(async () => {
    try {
      setLoading(true)
      setError('')
      const response = await getPlatformOrders({
        tab, page, page_size: PAGE_SIZE, ...(query ? { q: query } : {}),
      })
      setData({
        orders: response.data.orders || [],
        counts: response.data.counts || {},
        total: response.data.total || 0,
      })
    } catch (err) {
      setData({ orders: [], counts: {}, total: 0 })
      setError(getErrorMessage(err, '訂單資料載入失敗'))
    } finally {
      setLoading(false)
    }
  }, [tab, page, query])

  useEffect(() => {
    load()
  }, [load])

  const totalPages = Math.max(1, Math.ceil(data.total / PAGE_SIZE))

  const handleSearch = event => {
    event.preventDefault()
    setPage(1)
    setQuery(searchInput.trim())
  }

  return (
    <div className="space-y-6 sm:space-y-8 animate-in fade-in duration-300 p-4 sm:p-0">
      <div className="flex flex-col md:flex-row md:items-end md:justify-between gap-4">
        <div>
          <p className="font-mono text-brand font-medium text-[10px] md:text-xs tracking-[0.25em] mb-2 md:mb-2.5 uppercase">ORDERS</p>
          <h1 className="text-2xl md:text-[28px] font-display font-bold text-ink">訂單管理</h1>
          <p className="text-muted mt-1.5 md:mt-2 text-xs md:text-sm font-medium">
            消費者是跟平台買的：付款、銷售發票、退款由平台負責，廠商負責出貨。點開訂單可以看完整的付款、物流與退貨紀錄。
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
            placeholder="搜尋訂單編號、消費者姓名／Email／手機、收件人"
            className="w-full bg-white border border-edge rounded-full pl-10 pr-4 py-2.5 text-sm outline-none focus:border-brand focus:ring-4 focus:ring-brand/10"
          />
        </div>
        <button type="submit" className="px-5 py-2.5 rounded-full bg-brand hover:bg-brand-dark text-white text-xs font-bold whitespace-nowrap transition-colors">搜尋</button>
        {query && (
          <button
            type="button"
            onClick={() => { setSearchInput(''); setQuery(''); setPage(1) }}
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
            onClick={() => { setTab(item.key); setPage(1) }}
            className={cn(
              'px-3.5 py-1.5 rounded-full text-xs font-bold whitespace-nowrap transition-colors',
              tab === item.key ? 'bg-brand text-white' : 'bg-white border border-edge text-muted hover:text-ink'
            )}
          >
            {item.label}
            {data.counts[item.key] != null && <span className="ml-1 opacity-70">{data.counts[item.key]}</span>}
          </button>
        ))}
      </div>

      {loading ? (
        <div className="py-20 text-center text-sm font-bold text-muted">
          <Loader2 size={18} className="inline animate-spin mr-2" />訂單資料載入中...
        </div>
      ) : error ? (
        <div className="py-20 text-center text-sm font-bold text-red-600">{error}</div>
      ) : data.orders.length === 0 ? (
        <div className="py-20 text-center text-sm font-bold text-muted">目前沒有符合的訂單</div>
      ) : (
        <>
          <div className="space-y-3">
            {data.orders.map(order => <OrderCard key={order.order_id} order={order} />)}
          </div>
          {totalPages > 1 && (
            <div className="flex items-center justify-center gap-3 text-xs font-bold text-muted">
              <button
                type="button"
                disabled={page <= 1}
                onClick={() => setPage(value => value - 1)}
                className="p-2 rounded-full border border-edge bg-white disabled:opacity-40"
              >
                <ChevronLeft size={14} />
              </button>
              <span>{page} / {totalPages}（共 {data.total} 筆）</span>
              <button
                type="button"
                disabled={page >= totalPages}
                onClick={() => setPage(value => value + 1)}
                className="p-2 rounded-full border border-edge bg-white disabled:opacity-40"
              >
                <ChevronRight size={14} />
              </button>
            </div>
          )}
        </>
      )}
    </div>
  )
}
