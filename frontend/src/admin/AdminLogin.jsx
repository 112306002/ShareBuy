import { API_BASE_URL } from '../config';
import React, { useState, useEffect } from "react";
import { clearEmailLink, readEmailFromLink } from "../emailLink";
import { useNavigate } from "react-router-dom";
import { ShieldCheck, Mail, Lock, ArrowRight, KeyRound, ArrowLeft } from 'lucide-react';
import LogoIcon from '../assets/logo.jpg';
import LogoText from '../assets/ShareBuy.png';
import { formatApiError } from '../errorMessage';
import Turnstile from '../authentication/Turnstile';
import { TURNSTILE_NOT_READY_MESSAGE, useTurnstile } from '../authentication/useTurnstile';
import { ADMIN_LOGOUT_REASON_KEY } from './useAdminSessionTimeout';

function InputField({ label, hint, icon: Icon, ...props }) {
  return (
    <div className="mb-4 sm:mb-5">
      <div className="flex justify-between items-end mb-1.5 sm:mb-2">
        <label className="block text-xs sm:text-sm font-bold text-ink tracking-wide">{label}</label>
        {hint && <span className="text-[10px] sm:text-xs font-medium text-muted">{hint}</span>}
      </div>
      <div className="relative group">
        {Icon && (
          <div className="absolute left-3.5 sm:left-4 top-1/2 -translate-y-1/2 text-muted transition-colors duration-300 group-focus-within:text-brand">
            <Icon size={18} strokeWidth={2.5} />
          </div>
        )}
        <input
          {...props}
          className={`w-full rounded-xl sm:rounded-2xl border border-edge bg-white py-3.5 sm:py-4 ${Icon ? 'pl-10 sm:pl-11' : 'px-4 sm:px-5'} pr-4 sm:pr-5 text-sm text-ink shadow-sm outline-none transition-all duration-300 placeholder:text-muted/60 focus:border-brand focus:ring-4 focus:ring-brand/10 hover:border-brand/30`}
        />
      </div>
    </div>
  );
}

export default function AdminLogin() {
  const navigate = useNavigate();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [isLoggingIn, setIsLoggingIn] = useState(false);
  const [loginError, setLoginError] = useState("");
  const loginTurnstile = useTurnstile();
  // 忘記密碼和驗證碼步驟的「重新寄送」共用
  const resetTurnstile = useTurnstile();
  // 閒置或登入時間到被自動登出時，顯示原因（AdminApp 登出前寫進 sessionStorage）
  const [loginNotice, setLoginNotice] = useState(() => {
    try {
      const reason = sessionStorage.getItem(ADMIN_LOGOUT_REASON_KEY) || "";
      sessionStorage.removeItem(ADMIN_LOGOUT_REASON_KEY);
      return reason;
    } catch {
      return "";
    }
  });

  // 'login' | 'mfa'（登入第二步：email 驗證碼） | 'forgot'（輸入信箱） | 'reset'（輸入驗證碼與新密碼）
  // 從忘記密碼信的連結進來：直接跳到輸入驗證碼和新密碼那一步（見 emailLink.js）
  const [linkResetEmail] = useState(() => readEmailFromLink("reset"));
  const [mode, setMode] = useState(linkResetEmail ? "reset" : "login");
  // 登入第二步：密碼正確後後端寄驗證碼，回傳一次性的 challenge（見後端 api/admin_mfa.py）
  const [mfaChallenge, setMfaChallenge] = useState("");
  const [mfaMaskedEmail, setMfaMaskedEmail] = useState("");
  const [mfaCode, setMfaCode] = useState("");
  const [mfaBusy, setMfaBusy] = useState(false);
  const [mfaError, setMfaError] = useState("");
  const [mfaInfo, setMfaInfo] = useState("");
  const [resetEmail, setResetEmail] = useState(linkResetEmail);
  const [resetCode, setResetCode] = useState("");
  const [resetNewPw, setResetNewPw] = useState("");
  const [resetConfirmPw, setResetConfirmPw] = useState("");
  const [resetBusy, setResetBusy] = useState(false);
  const [resetError, setResetError] = useState("");
  const [resetInfo, setResetInfo] = useState("");
  const [resendCooldown, setResendCooldown] = useState(0);

  useEffect(() => {
    clearEmailLink();
  }, []);

  useEffect(() => {
    if (resendCooldown <= 0) return;
    const t = window.setTimeout(() => setResendCooldown((c) => c - 1), 1000);
    return () => window.clearTimeout(t);
  }, [resendCooldown]);

  const goToForgot = () => {
    setResetEmail(email);
    setResetError("");
    setResetInfo("");
    setLoginError("");
    setLoginNotice("");
    setMode("forgot");
  };

  const clearMfa = () => {
    setMfaChallenge("");
    setMfaMaskedEmail("");
    setMfaCode("");
    setMfaError("");
    setMfaInfo("");
  };

  const backToLogin = () => {
    clearMfa();
    setResendCooldown(0);
    setResetCode("");
    setResetNewPw("");
    setResetConfirmPw("");
    setResetError("");
    setResetInfo("");
    setMode("login");
  };

  const sendResetCode = async (e) => {
    if (e) e.preventDefault();
    if (!resetEmail) {
      setResetError("請輸入管理員信箱");
      return;
    }
    if (!resetTurnstile.ready) {
      setResetError(TURNSTILE_NOT_READY_MESSAGE);
      return;
    }
    setResetBusy(true);
    setResetError("");
    try {
      const res = await fetch(`${API_BASE_URL}/api/platform/password/forgot`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ email: resetEmail, turnstileToken: resetTurnstile.token }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok || data.success === false) {
        setResetError(formatApiError(data.err) || "驗證碼寄送失敗，請稍後再試");
        return;
      }
      setResetInfo(data.message || "驗證碼已寄出，請至信箱查看");
      setResendCooldown(60);
      setMode("reset");
    } catch (err) {
      console.error("寄送驗證碼失敗", err);
      setResetError("連線失敗，請稍後再試");
    } finally {
      resetTurnstile.reset();
      setResetBusy(false);
    }
  };

  const submitReset = async (e) => {
    e.preventDefault();
    setResetError("");
    if (!/^\d{6}$/.test(resetCode)) {
      setResetError("請輸入信中的 6 位數驗證碼");
      return;
    }
    if (resetNewPw.length < 8) {
      setResetError("新密碼需至少 8 位");
      return;
    }
    if (resetNewPw !== resetConfirmPw) {
      setResetError("兩次輸入的新密碼不相符");
      return;
    }
    setResetBusy(true);
    try {
      const res = await fetch(`${API_BASE_URL}/api/platform/password/reset`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ email: resetEmail, code: resetCode, new_password: resetNewPw }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok || data.success === false) {
        setResetError(formatApiError(data.err) || "密碼重設失敗");
        return;
      }
      setEmail(resetEmail);
      setPassword("");
      backToLogin();
      setLoginNotice("密碼已重設，請用新密碼登入");
    } catch (err) {
      console.error("重設密碼失敗", err);
      setResetError("連線失敗，請稍後再試");
    } finally {
      setResetBusy(false);
    }
  };

  const handleLogin = async (e) => {
    e.preventDefault();
    if (!loginTurnstile.ready) {
      setLoginError(TURNSTILE_NOT_READY_MESSAGE);
      return;
    }
    setIsLoggingIn(true);
    setLoginError("");
    setLoginNotice("");
    // token 只能用一次，送出後就換一個新的
    const turnstileToken = loginTurnstile.token;
    loginTurnstile.reset();

    try {
      const res = await fetch(`${API_BASE_URL}/api/platform/login`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ Email: email, Password: password, turnstileToken }),
      });
      const data = await res.json();

      if (!res.ok || data.success === false) {
        setLoginError(formatApiError(data.err) || "帳號或密碼錯誤");
        setIsLoggingIn(false);
        return;
      }

      // 後端沒開兩步驟驗證（ADMIN_MFA_ENABLED）時，密碼正確就直接拿到 token
      if (!data.mfa_required) {
        completeLogin(data);
        return;
      }

      // 密碼正確，後端已寄出驗證碼：進入第二步
      setMfaChallenge(data.challenge);
      setMfaMaskedEmail(data.masked_email || "");
      setMfaCode("");
      setMfaError("");
      setMfaInfo("");
      setResendCooldown(data.resend_cooldown || 60);
      setPassword("");
      setMode("mfa");
      setIsLoggingIn(false);
    } catch (err) {
      console.error("登入失敗", err);
      setLoginError("連線失敗，請稍後再試");
      setIsLoggingIn(false);
    }
  };

  const completeLogin = (data) => {
    // 後端簽發的登入 token，之後每個平台 API 都會帶上（見 authSession.js）
    localStorage.setItem('admin_token', data.token);
    localStorage.setItem('admin_email', data.Email);
    localStorage.setItem('admin_id', String(data.Admin_id));
    localStorage.setItem('admin_role', data.Role);
    // 撥款電子簽核視窗的簽署聲明會帶出管理員姓名
    localStorage.setItem('admin_name', data.Name || '');

    navigate('/admin');
  };

  // challenge 作廢（錯太多次、過期、重寄次數用完）：回到第一步重新輸入密碼
  const restartLogin = (message) => {
    backToLogin();
    setLoginError(message);
  };

  const submitMfa = async (e) => {
    e.preventDefault();
    setMfaError("");
    if (!/^\d{6}$/.test(mfaCode)) {
      setMfaError("請輸入信中的 6 位數驗證碼");
      return;
    }
    setMfaBusy(true);
    try {
      const res = await fetch(`${API_BASE_URL}/api/platform/login/verify`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ challenge: mfaChallenge, code: mfaCode }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok || data.success === false) {
        const message = formatApiError(data.err) || "驗證失敗，請稍後再試";
        if (data.restart) {
          restartLogin(message);
        } else {
          setMfaError(message);
          setMfaCode("");
        }
        return;
      }
      completeLogin(data);
    } catch (err) {
      console.error("登入驗證失敗", err);
      setMfaError("連線失敗，請稍後再試");
    } finally {
      setMfaBusy(false);
    }
  };

  const resendMfaCode = async () => {
    setMfaBusy(true);
    setMfaError("");
    setMfaInfo("");
    try {
      const res = await fetch(`${API_BASE_URL}/api/platform/login/resend`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ challenge: mfaChallenge }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok || data.success === false) {
        const message = formatApiError(data.err) || "驗證碼寄送失敗，請稍後再試";
        if (data.restart) {
          restartLogin(message);
        } else {
          setMfaError(message);
        }
        return;
      }
      setMfaCode("");
      setMfaInfo("新的驗證碼已寄出，舊的驗證碼已失效");
      setResendCooldown(data.resend_cooldown || 60);
    } catch (err) {
      console.error("重新寄送登入驗證碼失敗", err);
      setMfaError("連線失敗，請稍後再試");
    } finally {
      setMfaBusy(false);
    }
  };

  return (
    <div className="flex min-h-screen font-sans animate-in fade-in duration-700 bg-cream md:bg-white">
      
      {/* =========================================
          左側品牌形象區
      ========================================== */}
      <div className="hidden md:flex md:w-1/3 bg-brand-pale text-brand-dark relative overflow-hidden flex-col justify-between p-8 lg:p-12">
        
        {/* 頂部 Logo 與徽章 */}
        <div className="relative z-10 flex flex-col xl:flex-row xl:items-center gap-3">
          <div className="flex items-center gap-3">
            <img 
              src={LogoIcon} 
              alt="ShareBuy Logo" 
              className="w-8 h-8 rounded-full object-cover ring-2 ring-brand/25" 
            />
            <img 
              src={LogoText} 
              alt="ShareBuy Text" 
              className="h-5 lg:h-6 w-auto object-contain translate-y-0.5 mix-blend-multiply" 
            />
          </div>
          <span className="bg-brand text-white text-[9px] px-3 py-1 rounded-full tracking-widest font-bold mt-1 w-fit">
            ADMIN PORTAL
          </span>
        </div>

        <div className="relative z-10 my-auto">
          <h2 className="text-3xl lg:text-4xl xl:text-5xl font-display text-brand-dark leading-[1.25] mb-5 lg:mb-6">
            Behind every <br/>
            <span className="text-gold italic">great campaign</span>.
          </h2>
          <div className="space-y-3">
            <p className="text-brand-dark/80 text-sm lg:text-base leading-relaxed font-medium">
              管理平台營運、確認 KOC 資格、追蹤專案成效。一切盡在掌握之中。
            </p>
          </div>
        </div>

        {/* 底部系統安全宣告 */}
        <div className="relative z-10 flex items-start xl:items-center gap-3 text-brand-dark/70 text-[11px] lg:text-xs font-bold border-t border-brand/20 pt-5">
          <ShieldCheck size={16} className="text-brand flex-shrink-0 mt-0.5 xl:mt-0"/>
          <span>Enterprise-grade Security. <br className="xl:hidden"/>內部授權人員專用。</span>
        </div>
      </div>

      {/* =========================================
          右側：登入操作區
      ========================================== */}
      <div className="w-full md:w-2/3 bg-cream flex flex-col justify-center items-center p-6 sm:p-10 lg:p-16 relative">
        
        <div className="w-full max-w-sm sm:max-w-md">
          {/* 表單頂部標題區 */}
          <div className="mb-8 sm:mb-10">
            <div className="flex items-center gap-3 mb-6 sm:mb-8">
              <img 
                src={LogoIcon} 
                alt="ShareBuy Logo" 
                className="h-12 w-12 sm:h-14 sm:w-14 object-cover rounded-xl sm:rounded-2xl shadow-sm" 
              />
              <img 
                src={LogoText} 
                alt="ShareBuy Text" 
                className="h-6 w-auto object-contain md:hidden mix-blend-multiply" 
              />
            </div>
            <h2 className="text-2xl sm:text-3xl font-display font-black text-ink mb-2 sm:mb-3">
              {mode === "login" && "系統授權登入"}
              {mode === "mfa" && "登入驗證"}
              {(mode === "forgot" || mode === "reset") && "重設管理員密碼"}
            </h2>
            <p className="text-muted font-bold text-xs sm:text-sm tracking-wide">
              {mode === "login" && "請輸入您的管理員專屬憑證以繼續"}
              {mode === "mfa" && `驗證碼已寄到 ${mfaMaskedEmail || "您的管理員信箱"}，10 分鐘內有效`}
              {mode === "forgot" && "輸入管理員信箱，我們會寄送 6 位數驗證碼給您"}
              {mode === "reset" && "輸入信中的驗證碼並設定新密碼"}
            </p>
          </div>

          {mode === "login" && (
            <form onSubmit={handleLogin} className="space-y-3 sm:space-y-4">
              <InputField
                label="管理員信箱"
                icon={Mail}
                type="email"
                placeholder="admin@koc.com"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                autoComplete="username"
                required
              />

              <InputField
                label="密碼"
                icon={Lock}
                type="password"
                placeholder="••••••••"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                autoComplete="current-password"
                required
              />

              <div className="flex justify-end -mt-2">
                <button
                  type="button"
                  onClick={goToForgot}
                  className="text-xs sm:text-sm font-bold text-muted hover:text-brand transition-colors focus:outline-none focus-visible:underline"
                >
                  忘記密碼？
                </button>
              </div>

              {loginNotice && (
                <div className="text-xs sm:text-sm font-bold text-[#3F6B3A] bg-[#EEF4EC] border border-[#3F6B3A]/20 rounded-xl px-4 py-3">
                  {loginNotice}
                </div>
              )}

              <Turnstile {...loginTurnstile.props} className="" />

              {loginError && (
                <div className="text-xs sm:text-sm font-bold text-brand bg-brand-soft border border-brand/20 rounded-xl px-4 py-3">
                  {loginError}
                </div>
              )}

              <button 
                type="submit"
                disabled={isLoggingIn}
                className="mt-6 sm:mt-8 w-full rounded-xl sm:rounded-2xl bg-brand py-4 sm:py-[18px] text-xs sm:text-sm font-bold tracking-[0.1em] text-white shadow-[0_8px_20px_rgba(26,26,24,0.15)] transition-all hover:-translate-y-1 hover:shadow-[0_12px_25px_rgba(110,100,175,0.25)] hover:bg-brand-dark active:translate-y-0 flex items-center justify-center gap-2 disabled:opacity-70 disabled:hover:translate-y-0"
              >
                {isLoggingIn ? '驗證憑證中...' : '進入後台系統'} 
                {!isLoggingIn && <ArrowRight size={16} />}
              </button>
            </form>
          )}

          {mode === "mfa" && (
            <form onSubmit={submitMfa} className="space-y-3 sm:space-y-4">
              <InputField
                label="登入驗證碼"
                hint={
                  <button
                    type="button"
                    onClick={resendMfaCode}
                    disabled={resendCooldown > 0 || mfaBusy}
                    className="font-bold text-brand disabled:text-muted disabled:cursor-not-allowed"
                  >
                    {resendCooldown > 0 ? `${resendCooldown} 秒後可重新寄送` : '重新寄送'}
                  </button>
                }
                icon={KeyRound}
                type="text"
                inputMode="numeric"
                maxLength={6}
                placeholder="6 位數字"
                value={mfaCode}
                onChange={(e) => setMfaCode(e.target.value.replace(/\D/g, ''))}
                autoComplete="one-time-code"
                autoFocus
                required
              />

              {mfaInfo && (
                <div className="text-xs sm:text-sm font-bold text-[#3F6B3A] bg-[#EEF4EC] border border-[#3F6B3A]/20 rounded-xl px-4 py-3">
                  {mfaInfo}
                </div>
              )}

              {mfaError && (
                <div className="text-xs sm:text-sm font-bold text-brand bg-brand-soft border border-brand/20 rounded-xl px-4 py-3">
                  {mfaError}
                </div>
              )}

              <p className="text-[11px] sm:text-xs font-medium text-muted leading-relaxed">
                如果您沒有登入卻收到驗證碼信，代表密碼可能已外洩，請立即重設密碼並通知超級管理員。
              </p>

              <button
                type="submit"
                disabled={mfaBusy}
                className="mt-6 sm:mt-8 w-full rounded-xl sm:rounded-2xl bg-brand py-4 sm:py-[18px] text-xs sm:text-sm font-bold tracking-[0.1em] text-white shadow-[0_8px_20px_rgba(26,26,24,0.15)] transition-all hover:bg-brand-dark flex items-center justify-center gap-2 disabled:opacity-70"
              >
                {mfaBusy ? '驗證中...' : '驗證並登入'}
                {!mfaBusy && <ArrowRight size={16} />}
              </button>

              <button
                type="button"
                onClick={backToLogin}
                className="w-full flex items-center justify-center gap-1.5 text-xs sm:text-sm font-bold text-muted hover:text-ink transition-colors py-2"
              >
                <ArrowLeft size={14} /> 返回登入
              </button>
            </form>
          )}

          {mode === "forgot" && (
            <form onSubmit={sendResetCode} className="space-y-3 sm:space-y-4">
              <InputField
                label="管理員信箱"
                icon={Mail}
                type="email"
                placeholder="admin@koc.com"
                value={resetEmail}
                onChange={(e) => setResetEmail(e.target.value)}
                autoComplete="username"
                required
              />

              <Turnstile {...resetTurnstile.props} className="" />

              {resetError && (
                <div className="text-xs sm:text-sm font-bold text-brand bg-brand-soft border border-brand/20 rounded-xl px-4 py-3">
                  {resetError}
                </div>
              )}

              <button
                type="submit"
                disabled={resetBusy}
                className="mt-6 sm:mt-8 w-full rounded-xl sm:rounded-2xl bg-brand py-4 sm:py-[18px] text-xs sm:text-sm font-bold tracking-[0.1em] text-white shadow-[0_8px_20px_rgba(26,26,24,0.15)] transition-all hover:bg-brand-dark flex items-center justify-center gap-2 disabled:opacity-70"
              >
                {resetBusy ? '寄送中...' : '寄送驗證碼'}
              </button>

              <button
                type="button"
                onClick={backToLogin}
                className="w-full flex items-center justify-center gap-1.5 text-xs sm:text-sm font-bold text-muted hover:text-ink transition-colors py-2"
              >
                <ArrowLeft size={14} /> 返回登入
              </button>
            </form>
          )}

          {mode === "reset" && (
            <form onSubmit={submitReset} className="space-y-3 sm:space-y-4">
              {resetInfo && (
                <div className="text-xs sm:text-sm font-bold text-muted bg-white border border-edge rounded-xl px-4 py-3">
                  {resetInfo}
                </div>
              )}

              <InputField
                label="驗證碼"
                hint={
                  <button
                    type="button"
                    onClick={() => sendResetCode()}
                    disabled={resendCooldown > 0 || resetBusy}
                    className="font-bold text-brand disabled:text-muted disabled:cursor-not-allowed"
                  >
                    {resendCooldown > 0 ? `${resendCooldown} 秒後可重新寄送` : '重新寄送'}
                  </button>
                }
                icon={KeyRound}
                type="text"
                inputMode="numeric"
                maxLength={6}
                placeholder="6 位數字"
                value={resetCode}
                onChange={(e) => setResetCode(e.target.value.replace(/\D/g, ''))}
                autoComplete="one-time-code"
                required
              />

              {/* 重新寄送驗證碼也要過機器人驗證，可以重寄時才顯示 */}
              {resendCooldown <= 0 && <Turnstile {...resetTurnstile.props} className="" />}

              <InputField
                label="新密碼"
                hint="至少 8 個字元"
                icon={Lock}
                type="password"
                placeholder="••••••••"
                value={resetNewPw}
                onChange={(e) => setResetNewPw(e.target.value)}
                autoComplete="new-password"
                required
              />

              <InputField
                label="確認新密碼"
                icon={Lock}
                type="password"
                placeholder="••••••••"
                value={resetConfirmPw}
                onChange={(e) => setResetConfirmPw(e.target.value)}
                autoComplete="new-password"
                required
              />

              {resetError && (
                <div className="text-xs sm:text-sm font-bold text-brand bg-brand-soft border border-brand/20 rounded-xl px-4 py-3">
                  {resetError}
                </div>
              )}

              <button
                type="submit"
                disabled={resetBusy}
                className="mt-6 sm:mt-8 w-full rounded-xl sm:rounded-2xl bg-brand py-4 sm:py-[18px] text-xs sm:text-sm font-bold tracking-[0.1em] text-white shadow-[0_8px_20px_rgba(26,26,24,0.15)] transition-all hover:bg-brand-dark flex items-center justify-center gap-2 disabled:opacity-70"
              >
                {resetBusy ? '重設中...' : '重設密碼'}
              </button>

              <button
                type="button"
                onClick={backToLogin}
                className="w-full flex items-center justify-center gap-1.5 text-xs sm:text-sm font-bold text-muted hover:text-ink transition-colors py-2"
              >
                <ArrowLeft size={14} /> 返回登入
              </button>
            </form>
          )}

          {/* 底部提示語 */}
          <div className="mt-10 sm:mt-12 text-center">
            <span className="text-[10px] sm:text-xs font-bold text-muted">
              如遇登入異常，請透過內部 Slack 聯繫 IT 部門。
            </span>
          </div>
        </div>
      </div>

    </div>
  );
}