import React, { useState } from 'react'
import { Search, Store } from 'lucide-react'

// ─── 廠商選擇器：admin 沒有「自己是哪個廠商」的概念，必須明選要代操哪一家 ──────────────
// 商品管理、活動管理共用。廠商多的時候用左邊的小搜尋框篩選下拉選單（比對公司名稱、廠商編號）。
export default function VendorPicker({ vendors, loading, value, onChange }) {
  const [keyword, setKeyword] = useState('')
  const normalized = keyword.trim().toLowerCase()
  const matched = normalized
    ? vendors.filter(v =>
        [v.Company_name, v.Vendor_id].some(text => String(text || '').toLowerCase().includes(normalized))
      )
    : vendors
  // 目前選的廠商就算不符合搜尋也留在選單裡，選單才不會顯示成別家
  const selected = vendors.find(v => String(v.Vendor_id) === String(value))
  const options = selected && !matched.includes(selected) ? [selected, ...matched] : matched

  const handleKeywordChange = (next) => {
    setKeyword(next)
    const nextNormalized = next.trim().toLowerCase()
    if (!nextNormalized) return
    // 只剩一家符合時直接幫忙選起來
    const hits = vendors.filter(v =>
      [v.Company_name, v.Vendor_id].some(text => String(text || '').toLowerCase().includes(nextNormalized))
    )
    if (hits.length === 1 && String(hits[0].Vendor_id) !== String(value)) onChange(hits[0].Vendor_id)
  }

  return (
    <div className="flex flex-col sm:flex-row items-stretch sm:items-center gap-2 w-full sm:w-auto">
      <div className="relative sm:w-40">
        <Search size={14} className="absolute left-3 top-1/2 -translate-y-1/2 text-muted" />
        <input
          type="search"
          value={keyword}
          onChange={e => handleKeywordChange(e.target.value)}
          disabled={loading || vendors.length === 0}
          placeholder="搜尋廠商"
          className="w-full pl-8 pr-3 py-2 bg-white border border-edge rounded-full text-xs outline-none focus:border-brand shadow-sm disabled:opacity-50"
        />
      </div>
      <div className="flex items-center gap-2 sm:gap-3 bg-white border border-edge rounded-full px-4 sm:px-5 py-2 sm:py-2.5 shadow-sm">
        <Store size={16} className="text-muted shrink-0" />
        <select
          value={value}
          onChange={e => onChange(e.target.value)}
          disabled={loading || vendors.length === 0}
          className="bg-transparent text-sm font-bold text-ink outline-none w-full sm:w-56"
        >
          {loading && <option value="">載入廠商清單中...</option>}
          {!loading && vendors.length === 0 && <option value="">目前沒有已通過確認的廠商</option>}
          {!loading && vendors.length > 0 && options.length === 0 && (
            <option value="">找不到符合的廠商</option>
          )}
          {!loading && options.map(v => (
            <option key={v.Vendor_id} value={v.Vendor_id}>{v.Company_name}</option>
          ))}
        </select>
      </div>
    </div>
  )
}
