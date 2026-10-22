import React, { useEffect, useState } from 'react';
import { ShieldCheck, Loader2, X, ChevronDown, ChevronUp, AlertCircle } from 'lucide-react';
import api from '../api/index';
import { getErrorMessage } from '../errorMessage';

/**
 * KOC 申請推廣任務前的條款確認視窗。
 *
 * 條款內容、版本、重點提醒、勾選項目都由後端提供（constants.MISSION_APPLY_TERMS），
 * 每次申請都要全部勾選；送出時把 terms_version 一起帶給 applyMission，
 * 後端核對是目前版本才建立申請並寫入同意紀錄（MissionApplyTermsConsent）。
 *
 * onSubmit(termsVersion) 由呼叫端實作真正的申請 API，成功 resolve、失敗 throw。
 * 後端回 409（條款剛改版）時這裡會重新讀取條款並請 KOC 重新勾選。
 */
export default function MissionApplyTermsModal({ campaign, onClose, onSubmit }) {
  const [terms, setTerms] = useState(null);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState('');
  const [checked, setChecked] = useState([]);
  const [showFull, setShowFull] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');

  const loadTerms = async () => {
    setLoading(true);
    setLoadError('');
    try {
      const res = await api.get('/koc/application/applyTerms');
      setTerms(res.data);
      setChecked((res.data.acks || []).map(() => false));
    } catch (err) {
      setLoadError(getErrorMessage(err, '無法讀取申請條款，請稍後再試'));
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadTerms();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const allChecked = checked.length > 0 && checked.every(Boolean);

  const toggle = (index) => {
    setChecked(prev => prev.map((v, i) => (i === index ? !v : v)));
  };

  const handleSubmit = async () => {
    if (!allChecked || submitting) return;
    setSubmitting(true);
    setError('');
    try {
      await onSubmit(terms.terms_version);
    } catch (err) {
      const status = err?.response?.status;
      if (status === 409 || err?.response?.data?.need_terms) {
        setNotice('申請條款已更新，請重新閱讀並勾選後再送出。');
        setShowFull(false);
        await loadTerms();
      } else {
        setError(getErrorMessage(err, '申請失敗，請稍後再試'));
      }
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="fixed inset-0 bg-ink/60 backdrop-blur-sm flex items-center justify-center z-[120] p-4">
      <div className="relative bg-white rounded-[1.5rem] p-6 xl:p-8 max-w-lg w-full shadow-2xl border border-edge max-h-[90vh] overflow-y-auto">
        <button
          type="button"
          onClick={onClose}
          disabled={submitting}
          className="absolute top-4 right-4 p-1.5 text-muted hover:text-ink disabled:opacity-50"
          aria-label="關閉"
        >
          <X size={18} />
        </button>

        <div className="flex items-center gap-2.5 mb-1">
          <div className="w-9 h-9 rounded-full bg-brand-soft text-brand flex items-center justify-center shrink-0">
            <ShieldCheck size={18} />
          </div>
          <h3 className="text-lg xl:text-xl font-bold text-ink">申請分享任務</h3>
        </div>
        {campaign?.name && (
          <p className="text-xs text-muted mb-4 pl-[46px] truncate">{campaign.name}</p>
        )}

        {loading && (
          <div className="flex items-center justify-center gap-2 py-10 text-sm text-muted">
            <Loader2 size={16} className="animate-spin" /> 載入條款中...
          </div>
        )}

        {!loading && loadError && (
          <div className="space-y-4">
            <div className="bg-brand-soft border border-brand/20 rounded-xl p-3 text-xs font-bold text-brand flex items-start gap-2">
              <AlertCircle size={14} className="shrink-0 mt-0.5" /> {loadError}
            </div>
            <div className="flex gap-3">
              <button
                type="button"
                onClick={onClose}
                className="flex-1 bg-white border border-edge text-muted py-3 rounded-xl font-bold text-xs xl:text-sm hover:bg-mist"
              >
                取消
              </button>
              <button
                type="button"
                onClick={loadTerms}
                className="flex-[2] bg-brand text-white py-3 rounded-xl font-bold text-xs xl:text-sm hover:bg-brand-dark transition-all"
              >
                重新載入
              </button>
            </div>
          </div>
        )}

        {!loading && terms && !loadError && (
          <>
            <p className="text-xs text-muted mb-3">提交申請前，請先確認以下推廣責任及規範。</p>

            {notice && (
              <div className="mb-3 bg-gold/10 border border-gold/30 rounded-xl p-3 text-xs font-bold text-ink">
                {notice}
              </div>
            )}

            {/* 重點提醒 */}
            <div className="bg-mist border border-edge rounded-xl p-4 mb-4">
              <div className="text-[13px] xl:text-sm font-bold text-ink mb-2">推廣內容責任提醒</div>
              <ul className="list-disc pl-5 space-y-1.5 text-[13px] xl:text-sm text-ink leading-relaxed">
                {(terms.summary || []).map((item, index) => <li key={index}>{item}</li>)}
              </ul>
            </div>

            {/* 完整條款（收合） */}
            <button
              type="button"
              onClick={() => setShowFull(v => !v)}
              className="w-full flex items-center justify-between text-xs xl:text-sm font-bold text-brand mb-2 hover:underline underline-offset-2"
            >
              <span>{showFull ? '收合完整條款' : `查看完整條款《${terms.title}》`}</span>
              {showFull ? <ChevronUp size={16} /> : <ChevronDown size={16} />}
            </button>
            {showFull && (
              <div className="border border-edge rounded-xl p-4 mb-4 max-h-72 overflow-y-auto text-[12px] xl:text-[13px] text-ink leading-relaxed space-y-3">
                <div className="font-bold text-center">{terms.title} {terms.terms_version}</div>
                {(terms.preamble || []).map((p, i) => <p key={`p${i}`}>{p}</p>)}
                {(terms.sections || []).map((section, i) => (
                  <div key={i}>
                    <div className="font-bold mb-1">{section.title}</div>
                    <ol className="list-decimal pl-5 space-y-1">
                      {section.items.map((item, j) => <li key={j}>{item}</li>)}
                    </ol>
                  </div>
                ))}
              </div>
            )}

            {/* 勾選確認 */}
            <div className="space-y-2.5 mb-4">
              {(terms.acks || []).map((text, index) => (
                <label
                  key={index}
                  className="flex items-start gap-2.5 bg-mist border border-edge rounded-xl p-3 cursor-pointer"
                >
                  <input
                    type="checkbox"
                    checked={!!checked[index]}
                    onChange={() => toggle(index)}
                    className="mt-0.5 w-4 h-4 accent-brand shrink-0"
                  />
                  <span className="text-xs xl:text-sm font-bold text-ink">{text}</span>
                </label>
              ))}
            </div>

            {error && (
              <div className="mb-4 bg-brand-soft border border-brand/20 rounded-xl p-3 text-xs font-bold text-brand">{error}</div>
            )}

            <div className="flex gap-3">
              <button
                type="button"
                onClick={onClose}
                disabled={submitting}
                className="flex-1 bg-white border border-edge text-muted py-3 rounded-xl font-bold text-xs xl:text-sm hover:bg-mist disabled:opacity-50"
              >
                取消
              </button>
              <button
                type="button"
                onClick={handleSubmit}
                disabled={!allChecked || submitting}
                className="flex-[2] bg-brand text-white py-3 rounded-xl font-bold text-xs xl:text-sm hover:bg-brand-dark transition-all disabled:opacity-50 flex items-center justify-center gap-2"
              >
                {submitting && <Loader2 size={14} className="animate-spin" />}
                {submitting ? '送出中...' : allChecked ? '確認並申請任務' : '尚未完成確認'}
              </button>
            </div>
            <p className="text-[10px] text-muted mt-3 text-center">
              條款版本 {terms.terms_version}・每次申請任務皆需確認
            </p>
          </>
        )}
      </div>
    </div>
  );
}