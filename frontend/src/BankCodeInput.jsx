import { useId, useState } from 'react'
import { ChevronDown } from 'lucide-react'
import { BANKS, bankLabel, filterBanks } from './bankCodes'

// 銀行代碼：可以打代碼或銀行名稱篩選，也可以從下拉選單選，但只能選清單內的銀行。
// onChange 拿到的一律是清單內的代碼（清空時是空字串）
export default function BankCodeInput({
  value,
  onChange,
  disabled = false,
  className = '',
  placeholder = '輸入代碼或銀行名稱',
}) {
  const listId = useId()
  const [open, setOpen] = useState(false)
  // null 代表沒有在打字：顯示目前選的銀行，下拉選單列出全部
  const [query, setQuery] = useState(null)
  const [highlighted, setHighlighted] = useState(0)

  const options = filterBanks(query)
  const showOptions = open && !disabled

  const close = () => {
    setOpen(false)
    setQuery(null)
    setHighlighted(0)
  }

  const pick = (bank) => {
    onChange(bank.code)
    close()
  }

  const handleType = (event) => {
    const text = event.target.value
    setQuery(text)
    setOpen(true)
    setHighlighted(0)
    if (!text) {
      onChange('')
    } else if (BANKS.some((bank) => bank.code === text)) {
      onChange(text)
    }
  }

  const handleBlur = () => {
    // 只對到一家就直接選，對到多家或對不到維持原本的值
    if (query && options.length === 1) {
      onChange(options[0].code)
    }
    close()
  }

  const handleKeyDown = (event) => {
    if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      event.preventDefault()
      if (!open) {
        setOpen(true)
        return
      }
      const step = event.key === 'ArrowDown' ? 1 : -1
      setHighlighted((index) => (index + step + options.length) % (options.length || 1))
    } else if (event.key === 'Enter') {
      if (showOptions && options[highlighted]) {
        event.preventDefault()
        pick(options[highlighted])
      }
    } else if (event.key === 'Escape') {
      close()
    }
  }

  return (
    <div className="relative w-full">
      <input
        type="text"
        role="combobox"
        aria-expanded={showOptions}
        aria-controls={listId}
        aria-autocomplete="list"
        autoComplete="off"
        value={query ?? bankLabel(value)}
        disabled={disabled}
        placeholder={disabled ? '尚未設定' : placeholder}
        onFocus={(event) => {
          // 全選，打字會直接蓋掉「822 中國信託商業銀行」，不會接在後面
          event.target.select()
          setOpen(true)
        }}
        onClick={() => setOpen(true)}
        onChange={handleType}
        onBlur={handleBlur}
        onKeyDown={handleKeyDown}
        className={`${className} pr-10`}
      />
      <button
        type="button"
        tabIndex={-1}
        aria-label="展開銀行清單"
        disabled={disabled}
        // 不讓輸入框失去焦點，否則 blur 先關掉選單，這裡又馬上打開
        onMouseDown={(event) => event.preventDefault()}
        onClick={() => setOpen((current) => !current)}
        className="absolute inset-y-0 right-0 flex w-10 items-center justify-center text-muted disabled:cursor-not-allowed disabled:opacity-50"
      >
        <ChevronDown size={16} />
      </button>

      {showOptions && (
        <ul
          id={listId}
          role="listbox"
          className="absolute z-30 mt-1 max-h-60 w-full overflow-y-auto rounded-xl border border-edge bg-white py-1 shadow-lg"
        >
          {options.length === 0 ? (
            <li className="px-4 py-2.5 text-xs text-muted">
              清單沒有這家銀行
            </li>
          ) : (
            options.map((bank, index) => (
              <li
                key={bank.code}
                role="option"
                aria-selected={bank.code === value}
                // 用 mouseDown：click 比 blur 晚，選單會先被關掉
                onMouseDown={(event) => {
                  event.preventDefault()
                  pick(bank)
                }}
                onMouseEnter={() => setHighlighted(index)}
                className={`cursor-pointer px-4 py-2.5 text-xs sm:text-sm text-ink ${
                  index === highlighted ? 'bg-mist' : ''
                } ${bank.code === value ? 'font-bold' : ''}`}
              >
                {bank.code} {bank.name}
              </li>
            ))
          )}
        </ul>
      )}
    </div>
  )
}
