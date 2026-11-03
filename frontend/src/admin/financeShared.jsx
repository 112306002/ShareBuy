import { money, PAYOUT_BATCH_STATUS, KOC_STATUS } from './financeUtils'

// ======================================================
// 廠商財務管理 / KOC 財務管理 共用小元件
// ======================================================

export function StatusBadge({
  status,
  type = 'batch',
}) {
  let map = PAYOUT_BATCH_STATUS

  if (type === 'koc') {
    map = KOC_STATUS
  }

  const [label, style] =
    map[status] || [
      status || '未知',
      'bg-mist text-muted',
    ]

  return (
    <span
      className={`inline-flex items-center rounded-full px-2.5 py-1 text-[10px] font-bold whitespace-nowrap ${style}`}
    >
      {label}
    </span>
  )
}


export function SummaryCard({
  title,
  value,
  displayValue,
  hint,
  icon: Icon,
  emphasis = false,
}) {
  return (
    <div
      className={`rounded-[1.5rem] border p-5 ${
        emphasis
          ? 'border-edge bg-cream'
          : 'border-edge bg-white'
      }`}
    >
      <div className="flex items-start justify-between gap-3">
        <div>
          <p className="text-[10px] font-bold tracking-wider text-muted">
            {title}
          </p>

          <p className="mt-2 text-xl font-black text-ink">
            {displayValue ?? money(value)}
          </p>
        </div>

        <div
          className={`flex h-10 w-10 items-center justify-center rounded-xl ${
            emphasis
              ? 'bg-white text-brand'
              : 'bg-cream text-gold'
          }`}
        >
          <Icon size={18} />
        </div>
      </div>

      {hint && (
        <p className="mt-3 text-[10px] leading-relaxed text-muted">
          {hint}
        </p>
      )}
    </div>
  )
}


export function EmptyState({ children }) {
  return (
    <div className="py-14 text-center text-xs font-bold text-muted">
      {children}
    </div>
  )
}


export function ActionButton({
  children,
  onClick,
  disabled,
  danger = false,
  primary = false,
}) {
  let style =
    'border border-edge bg-white text-ink hover:bg-cream'

  if (danger) {
    style =
      'border border-[#FFD7D2] bg-[#FFF0F0] text-[#D93025] hover:bg-[#FFE7E7]'
  }

  if (primary) {
    style =
      'border border-brand bg-brand text-white hover:bg-brand-dark'
  }

  return (
    <button
      type="button"
      onClick={onClick}
      disabled={disabled}
      className={`rounded-xl px-3 py-2 text-[10px] font-bold transition-colors disabled:cursor-not-allowed disabled:opacity-50 ${style}`}
    >
      {children}
    </button>
  )
}
