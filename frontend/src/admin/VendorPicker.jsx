import React, { useEffect, useRef, useState } from 'react'
import { Check, ChevronDown, Store } from 'lucide-react'

// ─── 廠商選擇器：admin 沒有「自己是哪個廠商」的概念，必須明選要代操哪一家 ──────────────
// 商品管理、活動管理共用。可搜尋的下拉選單：平常顯示目前選的廠商，點開後直接打字篩選
// （比對公司名稱、廠商編號），點選或用 ↑↓ + Enter 選定，Esc 或點外面關閉。
const matches = (vendor, keyword) =>
  [vendor.Company_name, vendor.Vendor_id].some(text => String(text || '').toLowerCase().includes(keyword))

export default function VendorPicker({ vendors, loading, value, onChange }) {
  const [open, setOpen] = useState(false)
  const [keyword, setKeyword] = useState('')
  const [highlight, setHighlight] = useState(0)
  const rootRef = useRef(null)
  const inputRef = useRef(null)
  const listRef = useRef(null)

  const selected = vendors.find(v => String(v.Vendor_id) === String(value))
  const normalized = keyword.trim().toLowerCase()
  const options = normalized ? vendors.filter(v => matches(v, normalized)) : vendors
  const disabled = loading || vendors.length === 0

  // 點選單外面就關閉
  useEffect(() => {
    if (!open) return undefined
    const handleClick = (event) => {
      if (!rootRef.current?.contains(event.target)) close()
    }
    document.addEventListener('mousedown', handleClick)
    return () => document.removeEventListener('mousedown', handleClick)
  }, [open])

  // 用鍵盤移動時，讓反白的那一項保持在可見範圍
  useEffect(() => {
    if (!open) return
    listRef.current?.children[highlight]?.scrollIntoView({ block: 'nearest' })
  }, [highlight, open])

  const openMenu = () => {
    if (disabled) return
    setOpen(true)
    setKeyword('')
    // 打開時先反白目前選的廠商
    setHighlight(Math.max(0, vendors.findIndex(v => String(v.Vendor_id) === String(value))))
  }

  function close() {
    setOpen(false)
    setKeyword('')
  }

  const choose = (vendor) => {
    if (!vendor) return
    if (String(vendor.Vendor_id) !== String(value)) onChange(vendor.Vendor_id)
    close()
    inputRef.current?.blur()
  }

  const handleKeyDown = (event) => {
    if (!open && (event.key === 'ArrowDown' || event.key === 'Enter')) {
      event.preventDefault()
      openMenu()
      return
    }
    if (!open) return
    if (event.key === 'ArrowDown') {
      event.preventDefault()
      setHighlight(h => Math.min(h + 1, options.length - 1))
    } else if (event.key === 'ArrowUp') {
      event.preventDefault()
      setHighlight(h => Math.max(h - 1, 0))
    } else if (event.key === 'Enter') {
      // 中文輸入法選字時按的 Enter 不算
      if (event.nativeEvent.isComposing || event.keyCode === 229) return
      event.preventDefault()
      choose(options[highlight])
    } else if (event.key === 'Escape') {
      event.preventDefault()
      close()
      inputRef.current?.blur()
    }
  }

  const placeholder = loading
    ? '載入廠商清單中...'
    : vendors.length === 0
    ? '目前沒有已通過確認的廠商'
    : '選擇或搜尋廠商'

  return (
    <div ref={rootRef} className="relative w-full sm:w-72">
      <div
        className={`flex items-center gap-2 sm:gap-3 bg-white border rounded-full px-4 sm:px-5 py-2 sm:py-2.5 shadow-sm transition-colors ${
          open ? 'border-brand ring-2 ring-brand/10' : 'border-edge'
        } ${disabled ? 'opacity-60' : 'cursor-text'}`}
        onClick={() => {
          if (!open) openMenu()
          inputRef.current?.focus()
        }}
      >
        <Store size={16} className="text-muted shrink-0" />
        <input
          ref={inputRef}
          type="text"
          role="combobox"
          aria-expanded={open}
          aria-autocomplete="list"
          disabled={disabled}
          // 關閉時顯示目前選的廠商；打開後清空讓人直接打字搜尋，原本的名稱留在提示文字
          value={open ? keyword : selected?.Company_name || ''}
          placeholder={open && selected ? selected.Company_name : placeholder}
          onFocus={() => { if (!open) openMenu() }}
          onChange={e => {
            setKeyword(e.target.value)
            setHighlight(0)
            if (!open) setOpen(true)
          }}
          onKeyDown={handleKeyDown}
          className="flex-1 min-w-0 bg-transparent text-sm font-bold text-ink placeholder:text-muted/70 placeholder:font-medium outline-none disabled:cursor-not-allowed"
        />
        <ChevronDown size={16} className={`text-muted shrink-0 transition-transform ${open ? 'rotate-180' : ''}`} />
      </div>

      {open && (
        <ul
          ref={listRef}
          role="listbox"
          className="absolute z-30 mt-2 w-full max-h-72 overflow-y-auto bg-white border border-edge rounded-2xl shadow-lg py-1.5"
        >
          {options.length === 0 ? (
            <li className="px-4 py-3 text-xs font-bold text-muted">找不到符合「{keyword.trim()}」的廠商</li>
          ) : (
            options.map((vendor, index) => {
              const isSelected = String(vendor.Vendor_id) === String(value)
              return (
                <li
                  key={vendor.Vendor_id}
                  role="option"
                  aria-selected={isSelected}
                  // mousedown 先於 input 失焦，避免點擊前選單就被關掉
                  onMouseDown={e => { e.preventDefault(); choose(vendor) }}
                  onMouseEnter={() => setHighlight(index)}
                  className={`flex items-center justify-between gap-3 px-4 py-2.5 cursor-pointer text-sm ${
                    index === highlight ? 'bg-brand-soft' : ''
                  }`}
                >
                  <span className="min-w-0">
                    <span className={`block truncate font-bold ${isSelected ? 'text-brand' : 'text-ink'}`}>
                      {vendor.Company_name}
                    </span>
                    <span className="block text-[10px] text-muted">{vendor.Vendor_id}</span>
                  </span>
                  {isSelected && <Check size={15} className="text-brand shrink-0" />}
                </li>
              )
            })
          )}
        </ul>
      )}
    </div>
  )
}
