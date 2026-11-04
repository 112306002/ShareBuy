import React, { useCallback, useEffect, useState } from 'react'
import { Loader2, PackageX, Plus } from 'lucide-react'
import { formatCurrency, cn } from '../vendor/lib/utils'
import {
  createUnclaimedPackage,
  deleteUnclaimedPackage,
  getUnclaimedPackages,
  markUnclaimedRefunded,
  refundUnclaimedPackage,
} from '../api/platform'
import { Modal } from '../vendor/components/ui'
import { useToast } from '../vendor/components/ui/Toast'
import { useConfirm } from '../vendor/components/ui/ConfirmDialog'
import { getErrorMessage } from '../errorMessage'

// ======================================================
// 買家逾期未取貨（退貨處理頁的分頁，平台客服用）
// - 綠界回報逾期未取會自動記一筆；綠界沒回報的情況可以手動登記，登記錯了可以刪除（已退款的不能刪）
// - 已付款（刷卡）的未取訂單由這裡退款：退給買家「已付金額－去程運費」，
//   包裹退回廠商的運費（超商／黑貓）與退款金流手續費記成廠商貨款扣款，訂單改成取消
// - 累積未取會暫停買家的超商取貨／貨到付款，規則見 backend api/unclaimed_packages.py
// ======================================================

const FILTERS = [
  { key: '', label: '全部' },
  { key: 'none', label: '未退款' },
  { key: 'refunding', label: '待人工退款' },
  { key: 'refunded', label: '已退款' },
]

const REFUND_LABELS = {
  none: { label: '未退款', cls: 'bg-gold-soft text-gold-ink' },
  refunding: { label: '待人工退款', cls: 'bg-red-50 text-red-600' },
  refunded: { label: '已退款', cls: 'bg-mist text-muted' },
}

const dateText = (value) => (value ? new Date(value).toLocaleDateString('zh-TW') : '—')
const todayInputValue = () => {
  const now = new Date()
  return `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, '0')}-${String(now.getDate()).padStart(2, '0')}`
}

function SmallButton({ children, onClick, disabled, tone = 'default' }) {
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

function AddRecordModal({ open, onClose, onSaved }) {
  const { toast } = useToast()
  const [orderId, setOrderId] = useState('')
  const [date, setDate] = useState(todayInputValue())
  const [note, setNote] = useState('')
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')

  useEffect(() => {
    if (!open) return
    setOrderId('')
    setDate(todayInputValue())
    setNote('')
    setError('')
  }, [open])

  const submit = async () => {
    if (!orderId.trim()) return setError('請輸入訂單編號')
    if (!note.trim()) return setError('請填寫登記原因')
    try {
      setSaving(true)
      setError('')
      await createUnclaimedPackage({ order_id: orderId.trim(), unclaimed_date: date, note: note.trim() })
      toast.success('已登記未取紀錄')
      onSaved()
      onClose()
    } catch (err) {
      setError(getErrorMessage(err, '登記失敗'))
    } finally {
      setSaving(false)
    }
  }

  const inputClass = 'w-full bg-mist border border-edge rounded-xl px-4 py-2.5 text-sm text-ink outline-none focus:border-brand focus:bg-white'
  return (
    <Modal open={open} onClose={saving ? () => {} : onClose} title="手動登記逾期未取">
      <div className="space-y-4">
        <p className="text-xs text-muted leading-relaxed">
          綠界沒有回報、但確定買家逾期未取時使用。登記後會計入買家的未取次數，累積達門檻會暫停超商取貨或貨到付款。
        </p>
        <label className="block">
          <span className="block text-xs font-bold text-muted mb-1.5">訂單編號</span>
          <input value={orderId} onChange={(e) => setOrderId(e.target.value)} placeholder="貼上完整訂單編號" className={inputClass} />
        </label>
        <label className="block">
          <span className="block text-xs font-bold text-muted mb-1.5">訂單不成立日（包裹退回物流中心的日期）</span>
          <input type="date" value={date} max={todayInputValue()} onChange={(e) => setDate(e.target.value)} className={inputClass} />
        </label>
        <label className="block">
          <span className="block text-xs font-bold text-muted mb-1.5">登記原因</span>
          <textarea
            value={note}
            onChange={(e) => setNote(e.target.value.slice(0, 500))}
            rows={3}
            placeholder="例：門市回報包裹逾期未取，已退回物流中心"
            className={`${inputClass} resize-y`}
          />
        </label>
        {error && <p className="text-xs font-bold text-red-600">{error}</p>}
        <div className="flex gap-3 pt-1">
          <button type="button" onClick={onClose} disabled={saving} className="flex-1 rounded-xl border border-edge bg-white py-2.5 text-sm font-bold text-muted hover:bg-mist">
            取消
          </button>
          <button type="button" onClick={submit} disabled={saving} className="flex-[2] rounded-xl bg-brand py-2.5 text-sm font-bold text-white hover:bg-brand-dark disabled:opacity-50">
            {saving ? '登記中...' : '登記'}
          </button>
        </div>
      </div>
    </Modal>
  )
}

function RecordCard({ record, busy, onRefund, onManualRefunded, onDelete }) {
  const refund = REFUND_LABELS[record.refund_status] || REFUND_LABELS.none
  const prepaid = record.payment_method === 'prepaid'
  const expectedRefund = Math.max(0, (record.order_total || 0) - (record.order_shipping_fee || 0))

  return (
    <div className="bg-white border border-edge rounded-[1.5rem] p-4 sm:p-5 space-y-3">
      <div className="flex flex-col sm:flex-row sm:items-start justify-between gap-2">
        <div className="min-w-0">
          <div className="text-sm font-bold text-ink break-all">訂單 {record.order_id}</div>
          <div className="text-[11px] text-muted mt-0.5">
            {record.buyer_name || '—'}・{record.buyer_email || '—'}{record.buyer_phone ? `・${record.buyer_phone}` : ''}
          </div>
        </div>
        <div className="flex flex-wrap gap-1.5 shrink-0">
          <span className="px-2 py-0.5 rounded-full text-[10px] font-bold bg-cream text-ink">
            {prepaid ? '已付款（刷卡）' : '貨到付款'}
          </span>
          {prepaid && <span className={cn('px-2 py-0.5 rounded-full text-[10px] font-bold', refund.cls)}>{refund.label}</span>}
        </div>
      </div>

      <div className="grid grid-cols-1 sm:grid-cols-3 gap-2 text-xs">
        <div><span className="text-muted">不成立日　</span><span className="font-bold text-ink">{dateText(record.unclaimed_at)}</span></div>
        <div>
          <span className="text-muted">來源　</span>
          <span className="font-bold text-ink">
            {record.source === 'admin' ? `手動登記${record.recorded_by ? `（${record.recorded_by}）` : ''}` : '綠界物流通知'}
          </span>
        </div>
        <div><span className="text-muted">訂單金額　</span><span className="font-bold text-ink">{formatCurrency(record.order_total || 0)}</span></div>
      </div>

      {record.note && (
        <p className="text-xs text-ink bg-mist border border-edge rounded-xl px-3 py-2 whitespace-pre-wrap">{record.note}</p>
      )}

      {(record.buyer_cvs_pickup_restricted_until || record.buyer_cod_restricted_until) && (
        <p className="text-[11px] font-bold text-red-600">
          {record.buyer_cvs_pickup_restricted_until && `此買家超商取貨暫停至 ${dateText(record.buyer_cvs_pickup_restricted_until)}`}
          {record.buyer_cvs_pickup_restricted_until && record.buyer_cod_restricted_until && '；'}
          {record.buyer_cod_restricted_until && `貨到付款暫停至 ${dateText(record.buyer_cod_restricted_until)}`}
        </p>
      )}

      {prepaid && record.refund_status !== 'none' && (
        <div className="text-[11px] text-muted space-y-0.5">
          <div>
            退款 {formatCurrency(record.refund_amount || 0)}（已扣去程運費 {formatCurrency(record.shipping_fee_deducted || 0)}）
            {record.refunded_at && `・${dateText(record.refunded_at)} 完成`}
            {record.ecpay_refund_trade_no && `・綠界單號 ${record.ecpay_refund_trade_no}`}
          </div>
          {record.refund_status === 'refunding' && record.refund_error && (
            <div className="font-bold text-red-600">{record.refund_error}</div>
          )}
          {record.invoice_allowance_error && <div className="text-red-600">折讓：{record.invoice_allowance_error}</div>}
        </div>
      )}

      <div className="flex flex-wrap justify-end gap-2 pt-1">
        {record.refund_status === 'none' && (
          <SmallButton tone="danger" disabled={busy} onClick={() => onDelete(record)}>刪除紀錄</SmallButton>
        )}
        {prepaid && record.refund_status === 'none' && (
          <SmallButton tone="primary" disabled={busy} onClick={() => onRefund(record, expectedRefund)}>
            退款 {formatCurrency(expectedRefund)}（扣運費 {formatCurrency(record.order_shipping_fee || 0)}）
          </SmallButton>
        )}
        {record.refund_status === 'refunding' && (
          <SmallButton tone="primary" disabled={busy} onClick={() => onManualRefunded(record)}>回填綠界退款單號</SmallButton>
        )}
      </div>
    </div>
  )
}

export default function AdminUnclaimed({ query = '' }) {
  const { toast } = useToast()
  const confirm = useConfirm()
  const [filter, setFilter] = useState('')
  const [records, setRecords] = useState([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [busyId, setBusyId] = useState(null)
  const [adding, setAdding] = useState(false)

  const load = useCallback(async () => {
    try {
      setLoading(true)
      setError('')
      const res = await getUnclaimedPackages({
        ...(filter ? { refund_status: filter } : {}),
        ...(query ? { q: query } : {}),
      })
      setRecords(res.data.records || [])
    } catch (err) {
      setRecords([])
      setError(getErrorMessage(err, '未取紀錄載入失敗'))
    } finally {
      setLoading(false)
    }
  }, [filter, query])

  useEffect(() => {
    load()
  }, [load])

  const run = async (record, request, success) => {
    try {
      setBusyId(record.record_id)
      const res = await request()
      toast.success(res.data?.record?.refund_status === 'refunding'
        ? '已確認退款，請到綠界後台完成退刷後回填單號'
        : success)
      await load()
    } catch (err) {
      toast.error(getErrorMessage(err, '操作失敗'))
    } finally {
      setBusyId(null)
    }
  }

  const handleRefund = async (record, amount) => {
    const ok = await confirm({
      title: `確認退款 ${formatCurrency(amount)}？`,
      description: `買家逾期未取，退款會扣除去程運費 ${formatCurrency(record.order_shipping_fee || 0)}；包裹退回廠商的運費與退款金流手續費會從廠商貨款扣除，訂單改為取消。沒有開綠界自動退款時，會變成待人工退款。`,
      confirmText: '確認退款',
    })
    if (ok) run(record, () => refundUnclaimedPackage({ record_id: record.record_id }), '退款已完成')
  }

  const handleManualRefunded = async (record) => {
    const tradeNo = await confirm({
      title: '回填綠界退款單號',
      description: `請先到綠界廠商後台退刷 ${formatCurrency(record.refund_amount || 0)}，再填入退款單號。`,
      confirmText: '完成退款',
      requireReason: true,
      reasonLabel: '綠界退款單號',
      reasonPlaceholder: '綠界後台的退刷交易識別碼',
    })
    if (tradeNo) run(record, () => markUnclaimedRefunded({ record_id: record.record_id, ecpay_refund_trade_no: tradeNo }), '退款已完成')
  }

  const handleDelete = async (record) => {
    const reason = await confirm({
      title: '刪除這筆未取紀錄？',
      description: '刪除後不會再計入買家的未取次數，暫停中的超商取貨／貨到付款會重新計算。',
      confirmText: '刪除',
      danger: true,
      requireReason: true,
      reasonLabel: '刪除原因',
      reasonPlaceholder: '例：買家其實有取貨，綠界回報有誤',
    })
    if (reason) run(record, () => deleteUnclaimedPackage({ record_id: record.record_id, reason }), '已刪除未取紀錄')
  }

  return (
    <div className="space-y-4">
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
        <div className="flex gap-1 p-1 bg-edge/30 rounded-full overflow-x-auto w-fit">
          {FILTERS.map((item) => (
            <button
              key={item.key || 'all'}
              type="button"
              onClick={() => setFilter(item.key)}
              className={cn(
                'px-3 py-1.5 rounded-full text-xs font-bold whitespace-nowrap transition-all',
                filter === item.key ? 'bg-brand text-white shadow-sm' : 'text-muted hover:text-ink'
              )}
            >
              {item.label}
            </button>
          ))}
        </div>
        <button
          type="button"
          onClick={() => setAdding(true)}
          className="self-start sm:self-auto inline-flex items-center gap-1.5 px-4 py-2 rounded-full bg-white border border-edge text-xs font-bold text-ink hover:bg-mist"
        >
          <Plus size={14} /> 手動登記未取
        </button>
      </div>

      <p className="text-[11px] text-muted leading-relaxed">
        刷卡未取：180 天內 3 次暫停超商取貨 30 天；貨到付款未取：60 天內 2 次暫停貨到付款 30 天（皆自最後一筆不成立日起算）。
        已付款的未取訂單退款會扣除去程運費；包裹退回廠商的運費（超商 65 元／黑貓依黑貓運費）與退款金流手續費由廠商負擔。
      </p>

      {loading ? (
        <div className="py-20 text-center text-sm font-bold text-muted">
          <Loader2 size={18} className="inline animate-spin mr-2" />未取紀錄載入中...
        </div>
      ) : error ? (
        <div className="py-20 text-center text-sm font-bold text-red-600">{error}</div>
      ) : records.length === 0 ? (
        <div className="py-20 text-center text-sm font-bold text-muted flex flex-col items-center gap-2">
          <PackageX size={26} className="text-edge" />
          {query ? `找不到符合「${query}」的未取紀錄` : '目前沒有未取紀錄'}
        </div>
      ) : (
        <div className="space-y-4">
          {records.map((record) => (
            <RecordCard
              key={record.record_id}
              record={record}
              busy={busyId === record.record_id}
              onRefund={handleRefund}
              onManualRefunded={handleManualRefunded}
              onDelete={handleDelete}
            />
          ))}
        </div>
      )}

      <AddRecordModal open={adding} onClose={() => setAdding(false)} onSaved={load} />
    </div>
  )
}
