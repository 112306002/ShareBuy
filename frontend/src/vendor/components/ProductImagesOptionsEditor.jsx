import React, { useRef, useState } from 'react'
import { ArrowLeft, ArrowRight, Image as ImageIcon, Loader2, Plus, Upload, X } from 'lucide-react'
import { cn } from '../lib/utils'

// ======================================================
// 商品上架共用：多張照片與商品選項（廠商商品庫、平台商品庫都用這裡）
// 後端規則見 backend/api/product_options.py：照片最多 9 張、第一張是封面；
// 選項最多兩層（例如顏色 × 尺寸），每種組合各自記庫存與料號，商品庫存 = 組合加總。
// 售價、成本價預設所有選項共用；勾「不同選項有不同售價／成本價」才出現對應欄位，沒填的選項用商品的。
// 成本價只有平台上架人員能設定（showCost），廠商端唯讀顯示。
// 售價（含選項售價、買多優惠）也只有平台能設定：廠商端 priceEditable=false，選項售價唯讀顯示。
// 上架表單的順序：先選「單一規格／多種選項」（ProductSpecField），再填價格與庫存（OptionPriceStockTable）。
// 表單裡記兩層各自的值（optionValues1／optionValues2），組合列（options）依兩層的值自動產生，
// 改值時已經填過的組合會保留庫存與料號。
// ======================================================

export const MAX_PRODUCT_IMAGES = 9
// 兩層時是組合數
export const MAX_PRODUCT_OPTIONS = 60
const OPTION_NAME_MAX_LENGTH = 30
const SEPARATOR = ' / '
const ECPAY_FORBIDDEN = /[\^'`!@#%&*+\\"<>|_[\]]/

let keySeed = 0
const newKey = prefix => `${prefix}-${keySeed++}`

export const imagesFromApi = product => {
  if (Array.isArray(product.image_urls) && product.image_urls.length) return product.image_urls
  return product.image_url ? [product.image_url] : []
}

export const optionsFromApi = product => (product.options || []).map(option => ({
  key: `id-${option.option_id}`,
  optionId: option.option_id,
  value1: option.value1 || option.name,
  value2: option.value2 || '',
  // 選項自己設定的售價（沒設定是空字串，用商品售價）
  price: option.price_override != null ? String(option.price_override) : '',
  // 選項自己的成本價（平台設定；沒設定是空字串，用商品成本價）
  costPrice: option.cost_price != null ? String(option.cost_price) : '',
  stock: String(option.stock ?? ''),
  vendorSku: option.vendor_sku || '',
  imageUrl: option.image_url || '',
}))

// 兩層各自的值用 { id, text } 記：改名時 id 不變，已經填的組合庫存、售價、料號會保留
const toValueList = texts => [...new Set(texts.filter(Boolean))].map(text => ({ id: newKey('v'), text }))

// 編輯商品時的選項表單欄位（product 是頁面整理過的 { optionLabel, optionLabel2, options }）
export const optionFormFromProduct = product => {
  const apiRows = product?.options || []
  const hasSecondLevel = Boolean(product?.optionLabel2)
  // 選項照片跟著第一層的值走（兩層時同一個 value1 的組合都是同一張）
  const optionValues1 = toValueList(apiRows.map(row => row.value1)).map(value => ({
    ...value, imageUrl: apiRows.find(row => row.value1 === value.text && row.imageUrl)?.imageUrl || '',
  }))
  const optionValues2 = hasSecondLevel ? toValueList(apiRows.map(row => row.value2)) : []
  const idOf = (list, text) => list.find(value => value.text === text)?.id || ''
  const options = apiRows.map(row => ({
    ...row,
    v1Id: idOf(optionValues1, row.value1),
    v2Id: hasSecondLevel ? idOf(optionValues2, row.value2) : '',
  }))
  return {
    hasOptions: Boolean(product?.optionLabel && apiRows.length),
    optionLabel: product?.optionLabel || '',
    optionLabel2: product?.optionLabel2 || '',
    hasSecondLevel,
    hasOptionPrices: apiRows.some(row => row.price !== ''),
    hasOptionCosts: apiRows.some(row => row.costPrice !== ''),
    quantityPrices: (product?.quantityPrices || []).map(tier => ({
      key: newKey('tier'), minQuantity: String(tier.min_quantity), unitPrice: String(tier.unit_price),
    })),
    optionValues1,
    optionValues2,
    options,
  }
}

export const comboName = (value1, value2) => (value2 ? `${value1}${SEPARATOR}${value2}` : value1)

// 依兩層的值重新產生組合列（只算有填文字的值）；同一組 value id 的列保留 option_id、售價、庫存、料號
const buildRows = (values1, values2, hasSecondLevel, previousRows) => {
  const previous = new Map(previousRows.map(row => [`${row.v1Id}|${hasSecondLevel ? row.v2Id : ''}`, row]))
  const filled = list => list.filter(value => value.text.trim())
  const rows = []
  filled(values1).forEach(first => {
    const seconds = hasSecondLevel ? filled(values2) : [{ id: '', text: '' }]
    seconds.forEach(second => {
      const existing = previous.get(`${first.id}|${second.id}`)
      const base = existing || { key: newKey('row'), optionId: null, price: '', costPrice: '', stock: '', vendorSku: '' }
      rows.push({ ...base, v1Id: first.id, v2Id: second.id, value1: first.text.trim(), value2: second.text.trim() })
    })
  })
  return rows
}

export const optionsStockTotal = options =>
  options.reduce((sum, option) => sum + (Number(option.stock) || 0), 0)

const checkValue = value => {
  if (ECPAY_FORBIDDEN.test(value)) return `選項「${value}」不可包含特殊符號`
  if (value.length > OPTION_NAME_MAX_LENGTH) return `選項「${value}」最多 ${OPTION_NAME_MAX_LENGTH} 個字`
  return ''
}

const checkValueList = (values, label) => {
  const texts = values.map(value => value.text.trim())
  if (texts.some(text => !text)) return `${label}有空白的欄位，請填寫或刪除`
  if (!texts.length) return `請至少新增一個${label}`
  const seen = new Set()
  for (const text of texts) {
    if (seen.has(text)) return `${label}「${text}」重複了`
    seen.add(text)
    const error = checkValue(text)
    if (error) return error
  }
  return ''
}

// 回傳錯誤訊息；沒問題回傳空字串
export function validateOptions(form) {
  if (!form.hasOptions) return ''
  const label1 = form.optionLabel.trim()
  if (!label1) return '請填寫選項名稱，例如「顏色」'
  const error1 = checkValueList(form.optionValues1 || [], label1)
  if (error1) return error1
  if (form.hasSecondLevel) {
    const label2 = form.optionLabel2.trim()
    if (!label2) return '請填寫第二層選項名稱，例如「尺寸」'
    if (label2 === label1) return '兩層選項的名稱不能一樣'
    const error2 = checkValueList(form.optionValues2 || [], label2)
    if (error2) return error2
  }
  if (form.options.length > MAX_PRODUCT_OPTIONS) return `組合最多 ${MAX_PRODUCT_OPTIONS} 種，請減少選項`
  for (const option of form.options) {
    const name = comboName(option.value1, form.hasSecondLevel ? option.value2 : '')
    if (name.length > OPTION_NAME_MAX_LENGTH) return `組合「${name}」太長，兩層加起來最多 ${OPTION_NAME_MAX_LENGTH - SEPARATOR.length} 個字`
    if (option.stock === '' || Number(option.stock) < 0 || !Number.isInteger(Number(option.stock))) {
      return `「${name}」的庫存要填 0 以上的整數`
    }
    if (form.hasOptionPrices && option.price !== '' && !(Number.isInteger(Number(option.price)) && Number(option.price) > 0)) {
      return `「${name}」的售價要填大於 0 的整數，或留空使用商品售價`
    }
    if (form.hasOptionCosts && option.costPrice !== '' && !(Number(option.costPrice) >= 0)) {
      return `「${name}」的成本價要填 0 以上的數字，或留空使用商品成本價`
    }
  }
  return ''
}

// 買多優惠只開放給選項同價的商品；後端另有完整檢查（見 product_options.parse_quantity_prices）
const quantityPricesEnabled = form => !(form.hasOptions && form.hasOptionPrices)

export function validateQuantityPrices(form) {
  if (!quantityPricesEnabled(form)) return ''
  for (const tier of form.quantityPrices || []) {
    if (!(Number.isInteger(Number(tier.minQuantity)) && Number(tier.minQuantity) >= 2)) return '買多優惠的件數要填 2 以上的整數'
    if (!(Number.isInteger(Number(tier.unitPrice)) && Number(tier.unitPrice) > 0)) return '買多優惠的每件單價要填大於 0 的整數'
  }
  return ''
}

// 送給後端的照片與選項欄位；includeCost：平台端才送各選項成本價（廠商端送了後端也不會存）
export function imagesOptionsPayload(form, { includeCost = false } = {}) {
  // 第一層每個值選的照片；照片已經被移除的就不送
  const imageOf = row => {
    const url = (form.optionValues1 || []).find(value => value.id === row.v1Id)?.imageUrl || ''
    return url && form.imageUrls.includes(url) ? url : null
  }
  return {
    image_urls: form.imageUrls,
    image_url: form.imageUrls[0] || '',
    option_label: form.hasOptions ? form.optionLabel.trim() : '',
    option_label2: form.hasOptions && form.hasSecondLevel ? form.optionLabel2.trim() : '',
    quantity_prices: quantityPricesEnabled(form)
      ? (form.quantityPrices || []).map(tier => ({ min_quantity: Number(tier.minQuantity), unit_price: Number(tier.unitPrice) }))
      : [],
    options: form.hasOptions
      ? form.options.map(option => ({
        option_id: option.optionId || null,
        value1: option.value1,
        value2: form.hasSecondLevel ? option.value2 : null,
        // 沒開「不同選項有不同售價」或沒填，就用商品售價
        price: form.hasOptionPrices && option.price !== '' ? Number(option.price) : null,
        ...(includeCost ? { cost_price: form.hasOptionCosts && option.costPrice !== '' ? option.costPrice : null } : {}),
        stock: Number(option.stock),
        vendor_sku: option.vendorSku.trim(),
        image_url: imageOf(option),
      }))
      : [],
  }
}

// 買多優惠（促銷，跟優惠碼無關）：買 N 件起每件 X 元
export function QuantityPricesField({ form, setForm }) {
  const tiers = form.quantityPrices || []
  const setTiers = next => setForm(prev => ({ ...prev, quantityPrices: next }))
  const inputClass = 'w-full bg-white border border-edge rounded-lg px-3 py-2 text-sm text-ink outline-none focus:border-brand'

  return (
    <div className="sm:col-span-2 space-y-2">
      <div className="text-xs font-bold text-muted">買多優惠（選填）</div>
      {!quantityPricesEnabled(form) ? (
        <p className="text-[11px] font-bold text-muted">選項售價不同的商品暫時不能設定買多優惠</p>
      ) : (
        <>
          {tiers.map(tier => (
            <div key={tier.key} className="flex items-center gap-2 text-xs font-bold text-muted">
              <span className="shrink-0">買</span>
              <input type="number" min="2" aria-label="件數" value={tier.minQuantity} placeholder="2" className={inputClass}
                onChange={event => setTiers(tiers.map(row => row.key === tier.key ? { ...row, minQuantity: event.target.value } : row))} />
              <span className="shrink-0">件起，每件</span>
              <input type="number" min="1" aria-label="每件單價" value={tier.unitPrice} placeholder="900" className={inputClass}
                onChange={event => setTiers(tiers.map(row => row.key === tier.key ? { ...row, unitPrice: event.target.value } : row))} />
              <span className="shrink-0">元</span>
              <button type="button" aria-label="移除級距" onClick={() => setTiers(tiers.filter(row => row.key !== tier.key))}
                className="shrink-0 p-1 text-muted hover:text-ink"><X size={14} /></button>
            </div>
          ))}
          {tiers.length < 5 && (
            <button type="button" onClick={() => setTiers([...tiers, { key: newKey('tier'), minQuantity: '', unitPrice: '' }])}
              className="inline-flex items-center gap-1.5 text-xs font-bold text-brand px-3 py-1 rounded-full hover:bg-brand-soft transition-colors">
              <Plus size={13} />新增級距
            </button>
          )}
          <p className="text-[10px] sm:text-[11px] font-bold text-muted">
            同商品不同選項的件數合計；買超過最高級距時用最高級距的單價。優惠碼會再折在這個單價上。
          </p>
        </>
      )}
    </div>
  )
}

// 上架表單的區塊：標題＋一句說明，區塊之間用分隔線隔開
export function FormSection({ step, title, description, action, children }) {
  return (
    <section className="space-y-4 pt-6 first:pt-0 border-t border-edge first:border-t-0">
      <div className="flex items-start justify-between gap-3">
        <div>
          <h3 className="text-sm font-bold text-ink flex items-center gap-2">
            {step && (
              <span className="flex h-5 w-5 items-center justify-center rounded-full bg-brand-soft text-[11px] font-black text-brand">{step}</span>
            )}
            {title}
          </h3>
          {description && <p className="mt-1 text-[11px] text-muted leading-relaxed">{description}</p>}
        </div>
        {action}
      </div>
      {children}
    </section>
  )
}

export function ProductImagesField({ imageUrls, onChange, uploadImage }) {
  const fileInputRef = useRef(null)
  const [uploading, setUploading] = useState(false)
  const remaining = MAX_PRODUCT_IMAGES - imageUrls.length

  const handleFiles = async files => {
    const selected = Array.from(files).slice(0, remaining)
    if (!selected.length) return
    setUploading(true)
    try {
      const uploaded = []
      for (const file of selected) {
        const url = await uploadImage(file)
        if (url) uploaded.push(url)
      }
      onChange([...imageUrls, ...uploaded].slice(0, MAX_PRODUCT_IMAGES))
    } finally {
      setUploading(false)
    }
  }

  const move = (index, delta) => {
    const next = [...imageUrls]
    const target = index + delta
    if (target < 0 || target >= next.length) return
    ;[next[index], next[target]] = [next[target], next[index]]
    onChange(next)
  }

  return (
    <div className="p-4 sm:p-5 bg-mist border border-dashed border-edge rounded-2xl space-y-3">
      <div className="flex items-center justify-between gap-2">
        <label className="text-xs font-bold text-muted uppercase tracking-wider">
          商品照片（{imageUrls.length}/{MAX_PRODUCT_IMAGES}）
        </label>
        <span className="text-[10px] sm:text-[11px] font-bold text-muted">第一張是封面，用箭頭調整順序</span>
      </div>

      <div className="flex flex-wrap gap-2.5">
        {imageUrls.map((url, index) => (
          <div key={url} className="relative h-20 w-20 overflow-hidden rounded-xl border border-edge bg-white">
            <img src={url} alt={`商品照片 ${index + 1}`} className="h-full w-full object-cover" />
            {index === 0 && (
              <span className="absolute left-1 top-1 rounded-full bg-ink/80 px-1.5 py-0.5 text-[9px] font-bold text-white">封面</span>
            )}
            <button
              type="button"
              onClick={() => onChange(imageUrls.filter(item => item !== url))}
              className="absolute right-1 top-1 flex h-5 w-5 items-center justify-center rounded-full bg-ink/70 text-white"
              aria-label="移除照片"
            >
              <X size={12} />
            </button>
            <div className="absolute inset-x-0 bottom-0 flex justify-between bg-ink/40 px-1">
              <button type="button" disabled={index === 0} onClick={() => move(index, -1)} className="p-0.5 text-white disabled:opacity-30" aria-label="往前">
                <ArrowLeft size={12} />
              </button>
              <button type="button" disabled={index === imageUrls.length - 1} onClick={() => move(index, 1)} className="p-0.5 text-white disabled:opacity-30" aria-label="往後">
                <ArrowRight size={12} />
              </button>
            </div>
          </div>
        ))}

        {remaining > 0 && (
          <button
            type="button"
            onClick={() => fileInputRef.current?.click()}
            disabled={uploading}
            className="flex h-20 w-20 flex-col items-center justify-center gap-1 rounded-xl border-2 border-dashed border-edge bg-white text-[11px] font-bold text-muted hover:border-brand hover:text-brand disabled:opacity-50"
          >
            {uploading ? <Loader2 size={16} className="animate-spin" /> : <Upload size={16} />}
            {uploading ? '上傳中' : '上傳'}
          </button>
        )}
        <input
          type="file"
          accept="image/*"
          multiple
          ref={fileInputRef}
          className="hidden"
          onChange={event => {
            if (event.target.files?.length) handleFiles(event.target.files)
            event.target.value = ''
          }}
        />
      </div>

    </div>
  )
}

const fieldClass = 'w-full bg-white border border-edge rounded-xl px-3.5 py-2.5 text-sm outline-none focus:border-brand'

// 某一層選項：名稱＋值的清單。每個值是一個輸入框，可以直接改名或刪除，「＋新增」加一個空的輸入框
// images 有傳（第一層）時，每個值左邊多一個照片按鈕，可以從商品照片挑一張，商品頁選到這個值就跳到那張
function OptionLevel({ title, label, onLabelChange, labelPlaceholder, values, onValuesChange, valuePlaceholder, onRemoveLevel, images }) {
  const lastInputRef = useRef(null)
  const [focusNew, setFocusNew] = useState(false)
  const [pickingId, setPickingId] = useState(null)
  const canPickImage = Boolean(images?.length)
  const picking = canPickImage ? values.find(value => value.id === pickingId) : null
  const setImage = (id, imageUrl) => {
    onValuesChange(values.map(item => (item.id === id ? { ...item, imageUrl } : item)))
    setPickingId(null)
  }

  React.useEffect(() => {
    if (focusNew) {
      lastInputRef.current?.focus()
      setFocusNew(false)
    }
  }, [focusNew, values.length])

  const shownLabel = label.trim() || '選項'
  return (
    <div className="rounded-xl border border-edge bg-white p-3 sm:p-4 space-y-3">
      <div className="flex items-end gap-2">
        <label className="flex-1">
          <span className="block text-[11px] font-bold text-muted mb-1">{title}</span>
          <input
            value={label}
            onChange={event => onLabelChange(event.target.value)}
            placeholder={labelPlaceholder}
            maxLength={20}
            className={fieldClass}
          />
        </label>
        {onRemoveLevel && (
          <button
            type="button"
            onClick={onRemoveLevel}
            className="mb-0.5 rounded-full px-3 py-2 text-xs font-bold text-muted hover:bg-mist hover:text-red-600"
          >
            移除這層
          </button>
        )}
      </div>

      <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
        {values.map((value, index) => {
          const imageUrl = value.imageUrl && images?.includes(value.imageUrl) ? value.imageUrl : ''
          return (
          <div key={value.id} className="flex items-center gap-1.5">
            {canPickImage && (
              <button
                type="button"
                onClick={() => setPickingId(pickingId === value.id ? null : value.id)}
                className={cn(
                  'flex h-9 w-9 shrink-0 items-center justify-center overflow-hidden rounded-lg border bg-mist text-muted hover:border-brand hover:text-brand',
                  pickingId === value.id ? 'border-brand' : 'border-edge',
                  !imageUrl && 'border-dashed'
                )}
                aria-label={`選擇${value.text.trim() || '這個選項'}的照片`}
                title="選擇這個選項對應的照片"
              >
                {imageUrl ? <img src={imageUrl} alt="" className="h-full w-full object-cover" /> : <ImageIcon size={15} />}
              </button>
            )}
            <input
              ref={index === values.length - 1 ? lastInputRef : undefined}
              value={value.text}
              onChange={event => onValuesChange(values.map(item => (
                item.id === value.id ? { ...item, text: event.target.value } : item
              )))}
              placeholder={valuePlaceholder}
              maxLength={OPTION_NAME_MAX_LENGTH}
              className={fieldClass}
            />
            <button
              type="button"
              onClick={() => onValuesChange(values.filter(item => item.id !== value.id))}
              className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full text-muted hover:bg-mist hover:text-red-600"
              aria-label="刪除"
            >
              <X size={15} />
            </button>
          </div>
          )
        })}
      </div>

      {picking && (
        <div className="rounded-xl border border-edge bg-mist p-3 space-y-2">
          <div className="text-[11px] font-bold text-muted">
            選擇「{picking.text.trim() || '這個選項'}」的照片，商品頁選到時會跳到這張
          </div>
          <div className="flex flex-wrap gap-2">
            {images.map((url, index) => (
              <button
                key={url}
                type="button"
                onClick={() => setImage(picking.id, url)}
                className={cn(
                  'h-14 w-14 overflow-hidden rounded-lg border-2 bg-white',
                  picking.imageUrl === url ? 'border-brand' : 'border-transparent hover:border-edge'
                )}
                aria-label={`商品照片 ${index + 1}`}
              >
                <img src={url} alt="" className="h-full w-full object-cover" />
              </button>
            ))}
            <button
              type="button"
              onClick={() => setImage(picking.id, '')}
              className="h-14 rounded-lg border border-dashed border-edge bg-white px-3 text-[11px] font-bold text-muted hover:text-ink"
            >
              不指定
            </button>
          </div>
        </div>
      )}

      <button
        type="button"
        onClick={() => { onValuesChange([...values, { id: newKey('v'), text: '' }]); setFocusNew(true) }}
        className="inline-flex items-center gap-1 rounded-full border border-dashed border-edge px-3 py-1.5 text-xs font-bold text-ink hover:border-brand hover:text-brand"
      >
        <Plus size={13} />新增{shownLabel}
      </button>
    </div>
  )
}

// 多種選項時的價格開關：不同選項有不同售價（平台端再多一個成本價）；放在「價格與庫存」區塊的價格欄位下面
export function OptionPriceToggles({ form, setForm, showCost = false }) {
  const toggle = (key, label, hint) => (
    <label className="flex items-start gap-2 rounded-xl border border-edge bg-white px-3 py-2.5 cursor-pointer">
      <input
        type="checkbox"
        checked={Boolean(form[key])}
        onChange={event => setForm(prev => ({ ...prev, [key]: event.target.checked }))}
        className="mt-0.5 h-4 w-4 shrink-0 accent-[var(--color-brand,#000)]"
      />
      <span className="text-xs text-ink">
        <span className="font-bold">{label}</span>
        <span className="block text-[10px] text-muted mt-0.5">{hint}</span>
      </span>
    </label>
  )
  return (
    <div className={cn('grid gap-2', showCost && 'sm:grid-cols-2')}>
      {toggle('hasOptionPrices', '不同選項有不同售價', '勾選後可在下表填各選項售價，沒填的用上面的商品價格；優惠碼照實際售價計算。')}
      {showCost && toggle('hasOptionCosts', '不同選項有不同成本價', '勾選後可在下表填各選項成本價，沒填的用上面的收貨成本價。')}
    </div>
  )
}

// 各選項（組合）的售價、成本價、庫存、料號表格；兩層時依第一層分組
// showCost：平台端可以填成本價；廠商端有設定選項成本價時唯讀顯示
// priceEditable：平台端可以填選項售價；廠商端 false，有設定選項售價時唯讀顯示
export function OptionPriceStockTable({ form, setForm, showCost = false, priceEditable = true }) {
  const [bulkStock, setBulkStock] = useState('')
  const [bulkPrice, setBulkPrice] = useState('')
  const [bulkCost, setBulkCost] = useState('')
  const showPrice = Boolean(form.hasOptionPrices)
  const priceInput = priceEditable && showPrice
  const showCostColumn = Boolean(form.hasOptionCosts)
  const costEditable = showCost && showCostColumn
  const updateRow = (key, patch) =>
    setForm(prev => ({ ...prev, options: prev.options.map(row => (row.key === key ? { ...row, ...patch } : row)) }))
  const applyBulk = () => setForm(prev => ({
    ...prev,
    options: prev.options.map(row => ({
      ...row,
      ...(bulkStock !== '' ? { stock: bulkStock } : {}),
      ...(priceInput && bulkPrice !== '' ? { price: bulkPrice } : {}),
      ...(costEditable && bulkCost !== '' ? { costPrice: bulkCost } : {}),
    })),
  }))

  // 欄位：名稱｜售價?｜成本價?｜庫存｜料號（料號手機版不顯示）
  const middle = [showPrice && '88px', showCostColumn && '88px'].filter(Boolean)
  const mobileColumns = `minmax(0,1fr) ${[...middle, '72px'].join(' ')}`
  const desktopColumns = `minmax(0,1fr) ${[...middle, '84px', 'minmax(0,1fr)'].join(' ')}`
  const inputClass = 'min-w-0 w-full bg-white border border-edge rounded-lg px-2.5 py-1.5 text-sm outline-none focus:border-brand'
  const groups = form.hasSecondLevel
    ? (form.optionValues1 || []).filter(value => value.text.trim()).map(value => ({
      title: value.text.trim(),
      rows: form.options.filter(row => row.v1Id === value.id),
    }))
    : [{ title: '', rows: form.options }]

  // 手機版、電腦版欄位不同（手機版不顯示料號），各畫一列；用一般函式而不是元件，輸入時才不會失去焦點
  const renderRow = (key, className, cells) => (
    <React.Fragment key={key}>
      <div className={cn('grid gap-2 items-center sm:hidden', className)} style={{ gridTemplateColumns: mobileColumns }}>{cells(false)}</div>
      <div className={cn('hidden sm:grid gap-2 items-center', className)} style={{ gridTemplateColumns: desktopColumns }}>{cells(true)}</div>
    </React.Fragment>
  )

  if (!form.options.length) {
    return (
      <p className="rounded-xl border border-dashed border-edge bg-white px-4 py-6 text-center text-xs text-muted">
        在「商品規格」填好選項後，這裡會列出每個{form.hasSecondLevel ? '組合' : '選項'}讓你填庫存{priceInput ? '與售價' : ''}。
      </p>
    )
  }

  return (
    <div className="rounded-xl border border-edge bg-white overflow-hidden">
      {/* 一次套用到全部 */}
      <div className="flex flex-wrap items-center gap-2 px-3 sm:px-4 py-3 bg-mist border-b border-edge text-xs text-muted">
        <span className="font-bold">一次套用：</span>
        {priceInput && (
          <input type="number" min="1" value={bulkPrice} onChange={event => setBulkPrice(event.target.value)} placeholder="售價" className={`!w-24 ${inputClass}`} />
        )}
        {costEditable && (
          <input type="number" min="0" value={bulkCost} onChange={event => setBulkCost(event.target.value)} placeholder="成本價" className={`!w-24 ${inputClass}`} />
        )}
        <input type="number" min="0" value={bulkStock} onChange={event => setBulkStock(event.target.value)} placeholder="庫存" className={`!w-24 ${inputClass}`} />
        <button
          type="button"
          disabled={bulkStock === '' && (!priceInput || bulkPrice === '') && (!costEditable || bulkCost === '')}
          onClick={applyBulk}
          className="rounded-full border border-edge bg-white px-3 py-1.5 font-bold text-ink hover:border-brand disabled:opacity-50"
        >
          套用到全部
        </button>
      </div>

      <div className="px-3 sm:px-4 py-3 space-y-3">
        {renderRow('header', 'text-[10px] font-bold text-muted', desktop => (
          <>
            <span>{form.hasSecondLevel ? form.optionLabel2.trim() || '第二層' : form.optionLabel.trim() || '選項'}</span>
            {showPrice && <span>售價</span>}
            {showCostColumn && <span>成本價</span>}
            <span>庫存 *</span>
            {desktop && <span>廠商料號（選填）</span>}
          </>
        ))}

        {groups.map(group => (
          <div key={group.title || 'all'} className="space-y-1.5">
            {group.title && <div className="text-xs font-black text-ink pt-1">{group.title}</div>}
            {group.rows.map(row => (
              renderRow(row.key, group.title ? 'pl-3 border-l-2 border-edge' : '', desktop => (
                  <>
                    <span className="min-w-0 truncate text-sm text-ink">{form.hasSecondLevel ? row.value2 : row.value1}</span>
                    {showPrice && (priceInput ? (
                      <input type="number" min="1" value={row.price} onChange={event => updateRow(row.key, { price: event.target.value })} placeholder="同商品" className={inputClass} />
                    ) : (
                      <span className="text-sm text-muted">{row.price !== '' ? `$${Number(row.price)}` : '同商品'}</span>
                    ))}
                    {showCostColumn && (costEditable ? (
                      <input type="number" min="0" value={row.costPrice} onChange={event => updateRow(row.key, { costPrice: event.target.value })} placeholder="同商品" className={inputClass} />
                    ) : (
                      <span className="text-sm text-muted">{row.costPrice !== '' ? `$${Number(row.costPrice)}` : '同商品'}</span>
                    ))}
                    <input type="number" min="0" value={row.stock} onChange={event => updateRow(row.key, { stock: event.target.value })} placeholder="庫存" className={inputClass} />
                    {desktop && (
                      <input value={row.vendorSku} onChange={event => updateRow(row.key, { vendorSku: event.target.value })} placeholder="ERP 料號" className={inputClass} />
                    )}
                  </>
              ))
            ))}
          </div>
        ))}
      </div>

      <div className="flex items-center justify-between gap-2 px-3 sm:px-4 py-2.5 border-t border-edge text-[11px] font-bold text-muted">
        <span className={cn(form.options.length > MAX_PRODUCT_OPTIONS && 'text-red-600')}>
          共 {form.options.length} 種{form.hasSecondLevel ? '組合' : '選項'}（最多 {MAX_PRODUCT_OPTIONS}）
        </span>
        <span>庫存合計 {optionsStockTotal(form.options)}</span>
      </div>
    </div>
  )
}

// 商品規格：先選「單一規格」或「多種選項」；多種選項時設定第一層、（可加）第二層的值
export function ProductSpecField({ form, setForm }) {
  // 改了任何一層的值或第二層開關，就重新產生組合列（已填的資料依值的 id 保留）
  const updateValues = patch => setForm(prev => {
    const next = { ...prev, ...patch }
    return {
      ...next,
      options: buildRows(next.optionValues1 || [], next.optionValues2 || [], next.hasSecondLevel, prev.options || []),
    }
  })
  const choose = hasOptions => setForm(prev => ({
    ...prev,
    hasOptions,
    // 第一次選多種選項時先放一個空的值，直接打字就好
    optionValues1: hasOptions && !(prev.optionValues1 || []).length ? [{ id: newKey('v'), text: '' }] : prev.optionValues1,
  }))

  const choiceClass = active => cn(
    'flex-1 rounded-xl border px-4 py-3 text-left transition-colors',
    active ? 'border-brand bg-brand-soft' : 'border-edge bg-white hover:border-brand/40'
  )
  return (
    <div className="space-y-3">
      <div className="flex flex-col sm:flex-row gap-2.5">
        <button type="button" onClick={() => choose(false)} className={choiceClass(!form.hasOptions)}>
          <div className={cn('text-sm font-bold', !form.hasOptions ? 'text-brand' : 'text-ink')}>單一規格</div>
          <div className="text-[11px] text-muted mt-0.5">只有一種款式，直接填價格與庫存</div>
        </button>
        <button type="button" onClick={() => choose(true)} className={choiceClass(form.hasOptions)}>
          <div className={cn('text-sm font-bold', form.hasOptions ? 'text-brand' : 'text-ink')}>多種選項</div>
          <div className="text-[11px] text-muted mt-0.5">有不同顏色、尺寸等，每種各自記庫存</div>
        </button>
      </div>

      {form.hasOptions && (
        <>
          <OptionLevel
            title="選項名稱"
            label={form.optionLabel}
            onLabelChange={value => setForm(prev => ({ ...prev, optionLabel: value }))}
            labelPlaceholder="例如：顏色"
            values={form.optionValues1 || []}
            onValuesChange={next => updateValues({ optionValues1: next })}
            valuePlaceholder="例如：粉色"
            images={form.imageUrls}
          />
          {(form.imageUrls || []).length > 0 && (
            <p className="text-[10px] sm:text-[11px] font-bold text-muted">
              點{form.optionLabel.trim() || '選項'}左邊的方框可以指定對應的商品照片（選填），消費者選到時商品頁會跳到那張照片。
            </p>
          )}

          {form.hasSecondLevel ? (
            <OptionLevel
              title="第二層選項名稱"
              label={form.optionLabel2}
              onLabelChange={value => setForm(prev => ({ ...prev, optionLabel2: value }))}
              labelPlaceholder="例如：尺寸"
              values={form.optionValues2 || []}
              onValuesChange={next => updateValues({ optionValues2: next })}
              valuePlaceholder="例如：M"
              onRemoveLevel={() => updateValues({ hasSecondLevel: false, optionLabel2: '', optionValues2: [] })}
            />
          ) : (
            <button
              type="button"
              onClick={() => updateValues({
                hasSecondLevel: true,
                optionValues2: (form.optionValues2 || []).length ? form.optionValues2 : [{ id: newKey('v'), text: '' }],
              })}
              className="inline-flex items-center gap-1 rounded-full border border-edge bg-white px-3 py-1.5 text-xs font-bold text-ink hover:border-brand"
            >
              <Plus size={13} />加入第二層選項（例如尺寸）
            </button>
          )}
        </>
      )}
    </div>
  )
}
