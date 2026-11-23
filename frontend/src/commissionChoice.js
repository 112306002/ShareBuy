// KOC 分潤選擇（照平台預設／自行設定）的常數與工具函式，廠商端、平台端建立活動表單共用。
// 畫面元件在 CommissionChoiceField.jsx（元件檔只能 export 元件，Fast Refresh 才會正常）。
// 後端欄位：commission_setting = 'platform' | 'custom'，custom_commission_rate = 分潤率（%）。

export const COMMISSION_SETTING_PLATFORM = 'platform'
export const COMMISSION_SETTING_CUSTOM = 'custom'

// 後端沒回傳範圍時用的預設（實際以後端 constants.KOC_CUSTOM_COMMISSION_MIN/MAX_PERCENT 為準）
export const DEFAULT_CUSTOM_COMMISSION_RANGE = { min: 1, max: 50 }

// 自行設定的分潤率有沒有問題；沒問題回傳空字串（後端也會再驗證一次）
export function customCommissionRateError(setting, rate, range = DEFAULT_CUSTOM_COMMISSION_RANGE) {
  if (setting !== COMMISSION_SETTING_CUSTOM) return ''
  const text = String(rate ?? '').trim()
  if (text === '') return '請填寫分潤比例'
  if (!/^\d+(\.\d{1,2})?$/.test(text)) return '分潤比例請填數字，最多到小數點後兩位'
  const value = Number(text)
  const min = Number(range?.min ?? DEFAULT_CUSTOM_COMMISSION_RANGE.min)
  const max = Number(range?.max ?? DEFAULT_CUSTOM_COMMISSION_RANGE.max)
  if (value < min || value > max) return `分潤比例要在 ${min}%–${max}% 之間`
  return ''
}

// 送給後端的分潤欄位；已鎖定時不送，後端維持原本設定
export function commissionChoicePayload(form) {
  if (form.commissionSettingLocked) return {}
  const setting = form.commissionSetting === COMMISSION_SETTING_CUSTOM
    ? COMMISSION_SETTING_CUSTOM
    : COMMISSION_SETTING_PLATFORM
  return {
    commission_setting: setting,
    custom_commission_rate:
      setting === COMMISSION_SETTING_CUSTOM ? String(form.customCommissionRate ?? '').trim() : null,
  }
}

// 從活動列表 API 讀回表單用的欄位（後端：commission_setting / custom_commission_rate / commission_setting_locked）
export function commissionChoiceFromApi(campaign) {
  return {
    commissionSetting:
      campaign.commission_setting === COMMISSION_SETTING_CUSTOM
        ? COMMISSION_SETTING_CUSTOM
        : COMMISSION_SETTING_PLATFORM,
    customCommissionRate: campaign.custom_commission_rate ?? '',
    commissionSettingLocked: Boolean(campaign.commission_setting_locked),
  }
}