import React, { useRef, useState } from 'react'
import { ArrowLeft, ArrowRight, Loader2, Plus, Trash2, Upload, X } from 'lucide-react'
import { cn } from '../lib/utils'

// ======================================================
// 商品上架共用：多張照片與商品選項（廠商商品庫、平台商品庫都用這裡）
// 後端規則見 backend/api/product_options.py：照片最多 9 張、第一張是封面；
// 選項（例如顏色）各自記庫存，商品庫存 = 選項加總，價格共用。
// ======================================================

export const MAX_PRODUCT_IMAGES = 9
export const MAX_PRODUCT_OPTIONS = 20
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
  name: option.name,
  stock: String(option.stock ?? ''),
  vendorSku: option.vendor_sku || '',
}))

export const optionsStockTotal = options =>
  options.reduce((sum, option) => sum + (Number(option.stock) || 0), 0)

// 回傳錯誤訊息；沒問題回傳空字串
export function validateOptions(form) {
  if (!form.hasOptions) return ''
  if (!form.optionLabel.trim()) return '請填寫選項名稱，例如「顏色」'
  if (!form.options.length) return '請至少新增一個選項，或關閉「此商品有多種選項」'
  const names = new Set()
  for (const option of form.options) {
    const name = option.name.trim()
    if (!name) return '每個選項都要填名稱'
    if (ECPAY_FORBIDDEN.test(name)) return `選項「${name}」不可包含特殊符號`
    if (names.has(name)) return `選項「${name}」重複了`
    names.add(name)
    if (option.stock === '' || Number(option.stock) < 0 || !Number.isInteger(Number(option.stock))) {
      return `選項「${name}」的庫存要填 0 以上的整數`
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
    options: form.hasOptions
      ? form.options.map(option => ({
        option_id: option.optionId || null,
        name: option.name.trim(),
        stock: Number(option.stock),
        vendor_sku: option.vendorSku.trim(),
      }))
      : [],
  }
}

export function ProductImagesField({ imageUrls, onChange, uploadImage }) {
  const fileInputRef = useRef(null)
  const [uploading, setUploading] = useState(false)
  const [urlInput, setUrlInput] = useState('')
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

  const addUrl = () => {
    const url = urlInput.trim()
    if (!url || imageUrls.includes(url) || remaining <= 0) return
    onChange([...imageUrls, url])
    setUrlInput('')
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

      {remaining > 0 && (
        <div className="flex gap-2">
          <input
            value={urlInput}
            onChange={event => setUrlInput(event.target.value)}
            onKeyDown={event => { if (event.key === 'Enter') { event.preventDefault(); addUrl() } }}
            placeholder="或貼上圖片網址 https://..."
            className="flex-1 min-w-0 bg-white border border-edge rounded-xl px-3 py-2 text-sm outline-none focus:border-brand"
          />
          <button type="button" onClick={addUrl} className="shrink-0 rounded-xl border border-edge bg-white px-3 text-xs font-bold text-ink hover:border-brand">
            加入
          </button>
        </div>
      )}
    </div>
  )
}

export function ProductOptionsField({ form, setForm }) {
  const update = patch => setForm(prev => ({ ...prev, ...patch }))
  const updateOption = (key, patch) =>
    update({ options: form.options.map(option => (option.key === key ? { ...option, ...patch } : option)) })

  return (
    <div className="p-4 sm:p-5 bg-mist border border-edge rounded-2xl space-y-3">
      <label className="flex items-center gap-2 text-sm font-bold text-ink cursor-pointer">
        <input
          type="checkbox"
          checked={form.hasOptions}
          onChange={event => update({
            hasOptions: event.target.checked,
            options: event.target.checked && !form.options.length
              ? [{ key: newOptionKey(), optionId: null, name: '', stock: '', vendorSku: '' }]
              : form.options,
          })}
          className="h-4 w-4 accent-[var(--color-brand,#000)]"
        />
        此商品有多種選項（選填，例如顏色、尺寸）
      </label>

      {form.hasOptions && (
        <>
          <p className="text-[10px] sm:text-[11px] font-bold text-muted">
            每個選項各自記庫存，商品庫存會自動加總；價格所有選項共用。消費者下單時一定要選一個選項。
          </p>
          <div className="flex flex-col gap-1.5">
            <label className="text-xs font-bold text-muted uppercase tracking-wider">選項名稱 *</label>
            <input
              value={form.optionLabel}
              onChange={event => update({ optionLabel: event.target.value })}
              placeholder="例如：顏色"
              maxLength={20}
              className="w-full bg-white border border-edge rounded-xl px-4 py-2.5 text-sm outline-none focus:border-brand"
            />
          </div>

          <div className="space-y-2">
            <div className="hidden sm:grid grid-cols-[1fr_90px_1fr_32px] gap-2 text-[10px] font-bold text-muted uppercase tracking-wider">
              <span>選項 *</span><span>庫存 *</span><span>廠商料號（選填）</span><span />
            </div>
            {form.options.map(option => (
              <div key={option.key} className="grid grid-cols-[1fr_80px_32px] sm:grid-cols-[1fr_90px_1fr_32px] gap-2 items-center">
                <input
                  value={option.name}
                  onChange={event => updateOption(option.key, { name: event.target.value })}
                  placeholder="例如：粉色"
                  maxLength={30}
                  className="min-w-0 bg-white border border-edge rounded-xl px-3 py-2 text-sm outline-none focus:border-brand"
                />
                <input
                  type="number"
                  min="0"
                  value={option.stock}
                  onChange={event => updateOption(option.key, { stock: event.target.value })}
                  placeholder="庫存"
                  className="min-w-0 bg-white border border-edge rounded-xl px-3 py-2 text-sm outline-none focus:border-brand"
                />
                <input
                  value={option.vendorSku}
                  onChange={event => updateOption(option.key, { vendorSku: event.target.value })}
                  placeholder="ERP 料號"
                  className="hidden sm:block min-w-0 bg-white border border-edge rounded-xl px-3 py-2 text-sm outline-none focus:border-brand"
                />
                <button
                  type="button"
                  onClick={() => update({ options: form.options.filter(item => item.key !== option.key) })}
                  className="flex h-8 w-8 items-center justify-center rounded-full text-muted hover:bg-white hover:text-red-600"
                  aria-label="刪除選項"
                >
                  <Trash2 size={14} />
                </button>
              </div>
            ))}
          </div>

          <div className="flex items-center justify-between gap-2">
            <button
              type="button"
              disabled={form.options.length >= MAX_PRODUCT_OPTIONS}
              onClick={() => update({
                options: [...form.options, { key: newOptionKey(), optionId: null, name: '', stock: '', vendorSku: '' }],
              })}
              className={cn(
                'inline-flex items-center gap-1 rounded-full border border-edge bg-white px-3 py-1.5 text-xs font-bold text-ink hover:border-brand',
                'disabled:opacity-50'
              )}
            >
              <Plus size={12} />新增選項
            </button>
            <span className="text-xs font-bold text-muted">庫存合計 {optionsStockTotal(form.options)}</span>
          </div>
        </>
      )}
    </div>
  )
}
