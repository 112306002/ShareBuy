import React, { useEffect, useState } from 'react'
import { X } from 'lucide-react'
import { formatCurrency } from '../vendor/lib/utils'
import { setAdminProductPrice } from '../api/platform'
import { useToast } from '../vendor/components/ui/Toast'
import { getErrorMessage } from '../errorMessage'

// ======================================================
// 商品定價／改價：售價由平台決定，廠商只填建議售價（後端見 api/vendor_pricing.py）。
// 填售價、優惠價（選填）、成本價（選填）；待定價的商品定價後直接上架，並通知廠商。
// 商品管理頁、首頁的上架工作台共用。
// product：{ id, name, suggestedPrice, isPendingPrice, price, discountedPrice, costPrice }
// ======================================================

function Field({ label, ...props }) {
  return (
    <div className="flex flex-col gap-1.5 w-full">
      <label className="text-xs font-bold text-muted uppercase tracking-wider">{label}</label>
      <input className="w-full bg-mist border border-edge rounded-xl px-4 py-3 text-sm text-ink outline-none focus:border-brand focus:ring-4 focus:ring-brand/10 transition-all" {...props} />
    </div>
  )
}

export default function ProductPriceModal({ product, adminId, onClose, onDone }) {
  const { toast } = useToast()
  const [price, setPrice] = useState('')
  const [discountedPrice, setDiscountedPrice] = useState('')
  const [costPrice, setCostPrice] = useState('')
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')

  useEffect(() => {
    if (!product) return
    setPrice(String(product.isPendingPrice ? (product.suggestedPrice ?? '') : product.price))
    setDiscountedPrice(!product.isPendingPrice && product.discountedPrice != null ? String(product.discountedPrice) : '')
    setCostPrice(product.costPrice != null ? String(product.costPrice) : '')
    setError('')
  }, [product])

  if (!product) return null

  const submit = async () => {
    setSaving(true)
    setError('')
    try {
      const res = await setAdminProductPrice({
        Admin_id: adminId, product_id: product.id, price,
        discounted_price: discountedPrice === '' ? null : discountedPrice,
        ...(costPrice !== '' ? { cost_price: costPrice } : {}),
      })
      toast.success(product.isPendingPrice ? '已定價，商品已上架並通知廠商' : '售價已更新')
      if (res.data.warning) toast.error(res.data.warning)
      onDone()
    } catch (err) {
      setError(getErrorMessage(err, '定價失敗'))
    } finally {
      setSaving(false)
    }
  }

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center p-4">
      <div className="absolute inset-0 bg-ink/40 backdrop-blur-sm" onClick={onClose} />
      <div className="relative w-full max-w-md bg-white rounded-[1.5rem] shadow-2xl border border-edge p-6 space-y-4">
        <div className="flex items-start justify-between gap-3">
          <div className="min-w-0">
            <h2 className="font-display text-xl font-bold text-ink">{product.isPendingPrice ? '商品定價' : '調整售價'}</h2>
            <p className="text-xs font-bold text-muted mt-1 truncate">
              {product.vendorName ? `${product.vendorName}・` : ''}{product.name}
            </p>
          </div>
          <button onClick={onClose} className="p-2 rounded-full text-muted hover:bg-edge hover:text-ink"><X size={18}/></button>
        </div>
        <div className="rounded-xl bg-mist border border-edge px-4 py-3 text-xs font-bold text-muted">
          廠商建議售價：<span className="text-ink">{product.suggestedPrice != null ? formatCurrency(product.suggestedPrice) : '未提供'}</span>
        </div>
        <Field label="售價 *" type="number" min="1" value={price} onChange={e => setPrice(e.target.value)} />
        <Field label="優惠價（選填，要低於售價）" type="number" min="1" value={discountedPrice} onChange={e => setDiscountedPrice(e.target.value)} />
        <Field label="收貨成本價（選填）" type="number" min="0" value={costPrice} onChange={e => setCostPrice(e.target.value)} />
        <p className="text-[11px] font-bold text-muted">
          選項各自的售價、買多優惠請到「商品管理」編輯商品設定。{product.isPendingPrice ? '定價後商品會直接上架，並通知廠商。' : '改價後會通知廠商。'}
        </p>
        {error && <p className="text-sm font-bold text-red-600">{error}</p>}
        <div className="flex justify-end gap-3">
          <button type="button" onClick={onClose} className="px-4 py-2 rounded-full text-sm font-bold text-muted hover:text-ink hover:bg-mist">取消</button>
          <button
            type="button"
            onClick={submit}
            disabled={saving || !price}
            className="px-4 py-2 rounded-full text-sm font-bold bg-brand text-white hover:bg-brand-dark shadow-sm disabled:opacity-50"
          >
            {saving ? '儲存中...' : product.isPendingPrice ? '定價並上架' : '儲存售價'}
          </button>
        </div>
      </div>
    </div>
  )
}
