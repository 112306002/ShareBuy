import React, { useEffect, useState } from 'react';
import { ShieldCheck, Loader2, AlertCircle, X } from 'lucide-react';
import api from '../api/index';
import { ADGUARD_API_URL } from '../config';
import { getErrorMessage } from '../errorMessage';

// ad-checker 分析一篇文案約需 1 分鐘，服務剛從休眠中啟動時可能要 2–3 分鐘
const ANALYZE_TIMEOUT_MS = 4 * 60 * 1000;

const RISK_STYLES = {
  unverified: { label: 'AI 檢測未完成，無法判斷', hint: '只做了關鍵字比對，請稍後再檢測一次', className: 'text-muted' },
  none: { label: '未偵測到明顯風險', hint: '不代表文案一定合法', className: 'text-ink' },
  low: { label: '需要留意', hint: '依舉證情況可能有風險', className: 'text-gold' },
  medium: { label: '中度風險', hint: '有誇大、不當用語或語意違規疑慮', className: 'text-brand' },
  high: { label: '高風險', hint: '可能涉及法規禁止內容，建議修改', className: 'text-[#D93025]' },
};

// 使用前的免責條款：內容與版本由後端提供（constants.AI_CHECK_TERMS），同意紀錄存在資料庫
function TermsModal({ terms, onAgree, onClose, agreeing, error }) {
  const [checked, setChecked] = useState(false);
  return (
    <div className="fixed inset-0 bg-ink/60 backdrop-blur-sm flex items-center justify-center z-[120] p-4">
      <div className="relative bg-white rounded-[1.5rem] p-6 xl:p-8 max-w-lg w-full shadow-2xl border border-edge max-h-[90vh] overflow-y-auto">
        <button type="button" onClick={onClose} className="absolute top-4 right-4 p-1.5 text-muted hover:text-ink">
          <X size={18} />
        </button>
        <div className="flex items-center gap-2.5 mb-4">
          <div className="w-9 h-9 rounded-full bg-brand-soft text-brand flex items-center justify-center shrink-0">
            <ShieldCheck size={18} />
          </div>
          <h3 className="text-lg xl:text-xl font-bold text-ink">{terms.title}</h3>
        </div>
        <p className="text-xs text-muted mb-3">使用 AI 文案檢測前，請詳閱並同意以下條款：</p>
        <ol className="list-decimal pl-5 space-y-2.5 text-[13px] xl:text-sm text-ink leading-relaxed mb-5">
          {terms.terms.map((item, index) => <li key={index}>{item}</li>)}
        </ol>
        <label className="flex items-start gap-2.5 bg-mist border border-edge rounded-xl p-3 mb-4 cursor-pointer">
          <input
            type="checkbox"
            checked={checked}
            onChange={e => setChecked(e.target.checked)}
            className="mt-0.5 w-4 h-4 accent-brand shrink-0"
          />
          <span className="text-xs xl:text-sm font-bold text-ink">
            我已閱讀並同意以上條款，了解檢測結果僅供參考，文案內容由我自行負責。
          </span>
        </label>
        {error && (
          <div className="mb-4 bg-brand-soft border border-brand/20 rounded-xl p-3 text-xs font-bold text-brand">{error}</div>
        )}
        <div className="flex gap-3">
          <button
            type="button"
            onClick={onClose}
            className="flex-1 bg-white border border-edge text-muted py-3 rounded-xl font-bold text-xs xl:text-sm hover:bg-mist"
          >
            不同意
          </button>
          <button
            type="button"
            onClick={onAgree}
            disabled={!checked || agreeing}
            className="flex-[2] bg-brand text-white py-3 rounded-xl font-bold text-xs xl:text-sm hover:bg-brand-dark transition-all disabled:opacity-50"
          >
            {agreeing ? '處理中...' : '同意並開始檢測'}
          </button>
        </div>
        <p className="text-[10px] text-muted mt-3 text-center">條款版本 {terms.terms_version}・同意一次即可，條款更新時會再請您確認</p>
      </div>
    </div>
  );
}

function AiCheckResult({ result }) {
  const risk = RISK_STYLES[result.risk_level] || { label: result.risk_level, className: 'text-ink' };
  const analysis = result.ai_analysis;
  const semanticRisks = (analysis?.semantic_risks || []).filter(item => item.trim());
  const findingCount = (result.violations?.length || 0) + (result.gray_areas?.length || 0) + semanticRisks.length;
  // AI 判定涉及醫療效能的說法是違規（一般商品、食品、化粧品都不能宣稱），跟灰色地帶分開顯示
  const medicalClaims = (result.gray_areas || []).filter(g => g.medical);
  const grayAreas = (result.gray_areas || []).filter(g => !g.medical);
  return (
    <div className="bg-mist border border-edge rounded-xl p-4 space-y-3 text-[13px] xl:text-sm">
      <div>
        <div className="flex items-center justify-between gap-2">
          <span className="font-bold text-ink shrink-0">風險評估</span>
          <span className={`font-black text-base text-right ${risk.className}`}>
            {risk.label}{findingCount > 0 && `・${findingCount} 處要確認`}
          </span>
        </div>
        {risk.hint && <p className="text-[11px] text-muted text-right mt-0.5">{risk.hint}</p>}
      </div>

      {result.violations?.length > 0 && (
        <div>
          <div className="font-bold text-[#D93025] mb-1.5">可能違規的用詞（{result.violations.length}）</div>
          <div className="space-y-1.5">
            {result.violations.map((v, i) => (
              <div key={i} className="text-xs bg-[#FFF0F0] text-[#D93025] px-2.5 py-1.5 rounded-lg">
                <span className="font-bold">「{v.word}」</span>{v.label ? ` — ${v.label}` : ''}
                {v.law_ref && <span className="block text-[11px] opacity-80 mt-0.5">{v.law_ref}</span>}
              </div>
            ))}
          </div>
        </div>
      )}

      {medicalClaims.length > 0 && (
        <div>
          <div className="font-bold text-[#D93025] mb-1.5">涉及醫療效能（{medicalClaims.length}）</div>
          {medicalClaims.map((g, i) => (
            <div key={i} className="text-xs bg-[#FFF0F0] text-[#D93025] px-2.5 py-1.5 rounded-lg mb-1.5">
              <span className="font-bold">「{g.phrase}」</span> — {g.reason}
              {g.law_ref && <span className="block text-[11px] opacity-80 mt-0.5">{g.law_ref}</span>}
            </div>
          ))}
        </div>
      )}

      {grayAreas.length > 0 && (
        <div>
          <div className="font-bold text-[#8A6D1F] mb-1.5">灰色地帶（{grayAreas.length}）</div>
          {grayAreas.map((g, i) => (
            <div key={i} className="text-xs bg-[#FDF6E3] text-[#6B5A2C] px-2.5 py-1.5 rounded-lg mb-1.5">
              <span className="font-bold text-[#8A6D1F]">「{g.phrase}」</span> — {g.reason}
            </div>
          ))}
        </div>
      )}

      {semanticRisks.length > 0 && (
        <div>
          <div className="font-bold text-brand mb-1.5">AI 判定的語意風險（{semanticRisks.length}）</div>
          {semanticRisks.map((item, i) => (
            <div key={i} className="text-xs bg-brand-soft text-ink px-2.5 py-1.5 rounded-lg mb-1.5">{item}</div>
          ))}
        </div>
      )}

      {/* AI 服務額度用完或忙碌時，後端只會回規則比對的結果，沒有 AI 分析 */}
      {!analysis && (
        <div className="rounded-lg border border-edge bg-white px-3 py-2 text-xs font-bold text-muted">
          AI 語意分析目前無法使用（服務忙碌或額度已用完），以上是依法規關鍵字比對的結果，可稍後再試一次。
        </div>
      )}

      {analysis && (
        <div>
          <div className="font-bold text-ink mb-1">AI 整體評估</div>
          <p className="text-muted text-xs leading-relaxed">{analysis.overall_assessment}</p>
          {analysis.suggestions?.length > 0 && (
            <>
              <div className="font-bold text-ink mt-2 mb-1">修改建議</div>
              <ul className="list-disc list-inside text-xs text-muted space-y-1">
                {analysis.suggestions.map((s, i) => <li key={i}>{s}</li>)}
              </ul>
            </>
          )}
          {analysis.compliant_alternatives?.length > 0 && (
            <>
              <div className="font-bold text-ink mt-2 mb-1">可以改用的說法</div>
              <p className="text-[11px] text-muted mb-1">
                這些句子已先通過同一套檢測。放回文章後前後文不同，仍可能被標出；內容也要符合您的真實經驗。
              </p>
              <ul className="list-disc list-inside text-xs text-muted space-y-1">
                {analysis.compliant_alternatives.map((s, i) => <li key={i}>{s}</li>)}
              </ul>
            </>
          )}
        </div>
      )}

      {findingCount === 0 && (
        <p className="text-xs text-muted">沒有偵測到明顯的違規用詞。</p>
      )}
      <p className="text-[10px] text-muted border-t border-edge pt-2">
        檢測結果僅供參考，不代表文案沒有法律風險；文案內容由您自行負責。結果不會保存，也不會提供給廠商。
      </p>
    </div>
  );
}

/**
 * KOC 自用的 AI 文案檢測。第一次使用（或條款改版後）會先跳出條款同意視窗。
 * 檢測請求一律經過後端，後端會再檢查同意紀錄，前端彈窗只是使用流程。
 */
export default function AiCheckPanel({ missionId, text }) {
  const userId = localStorage.getItem('userId');
  const [terms, setTerms] = useState(null);
  const [showTerms, setShowTerms] = useState(false);
  const [agreeing, setAgreeing] = useState(false);
  const [termsError, setTermsError] = useState('');
  const [checking, setChecking] = useState(false);
  const [result, setResult] = useState(null);
  const [error, setError] = useState('');

  // AI 檢測服務閒置後會休眠、啟動要一分多鐘：打開文案撰寫區時先在背景叫醒，
  // 等 KOC 寫完按下檢測時通常已經醒了
  useEffect(() => {
    fetch(`${ADGUARD_API_URL}/health`).catch(() => {});
  }, []);

  // 1. 跟平台後端拿檢測通行證（後端會確認已同意目前版本的條款）
  // 2. 帶著通行證直接呼叫 ad-checker：分析要一分鐘左右，不經過平台後端才不會卡住
  const runCheck = async () => {
    setChecking(true);
    setError('');
    setResult(null);
    try {
      const tokenRes = await api.post('/koc/aiCheck/token', {
        User_id: userId,
        KOCMission_id: missionId,
      });
      const { token, category, analyze_url: analyzeUrl } = tokenRes.data;

      const controller = new AbortController();
      const timer = setTimeout(() => controller.abort(), ANALYZE_TIMEOUT_MS);
      let res;
      try {
        res = await fetch(analyzeUrl || `${ADGUARD_API_URL}/api/analyze`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json', 'X-AiCheck-Token': token },
          body: JSON.stringify({ text, category }),
          signal: controller.signal,
        });
      } finally {
        clearTimeout(timer);
      }
      const data = await res.json().catch(() => null);
      if (!res.ok) {
        // ad-checker（FastAPI）的錯誤訊息放在 detail
        throw new Error(typeof data?.detail === 'string' ? data.detail : 'AI 文案檢測失敗，請稍後再試');
      }
      setResult(data);
    } catch (err) {
      if (err.response?.data?.need_consent) {
        // 條款剛好改版：重新讀條款並請 KOC 再同意一次
        setTerms(null);
        await openCheck();
        return;
      }
      if (err.name === 'AbortError') {
        setError('AI 檢測等待過久，服務可能剛啟動，請稍後再按一次檢測');
        return;
      }
      setError(getErrorMessage(err, 'AI 文案檢測失敗，請稍後再試'));
    } finally {
      setChecking(false);
    }
  };

  const openCheck = async () => {
    if (!text.trim()) {
      setError('請先輸入要檢測的文案');
      return;
    }
    setError('');
    try {
      const res = await api.get('/koc/aiCheck/terms', { params: { User_id: userId } });
      setTerms(res.data);
      if (res.data.agreed) {
        await runCheck();
      } else {
        setTermsError('');
        setShowTerms(true);
      }
    } catch (err) {
      setError(getErrorMessage(err, '無法讀取使用條款，請稍後再試'));
    }
  };

  const handleAgree = async () => {
    setAgreeing(true);
    setTermsError('');
    try {
      await api.post('/koc/aiCheck/consent', {
        User_id: userId,
        terms_version: terms.terms_version,
      });
      setShowTerms(false);
      await runCheck();
    } catch (err) {
      setTermsError(getErrorMessage(err, '同意紀錄儲存失敗，請稍後再試'));
    } finally {
      setAgreeing(false);
    }
  };

  return (
    <div className="space-y-3">
      <button
        type="button"
        onClick={openCheck}
        disabled={checking}
        className="w-full bg-white border-2 border-brand text-brand py-3 rounded-xl font-bold hover:bg-brand-soft transition-all text-xs xl:text-sm flex items-center justify-center gap-2 disabled:opacity-50"
      >
        {checking ? <Loader2 size={16} className="animate-spin" /> : <ShieldCheck size={16} />}
        {checking ? 'AI 檢測中，約需 1–2 分鐘，請不要關閉頁面...' : 'AI 文案檢測（自行檢查法規風險）'}
      </button>

      {checking && (
        <p className="text-[11px] text-muted text-center">
          分析約需 1 分鐘，服務剛啟動時可能需要 2–3 分鐘，請勿關閉視窗。
        </p>
      )}

      {error && (
        <div className="flex items-start gap-2 bg-brand-soft border border-brand/20 rounded-xl p-3 text-xs font-bold text-brand">
          <AlertCircle size={14} className="shrink-0 mt-0.5" /> {error}
        </div>
      )}

      {result && <AiCheckResult result={result} />}

      {showTerms && terms && (
        <TermsModal
          terms={terms}
          onAgree={handleAgree}
          onClose={() => setShowTerms(false)}
          agreeing={agreeing}
          error={termsError}
        />
      )}
    </div>
  );
}
