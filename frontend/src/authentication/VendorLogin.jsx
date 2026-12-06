import React, { useEffect, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { clearEmailLink, readEmailFromLink } from '../emailLink'
import {
  ArrowLeft,
  Building2,
  Mail,
  Lock,
  User,
  Hash,
  CheckCircle2
} from 'lucide-react'

import {
  loginVendor,
  registerVendor,
  verifyVendorEmail,
  resendVendorVerification,
  forgotVendorPassword,
  resetVendorPassword
} from '../api/vendor'

import LogoIcon from '../assets/logo.jpg'
import LogoText from '../assets/ShareBuy.png'
import { getErrorMessage } from '../errorMessage'
import { saveVendorSession } from '../vendorSession'
import Turnstile from './Turnstile'
import { TURNSTILE_NOT_READY_MESSAGE, useTurnstile } from './useTurnstile'

export default function VendorLogin() {
  const navigate = useNavigate()

  const [isLogin, setIsLogin] = useState(true)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  const turnstile = useTurnstile()
  const forgotTurnstile = useTurnstile()

  const [form, setForm] = useState({
    company_name: '',
    contact_name: '',
    email: '',
    password: '',
    confirm_password: '',
    tax_id: '',
  })

  // 註冊信箱驗證：驗證碼寄出後跳出，輸入驗證碼確認信箱真的存在
  // 從驗證信的連結進來：直接打開驗證視窗（見 emailLink.js）
  const [linkVerifyEmail] = useState(() => readEmailFromLink('verify'))
  const [verifyOpen, setVerifyOpen] = useState(Boolean(linkVerifyEmail))
  const [verifyEmail, setVerifyEmail] = useState(linkVerifyEmail)
  const [verifyCode, setVerifyCode] = useState('')
  const [verifyError, setVerifyError] = useState('')
  const [verifySubmitting, setVerifySubmitting] = useState(false)
  const [verifyDone, setVerifyDone] = useState(false)
  const [verifyResendMsg, setVerifyResendMsg] = useState('')

  useEffect(() => {
    clearEmailLink()
  }, [])

  const openVerifyModal = (email) => {
    setVerifyOpen(true)
    setVerifyEmail(email)
    setVerifyCode('')
    setVerifyError('')
    setVerifyDone(false)
    setVerifyResendMsg('')
  }

  const closeVerifyModal = () => {
    setVerifyOpen(false)
  }

  const handleVerifyCode = async () => {
    setVerifyError('')

    if (!verifyCode.trim()) {
      setVerifyError('請輸入驗證碼')
      return
    }

    setVerifySubmitting(true)

    try {
      await verifyVendorEmail({ email: verifyEmail, code: verifyCode.trim() })
      setVerifyDone(true)
    } catch (err) {
      const apiError = err.response?.data?.err
      setVerifyError(typeof apiError === 'string' ? apiError : '驗證失敗，請再試一次')
    } finally {
      setVerifySubmitting(false)
    }
  }

  const handleResendVerification = async () => {
    setVerifyError('')
    setVerifyResendMsg('')
    setVerifySubmitting(true)

    try {
      await resendVendorVerification({ email: verifyEmail })
      setVerifyResendMsg('驗證碼已重新寄出，請查收信箱。')
    } catch (err) {
      const apiError = err.response?.data?.err
      setVerifyError(typeof apiError === 'string' ? apiError : '驗證碼寄送失敗，請稍後再試')
    } finally {
      setVerifySubmitting(false)
    }
  }

  // 忘記密碼：輸入信箱 → 收驗證碼 → 設定新密碼（流程比照前台 LoginPage 的忘記密碼）
  // 從忘記密碼信的連結進來：直接跳到輸入驗證碼和新密碼那一步（見 emailLink.js）
  const [linkResetEmail] = useState(() => readEmailFromLink('reset'))
  const [forgotOpen, setForgotOpen] = useState(Boolean(linkResetEmail))
  const [forgotStep, setForgotStep] = useState(linkResetEmail ? 'reset' : 'email') // email → reset → done
  const [forgotEmail, setForgotEmail] = useState(linkResetEmail)
  const [forgotCode, setForgotCode] = useState('')
  const [forgotNewPw, setForgotNewPw] = useState('')
  const [forgotConfirmPw, setForgotConfirmPw] = useState('')
  const [forgotError, setForgotError] = useState('')
  const [forgotSubmitting, setForgotSubmitting] = useState(false)

  const openForgotModal = () => {
    setForgotOpen(true)
    setForgotStep('email')
    setForgotEmail(form.email.trim())
    setForgotCode('')
    setForgotNewPw('')
    setForgotConfirmPw('')
    setForgotError('')
  }

  const closeForgotModal = () => setForgotOpen(false)

  const handleSendResetCode = async (event) => {
    event.preventDefault()
    setForgotError('')
    if (!forgotEmail.trim()) {
      setForgotError('請輸入公司聯絡信箱')
      return
    }
    if (!forgotTurnstile.ready) {
      setForgotError(TURNSTILE_NOT_READY_MESSAGE)
      return
    }
    setForgotSubmitting(true)
    try {
      await forgotVendorPassword({ email: forgotEmail.trim(), turnstileToken: forgotTurnstile.token })
      setForgotStep('reset')
    } catch (err) {
      setForgotError(getErrorMessage(err, '驗證碼寄送失敗，請稍後再試'))
    } finally {
      forgotTurnstile.reset()
      setForgotSubmitting(false)
    }
  }

  const handleResetPassword = async (event) => {
    event.preventDefault()
    setForgotError('')
    if (!forgotCode.trim() || forgotNewPw.length < 8) {
      setForgotError('請輸入驗證碼，新密碼需至少 8 位')
      return
    }
    if (forgotNewPw !== forgotConfirmPw) {
      setForgotError('兩次輸入的新密碼不相符')
      return
    }
    setForgotSubmitting(true)
    try {
      await resetVendorPassword({
        email: forgotEmail.trim(),
        code: forgotCode.trim(),
        new_password: forgotNewPw,
      })
      setForgotStep('done')
    } catch (err) {
      setForgotError(getErrorMessage(err, '重設密碼失敗，請稍後再試'))
    } finally {
      setForgotSubmitting(false)
    }
  }

  const handleChange = (event) => {
    const { name, value } = event.target

    setForm((previous) => ({
      ...previous,
      [name]: value,
    }))
  }

  const handleSubmit = async (event) => {
    event.preventDefault()

    if (!turnstile.ready) {
      setError(TURNSTILE_NOT_READY_MESSAGE)
      return
    }
    if (!isLogin && form.password !== form.confirm_password) {
      setError('兩次輸入的密碼不相符')
      return
    }

    try {
      setLoading(true)
      setError('')

      if (isLogin) {
        const response = await loginVendor({
          email: form.email.trim(),
          password: form.password,
          turnstileToken: turnstile.token,
        })

        saveVendorSession(response.data.vendor_id, response.data.token)

        navigate('/vendor')
      } else {
        const response = await registerVendor({
          company_name: form.company_name.trim(),
          contact_name: form.contact_name.trim(),
          email: form.email.trim(),
          password: form.password,
          tax_id: form.tax_id.trim(),
          turnstileToken: turnstile.token,
        })

        if (response.data.requiresVerification) {
          // 要先輸入驗證碼確認信箱真的存在，才算註冊完成，先不寫入 vendor_id、不導頁
          openVerifyModal(form.email.trim())
        } else {
          // 註冊不發登入 token，請廠商用剛註冊的帳號登入
          setIsLogin(true)
        }
      }
    } catch (err) {
      console.error('廠商登入或註冊失敗：', err)

      const apiError = err.response?.data?.err

      if (err.response?.data?.needsVerification) {
        // 後端在這個錯誤裡會帶回帳號登記的 email，直接用它開驗證彈窗
        setError(typeof apiError === 'string' ? apiError : '請先完成 Email 驗證')
        openVerifyModal(err.response.data.email || form.email.trim())
      } else {
        setError(getErrorMessage(err, '操作失敗，請稍後再試'))
      }
    } finally {
      turnstile.reset()
      setLoading(false)
    }
  }

  const switchMode = () => {
    setIsLogin((previous) => !previous)
    setError('')

    setForm({
      company_name: '',
      contact_name: '',
      email: '',
      password: '',
      confirm_password: '',
      tax_id: '',
    })
  }

  return (
    // [RWD 優化] 調整最外層 padding: 手機版 p-4 pt-16，平板以上 p-6
    <div className="min-h-screen bg-cream flex flex-col justify-center items-center p-4 pt-16 md:p-6 relative overflow-hidden font-sans">
      
      {/* 靜態光暈 */}

      {/* 左上角返回按鈕 */}
      {/* [RWD 優化] 手機版按鈕縮小 (text-xs, py-1.5) */}
      <button
        onClick={() => navigate('/')}
        className="absolute top-4 md:top-8 left-4 md:left-10 flex items-center gap-1.5 md:gap-2 text-muted hover:text-brand transition-colors font-bold text-xs md:text-sm group z-10 bg-white/60 backdrop-blur-md px-3 md:px-4 py-1.5 md:py-2 rounded-full border border-white/80 shadow-sm"
      >
        <ArrowLeft
          size={14}
          strokeWidth={2.5}
          className="md:w-4 md:h-4 transition-transform group-hover:-translate-x-1"
        />
        返回身份選擇
      </button>

      {/* 核心：懸浮玻璃卡片 */}
      <div className="w-full max-w-[440px] relative z-10">
        
        <div className="flex flex-col justify-center items-center mb-6 md:mb-8 gap-2 md:gap-3">
          <img 
            src={LogoIcon} 
            alt="ShareBuy Logo" 
            className="h-12 w-12 md:h-14 md:w-14 object-cover rounded-full shadow-sm" 
          />
          <img 
            src={LogoText} 
            alt="ShareBuy Text" 
            className="h-6 md:h-7 w-auto object-contain translate-y-1 mix-blend-multiply contrast-125" 
          />
        </div>

        {/* [RWD 優化] 手機版卡片內距縮小 (p-6)，平板以上 p-10 */}
        <div className="bg-white/85 backdrop-blur-xl rounded-[2rem] md:rounded-[2.5rem] p-6 md:p-10 shadow-[0_20px_60px_rgba(26,26,24,0.05)] border border-white">
          
          {/* 切換器 */}
          <div className="flex w-full rounded-full bg-edge/40 p-1.5 mb-6 md:mb-8 shadow-inner">
            <button
              onClick={() => !isLogin && switchMode()}
              className={`flex-1 rounded-full py-2 md:py-2.5 text-xs md:text-sm font-bold transition-all duration-300 ${isLogin ? 'bg-white text-ink shadow-sm transform scale-[1.02]' : 'text-muted hover:text-ink'}`}
            >
              廠商登入
            </button>
            <button
              onClick={() => isLogin && switchMode()}
              className={`flex-1 rounded-full py-2 md:py-2.5 text-xs md:text-sm font-bold transition-all duration-300 ${!isLogin ? 'bg-white text-ink shadow-sm transform scale-[1.02]' : 'text-muted hover:text-ink'}`}
            >
              建立帳號
            </button>
          </div>

          <div className="text-center mb-5 md:mb-6">
            <h2 className="text-lg md:text-xl font-display font-bold text-ink mb-1">
              {isLogin ? '歡迎回到後台' : '開啟您的行銷之旅'}
            </h2>
            <p className="text-[11px] md:text-xs font-bold text-muted">
              {isLogin ? '請輸入公司聯絡信箱與密碼' : '填寫公司資訊加入我們'}
            </p>
          </div>

          {error && (
            <div className="mb-5 md:mb-6 rounded-xl md:rounded-2xl bg-brand-softer/90 backdrop-blur-sm px-4 md:px-5 py-3 md:py-4 text-xs md:text-sm font-bold text-brand border border-brand/20">
              {error}
            </div>
          )}

          <form className="flex flex-col gap-3 md:gap-4" onSubmit={handleSubmit}>
            
            {isLogin ? (
              <div className="animate-in slide-in-from-left-4 fade-in duration-300 flex flex-col gap-3 md:gap-4">
                {/* 登入表單：Email */}
                <div className="relative group">
                  <div className="absolute inset-y-0 left-0 pl-3 md:pl-4 flex items-center pointer-events-none text-muted transition-colors duration-300 group-focus-within:text-brand">
                    <Mail size={16} className="md:w-[18px] md:h-[18px]" strokeWidth={2.5} />
                  </div>
                  <input
                    type="email"
                    name="email"
                    value={form.email}
                    onChange={handleChange}
                    placeholder="公司聯絡信箱"
                    autoComplete="username"
                    required
                    className="w-full bg-white/70 backdrop-blur-sm border border-edge rounded-xl md:rounded-2xl py-3 md:py-3.5 pl-10 md:pl-11 pr-4 text-sm outline-none transition-all duration-300 placeholder:text-muted/50 focus:border-brand focus:bg-white focus:ring-4 focus:ring-brand/10 hover:border-ink/30 font-medium text-ink"
                  />
                </div>
              </div>
            ) : (
              <div className="animate-in slide-in-from-right-4 fade-in duration-300 flex flex-col gap-3 md:gap-4">
                {/* 註冊表單：公司名稱 */}
                <div className="relative group">
                  <div className="absolute inset-y-0 left-0 pl-3 md:pl-4 flex items-center pointer-events-none text-muted transition-colors duration-300 group-focus-within:text-brand">
                    <Building2 size={16} className="md:w-[18px] md:h-[18px]" strokeWidth={2.5} />
                  </div>
                  <input
                    type="text"
                    name="company_name"
                    value={form.company_name}
                    onChange={handleChange}
                    placeholder="公司名稱"
                    required
                    className="w-full bg-white/70 backdrop-blur-sm border border-edge rounded-xl md:rounded-2xl py-3 md:py-3.5 pl-10 md:pl-11 pr-4 text-sm outline-none transition-all duration-300 placeholder:text-muted/50 focus:border-brand focus:bg-white focus:ring-4 focus:ring-brand/10 hover:border-ink/30 font-medium text-ink"
                  />
                </div>

                {/* 註冊表單：統編 與 聯絡人 (雙欄排列) */}
                {/* [RWD 優化] 手機版單欄疊加 (grid-cols-1)，平板以上雙欄並排 (md:grid-cols-2) */}
                <div className="grid grid-cols-1 md:grid-cols-2 gap-3 md:gap-4">
                  <div className="relative group">
                    <div className="absolute inset-y-0 left-0 pl-3 flex items-center pointer-events-none text-muted transition-colors duration-300 group-focus-within:text-brand">
                      <Hash size={16} strokeWidth={2.5} />
                    </div>
                    <input
                      type="text"
                      name="tax_id"
                      value={form.tax_id}
                      onChange={handleChange}
                      placeholder="統一編號"
                      required
                      className="w-full bg-white/70 backdrop-blur-sm border border-edge rounded-xl md:rounded-2xl py-3 md:py-3.5 pl-9 pr-3 text-sm outline-none transition-all duration-300 placeholder:text-muted/50 focus:border-brand focus:bg-white focus:ring-4 focus:ring-brand/10 hover:border-ink/30 font-medium text-ink"
                    />
                  </div>
                  <div className="relative group">
                    <div className="absolute inset-y-0 left-0 pl-3 flex items-center pointer-events-none text-muted transition-colors duration-300 group-focus-within:text-brand">
                      <User size={16} strokeWidth={2.5} />
                    </div>
                    <input
                      type="text"
                      name="contact_name"
                      value={form.contact_name}
                      onChange={handleChange}
                      placeholder="聯絡人姓名"
                      required
                      className="w-full bg-white/70 backdrop-blur-sm border border-edge rounded-xl md:rounded-2xl py-3 md:py-3.5 pl-9 pr-3 text-sm outline-none transition-all duration-300 placeholder:text-muted/50 focus:border-brand focus:bg-white focus:ring-4 focus:ring-brand/10 hover:border-ink/30 font-medium text-ink"
                    />
                  </div>
                </div>

                {/* 註冊表單：信箱 */}
                <div className="relative group">
                  <div className="absolute inset-y-0 left-0 pl-3 md:pl-4 flex items-center pointer-events-none text-muted transition-colors duration-300 group-focus-within:text-brand">
                    <Mail size={16} className="md:w-[18px] md:h-[18px]" strokeWidth={2.5} />
                  </div>
                  <input
                    type="email"
                    name="email"
                    value={form.email}
                    onChange={handleChange}
                    placeholder="公司聯絡信箱"
                    required
                    className="w-full bg-white/70 backdrop-blur-sm border border-edge rounded-xl md:rounded-2xl py-3 md:py-3.5 pl-10 md:pl-11 pr-4 text-sm outline-none transition-all duration-300 placeholder:text-muted/50 focus:border-brand focus:bg-white focus:ring-4 focus:ring-brand/10 hover:border-ink/30 font-medium text-ink"
                  />
                </div>
              </div>
            )}

            {/* 共用表單：密碼 */}
            <div className="relative group">
              <div className="absolute inset-y-0 left-0 pl-3 md:pl-4 flex items-center pointer-events-none text-muted transition-colors duration-300 group-focus-within:text-brand">
                <Lock size={16} className="md:w-[18px] md:h-[18px]" strokeWidth={2.5} />
              </div>
              <input
                type="password"
                name="password"
                value={form.password}
                onChange={handleChange}
                placeholder="密碼"
                autoComplete={isLogin ? "current-password" : "new-password"}
                required
                className="w-full bg-white/70 backdrop-blur-sm border border-edge rounded-xl md:rounded-2xl py-3 md:py-3.5 pl-10 md:pl-11 pr-4 text-sm outline-none transition-all duration-300 placeholder:text-muted/50 focus:border-brand focus:bg-white focus:ring-4 focus:ring-brand/10 hover:border-ink/30 font-medium text-ink"
              />
            </div>

            {/* 註冊表單：再輸入一次密碼，避免打錯 */}
            {!isLogin && (
            <div className="relative group">
              <div className="absolute inset-y-0 left-0 pl-3 md:pl-4 flex items-center pointer-events-none text-muted transition-colors duration-300 group-focus-within:text-brand">
                <Lock size={16} className="md:w-[18px] md:h-[18px]" strokeWidth={2.5} />
              </div>
              <input
                type="password"
                name="confirm_password"
                value={form.confirm_password}
                onChange={handleChange}
                placeholder="再次輸入密碼"
                autoComplete="new-password"
                required
                className="w-full bg-white/70 backdrop-blur-sm border border-edge rounded-xl md:rounded-2xl py-3 md:py-3.5 pl-10 md:pl-11 pr-4 text-sm outline-none transition-all duration-300 placeholder:text-muted/50 focus:border-brand focus:bg-white focus:ring-4 focus:ring-brand/10 hover:border-ink/30 font-medium text-ink"
              />
            </div>
            )}

            {isLogin && (
              <div className="flex justify-end -mt-1">
                <button
                  type="button"
                  onClick={openForgotModal}
                  className="text-xs font-bold text-muted hover:text-brand transition-colors"
                >
                  忘記密碼？
                </button>
              </div>
            )}

            <Turnstile {...turnstile.props} className="" />

            <button
              type="submit"
              disabled={loading}
              className="mt-2 w-full bg-brand text-white py-3.5 md:py-4 rounded-xl md:rounded-2xl text-xs md:text-sm font-bold tracking-[0.1em] hover:bg-brand-dark hover:-translate-y-1 hover:shadow-[0_12px_25px_rgba(110,100,175,0.25)] transition-all active:translate-y-0 disabled:opacity-50 disabled:cursor-not-allowed disabled:hover:translate-y-0"
            >
              {loading
                ? '處理中...'
                : isLogin
                  ? '進入廠商後台'
                  : '建立廠商帳號'}
            </button>
          </form>
        </div>
      </div>

      {/* 廠商忘記密碼 */}
      {forgotOpen && (
        <div
          className="fixed inset-0 z-[1000] flex items-center justify-center bg-black/50 p-4 backdrop-blur-sm"
          onClick={closeForgotModal}
        >
          <div
            className="w-full max-w-md rounded-[2rem] md:rounded-[2.5rem] bg-white p-6 md:p-8 shadow-2xl"
            onClick={(event) => event.stopPropagation()}
          >
            {forgotStep === 'email' && (
              <form onSubmit={handleSendResetCode}>
                <h3 className="text-lg md:text-xl font-display font-bold text-ink mb-2">忘記密碼</h3>
                <p className="mb-4 md:mb-5 text-xs md:text-sm font-bold text-muted">
                  請輸入廠商帳號登記的信箱，我們會寄送驗證碼給您。
                </p>
                <div className="relative mb-4">
                  <div className="absolute inset-y-0 left-0 pl-3 md:pl-4 flex items-center pointer-events-none text-muted">
                    <Mail size={16} className="md:w-[18px] md:h-[18px]" />
                  </div>
                  <input
                    type="email"
                    value={forgotEmail}
                    onChange={(event) => setForgotEmail(event.target.value)}
                    placeholder="公司聯絡信箱"
                    autoComplete="email"
                    className="w-full bg-mist border border-edge rounded-xl md:rounded-2xl py-3 md:py-3.5 pl-10 md:pl-12 pr-4 text-sm outline-none focus:border-brand font-medium"
                  />
                </div>
                <Turnstile {...forgotTurnstile.props} />
                {forgotError && <div className="mb-4 rounded-xl md:rounded-2xl border border-red-200 bg-red-50 p-3 md:p-4 text-xs md:text-sm font-bold text-red-700">{forgotError}</div>}
                <div className="flex gap-2 md:gap-3">
                  <button type="button" onClick={closeForgotModal} className="flex-1 rounded-xl md:rounded-2xl border border-edge py-3 text-xs md:text-sm font-bold text-muted transition-colors hover:bg-mist disabled:opacity-50">取消</button>
                  <button type="submit" disabled={forgotSubmitting} className="flex-1 rounded-xl md:rounded-2xl bg-brand py-3 text-xs md:text-sm font-bold text-white transition-colors hover:bg-brand-dark disabled:opacity-50">
                    {forgotSubmitting ? '寄送中...' : '寄送驗證碼'}
                  </button>
                </div>
              </form>
            )}

            {forgotStep === 'reset' && (
              <form onSubmit={handleResetPassword}>
                <h3 className="text-lg md:text-xl font-display font-bold text-ink mb-2">輸入驗證碼</h3>
                <p className="mb-1 text-xs md:text-sm font-bold text-muted">
                  驗證碼已寄至 <span className="text-ink break-all">{forgotEmail}</span>，10 分鐘內有效。
                </p>
                <p className="mb-4 md:mb-5 text-[10px] md:text-xs text-muted">若未收到，請檢查垃圾郵件匣。</p>
                <div className="relative mb-3">
                  <div className="absolute inset-y-0 left-0 pl-3 md:pl-4 flex items-center pointer-events-none text-muted">
                    <Hash size={16} className="md:w-[18px] md:h-[18px]" />
                  </div>
                  <input
                    type="text"
                    inputMode="numeric"
                    value={forgotCode}
                    onChange={(event) => setForgotCode(event.target.value)}
                    placeholder="請輸入 6 位數驗證碼"
                    autoComplete="one-time-code"
                    className="w-full bg-mist border border-edge rounded-xl md:rounded-2xl py-3 md:py-3.5 pl-10 md:pl-12 pr-4 text-sm outline-none focus:border-brand font-medium"
                  />
                </div>
                <div className="relative mb-3">
                  <div className="absolute inset-y-0 left-0 pl-3 md:pl-4 flex items-center pointer-events-none text-muted">
                    <Lock size={16} className="md:w-[18px] md:h-[18px]" />
                  </div>
                  <input
                    type="password"
                    value={forgotNewPw}
                    onChange={(event) => setForgotNewPw(event.target.value)}
                    placeholder="新密碼（至少 8 位）"
                    autoComplete="new-password"
                    className="w-full bg-mist border border-edge rounded-xl md:rounded-2xl py-3 md:py-3.5 pl-10 md:pl-12 pr-4 text-sm outline-none focus:border-brand font-medium"
                  />
                </div>
                <div className="relative mb-4">
                  <div className="absolute inset-y-0 left-0 pl-3 md:pl-4 flex items-center pointer-events-none text-muted">
                    <Lock size={16} className="md:w-[18px] md:h-[18px]" />
                  </div>
                  <input
                    type="password"
                    value={forgotConfirmPw}
                    onChange={(event) => setForgotConfirmPw(event.target.value)}
                    placeholder="再次輸入新密碼"
                    autoComplete="new-password"
                    className="w-full bg-mist border border-edge rounded-xl md:rounded-2xl py-3 md:py-3.5 pl-10 md:pl-12 pr-4 text-sm outline-none focus:border-brand font-medium"
                  />
                </div>
                {forgotError && <div className="mb-4 rounded-xl md:rounded-2xl border border-red-200 bg-red-50 p-3 md:p-4 text-xs md:text-sm font-bold text-red-700">{forgotError}</div>}
                <div className="flex gap-2 md:gap-3">
                  <button
                    type="button"
                    onClick={() => { setForgotStep('email'); setForgotError('') }}
                    className="flex-1 rounded-xl md:rounded-2xl border border-edge py-3 text-xs md:text-sm font-bold text-muted transition-colors hover:bg-mist disabled:opacity-50"
                  >
                    上一步
                  </button>
                  <button type="submit" disabled={forgotSubmitting} className="flex-1 rounded-xl md:rounded-2xl bg-brand py-3 text-xs md:text-sm font-bold text-white transition-colors hover:bg-brand-dark disabled:opacity-50">
                    {forgotSubmitting ? '處理中...' : '重設密碼'}
                  </button>
                </div>
              </form>
            )}

            {forgotStep === 'done' && (
              <>
                <div className="mb-4 flex justify-center">
                  <CheckCircle2 size={32} className="text-[#6BBF6B] md:w-10 md:h-10" />
                </div>
                <h3 className="text-lg md:text-xl font-display font-bold text-ink mb-2 text-center">密碼已重設！</h3>
                <p className="mb-5 md:mb-6 text-xs md:text-sm font-bold text-muted text-center">
                  請使用新密碼重新登入。
                </p>
                <button
                  type="button"
                  onClick={() => {
                    closeForgotModal()
                    setIsLogin(true)
                    setError('')
                    setForm((previous) => ({ ...previous, email: forgotEmail.trim(), password: '' }))
                  }}
                  className="w-full rounded-xl md:rounded-2xl bg-brand py-3 text-xs md:text-sm font-bold text-white transition-colors hover:bg-brand-dark"
                >
                  返回登入
                </button>
              </>
            )}
          </div>
        </div>
      )}

      {/* 廠商註冊信箱驗證 */}
      {verifyOpen && (
        <div
          className="fixed inset-0 z-[1000] flex items-center justify-center bg-black/50 p-4 backdrop-blur-sm"
          onClick={closeVerifyModal}
        >
          {/* [RWD 優化] 手機版彈窗內距縮小 (p-6)，圓角縮小 */}
          <div
            className="w-full max-w-md rounded-[2rem] md:rounded-[2.5rem] bg-white p-6 md:p-8 shadow-2xl"
            onClick={(event) => event.stopPropagation()}
          >
            {!verifyDone ? (
              <>
                <h3 className="text-lg md:text-xl font-display font-bold text-ink mb-2">驗證您的 Email</h3>
                <p className="mb-1 text-xs md:text-sm font-bold text-muted">
                  驗證碼已寄至 <span className="text-ink break-all">{verifyEmail}</span>，10 分鐘內有效。
                </p>
                <p className="mb-4 md:mb-5 text-[10px] md:text-xs text-muted">若未收到，請檢查垃圾郵件匣。</p>

                <div className="relative mb-4">
                  <div className="absolute inset-y-0 left-0 pl-3 md:pl-4 flex items-center pointer-events-none text-muted">
                    <Hash size={16} className="md:w-[18px] md:h-[18px]" />
                  </div>
                  <input
                    type="text"
                    value={verifyCode}
                    onChange={(event) => setVerifyCode(event.target.value)}
                    placeholder="請輸入 6 位數驗證碼"
                    inputMode="numeric"
                    autoComplete="one-time-code"
                    className="w-full bg-mist border border-edge rounded-xl md:rounded-2xl py-3 md:py-3.5 pl-10 md:pl-12 pr-4 text-sm outline-none focus:border-brand font-medium"
                  />
                </div>

                {verifyResendMsg && (
                  <div className="mb-4 rounded-xl md:rounded-2xl bg-cream px-4 py-3 text-xs md:text-sm font-bold text-ink">
                    {verifyResendMsg}
                  </div>
                )}

                {verifyError && (
                  <div className="mb-4 rounded-xl md:rounded-2xl border border-red-200 bg-red-50 p-3 md:p-4 text-xs md:text-sm font-bold text-red-700">
                    {verifyError}
                  </div>
                )}

                <div className="flex gap-2 md:gap-3">
                  <button
                    type="button"
                    onClick={handleResendVerification}
                    disabled={verifySubmitting}
                    className="flex-1 rounded-xl md:rounded-2xl border border-edge py-3 text-xs md:text-sm font-bold text-muted transition-colors hover:bg-mist disabled:opacity-50"
                  >
                    重新寄送
                  </button>
                  <button
                    type="button"
                    onClick={handleVerifyCode}
                    disabled={verifySubmitting}
                    className="flex-1 rounded-xl md:rounded-2xl bg-brand py-3 text-xs md:text-sm font-bold text-white transition-colors hover:bg-brand-dark disabled:opacity-50"
                  >
                    {verifySubmitting ? '驗證中...' : '確認驗證'}
                  </button>
                </div>
              </>
            ) : (
              <>
                <div className="mb-4 flex justify-center">
                  <CheckCircle2 size={32} className="text-[#6BBF6B] md:w-10 md:h-10" />
                </div>
                <h3 className="text-lg md:text-xl font-display font-bold text-ink mb-2 text-center">驗證成功！</h3>
                <p className="mb-5 md:mb-6 text-xs md:text-sm font-bold text-muted text-center">
                  您的廠商帳號已完成信箱驗證，請重新登入。
                </p>
                <button
                  type="button"
                  onClick={() => {
                    closeVerifyModal()
                    setIsLogin(true)
                    setError('')
                    setForm((previous) => ({ ...previous, password: '' }))
                  }}
                  className="w-full rounded-xl md:rounded-2xl bg-brand py-3 text-xs md:text-sm font-bold text-white transition-colors hover:bg-brand-dark"
                >
                  返回登入
                </button>
              </>
            )}
          </div>
        </div>
      )}
    </div>
  )
}