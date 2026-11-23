// 建立／編輯活動時的 KOC 分潤選擇（廠商端、平台端共用）：照平台預設 或 自行設定固定 %。
// 後端欄位：commission_setting = 'platform' | 'custom'，custom_commission_rate = 分潤率（%）。
// 有 KOC 接案後後端會鎖定分潤設定（commission_setting_locked），這裡只顯示不能改。
import React from 'react'
import { Lock, AlertCircle } from 'lucide-react'
import { commissionModeHint, commissionTiersText } from './commissionText'
import {
  COMMISSION_SETTING_CUSTOM,
  COMMISSION_SETTING_PLATFORM,
  DEFAULT_CUSTOM_COMMISSION_RANGE,
  customCommissionRateError,
} from './commissionChoice'

function Option({ checked, disabled, onSelect, title, children }) {
  return (
    <label
      className={[
        'flex items-start gap-2.5 rounded-xl border px-3.5 py-3 transition-all',
        checked ? 'border-brand bg-brand-soft' : 'border-edge bg-mist',
        disabled ? 'cursor-not-allowed opacity-70' : 'cursor-pointer hover:border-brand',
      ].join(' ')}
    >
      <input
        type="radio"
        checked={checked}
        disabled={disabled}
        onChange={onSelect}
        className="mt-0.5 w-4 h-4 accent-brand shrink-0"
      />
      <span className="flex-1 min-w-0">
        <span className="block text-sm font-bold text-ink">{title}</span>
        {children}
      </span>
    </label>
  )
}

/**
 * props
 * - setting / customRate / locked：表單目前的值
 * - onChange({ commissionSetting, customCommissionRate })
 * - platformCommission：平台預設的分潤規則（後端 platform_commission）；
 *   廠商端拿不到（平台成本不給廠商看），傳 null 時只顯示文字說明
 * - range：自行設定的範圍 { min, max }
 */
export default function CommissionChoiceField({
  setting,
  customRate,
  locked = false,
  onChange,
  platformCommission = null,
  range = DEFAULT_CUSTOM_COMMISSION_RANGE,
}) {
  const isCustom = setting === COMMISSION_SETTING_CUSTOM
  const error = customCommissionRateError(setting, customRate, range)
  const tiersText = platformCommission ? commissionTiersText(platformCommission) : ''

  const choose = nextSetting => () =>
    onChange?.({ commissionSetting: nextSetting, customCommissionRate: customRate ?? '' })

  return (
    <div className="flex flex-col gap-2 w-full">
      <label className="text-xs font-bold text-muted uppercase tracking-wider">KOC 分潤設定</label>

      <Option
        checked={!isCustom}
        disabled={locked}
        onSelect={choose(COMMISSION_SETTING_PLATFORM)}
        title="照平台預設"
      >
        {platformCommission ? (
          <>
            <span className="block mt-0.5 text-xs font-bold text-muted">
              {platformCommission.label}{tiersText ? `：${tiersText}` : ''}
            </span>
            <span className="block mt-0.5 text-[11px] text-muted">{commissionModeHint(platformCommission)}</span>
          </>
        ) : (
          <span className="block mt-0.5 text-[11px] text-muted">依平台的累進級距計算，賣越多件分潤比例越高</span>
        )}
      </Option>

      <Option
        checked={isCustom}
        disabled={locked}
        onSelect={choose(COMMISSION_SETTING_CUSTOM)}
        title="自行設定分潤比例"
      >
        <span className="block mt-0.5 text-[11px] text-muted">
          整個活動固定一個比例，每筆訂單都照這個比例計算（{range.min}%–{range.max}%）
        </span>
        {isCustom && (
          <span className="mt-2 flex items-center gap-2">
            <input
              type="number"
              inputMode="decimal"
              min={range.min}
              max={range.max}
              step="0.5"
              value={customRate ?? ''}
              disabled={locked}
              onChange={event =>
                onChange?.({ commissionSetting: COMMISSION_SETTING_CUSTOM, customCommissionRate: event.target.value })
              }
              placeholder="例：8"
              className="w-28 bg-white border border-edge rounded-lg px-3 py-2 text-sm font-bold text-ink outline-none focus:border-brand focus:ring-4 focus:ring-brand/10 disabled:bg-mist"
            />
            <span className="text-sm font-bold text-ink">%</span>
          </span>
        )}
      </Option>

      {isCustom && error && !locked && (
        <p className="flex items-center gap-1 text-[11px] font-bold text-red-600">
          <AlertCircle size={12} className="shrink-0" />
          {error}
        </p>
      )}

      {locked && (
        <p className="flex items-start gap-1.5 text-[11px] font-bold text-muted">
          <Lock size={12} className="shrink-0 mt-0.5" />
          此活動已有 KOC 接案，分潤設定已鎖定無法修改
        </p>
      )}
    </div>
  )
}