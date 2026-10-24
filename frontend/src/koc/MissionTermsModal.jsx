import React, { useCallback, useEffect, useRef, useState } from 'react';
import { FileText, X, ChevronsDown } from 'lucide-react';
import api from '../api/index';
import { formatApiError } from '../errorMessage';

// 捲到距離底部這麼近就算讀完，避免不同瀏覽器捲動的小數誤差讓使用者卡住
const BOTTOM_TOLERANCE_PX = 8;

/**
 * 申請推廣任務前的條款視窗：每次申請都會跳出，必須把條款捲到最下方才能勾選同意。
 * 條款內容與版本由後端提供（constants.MISSION_TERMS），同意紀錄由 applyMission 和申請一起寫入資料庫，
 * 後端也會再檢查一次，這個視窗只是使用流程。
 *
 * onConfirm(termsVersion) 由呼叫端送出申請，回傳 Promise；失敗時丟出的錯誤訊息會顯示在視窗內。
 */
export default function MissionTermsModal({ campaignName, onClose, onConfirm }) {
  const [terms, setTerms] = useState(null);
  const [loadError, setLoadError] = useState('');
  const [readToEnd, setReadToEnd] = useState(false);
  const [checked, setChecked] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [submitError, setSubmitError] = useState('');
  const scrollRef = useRef(null);

  useEffect(() => {
    let cancelled = false;
    api.get('/koc/application/missionTerms')
      .then(res => {
        if (cancelled) return;
        if (res.data.success) setTerms(res.data);
        else setLoadError(formatApiError(res.data.err) || '條款載入失敗');
      })
      .catch(() => { if (!cancelled) setLoadError('條款載入失敗，請稍後再試'); });
    return () => { cancelled = true; };
  }, []);

  const checkScrolledToEnd = useCallback(() => {
    const el = scrollRef.current;
    if (!el) return;
    if (el.scrollTop + el.clientHeight >= el.scrollHeight - BOTTOM_TOLERANCE_PX) setReadToEnd(true);
  }, []);

  // 螢幕很高、條款不需要捲動就看得完時，載入後直接算讀完
  useEffect(() => {
    if (terms) checkScrolledToEnd();
  }, [terms, checkScrolledToEnd]);

  const handleConfirm = async () => {
    setSubmitting(true);
    setSubmitError('');
    try {
      await onConfirm(terms.terms_version);
    } catch (err) {
      setSubmitError(err?.message || '申請失敗，請稍後再試');
      setSubmitting(false);
    }
  };

  return (
    <div className="fixed inset-0 bg-ink/60 backdrop-blur-sm flex items-center justify-center z-[120] p-4">
      <div className="relative bg-white rounded-[1.5rem] p-6 xl:p-8 max-w-2xl w-full shadow-2xl border border-edge max-h-[90vh] flex flex-col">
        <button type="button" onClick={onClose} disabled={submitting} className="absolute top-4 right-4 p-1.5 text-muted hover:text-ink">
          <X size={18} />
        </button>
        <div className="flex items-center gap-2.5 mb-2 pr-8">
          <div className="w-9 h-9 rounded-full bg-brand-soft text-brand flex items-center justify-center shrink-0">
            <FileText size={18} />
          </div>
          <h3 className="text-base xl:text-lg font-bold text-ink leading-snug">
            {terms?.title || '推廣任務申請條款'}
          </h3>
        </div>
        {campaignName && (
          <p className="text-xs text-muted mb-3">申請任務：<span className="font-bold text-ink">{campaignName}</span></p>
        )}

        {loadError ? (
          <div className="bg-brand-soft border border-brand/20 rounded-xl p-4 text-sm font-bold text-brand mb-4">{loadError}</div>
        ) : !terms ? (
          <div className="flex-1 min-h-[200px] bg-mist border border-edge rounded-xl animate-pulse mb-4" />
        ) : (
          <div
            ref={scrollRef}
            onScroll={checkScrolledToEnd}
            className="flex-1 min-h-0 overflow-y-auto bg-mist border border-edge rounded-xl p-4 xl:p-5 mb-3 text-[13px] xl:text-sm text-ink leading-relaxed"
          >
            {terms.intro.map((paragraph, index) => (
              <p key={index} className="mb-2.5">{paragraph}</p>
            ))}
            {terms.sections.map(section => (
              <section key={section.title} className="mt-4">
                <h4 className="font-bold text-ink mb-1.5">{section.title}</h4>
                <ol className="list-decimal pl-5 space-y-1.5">
                  {section.items.map((item, index) => <li key={index}>{item}</li>)}
                </ol>
              </section>
            ))}
            <p className="mt-5 pt-3 border-t border-edge text-[11px] text-muted text-center">— 條款結束・版本 {terms.terms_version} —</p>
          </div>
        )}

        {terms && !readToEnd && (
          <p className="flex items-center justify-center gap-1 text-[11px] xl:text-xs font-bold text-brand mb-3">
            <ChevronsDown size={14} /> 請將條款捲動至最下方，閱讀完畢後才能勾選同意
          </p>
        )}

        <label className={`flex items-start gap-2.5 bg-mist border border-edge rounded-xl p-3 mb-4 ${readToEnd ? 'cursor-pointer' : 'cursor-not-allowed opacity-50'}`}>
          <input
            type="checkbox"
            checked={checked}
            disabled={!readToEnd || submitting}
            onChange={e => setChecked(e.target.checked)}
            className="mt-0.5 w-4 h-4 accent-brand shrink-0"
          />
          <span className="text-xs xl:text-sm font-bold text-ink">
            我已閱讀並同意《ShareBuy 分享夥伴推廣任務申請暨內容責任確認條款》及本次活動之推廣要求。
          </span>
        </label>

        {submitError && (
          <div className="mb-4 bg-brand-soft border border-brand/20 rounded-xl p-3 text-xs font-bold text-brand">{submitError}</div>
        )}

        <div className="flex gap-3">
          <button
            type="button"
            onClick={onClose}
            disabled={submitting}
            className="flex-1 bg-white border border-edge text-muted py-3 rounded-xl font-bold text-xs xl:text-sm hover:bg-mist"
          >
            不同意
          </button>
          <button
            type="button"
            onClick={handleConfirm}
            disabled={!terms || !readToEnd || !checked || submitting}
            className="flex-[2] bg-brand text-white py-3 rounded-xl font-bold text-xs xl:text-sm hover:bg-brand-dark transition-all disabled:opacity-50"
          >
            {submitting ? '申請中...' : '同意並申請任務'}
          </button>
        </div>
      </div>
    </div>
  );
}
