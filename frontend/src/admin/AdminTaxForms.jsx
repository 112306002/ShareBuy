import React, { useEffect, useState } from 'react';
import { ExternalLink, CheckCircle2, XCircle, Loader2, FileText, Calendar, DollarSign, Banknote, Search, Paperclip } from 'lucide-react';
import { getAdminTaxForms, reviewAdminTaxForm } from '../api/platform';
import { getErrorMessage } from '../errorMessage';
import { openPrivateFile, formatFileSize } from '../privateFile';
import { useToast } from '../vendor/components/ui/Toast';
import { useConfirm } from '../vendor/components/ui/ConfirmDialog';

const FILE_REVIEW_LABELS = { pending_review: '待審核', approved: '已通過', rejected: '已退回' };

// KOC 上傳的勞報單檔案：最上面是這次送審的檔案，退回前的舊版本收在「歷次提交」裡；
// 舊流程的單沒有檔案，只有 KOC 當時貼的雲端連結
function TaxFormFiles({ form, onError }) {
  const files = form.files || [];
  const open = (file) =>
    openPrivateFile('/platform/taxForms/file', { file_id: file.file_id })
      .catch((err) => onError(getErrorMessage(err, '檔案開啟失敗，請稍後再試')));

  if (files.length === 0) {
    return form.cloud_link_url ? (
      <a
        href={form.cloud_link_url}
        target="_blank"
        rel="noreferrer"
        title="舊流程：KOC 自己雲端硬碟的連結"
        className="inline-flex items-center gap-1 text-[11px] font-bold text-muted hover:text-brand bg-white border border-edge px-2 py-1 rounded-md shadow-sm"
      >
        舊雲端連結 <ExternalLink size={10} />
      </a>
    ) : (
      <span className="text-[11px] text-muted">—</span>
    );
  }

  const [latest, ...earlier] = files;
  return (
    <div className="space-y-1.5">
      <button
        type="button"
        onClick={() => open(latest)}
        title={latest.file_name}
        className="inline-flex max-w-[180px] items-center gap-1 text-[11px] font-bold text-brand hover:underline bg-white border border-edge px-2 py-1 rounded-md shadow-sm hover:border-brand/30"
      >
        <Paperclip size={11} className="shrink-0" />
        <span className="truncate">開啟檔案</span>
        <span className="text-muted font-medium shrink-0">{formatFileSize(latest.size)}</span>
      </button>
      {earlier.length > 0 && (
        <details className="text-[10px] text-muted">
          <summary className="cursor-pointer font-bold hover:text-ink">歷次提交（{earlier.length}）</summary>
          <ul className="mt-1.5 space-y-1.5">
            {earlier.map((file) => (
              <li key={file.file_id} className="rounded-md bg-mist border border-edge px-2 py-1.5">
                <button type="button" onClick={() => open(file)} className="font-bold text-brand hover:underline">
                  {formatDateTime(file.submitted_at)}・NT$ {(file.amount || 0).toLocaleString()}
                </button>
                <div>
                  {FILE_REVIEW_LABELS[file.review_status] || file.review_status}
                  {file.reject_reason ? `：${file.reject_reason}` : ''}
                </div>
              </li>
            ))}
          </ul>
        </details>
      )}
    </div>
  );
}

const STATUS_TABS = [
  { value: '', label: '全部' },
  { value: 'pending_review', label: '待審核' },
  { value: 'approved', label: '已通過' },
  { value: 'rejected', label: '已退回' },
];

const STATUS_BADGE = {
  pending_review: { label: '待審核', cls: 'bg-brand-soft text-brand border-brand/30' },
  approved: { label: '審核通過', cls: 'bg-green-50 text-green-700 border-green-200' },
  rejected: { label: '已退回', cls: 'bg-red-50 text-red-600 border-red-200' },
};

const QUICK_REJECT_REASONS = [
  '檔案模糊或不完整，無法辨識',
  '未親筆簽名',
  '個人資料/金額不符',
];

function formatDateTime(value) {
  if (!value) return '-';
  return new Date(value).toLocaleString('zh-TW', {
    year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit',
  });
}

export default function AdminTaxForms() {
  const { toast } = useToast();
  const confirm = useConfirm();
  const adminId = localStorage.getItem('admin_id');

  const [statusFilter, setStatusFilter] = useState('pending_review');
  const [forms, setForms] = useState([]);
  const [keyword, setKeyword] = useState('');
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');

  const [processingFormId, setProcessingFormId] = useState(null);
  const [rejectingForm, setRejectingForm] = useState(null);
  const [rejectReason, setRejectReason] = useState('');
  const [rejectError, setRejectError] = useState('');

  useEffect(() => {
    loadForms(statusFilter);
  }, [statusFilter]);

  async function loadForms(status) {
    try {
      setLoading(true);
      setError('');

      const res = await getAdminTaxForms(status || undefined);

      if (res.data?.success === false) {
        throw new Error(res.data.err || '勞報單列表載入失敗');
      }

      setForms(res.data?.forms || []);
    } catch (err) {
      setError(
        getErrorMessage(err, '勞報單列表載入失敗')
      );
    } finally {
      setLoading(false);
    }
  }

  async function handleApprove(form) {
    if (!(await confirm({
      title: `確定要核准「${form.koc_name}」的勞報單嗎？`,
      confirmText: '核准',
    }))) return;

    try {
      setProcessingFormId(form.form_id);

      const res = await reviewAdminTaxForm({
        form_id: form.form_id,
        admin_id: adminId,
        action: 'approve',
      });

      if (res.data?.success === false) {
        throw new Error(res.data.err || '審核失敗');
      }

      loadForms(statusFilter);
    } catch (err) {
      toast.error(getErrorMessage(err, '審核失敗'));
    } finally {
      setProcessingFormId(null);
    }
  }

  function openRejectModal(form) {
    setRejectingForm(form);
    setRejectReason('');
    setRejectError('');
  }

  async function handleReject() {
    const reason = rejectReason.trim();
    if (!reason) {
      setRejectError('請填寫退回原因');
      return;
    }

    try {
      setProcessingFormId(rejectingForm.form_id);
      setRejectError('');

      const res = await reviewAdminTaxForm({
        form_id: rejectingForm.form_id,
        admin_id: adminId,
        action: 'reject',
        reject_reason: reason,
      });

      if (res.data?.success === false) {
        throw new Error(res.data.err || '退回失敗');
      }

      setRejectingForm(null);
      loadForms(statusFilter);
    } catch (err) {
      setRejectError(
        getErrorMessage(err, '退回失敗')
      );
    } finally {
      setProcessingFormId(null);
    }
  }

  // 搜尋：比對 KOC 姓名、勞報單編號、服務內容、金額
  const normalizedKeyword = keyword.trim().toLowerCase();
  const shownForms = normalizedKeyword
    ? forms.filter((form) =>
        [form.koc_name, form.form_id, form.service_content, form.amount]
          .some((text) => String(text ?? '').toLowerCase().includes(normalizedKeyword))
      )
    : forms;
  const emptyText = normalizedKeyword ? `找不到符合「${keyword.trim()}」的勞報單` : '目前沒有符合條件的勞報單';

  return (
    <div className="max-w-7xl mx-auto space-y-4 md:space-y-6 animate-in fade-in duration-500 pb-10">
      
      <div className="mb-4 md:mb-6 flex flex-col md:flex-row md:items-end md:justify-between gap-4">
        <div>
          <h2 className="text-2xl md:text-3xl font-display font-black text-ink">勞務報酬單審核</h2>
          <p className="text-muted mt-1.5 md:mt-2 text-xs md:text-sm font-medium">檢視並審核 KOC 提交的勞務報酬單與相關附件。</p>
        </div>
        <div className="relative w-full md:w-64">
          <Search size={16} className="absolute left-3.5 top-1/2 -translate-y-1/2 text-muted" />
          <input
            type="text"
            value={keyword}
            onChange={(e) => setKeyword(e.target.value)}
            placeholder="搜尋 KOC、單號或服務內容..."
            className="w-full pl-10 pr-4 py-2.5 bg-white border border-edge rounded-xl text-xs md:text-sm outline-none focus:border-brand focus:ring-2 focus:ring-brand/10 transition-all shadow-sm"
          />
        </div>
      </div>

      <div className="flex gap-2 sm:gap-3 mb-4 md:mb-6 overflow-x-auto custom-scrollbar pb-2">
        {STATUS_TABS.map((tab) => (
          <button
            key={tab.value}
            onClick={() => setStatusFilter(tab.value)}
            className={`px-4 sm:px-5 py-2 sm:py-2.5 rounded-xl text-xs sm:text-sm font-bold transition-all whitespace-nowrap ${
              statusFilter === tab.value
                ? 'bg-brand text-white shadow-md'
                : 'bg-white border border-edge text-muted hover:text-ink'
            }`}
          >
            {tab.label}
          </button>
        ))}
      </div>

      <div className="bg-white rounded-[1.5rem] md:rounded-[2rem] shadow-sm border border-edge overflow-hidden">
        
        <div className="md:hidden flex flex-col divide-y divide-edge">
          {loading && (
            <div className="p-10 text-center text-sm font-bold text-muted">載入中...</div>
          )}

          {!loading && error && (
            <div className="p-10 text-center text-sm font-bold text-red-500">{error}</div>
          )}

          {!loading && !error && shownForms.length === 0 && (
            <div className="p-10 text-center text-sm font-bold text-muted flex flex-col items-center gap-3">
              <FileText size={28} className="text-edge" />
              <span>{emptyText}</span>
            </div>
          )}

          {!loading && !error && shownForms.map((form) => (
            <div key={form.form_id} className="p-5 sm:p-6 hover:bg-mist transition-colors">
              <div className="flex justify-between items-start mb-4">
                <div className="flex items-center gap-2.5">
                  <div className="w-10 h-10 rounded-full bg-mist text-ink border border-edge flex items-center justify-center font-display font-black text-lg shrink-0 shadow-sm">
                    {form.koc_name?.charAt(0) || '?'}
                  </div>
                  <div className="font-bold text-ink text-sm">{form.koc_name || '-'}</div>
                </div>
                <div className="flex flex-col items-end gap-1">
                  <span className={`inline-block px-2 sm:px-2.5 py-1 rounded-md text-[10px] font-bold border tracking-widest ${STATUS_BADGE[form.status]?.cls || ''}`}>
                    {STATUS_BADGE[form.status]?.label || form.status}
                  </span>
                </div>
              </div>

              {form.status === 'rejected' && form.reject_reason && (
                <div className="mb-4 bg-red-50 border border-red-100 rounded-lg p-2.5 text-[11px] text-red-600 font-medium">
                  <span className="font-bold">退回原因：</span>{form.reject_reason}
                </div>
              )}

              <div className="bg-mist rounded-xl p-3.5 mb-4 flex flex-col gap-2.5 border border-edge/50">
                <div>
                  <div className="text-xs font-bold text-ink leading-tight mb-1">{form.service_content}</div>
                </div>
                <div className="flex items-center justify-between border-t border-edge/50 pt-2.5 mt-0.5">
                  <span className="text-[10px] font-bold text-muted flex items-center gap-1"><DollarSign size={12}/> 金額</span>
                  <span className="font-black text-brand text-sm">NT$ {(form.amount || 0).toLocaleString()}</span>
                </div>
                <div className="flex items-center justify-between gap-3">
                  <span className="shrink-0 text-[10px] font-bold text-muted flex items-center gap-1"><Banknote size={12}/> 申報收款帳戶</span>
                  <span className="min-w-0 text-right text-[10px] font-bold text-ink break-all">
                    {form.bank_account ? `${form.bank_code} ${form.bank_account}` : '未填寫（舊資料）'}
                  </span>
                </div>
                <div className="flex items-center justify-between">
                  <span className="text-[10px] font-bold text-muted flex items-center gap-1"><Calendar size={12}/> 提交時間</span>
                  <span className="text-[10px] font-bold text-ink">{formatDateTime(form.submitted_at)}</span>
                </div>
                <div className="flex items-start justify-between gap-3">
                  <span className="text-[10px] font-bold text-muted pt-1">勞報單檔案</span>
                  <TaxFormFiles form={form} onError={toast.error} />
                </div>
              </div>

              {form.status === 'pending_review' && (
                <div className="flex gap-2.5">
                  <button
                    onClick={() => openRejectModal(form)}
                    disabled={processingFormId === form.form_id}
                    className="flex-1 inline-flex justify-center items-center gap-1.5 bg-white border border-red-200 text-red-600 py-2.5 rounded-xl text-xs font-bold hover:bg-red-50 transition-all shadow-sm disabled:opacity-50"
                  >
                    <XCircle size={14} /> 退回
                  </button>
                  <button
                    onClick={() => handleApprove(form)}
                    disabled={processingFormId === form.form_id}
                    className="flex-1 inline-flex justify-center items-center gap-1.5 bg-brand text-white py-2.5 rounded-xl text-xs font-bold hover:bg-brand-dark transition-all shadow-sm disabled:opacity-50"
                  >
                    {processingFormId === form.form_id ? <Loader2 size={14} className="animate-spin" /> : <CheckCircle2 size={14} />}
                    審核通過
                  </button>
                </div>
              )}
            </div>
          ))}
        </div>

        <div className="hidden md:block overflow-x-auto custom-scrollbar">
          <table className="w-full text-left border-collapse whitespace-nowrap">
            <thead>
              <tr className="bg-mist border-b border-edge">
                <th className="px-6 py-4 text-xs font-bold text-muted uppercase tracking-wider">網紅姓名</th>
                <th className="px-6 py-4 text-xs font-bold text-muted uppercase tracking-wider">勞務內容</th>
                <th className="px-6 py-4 text-xs font-bold text-muted uppercase tracking-wider">金額</th>
                <th className="px-6 py-4 text-xs font-bold text-muted uppercase tracking-wider">申報收款帳戶</th>
                <th className="px-6 py-4 text-xs font-bold text-muted uppercase tracking-wider">提交時間</th>
                <th className="px-6 py-4 text-xs font-bold text-muted uppercase tracking-wider">狀態</th>
                <th className="px-6 py-4 text-xs font-bold text-muted uppercase tracking-wider">勞報單檔案</th>
                <th className="px-6 py-4 text-xs font-bold text-muted uppercase tracking-wider text-center">操作</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-edge">
              {loading && (
                <tr>
                  <td colSpan={8} className="px-6 py-16 text-center text-sm font-bold text-muted">
                    載入中...
                  </td>
                </tr>
              )}

              {!loading && error && (
                <tr>
                  <td colSpan={8} className="px-6 py-16 text-center text-sm font-bold text-red-500">
                    {error}
                  </td>
                </tr>
              )}

              {!loading && !error && shownForms.length === 0 && (
                <tr>
                  <td colSpan={8} className="px-6 py-16 text-center text-sm font-bold text-muted">
                    {emptyText}
                  </td>
                </tr>
              )}

              {!loading && !error && shownForms.map((form) => (
                <tr key={form.form_id} className="hover:bg-mist transition-colors group">
                  <td className="px-6 py-4">
                    <div className="flex items-center gap-3">
                      <div className="w-8 h-8 rounded-full bg-mist text-ink border border-edge flex items-center justify-center font-display font-black text-xs shadow-sm">
                        {form.koc_name?.charAt(0) || '?'}
                      </div>
                      <span className="text-sm font-bold text-ink">{form.koc_name || '-'}</span>
                    </div>
                  </td>
                  <td className="px-6 py-4">
                    <div className="text-sm font-bold text-ink">{form.service_content}</div>
                  </td>
                  <td className="px-6 py-4 text-sm font-black text-brand">
                    NT$ {(form.amount || 0).toLocaleString()}
                  </td>
                  <td className="px-6 py-4 text-xs font-bold text-ink">
                    {form.bank_account ? `${form.bank_code} ${form.bank_account}` : (
                      <span className="text-muted font-normal">未填寫（舊資料）</span>
                    )}
                  </td>
                  <td className="px-6 py-4 text-xs font-bold text-muted">
                    {formatDateTime(form.submitted_at)}
                  </td>
                  <td className="px-6 py-4">
                    <span className={`inline-block px-2.5 py-1 rounded-md text-[10px] font-bold border tracking-widest ${STATUS_BADGE[form.status]?.cls || ''}`}>
                      {STATUS_BADGE[form.status]?.label || form.status}
                    </span>
                    {form.status === 'rejected' && form.reject_reason && (
                      <div className="text-[10px] text-red-500 mt-1 max-w-[150px] truncate" title={form.reject_reason}>
                        {form.reject_reason}
                      </div>
                    )}
                  </td>
                  <td className="px-6 py-4">
                    <TaxFormFiles form={form} onError={toast.error} />
                  </td>
                  <td className="px-6 py-4">
                    {form.status === 'pending_review' ? (
                      <div className="flex items-center justify-center gap-2">
                        <button
                          onClick={() => handleApprove(form)}
                          disabled={processingFormId === form.form_id}
                          className="inline-flex items-center gap-1.5 bg-brand text-white px-3 py-2 rounded-lg text-[11px] font-bold hover:bg-brand-dark transition-all shadow-sm disabled:opacity-50"
                        >
                          {processingFormId === form.form_id ? (
                            <Loader2 size={14} className="animate-spin" />
                          ) : (
                            <CheckCircle2 size={14} />
                          )}
                          通過
                        </button>
                        <button
                          onClick={() => openRejectModal(form)}
                          disabled={processingFormId === form.form_id}
                          className="inline-flex items-center gap-1.5 bg-white border border-red-200 text-red-600 px-3 py-2 rounded-lg text-[11px] font-bold hover:bg-red-50 transition-all shadow-sm disabled:opacity-50"
                        >
                          <XCircle size={14} />
                          退回
                        </button>
                      </div>
                    ) : (
                      <span className="text-xs text-muted block text-center">-</span>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>

      {/* 退回勞報單彈窗 */}
      {rejectingForm && (
        <div
          className="fixed inset-0 bg-ink/60 backdrop-blur-sm flex items-center justify-center z-[100] animate-in fade-in duration-200 p-4"
          onClick={() => setRejectingForm(null)}
        >
          <div
            className="bg-white rounded-[1.5rem] sm:rounded-[2rem] p-6 sm:p-8 max-w-md w-full shadow-2xl border border-edge"
            onClick={(e) => e.stopPropagation()}
          >
            <h3 className="text-lg sm:text-xl font-display font-black text-ink mb-1">退回勞報單</h3>
            <p className="text-xs sm:text-sm font-bold text-muted mb-4 sm:mb-5">
              {rejectingForm.koc_name}・NT$ {(rejectingForm.amount || 0).toLocaleString()}
            </p>

            <div className="flex flex-wrap gap-2 mb-4">
              {QUICK_REJECT_REASONS.map((reason) => (
                <button
                  key={reason}
                  onClick={() => setRejectReason(reason)}
                  className="px-2.5 sm:px-3 py-1.5 rounded-lg text-[10px] sm:text-xs font-bold bg-cream text-muted hover:bg-edge hover:text-ink transition-colors"
                >
                  {reason}
                </button>
              ))}
            </div>

            <textarea
              rows={4}
              value={rejectReason}
              onChange={(e) => setRejectReason(e.target.value)}
              placeholder="請輸入退回原因，系統將自動寄信通知該名 KOC..."
              className="w-full bg-mist border border-edge rounded-xl px-4 py-3 text-xs sm:text-sm text-ink placeholder:text-muted/60 outline-none focus:ring-4 focus:ring-brand/10 focus:border-brand transition-all mb-2 resize-none shadow-sm"
            />
            {rejectError && (
              <p className="text-xs font-bold text-red-600 mb-3">{rejectError}</p>
            )}

            <div className="flex gap-2.5 sm:gap-3 mt-4">
              <button
                onClick={() => setRejectingForm(null)}
                className="flex-1 bg-white border border-edge text-muted py-2.5 sm:py-3 rounded-xl font-bold text-xs sm:text-sm hover:bg-mist hover:text-ink transition-all"
              >
                取消
              </button>
              <button
                onClick={handleReject}
                disabled={processingFormId === rejectingForm.form_id}
                className="flex-1 bg-brand text-white py-2.5 sm:py-3 rounded-xl font-bold text-xs sm:text-sm hover:bg-brand-dark transition-all shadow-md disabled:opacity-50 flex items-center justify-center gap-2"
              >
                {processingFormId === rejectingForm.form_id ? '處理中...' : '確認退回'}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}