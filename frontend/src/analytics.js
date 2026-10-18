// GA4 電商事件的共用寫法。
// - 金額（value）只算商品實付金額（已扣優惠碼折扣），運費另外放在 shipping，
//   GA4 的營收才不會把運費算進去（KOC 漏斗的「營收」讀的就是 purchaseRevenue）
// - 每個商品的 price 是折扣後單價、item_variant 是選的商品選項（例如「藍色」）
// 後端讀 GA4 報表的邏輯見 backend/api/ga4_client.py。

const hasGtag = () => typeof window.gtag === 'function'

export const gaItem = ({ id, name, price, quantity = 1, variant }) => ({
  item_id: String(id),
  item_name: name || '',
  price: Number(price) || 0,
  quantity: Number(quantity) || 1,
  ...(variant ? { item_variant: variant } : {}),
})

export const trackEvent = (name, params) => {
  if (hasGtag()) window.gtag('event', name, params)
}

export const trackAddToCart = (item) => {
  const entry = gaItem(item)
  trackEvent('add_to_cart', {
    currency: 'TWD',
    value: entry.price * entry.quantity,
    items: [entry],
  })
}

// 同一個優惠碼在同一次造訪只記一次「套用」：推廣連結進站時結帳頁會自動套用，
// 每次進結帳頁都送的話，漏斗第一步會被灌高
export const trackSelectPromotionOnce = (code, params) => {
  const key = `ga_select_promotion_${code}`
  try {
    if (sessionStorage.getItem(key)) return
    sessionStorage.setItem(key, '1')
  } catch {
    // 無痕模式等情況存不了，就照常送
  }
  trackEvent('select_promotion', { promotion_id: code, ...params })
}
