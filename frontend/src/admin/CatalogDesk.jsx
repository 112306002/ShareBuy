import React, { useCallback, useEffect, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { ArrowRight, Loader2, Megaphone, Package, RefreshCw } from 'lucide-react'
import { getCatalogDashboard } from '../api/platform'
import { getErrorMessage } from '../errorMessage'
import { formatCurrency } from '../vendor/lib/utils'
import usePolling, { CATALOG_SYNC_INTERVAL_MS } from '../usePolling'
import ProductPriceModal from './ProductPriceModal'

// ======================================================
// 上架工作台：上架人員登入後首頁最上方的待辦（跨所有廠商）
// - 待定價商品：售價由平台決定，廠商新增的商品要在這裡定價後才會上架（可直接按「定價」）
// - 待設定折扣的活動：廠商送出、等平台設定優惠碼折扣才上線（點了到活動管理）
// ======================================================

// 商品管理頁的待定價分頁（有廠商就直接切到那家廠商）
const pendingProductsPath = vendorId =>
  `/admin/products?${vendorId ? `vendor_id=${encodeURIComponent(vendorId)}&` : ''}filter=pending`

export default function CatalogDesk() {
  const navigate = useNavigate()
  const adminId = localStorage.getItem('admin_id')
  const [data, setData] = useState(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [pricingProduct, setPricingProduct] = useState(null)

  const load = useCallback(async ({ silent = false } = {}) => {
    try {
      if (!silent) setLoading(true)
      setError('')
      const response = await getCatalogDashboard()
      setData(response.data)
    } catch (err) {
      if (!silent) setError(getErrorMessage(err, '上架工作台載入失敗'))
    } finally {
      if (!silent) setLoading(false)
    }
  }, [])

  useEffect(() => {
    load()
  }, [load])

  usePolling(() => load({ silent: true }), CATALOG_SYNC_INTERVAL_MS, true)

  const counts = data?.counts || {}
  const pendingPrice = data?.pending_price || []
  const pendingDiscount = data?.pending_discount || []
  const total = (counts.pending_price || 0) + (counts.pending_discount || 0)

  return (
    <section className="bg-white border border-edge rounded-[1.5rem] p-4 sm:p-6 shadow-sm">
      <div className="flex items-start justify-between gap-3 mb-4 sm:mb-5">
        <div>
          <h2 className="text-base sm:text-lg font-display font-bold text-ink">上架工作台</h2>
          <p className="text-[11px] sm:text-xs text-muted mt-1">
            {loading
              ? '待辦事項載入中...'
              : total === 0
                ? '目前沒有待定價的商品或待設定折扣的活動 🎉'
                : `共有 ${total} 件待處理（所有廠商）`}
          </p>
        </div>
        <button
          type="button"
          onClick={() => load()}
          disabled={loading}
          className="p-2 rounded-xl border border-edge text-muted hover:text-ink disabled:opacity-50"
          title="重新整理"
        >
          {loading ? <Loader2 size={14} className="animate-spin" /> : <RefreshCw size={14} />}
        </button>
      </div>

      {error ? (
        <p className="py-8 text-center text-xs font-bold text-red-600">{error}</p>
      ) : (
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-3 sm:gap-4">
          <div className={`flex min-w-0 flex-col rounded-2xl border p-4 ${counts.pending_price ? 'border-brand/30 bg-brand-soft/40' : 'border-edge bg-mist'}`}>
            <button type="button" onClick={() => navigate(pendingProductsPath(pendingPrice[0]?.vendor_id))} className="text-left group">
              <div className="flex items-center justify-between">
                <span className="flex items-center gap-1.5 text-xs font-bold text-ink">
                  <Package size={14} className={counts.pending_price ? 'text-brand' : 'text-muted'} />
                  待定價商品
                  <ArrowRight size={12} className="text-muted group-hover:text-brand transition-colors" />
                </span>
                <span className={`text-2xl font-black ${counts.pending_price ? 'text-brand' : 'text-muted'}`}>
                  {loading ? '—' : counts.pending_price || 0}
                </span>
              </div>
              <p className="mt-1 text-[10px] text-muted">廠商新增的商品只有建議售價，定價後才會上架，並通知廠商。</p>
            </button>
            {pendingPrice.length > 0 && (
              <ul className="mt-3 space-y-1.5 border-t border-edge pt-3 max-h-80 overflow-y-auto">
                {pendingPrice.map(row => (
                  <li key={row.product_id} className="flex items-center gap-2 rounded-lg px-2 py-1.5 hover:bg-white">
                    <button type="button" onClick={() => navigate(pendingProductsPath(row.vendor_id))} className="min-w-0 flex-1 text-left">
                      <div className="truncate text-[11px] font-bold text-ink">
                        {row.product_name}{row.is_bundle ? '（組合）' : ''}
                      </div>
                      <div className="truncate text-[10px] text-muted">
                        {row.vendor_name || row.vendor_id}・建議售價 {row.suggested_price != null ? formatCurrency(row.suggested_price) : '未提供'}
                      </div>
                    </button>
                    <button
                      type="button"
                      onClick={() => setPricingProduct({
                        id: row.product_id, name: row.product_name, vendorName: row.vendor_name,
                        suggestedPrice: row.suggested_price, isPendingPrice: true, costPrice: row.cost_price,
                      })}
                      className="shrink-0 rounded-full bg-brand px-3 py-1 text-[11px] font-bold text-white hover:bg-brand-dark"
                    >
                      定價
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </div>

          <div className={`flex min-w-0 flex-col rounded-2xl border p-4 ${counts.pending_discount ? 'border-brand/30 bg-brand-soft/40' : 'border-edge bg-mist'}`}>
            <button type="button" onClick={() => navigate('/admin/campaigns')} className="text-left group">
              <div className="flex items-center justify-between">
                <span className="flex items-center gap-1.5 text-xs font-bold text-ink">
                  <Megaphone size={14} className={counts.pending_discount ? 'text-brand' : 'text-muted'} />
                  待設定折扣的活動
                  <ArrowRight size={12} className="text-muted group-hover:text-brand transition-colors" />
                </span>
                <span className={`text-2xl font-black ${counts.pending_discount ? 'text-brand' : 'text-muted'}`}>
                  {loading ? '—' : counts.pending_discount || 0}
                </span>
              </div>
              <p className="mt-1 text-[10px] text-muted">廠商送出的活動，設定優惠碼折扣後才上線；商品要先定價。</p>
            </button>
            {pendingDiscount.length > 0 && (
              <ul className="mt-3 space-y-1.5 border-t border-edge pt-3">
                {pendingDiscount.map(row => (
                  <li key={row.campaign_id}>
                    <button
                      type="button"
                      // 商品還沒定價的活動要先定價，直接帶去商品管理的待定價分頁
                      onClick={() => navigate(row.product_pending_price
                        ? pendingProductsPath(row.vendor_id)
                        : `/admin/campaigns?vendor_id=${encodeURIComponent(row.vendor_id)}`)}
                      className="w-full text-left rounded-lg px-2 py-1.5 hover:bg-white"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className="truncate text-[11px] font-bold text-ink">{row.name}</span>
                        {row.product_pending_price && <span className="shrink-0 text-[9px] font-bold text-brand">商品待定價</span>}
                      </div>
                      <div className="truncate text-[10px] text-muted">{row.vendor_name || row.vendor_id}</div>
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </div>
        </div>
      )}

      <ProductPriceModal
        product={pricingProduct}
        adminId={adminId}
        onClose={() => setPricingProduct(null)}
        onDone={() => { setPricingProduct(null); load({ silent: true }) }}
      />
    </section>
  )
}
