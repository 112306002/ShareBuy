// ======================================================
// 廠商財務管理 / KOC 財務管理 共用工具函式與狀態字典
// ======================================================

export const money = (value) =>
  `NT$ ${Number(value || 0).toLocaleString('zh-TW', {
    minimumFractionDigits: 0,
    maximumFractionDigits: 2,
  })}`


export const dateText = (value) => {
  if (!value) return '—'

  const date = new Date(value)

  if (Number.isNaN(date.getTime())) {
    return String(value)
  }

  return date.toLocaleDateString('zh-TW', {
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
  })
}


// 把 User-Agent 縮成「Chrome / macOS」這種看得懂的寫法；完整字串仍保存在後端
export const deviceText = (userAgent) => {
  if (!userAgent) return '—'

  const browser =
    /Edg\//.test(userAgent) ? 'Edge'
      : /OPR\//.test(userAgent) ? 'Opera'
        : /(Chrome|CriOS)\//.test(userAgent) ? 'Chrome'
          : /(Firefox|FxiOS)\//.test(userAgent) ? 'Firefox'
            : /Safari\//.test(userAgent) ? 'Safari'
              : '其他瀏覽器'

  const os =
    /iPhone|iPad|iPod/.test(userAgent) ? 'iOS'
      : /Android/.test(userAgent) ? 'Android'
        : /Mac OS X|Macintosh/.test(userAgent) ? 'macOS'
          : /Windows/.test(userAgent) ? 'Windows'
            : /Linux/.test(userAgent) ? 'Linux'
              : '其他系統'

  return `${browser} / ${os}`
}


export const dateTimeText = (value) => {
  if (!value) return '—'

  const date = new Date(value)

  if (Number.isNaN(date.getTime())) {
    return String(value)
  }

  return date.toLocaleString('zh-TW', {
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
  })
}


// ======================================================
// 狀態
// ======================================================

export const PAYOUT_BATCH_STATUS = {
  draft: [
    '月結建立中',
    'bg-mist text-muted',
  ],
  ready: [
    '待撥款',
    'bg-cream text-gold-ink',
  ],
  paid: [
    '已撥款',
    'bg-[#EEF7F0] text-[#2F6F45]',
  ],
  failed: [
    '撥款失敗',
    'bg-[#FFF0F0] text-[#D93025]',
  ],
  cancelled: [
    '已取消',
    'bg-mist text-muted',
  ],
  adjusted: [
    '已調整',
    'bg-mist text-muted',
  ],
}


export const KOC_STATUS = {
  pending: [
    '待撥款',
    'bg-cream text-gold-ink',
  ],
  completed: [
    '已撥款',
    'bg-[#EEF7F0] text-[#2F6F45]',
  ],
  paid: [
    '已撥款',
    'bg-[#EEF7F0] text-[#2F6F45]',
  ],
  failed: [
    '撥款失敗',
    'bg-[#FFF0F0] text-[#D93025]',
  ],
}
