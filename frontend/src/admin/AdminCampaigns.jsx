import { API_BASE_URL } from '../config';
import React, { useState, useEffect, useRef } from 'react'
import { useSearchParams } from 'react-router-dom'
import { Plus, Calendar, Check, ChevronRight, ChevronLeft, Upload, Package, X, Clock, Save, Trash2, Loader2, Timer, Edit3, Lock, LayoutGrid, List, AlertCircle, ChevronDown, UserCheck, Search, EyeOff, Eye } from 'lucide-react'
import { formatCurrency, cn } from '../vendor/lib/utils'
import {
  getAdminVendorList,
  getAdminProductList, getAdminBundleList, createAdminBundle,
  getAdminCampaignList, getAdminPendingDiscountCampaigns, getCampaignEndRequests, reviewCampaignEndRequest, getProductDiscountSuggestion, createAdminCampaign, updateAdminCampaign, deleteAdminCampaign,
  delistAdminCampaign, relistAdminCampaign,
} from '../api/platform'
import { useToast } from '../vendor/components/ui/Toast'
import CommissionChoiceField from '../CommissionChoiceField'
import {
  COMMISSION_SETTING_CUSTOM,
  COMMISSION_SETTING_PLATFORM,
  commissionChoiceFromApi,
  commissionChoicePayload,
  customCommissionRateError,
} from '../commissionChoice'
import { useConfirm } from '../vendor/components/ui/ConfirmDialog'
import { formatApiError, getErrorMessage } from '../errorMessage';
import usePolling, { CATALOG_SYNC_INTERVAL_MS } from '../usePolling'
import VendorPicker from './VendorPicker'
import DescriptionFilesEditor from '../DescriptionFilesEditor'


// 取得今天的日期字串 (YYYY-MM-DD)，用於防呆與排程判斷
const getTodayString = () => new Date().toISOString().slice(0,10)

const isValidUuid = value => {
  return /^[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i.test(
    String(value || '')
  )
}

function Card({ children, className = "", hoverable, onClick }) {
  return <div onClick={onClick} className={cn(`bg-white rounded-[1.5rem] border border-edge shadow-sm ${hoverable ? 'hover:border-gold hover:shadow-[0_8px_28px_rgba(26,26,24,0.06)] transition-all cursor-pointer' : ''}`, className)}>{children}</div>
}

// 任務卡上的審核方式標籤（上架時設定：廠商審核／交給平台自動通過）
function ReviewModeTag({ mode }) {
  const isPlatform = mode === 'platform'
  return (
    <span className={cn(
      'inline-flex items-center gap-1 px-2 py-0.5 rounded-md text-[10px] sm:text-[11px] font-bold whitespace-nowrap',
      isPlatform ? 'bg-brand-soft text-brand' : 'bg-cream text-ink'
    )}>
      <UserCheck size={11} className="shrink-0" />
      {isPlatform ? '平台自動加入' : '廠商確認'}
    </span>
  )
}

function Badge({ status }) {
  const cfg = {
    active: { label: '招募中', cls: 'bg-brand-soft text-brand', dot: 'bg-brand' },
    scheduled: { label: '排程中', cls: 'bg-mist border border-edge text-ink', dot: 'bg-gold' },
    promo:  { label: '推廣中', cls: 'bg-cream text-ink', dot: 'bg-brand' },
    closed: { label: '已結案 (已失效)', cls: 'bg-white border border-edge text-muted', dot: 'bg-edge' },
    delisted: { label: '已下架', cls: 'bg-[#FFF0F0] border border-[#FFD7D2] text-[#D93025]', dot: 'bg-[#D93025]' },
    draft:  { label: '草稿', cls: 'bg-white border border-edge text-muted', dot: 'bg-muted' },
    pending_discount: { label: '待平台設定折扣', cls: 'bg-mist border border-edge text-ink', dot: 'bg-gold' },
  }[status] || { label: status, cls: 'bg-mist text-muted', dot: 'bg-muted/50' }
  
  return (
    <span className={cn('inline-flex items-center gap-1.5 px-3 py-1 rounded-full text-[11px] font-bold tracking-wider whitespace-nowrap', cfg.cls)}>
      <span className={cn('w-1.5 h-1.5 rounded-full shrink-0', cfg.dot)} />{cfg.label}
    </span>
  )
}

function Button({ variant = 'default', className, disabled, children, ...props }) {
  const variants = {
    brand: 'bg-brand text-white hover:bg-brand-dark shadow-sm',
    outline: 'border border-edge bg-white text-ink hover:bg-mist',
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
      <input className="w-full bg-mist border border-edge rounded-xl px-4 py-3 text-sm text-ink outline-none focus:border-brand focus:ring-4 focus:ring-brand/10 transition-all placeholder:text-muted/50 disabled:opacity-60 disabled:cursor-not-allowed" {...props} />
    </div>
  )
}

function Thumb({ emoji, size = 'md' }) {
  const sizeMap = {
    sm: { box: 'w-11 h-11 rounded-lg', text: 'text-xl' },
    md: { box: 'w-14 h-14 rounded-xl', text: 'text-3xl' },
    lg: { box: 'w-20 h-20 rounded-2xl', text: 'text-4xl' },
  }
  const { box, text } = sizeMap[size] || sizeMap.md

  const isImageUrl =
    typeof emoji === 'string' && /^https?:\/\//.test(emoji)

  return (
    <div className={cn('bg-cream border border-edge flex items-center justify-center shrink-0 overflow-hidden', box)}>
      {isImageUrl ? (
        <img
          src={emoji}
          alt=""
          className="w-full h-full object-cover"
          onError={(e) => {
            e.currentTarget.style.display = 'none'
          }}
        />
      ) : (
        <span className={text}>{emoji}</span>
      )}
    </div>
  )
}

function Modal({ open, onClose, title, children, maxWidth = 'max-w-lg', fixedHeight = false }) {
  if (!open) return null
  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center p-2 sm:p-4 animate-in fade-in duration-200">
      <div className="absolute inset-0 bg-ink/60 backdrop-blur-sm" onClick={onClose} />
      <div className={cn("relative w-full bg-white rounded-[1.5rem] sm:rounded-[2rem] shadow-2xl overflow-hidden border border-edge animate-in zoom-in-95 duration-300 flex flex-col", fixedHeight ? "h-[95vh] sm:h-[min(90vh,780px)]" : "max-h-[95vh] sm:max-h-[90vh]", maxWidth)}>
        {title && (
          <div className="px-4 sm:px-8 pt-5 sm:pt-8 pb-4 sm:pb-5 border-b border-edge bg-mist flex justify-between items-center shrink-0">
            <h2 className="font-display text-lg sm:text-2xl font-bold text-ink">{title}</h2>
            <button onClick={onClose} className="p-2 rounded-full text-muted hover:bg-edge hover:text-ink transition-colors"><X size={18}/></button>
          </div>
        )}
        {children}
      </div>
    </div>
  )
}

const STEPS = ['任務與時程', '推廣商品', '推廣文案', '分潤與折扣', '確認發佈']

const REVIEW_MODE_OPTIONS = [
  { value: 'vendor', label: '廠商確認', hint: '廠商在「申請確認」自己確認合作或婉拒 KOC 的接案申請' },
  { value: 'platform', label: '交給平台（自動通過）', hint: 'KOC 申請後直接通過，廠商只能查看、不能拒絕' },
]

// ─── 發佈任務精靈 ────────────────────────────────────────────────────────
// 組合內容的一列：商品 + 數量
const newBundleRow = () => ({
  key: `${Date.now()}-${Math.random()}`,
  productId: '',
  quantity: '1'
})

// ── KOC 分潤：建立活動時選「照平台預設」（累進制）或「自行設定」固定 % ──
// 平台預設規則：後端沒回傳時用的預設顯示；實際以後端 platform_commission 為準
const DEFAULT_PLATFORM_COMMISSION = {
  mode: 'progressive',
  label: '累進制 3%–7%',
  base_rate: '3',
  tiers: [
    { name: '第 1 層', min_quantity: 1, max_quantity: 10, rate: '3' },
    { name: '第 2 層', min_quantity: 11, max_quantity: 50, rate: '5' },
    { name: '第 3 層', min_quantity: 51, max_quantity: null, rate: '7' },
  ],
}

function CampaignWizard({ open, onClose, onComplete, initialData, existingProducts, existingBundles = [], onBundleCreated, platformCommission = DEFAULT_PLATFORM_COMMISSION, vendorId }) {
  const { toast } = useToast()
  const [step, setStep] = useState(0)
  const [prodMode, setProdMode] = useState('existing')
  const [isSaving, setIsSaving] = useState(false)
  
  // 加入 startDate，作為排程發佈日期
  const defaultForm = {
    id: '',
    name: '',
    description: '',
    promoCopy: '',
    promoCopyFromDescription: false,
    promoCopyFiles: [],

    startDate: getTodayString(),
    recruitEndDate: '',
    recruitLimit: '',
    promoDays: '7',
    // KOC 接案申請由誰審核：先私下跟廠商確認，vendor 廠商自己審、platform 交給平台（申請後自動通過）
    reviewMode: 'vendor',

    prodId: '',
    prodName: '',
    prodDescription: '',
    prodDescriptionFiles: [],
    prodPrice: '',
    prodDiscountedPrice: '',
    prodCostPrice: '',
    prodStock: '',
    prodCategory: '',
    prodImageUrl: '',
    thumbnail: '📦',

    discountType: 'percentage',
    discountValue: '',
    kocCommissionRate: '',
    // 既有活動的分潤設定（後端的 commission）；新活動是 null
    commission: null,
    // 分潤選擇：platform 照平台預設／custom 自行設定（customCommissionRate 是 %）
    commissionSetting: COMMISSION_SETTING_PLATFORM,
    customCommissionRate: '',
    commissionSettingLocked: false,

    status: 'draft',
    couponUsed: false,
    kocCount: 0,
    orders: 0,
    gmv: 0
  }
  const [form, setForm] = useState(defaultForm)
  // 「組合商品」分頁直接在這裡搭配新組合（不另外開管理頁）
  const [bundleRows, setBundleRows] = useState([newBundleRow(), newBundleRow()])
  const [uploading, setUploading] = useState(false)
  const fileInputRef = useRef(null)
  const copyFileInputRef = useRef(null)

  // 推廣文案：從 .txt 匯入（直接讀檔內容填進文字框，不經過後端）
  const handleImportCopy = event => {
    const file = event.target.files?.[0]
    event.target.value = ''
    if (!file) return

    if (file.size > 100 * 1024) {
      toast.error('檔案太大，請上傳 100KB 以內的純文字檔')
      return
    }

    const reader = new FileReader()
    reader.onload = () => {
      const text = String(reader.result || '').replace(/\r\n/g, '\n').slice(0, 5000)
      setForm(previous => ({ ...previous, promoCopy: text }))
      toast.success('已匯入推廣文案')
    }
    reader.onerror = () => toast.error('檔案讀取失敗')
    reader.readAsText(file, 'utf-8')
  }
  const [categoryOptions, setCategoryOptions] = useState([])

  useEffect(() => {
    async function loadCategories() {
      try {
        const res = await fetch(`${API_BASE_URL}/api/consumer/product/categories`)
        const data = await res.json()
        if (Array.isArray(data)) {
          setCategoryOptions(data)
        }
      } catch (err) {
        console.error('商品分類載入失敗', err)
      }
    }
    loadCategories()
  }, [])

  const handleImageUpload = async (e) => {
    const file = e.target.files[0]
    if (!file) return

    setUploading(true)
    const formData = new FormData()
    formData.append('image', file)
    formData.append('Admin_id', localStorage.getItem('admin_id') || '')

    try {
      const res = await fetch(`${API_BASE_URL}/api/platform/product/upload-image`, {
        method: "POST",
        body: formData,
      })
      const data = await res.json()
      if (data.success) {
        setForm(prev => ({ ...prev, prodImageUrl: data.image_url, thumbnail: data.image_url }))
      } else {
        toast.error(formatApiError(data.err) || "上傳失敗")
      }
    } catch (err) {
      toast.error("上傳失敗，請確認後端是否正常運作")
    } finally {
      setUploading(false)
    }
  }

  useEffect(() => {
    if (open) {
      if (initialData) {
        setForm(initialData)
        setProdMode(
          initialData.isBundle
            ? 'bundle'
            : initialData.prodId ? 'existing' : (initialData.prodName ? 'new' : 'existing')
        )
      } else {
        setForm(defaultForm)
        setProdMode('existing')
      }
      setBundleRows([newBundleRow(), newBundleRow()])
      setStep(0)
    }
  }, [open, initialData])

  const set = k => e => setForm(f => ({ ...f, [k]: e.target.value }))

  const locked = Boolean(form.couponUsed)

  const isEditingPublished =
    Boolean(initialData) && initialData.status !== 'draft'

  const listPrice = Number(form.prodPrice) || 0

  const channelDiscountedPrice =
    form.prodDiscountedPrice !== '' &&
    form.prodDiscountedPrice !== null &&
    Number(form.prodDiscountedPrice) < listPrice
      ? Number(form.prodDiscountedPrice)
      : null

  // 活動折扣是疊加在「目前實際售價」上——如果商品已經有通路優惠價，
  // 就以優惠價為基準去算折扣後金額，而不是用原價。
  const originalPrice = channelDiscountedPrice ?? listPrice
  const discountValue = Number(form.discountValue) || 0
  // KOC 分潤：自行設定就用填的比例；照平台預設時，既有活動顯示它建立時存的級距，新活動顯示目前的平台級距
  const customCommissionRange = {
    min: Number(platformCommission?.custom_min_rate ?? 1),
    max: Number(platformCommission?.custom_max_rate ?? 50),
  }
  const commissionChoiceError = customCommissionRateError(
    form.commissionSetting, form.customCommissionRate, customCommissionRange
  )
  const shownCommission =
    form.commissionSetting === COMMISSION_SETTING_CUSTOM
      ? {
          mode: 'fixed',
          label: `固定 ${form.customCommissionRate || 0}%`,
          tiers: [{ name: '固定分潤', min_quantity: 1, max_quantity: null, rate: String(form.customCommissionRate || 0) }],
        }
      : (form.commission && form.commission.setting !== COMMISSION_SETTING_CUSTOM ? form.commission : platformCommission)
  const commissionRates = (shownCommission.tiers || []).map(tier => Number(tier.rate) || 0)
  const commissionRate = commissionRates[0] || 0
  const maxCommissionRate = commissionRates[commissionRates.length - 1] || 0

  const estimatedPrice =
    form.discountType === 'percentage'
      ? originalPrice * (1 - discountValue / 100)
      : originalPrice - discountValue

  const safeEstimatedPrice = Math.max(estimatedPrice, 0)

  const estimatedCommission =
    safeEstimatedPrice * (commissionRate / 100)
  const maxEstimatedCommission =
    safeEstimatedPrice * (maxCommissionRate / 100)

  // ── 同一商品同一時間只能綁一個活動 ──
  // 編輯中的活動本身不算佔用；日期都是 YYYY-MM-DD 字串，可以直接用字串比大小。
  const getOtherBoundCampaigns = product =>
    (product?.bound_campaigns || []).filter(
      bound => bound.campaign_id !== form.id
    )

  const isPeriodOverlapping = bound =>
    Boolean(form.startDate) &&
    Boolean(form.recruitEndDate) &&
    bound.start_date <= form.recruitEndDate &&
    form.startDate <= bound.occupied_until

  // 「選擇庫存商品」與「選擇組合商品」共用同一套選取 / 衝突檢查邏輯，只是清單不同
  const selectableProducts =
    prodMode === 'bundle' ? existingBundles : existingProducts

  const selectedExistingProduct =
    prodMode !== 'new'
      ? selectableProducts.find(
          product => String(product.product_id) === String(form.prodId)
        )
      : null

  // 選項售價不同時活動折扣只能用百分比（固定金額折完可能讓三入比三個一入還貴）；
  // 已發佈的舊活動維持原本的固定折扣，不自動改掉
  const hasVariedOptionPrices =
    new Set((selectedExistingProduct?.options || []).map(option => option.price)).size > 1

  const keepsPublishedFixedDiscount =
    isEditingPublished &&
    initialData?.status !== 'pending_discount' &&
    initialData?.discountType === 'fixed' &&
    String(initialData?.prodId) === String(form.prodId)

  const fixedDiscountBlocked = hasVariedOptionPrices && !keepsPublishedFixedDiscount

  useEffect(() => {
    if (fixedDiscountBlocked && !locked && form.discountType === 'fixed') {
      setForm(f => ({ ...f, discountType: 'percentage', discountValue: '' }))
    }
  }, [fixedDiscountBlocked, locked, form.discountType])

  // 公式建議的折扣：帶入表單當預設值，平台人員可以改（算法見後端 api/discount_suggestion.py）
  const [discountSuggestion, setDiscountSuggestion] = useState(null)

  useEffect(() => {
    if (!open || !form.prodId) {
      setDiscountSuggestion(null)
      return undefined
    }
    let cancelled = false
    getProductDiscountSuggestion(localStorage.getItem('admin_id'), form.prodId)
      .then(res => { if (!cancelled) setDiscountSuggestion(res.data) })
      .catch(() => { if (!cancelled) setDiscountSuggestion(null) })
    return () => { cancelled = true }
  }, [open, form.prodId])

  const suggestedDiscount = discountSuggestion?.[form.discountType === 'percentage' ? 'percentage' : 'fixed'] ?? null

  useEffect(() => {
    if (locked || !suggestedDiscount) return
    // 只蓋掉還沒填的值，或切換優惠方式前帶入的建議值；人員自己改過的不動
    const otherSuggestion = discountSuggestion?.[form.discountType === 'percentage' ? 'fixed' : 'percentage']
    setForm(f => {
      const untouched = f.discountValue === '' || Number(f.discountValue) === 0
        || Number(f.discountValue) === otherSuggestion
      return untouched ? { ...f, discountValue: String(suggestedDiscount) } : f
    })
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [suggestedDiscount, form.discountType, locked])

  const selectedBoundCampaigns = getOtherBoundCampaigns(selectedExistingProduct)

  const conflictingCampaigns =
    selectedBoundCampaigns.filter(isPeriodOverlapping)

  const hasScheduleConflict = conflictingCampaigns.length > 0

  // ── 組合商品：沒選既有組合 = 在這裡搭配新組合 ──
  const isNewBundle = prodMode === 'bundle' && !form.prodId

  const singleProductById = Object.fromEntries(
    existingProducts.map(product => [String(product.product_id), product])
  )

  const filledBundleRows = bundleRows.filter(row => row.productId)

  const bundleItemsTotal = filledBundleRows.reduce((sum, row) => {
    const product = singleProductById[row.productId]
    return sum + (product ? product.price * (Number(row.quantity) || 0) : 0)
  }, 0)

  const bundleAvailableSets = filledBundleRows.length === 0
    ? 0
    : Math.min(...filledBundleRows.map(row => {
        const product = singleProductById[row.productId]
        const quantity = Number(row.quantity) || 0
        if (!product || quantity <= 0 || product.status !== 'active') return 0
        return Math.floor(product.stock / quantity)
      }))

  // 新建立的商品／組合要一併填收貨成本價（由平台設定；廠商端只能看、不能改）
  const newProductCostError = (() => {
    if (form.prodCostPrice === '') return '請填寫收貨成本價'
    const cost = Number(form.prodCostPrice)
    if (!Number.isFinite(cost) || cost < 0) return '收貨成本價必須是 0 以上的數字'
    return ''
  })()

  // 規則與後端 VendorBundleSaveSerializer 相同
  const bundleError = (() => {
    if (!isNewBundle) return ''
    if (bundleRows.length === 0) return '請至少加入一個商品'
    if (bundleRows.some(row => !row.productId)) return '還有商品欄位沒選'
    if (bundleRows.some(row => !(Number(row.quantity) >= 1))) return '每個商品數量至少 1 個'
    const ids = bundleRows.map(row => row.productId)
    if (new Set(ids).size !== ids.length) return '同一個商品請合併成一列，用數量表示'
    if (bundleRows.length === 1 && Number(bundleRows[0].quantity) < 2) return '組合至少要有兩種商品，或單一商品數量 2 個以上'
    if (!form.prodName.trim()) return '請輸入組合名稱'
    if (!(Number(form.prodPrice) > 0)) return '請輸入組合售價'
    if (newProductCostError) return newProductCostError
    return ''
  })()

  const bundleFallbackImage = filledBundleRows
    .map(row => singleProductById[row.productId]?.image_url)
    .find(Boolean) || ''

  const bundleImageUrl = form.prodImageUrl || bundleFallbackImage

  const updateBundleRow = (key, patch) =>
    setBundleRows(rows => rows.map(row => (row.key === key ? { ...row, ...patch } : row)))

  // 新組合在送出活動前才真正建立；建立後把 id 記回表單，重送時不會重複建立。
  // 組合內容不完整時回傳 null，呼叫端直接中止。
  const ensureBundleProductId = async () => {
    if (!isNewBundle) return form.prodId

    if (bundleError) {
      toast.error(bundleError)
      return null
    }


    const response = await createAdminBundle({
      Admin_id: localStorage.getItem('admin_id'),
      vendor_id: vendorId,
      product_name: form.prodName.trim(),
      price: Number(form.prodPrice),
      cost_price: form.prodCostPrice,
      description: form.prodDescription.trim(),
      category: '',
      // 有另外上傳就用上傳的，沒有就用第一個有圖的組成商品
      image_url: bundleImageUrl,
      items: bundleRows.map(row => ({
        product_id: Number(row.productId),
        quantity: Number(row.quantity)
      }))
    })

    const bundleId = response.data.bundle_id
    setForm(previous => ({ ...previous, prodId: bundleId }))
    onBundleCreated?.()
    return bundleId
  }

  const clearSelectedProduct = () => {
    setForm(previous => ({
      ...previous,
      prodId: '',
      prodName: '',
      prodDescription: '',
      prodDescriptionFiles: [],
      prodPrice: '',
      prodDiscountedPrice: '',
      prodCostPrice: '',
      prodStock: '',
      prodCategory: '',
      prodImageUrl: '',
      thumbnail: '📦'
    }))
  }

  // 進出「組合商品」分頁時清掉已選商品，避免單品 id 被當成組合送出（反之亦然）
  const switchProdMode = mode => {
    if (mode === prodMode) return
    if (mode === 'bundle' || prodMode === 'bundle') {
      clearSelectedProduct()
    }
    setProdMode(mode)
  }

  const handleSelectProduct = event => {
    const selected = selectableProducts.find(
      product =>
        String(product.product_id) === event.target.value
    )

    if (!selected) {
      setForm(previous => ({
        ...previous,
        prodId: '',
        prodName: '',
        prodDescription: '',
        prodDescriptionFiles: [],
        prodPrice: '',
        prodDiscountedPrice: '',
        prodCostPrice: '',
        prodStock: '',
        prodCategory: '',
        prodImageUrl: '',
        thumbnail: '📦'
      }))

      return
    }

    setForm(previous => ({
      ...previous,
      prodId: selected.product_id,
      prodName: selected.product_name,
      prodDescription: selected.description || '',
      prodDescriptionFiles: selected.description_files || [],
      prodPrice: selected.price,
      prodDiscountedPrice:
        selected.discounted_price ?? '',
      prodStock: selected.stock,
      prodCategory: selected.category || '',
      prodImageUrl: selected.image_url || '',
      thumbnail: selected.image_url || '📦'
    }))
  }

  const handleSaveDraft = async () => {
    setIsSaving(true)

    try {
      const productId = await ensureBundleProductId()
      if (productId === null) return
      const payload = buildPayload('draft', productId)

      let response

      if (isValidUuid(form.id)) {
        // 已存在的草稿：更新原本資料
        response = await updateAdminCampaign({
          ...payload,
          campaign_id: form.id
        })
      } else {
        // 第一次儲存：建立新草稿
        response = await createAdminCampaign(payload)
      }

      const savedCampaignId =
        response.data?.campaign_id ||
        response.campaign_id ||
        form.id

      const savedProductId =
        response.data?.product_id ||
        response.product_id ||
        form.prodId

      onComplete({
        ...form,
        id: savedCampaignId,
        prodId: savedProductId,
        isBundle: prodMode === 'bundle',
        status: 'draft',
        kocCount: form.kocCount || 0,
        orders: form.orders || 0,
        gmv: form.gmv || 0
      })

      onClose()
    } catch (error) {
      toast.error(
        getErrorMessage(error, '儲存草稿失敗')
      )
    } finally {
      setIsSaving(false)
    }
  }

  
  const finish = async () => {
    try {
      setIsSaving(true)

      const productId = await ensureBundleProductId()
      if (productId === null) return
      const payload = buildPayload(
        isEditingPublished ? form.status : 'active',
        productId
      )

      let response

      if (isValidUuid(form.id)) {
        response = await updateAdminCampaign({
          ...payload,
          campaign_id: form.id
        })
      } else {
        response = await createAdminCampaign(payload)
      }

      if (response.data?.auto_approved_count > 0) {
        toast.success(`已改為平台自動加入，原本待確認的 ${response.data.auto_approved_count} 筆接案申請已自動通過`)
      }

      onComplete({
        ...form,
        id: response.data.campaign_id,
        prodId:
          response.data.product_id || productId || form.prodId,
        isBundle: prodMode === 'bundle',
        status: response.data.status || (isEditingPublished ? form.status : 'active'),
        kocCount: form.kocCount || 0,
        orders: form.orders || 0,
        gmv: form.gmv || 0
      })

      onClose()
    } catch (error) {
      toast.error(
        getErrorMessage(error, '任務發佈失敗')
      )
    } finally {
      setIsSaving(false)
    }
  }

  

  const buildPayload = (campaignStatus, productId = form.prodId) => {
    const basePayload = {
      Admin_id: localStorage.getItem('admin_id'),
      vendor_id: vendorId,
      name: form.name.trim(),
      description: form.description.trim(),
      promo_copy: form.promoCopy.trim(),
      promo_copy_from_description: Boolean(form.promoCopyFromDescription),
      promo_copy_files: form.promoCopyFiles || [],
      reward_type: 'commission',

      discount_type: form.discountType,
      discount_value: Number(form.discountValue),
      // KOC 分潤選擇；已有 KOC 接案時設定已鎖定，不送，後端會維持原本的設定
      ...commissionChoicePayload(form),

      promo_days: Number(form.promoDays),
      start_date: form.startDate,
      end_date: form.recruitEndDate,
      // 活動不再設定招募人數上限（欄位已從表單拿掉），新活動一律不限制
      recruit_limit: null,
      review_mode: form.reviewMode || 'vendor',
      // 商品簡介附件：新舊商品都帶在最外層，後端寫回活動綁定的商品
      product_description_files: form.prodDescriptionFiles || [],
      status: campaignStatus
    }

    // 組合商品本身也是一筆 Product，綁活動時跟既有商品一樣只送 product_id
    if (prodMode === 'existing' || prodMode === 'bundle') {
      return {
        ...basePayload,
        product_id: Number(productId),
        // 商品簡介寫回該商品（與商城商品頁共用）
        product_description: form.prodDescription.trim()
      }
    }

    return {
      ...basePayload,
      // 一併建立的新商品的收貨成本價（後端只套用在這次新建立的商品）
      cost_price: form.prodCostPrice,
      product: {
        product_name: form.prodName.trim(),
        description: form.prodDescription.trim(),
        price: Number(form.prodPrice),
        discounted_price:
          form.prodDiscountedPrice === ''
            ? null
            : Number(form.prodDiscountedPrice),
        stock: Number(form.prodStock),
        category: form.prodCategory.trim(),
        image_url: form.prodImageUrl.trim()
      }
    }
  }

  if (!open) return null
  return (
    <Modal open={open} onClose={onClose} maxWidth="max-w-xl" fixedHeight>
      <div className="px-4 sm:px-8 pt-6 sm:pt-8 pb-4 sm:pb-5 border-b border-edge bg-mist shrink-0">
        <div className="flex items-center justify-between mb-4 sm:mb-6">
          <h2 className="font-display text-xl sm:text-2xl font-bold text-ink">
            {initialData && initialData.status === 'draft'
              ? '編輯任務草稿'
              : initialData
                ? '編輯任務'
                : '發佈 KOC 專屬任務'}
          </h2>
          <button onClick={onClose} className="p-2 rounded-full text-muted hover:bg-edge hover:text-ink transition-colors"><X size={18}/></button>
        </div>
        <div className="flex items-center gap-1 overflow-x-auto pb-2 scrollbar-hide">
          {STEPS.map((s, i) => (
            <div key={s} className="flex items-center flex-1 last:flex-none min-w-max">
              <div className={cn('w-6 h-6 rounded-full flex items-center justify-center text-[10px] font-bold shrink-0 transition-all',
                i < step ? 'bg-brand text-white' : i === step ? 'bg-brand-dark text-white' : 'bg-edge text-muted')}>
                {i < step ? <Check size={12}/> : i+1}
              </div>
              <span className={cn('text-[11px] font-bold ml-2 tracking-wider whitespace-nowrap', i <= step ? 'text-ink' : 'text-muted')}>{s}</span>
              {i < STEPS.length-1 && <div className={cn('flex-1 w-4 sm:w-auto h-0.5 mx-2 sm:mx-3 rounded-full', i < step ? 'bg-brand' : 'bg-edge')}/>}
            </div>
          ))}
        </div>
      </div>

      <div className="px-4 sm:px-8 py-4 sm:py-6 overflow-y-auto flex-1 space-y-4 sm:space-y-5">
        
        {step === 0 && <>
          <Input label="任務名稱 *" value={form.name} onChange={set('name')} placeholder="例：夏季防曬大作戰" />
          
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
            <Input 
              label="排程發佈日期 *" 
              type="date" 
              value={form.startDate} 
              onChange={set('startDate')} 
              min={getTodayString()}
            />
            <Input 
              label="申請截止日期 *" 
              type="date" 
              value={form.recruitEndDate} 
              onChange={set('recruitEndDate')} 
              min={form.startDate || getTodayString()}
              disabled={!form.startDate}
            />
          </div>

          <div className="flex flex-col gap-1.5 pt-2">
            <label className="text-xs font-bold text-muted uppercase tracking-wider">優惠碼有效天數 (接案截止後) *</label>
            <select 
              value={form.promoDays} 
              onChange={set('promoDays')} 
              className="w-full bg-mist border border-edge rounded-xl px-4 py-3 text-sm text-ink outline-none focus:border-brand focus:ring-4 focus:ring-brand/10 transition-all appearance-none"
            >
              {[1, 2, 3, 4, 5, 6, 7].map(d => (
                <option key={d} value={d}>{d} 天 (到期自動失效)</option>
              ))}
            </select>
            <p className="text-[10px] text-muted mt-0.5 ml-1">接案任務截止後，消費者仍可使用該折扣碼下單的天數</p>
          </div>

          <div className="flex flex-col gap-1.5 pt-2">
            <label className="text-xs font-bold text-muted uppercase tracking-wider">KOC 接案處理方式 *</label>
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
              {REVIEW_MODE_OPTIONS.map(option => (
                <button
                  key={option.value}
                  type="button"
                  onClick={() => setForm(prev => ({ ...prev, reviewMode: option.value }))}
                  className={cn(
                    'text-left rounded-xl border px-4 py-3 transition-all',
                    form.reviewMode === option.value
                      ? 'border-brand bg-brand-soft ring-2 ring-brand/10'
                      : 'border-edge bg-mist hover:border-brand/40'
                  )}
                >
                  <div className={cn('text-sm font-bold', form.reviewMode === option.value ? 'text-brand' : 'text-ink')}>{option.label}</div>
                  <div className="text-[11px] text-muted mt-0.5 leading-relaxed">{option.hint}</div>
                </button>
              ))}
            </div>
            <p className="text-[10px] text-muted mt-0.5 ml-1">請先跟廠商確認要不要自己處理申請；之後改成平台自動加入時，還在等確認的申請會一併自動通過</p>
          </div>
          {selectedBoundCampaigns.length > 0 && (
            <div className={cn(
              'rounded-xl border p-4 text-xs font-bold',
              hasScheduleConflict
                ? 'bg-brand-soft border-brand/30 text-brand'
                : 'bg-mist border-edge text-muted'
            )}>
              <div className="mb-1.5">
                已選商品「{form.prodName}」在以下期間已被其他活動綁定，本活動日期不能與其重疊：
              </div>
              <ul className="space-y-0.5">
                {selectedBoundCampaigns.map(bound => (
                  <li key={bound.campaign_id}>
                    {isPeriodOverlapping(bound) ? '✕' : '✓'}
                    {' '}「{bound.name}」{bound.start_date} ~ {bound.occupied_until}
                  </li>
                ))}
              </ul>
            </div>
          )}
        </>}

        {step === 1 && <>
          {locked && (
            <div className="flex items-start gap-2 bg-mist border border-edge rounded-xl p-4 text-xs font-bold text-muted">
              <Lock size={14} className="shrink-0 mt-0.5" />
              此活動已有優惠碼被使用，綁定商品無法再變更
            </div>
          )}
          <div className="flex flex-col sm:flex-row bg-mist border border-edge rounded-xl p-1 mb-4 gap-1 sm:gap-0">
            <button disabled={locked} onClick={() => switchProdMode('existing')} className={cn("flex-1 py-2 text-xs font-bold rounded-lg transition-all disabled:opacity-50", prodMode === 'existing' ? "bg-white text-ink shadow-sm" : "text-muted")}>選擇庫存商品</button>
            <button disabled={locked} onClick={() => switchProdMode('bundle')} className={cn("flex-1 py-2 text-xs font-bold rounded-lg transition-all disabled:opacity-50", prodMode === 'bundle' ? "bg-white text-ink shadow-sm" : "text-muted")}>選擇組合商品</button>
            <button disabled={locked} onClick={() => switchProdMode('new')} className={cn("flex-1 py-2 text-xs font-bold rounded-lg transition-all disabled:opacity-50", prodMode === 'new' ? "bg-white text-ink shadow-sm" : "text-muted")}>建立新商品</button>
          </div>

          {prodMode !== 'new' ? (
            <div className="flex flex-col gap-1.5">
              <label className="text-xs font-bold text-muted uppercase tracking-wider">
                {prodMode === 'bundle' ? '選擇組合商品 *' : '從商品庫選擇 *'}
              </label>
              <select disabled={locked} value={form.prodId} onChange={handleSelectProduct} className="w-full bg-mist border border-edge rounded-xl px-4 py-3 text-sm text-ink outline-none focus:border-brand focus:ring-4 focus:ring-brand/10 transition-all appearance-none disabled:opacity-60">
                <option value="">
                  {prodMode === 'bundle' ? '＋ 搭配新組合' : '請選擇要推廣的商品...'}
                </option>
                {selectableProducts.map(product => {
                  const boundList = getOtherBoundCampaigns(product)
                  const overlapping = boundList.filter(isPeriodOverlapping)

                  return (
                    <option
                      key={product.product_id}
                      value={product.product_id}
                    >
                      {product.product_name}
                      {' '}
                      {prodMode === 'bundle'
                        ? `（可售 ${product.stock} 組）`
                        : `（庫存：${product.stock}）`}
                      {overlapping.length > 0
                        ? `［期間衝突：${overlapping[0].name}］`
                        : boundList.length > 0
                          ? `［已排 ${boundList.length} 個活動，日期未衝突］`
                          : ''}
                    </option>
                  )
                })}
              </select>

              {hasScheduleConflict && (
                <div className="mt-2 flex flex-col sm:flex-row sm:items-center gap-2 rounded-xl border border-brand/30 bg-brand-soft p-3 text-[11px] font-bold text-brand">
                  <span className="flex-1">
                    此商品在 {conflictingCampaigns.map(bound => `「${bound.name}」${bound.start_date} ~ ${bound.occupied_until}`).join('、')} 已被綁定，
                    與本活動日期（{form.startDate} ~ {form.recruitEndDate}）重疊。請回上一步調整排程日期，或改選其他商品。
                  </span>
                  <button
                    type="button"
                    onClick={() => setStep(0)}
                    className="shrink-0 rounded-full border border-brand px-3 py-1 hover:bg-white transition-colors"
                  >
                    回上一步改日期
                  </button>
                </div>
              )}
              
              {isNewBundle && (
                <div className="mt-3 flex flex-col gap-3 p-4 border border-edge rounded-xl bg-white">
                  <div className="flex items-center gap-4 p-3 bg-mist border border-dashed border-edge rounded-xl">
                    <Thumb emoji={bundleImageUrl || '📦'} size="md" />
                    <div className="flex-1 min-w-0">
                      <input
                        type="file"
                        accept="image/*"
                        ref={fileInputRef}
                        onChange={handleImageUpload}
                        className="hidden"
                      />
                      <div className="flex flex-wrap items-center gap-2">
                        <button
                          type="button"
                          disabled={locked || uploading}
                          onClick={() => fileInputRef.current?.click()}
                          className="inline-flex items-center gap-2 text-xs font-bold text-ink bg-white border border-edge hover:border-brand px-4 py-2 rounded-full transition-all disabled:opacity-50"
                        >
                          <Upload size={14} />{uploading ? '上傳中...' : form.prodImageUrl ? '更換組合圖片' : '上傳組合圖片'}
                        </button>
                        {form.prodImageUrl && (
                          <button
                            type="button"
                            disabled={locked || uploading}
                            onClick={() => setForm(previous => ({ ...previous, prodImageUrl: '', thumbnail: '📦' }))}
                            className="text-xs font-bold text-muted hover:text-brand px-2 py-1 disabled:opacity-50"
                          >
                            移除
                          </button>
                        )}
                      </div>
                      <p className="text-[10px] text-muted mt-1.5">
                        {form.prodImageUrl
                          ? '使用上傳的組合圖片'
                          : bundleFallbackImage
                            ? '目前先用第一個商品的圖片，可另外上傳組合照'
                            : '選填，沒上傳會用第一個商品的圖片'}
                      </p>
                    </div>
                  </div>

                  <div className="text-xs font-bold text-muted uppercase tracking-wider">組合內容 *</div>

                  {bundleRows.map(row => {
                    const chosenElsewhere = new Set(
                      bundleRows.filter(other => other.key !== row.key).map(other => other.productId)
                    )
                    const product = singleProductById[row.productId]

                    return (
                      <div key={row.key} className="flex items-center gap-2">
                        <select
                          disabled={locked}
                          value={row.productId}
                          onChange={e => updateBundleRow(row.key, { productId: e.target.value })}
                          className="flex-1 min-w-0 bg-mist border border-edge rounded-xl px-3 py-2.5 text-sm text-ink outline-none focus:border-brand appearance-none disabled:opacity-60"
                        >
                          <option value="">選擇商品...</option>
                          {existingProducts.map(option => (
                            <option
                              key={option.product_id}
                              value={String(option.product_id)}
                              disabled={chosenElsewhere.has(String(option.product_id))}
                            >
                              {option.product_name}（{formatCurrency(option.price)}・庫存 {option.stock}{option.status !== 'active' ? '・已下架' : ''}）
                            </option>
                          ))}
                        </select>
                        <span className="text-xs font-bold text-muted">x</span>
                        <input
                          type="number"
                          min="1"
                          max="99"
                          disabled={locked}
                          value={row.quantity}
                          onChange={e => updateBundleRow(row.key, { quantity: e.target.value })}
                          className="w-14 bg-mist border border-edge rounded-xl px-2 py-2.5 text-sm text-center outline-none focus:border-brand disabled:opacity-60"
                        />
                        <span className="w-16 text-right text-[11px] font-mono text-muted hidden sm:block">
                          {product ? formatCurrency(product.price * (Number(row.quantity) || 0)) : '—'}
                        </span>
                        <button
                          type="button"
                          disabled={locked || bundleRows.length <= 1}
                          onClick={() => setBundleRows(rows => rows.filter(other => other.key !== row.key))}
                          className="p-1.5 rounded-full text-muted hover:text-brand hover:bg-brand-soft transition-colors disabled:opacity-30"
                          title="移除這一列"
                        >
                          <X size={14} />
                        </button>
                      </div>
                    )
                  })}

                  <button
                    type="button"
                    disabled={locked || bundleRows.length >= existingProducts.length}
                    onClick={() => setBundleRows(rows => [...rows, newBundleRow()])}
                    className="self-start inline-flex items-center gap-1.5 text-xs font-bold text-brand px-3 py-1 rounded-full hover:bg-brand-soft transition-colors disabled:opacity-40"
                  >
                    <Plus size={13} />再加一個商品
                  </button>

                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                    <Input
                      label="組合名稱 *"
                      disabled={locked}
                      value={form.prodName}
                      onChange={set('prodName')}
                      placeholder="例：夏日防曬兩件組"
                    />
                    <Input
                      label="組合售價 (NT$) *"
                      type="number"
                      min="1"
                      disabled={locked}
                      value={form.prodPrice}
                      onChange={set('prodPrice')}
                      placeholder={bundleItemsTotal ? String(bundleItemsTotal) : '例：999'}
                    />
                  </div>

                  <Input
                    label="組合收貨成本價 (NT$) *"
                    type="number"
                    min="0"
                    disabled={locked}
                    value={form.prodCostPrice}
                    onChange={set('prodCostPrice')}
                    placeholder="跟廠商談好的整組成本價"
                  />

                  <div className="text-[11px] font-bold text-muted flex flex-wrap gap-x-4 gap-y-1">
                    <span>單品原價加總 {formatCurrency(bundleItemsTotal)}</span>
                    {Number(form.prodPrice) > 0 && bundleItemsTotal > Number(form.prodPrice) && (
                      <span className="text-brand">消費者省 {formatCurrency(bundleItemsTotal - Number(form.prodPrice))}</span>
                    )}
                    <span>目前可售 {bundleAvailableSets} 組</span>
                  </div>
                  <p className="text-[10px] text-muted -mt-1">
                    組合不另外記庫存，消費者下單時直接扣各商品庫存。組合會在儲存草稿或發佈任務時一起建立。
                  </p>

                  {bundleError && filledBundleRows.length > 0 && (
                    <p className="text-[11px] font-bold text-brand">{bundleError}</p>
                  )}
                </div>
              )}

              {form.prodName && !isNewBundle && (
                <div className="mt-4 flex items-center gap-4 p-4 border border-edge rounded-xl bg-white">
                   <Thumb emoji={form.thumbnail} size="sm" />
                   <div>
                     <div className="font-bold text-sm text-ink">{form.prodName}</div>
                     <div className="text-xs text-muted font-mono mt-0.5 flex flex-wrap gap-2">
                       {channelDiscountedPrice ? (
                         <>
                           <span className="line-through">售價: {formatCurrency(form.prodPrice)}</span>
                           <span className="text-brand font-bold">{formatCurrency(channelDiscountedPrice)}</span>
                         </>
                       ) : (
                         <span>售價: {formatCurrency(form.prodPrice)}</span>
                       )}
                     </div>
                     {prodMode === 'bundle' && selectedExistingProduct?.items?.length > 0 && (
                       <div className="text-[11px] text-muted font-bold mt-1">
                         內含：{selectedExistingProduct.items.map(item => `${item.product_name} x${item.quantity}`).join('、')}
                       </div>
                     )}
                   </div>
                </div>
              )}
            </div>
          ) : (
            <>
              <div className="flex flex-col sm:flex-row items-center sm:items-start gap-4 sm:gap-5 p-4 sm:p-5 bg-mist border border-dashed border-edge rounded-2xl text-center sm:text-left">
                <Thumb emoji={form.thumbnail} size="lg" />
                <div className="flex-1">
                  <input
                    type="file"
                    accept="image/*"
                    ref={fileInputRef}
                    onChange={handleImageUpload}
                    className="hidden"
                  />
                  <button
                    disabled={locked || uploading}
                    onClick={() => fileInputRef.current?.click()}
                    className="inline-flex items-center gap-2 text-xs font-bold text-ink bg-white border border-edge hover:border-brand px-4 py-2 rounded-full transition-all disabled:opacity-50"
                  >
                    <Upload size={14}/>{uploading ? "上傳中..." : "上傳新圖片"}
                  </button>
                </div>
              </div>
              <Input label="新商品名稱 *" disabled={locked} value={form.prodName} onChange={set('prodName')} placeholder="例：極致防曬乳 SPF50+" />
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                <Input label="商品售價 (NT$) *" type="number" disabled={locked} value={form.prodPrice} onChange={set('prodPrice')} placeholder="1200" />
                <Input label="提供庫存 *" type="number" value={form.prodStock} onChange={set('prodStock')} placeholder="100" />
              </div>
              <Input
                label="收貨成本價 (NT$) *"
                type="number"
                min="0"
                disabled={locked}
                value={form.prodCostPrice}
                onChange={set('prodCostPrice')}
                placeholder="跟廠商談好的單件成本價"
              />
              <div className="flex flex-col gap-1.5 w-full">
                <label className="text-xs font-bold text-muted uppercase tracking-wider">商品分類</label>
                <select
                  disabled={locked}
                  value={form.prodCategory}
                  onChange={set('prodCategory')}
                  className="w-full bg-mist border border-edge rounded-xl px-4 py-3 text-sm text-ink outline-none focus:border-brand focus:ring-4 focus:ring-brand/10 transition-all appearance-none disabled:opacity-60"
                >
                  <option value="">選擇分類</option>
                  {categoryOptions.map(c => <option key={c.code} value={c.code}>{c.label}</option>)}
                </select>
              </div>
            </>
          )}

        </>}

        {step === 2 && <>
          {form.prodName && (
            <div className="flex items-center gap-2 rounded-xl bg-mist border border-edge px-4 py-2.5 text-xs font-bold text-muted">
              推廣商品
              <span className="text-ink truncate">{form.prodName}</span>
            </div>
          )}

          {/* ── 商品簡介與給 KOC 的推廣文案 ── */}
          <div className="flex flex-col gap-4">
            <div>
              <div className="text-sm font-bold text-ink">商品簡介與推廣文案</div>
              <p className="text-[11px] text-muted mt-0.5">
                商品簡介顯示在商城商品頁；推廣文案是給 KOC 接案後參考或直接引用來發文。
              </p>
            </div>

            <div className="flex flex-col gap-1.5">
              <div className="flex items-center justify-between">
                <label className="text-xs font-bold text-muted uppercase tracking-wider">商品簡介</label>
                <span className="text-[10px] text-muted">{form.prodDescription.length} / 5000</span>
              </div>
              <textarea
                value={form.prodDescription}
                onChange={set('prodDescription')}
                maxLength={5000}
                rows={4}
                placeholder="例：SPF50+ PA++++ 清爽不黏膩，適合夏天通勤、戶外活動，敏感肌可用。"
                className="w-full bg-mist border border-edge rounded-xl px-4 py-3 text-sm text-ink outline-none focus:border-brand focus:ring-4 focus:ring-brand/10 transition-all resize-y placeholder:text-muted/50"
              />
              <p className="text-[10px] text-muted ml-1">
                {prodMode === 'new' || isNewBundle
                  ? '會存成這個商品的介紹，商城商品頁也會顯示。'
                  : '選擇商品後會帶入目前的介紹；修改會同步更新商城商品頁。'}
              </p>
              <DescriptionFilesEditor
                files={form.prodDescriptionFiles || []}
                onChange={files => setForm(previous => ({ ...previous, prodDescriptionFiles: files }))}
                uploadPath="/platform/product/upload-description-file"
                extraFields={{ Admin_id: localStorage.getItem('admin_id') || '' }}
                hint="可上傳商品說明圖或型錄 PDF，會跟上方文字一起顯示在商城商品頁"
              />
            </div>

            <div className="flex flex-col gap-1.5">
              <div className="flex items-center justify-between gap-2">
                <label className="text-xs font-bold text-muted uppercase tracking-wider">推廣文案（制式文案）</label>
                <div className="flex items-center gap-2">
                  <input
                    type="file"
                    accept=".txt,text/plain"
                    ref={copyFileInputRef}
                    onChange={handleImportCopy}
                    className="hidden"
                  />
                  <button
                    type="button"
                    onClick={() => copyFileInputRef.current?.click()}
                    className="inline-flex items-center gap-1 text-[11px] font-bold text-ink bg-white border border-edge hover:border-brand px-3 py-1 rounded-full transition-all"
                  >
                    <Upload size={12} />匯入 .txt
                  </button>
                  <span className="text-[10px] text-muted">{form.promoCopy.length} / 5000</span>
                </div>
              </div>
              <label className="flex items-start gap-2 bg-mist border border-edge rounded-xl px-3.5 py-2.5 cursor-pointer">
                <input
                  type="checkbox"
                  checked={Boolean(form.promoCopyFromDescription)}
                  onChange={e => setForm(previous => ({ ...previous, promoCopyFromDescription: e.target.checked }))}
                  className="mt-0.5 w-4 h-4 accent-brand shrink-0"
                />
                <span className="text-xs text-ink">
                  <span className="font-bold">不另外撰寫，直接使用商品簡介</span>
                  <span className="block text-[10px] text-muted mt-0.5">KOC 會看到上方的商品簡介（含說明圖／PDF）當作推廣文案，之後修改商品簡介也會同步。</span>
                </span>
              </label>
              {form.promoCopyFromDescription ? (
                <div className="rounded-xl border border-dashed border-edge bg-white px-4 py-3">
                  <div className="text-[10px] font-bold text-muted mb-1.5">KOC 會看到的推廣文案</div>
                  {(form.prodDescription || '').trim() || (form.prodDescriptionFiles || []).length ? (
                    <>
                      {(form.prodDescription || '').trim() && (
                        <p className="text-xs text-ink whitespace-pre-wrap line-clamp-6">{form.prodDescription.trim()}</p>
                      )}
                      {(form.prodDescriptionFiles || []).length > 0 && (
                        <p className="text-[10px] text-muted mt-1.5">另附 {form.prodDescriptionFiles.length} 個說明圖／PDF</p>
                      )}
                    </>
                  ) : (
                    <p className="text-xs font-bold text-red-600">商品簡介目前是空的，請先在上方填寫商品簡介或上傳說明圖／PDF。</p>
                  )}
                </div>
              ) : (
                <>
                <textarea
                  value={form.promoCopy}
                  onChange={set('promoCopy')}
                  maxLength={5000}
                  rows={7}
                  placeholder={'例：\n☀️ 夏天出門最怕曬黑又黏膩？\n這瓶防曬我已經用了一整個月，清爽到幾乎感覺不到有擦！\n✔ SPF50+ PA++++\n✔ 敏感肌也能用\n👉 用我的專屬折扣碼下單再折 15%'}
                  className="w-full bg-mist border border-edge rounded-xl px-4 py-3 text-sm text-ink outline-none focus:border-brand focus:ring-4 focus:ring-brand/10 transition-all resize-y placeholder:text-muted/50 whitespace-pre-wrap"
                />
                <p className="text-[10px] text-muted ml-1">
                  選填。可直接貼上，或匯入純文字檔；換行與 emoji 都會保留。
                </p>
                <DescriptionFilesEditor
                  files={form.promoCopyFiles || []}
                  onChange={files => setForm(previous => ({ ...previous, promoCopyFiles: files }))}
                  uploadPath="/platform/product/upload-description-file"
                  extraFields={{ Admin_id: localStorage.getItem('admin_id') || '' }}
                  hint="可附上給 KOC 的素材圖或 PDF，KOC 接案後會在推廣文案下方看到"
                />
                </>
              )}
            </div>
          </div>
        </>}

        {step === 3 && (
          <>
            {initialData?.status === 'pending_discount' && (
              <div className="bg-mist border border-edge rounded-xl p-4 text-xs font-bold text-muted space-y-2">
                <p>廠商已送出這個活動，存檔後就會上線。廠商填文案時不知道折扣，請確認文案有沒有寫到不同的折扣數字。</p>
                {form.promoCopy.trim() && (
                  <p className="whitespace-pre-wrap font-medium text-ink">{form.promoCopy}</p>
                )}
              </div>
            )}
            {locked && (
              <div className="flex items-start gap-2 bg-mist border border-edge rounded-xl p-4 text-xs font-bold text-muted">
                <Lock size={14} className="shrink-0 mt-0.5" />
                此活動已有優惠碼被使用，折扣無法再修改
              </div>
            )}
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
              <div className="flex flex-col gap-1.5">
                <label className="text-xs font-bold text-muted uppercase tracking-wider">
                  優惠方式 *
                </label>
                <select
                  disabled={locked}
                  value={form.discountType}
                  onChange={set('discountType')}
                  className="w-full bg-mist border border-edge rounded-xl px-4 py-3 text-sm text-ink outline-none focus:border-brand focus:ring-4 focus:ring-brand/10 transition-all appearance-none disabled:opacity-60"
                >
                  <option value="percentage">百分比折扣</option>
                  <option value="fixed" disabled={fixedDiscountBlocked}>直接折價（每筆訂單折一次）</option>
                </select>
                {fixedDiscountBlocked && (
                  <p className="text-[11px] font-bold text-muted">
                    此商品的選項售價不同，只能用百分比折扣
                  </p>
                )}
              </div>

              <div className="flex flex-col gap-1.5">
                <Input
                  label={form.discountType === 'percentage' ? '折扣比例 (%) *' : '直接折價金額 (NT$) *'}
                  type="number"
                  min="0.01"
                  max={form.discountType === 'percentage' ? '100' : originalPrice || undefined}
                  step="0.01"
                  disabled={locked}
                  value={form.discountValue}
                  onChange={set('discountValue')}
                  placeholder={form.discountType === 'percentage' ? '例：15' : '例：150'}
                />
                {discountSuggestion?.reason && (
                  <p className="text-[11px] font-bold text-muted">{discountSuggestion.reason}</p>
                )}
                {suggestedDiscount !== null && (
                  <p className="text-[11px] font-bold text-muted">
                    {suggestedDiscount === 0
                      ? '依公式這個商品沒有折扣空間'
                      : `公式建議上限：${form.discountType === 'percentage' ? `${suggestedDiscount}%` : `NT$ ${suggestedDiscount}`}，可自行修改`}
                  </p>
                )}
                {suggestedDiscount !== null && Number(form.discountValue) > suggestedDiscount && (
                  <p className="flex items-center gap-1 text-[11px] font-bold text-red-600">
                    <AlertCircle size={12} className="shrink-0" />
                    超過公式建議，毛利可能低於設定的下限
                  </p>
                )}
                {form.discountValue !== '' && Number(form.discountValue) <= 0 && (
                  <p className="flex items-center gap-1 text-[11px] font-bold text-red-600">
                    <AlertCircle size={12} className="shrink-0" />
                    {form.discountType === 'percentage' ? '折扣比例必須大於 0%' : '直接折價金額必須大於 0 元'}
                  </p>
                )}
              </div>
            </div>

            <CommissionChoiceField
              setting={form.commissionSetting}
              customRate={form.customCommissionRate}
              locked={form.commissionSettingLocked}
              onChange={choice => setForm(previous => ({ ...previous, ...choice }))}
              platformCommission={
                // 照平台預設的既有活動顯示它建立時存的級距
                form.commission && form.commission.setting !== COMMISSION_SETTING_CUSTOM
                  ? form.commission
                  : platformCommission
              }
              range={customCommissionRange}
            />

            <div className="bg-mist border border-edge rounded-xl p-4 sm:p-5 mt-4 space-y-3">
              <div className="flex justify-between items-center text-sm">
                <span className="text-muted font-bold">商品原價</span>
                <span className={cn('font-bold', channelDiscountedPrice ? 'text-muted line-through' : 'text-ink')}>
                  {listPrice > 0 ? formatCurrency(listPrice) : '—'}
                </span>
              </div>
              {channelDiscountedPrice && (
                <div className="flex justify-between items-center text-sm">
                  <span className="text-muted font-bold">通路優惠價</span>
                  <span className="font-bold text-brand">{formatCurrency(channelDiscountedPrice)}</span>
                </div>
              )}
              <div className="flex justify-between items-center text-sm">
                <span className="text-muted font-bold">優惠結帳預估價</span>
                <span className="font-black text-ink text-lg">
                  {originalPrice > 0 && form.discountValue !== '' ? formatCurrency(safeEstimatedPrice) : '—'}
                </span>
              </div>
              <div className="flex justify-between items-center text-sm">
                <span className="text-muted font-bold">每件 KOC 預估分潤</span>
                <span className="font-black text-brand text-lg">
                  {originalPrice > 0 && form.discountValue !== ''
                    ? (maxEstimatedCommission > estimatedCommission
                        ? `${formatCurrency(estimatedCommission)} ~ ${formatCurrency(maxEstimatedCommission)}`
                        : formatCurrency(estimatedCommission))
                    : '—'}
                </span>
              </div>
              {/* KOC 分潤全部由平台負擔，廠商不用另外付費 */}
              <div className="pt-3 border-t border-edge">
                <p className="text-[10px] sm:text-[11px] text-muted leading-relaxed">
                  KOC 分潤全部由平台負擔，廠商不用另外支付；平台每月依商品收貨成本價撥付貨款給廠商。
                </p>
              </div>
            </div>
          </>
        )}

        {step === 4 && (
          <div className="space-y-4">
            <div className="bg-brand-soft border border-brand/20 rounded-2xl p-4 sm:p-5">
              <h4 className="text-xs font-black text-brand uppercase tracking-wider mb-3 flex items-center gap-2"><Calendar size={14}/> 任務週期預覽</h4>
              <div className="space-y-4 relative before:absolute before:inset-y-2 before:left-[7px] before:w-0.5 before:bg-brand/20">
                
                <div className="flex items-start gap-3 relative z-10">
                  <div className={cn("w-4 h-4 rounded-full border-4 border-brand-soft shrink-0 mt-0.5", form.startDate > getTodayString() ? "bg-gold" : "bg-brand")} />
                  <div>
                    <div className="text-sm font-bold text-ink flex items-center gap-2">
                      {form.startDate === getTodayString() ? '今日起' : form.startDate}
                      {form.startDate > getTodayString() && <span className="bg-cream text-ink px-1.5 py-0.5 rounded text-[10px]"><Timer size={10} className="inline mr-1 mb-0.5"/>排程</span>}
                    </div>
                    <div className="text-xs text-muted">任務上架，開放 KOC 申請接案</div>
                  </div>
                </div>
                
                <div className="flex items-start gap-3 relative z-10">
                  <div className="w-4 h-4 rounded-full bg-brand border-4 border-brand-soft shrink-0 mt-0.5" />
                  <div>
                    <div className="text-sm font-bold text-ink">{form.recruitEndDate || '未設定'}</div>
                    <div className="text-xs text-muted">停止接案申請，優惠碼進入 {form.promoDays} 天最後效期</div>
                  </div>
                </div>
                
                <div className="flex items-start gap-3 relative z-10">
                  <div className="w-4 h-4 rounded-full bg-brand border-4 border-brand-soft shrink-0 mt-0.5" />
                  <div>
                    <div className="text-sm font-black text-ink">優惠效期結束</div>
                    <div className="text-xs font-bold text-brand">任務關閉，商品下架，專屬優惠碼正式失效</div>
                  </div>
                </div>
              </div>
            </div>
          </div>
        )}
      </div>

      <div className="px-4 sm:px-8 py-4 sm:py-5 border-t border-edge flex flex-col sm:flex-row justify-between gap-3 sm:gap-0 bg-mist shrink-0">
        <Button variant="ghost" onClick={() => step > 0 ? setStep(s=>s-1) : onClose()} className="gap-1.5 px-6 w-full sm:w-auto justify-center">
          <ChevronLeft size={14}/>{step === 0 ? '取消' : '上一步'}
        </Button>
        
        <div className="flex flex-col sm:flex-row gap-2 sm:gap-3">
          {!isEditingPublished && (
            <Button 
              variant="outline" 
              onClick={handleSaveDraft} 
              disabled={isSaving || !form.name} 
              className="gap-2 px-6 w-full sm:w-auto"
            >
              {isSaving ? <Loader2 size={14} className="animate-spin"/> : <Save size={14}/>}
              {isSaving ? '儲存中...' : '儲存草稿'}
            </Button>
          )}

          {step < STEPS.length-1
            ? <Button 
                variant="brand" 
                onClick={() => setStep(s=>s+1)} 
                disabled={
                  (step === 0 && (!form.name || !form.startDate || !form.recruitEndDate)) ||
                  (step === 1 && (!form.prodName || hasScheduleConflict || Boolean(bundleError) || (prodMode === 'new' && Boolean(newProductCostError)))) ||
                  (step === 3 && (form.discountValue === '' || Number(form.discountValue) <= 0 || (form.discountType === 'percentage' && Number(form.discountValue) > 100) || (form.discountType === 'fixed' && Number(form.discountValue) > originalPrice) || (!form.commissionSettingLocked && Boolean(commissionChoiceError)))) ||
                  isSaving
                }
                className="gap-1.5 px-8 w-full sm:w-auto"
              >
                下一步<ChevronRight size={14}/>
              </Button>
            : <Button 
                variant="brand" 
                onClick={finish} 
                disabled={isSaving || !form.name || (!form.commissionSettingLocked && Boolean(commissionChoiceError))} 
                className="gap-2 px-8 w-full sm:w-auto"
              >
                {isEditingPublished
                  ? <><Save size={14}/>儲存修改</>
                  : <><Plus size={14}/>確認發佈任務</>}
              </Button>
          }
        </div>
      </div>
    </Modal>
  )
}


// ─── Main Component ───────────────────────────────────────────────────────────
export default function AdminCampaigns() {
  const { toast } = useToast()
  const confirm = useConfirm()
  const [searchParams, setSearchParams] = useSearchParams()
  const adminId = localStorage.getItem('admin_id')
  const [vendors, setVendors] = useState([])
  const [vendorsLoading, setVendorsLoading] = useState(true)
  const [vendorId, setVendorId] = useState(searchParams.get('vendor_id') || '')
  const [view, setView] = useState('grid')
  // 已結案的活動獨立放在下方一區，可以收合
  const [showClosed, setShowClosed] = useState(true)
  // 依活動名稱搜尋
  const [keyword, setKeyword] = useState('')
  const [existingProducts, setExistingProducts] = useState([])
  const [existingBundles, setExistingBundles] = useState([])
  const [productsVersion, setProductsVersion] = useState(0)
  const [productLoading, setProductLoading] = useState(true)
  const [error, setError] = useState('')
  const [items, setItems] = useState([])
  // 平台統一的 KOC 分潤規則（後端回傳，只顯示不能改）
  const [platformCommission, setPlatformCommission] = useState(DEFAULT_PLATFORM_COMMISSION)
  const [campaignLoading, setCampaignLoading] = useState(true)
  const [wizardOpen, setWizardOpen] = useState(false)
  const [editingDraft, setEditingDraft] = useState(null)
  const [selectedTask, setSelectedTask] = useState(null)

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

  const handleCreateOrUpdate = (taskData) => {
    // 重新抓商品清單，讓下一次開精靈時商品的已綁定期間是最新的
    setProductsVersion(version => version + 1)
    setItems(prev => {
      const isExisting = prev.find(t => t.id === taskData.id)
      if (isExisting) {
        return prev.map(t => t.id === taskData.id ? taskData : t)
      } else {
        return [taskData, ...prev]
      }
    })
  }

  const handleDeleteDraft = async campaign => {
    const confirmed = await confirm({
      title: `刪除草稿「${campaign.name || '未命名任務'}」？`,
      description: '刪除後草稿內容將無法復原。',
      confirmText: '刪除草稿',
      danger: true,
    })

    if (!confirmed) return

    try {
      await deleteAdminCampaign({
        Admin_id: adminId,
        vendor_id: vendorId,
        campaign_id: campaign.id
      })

      setItems(previous =>
        previous.filter(item => item.id !== campaign.id)
      )

      toast.success('草稿已刪除')
    } catch (error) {
      toast.error(
        getErrorMessage(error, '刪除草稿失敗')
      )
    }
  }

  const [delistingId, setDelistingId] = useState(null)

  const handleToggleDelist = async campaign => {
    const isDelisted = campaign.status === 'delisted'

    const confirmed = await confirm({
      title: isDelisted ? `重新上架「${campaign.name || '未命名任務'}」？` : `下架「${campaign.name || '未命名任務'}」？`,
      description: isDelisted
        ? '如果活動還沒真的過期，下架時移到已結案的 KOC 任務會復原回原本階段。'
        : '下架後消費者看不到這個活動，還沒結案的 KOC 任務（上傳作品、推廣中）會一併移到已結案，不會算 KOC 違規。',
      confirmText: isDelisted ? '重新上架' : '下架',
      danger: !isDelisted,
    })

    if (!confirmed) return

    setDelistingId(campaign.id)
    try {
      const action = isDelisted ? relistAdminCampaign : delistAdminCampaign
      const res = await action({
        Admin_id: adminId,
        campaign_id: campaign.id,
      })

      setItems(previous =>
        previous.map(item =>
          item.id === campaign.id ? { ...item, status: res.data.status } : item
        )
      )
      setSelectedTask(previous =>
        previous && previous.id === campaign.id ? { ...previous, status: res.data.status } : previous
      )

      if (isDelisted) {
        toast.success(
          res.data.skipped_mission_count > 0
            ? `已重新上架，但活動已過期，${res.data.skipped_mission_count} 個任務維持已結案`
            : `已重新上架${res.data.restored_mission_count > 0 ? `，${res.data.restored_mission_count} 個任務已復原階段` : ''}`
        )
      } else {
        toast.success(
          res.data.moved_mission_count > 0
            ? `已下架，${res.data.moved_mission_count} 個任務已移到已結案`
            : '已下架'
        )
      }
    } catch (error) {
      toast.error(
        getErrorMessage(error, isDelisted ? '重新上架失敗' : '下架失敗')
      )
    } finally {
      setDelistingId(null)
    }
  }

  const handleOpenWizard = () => {
    setEditingDraft(null)
    setWizardOpen(true)
  }

  const handleCardClick = (c) => {
    // 廠商送出、待設定折扣的活動跟草稿一樣直接開表單，平台填好折扣存檔就上線
    if (c.status === 'draft' || c.status === 'pending_discount') {
      setEditingDraft(c)
      setWizardOpen(true)
    } else {
      setSelectedTask(c)
    }
  }

  function mapCampaignFromApi(campaign) {
    const product = campaign.products?.[0] || {}

    return {
      id: campaign.campaign_id,
      name: campaign.name,
      description: campaign.description || '',
      promoCopy: campaign.promo_copy || '',
      promoCopyFromDescription: Boolean(campaign.promo_copy_from_description),
      promoCopyFiles: campaign.promo_copy_files || [],

      startDate: campaign.start_date || '',
      recruitEndDate: campaign.end_date || '',
      endDate: campaign.end_date || '',
      recruitLimit: campaign.recruit_limit != null ? String(campaign.recruit_limit) : '',
      reviewMode: campaign.review_mode || 'vendor',
      approvedCount: campaign.approved_count || 0,

      promoDays: String(campaign.promo_days || 7),
      discountType:
        product.discount_type || 'percentage',

      discountValue:
        product.discount_value !== undefined
          ? String(product.discount_value)
          : '',

      kocCommissionRate:
        product.koc_commission_rate !== undefined
          ? String(product.koc_commission_rate)
          : '',
      // 廠商送出、待平台設定的活動折扣存成 0；讀回來當成沒填
      ...(campaign.status === 'pending_discount' && !(Number(product.discount_value) > 0)
        ? { discountValue: '' }
        : {}),
      // 分潤方式（後端的 commission：mode / setting / label / tiers）與編輯表單用的分潤選擇
      commission: campaign.commission || null,
      ...commissionChoiceFromApi(campaign),

      prodId: product.product_id || '',
      isBundle: Boolean(product.is_bundle),
      prodName: product.product_name || '',
      prodDescription: product.description || '',
      prodDescriptionFiles: product.description_files || [],
      prodPrice: product.price || '',
      prodDiscountedPrice: product.discounted_price ?? '',
      prodStock: product.stock ?? '',
      prodCategory: product.category || '',
      prodImageUrl: product.image_url || '',
      thumbnail: product.image_url || '📦',

      status: campaign.status || 'draft',
      couponUsed: Boolean(campaign.coupon_used),
      kocCount: 0,
      orders: 0,
      gmv: 0
    }
  }


  // silent：背景同步用（廠商自己新增、修改的活動會自動出現），不顯示載入中與錯誤
  const vendorIdRef = useRef(vendorId)
  vendorIdRef.current = vendorId

  async function loadCampaigns({ silent = false } = {}) {
    if (!vendorId) {
      setItems([])
      setCampaignLoading(false)
      return
    }

    const requestedVendorId = vendorId
    try {
      if (!silent) {
        setCampaignLoading(true)
        setError('')
      }
      const response = await getAdminCampaignList(adminId, requestedVendorId)
      // 抓回來時已經切到別的廠商，就丟掉這次結果
      if (vendorIdRef.current !== requestedVendorId) return
      setItems((response.data.campaigns || []).map(mapCampaignFromApi))
      if (response.data.platform_commission) setPlatformCommission(response.data.platform_commission)
    } catch (error) {
      if (!silent) setError(getErrorMessage(error, '任務資料載入失敗'))
    } finally {
      if (!silent) setCampaignLoading(false)
    }
  }

  useEffect(() => {
    loadCampaigns()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [vendorId])

  usePolling(() => loadCampaigns({ silent: true }), CATALOG_SYNC_INTERVAL_MS, Boolean(vendorId))

  // 跨廠商的「待設定折扣」清單：活動要平台設定折扣才上線，不用先選廠商也要看得到
  const [pendingDiscounts, setPendingDiscounts] = useState([])
  const [campaignToOpen, setCampaignToOpen] = useState(null)

  async function loadPendingDiscounts() {
    try {
      const [response, endResponse] = await Promise.all([
        getAdminPendingDiscountCampaigns(adminId),
        getCampaignEndRequests(adminId),
      ])
      setPendingDiscounts(response.data.campaigns || [])
      setEndRequests(endResponse.data.requests || [])
    } catch (error) {
      // 主要內容還能用，清單下次同步時再抓
      console.error('待處理清單載入失敗', error)
    }
  }

  // 廠商申請提前結束：核准就下架活動、停用優惠碼並通知 KOC；退回要填理由
  const [endRequests, setEndRequests] = useState([])
  const [rejectNotes, setRejectNotes] = useState({})
  const [reviewingEndId, setReviewingEndId] = useState(null)

  async function handleReviewEnd(request, action) {
    if (action === 'approve') {
      const confirmed = await confirm({
        title: `核准提前結束「${request.campaign_name}」？`,
        description: '活動會下架，KOC 的優惠碼與推廣連結立即失效，任務移到已結案；結束前成立的訂單仍照常計算分潤。',
        confirmText: '核准並結束活動',
        danger: true,
      })
      if (!confirmed) return
    }
    setReviewingEndId(request.request_id)
    try {
      await reviewCampaignEndRequest({
        Admin_id: adminId,
        request_id: request.request_id,
        action,
        review_note: (rejectNotes[request.request_id] || '').trim(),
      })
      toast.success(action === 'approve' ? '已核准，活動已提前結束' : '已退回申請')
      await loadPendingDiscounts()
      loadCampaigns({ silent: true })
    } catch (error) {
      toast.error(error.response?.data?.err || '審核失敗，請稍後再試')
    } finally {
      setReviewingEndId(null)
    }
  }

  useEffect(() => {
    loadPendingDiscounts()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [wizardOpen])

  usePolling(loadPendingDiscounts, CATALOG_SYNC_INTERVAL_MS, true)

  // 點清單會切到那個廠商，等活動載入後才開表單
  useEffect(() => {
    const campaign = campaignToOpen && items.find(item => item.id === campaignToOpen)
    if (campaign) {
      setCampaignToOpen(null)
      setEditingDraft(campaign)
      setWizardOpen(true)
    }
  }, [campaignToOpen, items])

  const endRequestPanel = endRequests.length > 0 && (
    <div className="bg-[#FFF0F0] border border-[#F09595] rounded-2xl p-4 sm:p-5">
      <div className="text-sm font-bold text-ink mb-3">
        提前結束申請（{endRequests.length}）
        <span className="ml-2 text-[11px] font-bold text-muted">廠商不能自己下架，要由平台核准</span>
      </div>
      <div className="flex flex-col gap-3">
        {endRequests.map(request => (
          <div key={request.request_id} className="bg-white border border-edge rounded-xl p-3 space-y-2">
            <div className="text-sm font-bold text-ink">{request.vendor_name}｜{request.campaign_name}</div>
            <div className="text-xs text-muted whitespace-pre-wrap">廠商理由：{request.reason}</div>
            <input
              type="text"
              value={rejectNotes[request.request_id] || ''}
              onChange={event => setRejectNotes(previous => ({ ...previous, [request.request_id]: event.target.value }))}
              placeholder="退回理由或備註（退回時必填，會通知廠商）"
              className="w-full bg-mist border border-edge rounded-lg px-3 py-2 text-xs outline-none focus:border-brand"
            />
            <div className="flex flex-wrap justify-end gap-2">
              <Button
                variant="outline"
                disabled={reviewingEndId === request.request_id || !(rejectNotes[request.request_id] || '').trim()}
                onClick={() => handleReviewEnd(request, 'reject')}
              >
                退回
              </Button>
              <Button
                variant="brand"
                disabled={reviewingEndId === request.request_id}
                onClick={() => handleReviewEnd(request, 'approve')}
              >
                核准並結束活動
              </Button>
            </div>
          </div>
        ))}
      </div>
    </div>
  )

  const pendingDiscountPanel = pendingDiscounts.length > 0 && (
    <div className="bg-mist border border-edge rounded-2xl p-4 sm:p-5">
      <div className="text-sm font-bold text-ink mb-3">
        待設定折扣（{pendingDiscounts.length}）
        <span className="ml-2 text-[11px] font-bold text-muted">廠商已送出，設定優惠碼折扣後才會上線</span>
      </div>
      <div className="flex flex-col gap-2">
        {pendingDiscounts.map(campaign => (
          <button
            key={campaign.campaign_id}
            type="button"
            onClick={() => {
              handleVendorChange(String(campaign.vendor_id))
              setCampaignToOpen(campaign.campaign_id)
            }}
            className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-1 text-left bg-white border border-edge hover:border-brand rounded-xl px-4 py-3 transition-colors"
          >
            <span className="text-sm font-bold text-ink">{campaign.vendor_name}｜{campaign.name}</span>
            <span className="text-xs font-bold text-muted">
              {campaign.product_names.join('、') || '尚未綁定商品'}・{campaign.start_date} 開始
            </span>
          </button>
        ))}
      </div>
    </div>
  )

  useEffect(() => {
      async function loadProducts() {
        if (!vendorId) {
          setExistingProducts([])
          setExistingBundles([])
          setProductLoading(false)
          return
        }

        try {
          setProductLoading(true)
          setError('')
          const [response, bundleResponse] = await Promise.all([
            getAdminProductList(adminId, vendorId),
            getAdminBundleList(adminId, vendorId),
          ])
          setExistingProducts(response.data.products || [])
          setExistingBundles(bundleResponse.data.bundles || [])
        } catch (error) {
          setError(getErrorMessage(error, '商品資料載入失敗'))
        } finally {
          setProductLoading(false)
        }
      }
      loadProducts()
    }, [vendorId, productsVersion])


  if (!vendorId && !vendorsLoading) {
    return (
      <div className="space-y-6 sm:space-y-8 animate-in fade-in duration-300 p-4 sm:p-0">
        <div className="flex flex-col xl:flex-row xl:items-end xl:justify-between gap-4">
          <div>
            <p className="font-mono text-brand font-medium text-[10px] md:text-xs tracking-[0.25em] mb-2 md:mb-2.5 uppercase">CAMPAIGNS</p>
            <h1 className="text-2xl md:text-[28px] font-display font-bold text-ink">推廣活動與商品總覽</h1>
            <p className="text-muted mt-1.5 md:mt-2 text-xs md:text-sm font-medium">選擇廠商後，檢視與管理該廠商的推廣活動。</p>
          </div>
          <VendorPicker vendors={vendors} loading={vendorsLoading} value={vendorId} onChange={handleVendorChange} />
        </div>
        {endRequestPanel}
        {pendingDiscountPanel}
        <div className="py-20 text-center text-sm font-bold text-muted">請先在上方選擇要管理的廠商</div>
      </div>
    )
  }

  if (campaignLoading) {
    return (
      <div className="py-20 text-center text-sm font-bold text-muted">
        活動資料載入中...
      </div>
    )
  }

  const searchText = keyword.trim().toLowerCase()
  const shownItems = searchText
    ? items.filter(c => (c.name || '').toLowerCase().includes(searchText))
    : items
  const openItems = shownItems.filter(c => c.status !== 'closed' && c.status !== 'delisted')
  const closedItems = shownItems.filter(c => c.status === 'closed' || c.status === 'delisted')
  const campaignSections = [
    { key: 'open', items: openItems, show: true },
    // 搜尋時已結案的也直接展開，才看得到搜尋結果
    { key: 'closed', items: closedItems, show: showClosed || Boolean(searchText) },
  ].filter(section => section.items.length > 0)

  return (
    <div className="space-y-6 sm:space-y-8 animate-in fade-in duration-300 p-4 sm:p-0">
      
      <div className="flex flex-col gap-3 sm:gap-4 mb-4 sm:mb-8">
        <div className="flex flex-col xl:flex-row xl:items-end xl:justify-between gap-4">
          <div>
            <p className="font-mono text-brand font-medium text-[10px] md:text-xs tracking-[0.25em] mb-2 md:mb-2.5 uppercase">CAMPAIGNS</p>
            <h1 className="text-2xl md:text-[28px] font-display font-bold text-ink">推廣活動與商品總覽</h1>
            <p className="text-muted mt-1.5 md:mt-2 text-xs md:text-sm font-medium">選擇廠商後，檢視與管理該廠商的推廣活動。</p>
          </div>
          <VendorPicker vendors={vendors} loading={vendorsLoading} value={vendorId} onChange={handleVendorChange} />
        </div>

        <div className="flex flex-col sm:flex-row sm:items-center gap-3 w-full sm:justify-end">
          <div className="relative w-full sm:w-64">
            <Search size={15} className="absolute left-3.5 top-1/2 -translate-y-1/2 text-muted" />
            <input
              type="text"
              value={keyword}
              onChange={e => setKeyword(e.target.value)}
              placeholder="搜尋活動名稱..."
              className="w-full pl-10 pr-4 py-2.5 bg-white border border-edge rounded-full text-xs sm:text-sm outline-none focus:border-brand focus:ring-2 focus:ring-brand/10 transition-all shadow-sm"
            />
          </div>
        <div className="flex items-center gap-3 justify-between sm:justify-end">
          {/* 視圖切換 */}
          <div className="flex bg-white border border-edge rounded-full overflow-hidden shadow-sm p-1">
            <button
              type="button"
              onClick={() => setView('grid')}
              className={cn('p-2 rounded-full transition-colors', view === 'grid' ? 'bg-cream text-ink' : 'text-muted hover:text-ink')}
              title="網格檢視"
            >
              <LayoutGrid size={16} />
            </button>
            <button
              type="button"
              onClick={() => setView('list')}
              className={cn('p-2 rounded-full transition-colors', view === 'list' ? 'bg-cream text-ink' : 'text-muted hover:text-ink')}
              title="列表檢視"
            >
              <List size={16} />
            </button>
          </div>

          <Button variant="brand" onClick={handleOpenWizard} className="gap-2 px-4 sm:px-6">
            <Plus size={16} /> 發佈 KOC 推廣活動
          </Button>
        </div>
        </div>
      </div>

      {endRequestPanel}
        {pendingDiscountPanel}

      {items.length > 0 && searchText && shownItems.length === 0 && (
        <div className="py-10 text-center text-sm font-bold text-muted">
          找不到名稱包含「{keyword.trim()}」的活動
        </div>
      )}

      {items.length === 0 && (
        <div className="py-20 text-center text-sm font-bold text-muted">
          目前尚無任務，點擊右上角「發佈 KOC 推廣活動」開始你的第一個活動
        </div>
      )}

      {items.length > 0 && !searchText && openItems.length === 0 && (
        <div className="py-10 text-center text-sm font-bold text-muted">
          目前沒有進行中的活動
        </div>
      )}

      {/* 進行中（含草稿、排程中）在上，已結案的獨立一區放在下面 */}
      {campaignSections.map(section => (
      <React.Fragment key={section.key}>
      {section.key === 'closed' && (
        <button
          type="button"
          onClick={() => setShowClosed(prev => !prev)}
          className="w-full flex items-center gap-3 pt-4 sm:pt-6 border-t border-edge text-left group"
        >
          <span className="w-1.5 h-5 bg-edge rounded-full inline-block"></span>
          <span className="text-base sm:text-lg font-display font-bold text-muted group-hover:text-ink transition-colors">已結案</span>
          <span className="text-xs font-bold text-muted bg-mist border border-edge px-2.5 py-0.5 rounded-full">{section.items.length}</span>
          <ChevronDown size={16} className={cn('ml-auto text-muted transition-transform', showClosed && 'rotate-180')} />
        </button>
      )}

      {view === 'grid' && section.show && (
      <div className="grid grid-cols-1 md:grid-cols-2 gap-4 sm:gap-6">
        {section.items.map(c => {
          
          let displayStatus = c.status;
          if (c.status === 'active' && c.startDate > getTodayString()) {
            displayStatus = 'scheduled';
          }

          return (
            <Card key={c.id} hoverable onClick={() => handleCardClick(c)} className="min-w-0 p-6 sm:p-8 flex flex-col gap-6">
              <div className="flex flex-col sm:flex-row items-start justify-between gap-4">
                <div className="w-full min-w-0 sm:flex-1">
                  <h3 className={cn("font-bold text-lg mb-1 truncate", c.status === 'draft' ? "text-muted" : "text-ink")}>
                    {c.name || '未命名任務'}
                  </h3>
                  <div className="min-w-0 text-xs font-bold text-muted flex items-center gap-2" title={c.prodName || undefined}>
                    <Package size={14} className="shrink-0" /> <span className="truncate">綁定：{c.prodName || '尚未選擇商品'}</span>
                  </div>
                  <div className="mt-2">
                    <ReviewModeTag mode={c.reviewMode} />
                  </div>
                </div>
                <div className="flex shrink-0 items-center gap-2 self-start">
                  <Badge status={displayStatus} />

                  {c.status === 'draft' && (
                    <button
                      type="button"
                      onClick={event => {
                        event.stopPropagation()
                        handleDeleteDraft(c)
                      }}
                      className="p-2 rounded-full text-muted hover:text-red-600 hover:bg-red-50 transition-colors"
                      title="刪除草稿"
                    >
                      <Trash2 size={16} />
                    </button>
                  )}
                </div>
              </div>

              <div className="grid grid-cols-2 gap-2 sm:gap-4 text-center opacity-90">
                <div className="min-w-0 bg-mist border border-edge rounded-2xl p-3 sm:p-4">
                  <div className="text-[11px] font-bold text-muted mb-1.5 uppercase tracking-widest">GMV</div>
                  <div className="font-black text-xs sm:text-sm text-ink truncate">{c.status === 'draft' ? '—' : formatCurrency(c.gmv)}</div>
                </div>
                <div className="min-w-0 bg-mist border border-edge rounded-2xl p-3 sm:p-4">
                  <div className="text-[11px] font-bold text-muted mb-1.5 uppercase tracking-widest">訂單</div>
                  <div className="font-black text-xs sm:text-sm text-ink">{c.status === 'draft' ? '—' : c.orders}</div>
                </div>
              </div>
            </Card>
          )
        })}
      </div>
      )}

      {view === 'list' && section.show && (
        <div className="bg-white rounded-[1.5rem] sm:rounded-[2rem] border border-edge shadow-sm overflow-hidden w-full">
          <div className="overflow-x-auto w-full">
            <table className="w-full text-left border-collapse min-w-[700px]">
              <thead>
                <tr className="bg-mist border-b border-edge">
                  {['任務名稱', '綁定商品', '狀態', 'GMV', '訂單', '操作'].map(h => (
                    <th key={h} className="p-4 sm:p-5 text-xs font-bold text-muted tracking-widest whitespace-nowrap">{h}</th>
                  ))}
                </tr>
              </thead>
              <tbody className="divide-y divide-edge">
                {section.items.map(c => {

                  let displayStatus = c.status
                  if (c.status === 'active' && c.startDate > getTodayString()) {
                    displayStatus = 'scheduled'
                  }

                  return (
                    <tr
                      key={c.id}
                      onClick={() => handleCardClick(c)}
                      className="hover:bg-mist transition-colors cursor-pointer group"
                    >
                      <td className="p-4 sm:p-5">
                        <div className={cn('text-sm font-bold', c.status === 'draft' ? 'text-muted' : 'text-ink')}>
                          {c.name || '未命名任務'}
                        </div>
                        <div className="mt-1.5">
                          <ReviewModeTag mode={c.reviewMode} />
                        </div>
                      </td>

                      <td className="p-4 sm:p-5">
                        <div className="flex items-center gap-2 text-xs font-bold text-muted">
                          <Package size={14} className="shrink-0" /> <span className="truncate max-w-[150px] inline-block">{c.prodName || '尚未選擇商品'}</span>
                        </div>
                      </td>

                      <td className="p-4 sm:p-5">
                        <Badge status={displayStatus} />
                      </td>

                      <td className="p-4 sm:p-5 text-sm font-black text-ink">
                        {c.status === 'draft' ? '—' : formatCurrency(c.gmv)}
                      </td>

                      <td className="p-4 sm:p-5 text-sm font-black text-ink">
                        {c.status === 'draft' ? '—' : c.orders}
                      </td>

                      <td className="p-4 sm:p-5">
                        {c.status === 'draft' && (
                          <button
                            type="button"
                            onClick={event => {
                              event.stopPropagation()
                              handleDeleteDraft(c)
                            }}
                            className="p-2 rounded-full bg-white border border-edge text-muted hover:text-red-600 hover:border-red-200 hover:bg-red-50 transition-colors shadow-sm sm:opacity-0 group-hover:opacity-100"
                            title="刪除草稿"
                          >
                            <Trash2 size={14} />
                          </button>
                        )}
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
        </div>
      )}
      </React.Fragment>
      ))}

      <CampaignWizard
        open={wizardOpen}
        onClose={() => {
          setWizardOpen(false)
          setEditingDraft(null)
        }}
        onComplete={handleCreateOrUpdate}
        initialData={editingDraft}
        existingProducts={existingProducts}
        existingBundles={existingBundles}
        onBundleCreated={() => setProductsVersion(version => version + 1)}
        platformCommission={platformCommission}
        vendorId={vendorId}
      />

      {/* 任務詳細資料 Modal */}
      {selectedTask && (
        <Modal open={!!selectedTask} onClose={() => setSelectedTask(null)} title="任務詳細資訊" maxWidth="max-w-2xl">
          <div className="px-4 sm:px-8 py-4 sm:py-6 space-y-4 sm:space-y-6 overflow-y-auto flex-1">
            
            <div className="flex flex-col sm:flex-row justify-between items-start gap-4">
              <div>
                <h3 className="text-xl font-black text-ink mb-3">{selectedTask.name}</h3>
                
                <div className="flex flex-col sm:flex-row flex-wrap items-start sm:items-center gap-2 sm:gap-3 text-xs font-bold">
                   <span className="flex items-center gap-1.5 bg-mist text-muted px-3 py-1.5 rounded-lg border border-edge">
                     <Calendar size={14}/> 招募期間：{selectedTask.startDate} ~ {selectedTask.endDate}
                   </span>
                   <span className="flex items-center gap-1.5 bg-brand-soft text-brand px-3 py-1.5 rounded-lg border border-brand/20">
                     <Clock size={14}/> 截止後優惠碼展延：{selectedTask.promoDays || 7} 天
                   </span>
                   <span className="flex items-center gap-1.5 bg-mist text-muted px-3 py-1.5 rounded-lg border border-edge">
                     <UserCheck size={14}/> 接案處理：{selectedTask.reviewMode === 'platform' ? '交給平台（自動加入）' : '廠商確認'}
                   </span>
                </div>
              </div>
              <Badge status={selectedTask.status === 'active' && selectedTask.startDate > getTodayString() ? 'scheduled' : selectedTask.status || 'active'} />
            </div>

            <div className="bg-mist border border-edge rounded-2xl p-4 sm:p-5">
              <div className="text-xs font-bold text-muted uppercase tracking-widest mb-4">推廣商品資訊</div>
              <div className="flex flex-col sm:flex-row items-start sm:items-center gap-4">
                <Thumb emoji={selectedTask.thumbnail || '📦'} size="md" />
                <div className="flex-1 w-full">
                  <div className="font-bold text-ink mb-1">{selectedTask.prodName || '預設活動商品'}</div>
                  <div className="flex flex-col sm:flex-row gap-2 sm:gap-4 text-xs font-bold text-muted">
                    <span>
                      {selectedTask.prodDiscountedPrice !== '' &&
                      selectedTask.prodDiscountedPrice !== null &&
                      Number(selectedTask.prodDiscountedPrice) < Number(selectedTask.prodPrice || 0) ? (
                        <>
                          <span className="line-through">售價 {formatCurrency(selectedTask.prodPrice || 0)}</span>
                          {' '}
                          <span className="text-brand">{formatCurrency(selectedTask.prodDiscountedPrice)}</span>
                        </>
                      ) : (
                        `售價 ${formatCurrency(selectedTask.prodPrice || 0)}`
                      )}
                    </span>
                    <span className="text-brand">
                      {selectedTask.discountType === 'fixed'
                        ? `直接折價 ${formatCurrency(Number(selectedTask.discountValue || 0))}`
                        : `折扣優惠 ${selectedTask.discountValue || 0}%`}
                    </span>
                    <span className="text-brand">
                      KOC 分潤 {selectedTask.commission?.label || `${selectedTask.kocCommissionRate || 0}%`}
                    </span>
                  </div>
                </div>
              </div>
            </div>

            <div className="grid grid-cols-1 gap-4">
              <div className="border border-edge rounded-2xl p-4 sm:p-5 flex flex-col justify-between">
                <div>
                  <div className="text-xs font-bold text-muted uppercase tracking-widest mb-2">已參與 KOC</div>
                  <div className="text-2xl font-black text-ink mb-2">
                    {selectedTask.approvedCount || 0}
                    {' '}<span className="text-sm text-muted">人</span>
                  </div>
                </div>
                <p className="text-[11px] font-bold text-muted mt-4 sm:mt-0">
                  KOC 接案申請由營運專員在「KOC 接案申請」頁確認
                </p>
              </div>
            </div>
          </div>
          <div className="px-4 sm:px-8 py-4 sm:py-5 border-t border-edge bg-mist flex flex-wrap justify-between items-center gap-3 shrink-0">
            <Button variant="outline" onClick={() => setSelectedTask(null)} className="px-6">關閉</Button>
            <div className="flex flex-wrap gap-2">
              {['active', 'pending_discount', 'delisted'].includes(selectedTask.status) && (
                <Button
                  variant="outline"
                  className="gap-2 px-6"
                  disabled={delistingId === selectedTask.id}
                  onClick={() => handleToggleDelist(selectedTask)}
                >
                  {delistingId === selectedTask.id ? (
                    <Loader2 size={14} className="animate-spin" />
                  ) : selectedTask.status === 'delisted' ? (
                    <Eye size={14} />
                  ) : (
                    <EyeOff size={14} />
                  )}
                  {selectedTask.status === 'delisted' ? '重新上架' : '下架'}
                </Button>
              )}
              <Button
                variant="brand"
                className="gap-2 px-6"
                onClick={() => {
                  const task = selectedTask
                  setSelectedTask(null)
                  setEditingDraft(task)
                  setWizardOpen(true)
                }}
              >
                <Edit3 size={14} /> 編輯任務
              </Button>
            </div>
          </div>
        </Modal>
      )}


    </div>
  )
}