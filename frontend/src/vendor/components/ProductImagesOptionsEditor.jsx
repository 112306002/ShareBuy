import React, { useRef, useState } from 'react'
import { ArrowLeft, ArrowRight, Loader2, Plus, Upload, X } from 'lucide-react'
import { cn } from '../lib/utils'

// ======================================================
// 商品上架共用：多張照片與商品選項（廠商商品庫、平台商品庫都用這裡）
// 後端規則見 backend/api/product_options.py：照片最多 9 張、第一張是封面；
// 選項最多兩層（例如顏色 × 尺寸），每種組合各自記庫存與料號，商品庫存 = 組合加總。
// 售價預設所有選項共用；勾「不同選項有不同售價」才出現售價欄，沒填的選項用商品售價。成本價一律看商品。
// 表單裡記兩層各自的值（optionValues1／optionValues2），組合列（options）依兩層的值自動產生，
// 改值時已經填過的組合會保留庫存與料號。
// ======================================================

export const MAX_PRODUCT_IMAGES = 9
// 兩層時是組合數
export const MAX_PRODUCT_OPTIONS = 60
const OPTION_NAME_MAX_LENGTH = 30
const SEPARATOR = ' / '
const ECPAY_FORBIDDEN = /[\^'`!@#%&*+\\"<>|_[\]]/

let optionKeySeed = 0
const newOptionKey = () => `new-${optionKeySeed++}`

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
  stock: String(option.stock ?? ''),
  vendorSku: option.vendor_sku || '',
}))

const uniqueInOrder = values => [...new Set(values.filter(Boolean))]

// 編輯商品時的選項表單欄位（product 是頁面整理過的 { optionLabel, optionLabel2, options }）
export const optionFormFromProduct = product => {
  const options = product?.options || []
  const hasSecondLevel = Boolean(product?.optionLabel2)
  return {
    hasOptions: Boolean(product?.optionLabel && options.length),
    optionLabel: product?.optionLabel || '',
    optionLabel2: product?.optionLabel2 || '',
    hasSecondLevel,
    hasOptionPrices: options.some(option => option.price !== ''),
    optionValues1: uniqueInOrder(options.map(option => option.value1)),
    optionValues2: hasSecondLevel ? uniqueInOrder(options.map(option => option.value2)) : [],
    options,
  }
}

export const comboName = (value1, value2) => (value2 ? `${value1}${SEPARATOR}${value2}` : value1)

// 依兩層的值重新產生組合列；已經有的組合保留 option_id、庫存、料號
const buildRows = (values1, values2, hasSecondLevel, previousRows) => {
  const previous = new Map(previousRows.map(row => [comboName(row.value1, hasSecondLevel ? row.value2 : ''), row]))
  const rows = []
  values1.forEach(value1 => {
    const seconds = hasSecondLevel ? values2 : ['']
    seconds.forEach(value2 => {
      const existing = previous.get(comboName(value1, value2))
      rows.push(existing
        ? { ...existing, value1, value2 }
        : { key: newOptionKey(), optionId: null, value1, value2, price: '', stock: '', vendorSku: '' })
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

// 回傳錯誤訊息；沒問題回傳空字串
export function validateOptions(form) {
  if (!form.hasOptions) return ''
  if (!form.optionLabel.trim()) return '請填寫選項名稱，例如「顏色」'
  if (!(form.optionValues1 || []).length) return `請至少新增一個${form.optionLabel.trim()}，或關閉「此商品有多種選項」`
  if (form.hasSecondLevel) {
    if (!form.optionLabel2.trim()) return '請填寫第二層選項名稱，例如「尺寸」'
    if (form.optionLabel2.trim() === form.optionLabel.trim()) return '兩層選項的名稱不能一樣'
    if (!(form.optionValues2 || []).length) return `請至少新增一個${form.optionLabel2.trim()}，或取消第二層選項`
  }
  for (const value of [...(form.optionValues1 || []), ...(form.hasSecondLevel ? form.optionValues2 || [] : [])]) {
    const error = checkValue(value)
    if (error) return error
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
  }
  return ''
}

// 送給後端的照片與選項欄位
export function imagesOptionsPayload(form) {
  return {
    image_urls: form.imageUrls,
    image_url: form.imageUrls[0] || '',
    option_label: form.hasOptions ? form.optionLabel.trim() : '',
    option_label2: form.hasOptions && form.hasSecondLevel ? form.optionLabel2.trim() : '',
    options: form.hasOptions
      ? form.options.map(option => ({
        option_id: option.optionId || null,
        value1: option.value1,
        value2: form.hasSecondLevel ? option.value2 : null,
        // 沒勾「不同選項有不同售價」或沒填，就用商品售價
        price: form.hasOptionPrices && option.price !== '' ? Number(option.price) : null,
        stock: Number(option.stock),
        vendor_sku: option.vendorSku.trim(),
      }))
      : [],
  }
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

// 某一層選項的值：標籤列表，可以刪除、輸入後按 Enter 或「新增」加入
function OptionValuesInput({ values, onChange, placeholder }) {
  const [draft, setDraft] = useState('')
  const [error, setError] = useState('')

  const add = () => {
    const value = draft.trim()
    if (!value) return
    if (values.includes(value)) return setError(`「${value}」已經有了`)
    const message = checkValue(value)
    if (message) return setError(message)
    onChange([...values, value])
    setDraft('')
    setError('')
  }

  return (
    <div className="space-y-1.5">
      <div className="flex flex-wrap gap-1.5">
        {values.map(value => (
          <span key={value} className="inline-flex items-center gap-1 rounded-full border border-edge bg-white pl-3 pr-1 py-1 text-xs font-bold text-ink">
            {value}
            <button
              type="button"
              onClick={() => onChange(values.filter(item => item !== value))}
              className="flex h-5 w-5 items-center justify-center rounded-full text-muted hover:bg-mist hover:text-red-600"
              aria-label={`移除 ${value}`}
            >
              <X size={12} />
            </button>
          </span>
        ))}
        <div className="flex items-center gap-1">
          <input
            value={draft}
            onChange={event => { setDraft(event.target.value); setError('') }}
            onKeyDown={event => {
              if (event.key === 'Enter' && !event.nativeEvent.isComposing && event.keyCode !== 229) {
                event.preventDefault()
                add()
              }
            }}
            placeholder={placeholder}
            maxLength={OPTION_NAME_MAX_LENGTH}
            className="w-28 bg-white border border-edge rounded-full px-3 py-1 text-xs outline-none focus:border-brand"
          />
          <button
            type="button"
            onClick={add}
            className="inline-flex items-center gap-0.5 rounded-full border border-edge bg-white px-2.5 py-1 text-xs font-bold text-ink hover:border-brand"
          >
            <Plus size={12} />新增
          </button>
        </div>
      </div>
      {error && <p className="text-[10px] font-bold text-red-600">{error}</p>}
    </div>
  )
}

export function ProductOptionsField({ form, setForm }) {
  const [bulkStock, setBulkStock] = useState('')
  const values1 = form.optionValues1 || []
  const values2 = form.optionValues2 || []

  // 改了任何一層的值或第二層開關，就重新產生組合列
  const updateValues = patch => setForm(prev => {
    const next = { ...prev, ...patch }
    return {
      ...next,
      options: buildRows(next.optionValues1 || [], next.optionValues2 || [], next.hasSecondLevel, prev.options || []),
    }
  })
  const updateRow = (key, patch) =>
    setForm(prev => ({ ...prev, options: prev.options.map(row => (row.key === key ? { ...row, ...patch } : row)) }))

  const labelInputClass = 'w-full bg-white border border-edge rounded-xl px-4 py-2.5 text-sm outline-none focus:border-brand'

  return (
    <div className="p-4 sm:p-5 bg-mist border border-edge rounded-2xl space-y-4">
      <label className="flex items-center gap-2 text-sm font-bold text-ink cursor-pointer">
        <input
          type="checkbox"
          checked={form.hasOptions}
          onChange={event => setForm(prev => ({ ...prev, hasOptions: event.target.checked }))}
          className="h-4 w-4 accent-[var(--color-brand,#000)]"
        />
        此商品有多種選項（選填，例如顏色、尺寸）
      </label>

      {form.hasOptions && (
        <>
          <p className="text-[10px] sm:text-[11px] font-bold text-muted">
            最多兩層選項（例如顏色 × 尺寸），每種組合各自記庫存，商品庫存會自動加總；價格所有組合共用。消費者下單時要選好每一層。
          </p>

          {/* 第一層 */}
          <div className="space-y-2">
            <label className="block text-xs font-bold text-muted uppercase tracking-wider">選項名稱 *</label>
            <input
              value={form.optionLabel}
              onChange={event => setForm(prev => ({ ...prev, optionLabel: event.target.value }))}
              placeholder="例如：顏色"
              maxLength={20}
              className={labelInputClass}
            />
            <OptionValuesInput
              values={values1}
              onChange={next => updateValues({ optionValues1: next })}
              placeholder={form.optionLabel.trim() ? `新增${form.optionLabel.trim()}` : '例如：粉色'}
            />
          </div>

          {/* 第二層 */}
          <label className="flex items-center gap-2 text-xs font-bold text-ink cursor-pointer">
            <input
              type="checkbox"
              checked={Boolean(form.hasSecondLevel)}
              onChange={event => updateValues({ hasSecondLevel: event.target.checked })}
              className="h-4 w-4 accent-[var(--color-brand,#000)]"
            />
            加入第二層選項（例如尺寸）
          </label>
          {form.hasSecondLevel && (
            <div className="space-y-2">
              <label className="block text-xs font-bold text-muted uppercase tracking-wider">第二層選項名稱 *</label>
              <input
                value={form.optionLabel2}
                onChange={event => setForm(prev => ({ ...prev, optionLabel2: event.target.value }))}
                placeholder="例如：尺寸"
                maxLength={20}
                className={labelInputClass}
              />
              <OptionValuesInput
                values={values2}
                onChange={next => updateValues({ optionValues2: next })}
                placeholder={form.optionLabel2.trim() ? `新增${form.optionLabel2.trim()}` : '例如：M'}
              />
            </div>
          )}

          {/* 組合的庫存與料號 */}
          {form.options.length > 0 && (
            <div className="space-y-2">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="text-xs font-bold text-muted uppercase tracking-wider">
                  {form.hasSecondLevel ? '各組合庫存' : '各選項庫存'}
                </span>
                <div className="flex items-center gap-1.5">
                  <input
                    type="number"
                    min="0"
                    value={bulkStock}
                    onChange={event => setBulkStock(event.target.value)}
                    placeholder="庫存"
                    className="w-20 bg-white border border-edge rounded-full px-3 py-1 text-xs outline-none focus:border-brand"
                  />
                  <button
                    type="button"
                    disabled={bulkStock === ''}
                    onClick={() => setForm(prev => ({ ...prev, options: prev.options.map(row => ({ ...row, stock: bulkStock })) }))}
                    className="rounded-full border border-edge bg-white px-2.5 py-1 text-xs font-bold text-ink hover:border-brand disabled:opacity-50"
                  >
                    全部套用
                  </button>
                </div>
              </div>
              <label className="flex items-center gap-2 text-xs font-bold text-ink cursor-pointer">
                <input
                  type="checkbox"
                  checked={Boolean(form.hasOptionPrices)}
                  onChange={event => setForm(prev => ({ ...prev, hasOptionPrices: event.target.checked }))}
                  className="h-4 w-4 accent-[var(--color-brand,#000)]"
                />
                不同選項有不同售價
                <span className="font-medium text-muted">（沒填的用商品售價；優惠碼照售價計算，成本價用商品的）</span>
              </label>
              <div className={cn(
                'hidden sm:grid gap-2 text-[10px] font-bold text-muted uppercase tracking-wider',
                form.hasOptionPrices ? 'grid-cols-[1fr_90px_90px_1fr]' : 'grid-cols-[1fr_90px_1fr]'
              )}>
                <span>{form.hasSecondLevel ? '組合' : '選項'}</span>
                {form.hasOptionPrices && <span>售價（選填）</span>}
                <span>庫存 *</span><span>廠商料號（選填）</span>
              </div>
              {form.options.map(row => (
                <div
                  key={row.key}
                  className={cn(
                    'grid gap-2 items-center',
                    form.hasOptionPrices
                      ? 'grid-cols-[1fr_80px_70px] sm:grid-cols-[1fr_90px_90px_1fr]'
                      : 'grid-cols-[1fr_80px] sm:grid-cols-[1fr_90px_1fr]'
                  )}
                >
                  <span className="min-w-0 truncate text-sm font-bold text-ink">
                    {comboName(row.value1, form.hasSecondLevel ? row.value2 : '')}
                  </span>
                  {form.hasOptionPrices && (
                    <input
                      type="number"
                      min="1"
                      value={row.price}
                      onChange={event => updateRow(row.key, { price: event.target.value })}
                      placeholder="同商品"
                      className="min-w-0 bg-white border border-edge rounded-xl px-3 py-2 text-sm outline-none focus:border-brand"
                    />
                  )}
                  <input
                    type="number"
                    min="0"
                    value={row.stock}
                    onChange={event => updateRow(row.key, { stock: event.target.value })}
                    placeholder="庫存"
                    className="min-w-0 bg-white border border-edge rounded-xl px-3 py-2 text-sm outline-none focus:border-brand"
                  />
                  <input
                    value={row.vendorSku}
                    onChange={event => updateRow(row.key, { vendorSku: event.target.value })}
                    placeholder="ERP 料號"
                    className="hidden sm:block min-w-0 bg-white border border-edge rounded-xl px-3 py-2 text-sm outline-none focus:border-brand"
                  />
                </div>
              ))}
            </div>
          )}

          <div className="flex items-center justify-between gap-2 text-xs font-bold text-muted">
            <span className={cn(form.options.length > MAX_PRODUCT_OPTIONS && 'text-red-600')}>
              {form.hasSecondLevel ? '組合' : '選項'} {form.options.length} / {MAX_PRODUCT_OPTIONS}
            </span>
            <span>庫存合計 {optionsStockTotal(form.options)}</span>
          </div>
        </>
      )}
    </div>
  )
}
