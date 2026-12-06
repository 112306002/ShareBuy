import React, { useEffect, useRef, useState } from 'react'
import { confirmVendorEmailChange, getVendorProfile, updateVendorProfile } from '../api/vendor'
import EmailChangeVerify from '../EmailChangeVerify'
import { clearEmailLink, readEmailFromLink } from '../emailLink'
import { updateVendorToken } from '../vendorSession'
import { API_BASE_URL } from '../config'
import BankCodeInput from '../BankCodeInput'
import { BANKS } from '../bankCodes'
import { useNavigate } from 'react-router-dom'
import {
  LogOut,
  Building,
  Shield,
  MapPin,
  Landmark,
  AlertCircle,
  CheckCircle2,
  Store,
  Truck,
} from 'lucide-react'
import { cn } from './lib/utils'
import SecuritySettings from './SecuritySettings'
import ErpApiKeys from './ErpApiKeys'
import {
  TAIWAN_CITIES,
  getDistrictsByCity,
  getPostalCode,
  normalizeCityName,
} from '../taiwanAddress'
import { useToast } from './components/ui/Toast'


function Card({ children, className = '', id }) {
  return (
    <div
      id={id}
      className={cn(
        'bg-white rounded-[1.5rem] sm:rounded-[2rem] border border-edge shadow-sm p-5 sm:p-8 md:p-10 scroll-mt-4',
        className
      )}
    >
      {children}
    </div>
  )
}


// 設定頁太長，用側欄（手機是上方一排按鈕）跳到各區塊
const SETTINGS_SECTIONS = [
  { id: 'settings-company', label: '公司資訊' },
  { id: 'settings-shipping', label: '寄件資訊' },
  { id: 'settings-return-store', label: '退貨門市' },
  { id: 'settings-erp', label: 'ERP 串接' },
  { id: 'settings-bank', label: '收款帳戶' },
  { id: 'settings-security', label: '登入與安全性' },
]

function SettingsNav({ active, onJump, className = '' }) {
  return (
    <nav className={className}>
      {SETTINGS_SECTIONS.map(section => (
        <button
          key={section.id}
          type="button"
          onClick={() => onJump(section.id)}
          className={cn(
            'whitespace-nowrap rounded-full px-3.5 py-2 text-left text-[13px] font-bold transition-colors',
            active === section.id
              ? 'bg-brand-soft text-brand'
              : 'text-muted hover:bg-white hover:text-ink'
          )}
        >
          {section.label}
        </button>
      ))}
    </nav>
  )
}


function Input({ label, ...props }) {
  return (
    <div className="flex flex-col gap-1.5 w-full">
      <label className="text-[11px] sm:text-xs font-bold text-muted uppercase tracking-wider">
        {label}
      </label>

      <input
        className="w-full bg-mist border border-edge rounded-xl sm:rounded-2xl px-4 sm:px-5 py-3 sm:py-3.5 text-[13px] sm:text-sm font-medium text-ink outline-none focus:border-brand focus:bg-white focus:ring-4 focus:ring-brand/10 transition-all placeholder:text-muted/50 hover:border-brand/30 disabled:cursor-not-allowed disabled:opacity-70 disabled:hover:border-edge"
        {...props}
      />
    </div>
  )
}


function Select({ label, children, ...props }) {
  return (
    <div className="flex flex-col gap-1.5 w-full">
      <label className="text-[11px] sm:text-xs font-bold text-muted uppercase tracking-wider">
        {label}
      </label>

      <select
        className="w-full bg-mist border border-edge rounded-xl sm:rounded-2xl px-4 sm:px-5 py-3 sm:py-3.5 text-[13px] sm:text-sm font-medium text-ink outline-none focus:border-brand focus:bg-white focus:ring-4 focus:ring-brand/10 transition-all hover:border-brand/30"
        {...props}
      >
        {children}
      </select>
    </div>
  )
}


function Button({
  variant = 'default',
  className,
  children,
  ...props
}) {
  const variants = {
    brand:
      'bg-brand text-white hover:bg-brand-dark hover:-translate-y-1 hover:shadow-md active:translate-y-0',
    danger:
      'border border-[#FFF0F0] bg-[#FFF0F0] text-[#D93025] hover:bg-[#D93025] hover:text-white hover:-translate-y-1 shadow-sm active:translate-y-0',
  }

  return (
    <button
      className={cn(
        'inline-flex items-center justify-center px-6 sm:px-8 py-3 sm:py-3.5 rounded-xl sm:rounded-2xl text-[13px] sm:text-sm font-bold tracking-widest transition-all disabled:opacity-50 disabled:cursor-not-allowed disabled:hover:translate-y-0 whitespace-nowrap',
        variants[variant],
        className
      )}
      {...props}
    >
      {children}
    </button>
  )
}


export default function Settings() {
  const { toast } = useToast()
  const navigate = useNavigate()
  const vendorId = localStorage.getItem('vendor_id')

  const [profile, setProfile] = useState({
    company_name: '',
    contact_name: '',
    email: '',
    tax_id: '',

    sender_name: '',
    sender_phone: '',
    sender_postal_code: '',
    sender_city: '',
    sender_district: '',
    sender_address: '',

    return_store_id: '',
    return_store_name: '',
    return_store_address: '',
    return_receiver_name: '',
    return_receiver_phone: '',

    bank_code: '',
    bank_account: '',
    bank_account_name: '',
  })
  // 後端只回傳遮蔽後的帳號；要按「變更收款帳戶」、輸入密碼才能改
  const [savedBank, setSavedBank] = useState({ code: '', name: '', masked: '' })
  const [changingBank, setChangingBank] = useState(false)
  const [bankPassword, setBankPassword] = useState('')
  // 改 Email 要重新輸入密碼：Email 是忘記密碼的收件地址
  const [savedEmail, setSavedEmail] = useState('')
  const [emailPassword, setEmailPassword] = useState('')
  // 從變更 Email 驗證信的連結進來：直接顯示輸入驗證碼的區塊（見 emailLink.js）
  const [pendingEmail, setPendingEmail] = useState(() => readEmailFromLink('email-change'))
  useEffect(() => {
    clearEmailLink()
  }, [])
  const emailChanged = Boolean(profile.email.trim()) && profile.email.trim().toLowerCase() !== savedEmail.trim().toLowerCase()
  const storeWindowRef = useRef(null)
  const pageRef = useRef(null)
  const [activeSection, setActiveSection] = useState(SETTINGS_SECTIONS[0].id)

  const [loading, setLoading] = useState(true)
  const [saving, setSaving] = useState(false)
  const [message, setMessage] = useState('')
  const [error, setError] = useState('')
  // 出貨運費由誰付：consumer（消費者付）／vendor（廠商付、消費者免運，物流自己安排），平台也能改
  const [shippingFeePayer, setShippingFeePayer] = useState('consumer')
  const [savingShippingFeePayer, setSavingShippingFeePayer] = useState(false)


  useEffect(() => {
    async function loadProfile() {
      if (!vendorId) {
        setError('尚未登入廠商帳號')
        setLoading(false)
        return
      }

      try {
        setLoading(true)
        setError('')

        const response = await getVendorProfile(vendorId)
        const vendor = response.data.vendor

        const senderCity = normalizeCityName(
          vendor.sender_city || ''
        )

        const senderDistrict =
          vendor.sender_district || ''

        const autoPostalCode = getPostalCode(
          senderCity,
          senderDistrict
        )

        setProfile({
          company_name: vendor.company_name || '',
          contact_name: vendor.contact_name || '',
          email: vendor.email || '',
          tax_id: vendor.tax_id || '',

          sender_name: vendor.sender_name || '',
          sender_phone: vendor.sender_phone || '',
          sender_postal_code:
            autoPostalCode ||
            vendor.sender_postal_code ||
            '',
          sender_city: senderCity,
          sender_district: senderDistrict,
          sender_address: vendor.sender_address || '',

          return_store_id: vendor.return_store_id || '',
          return_store_name: vendor.return_store_name || '',
          return_store_address: vendor.return_store_address || '',
          return_receiver_name: vendor.return_receiver_name || '',
          return_receiver_phone: vendor.return_receiver_phone || '',

          bank_code: vendor.bank_code || '',
          bank_account: '',
          bank_account_name:
            vendor.bank_account_name || '',
        })
        setSavedEmail(vendor.email || '')
        setShippingFeePayer(vendor.shipping_fee_payer || 'consumer')
        setSavedBank({
          code: vendor.bank_code || '',
          name: vendor.bank_account_name || '',
          masked: vendor.bank_account_masked || '',
        })
      } catch (err) {
        setError(
          err.response?.data?.err ||
          err.message ||
          '廠商資料載入失敗'
        )
      } finally {
        setLoading(false)
      }
    }

    loadProfile()
  }, [vendorId])


  // 綠界選店結果：跟結帳頁一樣由 /ecpay-store-result 透過 postMessage／localStorage 傳回來
  useEffect(() => {
    const applyStore = store => {
      if (!store?.store_id) return
      setProfile(previous => ({
        ...previous,
        return_store_id: store.store_id,
        return_store_name: store.store_name || '',
        return_store_address: store.store_address || '',
      }))
      storeWindowRef.current = null
    }
    const readSelectedStore = () => {
      if (!storeWindowRef.current) return
      try {
        const raw = localStorage.getItem('ecpaySelectedStore')
        if (raw) applyStore(JSON.parse(raw))
      } catch {
        // ignore
      }
    }
    const handleMessage = event => {
      if (event.origin !== window.location.origin) return
      if (event.data?.type !== 'ECPAY_STORE_SELECTED') return
      if (storeWindowRef.current) applyStore(event.data.store)
    }
    const handleStorage = event => {
      if (event.key === 'ecpaySelectedStoreUpdatedAt') readSelectedStore()
    }
    window.addEventListener('message', handleMessage)
    window.addEventListener('storage', handleStorage)
    window.addEventListener('focus', readSelectedStore)
    return () => {
      window.removeEventListener('message', handleMessage)
      window.removeEventListener('storage', handleStorage)
      window.removeEventListener('focus', readSelectedStore)
    }
  }, [])


  const handleSelectReturnStore = () => {
    try {
      localStorage.removeItem('ecpaySelectedStore')
      localStorage.removeItem('ecpaySelectedStoreUpdatedAt')
    } catch {
      // ignore
    }
    const width = 700
    const height = 700
    const left = window.screenX + (window.outerWidth - width) / 2
    const top = window.screenY + (window.outerHeight - height) / 2
    const popup = window.open(
      `${API_BASE_URL}/api/shipping/ecpay/map/`,
      'ecpayStoreMap',
      `width=${width},height=${height},left=${left},top=${top},scrollbars=yes,resizable=yes`
    )
    if (!popup) {
      toast.error('瀏覽器阻擋了彈出視窗，請允許彈出視窗後再試一次。')
      return
    }
    storeWindowRef.current = popup
  }


  // 目前捲到哪一區：設定頁在後台的 <main> 裡捲動，用它當 IntersectionObserver 的 root
  useEffect(() => {
    if (loading) return
    const root = pageRef.current?.closest('main') || null
    const observer = new IntersectionObserver(
      entries => {
        const visible = entries.filter(entry => entry.isIntersecting)
        if (visible.length) setActiveSection(visible[0].target.id)
      },
      { root, rootMargin: '0px 0px -65% 0px' }
    )
    SETTINGS_SECTIONS.forEach(section => {
      const element = document.getElementById(section.id)
      if (element) observer.observe(element)
    })
    return () => observer.disconnect()
  }, [loading])

  const jumpTo = id => {
    setActiveSection(id)
    document.getElementById(id)?.scrollIntoView({ behavior: 'smooth', block: 'start' })
  }


  const handleLogout = () => {
    localStorage.removeItem('vendor_id')
    navigate('/vendor-login')
  }


  const handleProfileChange = event => {
    const { name, value } = event.target

    setProfile(previous => ({
      ...previous,
      [name]: value,
    }))
  }


  const senderDistrictOptions =
    getDistrictsByCity(profile.sender_city)


  const handleSenderCityChange = event => {
    const city = event.target.value

    setProfile(previous => ({
      ...previous,
      sender_city: city,
      sender_district: '',
      sender_postal_code: '',
    }))
  }


  const handleSenderDistrictChange = event => {
    const district = event.target.value

    setProfile(previous => ({
      ...previous,
      sender_district: district,
      sender_postal_code: getPostalCode(
        previous.sender_city,
        district
      ),
    }))
  }


  const handleShippingFeePayerChange = async (payer) => {
    if (payer === shippingFeePayer || savingShippingFeePayer) return
    setSavingShippingFeePayer(true)
    try {
      await updateVendorProfile({ vendor_id: vendorId, shipping_fee_payer: payer })
      setShippingFeePayer(payer)
      toast.success(payer === 'vendor' ? '已改成廠商付運費，消費者下單免運' : '已改成消費者付運費')
    } catch (err) {
      toast.error(err?.response?.data?.err || '運費設定儲存失敗，請稍後再試')
    } finally {
      setSavingShippingFeePayer(false)
    }
  }

  const handleSaveProfile = async () => {
    try {
      setSaving(true)
      setError('')
      setMessage('')

      const senderPhone =
        profile.sender_phone.replace(/\D/g, '')

      if (
        senderPhone &&
        (
          senderPhone.length !== 10 ||
          !senderPhone.startsWith('09')
        )
      ) {
        setError(
          '寄件人手機需為 09 開頭的 10 碼手機號碼'
        )
        return
      }

      const returnReceiverPhone =
        profile.return_receiver_phone.replace(/\D/g, '')

      if (
        returnReceiverPhone &&
        (
          returnReceiverPhone.length !== 10 ||
          !returnReceiverPhone.startsWith('09')
        )
      ) {
        setError(
          '退貨取件人手機需為 09 開頭的 10 碼手機號碼'
        )
        return
      }

      if (emailChanged && !bankPassword && !emailPassword) {
        setError('變更 Email 請輸入目前密碼')
        return
      }

      if (changingBank) {
        if (!BANKS.some(bank => bank.code === profile.bank_code)) {
          setError('請從清單選擇銀行')
          return
        }

        if (!profile.bank_account.trim()) {
          setError('請輸入完整帳戶號碼')
          return
        }

        if (!profile.bank_account_name.trim()) {
          setError('請填寫銀行戶名')
          return
        }

        if (!bankPassword) {
          setError('請輸入目前密碼')
          return
        }
      }

      const res = await updateVendorProfile({
        vendor_id: vendorId,

        company_name:
          profile.company_name.trim(),

        contact_name:
          profile.contact_name.trim(),

        email:
          profile.email.trim(),

        tax_id:
          profile.tax_id.trim(),

        sender_name:
          profile.sender_name.trim(),

        sender_phone:
          senderPhone,

        sender_postal_code:
          profile.sender_postal_code.trim(),

        sender_city:
          profile.sender_city.trim(),

        sender_district:
          profile.sender_district.trim(),

        sender_address:
          profile.sender_address.trim(),

        return_store_id: profile.return_store_id,
        return_store_name: profile.return_store_name,
        return_store_address: profile.return_store_address,
        return_receiver_name:
          profile.return_receiver_name.trim(),
        return_receiver_phone: returnReceiverPhone,

        ...(changingBank
          ? {
              bank_code: profile.bank_code.trim(),
              bank_account: profile.bank_account.trim(),
              bank_account_name: profile.bank_account_name.trim(),
            }
          : {}),
        ...(changingBank || emailChanged ? { current_password: bankPassword || emailPassword } : {}),
      })

      setEmailPassword('')
      if (res.data.email_pending) {
        // Email 要等新信箱的驗證碼確認後才變更，欄位先顯示原本的
        setPendingEmail(res.data.email_pending)
        setProfile(previous => ({ ...previous, email: savedEmail }))
      }

      if (changingBank) {
        const newAccount = profile.bank_account.trim()
        setSavedBank({
          code: profile.bank_code.trim(),
          name: profile.bank_account_name.trim(),
          masked: newAccount.length > 5 ? `****${newAccount.slice(-5)}` : '****',
        })
        setProfile(previous => ({ ...previous, bank_account: '' }))
        setChangingBank(false)
        setBankPassword('')
      }

      setMessage('資料更新成功')
    } catch (err) {
      const apiError =
        err.response?.data?.err

      setError(
        typeof apiError === 'string'
          ? apiError
          : apiError
          ? JSON.stringify(apiError)
          : err.message ||
            '公司資料更新失敗'
      )
    } finally {
      setSaving(false)
    }
  }


  if (!vendorId) {
    return (
      <div className="p-4">
        <div className="flex items-center gap-2 rounded-2xl border border-[#FFD7D2] bg-[#FFF0F0] p-4 text-sm font-bold text-[#D93025]">
          <AlertCircle size={18} />
          找不到廠商登入資訊，請重新登入。
        </div>
      </div>
    )
  }


  return (
    <div ref={pageRef} className="mx-auto w-full max-w-6xl pb-12 font-sans animate-in fade-in duration-500 p-4 sm:p-0 lg:flex lg:gap-8">

      {/* 桌面：左側目錄，跟著捲動 */}
      <aside className="hidden lg:block w-44 shrink-0">
        <SettingsNav
          active={activeSection}
          onJump={jumpTo}
          className="sticky top-2 flex flex-col gap-1"
        />
      </aside>

      <div className="min-w-0 flex-1 max-w-4xl">

      {/* 手機、平板：上方一排按鈕 */}
      <SettingsNav
        active={activeSection}
        onJump={jumpTo}
        className="lg:hidden -mx-1 mb-4 flex gap-1.5 overflow-x-auto px-1 pb-1"
      />

      {(message || error) && (
        <div className="mb-6">
          {message && (
            <div className="flex items-center gap-2 rounded-2xl border border-[#DCE9DF] bg-[#F3F8F4] px-4 py-3 text-sm font-bold text-[#2F6F45]">
              <CheckCircle2 size={18} />
              {message}
            </div>
          )}

          {error && (
            <div className="flex items-center gap-2 rounded-2xl border border-[#FFD7D2] bg-[#FFF0F0] px-4 py-3 text-sm font-bold text-[#D93025]">
              <AlertCircle size={18} />
              {error}
            </div>
          )}
        </div>
      )}

      <div className="space-y-6 sm:space-y-8 mt-2">

        {/* ======================================================
            公司資訊
        ====================================================== */}

        <Card id="settings-company" className="space-y-6 sm:space-y-8">
          <div className="flex flex-col gap-1 border-b border-edge/60 pb-3 sm:pb-4">
            <h2 className="text-base sm:text-lg font-bold text-ink flex items-center gap-2">
              <Building
                size={18}
                className="sm:w-5 sm:h-5 text-brand"
              />
              基本公司資訊
            </h2>

            <p className="text-[10px] sm:text-xs font-bold text-muted ml-6 sm:ml-7">
              維護平台顯示與聯絡所需的廠商資料
            </p>
          </div>

          {loading ? (
            <div className="py-8 flex justify-center">
              <div className="w-6 h-6 border-2 border-brand border-t-transparent rounded-full animate-spin" />
            </div>
          ) : (
            <>
              <div className="grid grid-cols-1 md:grid-cols-2 gap-4 sm:gap-6">

                <Input
                  label="公司名稱"
                  name="company_name"
                  value={profile.company_name}
                  onChange={handleProfileChange}
                  placeholder="請輸入公司名稱"
                />

                <Input
                  label="聯絡人姓名"
                  name="contact_name"
                  value={profile.contact_name}
                  onChange={handleProfileChange}
                  placeholder="請輸入聯絡人姓名"
                />

                <Input
                  label="Email"
                  name="email"
                  type="email"
                  value={profile.email}
                  onChange={handleProfileChange}
                  placeholder="example@email.com"
                />

                {pendingEmail && (
                  <div className="md:col-span-2">
                    <EmailChangeVerify
                      pendingEmail={pendingEmail}
                      onCancel={() => setPendingEmail('')}
                      onConfirm={async code => {
                        try {
                          const res = await confirmVendorEmailChange({ vendor_id: vendorId, code })
                          updateVendorToken(res.data.token)
                          setSavedEmail(res.data.email)
                          setProfile(previous => ({ ...previous, email: res.data.email }))
                          setPendingEmail('')
                          setMessage('Email 已變更，其他裝置的登入已失效')
                        } catch (err) {
                          throw new Error(err.response?.data?.err || '驗證失敗，請稍後再試')
                        }
                      }}
                    />
                  </div>
                )}

                {emailChanged && (
                  <Input
                    label="目前密碼（變更 Email 需要驗證）"
                    type="password"
                    value={emailPassword}
                    onChange={event => setEmailPassword(event.target.value)}
                    autoComplete="current-password"
                    placeholder="請輸入登入密碼"
                  />
                )}

                <Input
                  label="統一編號"
                  name="tax_id"
                  value={profile.tax_id}
                  onChange={event =>
                    setProfile(previous => ({
                      ...previous,
                      tax_id:
                        event.target.value
                          .replace(/\D/g, '')
                          .slice(0, 8),
                    }))
                  }
                  inputMode="numeric"
                  placeholder="請輸入統一編號"
                />

              </div>

              <div className="pt-2 sm:pt-4 flex justify-end">
                <Button
                  variant="brand"
                  onClick={handleSaveProfile}
                  disabled={saving}
                  className="w-full sm:w-auto"
                >
                  {saving
                    ? '儲存中...'
                    : '儲存公司資訊'}
                </Button>
              </div>
            </>
          )}
        </Card>


        {/* ======================================================
            寄件資訊
        ====================================================== */}

        <Card id="settings-shipping" className="space-y-6 sm:space-y-8">

          <div className="flex flex-col gap-1 border-b border-edge/60 pb-3 sm:pb-4">
            <h2 className="text-base sm:text-lg font-bold text-ink flex items-center gap-2">
              <MapPin
                size={18}
                className="sm:w-5 sm:h-5 text-gold"
              />
              物流寄件資訊
            </h2>

            <p className="text-[10px] sm:text-xs font-bold text-muted ml-6 sm:ml-7">
              建立物流單時使用的寄件人與寄件地址
            </p>
          </div>

          {loading ? (
            <div className="py-8 flex justify-center">
              <div className="w-6 h-6 border-2 border-gold border-t-transparent rounded-full animate-spin" />
            </div>
          ) : (
            <>

              <div className="grid grid-cols-1 md:grid-cols-2 gap-4 sm:gap-6">

                <Input
                  label="寄件人姓名"
                  name="sender_name"
                  value={profile.sender_name}
                  onChange={handleProfileChange}
                  placeholder="請輸入寄件人姓名"
                />

                <Input
                  label="寄件人手機"
                  name="sender_phone"
                  value={profile.sender_phone}
                  onChange={event =>
                    setProfile(previous => ({
                      ...previous,
                      sender_phone:
                        event.target.value
                          .replace(/\D/g, '')
                          .slice(0, 10),
                    }))
                  }
                  inputMode="numeric"
                  placeholder="09xxxxxxxx"
                />

                <Select
                  label="縣市"
                  value={profile.sender_city}
                  onChange={handleSenderCityChange}
                >
                  <option value="">
                    請選擇縣市
                  </option>

                  {TAIWAN_CITIES.map(city => (
                    <option
                      key={city}
                      value={city}
                    >
                      {city}
                    </option>
                  ))}
                </Select>

                <Select
                  label="鄉鎮市區"
                  value={profile.sender_district}
                  onChange={handleSenderDistrictChange}
                  disabled={!profile.sender_city}
                >
                  <option value="">
                    請選擇鄉鎮市區
                  </option>

                  {senderDistrictOptions.map(item => (
                    <option
                      key={`${item.district}-${item.postalCode}`}
                      value={item.district}
                    >
                      {item.district}
                    </option>
                  ))}
                </Select>

                <Input
                  label="郵遞區號"
                  name="sender_postal_code"
                  value={profile.sender_postal_code}
                  readOnly
                  placeholder="選擇鄉鎮市區後自動帶入"
                />

                <div className="md:col-span-2">
                  <Input
                    label="寄件詳細地址"
                    name="sender_address"
                    value={profile.sender_address}
                    onChange={handleProfileChange}
                    placeholder="例如 光復路二段100號"
                  />
                </div>

              </div>

              <div className="rounded-xl sm:rounded-2xl bg-cream px-4 sm:px-5 py-3 sm:py-4 text-[11px] sm:text-xs font-medium text-muted flex items-start sm:items-center gap-2">

                <MapPin
                  size={16}
                  className="text-gold shrink-0 mt-0.5 sm:mt-0"
                />

                <span>
                  完整寄件地址：

                  <span className="font-bold text-ink ml-1">
                    {[
                      profile.sender_city,
                      profile.sender_district,
                      profile.sender_address,
                    ]
                      .filter(Boolean)
                      .join('') ||
                      '尚未設定完整地址'}
                  </span>
                </span>

              </div>

              <div className="pt-2 sm:pt-4 flex justify-end">
                <Button
                  variant="brand"
                  onClick={handleSaveProfile}
                  disabled={saving}
                  className="w-full sm:w-auto"
                >
                  {saving
                    ? '儲存中...'
                    : '儲存寄件資訊'}
                </Button>
              </div>

            </>
          )}

        </Card>


        {/* ======================================================
            出貨運費由誰付
        ====================================================== */}

        <Card id="settings-shipping-fee" className="space-y-4 sm:space-y-6">
          <div className="flex flex-col gap-1 border-b border-edge/60 pb-3 sm:pb-4">
            <h2 className="text-base sm:text-lg font-bold text-ink flex items-center gap-2">
              <Truck size={18} className="sm:w-5 sm:h-5 text-brand" />
              出貨運費
            </h2>
            <p className="text-[10px] sm:text-xs font-bold text-muted ml-6 sm:ml-7">
              選擇消費者下單時要不要付運費；改了之後只影響之後的新訂單
            </p>
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
            {[
              {
                value: 'consumer',
                title: '消費者付運費',
                description: '消費者結帳時付運費（宅配 130 元、超商 65 元），出貨可以用平台的綠界物流開單。',
              },
              {
                value: 'vendor',
                title: '廠商付運費（消費者免運）',
                description: '消費者免運。請自行安排物流、自行負擔運費，出貨時在訂單填寫物流業者與單號。',
              },
            ].map((option) => (
              <button
                key={option.value}
                type="button"
                disabled={savingShippingFeePayer}
                onClick={() => handleShippingFeePayerChange(option.value)}
                className={cn(
                  'text-left rounded-xl border px-4 py-3 transition-all disabled:opacity-60',
                  shippingFeePayer === option.value
                    ? 'border-brand bg-brand-soft ring-2 ring-brand/20'
                    : 'border-edge bg-white hover:border-brand/50'
                )}
              >
                <div className="text-sm font-bold text-ink">{option.title}</div>
                <div className="mt-1 text-[11px] sm:text-xs font-bold text-muted leading-relaxed">{option.description}</div>
              </button>
            ))}
          </div>
        </Card>


        {/* ======================================================
            7-ELEVEN 退貨收件門市
        ====================================================== */}

        <Card id="settings-return-store" className="space-y-6 sm:space-y-8">

          <div className="flex flex-col gap-1 border-b border-edge/60 pb-3 sm:pb-4">
            <h2 className="text-base sm:text-lg font-bold text-ink flex items-center gap-2">
              <Store
                size={18}
                className="sm:w-5 sm:h-5 text-[#2F8F4E]"
              />
              7-ELEVEN 退貨收件門市
            </h2>

            <p className="text-[10px] sm:text-xs font-bold text-muted ml-6 sm:ml-7">
              7-ELEVEN 取貨的訂單退貨時，消費者會用交貨便直接寄到這間門市，由您到店取件
            </p>
          </div>

          {loading ? (
            <div className="py-8 flex justify-center">
              <div className="w-6 h-6 border-2 border-[#2F8F4E] border-t-transparent rounded-full animate-spin" />
            </div>
          ) : (
            <>
              <div className="rounded-2xl border border-edge bg-mist p-4 sm:p-5 flex flex-col sm:flex-row sm:items-center gap-3 sm:gap-4">
                <div className="flex-1 min-w-0">
                  {profile.return_store_id ? (
                    <>
                      <p className="text-sm font-bold text-ink">
                        {profile.return_store_name || '7-ELEVEN'}
                        <span className="ml-2 text-xs font-medium text-muted">
                          門市代號 {profile.return_store_id}
                        </span>
                      </p>
                      <p className="mt-1 text-xs text-muted break-words">
                        {profile.return_store_address}
                      </p>
                    </>
                  ) : (
                    <p className="text-sm font-bold text-muted">
                      尚未選擇退貨門市
                    </p>
                  )}
                </div>
                <button
                  type="button"
                  onClick={handleSelectReturnStore}
                  className="shrink-0 rounded-xl border border-edge bg-white px-4 py-2.5 text-xs sm:text-sm font-bold text-ink hover:border-brand hover:text-brand transition-colors"
                >
                  {profile.return_store_id ? '更換門市' : '選擇門市'}
                </button>
              </div>

              <div className="grid grid-cols-1 md:grid-cols-2 gap-4 sm:gap-6">
                <Input
                  label="取件人姓名"
                  name="return_receiver_name"
                  value={profile.return_receiver_name}
                  onChange={handleProfileChange}
                  placeholder="中文 2～5 字或英文 4～10 字母"
                />

                <Input
                  label="取件人手機"
                  name="return_receiver_phone"
                  value={profile.return_receiver_phone}
                  onChange={event =>
                    setProfile(previous => ({
                      ...previous,
                      return_receiver_phone:
                        event.target.value
                          .replace(/\D/g, '')
                          .slice(0, 10),
                    }))
                  }
                  inputMode="numeric"
                  placeholder="09xxxxxxxx"
                />
              </div>

              <div className="rounded-xl sm:rounded-2xl bg-cream px-4 sm:px-5 py-3 sm:py-4 text-[11px] sm:text-xs font-medium text-muted leading-relaxed">
                取件時要出示和取件人姓名相同的證件。包裹到店後約 7 天內要取件，逾期會退回給消費者。
                退貨運費由平台先付，之後從貨款扣除。
              </div>

              <div className="pt-2 sm:pt-4 flex justify-end">
                <Button
                  variant="brand"
                  onClick={handleSaveProfile}
                  disabled={saving}
                  className="w-full sm:w-auto"
                >
                  {saving
                    ? '儲存中...'
                    : '儲存退貨門市'}
                </Button>
              </div>
            </>
          )}

        </Card>


        {/* ======================================================
            ERP 串接金鑰
        ====================================================== */}

        <div id="settings-erp" className="scroll-mt-4">
          <ErpApiKeys vendorId={vendorId} />
        </div>


        {/* ======================================================
            商品款收款銀行帳戶
        ====================================================== */}

        <Card id="settings-bank" className="space-y-6 sm:space-y-8">

          <div className="flex flex-col gap-1 border-b border-edge/60 pb-3 sm:pb-4">

            <h2 className="text-base sm:text-lg font-bold text-ink flex items-center gap-2">

              <Landmark
                size={18}
                className="sm:w-5 sm:h-5 text-[#2F8F4E]"
              />

              商品款收款帳戶

            </h2>

            <p className="text-[10px] sm:text-xs font-bold text-muted ml-6 sm:ml-7">
              消費者付款由 ShareBuy 代收，符合撥款條件後，商品款將由平台匯入此帳戶
            </p>

          </div>


          <div className="rounded-2xl border border-edge bg-mist p-4 sm:p-5">

            <p className="text-xs sm:text-sm font-bold text-ink">
              商品款撥付方式
            </p>

            <p className="mt-2 text-[11px] sm:text-xs leading-relaxed text-muted">
              平台會先代收消費者支付的商品款。訂單符合撥款條件後，
              ShareBuy 會依跟您談好的商品收貨成本價，每月將貨款撥付至您設定的銀行帳戶，
              不另外收取平台服務費。
            </p>

          </div>


          {loading ? (
            <div className="py-8 flex justify-center text-muted animate-pulse">
              <div className="w-6 h-6 border-2 border-[#2F8F4E] border-t-transparent rounded-full animate-spin" />
            </div>
          ) : (
            <>

              <div className="grid grid-cols-1 md:grid-cols-2 gap-4 sm:gap-6">

                <div className="flex flex-col gap-1.5 w-full">
                  <label className="text-[11px] sm:text-xs font-bold text-muted uppercase tracking-wider">
                    銀行代碼
                  </label>

                  <BankCodeInput
                    value={profile.bank_code}
                    disabled={!changingBank}
                    onChange={code =>
                      setProfile(previous => ({
                        ...previous,
                        bank_code: code,
                      }))
                    }
                    className="w-full bg-mist border border-edge rounded-xl sm:rounded-2xl px-4 sm:px-5 py-3 sm:py-3.5 text-[13px] sm:text-sm font-medium text-ink outline-none focus:border-brand focus:bg-white focus:ring-4 focus:ring-brand/10 transition-all placeholder:text-muted/50 hover:border-brand/30 disabled:cursor-not-allowed disabled:opacity-70 disabled:hover:border-edge"
                  />
                </div>


                <Input
                  label="帳戶號碼"
                  name="bank_account"
                  value={changingBank ? profile.bank_account : savedBank.masked}
                  disabled={!changingBank}
                  onChange={event =>
                    setProfile(previous => ({
                      ...previous,
                      bank_account:
                        event.target.value
                          .replace(/\D/g, '')
                          .slice(0, 50),
                    }))
                  }
                  inputMode="numeric"
                  placeholder={changingBank ? '請輸入完整帳戶號碼' : '尚未設定'}
                  autoComplete="off"
                />


                <div className="md:col-span-2">

                  <Input
                    label="銀行戶名"
                    name="bank_account_name"
                    value={profile.bank_account_name}
                    disabled={!changingBank}
                    onChange={handleProfileChange}
                    placeholder="需與銀行帳戶戶名完全一致"
                  />

                </div>

                {changingBank && (
                  <div className="md:col-span-2">

                    <Input
                      label="目前密碼（變更收款帳戶需要驗證）"
                      type="password"
                      value={bankPassword}
                      onChange={event => setBankPassword(event.target.value)}
                      autoComplete="current-password"
                      placeholder="請輸入登入密碼"
                    />

                  </div>
                )}

              </div>


              <div className="pt-2 sm:pt-4 flex flex-col sm:flex-row justify-end gap-3">

                {changingBank ? (
                  <>
                    <Button
                      onClick={() => {
                        setProfile(previous => ({
                          ...previous,
                          bank_code: savedBank.code,
                          bank_account: '',
                          bank_account_name: savedBank.name,
                        }))
                        setBankPassword('')
                        setChangingBank(false)
                      }}
                      disabled={saving}
                      className="w-full sm:w-auto border border-edge bg-white text-ink hover:bg-mist"
                    >
                      取消
                    </Button>

                    <Button
                      variant="brand"
                      onClick={handleSaveProfile}
                      disabled={saving}
                      className="w-full sm:w-auto"
                    >
                      {saving
                        ? '儲存中...'
                        : '儲存收款帳戶'}
                    </Button>
                  </>
                ) : (
                  <Button
                    variant="brand"
                    onClick={() => setChangingBank(true)}
                    className="w-full sm:w-auto"
                  >
                    變更收款帳戶
                  </Button>
                )}

              </div>

            </>
          )}

        </Card>


        {/* ======================================================
            Security
        ====================================================== */}

        <Card id="settings-security" className="space-y-6 sm:space-y-8">

          <div className="flex flex-col gap-1 border-b border-edge/60 pb-3 sm:pb-4">

            <h2 className="text-base sm:text-lg font-bold text-ink flex items-center gap-2">

              <Shield
                size={18}
                className="sm:w-5 sm:h-5 text-muted"
              />

              登入與安全性

            </h2>

            <p className="text-[10px] sm:text-xs font-bold text-muted ml-6 sm:ml-7">
              更新密碼、查看登入記錄與登出帳號
            </p>

          </div>

          {/* 更新密碼、登入記錄 */}
          <SecuritySettings />

          <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4 rounded-xl sm:rounded-2xl bg-mist border border-edge p-4 sm:p-5">

            <div>
              <p className="text-sm font-bold text-ink">
                登出帳號
              </p>

              <p className="text-[11px] sm:text-xs text-muted mt-1">
                登出目前登入中的廠商帳號
              </p>
            </div>

            <Button
              variant="danger"
              onClick={handleLogout}
              className="w-full sm:w-auto gap-2"
            >
              <LogOut size={16} />
              登出
            </Button>

          </div>

        </Card>

      </div>
      </div>
    </div>
  )
}