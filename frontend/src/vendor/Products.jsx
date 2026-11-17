import { API_BASE_URL } from '../config';
import React, { useEffect, useState } from 'react'
import { Plus, Search, LayoutGrid, List, Edit3, Trash2, X, Package, ShoppingCart, TrendingUp, Archive } from 'lucide-react'
import { formatCurrency, cn } from './lib/utils'
import { getVendorProducts, createVendorProduct, deleteVendorProduct, updateVendorProduct} from '../api/vendor'
import { useToast } from './components/ui/Toast'
import { useConfirm } from './components/ui/ConfirmDialog'
import { formatApiError, getErrorMessage } from '../errorMessage';
import { vendorAuthHeaders } from '../vendorSession'
import {
  FormSection, OptionPriceStockTable, ProductImagesField, ProductSpecField, imagesFromApi, imagesOptionsPayload, optionFormFromProduct, optionsFromApi, optionsStockTotal, validateOptions,
} from './components/ProductImagesOptionsEditor'
import usePolling, { CATALOG_SYNC_INTERVAL_MS } from '../usePolling'

// 售價由平台決定：廠商只填建議售價，新商品要等平台定價才會上架（後端見 api/vendor_pricing.py）
const statusCfg = {
  pending:  { label: '待平台定價', cls: 'bg-white border border-brand/40 text-brand', dot: 'bg-brand' },
  active:   { label: '推廣中', cls: 'bg-brand-soft text-brand', dot: 'bg-brand' }, // 掛在一個進行中的活動
  idle:     { label: '庫存中', cls: 'bg-cream text-ink', dot: 'bg-brand' }, // 上架中，但沒有進行中的活動
  empty:    { label: '已售完', cls: 'bg-white border border-edge text-muted', dot: 'bg-edge' },
  delisted: { label: '已下架', cls: 'bg-cream text-muted', dot: 'bg-muted' },
}


const ECPAY_GOODS_NAME_FORBIDDEN_PATTERN =
  /[\^'`!@#%&*+\\"<>|_\[\]]/

const ECPAY_FORBIDDEN_CHARS_TEXT =
  '^ \' ` ! @ # % & * + \\ " < > | _ [ ]'

function validateProductNameForEcpay(name) {
  const value = (name || '').trim()

  if (!value) {
    return '請輸入商品名稱'
  }

  if (ECPAY_GOODS_NAME_FORBIDDEN_PATTERN.test(value)) {
    return `商品名稱不可包含：${ECPAY_FORBIDDEN_CHARS_TEXT}`
  }

  return ''
}

function mapProductFromApi(product) {
  return {
    id: product.product_id,
    name: product.product_name,
    sku: `PRODUCT-${String(product.product_id).padStart(5, '0')}`,
    // 廠商 ERP 裡的料號（串接 ERP 對庫存用）
    vendorSku: product.vendor_sku || '',
    // 每筆訂單同一個商品最少要買幾件（同商品不同選項合併計算），預設 1
    minOrderQuantity: product.min_order_quantity || 1,
    category: product.category || '未分類',
    adCategory: product.ad_category || 'other',
    isReturnable: product.is_returnable !== false,
    nonReturnableReason: product.non_returnable_reason || '',
    price: Number(product.price || 0),
    suggestedPrice: product.suggested_price ?? null,
    discountedPrice:
      product.discounted_price === null
        ? null
        : Number(product.discounted_price),
    stock: Number(product.stock || 0),
    // 跟平台談好的收貨成本價（由平台設定，這裡只能看）；null 代表平台還沒設定
    costPrice:
      product.cost_price === null || product.cost_price === undefined
        ? null
        : Number(product.cost_price),
    sold: Number(product.quantity_sold || 0),
    totalSales: Number(product.total_sales || 0),
    thumbnail: product.image_url || '📦',
    imageUrl: product.image_url || '',
    // 多張照片（第一張是封面）與商品選項，見 components/ProductImagesOptionsEditor.jsx
    imageUrls: imagesFromApi(product),
    optionLabel: product.option_label || '',
    optionLabel2: product.option_label2 || '',
    options: optionsFromApi(product),
    quantityPrices: product.quantity_prices || [],
    apiStatus: product.status,
    isPendingPrice: product.status === 'pending_price',
    isPromoting: Boolean(product.is_promoting),
    status:
      product.status === 'pending_price'
        ? 'pending'
        : product.status !== 'active'
        ? 'delisted'
        : Number(product.stock) === 0
          ? 'empty'
          : product.is_promoting
            ? 'active'
            : 'idle'
  }
}

function Card({ children, className = "", hoverable }) {
  return <div className={cn(`bg-white rounded-[1.5rem] border border-edge shadow-sm ${hoverable ? 'hover:border-gold hover:shadow-[0_8px_28px_rgba(26,26,24,0.06)] transition-all' : ''}`, className)}>{children}</div>
}

function StatCard({ label, value, icon: Icon }) {
  return (
    <Card className="p-4 sm:p-5 flex flex-col justify-between hover:shadow-md transition-shadow">
      <div className="flex items-center justify-between mb-2 sm:mb-4">
        <span className="text-xs sm:text-sm font-bold text-muted tracking-wide">{label}</span>
        <div className="text-muted">
          <Icon size={18} className="sm:w-5 sm:h-5" strokeWidth={2.5} />
        </div>
      </div>
      <div className="text-lg sm:text-2xl font-black text-ink font-sans truncate">{value}</div>
    </Card>
  )
}

function Button({ variant = 'default', className, disabled, children, ...props }) {
  const variants = {
    brand: 'bg-brand text-white hover:bg-brand-dark shadow-sm',
    outline: 'border border-edge bg-white text-muted hover:text-brand hover:border-brand',
    ghost: 'text-muted hover:text-ink hover:bg-mist',
    default: 'bg-cream text-ink hover:bg-edge'
  }
  return (
    <button disabled={disabled} className={cn('inline-flex items-center justify-center px-4 py-2 rounded-full text-sm font-bold transition-all disabled:opacity-50 disabled:cursor-not-allowed whitespace-nowrap', variants[variant], className)} {...props}>
      {children}
    </button>
  )
}

function Input({ label, ...props }) {
  return (
    <div className="flex flex-col gap-1.5 w-full">
      <label className="text-xs font-bold text-muted uppercase tracking-wider">{label}</label>
      <input className="w-full bg-mist border border-edge rounded-xl px-4 py-3 text-sm text-ink outline-none focus:border-brand focus:ring-4 focus:ring-brand/10 transition-all placeholder:text-muted/50" {...props} />
    </div>
  )
}

function ProductBadge({ status }) {
  const c = statusCfg[status] ?? statusCfg.idle
  return (
    <span className={cn('inline-flex items-center gap-1.5 px-2.5 sm:px-3 py-1 rounded-full text-[10px] sm:text-[11px] font-bold tracking-wider whitespace-nowrap', c.cls)}>
      <span className={cn('w-1.5 h-1.5 rounded-full shrink-0', c.dot)} />{c.label}
    </span>
  )
}

function Thumb({ emoji, size = 'md' }) {
  const s = { sm: 'w-11 h-11 text-xl rounded-lg', md: 'w-14 h-14 text-3xl rounded-xl', lg: 'w-20 h-20 text-4xl rounded-2xl' }[size]
  const isImageUrl = typeof emoji === 'string' && emoji.startsWith('http')

  if (isImageUrl) {
    return (
      <div className={cn('bg-cream border border-edge overflow-hidden shrink-0', s)}>
        <img src={emoji} alt="" className="w-full h-full object-cover" />
      </div>
    )
  }

  return <div className={cn('bg-cream border border-edge flex items-center justify-center shrink-0', s)}>{emoji}</div>
}

// 平台售價（消費者實際付的價格）；還沒定價時顯示建議售價
function PriceDisplay({ product, size = 'lg' }) {
  const big = size === 'lg' ? 'text-lg' : 'text-sm'
  if (product.isPendingPrice) {
    return (
      <div>
        <div className={cn(big, 'font-black text-muted')}>待平台定價</div>
        {product.suggestedPrice != null && (
          <div className="text-[10px] font-bold text-muted whitespace-nowrap">建議售價 {formatCurrency(product.suggestedPrice)}</div>
        )}
      </div>
    )
  }
  const onSale = product.discountedPrice !== null && product.discountedPrice < product.price
  return (
    <div className={cn(size === 'lg' && 'flex items-baseline gap-2')}>
      <div className={cn(big, 'font-black', onSale ? 'text-muted line-through text-sm' : 'text-ink')}>
        {formatCurrency(product.price)}
      </div>
      {onSale && <div className={cn(big, 'font-black text-brand')}>{formatCurrency(product.discountedPrice)}</div>}
    </div>
  )
}

// 收貨成本價：每月平台依「賣出件數 × 成本價」撥款給您
function CostTag({ costPrice }) {
  if (costPrice === null || costPrice === undefined) {
    return <div className="mt-1 text-[10px] font-bold text-muted whitespace-nowrap">成本價：待平台設定</div>
  }
  return <div className="mt-1 text-[10px] font-bold text-muted whitespace-nowrap">成本價 {formatCurrency(costPrice)}</div>
}


// ─── 簡化版的新增商品 Modal (存入資料庫) ──────────────────────────────────────────
function ProductModal({ open, onClose, onComplete, editingProduct, categoryOptions = [] }) {
  const { toast } = useToast()
  const emptyForm = {
    name: '', sku: '', vendorSku: '', minOrderQuantity: '1', category: '', adCategory: 'other', isReturnable: true, nonReturnableReason: '', suggestedPrice: '',
    stock: '', imageUrl: '', thumbnail: '📦',
    imageUrls: [], quantityPrices: [], hasOptions: false, optionLabel: '', optionLabel2: '', hasSecondLevel: false, hasOptionPrices: false,
    optionValues1: [], optionValues2: [], options: [], hasOptionCosts: false
  }
  
  const [form, setForm] = useState(emptyForm)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')

  const productNameError = validateProductNameForEcpay(form.name)
  const set = k => e => setForm(f => ({ ...f, [k]: e.target.value }))

  // 上傳一張照片，回傳網址（多張照片元件會逐張呼叫）
  const uploadImage = async file => {
    const formData = new FormData();
    formData.append('image', file);
    try {
      const res = await fetch(`${API_BASE_URL}/api/vendor/product/upload-image`, {
        method: "POST",
        headers: vendorAuthHeaders(),
        body: formData,
      });
      const data = await res.json();
      if (data.success) return data.image_url;
      toast.error(formatApiError(data.err) || "上傳失敗");
    } catch (err) {
      toast.error("上傳失敗，請確認後端是否正常運作");
    }
    return null;
  };

  useEffect(() => {
    if (editingProduct) {
      setForm({
        name: editingProduct.name || '',
        sku: editingProduct.sku || '',
        vendorSku: editingProduct.vendorSku || '',
        minOrderQuantity: String(editingProduct.minOrderQuantity || 1),
        category: editingProduct.category || '',
        adCategory: editingProduct.adCategory || 'other',
        isReturnable: editingProduct.isReturnable !== false,
        nonReturnableReason: editingProduct.nonReturnableReason || '',
        suggestedPrice: editingProduct.suggestedPrice ?? '',
        stock: editingProduct.stock ?? '',
        imageUrl: editingProduct.imageUrl || '',
        thumbnail: editingProduct.thumbnail || '📦',
        imageUrls: editingProduct.imageUrls || [],
        ...optionFormFromProduct(editingProduct)
      })
    } else {
      setForm(emptyForm)
    }
    setError('')
  }, [editingProduct, open])
  
  async function finish() {
    try {
      setError('')
      // 按鈕不再因為欄位不完整就變灰（以前按不下去也不知道原因），改成按下去時說明哪裡要修正
      const suggested = form.suggestedPrice === '' ? null : Number(form.suggestedPrice)
      const validationError = validateProductNameForEcpay(form.name)
        || (!editingProduct && suggested === null ? '請填寫建議售價' : '')
        || (suggested !== null && !(Number.isInteger(suggested) && suggested > 0) ? '建議售價要填大於 0 的整數' : '')
        || (!form.hasOptions && form.stock === '' ? '請填寫庫存' : '')
        || validateOptions(form)
      if (validationError) { setError(validationError); toast.error(validationError); return; }
      setSaving(true)
      await onComplete(form)
      setForm(emptyForm)
      onClose()
    } catch (err) {
      const message = getErrorMessage(err, '商品儲存失敗')
      setError(message)
      toast.error(message)
    } finally {
      setSaving(false)
    }
  }

  if (!open) return null
  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center p-2 sm:p-4 animate-in fade-in duration-200">
      <div className="absolute inset-0 bg-ink/40 backdrop-blur-sm" onClick={onClose} />
      <div className="relative w-full max-w-3xl bg-white rounded-[1.5rem] sm:rounded-[2rem] shadow-2xl overflow-hidden border border-edge animate-in zoom-in-95 duration-300 flex flex-col max-h-[95vh] sm:max-h-[92vh]">
        
        <div className="px-4 sm:px-8 pt-5 sm:pt-8 pb-4 sm:pb-5 border-b border-edge bg-mist flex justify-between items-start sm:items-center shrink-0">
          <div>
            <h2 className="font-display text-xl sm:text-2xl font-bold text-ink">{editingProduct ? '修改商品資料' : '新增至商品庫'}</h2>
            <p className="text-[11px] sm:text-xs font-bold text-muted mt-1">
              {editingProduct ? '更新庫存與基本資訊；售價由平台決定' : '建立基礎商品資料，平台定價後上架'}
            </p>
          </div>
          <button onClick={onClose} className="p-2 rounded-full text-muted hover:bg-edge hover:text-ink transition-colors -mr-2 sm:mr-0"><X size={18}/></button>
        </div>

        <div className="px-4 sm:px-8 py-5 sm:py-6 overflow-y-auto flex-1 space-y-6">
          <FormSection step="1" title="基本資訊" description="商品照片、名稱與分類，會顯示在商城與 KOC 申請頁。">
            <ProductImagesField
              imageUrls={form.imageUrls}
              onChange={urls => setForm(prev => ({ ...prev, imageUrls: urls, imageUrl: urls[0] || '', thumbnail: urls[0] || '📦' }))}
              uploadImage={uploadImage}
            />
            <div>
              <Input label="商品名稱 *" value={form.name} onChange={set('name')} placeholder="例：深層保濕精華液" />
              <p className={`mt-1.5 text-[10px] sm:text-[11px] font-bold ${form.name && productNameError ? 'text-red-600' : 'text-muted'}`}>
                {form.name && productNameError ? productNameError : `為符合物流規範，請勿使用：${ECPAY_FORBIDDEN_CHARS_TEXT}`}
              </p>
            </div>
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
              <div className="flex flex-col gap-1.5 w-full">
                <label className="text-xs font-bold text-muted uppercase tracking-wider">類別</label>
                <select value={form.category} onChange={set('category')} className="w-full bg-mist border border-edge rounded-xl px-4 py-3 text-sm outline-none">
                  <option value="">選擇類別</option>
                  {categoryOptions.map(c => <option key={c.code} value={c.code}>{c.label}</option>)}
                </select>
              </div>
              <div className="flex flex-col gap-1.5 w-full">
                <label className="text-xs font-bold text-muted uppercase tracking-wider">廣告檢查類別</label>
                <select value={form.adCategory || 'other'} onChange={set('adCategory')} className="w-full bg-mist border border-edge rounded-xl px-4 py-3 text-sm outline-none">
                  <option value="food">食品</option>
                  <option value="cosmetic">化粧品</option>
                  <option value="medical_device">醫療器材</option>
                  <option value="drug">藥品</option>
                  <option value="other">其他</option>
                </select>
                <p className="text-[10px] sm:text-[11px] text-muted">用於檢查 KOC 文案的合規規則</p>
              </div>
            </div>
            <Input label="廠商料號（選填）" value={form.vendorSku} onChange={set('vendorSku')} placeholder="廠商 ERP 裡的料號，串接 ERP 時用來對庫存" />
          </FormSection>

          <FormSection step="2" title="商品規格" description="先選這個商品是單一規格，還是有顏色、尺寸等多種選項（最多兩層）。">
            <ProductSpecField form={form} setForm={setForm} />
          </FormSection>

          <FormSection
            step="3"
            title="價格與庫存"
            description="售價由平台決定：請填建議售價給平台參考，平台定價後商品才會上架。"
          >
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
              <Input
                label={editingProduct ? '建議售價（選填）' : '建議售價 *'}
                type="number"
                min="1"
                value={form.suggestedPrice}
                onChange={set('suggestedPrice')}
                placeholder="例：1200"
              />
              {!form.hasOptions && (
                <Input label="庫存數量 *" type="number" value={form.stock} onChange={set('stock')} />
              )}
              <Input
                label="每筆訂單最少買幾件"
                type="number"
                min="1"
                max="99"
                value={form.minOrderQuantity}
                onChange={set('minOrderQuantity')}
                placeholder="1（不限制）"
              />
              {editingProduct && (
                <div className="sm:col-span-2 grid grid-cols-1 sm:grid-cols-2 gap-4">
                  <div className="bg-mist border border-edge rounded-xl px-4 py-3">
                    <div className="text-xs font-bold text-muted">平台售價</div>
                    <div className="mt-1"><PriceDisplay product={editingProduct} size="sm" /></div>
                    {editingProduct.quantityPrices.length > 0 && (
                      <div className="mt-1 text-[11px] font-bold text-muted">
                        買多優惠：{editingProduct.quantityPrices.map(tier => `${tier.min_quantity} 件起每件 ${formatCurrency(tier.unit_price)}`).join('、')}
                      </div>
                    )}
                    <p className="mt-1 text-[10px] sm:text-[11px] font-bold text-muted">消費者實際付的價格，由平台設定。</p>
                  </div>
                  <div className="bg-mist border border-edge rounded-xl px-4 py-3">
                    <div className="text-xs font-bold text-muted">收貨成本價</div>
                    <div className="mt-1 text-sm font-black text-ink">
                      {editingProduct.costPrice === null ? '待平台設定' : formatCurrency(editingProduct.costPrice)}
                      {form.hasOptions && form.hasOptionCosts && <span className="ml-2 text-xs font-bold text-muted">（部分選項另有成本價，見下表）</span>}
                    </div>
                    <p className="mt-1 text-[10px] sm:text-[11px] font-bold text-muted">
                      跟平台談好的單件成本價，由平台設定；每月貨款 = 賣出件數 × 成本價。如需調整請聯繫平台客服。
                    </p>
                  </div>
                </div>
              )}
            </div>

            {form.hasOptions && (
              <OptionPriceStockTable form={form} setForm={setForm} priceEditable={false} />
            )}
          </FormSection>

          <FormSection step="4" title="七天鑑賞期退貨" description="依消保法規定，不可退貨須為法定例外情況之一。">
            <div className="flex flex-col gap-1.5 w-full">
              <div className="flex gap-3">
                <button
                  type="button"
                  onClick={() => setForm(prev => ({ ...prev, isReturnable: true, nonReturnableReason: '' }))}
                  className={`flex-1 rounded-xl border px-4 py-3 text-sm font-bold transition-colors ${
                    form.isReturnable
                      ? 'border-brand bg-brand text-white'
                      : 'border-edge bg-mist text-muted'
                  }`}
                >
                  可退貨
                </button>
                <button
                  type="button"
                  onClick={() => setForm(prev => ({ ...prev, isReturnable: false }))}
                  className={`flex-1 rounded-xl border px-4 py-3 text-sm font-bold transition-colors ${
                    !form.isReturnable
                      ? 'border-brand bg-brand text-white'
                      : 'border-edge bg-mist text-muted'
                  }`}
                >
                  不可退貨
                </button>
              </div>

              {!form.isReturnable && (
                <select
                  value={form.nonReturnableReason}
                  onChange={set('nonReturnableReason')}
                  className="w-full bg-mist border border-edge rounded-xl px-4 py-3 text-sm outline-none mt-2"
                >
                  <option value="">請選擇不可退貨原因</option>
                  <option value="perishable">易腐敗、保存期限較短，或退貨時將逾期</option>
                  <option value="customized">客製化商品、服務</option>
                  <option value="periodical">報紙、期刊或雜誌</option>
                  <option value="opened_media">經拆封的影音商品或電腦軟體</option>
                  <option value="digital_content">經消費者同意而提供的非有形媒介數位內容或提供即完成的線上服務</option>
                  <option value="opened_hygiene">已拆封的個人衛生用品</option>
                  <option value="air_transport">國際航空客運服務</option>
                </select>
              )}
            </div>
          </FormSection>
        </div>

        {/* 錯誤訊息放在按鈕正上方：以前放在表單最底下，表單長的時候看不到，按了像沒反應 */}
        {error && (
          <p className="px-4 sm:px-8 py-2.5 border-t border-red-100 bg-red-50 text-sm font-bold text-red-600 shrink-0">{error}</p>
        )}
        <div className="px-4 sm:px-8 py-4 sm:py-5 border-t border-edge flex flex-col sm:flex-row gap-3 sm:gap-4 bg-mist justify-end shrink-0">
          <Button variant="ghost" onClick={onClose} className="w-full sm:w-auto order-2 sm:order-1">取消</Button>
          <Button
            variant="brand"
            onClick={finish}
            disabled={saving}
            className="w-full sm:w-auto order-1 sm:order-2"
          >
            {saving ? '儲存中...' : editingProduct ? '儲存修改' : '新增商品'}
          </Button>
        </div>
      </div>
    </div>
  )
}

// ─── Main ─────────────────────────────────────────────────────────────────────
export default function Products() {
  const { toast } = useToast()
  const confirm = useConfirm()
  const [prods, setProds] = useState([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [editingProduct, setEditingProduct] = useState(null)
  const [filter, setFilter]     = useState('all')
  const [search, setSearch]     = useState('')
  const [view, setView]         = useState('grid')
  const [modalOpen, setModalOpen] = useState(false)
  const [categoryOptions, setCategoryOptions] = useState([])

  const vendorId = localStorage.getItem('vendor_id')

  useEffect(() => {
    async function loadCategories() {
      try {
        const res = await fetch(`${API_BASE_URL}/api/consumer/product/categories`)
        const data = await res.json()
        if (Array.isArray(data)) {
          setCategoryOptions(data)
        }
      } catch (err) {
        // 分類清單載入失敗不影響商品本身的讀取/編輯，選單留空、下拉框只會剩「選擇類別」
        console.error('商品分類載入失敗', err)
      }
    }
    loadCategories()
  }, [])

  // silent：背景同步用（平台端代為上架、修改的商品會自動出現），不顯示載入中與錯誤
  async function loadProducts({ silent = false } = {}) {
    if (!vendorId) {
      setError('尚未登入廠商帳號')
      setLoading(false)
      return
    }
    try {
      if (!silent) {
        setLoading(true)
        setError('')
      }
      const response = await getVendorProducts(vendorId)
      setProds(response.data.products.map(mapProductFromApi))
    } catch (err) {
      if (!silent) setError(getErrorMessage(err, '商品資料載入失敗'))
    } finally {
      if (!silent) setLoading(false)
    }
  }

  useEffect(() => {
    loadProducts()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [vendorId])

  usePolling(() => loadProducts({ silent: true }), CATALOG_SYNC_INTERVAL_MS, Boolean(vendorId))

  const filtered = prods.filter(p =>
    (filter === 'all' || p.status === filter) &&
    (!search || p.name.includes(search) || p.sku?.toLowerCase().includes(search.toLowerCase()))
  )

  const categoryLabelMap = Object.fromEntries(categoryOptions.map(c => [c.code, c.label]))
  const displayCategory = (code) => categoryLabelMap[code] || code || '未分類'

  const handleOpenCreate = () => {
    setEditingProduct(null)
    setModalOpen(true)
  }

  const handleOpenEdit = (product) => {
    setEditingProduct(product)
    setModalOpen(true)
  }

  const handleDelete = async product => {
    const confirmed = await confirm({
      title: `刪除商品「${product.name}」？`,
      description: '刪除後此商品將從商品列表中移除，此動作無法復原。',
      confirmText: '刪除商品',
      danger: true,
    })
    if (!confirmed) return
    try {
      setError('')
      const response = await deleteVendorProduct({ vendor_id: vendorId, product_id: product.id })
      if (response.data?.success === false) throw new Error(response.data.err || '刪除商品失敗')
      setProds(previous => previous.filter(item => item.id !== product.id))
      toast.success('商品已刪除')
    } catch (err) {
      setError(getErrorMessage(err, '刪除商品失敗'))
    }
  }

  const handleSave = async form => {
    if (!vendorId) throw new Error('找不到廠商編號，請重新登入')
    // 售價、優惠價、選項售價、買多優惠由平台設定，這裡只送建議售價（後端也不會吃其他價格欄位）
    const { quantity_prices: _ignoredTiers, ...imagesOptions } = imagesOptionsPayload(form)
    const payload = {
      vendor_id: vendorId, product_name: form.name.trim(),
      ...(form.suggestedPrice !== '' ? { suggested_price: Number(form.suggestedPrice) } : {}),
      stock: form.hasOptions ? optionsStockTotal(form.options) : Number(form.stock),
      category: form.category || '', ad_category: form.adCategory || 'other',
      is_returnable: form.isReturnable, non_returnable_reason: form.isReturnable ? null : (form.nonReturnableReason || null),
      ...(editingProduct && !editingProduct.isPendingPrice ? { status: editingProduct.apiStatus } : {}),
      vendor_sku: form.vendorSku.trim(),
      min_order_quantity: Number(form.minOrderQuantity) || 1,
      ...imagesOptions,
    }
    if (editingProduct) {
      await updateVendorProduct({ ...payload, product_id: editingProduct.id })
    } else {
      await createVendorProduct(payload)
    }
    // 重新讀一次商品列表，拿到後端算好的庫存加總與選項編號
    const response = await getVendorProducts(vendorId)
    setProds(response.data.products.map(mapProductFromApi))
  }

  const handleToggleStatus = async product => {
    if (!vendorId) { setError('找不到廠商編號，請重新登入'); return }
    const nextStatus = product.apiStatus === 'active' ? 'inactive' : 'active'
    try {
      setError('')
      const res = await updateVendorProduct({
        vendor_id: vendorId, product_id: product.id, product_name: product.name, stock: product.stock,
        category: product.category === '未分類' ? '' : product.category, ad_category: product.adCategory || 'other',
        image_url: product.imageUrl || '', status: nextStatus
      })
      setProds(previous => previous.map(item => item.id === product.id ? {
        ...item, apiStatus: nextStatus,
        status: nextStatus !== 'active' ? 'delisted' : item.stock === 0 ? 'empty' : item.isPromoting ? 'active' : 'idle'
      } : item))

      // 商品下架/上架會連動用這個商品推廣的 KOC 任務，告訴廠商連動了幾筆
      if (nextStatus === 'inactive' && res.data.moved_mission_count > 0) {
        toast.success(`已下架，${res.data.moved_mission_count} 個 KOC 任務已移到已結案`)
      } else if (nextStatus === 'active') {
        if (res.data.skipped_mission_count > 0) {
          toast.success(`已重新上架，但活動已過期，${res.data.skipped_mission_count} 個任務維持已結案`)
        } else if (res.data.restored_mission_count > 0) {
          toast.success(`已重新上架，${res.data.restored_mission_count} 個任務已復原階段`)
        }
      }
    } catch (err) {
      setError(getErrorMessage(err, '商品狀態更新失敗'))
    }
  }

  const stats = {
    total:     prods.length,
    active:    prods.filter(p => p.status === 'active').length,
    totalSold: prods.reduce((s,p) => s+p.sold, 0),
    gmv:       prods.reduce((s,p) => s+(p.totalSales || 0), 0),
  }

  if (loading) {
    return <div className="py-20 text-center text-sm font-bold text-muted">商品資料載入中...</div>
  }

  return (
    <div className="space-y-6 sm:space-y-8 animate-in fade-in duration-300 p-4 sm:p-0">
      
      {/* 頂部標題 */}
      <div className="flex items-center justify-between">
        <h2 className="text-lg sm:text-xl font-display font-bold text-ink flex items-center gap-3">
          <span className="w-1.5 h-6 bg-brand rounded-full inline-block"></span>
          商品庫管理
        </h2>
      </div>

      {error && (
        <div className="rounded-xl border border-red-200 bg-red-50 p-4 text-sm font-bold text-red-700">
          {String(error)}
        </div>
      )}

      {/* KPI 卡片 */}
      <div className="grid grid-cols-2 lg:grid-cols-4 gap-4 sm:gap-6">
        <StatCard label="商品庫總數"  value={stats.total}                 icon={Archive}      />
        <StatCard label="推廣中商品"  value={stats.active}                icon={Package}      />
        <StatCard label="歷史總銷量"  value={stats.totalSold}             icon={ShoppingCart} />
        <StatCard label="歷史總 GMV"  value={formatCurrency(stats.gmv)}   icon={TrendingUp}   />
      </div>

      {/* 操作列 */}
      <div className="flex flex-col sm:flex-row sm:items-center gap-3 sm:gap-4 flex-wrap">
        
        {/* 過濾標籤 */}
        <div className="flex gap-2 p-1 bg-edge/30 rounded-full overflow-x-auto w-full sm:w-auto scrollbar-hide">
          {[['all','全部商品'],['pending','待定價'],['active','推廣中'],['idle','庫存中'],['empty','已售完']].map(([v,l]) => (
            <button key={v} onClick={() => setFilter(v)} className={cn('px-4 sm:px-5 py-2 rounded-full text-[13px] sm:text-sm font-bold transition-all whitespace-nowrap',
              filter===v ? 'bg-brand text-white shadow-sm' : 'text-muted hover:text-ink')}>{l}</button>
          ))}
        </div>
        
        {/* 搜尋框與按鈕列 */}
        <div className="flex items-center gap-2 sm:gap-3 w-full sm:w-auto sm:ml-auto">
          {/* 搜尋框 */}
          <div className="flex-1 sm:flex-none flex items-center gap-2 sm:gap-3 bg-white border border-edge rounded-full px-4 sm:px-5 py-2 sm:py-2.5 w-full sm:w-64 focus-within:border-brand transition-colors shadow-sm">
            <Search size={16} className="text-muted shrink-0"/>
            <input value={search} onChange={e => setSearch(e.target.value)} placeholder="搜尋商品…"
              className="bg-transparent text-sm text-ink placeholder:text-muted/60 outline-none w-full font-bold"/>
          </div>

          {/* 視圖切換 */}
          <div className="hidden sm:flex bg-white border border-edge rounded-full overflow-hidden shadow-sm p-1 shrink-0">
            <button onClick={() => setView('grid')} className={cn('p-2 rounded-full transition-colors', view==='grid' ? 'bg-cream text-ink' : 'text-muted hover:text-ink')}><LayoutGrid size={16}/></button>
            <button onClick={() => setView('list')} className={cn('p-2 rounded-full transition-colors', view==='list' ? 'bg-cream text-ink' : 'text-muted hover:text-ink')}><List size={16}/></button>
          </div>

          <Button variant="brand" onClick={handleOpenCreate} className="gap-2 px-4 sm:px-6 py-2 sm:py-2.5 shrink-0">
            <Plus size={16} />
            <span className="hidden sm:inline">新增商品</span>
            <span className="sm:hidden">新增</span>
          </Button>
        </div>
      </div>

      {/* 網格視圖 (Grid View) */}
      {view === 'grid' && (
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4 gap-4 sm:gap-6">
          {filtered.map(p => {
            const soldPct = p.stock+p.sold > 0 ? Math.round(p.sold/(p.stock+p.sold)*100) : 0
            return (
              <Card key={p.id} hoverable className="p-5 sm:p-6 flex flex-col gap-4 group relative overflow-hidden">
                <div className="absolute top-3 right-3 sm:top-4 sm:right-4 flex gap-1.5 sm:gap-2 opacity-100 sm:opacity-0 sm:group-hover:opacity-100 transition-opacity z-10">
                  <button
                    onClick={() => handleToggleStatus(p)}
                    disabled={p.stock === 0 || p.isPendingPrice}
                    title={p.isPendingPrice ? '平台定價後才能上架' : undefined}
                    className="px-2.5 sm:px-3 py-1.5 sm:py-2 bg-white/95 rounded-full shadow-sm border border-edge text-[11px] sm:text-xs font-bold text-muted hover:text-brand disabled:opacity-40 disabled:cursor-not-allowed"
                  >
                    {p.apiStatus === 'active' ? '下架' : '上架'}
                  </button>
                  <button onClick={() => handleOpenEdit(p)} className="p-1.5 sm:p-2 bg-white/95 rounded-full shadow-sm border border-edge text-muted hover:text-brand"><Edit3 size={14} /></button>
                  <button onClick={e => { e.preventDefault(); e.stopPropagation(); handleDelete(p); }} className="p-1.5 sm:p-2 bg-white/95 rounded-full shadow-sm border border-edge text-muted hover:text-[#D93025]"><Trash2 size={14} /></button>
                </div>
                
                <div className="flex items-start gap-3 sm:gap-4 mt-8 sm:mt-0">
                  <Thumb emoji={p.thumbnail}/>
                  <div className="flex-1 min-w-0 pt-1">
                    <div className="text-sm font-bold text-ink line-clamp-2 leading-snug mb-1">{p.name}</div>
                    <div className="text-[10px] text-muted font-mono tracking-wider">{p.sku || '無 SKU'}{p.vendorSku ? `・料號 ${p.vendorSku}` : ''}</div>
                  </div>
                </div>

                <div className="flex items-end justify-between gap-3 mt-2">
                  <div className="min-w-0">
                    <PriceDisplay product={p} />
                    <CostTag costPrice={p.costPrice} />
                    <div className="text-[11px] font-bold text-muted mt-0.5">{displayCategory(p.category)}</div>
                  </div>
                  <div className="shrink-0"><ProductBadge status={p.status}/></div>
                </div>

                <div className="mt-auto pt-2">
                  <div className="flex justify-between text-[10px] sm:text-[11px] font-bold text-muted mb-2">
                    <span>剩餘庫存 {p.stock}</span><span className="text-brand">歷史售出 {p.sold}</span>
                  </div>
                  <div className="h-1.5 bg-cream rounded-full overflow-hidden">
                    <div className="h-full bg-brand rounded-full transition-all duration-1000" style={{ width:`${soldPct}%` }}/>
                  </div>
                </div>
              </Card>
            )
          })}
          {filtered.length === 0 && <div className="col-span-full py-20 text-center text-sm font-bold text-muted">商品庫中沒有資料</div>}
        </div>
      )}

      {/* 列表視圖 (List View) */}
      {view === 'list' && (
        <div className="bg-white rounded-[1.5rem] sm:rounded-[2rem] border border-edge shadow-sm overflow-hidden w-full">
          <div className="overflow-x-auto w-full">
            <table className="w-full text-left border-collapse min-w-[900px]">
              <thead>
                <tr className="bg-mist border-b border-edge">
                  {['商品資訊','類別','平台售價','剩餘庫存','歷史售出','目前狀態','操作'].map(h => (
                    <th key={h} className="p-4 sm:p-5 text-xs font-bold text-muted tracking-widest whitespace-nowrap">{h}</th>
                  ))}
                </tr>
              </thead>
              <tbody className="divide-y divide-edge">
                {filtered.length > 0 ? filtered.map(p => (
                  <tr key={p.id} className="hover:bg-mist transition-colors group">
                    <td className="p-4 sm:p-5">
                      <div className="flex items-center gap-3 sm:gap-4"><Thumb emoji={p.thumbnail} size="sm"/>
                        <div className="max-w-[200px]"><div className="text-sm font-bold text-ink mb-1 truncate">{p.name}</div><div className="text-[10px] font-bold text-muted font-mono tracking-wider">{p.sku}{p.vendorSku ? `・料號 ${p.vendorSku}` : ''}</div></div>
                      </div>
                    </td>
                    <td className="p-4 sm:p-5 text-xs font-bold text-muted">{displayCategory(p.category)}</td>
                    <td className="p-4 sm:p-5">
                      <PriceDisplay product={p} size="sm" />
                      <CostTag costPrice={p.costPrice} />
                    </td>
                    <td className="p-4 sm:p-5 text-sm font-bold text-muted">{p.stock}</td>
                    <td className="p-4 sm:p-5 text-sm font-black text-brand">{p.sold}</td>
                    <td className="p-4 sm:p-5"><ProductBadge status={p.status}/></td>
                    <td className="p-4 sm:p-5">
                      <div className="flex gap-2 opacity-100 sm:opacity-0 sm:group-hover:opacity-100 transition-opacity">
                        <button onClick={() => handleOpenEdit(p)} className="p-2 rounded-full bg-white border border-edge text-muted hover:text-brand hover:border-brand hover:bg-[#FFF0F0] transition-colors shadow-sm"><Edit3 size={14}/></button>
                        <button onClick={e => { e.preventDefault(); e.stopPropagation(); handleDelete(p); }} className="p-2 rounded-full bg-white border border-edge text-muted hover:text-[#D93025] hover:border-[#D93025] hover:bg-[#FFF0F0] transition-colors shadow-sm"><Trash2 size={14} /></button>
                        <button onClick={() => handleToggleStatus(p)} disabled={p.stock === 0 || p.isPendingPrice} title={p.isPendingPrice ? '平台定價後才能上架' : undefined} className="px-3 py-2 rounded-full bg-white border border-edge text-xs font-bold text-muted hover:text-brand disabled:opacity-40 whitespace-nowrap">
                          {p.apiStatus === 'active' ? '下架' : '上架'}
                        </button>
                      </div>
                    </td>
                  </tr>
                )) : <tr><td colSpan={7} className="py-20 text-center text-sm font-bold text-muted">商品庫中沒有資料</td></tr>}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {/* 新增商品彈窗 */}
      <ProductModal
        open={modalOpen}
        editingProduct={editingProduct}
        categoryOptions={categoryOptions}
        onClose={() => {
          setModalOpen(false)
          setEditingProduct(null)
        }}
        onComplete={handleSave}
      />
    </div>
  )
}