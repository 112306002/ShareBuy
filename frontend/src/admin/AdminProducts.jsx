import { API_BASE_URL } from '../config';
import React, { useEffect, useRef, useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { Plus, Search, LayoutGrid, List, Edit3, Trash2, X, Package, ShoppingCart, TrendingUp, Archive, Check, ChevronLeft, ChevronRight } from 'lucide-react'
import { formatCurrency, cn } from '../vendor/lib/utils'
import { getAdminVendorList, getAdminProductList, createAdminProduct, deleteAdminProduct, updateAdminProduct, getCatalogDashboard } from '../api/platform'
import { useToast } from '../vendor/components/ui/Toast'
import { useConfirm } from '../vendor/components/ui/ConfirmDialog'
import { formatApiError, getErrorMessage } from '../errorMessage';
import {
  FormSection, OptionPriceStockTable, OptionPriceToggles, ProductImagesField, ProductSpecField, QuantityPricesField, imagesFromApi, imagesOptionsPayload, optionFormFromProduct, optionsFromApi, optionsStockTotal, validateOptions, validateQuantityPrices,
} from '../vendor/components/ProductImagesOptionsEditor'
import usePolling, { CATALOG_SYNC_INTERVAL_MS } from '../usePolling'
import VendorPicker from './VendorPicker'
import ProductPriceModal from './ProductPriceModal'

// 售價由平台決定：廠商新增的商品只有建議售價，要在這裡「定價」後才會上架（後端見 api/vendor_pricing.py）
const statusCfg = {
  pending:  { label: '待定價', cls: 'bg-white border border-brand/40 text-brand', dot: 'bg-brand' },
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
    // 收貨成本價：由平台設定（廠商端只能看、不能改），null 代表還沒設定
    costPrice:
      product.cost_price === null || product.cost_price === undefined
        ? null
        : Number(product.cost_price),
    sold: Number(product.quantity_sold || 0),
    totalSales: Number(product.total_sales || 0),
    thumbnail: product.image_url || '📦',
    imageUrl: product.image_url || '',
    // 多張照片（第一張是封面）與商品選項，見 vendor/components/ProductImagesOptionsEditor.jsx
    imageUrls: imagesFromApi(product),
    optionLabel: product.option_label || '',
    optionLabel2: product.option_label2 || '',
    options: optionsFromApi(product),
    quantityPrices: product.quantity_prices || [],
    apiStatus: product.status,
    // 組合商品也列在這裡讓平台定價／改價；組合內容、上下架在活動管理的組合流程處理
    isBundle: Boolean(product.is_bundle),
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
    <Card className="min-w-0 p-4 sm:p-5 flex flex-col justify-between hover:shadow-md transition-shadow">
      <div className="flex items-center justify-between mb-2 sm:mb-4">
        <span className="min-w-0 truncate text-xs sm:text-sm font-bold text-muted tracking-wide">{label}</span>
        <div className="shrink-0 text-muted">
          <Icon size={18} className="sm:w-5 sm:h-5" strokeWidth={2.5} />
        </div>
      </div>
      <div className="text-lg sm:text-2xl font-black text-ink font-sans truncate" title={String(value)}>{value}</div>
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

// 商品售價；還沒定價時顯示廠商的建議售價
function PriceDisplay({ product, size = 'lg' }) {
  const big = size === 'lg' ? 'text-lg' : 'text-sm'
  if (product.isPendingPrice) {
    return (
      <div>
        <div className={cn(big, 'font-black text-brand')}>待定價</div>
        {product.suggestedPrice != null && (
          <div className="text-[10px] font-bold text-muted whitespace-nowrap">廠商建議售價 {formatCurrency(product.suggestedPrice)}</div>
        )}
      </div>
    )
  }
  const onSale = product.discountedPrice !== null && product.discountedPrice < product.price
  return (
    <div>
      <div className={cn(size === 'lg' && 'flex items-baseline gap-2')}>
        <div className={cn(big, 'font-black', onSale ? 'text-muted line-through text-sm' : 'text-ink')}>{formatCurrency(product.price)}</div>
        {onSale && <div className={cn(big, 'font-black text-brand')}>{formatCurrency(product.discountedPrice)}</div>}
      </div>
      {product.suggestedPrice != null && product.suggestedPrice !== product.price && (
        <div className="text-[10px] font-bold text-muted whitespace-nowrap">廠商建議 {formatCurrency(product.suggestedPrice)}</div>
      )}
    </div>
  )
}

// 商品卡片／列表上的收貨成本價；沒設定時提醒上架人員補上
function CostTag({ costPrice }) {
  if (costPrice === null || costPrice === undefined) {
    return <div className="mt-1 text-[10px] font-bold text-brand whitespace-nowrap">未設定成本價</div>
  }
  return <div className="mt-1 text-[10px] font-bold text-muted whitespace-nowrap">成本 {formatCurrency(costPrice)}</div>
}


// 新增／修改商品分成四頁，避免所有欄位擠在同一頁
const PRODUCT_STEPS = ['基本資訊', '商品規格', '價格庫存', '退貨設定']

// ─── 簡化版的新增商品 Modal (存入資料庫) ──────────────────────────────────────────
function ProductModal({ open, onClose, onComplete, editingProduct, categoryOptions = [] }) {
  const { toast } = useToast()
  const emptyForm = {
    name: '', sku: '', vendorSku: '', minOrderQuantity: '1', category: '', adCategory: 'other', isReturnable: true, nonReturnableReason: '', price: '', discountedPrice: '',
    costPrice: '', stock: '', imageUrl: '', thumbnail: '📦',
    imageUrls: [], quantityPrices: [], hasOptions: false, optionLabel: '', optionLabel2: '', hasSecondLevel: false, hasOptionPrices: false,
    optionValues1: [], optionValues2: [], options: [], hasOptionCosts: false
  }

  const [form, setForm] = useState(emptyForm)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')
  const [step, setStep] = useState(0)
  const [attempted, setAttempted] = useState(false)
  const bodyRef = useRef(null)

  const productNameError = validateProductNameForEcpay(form.name)
  const set = k => e => setForm(f => ({ ...f, [k]: e.target.value }))

  // 上傳一張照片，回傳網址（多張照片元件會逐張呼叫）
  const uploadImage = async file => {
    const formData = new FormData();
    formData.append('image', file);
    formData.append('Admin_id', localStorage.getItem('admin_id') || '');
    try {
      const res = await fetch(`${API_BASE_URL}/api/platform/product/upload-image`, {
        method: "POST",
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
        price: editingProduct.price || '',
        discountedPrice: editingProduct.discountedPrice || '',
        costPrice: editingProduct.costPrice ?? '',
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
    setStep(0)
    setAttempted(false)
  }, [editingProduct, open])

  // 換頁時回到最上面
  useEffect(() => {
    bodyRef.current?.scrollTo({ top: 0 })
  }, [step])

  async function finish() {
    try {
      setError('')
      // 按鈕不再因為欄位不完整就變灰（以前按不下去也不知道原因），改成按下去時說明哪裡要修正
      const validationError = validateProductNameForEcpay(form.name)
        || (!form.price ? '請填寫售價' : '')
        || (!form.hasOptions && form.stock === '' ? '請填寫庫存' : '')
        || validateOptions(form)
        || validateQuantityPrices(form)
        || costPriceError
      if (validationError) {
        setAttempted(true)
        // 自動跳到有問題的那一頁
        const badStep = stepErrors.findIndex(Boolean)
        if (badStep >= 0) setStep(badStep)
        setError(validationError); toast.error(validationError); return;
      }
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

  // 收貨成本價必填：沒有成本價的商品賣出後，廠商貨款會卡在「待設定成本價」無法月結
  const costNumber = Number(form.costPrice)
  const costPriceError =
    form.costPrice === '' ? '請填寫收貨成本價'
      : !Number.isFinite(costNumber) || costNumber < 0 ? '收貨成本價必須是 0 以上的數字'
        : ''
  const salePrice = Number(form.discountedPrice || form.price || 0)
  const costAboveSale = !costPriceError && salePrice > 0 && costNumber > salePrice

  // 每一頁各自的錯誤（只用來決定跳到哪頁、在分頁上顯示紅點，檢查規則跟送出時相同）
  const optionsError = validateOptions(form)
  const optionsErrorOnPriceStep = /庫存|售價|價格|成本/.test(optionsError || '')
  const stepErrors = [
    productNameError,
    optionsErrorOnPriceStep ? '' : optionsError,
    (!form.price ? '請填寫售價' : '')
      || (!form.hasOptions && form.stock === '' ? '請填寫庫存' : '')
      || (optionsErrorOnPriceStep ? optionsError : '')
      || validateQuantityPrices(form)
      || costPriceError,
    '',
  ]
  const lastStep = PRODUCT_STEPS.length - 1

  if (!open) return null
  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center p-2 sm:p-4 animate-in fade-in duration-200">
      <div className="absolute inset-0 bg-ink/40 backdrop-blur-sm" onClick={onClose} />
      <div className="relative w-full max-w-3xl bg-white rounded-[1.5rem] sm:rounded-[2rem] shadow-2xl overflow-hidden border border-edge animate-in zoom-in-95 duration-300 flex flex-col h-[95vh] sm:h-[min(92vh,760px)]">

        <div className="px-4 sm:px-8 pt-5 sm:pt-8 pb-4 sm:pb-5 border-b border-edge bg-mist flex justify-between items-start sm:items-center shrink-0">
          <div>
            <h2 className="font-display text-xl sm:text-2xl font-bold text-ink">{editingProduct ? '修改商品資料' : '新增至商品庫'}</h2>
            <p className="text-[11px] sm:text-xs font-bold text-muted mt-1">
              {editingProduct ? '更新商品價格、庫存與基本資訊' : '建立基礎商品資料'}
            </p>
          </div>
          <button onClick={onClose} className="p-2 rounded-full text-muted hover:bg-edge hover:text-ink transition-colors -mr-2 sm:mr-0"><X size={18}/></button>
        </div>

        <div className="flex gap-1 border-b border-edge bg-mist px-2 sm:px-8 shrink-0">
          {PRODUCT_STEPS.map((label, i) => {
            const active = step === i
            const hasError = attempted && stepErrors[i]
            return (
              <button
                key={label}
                type="button"
                onClick={() => setStep(i)}
                className={`relative flex flex-1 flex-col sm:flex-row items-center justify-center gap-1 sm:gap-2 border-b-[3px] px-1 py-2.5 sm:py-3.5 text-[11px] sm:text-sm font-bold whitespace-nowrap transition-colors ${
                  active ? 'border-brand text-brand' : 'border-transparent text-muted hover:text-ink'
                }`}
              >
                <span className={`flex h-5 w-5 sm:h-6 sm:w-6 items-center justify-center rounded-full text-[10px] sm:text-xs font-black ${
                  active ? 'bg-brand text-white' : i < step ? 'bg-brand-soft text-brand' : 'bg-edge text-muted'
                }`}>
                  {i < step && !hasError ? <Check size={12} strokeWidth={3} /> : i + 1}
                </span>
                {label}
                {hasError && <span className="absolute right-1 top-1.5 sm:static h-1.5 w-1.5 rounded-full bg-red-600" />}
              </button>
            )
          })}
        </div>

        <div ref={bodyRef} className="px-4 sm:px-8 py-5 sm:py-6 overflow-y-auto flex-1 space-y-6">
          {step === 0 && (
          <FormSection title="基本資訊" description="商品照片、名稱與分類，會顯示在商城與 KOC 申請頁。">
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
          )}

          {step === 1 && (
          <FormSection title="商品規格" description="先選這個商品是單一規格，還是有顏色、尺寸等多種選項（最多兩層）。">
            <ProductSpecField form={form} setForm={setForm} />
          </FormSection>
          )}

          {step === 2 && (
          <FormSection
            title="價格與庫存"
            description={form.hasOptions ? '預設所有選項同價；庫存在下表各選項分別填寫。' : '填寫售價與庫存。'}
          >
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
              <Input
                label={form.hasOptions && form.hasOptionPrices ? '商品價格 *（選項沒填售價時使用）' : '商品價格 *'}
                type="number"
                value={form.price}
                onChange={set('price')}
              />
              <Input label="折扣價格（選填）" type="number" value={form.discountedPrice} onChange={set('discountedPrice')} />
              <QuantityPricesField form={form} setForm={setForm} />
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
              <div className="sm:col-span-2">
                <Input
                  label={form.hasOptions && form.hasOptionCosts ? '收貨成本價 *（選項沒填成本價時使用）' : '收貨成本價 *'}
                  type="number"
                  min="0"
                  value={form.costPrice}
                  onChange={set('costPrice')}
                  placeholder="跟廠商談好的單件成本價"
                />
                <p className={`mt-1.5 text-[10px] sm:text-[11px] font-bold ${costAboveSale ? 'text-red-600' : 'text-muted'}`}>
                  {costAboveSale
                    ? '成本價高於售價，平台每賣出一件都會虧損，請再確認一次'
                    : '每月撥給廠商的貨款 = 賣出件數 × 成本價；廠商看得到但不能修改'}
                </p>
              </div>
            </div>

            {form.hasOptions && (
              <div className="space-y-3">
                <OptionPriceToggles form={form} setForm={setForm} showCost />
                <OptionPriceStockTable form={form} setForm={setForm} showCost />
              </div>
            )}
          </FormSection>
          )}

          {step === 3 && (
          <FormSection title="七天鑑賞期退貨" description="依消保法規定，不可退貨須為法定例外情況之一。">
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
          )}
        </div>

        {/* 錯誤訊息放在按鈕正上方：以前放在表單最底下，表單長的時候看不到，按了像沒反應 */}
        {error && (
          <p className="px-4 sm:px-8 py-2.5 border-t border-red-100 bg-red-50 text-sm font-bold text-red-600 shrink-0">{error}</p>
        )}
        <div className="px-4 sm:px-8 py-3.5 sm:py-5 border-t border-edge flex items-center justify-between gap-3 bg-mist shrink-0">
          {step === 0 ? (
            <Button variant="ghost" onClick={onClose}>取消</Button>
          ) : (
            <Button variant="ghost" onClick={() => setStep(step - 1)} className="gap-1"><ChevronLeft size={16} />上一步</Button>
          )}
          <div className="flex items-center gap-2 sm:gap-3">
            <span className="hidden sm:inline text-xs font-bold text-muted">{step + 1} / {PRODUCT_STEPS.length}</span>
            {editingProduct && step < lastStep && (
              <Button variant="outline" onClick={finish} disabled={saving}>
                {saving ? '儲存中...' : '儲存修改'}
              </Button>
            )}
            {step < lastStep ? (
              <Button variant="brand" onClick={() => setStep(step + 1)} className="gap-1 px-5">下一步<ChevronRight size={16} /></Button>
            ) : (
              <Button variant="brand" onClick={finish} disabled={saving} className="px-5">
                {saving ? '儲存中...' : editingProduct ? '儲存修改' : '新增商品'}
              </Button>
            )}
          </div>
        </div>
      </div>
    </div>
  )
}

// ─── Main ─────────────────────────────────────────────────────────────────────
export default function AdminProducts() {
  const { toast } = useToast()
  const confirm = useConfirm()
  const [searchParams, setSearchParams] = useSearchParams()
  const adminId = localStorage.getItem('admin_id')

  const [vendors, setVendors] = useState([])
  const [vendorsLoading, setVendorsLoading] = useState(true)
  const [vendorId, setVendorId] = useState(searchParams.get('vendor_id') || '')

  const [prods, setProds] = useState([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [editingProduct, setEditingProduct] = useState(null)
  // 上架工作台的連結會帶 ?filter=pending，直接打開待定價分頁
  const [filter, setFilter]     = useState(searchParams.get('filter') || 'all')
  const [search, setSearch]     = useState('')
  const [view, setView]         = useState('grid')
  const [modalOpen, setModalOpen] = useState(false)
  const [pricingProduct, setPricingProduct] = useState(null)
  // 所有廠商的待定價商品數（{ vendor_id: { name, count } }），讓上架人員不用一家一家點開找
  const [pendingByVendor, setPendingByVendor] = useState({})
  const [categoryOptions, setCategoryOptions] = useState([])

  async function loadPendingByVendor() {
    try {
      const response = await getCatalogDashboard()
      const grouped = {}
      for (const row of response.data.pending_price || []) {
        const entry = grouped[row.vendor_id] || { name: row.vendor_name || row.vendor_id, count: 0 }
        entry.count += 1
        grouped[row.vendor_id] = entry
      }
      setPendingByVendor(grouped)
    } catch (err) {
      // 只是提示用，載入失敗不影響商品列表
      console.error('待定價商品載入失敗', err)
    }
  }

  useEffect(() => {
    loadPendingByVendor()
  }, [])

  useEffect(() => {
    async function loadVendors() {
      try {
        setVendorsLoading(true)
        const response = await getAdminVendorList()
        const approved = (response.data.vendors || []).filter(v => v.Status === 'approved')
        setVendors(approved)
        setVendorId(current => {
          if (current) return current
          return approved.length > 0 ? String(approved[0].Vendor_id) : ''
        })
      } catch (err) {
        console.error('廠商清單載入失敗', err)
      } finally {
        setVendorsLoading(false)
      }
    }
    loadVendors()
  }, [])

  const handleVendorChange = (value) => {
    setVendorId(value)
    setSearchParams(value ? { vendor_id: value } : {})
  }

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

  // silent：背景同步用（廠商自己新增、修改的商品會自動出現），不顯示載入中與錯誤
  const vendorIdRef = useRef(vendorId)
  vendorIdRef.current = vendorId

  async function loadProducts({ silent = false } = {}) {
    if (!vendorId) {
      setProds([])
      setLoading(false)
      return
    }
    const requestedVendorId = vendorId
    try {
      if (!silent) {
        setLoading(true)
        setError('')
      }
      const response = await getAdminProductList(adminId, requestedVendorId, undefined, true)
      // 抓回來時已經切到別的廠商，就丟掉這次結果
      if (vendorIdRef.current !== requestedVendorId) return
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

  usePolling(() => { loadProducts({ silent: true }); loadPendingByVendor() }, CATALOG_SYNC_INTERVAL_MS, Boolean(vendorId))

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
      const response = await deleteAdminProduct({ Admin_id: adminId, vendor_id: vendorId, product_id: product.id })
      if (response.data?.success === false) throw new Error(response.data.err || '刪除商品失敗')
      setProds(previous => previous.filter(item => item.id !== product.id))
      toast.success('商品已刪除')
    } catch (err) {
      setError(getErrorMessage(err, '刪除商品失敗'))
    }
  }

  const handleSave = async form => {
    if (!vendorId) throw new Error('請先選擇要管理的廠商')
    const payload = {
      Admin_id: adminId, vendor_id: vendorId, product_name: form.name.trim(),
      price: Number(form.price), discounted_price: form.discountedPrice === '' ? null : Number(form.discountedPrice),
      stock: form.hasOptions ? optionsStockTotal(form.options) : Number(form.stock),
      category: form.category || '', ad_category: form.adCategory || 'other',
      is_returnable: form.isReturnable, non_returnable_reason: form.isReturnable ? null : (form.nonReturnableReason || null),
      status: editingProduct?.apiStatus || 'active',
      vendor_sku: form.vendorSku.trim(),
      min_order_quantity: Number(form.minOrderQuantity) || 1,
      cost_price: form.costPrice,
      ...imagesOptionsPayload(form, { includeCost: true }),
    }
    if (editingProduct) {
      await updateAdminProduct({ ...payload, product_id: editingProduct.id })
    } else {
      await createAdminProduct(payload)
    }
    // 重新讀一次商品列表，拿到後端算好的庫存加總與選項編號
    const response = await getAdminProductList(adminId, vendorId, undefined, true)
    setProds(response.data.products.map(mapProductFromApi))
  }

  const handleToggleStatus = async product => {
    if (!vendorId) { setError('請先選擇要管理的廠商'); return }
    const nextStatus = product.apiStatus === 'active' ? 'inactive' : 'active'
    try {
      setError('')
      const res = await updateAdminProduct({
        Admin_id: adminId, vendor_id: vendorId, product_id: product.id, product_name: product.name,
        price: product.price, discounted_price: product.discountedPrice, stock: product.stock,
        category: product.category === '未分類' ? '' : product.category, ad_category: product.adCategory || 'other',
        image_url: product.imageUrl || '', status: nextStatus
      })
      setProds(previous => previous.map(item => item.id === product.id ? {
        ...item, apiStatus: nextStatus,
        status: nextStatus !== 'active' ? 'delisted' : item.stock === 0 ? 'empty' : item.isPromoting ? 'active' : 'idle'
      } : item))

      // 商品下架/上架會連動用這個商品推廣的 KOC 任務，告訴管理員連動了幾筆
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

  return (
    <div className="space-y-6 sm:space-y-8 animate-in fade-in duration-300 p-4 sm:p-0">

      {/* 頂部標題與廠商選擇器 */}
      <div className="flex flex-col md:flex-row md:items-end md:justify-between gap-4">
        <div>
          <p className="font-mono text-brand font-medium text-[10px] md:text-xs tracking-[0.25em] mb-2 md:mb-2.5 uppercase">PRODUCTS</p>
          <h1 className="text-2xl md:text-[28px] font-display font-bold text-ink">商品庫管理</h1>
          <p className="text-muted mt-1.5 md:mt-2 text-xs md:text-sm font-medium">選擇廠商後，檢視與管理該廠商的商品庫。</p>
        </div>
        <VendorPicker vendors={vendors} loading={vendorsLoading} value={vendorId} onChange={handleVendorChange} />
      </div>

      {Object.keys(pendingByVendor).length > 0 && (
        <div className="rounded-2xl border border-brand/30 bg-brand-soft/40 px-4 py-3 text-xs font-bold text-ink">
          <span className="mr-2">待定價商品：</span>
          {Object.entries(pendingByVendor).map(([id, entry]) => (
            <button
              key={id}
              type="button"
              onClick={() => { handleVendorChange(id); setFilter('pending') }}
              className={cn(
                'mr-2 mt-1 inline-flex items-center gap-1 rounded-full border px-3 py-1 transition-colors',
                id === vendorId ? 'border-brand bg-brand text-white' : 'border-edge bg-white text-ink hover:border-brand'
              )}
            >
              {entry.name}<span className={id === vendorId ? 'text-white' : 'text-brand'}>{entry.count}</span>
            </button>
          ))}
        </div>
      )}

      {error && (
        <div className="rounded-xl border border-red-200 bg-red-50 p-4 text-sm font-bold text-red-700">
          {String(error)}
        </div>
      )}

      {!vendorId && !vendorsLoading && (
        <div className="py-20 text-center text-sm font-bold text-muted">請先在上方選擇要管理的廠商</div>
      )}

      {vendorId && loading && (
        <div className="py-20 text-center text-sm font-bold text-muted">商品資料載入中...</div>
      )}

      {vendorId && !loading && (
        <>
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
          {[['all','全部商品'],['pending',`待定價${prods.some(p => p.isPendingPrice) ? ` ${prods.filter(p => p.isPendingPrice).length}` : ''}`],['active','推廣中'],['idle','庫存中'],['empty','已售完']].map(([v,l]) => (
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
              <Card key={p.id} hoverable className="min-w-0 p-5 sm:p-6 flex flex-col gap-4 group relative overflow-hidden">
                {/* 待定價的商品「定價」按鈕一直顯示，其他按鈕滑過才出現 */}
                <div className={cn('absolute top-3 right-3 sm:top-4 sm:right-4 flex gap-1.5 sm:gap-2 transition-opacity z-10', p.isPendingPrice ? 'opacity-100' : 'opacity-100 sm:opacity-0 sm:group-hover:opacity-100')}>
                  {p.isPendingPrice ? (
                    <button
                      onClick={() => setPricingProduct(p)}
                      className="px-2.5 sm:px-3 py-1.5 sm:py-2 bg-brand rounded-full shadow-sm text-[11px] sm:text-xs font-bold text-white hover:bg-brand-dark"
                    >
                      定價
                    </button>
                  ) : (
                    <>
                      <button
                        onClick={() => setPricingProduct(p)}
                        className="px-2.5 sm:px-3 py-1.5 sm:py-2 bg-white/95 rounded-full shadow-sm border border-edge text-[11px] sm:text-xs font-bold text-muted hover:text-brand"
                      >
                        改價
                      </button>
                      {!p.isBundle && (
                        <button
                          onClick={() => handleToggleStatus(p)}
                          disabled={p.stock === 0}
                          className="px-2.5 sm:px-3 py-1.5 sm:py-2 bg-white/95 rounded-full shadow-sm border border-edge text-[11px] sm:text-xs font-bold text-muted hover:text-brand disabled:opacity-40 disabled:cursor-not-allowed"
                        >
                          {p.apiStatus === 'active' ? '下架' : '上架'}
                        </button>
                      )}
                    </>
                  )}
                  {!p.isBundle && (
                    <>
                      <button onClick={() => handleOpenEdit(p)} className="p-1.5 sm:p-2 bg-white/95 rounded-full shadow-sm border border-edge text-muted hover:text-brand"><Edit3 size={14} /></button>
                      <button onClick={e => { e.preventDefault(); e.stopPropagation(); handleDelete(p); }} className="p-1.5 sm:p-2 bg-white/95 rounded-full shadow-sm border border-edge text-muted hover:text-[#D93025]"><Trash2 size={14} /></button>
                    </>
                  )}
                </div>

                <div className={cn('flex items-start gap-3 sm:gap-4 mt-8', !p.isPendingPrice && 'sm:mt-0')}>
                  <Thumb emoji={p.thumbnail}/>
                  <div className="flex-1 min-w-0 pt-1">
                    <div className="text-sm font-bold text-ink line-clamp-2 leading-snug mb-1 [overflow-wrap:anywhere]" title={p.name}>{p.isBundle && <span className="mr-1 rounded bg-cream px-1.5 py-0.5 text-[10px] text-muted">組合</span>}{p.name}</div>
                    <div className="text-[10px] text-muted font-mono tracking-wider truncate" title={`${p.sku || '無 SKU'}${p.vendorSku ? `・料號 ${p.vendorSku}` : ''}`}>{p.sku || '無 SKU'}{p.vendorSku ? `・料號 ${p.vendorSku}` : ''}</div>
                  </div>
                </div>

                <div className="flex items-end justify-between gap-3 mt-2">
                  <div className="min-w-0">
                    <PriceDisplay product={p} />
                    <CostTag costPrice={p.costPrice} />
                    <div className="text-[11px] font-bold text-muted mt-0.5 truncate">{displayCategory(p.category)}</div>
                  </div>
                  <div className="shrink-0"><ProductBadge status={p.status}/></div>
                </div>

                <div className="mt-auto pt-2">
                  <div className="flex justify-between text-[10px] sm:text-[11px] font-bold text-muted mb-2">
                    <span>剩餘庫存 {p.stock}</span><span className="text-brand text-right">歷史售出 {p.sold}</span>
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
                  {['商品資訊','類別','售價','剩餘庫存','歷史售出','目前狀態','操作'].map(h => (
                    <th key={h} className="p-4 sm:p-5 text-xs font-bold text-muted tracking-widest whitespace-nowrap">{h}</th>
                  ))}
                </tr>
              </thead>
              <tbody className="divide-y divide-edge">
                {filtered.length > 0 ? filtered.map(p => (
                  <tr key={p.id} className="hover:bg-mist transition-colors group">
                    <td className="p-4 sm:p-5">
                      <div className="flex items-center gap-3 sm:gap-4"><Thumb emoji={p.thumbnail} size="sm"/>
                        <div className="min-w-0 max-w-[200px]"><div className="text-sm font-bold text-ink mb-1 truncate" title={p.name}>{p.isBundle && <span className="mr-1 rounded bg-cream px-1.5 py-0.5 text-[10px] text-muted">組合</span>}{p.name}</div><div className="text-[10px] font-bold text-muted font-mono tracking-wider">{p.sku}{p.vendorSku ? `・料號 ${p.vendorSku}` : ''}</div></div>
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
                      <div className={cn('flex gap-2 transition-opacity', p.isPendingPrice ? 'opacity-100' : 'opacity-100 sm:opacity-0 sm:group-hover:opacity-100')}>
                        {!p.isBundle && (
                          <>
                            <button onClick={() => handleOpenEdit(p)} className="p-2 rounded-full bg-white border border-edge text-muted hover:text-brand hover:border-brand hover:bg-[#FFF0F0] transition-colors shadow-sm"><Edit3 size={14}/></button>
                            <button onClick={e => { e.preventDefault(); e.stopPropagation(); handleDelete(p); }} className="p-2 rounded-full bg-white border border-edge text-muted hover:text-[#D93025] hover:border-[#D93025] hover:bg-[#FFF0F0] transition-colors shadow-sm"><Trash2 size={14} /></button>
                          </>
                        )}
                        {p.isPendingPrice ? (
                          <button onClick={() => setPricingProduct(p)} className="px-3 py-2 rounded-full bg-brand text-xs font-bold text-white hover:bg-brand-dark whitespace-nowrap">定價</button>
                        ) : (
                          <>
                            <button onClick={() => setPricingProduct(p)} className="px-3 py-2 rounded-full bg-white border border-edge text-xs font-bold text-muted hover:text-brand whitespace-nowrap">改價</button>
                            {!p.isBundle && (
                              <button onClick={() => handleToggleStatus(p)} disabled={p.stock === 0} className="px-3 py-2 rounded-full bg-white border border-edge text-xs font-bold text-muted hover:text-brand disabled:opacity-40 whitespace-nowrap">
                                {p.apiStatus === 'active' ? '下架' : '上架'}
                              </button>
                            )}
                          </>
                        )}
                      </div>
                    </td>
                  </tr>
                )) : <tr><td colSpan={7} className="py-20 text-center text-sm font-bold text-muted">商品庫中沒有資料</td></tr>}
              </tbody>
            </table>
          </div>
        </div>
      )}
        </>
      )}

      <ProductPriceModal
        product={pricingProduct}
        adminId={adminId}
        onClose={() => setPricingProduct(null)}
        onDone={() => { setPricingProduct(null); loadProducts({ silent: true }); loadPendingByVendor() }}
      />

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
