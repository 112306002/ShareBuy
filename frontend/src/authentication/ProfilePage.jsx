import React, { useState, useEffect } from "react";
import { X } from "lucide-react";
import { clearEmailLink, readEmailFromLink } from "../emailLink";
import api from '../api/index';
import { formatApiError } from '../errorMessage';
import BankCodeInput from '../BankCodeInput';
import EmailChangeVerify from '../EmailChangeVerify';
import { setToken } from '../authSession';
import { BANKS } from '../bankCodes';

function Field({ label, value, onChange, disabled, type = "text", placeholder }) {
  return (
    <div>
      <label className="mb-1.5 md:mb-2 block text-[11px] md:text-xs font-bold tracking-wider text-muted uppercase">
        {label}
      </label>
      <input
        type={type}
        value={value}
        onChange={(e) => onChange(e.target.value)}
        disabled={disabled}
        placeholder={placeholder}
        className={`w-full rounded-xl md:rounded-2xl border px-4 md:px-5 py-3 md:py-3.5 text-xs md:text-sm outline-none transition-all ${
          disabled 
            ? "bg-cream border-edge text-muted cursor-not-allowed opacity-80" 
            : "bg-white border-edge text-ink focus:border-brand focus:ring-4 focus:ring-brand/10 shadow-sm"
        }`}
      />
    </div>
  );
}

// KOC 推廣代號：組進之後核准任務的專屬優惠碼（SB-活動縮寫-代號-隨機碼），獨立儲存，
// 不跟著上面的「編輯資料」走；已經發出去的優惠碼不會改
function PromoHandleSection({ userId, initial, onSaved }) {
  const [saved, setSaved] = useState(initial);
  const [value, setValue] = useState(initial);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const handle = value.trim().toUpperCase();

  const save = async () => {
    setSaving(true);
    setError("");
    try {
      const res = await api.post('/koc/profile/promoHandle', { user_id: userId, promo_handle: handle });
      setSaved(res.data.promo_handle);
      setValue(res.data.promo_handle);
      onSaved(res.data.promo_handle ? "✓ 推廣代號已儲存" : "✓ 已取消推廣代號");
    } catch (err) {
      setError(formatApiError(err.response?.data?.err) || "儲存失敗，請稍後再試");
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="mb-8 md:mb-10">
      <div className="flex flex-col sm:flex-row gap-3 sm:items-end">
        <div className="flex-1">
          <Field
            label="推廣代號（3–10 個英文或數字）"
            value={value}
            onChange={(v) => setValue(v.replace(/[^A-Za-z0-9]/g, "").slice(0, 10))}
            placeholder="例如 AMY"
          />
        </div>
        <button
          type="button"
          onClick={save}
          disabled={saving || handle === saved}
          className="rounded-xl md:rounded-2xl bg-brand px-6 py-3 md:py-3.5 text-xs md:text-sm font-bold text-white hover:bg-brand-dark disabled:opacity-50"
        >
          {saving ? "儲存中..." : "儲存代號"}
        </button>
      </div>
      {error && <p className="mt-2 text-xs font-bold text-[#D93025]">{error}</p>}
      <p className="mt-2 text-[11px] md:text-xs text-muted leading-relaxed">
        之後核准的任務，專屬優惠碼會長這樣：
        <span className="font-bold text-ink"> SB-TEA-{handle || "隨機3碼"}-3X</span>
        （TEA 是活動縮寫，最後 2 碼隨機）。沒設定的話這段用隨機碼；已經發出的優惠碼不會改變。
      </p>
    </div>
  );
}

// 🟢 新增 isKOC prop，預設為 false (一般消費者)
export default function ProfileInfo({ isKOC = false }) {
  const user_id = localStorage.getItem('userId'); // 每次渲染重新讀取，避免登入前就被凍結
  const [editing, setEditing] = useState(false);
  const [loading, setLoading] = useState(true);
  const [toast, setToast] = useState({ show: false, message: "" });

  // 🟢 擴充 form state，加入社群媒體欄位
  const [form, setForm] = useState({
    displayName: "",
    realName: "",
    phone: "",
    email: "",
    address: "",
    bankCode: "",
    bankAccount: "",
    fbUrl: "",
    igUsername: "",
    threadsUsername: "",
  });
  // 後端只回傳遮蔽後的帳號；要按「變更銀行帳戶」、輸入密碼才能改
  const [savedBank, setSavedBank] = useState({ code: "", masked: "" });
  const [changingBank, setChangingBank] = useState(false);
  const [bankPassword, setBankPassword] = useState("");
  const bankEditable = editing && changingBank;
  // 改 Email 要重新輸入密碼：Email 是忘記密碼的收件地址
  const [savedEmail, setSavedEmail] = useState("");
  const [emailPassword, setEmailPassword] = useState("");
  // 從變更 Email 驗證信的連結進來：直接顯示輸入驗證碼的區塊（見 emailLink.js）
  const [pendingEmail, setPendingEmail] = useState(() => readEmailFromLink("email-change"));
  useEffect(() => {
    clearEmailLink();
  }, []);
  const [promoHandle, setPromoHandle] = useState("");
  const emailChanged = Boolean(form.email.trim()) && form.email.trim().toLowerCase() !== savedEmail.trim().toLowerCase();

  const stopChangingBank = (bank = savedBank) => {
    setForm((f) => ({ ...f, bankCode: bank.code, bankAccount: "" }));
    setBankPassword("");
    setChangingBank(false);
  };

  // 頁面載入時撈個人資料
  useEffect(() => {
    const fetchProfile = async () => {
      setLoading(true);
      try {
        const res = await api.get('/koc/profile/getProfile', {
          params: { user_id }
        });
        if (res.data.success) {
          setForm({
            displayName: res.data.display_name || '',
            realName: res.data.real_name || '',
            phone: res.data.phone || '',
            email: res.data.email || '',
            address: res.data.address || '',
            bankCode: res.data.bank_number || '',
            bankAccount: '',
            fbUrl: res.data.fb_account || '',
            igUsername: res.data.ig_account || '',
            threadsUsername: res.data.threads_account || '',
          });
          setSavedBank({ code: res.data.bank_number || '', masked: res.data.bank_account_masked || '' });
          setSavedEmail(res.data.email || '');
          setPromoHandle(res.data.promo_handle || '');
        }
      } catch (err) {
        console.error('載入個人資料失敗', err);
      } finally {
        setLoading(false);
      }
    };
    fetchProfile();
  }, []);

  const showToast = (message) => {
    setToast({ show: true, message });
    window.setTimeout(() => setToast((t) => ({ ...t, show: false })), 2600);
  };

  // 確認更新：打 update_koc_profile API
  const handleUpdate = async () => {
    if (bankEditable && (!BANKS.some((bank) => bank.code === form.bankCode) || !form.bankAccount.trim() || !bankPassword)) {
      showToast("✗ 請從清單選擇銀行，並輸入完整帳戶號碼和目前密碼");
      return;
    }
    if (emailChanged && !bankPassword && !emailPassword) {
      showToast("✗ 變更 Email 請輸入目前密碼");
      return;
    }
    try {
      const res = await api.post('/koc/profile/updateProfile', {
        user_id: user_id,
        display_name: form.displayName,
        user_name: form.realName,
        phone: form.phone,
        email: form.email,
        address: form.address,
        ...(bankEditable
          ? { bank_number: form.bankCode, bank_account: form.bankAccount.trim() }
          : {}),
        ...(bankEditable || emailChanged ? { current_password: bankPassword || emailPassword } : {}),
        fb_account: form.fbUrl,       
        ig_account: form.igUsername,  
        threads_account: form.threadsUsername,  
      });

      if (res.data.success) {
        showToast("✓ 資料已更新");
        setEditing(false);
        setEmailPassword("");
        if (res.data.email_pending) {
          // Email 要等新信箱的驗證碼確認後才變更，欄位先顯示原本的
          setPendingEmail(res.data.email_pending);
          setForm((f) => ({ ...f, email: savedEmail }));
          showToast("✓ 資料已更新，請到新信箱收驗證碼完成 Email 變更");
        }
        if (bankEditable) {
          const account = form.bankAccount.trim();
          const bank = { code: form.bankCode, masked: account.length > 5 ? `****${account.slice(-5)}` : "****" };
          setSavedBank(bank);
          stopChangingBank(bank);
        }
      } else {
        showToast("✗ 更新失敗：" + (formatApiError(res.data.err) || '請稍後再試'));
      }
    } catch (err) {
      console.error('更新失敗', err);
      showToast("✗ 更新失敗：" + (formatApiError(err.response?.data?.err) || '請稍後再試'));
    }
  };

  const clearAll = () => {
    setForm({ 
      displayName: "", realName: "", phone: "", email: "", address: "", 
      bankCode: bankEditable ? "" : form.bankCode, bankAccount: "", fbUrl: "", igUsername: "", threadsUsername: "" 
    });
    showToast("已清空所有欄位");
  };

  if (loading) return (
    <div className="flex items-center justify-center py-20 text-muted font-bold text-sm md:text-base">
      載入中...
    </div>
  );

  return (
    // [RWD 優化] 手機版 p-4 內距
    <div className="animate-in fade-in duration-500 max-w-4xl p-4 md:p-0 mx-auto pb-12">
      
      {/* [RWD 優化] 手機版標題與按鈕改為上下疊加 (flex-col)，按鈕滿版寬度 */}
      <div className="mb-6 md:mb-8 flex flex-col sm:flex-row items-start sm:items-center justify-between gap-4 sm:gap-0">
        <h2 className="text-2xl md:text-[28px] font-display font-bold text-ink">個人資訊</h2>
        <button
          onClick={() => {
            if (editing && changingBank) stopChangingBank();
            if (editing) {
              setForm((f) => ({ ...f, email: savedEmail }));
              setEmailPassword("");
            }
            setEditing(!editing);
          }}
          className={`w-full sm:w-auto rounded-xl md:rounded-full px-8 py-3 text-xs md:text-sm font-bold transition-all shadow-sm ${
            editing
              ? "bg-brand text-white"
              : "bg-white border border-edge text-muted hover:text-ink hover:bg-cream"
          }`}
        >
          {editing ? "取消編輯" : "編輯資料"}
        </button>
      </div>

      {/* 白色底層卡片 */}
      {/* [RWD 優化] 手機版縮小內距 p-6，圓角縮小 */}
      <div className="bg-white rounded-2xl md:rounded-[2.5rem] p-6 md:p-10 border border-edge shadow-sm">
        
        {/* =========================================
            帳戶資料區塊 (所有人皆可見)
        ========================================== */}
        <h3 className="mb-6 md:mb-8 text-base md:text-lg font-bold text-ink flex items-center gap-2 md:gap-3">
          <span className="w-1.5 h-5 md:h-6 bg-brand rounded-full inline-block"></span>
          帳戶資料
        </h3>
        
        <div className="grid grid-cols-1 gap-4 md:gap-6 mb-4 md:mb-6">
          <Field
            label="顯示名稱"
            value={form.displayName}
            onChange={(v) => setForm({ ...form, displayName: v })}
            disabled={!editing}
            placeholder="顯示名稱"
          />
          <Field
            label="真實姓名"
            value={form.realName}
            onChange={(v) => setForm({ ...form, realName: v })}
            disabled={!editing}
            placeholder="真實姓名"
          />
        </div>

        <div className="grid grid-cols-1 gap-4 md:gap-6 mb-4 md:mb-6">
          <Field
            label="手機號碼"
            type="tel"
            value={form.phone}
            onChange={(v) => setForm({ ...form, phone: v })}
            disabled={!editing}
            placeholder="手機號碼"
          />
          <Field
            label="電子郵件"
            type="email"
            value={form.email}
            onChange={(v) => setForm({ ...form, email: v })}
            disabled={!editing}
            placeholder="電子郵件"
          />
          {pendingEmail && (
            <div className="md:col-span-2">
              <EmailChangeVerify
                pendingEmail={pendingEmail}
                onCancel={() => setPendingEmail("")}
                onConfirm={async (code) => {
                  try {
                    const res = await api.post('/user/email/confirm', { user_id, code });
                    setToken("user", res.data.token);
                    setSavedEmail(res.data.email);
                    setForm((f) => ({ ...f, email: res.data.email }));
                    setPendingEmail("");
                    showToast("✓ Email 已變更，其他裝置的登入已失效");
                  } catch (err) {
                    throw new Error(formatApiError(err.response?.data?.err) || "驗證失敗，請稍後再試");
                  }
                }}
              />
            </div>
          )}
          {editing && emailChanged && (
            <Field
              label="目前密碼（變更 Email 需要驗證）"
              type="password"
              value={emailPassword}
              onChange={setEmailPassword}
              placeholder="請輸入登入密碼"
            />
          )}
        </div>

        <div className="mb-6 md:mb-10">
          <Field
            label="通訊地址"
            value={form.address}
            onChange={(v) => setForm({ ...form, address: v })}
            disabled={!editing}
            placeholder="請輸入完整地址"
          />
        </div>

        {isKOC && (
          <div className="animate-in fade-in slide-in-from-top-4 duration-500">
            <div className="my-8 md:my-10 h-px w-full bg-edge" />

            <h3 className="mb-6 md:mb-8 text-base md:text-lg font-bold text-ink flex items-center gap-2 md:gap-3">
              <span className="w-1.5 h-5 md:h-6 bg-brand rounded-full inline-block"></span>
              推廣代號
            </h3>
            <PromoHandleSection userId={user_id} initial={promoHandle} onSaved={showToast} />

            <div className="my-8 md:my-10 h-px w-full bg-edge" />

            <h3 className="mb-6 md:mb-8 text-base md:text-lg font-bold text-ink flex items-center gap-2 md:gap-3">
              <span className="w-1.5 h-5 md:h-6 bg-brand rounded-full inline-block"></span>
              社群帳號
            </h3>
            
            <div className="grid grid-cols-1 gap-4 md:gap-6 md:grid-cols-3 mb-8 md:mb-10">
              <Field
                label="FB"
                type="url"
                value={form.fbUrl}
                onChange={(v) => setForm({ ...form, fbUrl: v })}
                disabled={!editing}
                placeholder="個人首頁網址"
              />
              <Field
                label="IG"
                value={form.igUsername}
                onChange={(v) => setForm({ ...form, igUsername: v })}
                disabled={!editing}
                placeholder="@username"
              />
              <Field
                label="THREADS"
                value={form.threadsUsername}
                onChange={(v) => setForm({ ...form, threadsUsername: v })}
                disabled={!editing}
                placeholder="@username"
              />
            </div>

            <div className="my-8 md:my-10 h-px w-full bg-edge" />

            <h3 className="mb-6 md:mb-8 text-base md:text-lg font-bold text-ink flex items-center gap-2 md:gap-3">
              <span className="w-1.5 h-5 md:h-6 bg-brand rounded-full inline-block"></span>
              銀行帳戶
            </h3>
            
            <div className="grid grid-cols-1 gap-4 md:gap-6 md:grid-cols-2 mb-6 md:mb-8">
              <div>
                <label className="mb-1.5 md:mb-2 block text-[11px] md:text-xs font-bold tracking-wider text-muted uppercase">
                  銀行代碼
                </label>
                <BankCodeInput
                  value={form.bankCode}
                  onChange={(code) => setForm((f) => ({ ...f, bankCode: code }))}
                  disabled={!bankEditable}
                  className={`w-full rounded-xl md:rounded-2xl border px-4 md:px-5 py-3 md:py-3.5 text-xs md:text-sm outline-none transition-all ${
                    !bankEditable 
                      ? "bg-cream border-edge text-muted cursor-not-allowed opacity-80" 
                      : "bg-white border-edge text-ink focus:border-brand focus:ring-4 focus:ring-brand/10 shadow-sm"
                  }`}
                />
              </div>

              <Field
                label="帳戶號碼"
                value={bankEditable ? form.bankAccount : savedBank.masked}
                onChange={(v) => setForm({ ...form, bankAccount: v.replace(/\D/g, '').slice(0, 50) })}
                disabled={!bankEditable}
                placeholder={bankEditable ? "請輸入完整帳戶號碼" : "尚未設定"}
              />
              {bankEditable && (
                <Field
                  label="目前密碼（變更銀行帳戶需要驗證）"
                  type="password"
                  value={bankPassword}
                  onChange={setBankPassword}
                  placeholder="請輸入登入密碼"
                />
              )}
            </div>
            {editing && (
              <div className="flex justify-end -mt-2 mb-6 md:mb-8">
                <button
                  type="button"
                  onClick={() => (changingBank ? stopChangingBank() : setChangingBank(true))}
                  className="text-xs md:text-sm font-bold text-brand hover:text-brand-dark"
                >
                  {changingBank ? "取消變更銀行帳戶" : "變更銀行帳戶"}
                </button>
              </div>
            )}
          </div>
        )}

        {/* [RWD 優化] 按鈕區：手機版垂直堆疊，並調整順序讓「確認」在上方 */}
        {editing && (
          <div className="flex flex-col sm:flex-row items-center justify-end gap-4 sm:gap-6 pt-6 mt-6 md:mt-8 border-t border-edge/50 animate-in slide-in-from-bottom-2 duration-300">
            <button
              onClick={handleUpdate}
              className="w-full sm:w-auto rounded-xl md:rounded-full bg-brand px-10 py-3 md:py-3.5 text-xs md:text-sm font-bold text-white transition-all hover:bg-brand-dark active:scale-95 shadow-md order-1 sm:order-2"
            >
              確認更新
            </button>
            
            <button
              onClick={clearAll}
              className="inline-flex items-center gap-2 text-[11px] md:text-sm font-bold text-muted transition-colors hover:text-brand py-2 sm:py-0 order-2 sm:order-1"
            >
              <X size={14} className="md:w-4 md:h-4" strokeWidth={3} />
              全部清空
            </button>
          </div>
        )}
      </div>

      {/* 彈出提示 (Toast) */}
      <div
        className={`fixed bottom-6 md:bottom-10 left-1/2 z-[999] w-max max-w-[calc(100vw-2rem)] text-center -translate-x-1/2 rounded-2xl md:rounded-full bg-ink px-6 md:px-8 py-3 md:py-3.5 text-xs md:text-sm font-bold text-white transition-all duration-300 shadow-xl border border-edge/20 ${
          toast.show ? "translate-y-0 opacity-100" : "translate-y-10 opacity-0 pointer-events-none"
        }`}
      >
        {toast.message}
      </div>
    </div>
  );
}