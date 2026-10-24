import React, { useEffect, useRef, useState } from 'react';
import { useParams, useNavigate } from 'react-router-dom';
import { ArrowLeft, Loader2, Printer } from 'lucide-react';
import api from '../api/index';
import { getErrorMessage } from '../errorMessage';

function toRocDate(isoDateOrNow) {
  const d = isoDateOrNow ? new Date(isoDateOrNow) : new Date();
  const rocYear = d.getFullYear() - 1911;
  return `${rocYear} 年 ${d.getMonth() + 1} 月 ${d.getDate()} 日`;
}

// 扣繳規則：給付金額達 20,000 元才扣，居住者扣繳 10%、非居住者扣繳 20%；
// 二代健保補充保費同樣以 20,000 元為門檻，達門檻扣 2.11%。
const WITHHOLDING_THRESHOLD = 20000;
const RESIDENT_WITHHOLDING_RATE = 0.1;
const NON_RESIDENT_WITHHOLDING_RATE = 0.2;
const NHI_SUPPLEMENT_RATE = 0.0211;

function computeTaxes(amount, residency) {
  const reachedThreshold = amount >= WITHHOLDING_THRESHOLD;

  const withholdingRate = residency === 'non_resident'
    ? NON_RESIDENT_WITHHOLDING_RATE
    : RESIDENT_WITHHOLDING_RATE;

  const withholdingTax = reachedThreshold ? Math.round(amount * withholdingRate) : 0;
  const nhiSupplement = reachedThreshold ? Math.round(amount * NHI_SUPPLEMENT_RATE) : 0;
  const netAmount = amount - withholdingTax - nhiSupplement;

  return { withholdingTax, nhiSupplement, netAmount };
}

function Field({ label, value, className = '', labelClass = '', valueClass = '' }) {
  return (
    <div className={`flex flex-col md:flex-row print:flex-row border-b border-edge ${className}`}>
      <div className={`w-full md:w-32 print:w-32 shrink-0 bg-brand-soft px-4 py-2 md:py-3 print:py-3 text-xs md:text-sm print:text-sm font-bold text-ink ${labelClass}`}>
        {label}
      </div>
      <div className={`flex-1 px-4 py-2 md:py-3 print:py-3 text-sm text-ink min-h-[36px] md:min-h-0 print:min-h-0 ${valueClass}`}>
        {value || ''}
      </div>
    </div>
  );
}

function SectionLabel({ children }) {
  return (
    <div className="flex items-center gap-2 mb-2 md:mb-3 print:mb-3 mt-6 md:mt-8 print:mt-8 first:mt-0">
      <span className="w-1.5 h-4 md:h-5 print:h-5 bg-brand rounded-full inline-block" />
      <h3 className="text-sm md:text-base print:text-base font-bold text-ink">{children}</h3>
    </div>
  );
}

// A4 直式、四周留 5mm 邊界時的可列印範圍（跟下方 @page 設定一致）
const PRINTABLE_WIDTH_MM = 200;
const PRINTABLE_HEIGHT_MM = 287;
const PX_PER_MM = 96 / 25.4;

// 列印時表單的內距：上下 10mm、左右 6mm（左右少一點讓表格更寬）
const PRINT_PADDING = '10mm 6mm';

// 列印前量出表單的高度，超過一頁 A4 就整份等比例縮小，寫進 CSS 變數 --tax-print-zoom 給 @media print 使用。
// 縮小時寬度也會跟著縮，所以縮之前先把表單撐寬到「可列印寬度 ÷ 縮放比例」，縮完剛好填滿 A4 寬度；
// 撐寬後每行變長、高度只會變矮，反覆量幾次讓比例收斂。內容高度會變（例如未達門檻時多一行備註），
// 所以每次列印都重新量；用瀏覽器選單或 Ctrl+P 列印也會觸發 beforeprint。
function useFitToOnePage(sheetRef) {
  useEffect(() => {
    const handleBeforePrint = () => {
      const sheet = sheetRef.current;
      if (!sheet) return;
      const previous = { width: sheet.style.width, maxWidth: sheet.style.maxWidth, padding: sheet.style.padding };
      // 量的時候套用列印時的寬度與內距（螢幕上的 md: 樣式跟列印的 print: 樣式相同）
      sheet.style.maxWidth = 'none';
      sheet.style.padding = PRINT_PADDING;
      // 留 3% 餘裕，避免列印時字型換行些微不同而多出一頁
      const availableHeight = PRINTABLE_HEIGHT_MM * PX_PER_MM * 0.97;
      let zoom = 1;
      for (let i = 0; i < 4; i += 1) {
        sheet.style.width = `${PRINTABLE_WIDTH_MM / zoom}mm`;
        zoom = Math.min(1, availableHeight / sheet.getBoundingClientRect().height);
      }
      Object.assign(sheet.style, previous);
      sheet.style.setProperty('--tax-print-zoom', zoom.toFixed(3));
    };
    const handleAfterPrint = () => sheetRef.current?.style.removeProperty('--tax-print-zoom');
    window.addEventListener('beforeprint', handleBeforePrint);
    window.addEventListener('afterprint', handleAfterPrint);
    return () => {
      window.removeEventListener('beforeprint', handleBeforePrint);
      window.removeEventListener('afterprint', handleAfterPrint);
    };
  }, [sheetRef]);
}

export default function TaxFormPrintView() {
  const sheetRef = useRef(null);
  useFitToOnePage(sheetRef);
  const { formId } = useParams();
  const navigate = useNavigate();
  const userId = localStorage.getItem('userId');

  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [residency, setResidency] = useState('resident');

  // 這個頁面通常是從勞報單彈窗用 target="_blank" 開新分頁進來的，
  // 分頁裡沒有上一頁的瀏覽紀錄，navigate(-1) 不會有反應。
  // 先試著直接關掉這個分頁，瀏覽器不允許關閉的話（例如不是分頁開的），
  // 就退回接案首頁，確保按鈕一定有反應。
  const handleBack = () => {
    window.close();
    navigate('/home');
  };

  useEffect(() => {
    async function load() {
      try {
        setLoading(true);
        setError('');

        const res = await api.get('/koc/mission/taxFormData', {
          params: { User_id: userId, form_id: formId || undefined },
        });

        if (!res.data.success) {
          throw new Error(res.data.err || '資料載入失敗');
        }

        setData(res.data);
      } catch (err) {
        setError(
          getErrorMessage(err, '資料載入失敗')
        );
      } finally {
        setLoading(false);
      }
    }

    load();
  }, [userId, formId]);

  if (loading) {
    return (
      <div className="min-h-screen flex items-center justify-center bg-mist">
        <Loader2 size={24} className="animate-spin text-brand" />
      </div>
    );
  }

  if (error || !data) {
    return (
      <div className="min-h-screen flex flex-col items-center justify-center bg-mist gap-4 p-4 text-center">
        <p className="text-sm font-bold text-brand">{error || '找不到資料'}</p>
        <button
          onClick={handleBack}
          className="px-6 py-3 bg-ink text-white rounded-xl text-sm font-bold"
        >
          返回
        </button>
      </div>
    );
  }

  const amount = data.amount || 0;
  const { withholdingTax, nhiSupplement, netAmount } = computeTaxes(amount, residency);

  return (
    <div className="min-h-screen bg-mist p-4 md:py-10 md:px-4 print:min-h-0 print:p-0 print:bg-white">
      {/* 工具列：畫面上看得到，列印時會被 @media print 隱藏 */}
      <div className="no-print max-w-[210mm] mx-auto mb-4 md:mb-6 flex flex-col sm:flex-row items-start sm:items-center justify-between gap-4 sm:gap-0">
        <button
          onClick={handleBack}
          className="flex items-center gap-1.5 md:gap-2 text-muted hover:text-brand transition-colors font-bold text-xs md:text-sm bg-white sm:bg-transparent px-3 py-1.5 sm:p-0 rounded-full border border-edge sm:border-transparent shadow-sm sm:shadow-none"
        >
          <ArrowLeft size={16} className="w-4 h-4" />
          返回
        </button>
        <button
          onClick={() => window.print()}
          className="w-full sm:w-auto flex items-center justify-center gap-2 bg-brand text-white px-6 py-3 md:py-3 rounded-xl text-sm font-bold hover:bg-brand-dark transition-all shadow-md"
        >
          <Printer size={16} />
          列印 / 儲存為 PDF
        </button>
      </div>

      {/* 表單本體 */}
      <div ref={sheetRef} className="tax-form-sheet max-w-[210mm] mx-auto bg-white shadow-sm border border-edge p-4 md:p-10 rounded-2xl md:rounded-none">
        
        <div className="flex flex-col sm:flex-row items-start sm:items-end justify-between border-b-2 border-brand pb-3 md:pb-4 mb-4 md:mb-6 gap-2 sm:gap-0">
          <h1 className="text-xl md:text-2xl print:text-2xl font-display font-black text-ink tracking-[0.3em] md:tracking-[0.5em] print:tracking-[0.5em]">
            勞務報酬單
          </h1>
          <span className="text-[10px] md:text-xs print:text-xs font-bold text-muted whitespace-nowrap">
            製表日期：{toRocDate()}
          </span>
        </div>

        {/* 給付單位 */}
        <SectionLabel>給付單位</SectionLabel>
        <div className="border border-edge rounded-xl overflow-hidden">
          <div className="flex flex-col md:flex-row print:flex-row border-b border-edge">
            <Field label="公司名稱" value="" className="flex-1 border-b-0" />
            <Field label="統一編號" value="" className="flex-1 md:border-b-0 md:border-l print:border-b-0 print:border-l border-t border-edge md:border-t-0 print:border-t-0" />
          </div>
          <Field label="公司地址" value="" className="border-b-0" />
        </div>

        {/* 所得人資料 */}
        <SectionLabel>所得人資料</SectionLabel>
        <div className="border border-edge rounded-xl overflow-hidden">
          <div className="flex flex-col md:flex-row print:flex-row border-b border-edge">
            <Field label="姓名" value="" className="flex-1 border-b-0" />
            <Field label="身分證字號" value="" className="flex-1 md:border-b-0 md:border-l print:border-b-0 print:border-l border-t border-edge md:border-t-0 print:border-t-0" />
            <Field label="國籍" value="" className="flex-1 md:border-b-0 md:border-l print:border-b-0 print:border-l border-t border-edge md:border-t-0 print:border-t-0" />
          </div>
          <div className="flex flex-col md:flex-row print:flex-row border-b border-edge">
            <Field label="聯絡電話" value={data.koc_phone} className="flex-1 border-b-0" />
            <Field label="電子郵件" value={data.koc_email} className="flex-1 md:border-b-0 md:border-l print:border-b-0 print:border-l border-t border-edge md:border-t-0 print:border-t-0" />
          </div>
          <Field label="戶籍地址" value={data.koc_address} />
          <div className="flex flex-col md:flex-row print:flex-row border-b border-edge">
            <Field label="申報類別" value="9A 執行業務所得" className="flex-1 border-b-0" />
            <Field label="執行業務類別" value="第90項 其他" className="flex-1 md:border-b-0 md:border-l print:border-b-0 print:border-l border-t border-edge md:border-t-0 print:border-t-0" />
            <Field label="費用率" value="0%" className="flex-1 md:border-b-0 md:border-l print:border-b-0 print:border-l border-t border-edge md:border-t-0 print:border-t-0" />
          </div>
          <Field label="勞務內容" value={data.service_content} />
          <Field label="申報日期" value={data.submitted_at} className="border-b-0" />
        </div>

        {/* 試算與簽章區 */}
        <div className="flex flex-col sm:flex-row print:flex-row gap-4 md:gap-6 print:gap-6 mt-6 md:mt-8 print:mt-8">
          
          <div className="flex-1 border-2 border-brand/30 rounded-2xl p-4 md:p-5 print:p-5">
            <div className="flex flex-col sm:flex-row print:flex-row items-start sm:items-center print:items-center justify-between mb-3 md:mb-4 print:mb-4 gap-2 sm:gap-0">
              <h4 className="text-sm font-bold text-ink">給付金額試算</h4>
              <div className="no-print flex flex-wrap items-center gap-3 text-xs font-bold text-muted">
                <label className="flex items-center gap-1.5 cursor-pointer">
                  <input
                    type="radio"
                    checked={residency === 'resident'}
                    onChange={() => setResidency('resident')}
                    className="accent-brand"
                  />
                  居住者
                </label>
                <label className="flex items-center gap-1.5 cursor-pointer">
                  <input
                    type="radio"
                    checked={residency === 'non_resident'}
                    onChange={() => setResidency('non_resident')}
                    className="accent-brand"
                  />
                  非居住者
                </label>
              </div>
            </div>
            <p className="hidden print:block text-xs font-bold text-muted mb-3">
              身分別：{residency === 'resident' ? '居住者' : '非居住者'}
            </p>
            <div className="space-y-2 md:space-y-2.5 print:space-y-2.5 text-xs md:text-sm print:text-sm">
              <div className="flex justify-between">
                <span className="text-muted font-bold">給付總金額</span>
                <span className="font-bold text-ink">
                  {amount.toLocaleString()} 元
                </span>
              </div>
              <div className="flex justify-between">
                <span className="text-muted font-bold">
                  代扣所得稅（{residency === 'resident' ? '10%' : '20%'}）
                </span>
                <span className="font-bold text-ink">
                  {withholdingTax.toLocaleString()} 元
                </span>
              </div>
              <div className="flex justify-between">
                <span className="text-muted font-bold">二代健保費（2.11%）</span>
                <span className="font-bold text-ink">
                  {nhiSupplement.toLocaleString()} 元
                </span>
              </div>
              <div className="border-t border-dashed border-edge pt-2.5 flex justify-between">
                <span className="text-ink font-bold">實際支付金額</span>
                <span className="font-black text-brand text-sm md:text-base print:text-base">
                  {netAmount.toLocaleString()} 元
                </span>
              </div>
            </div>
            {amount < WITHHOLDING_THRESHOLD && (
              <p className="mt-3 text-[9px] md:text-[10px] print:text-[10px] text-muted leading-tight">
                ※ 給付金額未達 {WITHHOLDING_THRESHOLD.toLocaleString()} 元門檻，暫不扣繳所得稅及二代健保費。
              </p>
            )}
          </div>

          <div className="flex-1 border border-edge rounded-2xl p-4 md:p-5 print:p-5">
            <h4 className="text-sm font-bold text-ink mb-1">所得人簽章</h4>
            <p className="text-[10px] md:text-xs print:text-xs text-muted mb-4">上述資料經本人確認無誤（簽名或蓋章）</p>
            <div className="h-16 md:h-24 print:h-24" />
          </div>
        </div>

        {/* 領款資訊 */}
        <SectionLabel>領款資訊</SectionLabel>
        <div className="border border-edge rounded-xl overflow-hidden">
          <div className="flex flex-col md:flex-row print:flex-row border-b border-edge">
            <div className="w-full md:w-32 print:w-32 shrink-0 bg-brand-soft px-4 py-2 md:py-3 print:py-3 text-xs md:text-sm print:text-sm font-bold text-ink">
              付款方式
            </div>
            <div className="flex-1 px-4 py-2 md:py-3 print:py-3 text-sm text-ink flex flex-wrap gap-4 md:gap-6 print:gap-6">
              {['現金', '支票', '匯款', '其他'].map((option) => (
                <span key={option} className="flex items-center gap-1.5 shrink-0">
                  <span className="w-3 h-3 md:w-4 md:h-4 print:w-4 print:h-4 border border-muted inline-block" />
                  {option}
                </span>
              ))}
            </div>
          </div>
          <div className="flex flex-col md:flex-row print:flex-row">
            <Field label="銀行 / 分行" value="" className="flex-1 border-b-0" />
            <Field label="戶名" value="" className="flex-1 md:border-b-0 md:border-l print:border-b-0 print:border-l border-t border-edge md:border-t-0 print:border-t-0" />
            <Field label="帳號" value="" className="flex-1 md:border-b-0 md:border-l print:border-b-0 print:border-l border-t border-edge md:border-t-0 print:border-t-0" />
          </div>
        </div>

        {/* 附件區 */}
        <SectionLabel>附件</SectionLabel>
        {/* [RWD 優化] 附件框手機版上下疊加；框的比例同身分證（85.6 × 54 mm），影本貼得剛好 */}
        <div className="flex flex-col sm:flex-row print:flex-row gap-4 md:gap-6 print:gap-6">
          <div className="flex-1 aspect-[85.6/54] border-2 border-dashed border-edge rounded-xl flex items-center justify-center text-xs md:text-sm print:text-sm text-muted font-bold">
            身分證影本正面
          </div>
          <div className="flex-1 aspect-[85.6/54] border-2 border-dashed border-edge rounded-xl flex items-center justify-center text-xs md:text-sm print:text-sm text-muted font-bold">
            身分證影本反面
          </div>
        </div>

        {/* 頁尾備註 */}
        <p className="mt-6 md:mt-8 print:mt-8 text-[9px] md:text-[10px] print:text-[10px] text-muted leading-relaxed">
          ※ 本表試算金額達 {WITHHOLDING_THRESHOLD.toLocaleString()} 元：居住者代扣所得稅 10%、
          非居住者代扣所得稅 20%，並加扣二代健保補充保費 2.11%；未達門檻不扣繳。
          實際扣繳金額仍請依給付當年度公告之稅法規定為準，如有疑義請洽會計／財務人員確認，
          給付後請依規定辦理扣繳申報，本表僅供簽收憑證使用。
        </p>
      </div>

      <style>{`
        @media print {
          .no-print { display: none !important; }
          body { background: white !important; }
          html, body { margin: 0 !important; padding: 0 !important; }
          .tax-form-sheet {
            box-shadow: none !important;
            border: none !important;
            padding: ${PRINT_PADDING} !important;
            /* 可列印寬度是 210mm 扣掉左右各 5mm 邊界；縮小前先撐寬，縮完剛好填滿 */
            width: calc(${PRINTABLE_WIDTH_MM}mm / var(--tax-print-zoom, 1)) !important;
            max-width: none !important;
            margin: 0 auto;
            border-radius: 0 !important;
            /* 整份等比例縮小到一頁（比例由 useFitToOnePage 在列印前算好） */
            zoom: var(--tax-print-zoom, 1);
            break-inside: avoid;
          }
          @page { size: A4 portrait; margin: 5mm; }
        }
      `}</style>
    </div>
  );
}