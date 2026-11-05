import React, { useEffect, useState } from 'react';
import { AlertCircle, Banknote, Download, FileText, Loader2, ShieldCheck, Upload, X } from 'lucide-react';
import api from '../api/index';
import { getErrorMessage } from '../errorMessage';
import { formatFileSize } from '../privateFile';
import BankCodeInput from '../BankCodeInput';
import { BANKS, bankLabel } from '../bankCodes';

// 跟後端 api/tax_form_files.py 的限制一致；後端會再檢查一次檔案內容
const MAX_FILE_BYTES = 10 * 1024 * 1024;
const ALLOWED_EXTENSIONS = ['pdf', 'jpg', 'jpeg', 'png'];

function validateFile(file) {
  if (!file) return '請選擇簽署好的勞務報酬單檔案';
  const ext = file.name.includes('.') ? file.name.split('.').pop().toLowerCase() : '';
  if (!ALLOWED_EXTENSIONS.includes(ext)) return '只接受 PDF、JPG、PNG 檔';
  if (file.size > MAX_FILE_BYTES) return '檔案太大，請上傳 10 MB 以內的檔案';
  return '';
}

// isResubmit：true 代表在修正一張被退回的單——重新提交時會把退回期間新累積的
// 未申報分潤一併併入這張單，amount 是併入後的總額，mergeAmount 是其中新併入的
// 那部分金額（> 0 時代表金額跟退回當時不一樣了）；false 代表要開一張全新的單，
// 金額是目前所有還沒申報過的分潤加總。
export default function TaxFormModal({ amount, isResubmit, rejectReason, mergeAmount, userId, onClose, onSubmitted }) {
  const [file, setFile] = useState(null);
  const [error, setError] = useState('');
  const [submitting, setSubmitting] = useState(false);
  // 後端只回傳遮蔽後的帳號。有存過帳戶就預設沿用；沒有或改用新帳戶才要輸入
  const [savedBank, setSavedBank] = useState({ code: '', masked: '' });
  const [useSaved, setUseSaved] = useState(false);
  const [bankCode, setBankCode] = useState('');
  const [bankAccount, setBankAccount] = useState('');
  const [bankPassword, setBankPassword] = useState('');
  const [bankLoading, setBankLoading] = useState(true);

  useEffect(() => {
    let cancelled = false;
    api.get('/koc/mission/taxFormData', { params: { User_id: userId } })
      .then((res) => {
        if (cancelled || !res.data?.success) return;
        const masked = res.data.bank_account_masked || '';
        setSavedBank({ code: res.data.bank_code || '', masked });
        setUseSaved(Boolean(masked));
      })
      .catch(() => {})
      .finally(() => { if (!cancelled) setBankLoading(false); });
    return () => { cancelled = true; };
  }, [userId]);

  const handleSubmit = async () => {
    const message = validateFile(file);
    if (message) {
      setError(message);
      return;
    }
    if (!useSaved) {
      if (!BANKS.some((bank) => bank.code === bankCode)) {
        setError('請從清單選擇銀行');
        return;
      }
      if (!bankAccount.trim()) {
        setError('請輸入完整帳戶號碼');
        return;
      }
      if (savedBank.masked && !bankPassword) {
        setError('請輸入目前密碼');
        return;
      }
    }

    try {
      setSubmitting(true);
      setError('');

      const formData = new FormData();
      formData.append('User_id', userId);
      formData.append('file', file);
      if (useSaved) {
        formData.append('Use_saved_bank', 'true');
      } else {
        formData.append('Bank_code', bankCode);
        formData.append('Bank_account', bankAccount.trim());
        formData.append('Current_password', bankPassword);
      }
      // api 預設 Content-Type 是 JSON，axios 會把 FormData 轉成 JSON，所以這裡要明確指定
      const res = await api.post('/koc/mission/submitTaxFormFile', formData, {
        headers: { 'Content-Type': 'multipart/form-data' },
      });

      if (!res.data.success) {
        throw new Error(res.data.err || '送出失敗');
      }

      onSubmitted?.(res.data);
      onClose?.();
    } catch (err) {
      setError(
        getErrorMessage(err, '送出失敗，請稍後再試')
      );
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div
      className="fixed inset-0 bg-ink/50 backdrop-blur-sm flex items-center justify-center z-[100] animate-in fade-in duration-200 p-4 pt-12"
      onClick={onClose}
    >
      <div
        className="bg-white rounded-[1.5rem] md:rounded-[2rem] p-6 md:p-8 max-w-md w-full shadow-2xl animate-in zoom-in-95 duration-300 border border-edge max-h-[85vh] md:max-h-[90vh] overflow-y-auto custom-scrollbar flex flex-col"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-start justify-between mb-1 shrink-0">
          <h3 className="text-base md:text-lg font-bold text-ink pr-4">
            {isResubmit ? '重新上傳勞務報酬單' : '申報勞務報酬單'}
          </h3>
          <button onClick={onClose} className="text-muted hover:text-ink transition-colors -mt-1 -mr-1 p-1">
            <X size={20} className="w-5 h-5 md:w-[22px] md:h-[22px]" />
          </button>
        </div>
        <p className="text-[10px] md:text-xs font-bold text-muted mb-5 md:mb-6 shrink-0">
          {isResubmit ? '上傳修正後的檔案重新送審，會一併併入這段期間新累積的未申報分潤' : '本次申報將涵蓋目前所有還沒申報過的分潤'}
        </p>

        <div className="overflow-y-auto pr-1 shrink">
          {isResubmit && rejectReason && (
            <div className="bg-brand-soft border border-brand/20 rounded-xl md:rounded-2xl p-3.5 md:p-4 mb-4 md:mb-5 text-[11px] md:text-xs text-brand leading-relaxed">
              <span className="font-bold">上次退回原因：</span>
              {rejectReason}
            </div>
          )}

          {isResubmit && mergeAmount > 0 && (
            <div className="bg-amber-50 border border-amber-200 rounded-xl md:rounded-2xl p-3.5 md:p-4 mb-4 md:mb-5 text-[11px] md:text-xs text-amber-800 leading-relaxed">
              將一併併入期間新增加的 <span className="font-bold">NT$ {mergeAmount.toLocaleString()}</span> 未申報分潤，
              金額跟上次退回時不一樣，請先用下方按鈕重新列印、簽署新金額的勞務報酬單再上傳。
            </div>
          )}

          {/* 金額資訊 */}
          <div className="bg-mist rounded-xl md:rounded-2xl p-4 md:p-5 mb-4 md:mb-5 space-y-2 md:space-y-2.5 text-xs md:text-sm">
            <div className="flex justify-between items-center">
              <span className="text-muted font-bold">勞務內容</span>
              <span className="text-ink font-bold">社群行銷推廣服務酬勞</span>
            </div>
            <div className="flex justify-between items-center">
              <span className="text-muted font-bold">申報金額</span>
              <span className="text-brand font-black text-sm md:text-base">
                NT$ {(amount || 0).toLocaleString()}
              </span>
            </div>
          </div>

          {/* 收款帳戶：每次申報都要確認。沿用時畫面只有末五碼，完整帳號由後端帶入勞報單 */}
          <div className="mb-4 md:mb-5">
            <label className="flex items-center gap-1.5 text-[11px] md:text-xs font-bold text-ink mb-1.5 md:mb-2">
              <Banknote size={14} className="text-brand" />
              收款帳戶
            </label>
            <p className="text-[10px] md:text-[11px] text-muted mb-1.5 md:mb-2">
              每次申報都請確認，核准後將依此帳戶匯款，請務必和勞務報酬單上手寫的帳號一致
            </p>

            {savedBank.masked && (
              <label className="flex items-center gap-2 border border-edge rounded-xl px-3 py-2.5 mb-2 text-xs md:text-sm font-bold text-ink cursor-pointer">
                <input
                  type="radio"
                  name="tax-form-bank"
                  checked={useSaved}
                  disabled={bankLoading}
                  onChange={() => setUseSaved(true)}
                />
                <span className="min-w-0">
                  沿用這個帳戶
                  <span className="block text-[11px] md:text-xs font-medium text-muted">
                    {bankLabel(savedBank.code)} {savedBank.masked}
                  </span>
                </span>
              </label>
            )}

            {savedBank.masked && (
              <label className="flex items-center gap-2 border border-edge rounded-xl px-3 py-2.5 text-xs md:text-sm font-bold text-ink cursor-pointer">
                <input
                  type="radio"
                  name="tax-form-bank"
                  checked={!useSaved}
                  disabled={bankLoading}
                  onChange={() => setUseSaved(false)}
                />
                改用新帳戶
              </label>
            )}

            {!useSaved && (
              <div className="grid grid-cols-1 gap-2 mt-2">
                <BankCodeInput
                  value={bankCode}
                  disabled={bankLoading}
                  onChange={setBankCode}
                  placeholder="銀行代碼或名稱"
                  className="w-full border border-edge rounded-xl px-3 py-2.5 text-xs md:text-sm font-bold text-ink outline-none focus:border-brand disabled:opacity-50"
                />
                <input
                  type="text"
                  inputMode="numeric"
                  autoComplete="off"
                  value={bankAccount}
                  disabled={bankLoading}
                  onChange={(e) => setBankAccount(e.target.value.replace(/\D/g, '').slice(0, 50))}
                  placeholder="帳戶號碼"
                  className="w-full border border-edge rounded-xl px-3 py-2.5 text-xs md:text-sm font-bold text-ink outline-none focus:border-brand disabled:opacity-50"
                />
                {savedBank.masked && (
                  <input
                    type="password"
                    autoComplete="current-password"
                    value={bankPassword}
                    disabled={bankLoading}
                    onChange={(e) => setBankPassword(e.target.value)}
                    placeholder="目前密碼（變更帳戶需要驗證）"
                    className="w-full border border-edge rounded-xl px-3 py-2.5 text-xs md:text-sm font-bold text-ink outline-none focus:border-brand disabled:opacity-50"
                  />
                )}
              </div>
            )}
          </div>

          {/* 開啟勞報單列印頁面：瀏覽器直接渲染表單，用「列印/儲存為 PDF」輸出。
              一律連到即時預覽（不帶 formId）：後端的預覽邏輯本來就會在有退回單
              待重新提交時，自動把退回單的金額併入未申報金額，跟這裡顯示的
              申報金額（amount）一致。 */}
          <a
            href="/tax-form-print"
            target="_blank"
            rel="noreferrer"
            className="w-full mb-4 md:mb-5 flex items-center justify-center gap-1.5 md:gap-2 bg-brand text-white py-3 md:py-3.5 rounded-xl md:rounded-2xl font-bold text-xs md:text-sm hover:bg-brand-dark transition-all active:scale-95 shadow-md"
          >
            <Download size={14} className="md:w-4 md:h-4" />
            下載勞務報酬單
          </a>

          {/* 上傳簽好的檔案 */}
          <label className="block text-[11px] md:text-xs font-bold text-ink">
            上傳已簽署之勞務報酬單
          </label>
          <p className="text-[10px] md:text-[11px] text-muted mt-0.5 mb-1.5 md:mb-2">
            支援檔案格式：PDF、JPG、PNG（檔案大小上限為 10 MB）
          </p>
          <label
            className={`flex items-center gap-3 w-full border-2 border-dashed rounded-xl px-4 py-3.5 mb-2 cursor-pointer transition-colors ${
              file ? 'border-brand/40 bg-brand-soft/40' : 'border-edge bg-mist hover:border-brand/40'
            }`}
          >
            <input
              type="file"
              accept=".pdf,.jpg,.jpeg,.png,application/pdf,image/jpeg,image/png"
              className="sr-only"
              onChange={(e) => {
                const picked = e.target.files?.[0] || null;
                setFile(picked);
                setError(picked ? validateFile(picked) : '');
              }}
            />
            {file ? (
              <>
                <FileText size={20} className="text-brand shrink-0" />
                <span className="min-w-0 flex-1">
                  <span className="block truncate text-xs md:text-sm font-bold text-ink">{file.name}</span>
                  <span className="block text-[10px] text-muted">{formatFileSize(file.size)}・點此更換</span>
                </span>
              </>
            ) : (
              <>
                <Upload size={20} className="text-muted shrink-0" />
                <span className="text-xs md:text-sm font-bold text-muted">選擇檔案</span>
              </>
            )}
          </label>
          {error && (
            <p className="text-[10px] md:text-xs font-bold text-brand mb-3">{error}</p>
          )}

          {/* 提示 */}
          <div className="bg-mist border border-edge rounded-xl md:rounded-2xl p-3.5 md:p-4 mb-3 text-[10px] md:text-xs text-muted leading-relaxed flex gap-2">
            <ShieldCheck size={14} className="shrink-0 mt-0.5 md:w-4 md:h-4 text-brand" />
            <span>上傳文件將儲存於平台專屬私有儲存空間，僅限本人及平台授權財務人員存取，不對外公開。</span>
          </div>
          <div className="bg-amber-50 border border-amber-200 rounded-xl md:rounded-2xl p-3.5 md:p-4 mb-5 md:mb-6 text-[10px] md:text-xs text-amber-800 leading-relaxed flex gap-2">
            <AlertCircle size={14} className="shrink-0 mt-0.5 md:w-4 md:h-4" />
            <div>
              <span className="font-bold text-[11px] md:text-xs">注意事項：</span>
              <ol className="list-decimal list-inside mt-1 md:mt-1.5 space-y-0.5 md:space-y-1 pl-1">
                <li>請先點選上方按鈕下載勞務報酬單，列印後親筆簽名。</li>
                <li>上傳前請確認文件內容、簽名及金額均清晰可辨，且文件所載金額須與上方申報金額一致。如資料不符或文件不清晰，平台將退回並要求重新上傳。</li>
              </ol>
            </div>
          </div>
        </div>

        <div className="flex flex-col sm:flex-row gap-2.5 md:gap-3 shrink-0 pt-2">
          <button
            onClick={onClose}
            disabled={submitting}
            className="flex-1 bg-white border border-edge text-muted py-3 md:py-3.5 rounded-xl md:rounded-2xl font-bold text-xs md:text-sm hover:bg-mist hover:text-ink transition-all disabled:opacity-50 order-2 sm:order-1"
          >
            取消
          </button>
          <button
            onClick={handleSubmit}
            disabled={submitting}
            className="flex-1 bg-brand text-white py-3 md:py-3.5 rounded-xl md:rounded-2xl font-bold text-xs md:text-sm hover:bg-brand-dark transition-all active:scale-95 shadow-md disabled:opacity-50 flex items-center justify-center gap-2 order-1 sm:order-2"
          >
            {submitting && <Loader2 size={16} className="animate-spin md:w-[18px] md:h-[18px]" />}
            送出審核
          </button>
        </div>
      </div>
    </div>
  );
}