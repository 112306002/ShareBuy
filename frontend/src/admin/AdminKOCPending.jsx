import React, { useState, useEffect } from 'react';
import { useNavigate } from 'react-router-dom';
import { ArrowLeft, Check, X, Mail, Instagram, Clock } from 'lucide-react';
import { getKOCPendingList, approveKOC, rejectKOC } from '../api/platform';
import { formatApiError } from '../errorMessage';
import { useToast } from '../vendor/components/ui/Toast';
import { useConfirm } from '../vendor/components/ui/ConfirmDialog';

const ROLE_LABELS = { 0: '廠商', 1: 'KOC', 2: '消費者' };

// embedded：放在「KOC 帳號管理」的「待審核申請」分頁裡，不顯示自己的頁面標題
// onCountChange(count)：待審數量變動時通知外層（分頁旁的數字）
export default function AdminKOCPending({ embedded = false, onCountChange } = {}) {
  const [pendingList, setPendingList] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [actioningId, setActioningId] = useState(null);

  // 批次同意：打勾選取的申請，以及處理進度（{ done, total }）
  const [selectedIds, setSelectedIds] = useState(() => new Set());
  const [batchProgress, setBatchProgress] = useState(null);
  const { toast } = useToast();
  const confirm = useConfirm();

  const [rejectModalOpen, setRejectModalOpen] = useState(false);
  const [rejectTarget, setRejectTarget] = useState(null);
  const [rejectReason, setRejectReason] = useState('');

  const fetchPendingList = async () => {
    setLoading(true);
    setError('');

    try {
      const res = await getKOCPendingList();

      if (res.data.success) {
        setPendingList(res.data.pending_list || []);
        setSelectedIds(new Set());
      } else {
        setPendingList([]);
        setError(formatApiError(res.data.err) || '載入失敗');
      }
    } catch (err) {
      console.error('載入 KOC 待確認清單失敗：', err);
      setPendingList([]);
      setError('載入失敗，請稍後再試');
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    fetchPendingList();
  }, []);

  useEffect(() => {
    if (!loading && !error) onCountChange?.(pendingList.length);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [pendingList.length, loading, error]);

  const handleApprove = async (koc) => {
    setActioningId(koc.koc_id);

    try {
      const res = await approveKOC({
        koc_id: koc.koc_id,
        admin_id: Number(localStorage.getItem('admin_id')),
      });
      if (res.data.success) {
        setPendingList((prev) =>
          prev.filter((item) => item.koc_id !== koc.koc_id)
        );
      } else {
        toast.error(formatApiError(res.data.err) || '確認失敗');
      }
    } catch (err) {
      console.error('同意 KOC 申請失敗：', err);
      toast.error('確認失敗，請稍後再試');
    } finally {
      setActioningId(null);
    }
  };

  const batchRunning = batchProgress !== null;
  const allSelected = pendingList.length > 0 && pendingList.every((koc) => selectedIds.has(koc.koc_id));
  const selectedKocs = pendingList.filter((koc) => selectedIds.has(koc.koc_id));

  const toggleSelected = (kocId) => {
    setSelectedIds((previous) => {
      const next = new Set(previous);
      if (next.has(kocId)) next.delete(kocId);
      else next.add(kocId);
      return next;
    });
  };

  const toggleSelectAll = () => {
    setSelectedIds(allSelected ? new Set() : new Set(pendingList.map((koc) => koc.koc_id)));
  };

  // 一筆一筆呼叫原本的「同意」（每筆都會寄通過通知信）；有幾筆失敗不影響其他筆，最後列出失敗原因
  const handleBatchApprove = async (targets) => {
    if (!targets.length) return;
    const confirmed = await confirm({
      title: `確定要同意 ${targets.length} 位使用者成為 KOC 嗎？`,
      description: '同意後每位申請人都會收到通過通知信，並可以開始接案。',
      confirmText: `同意 ${targets.length} 筆申請`,
    });
    if (!confirmed) return;

    const adminId = Number(localStorage.getItem('admin_id'));
    const approvedIds = [];
    const failures = [];
    setBatchProgress({ done: 0, total: targets.length });
    for (const [index, koc] of targets.entries()) {
      try {
        const res = await approveKOC({ koc_id: koc.koc_id, admin_id: adminId });
        if (!res.data.success) throw new Error(formatApiError(res.data.err) || '確認失敗');
        approvedIds.push(koc.koc_id);
      } catch (err) {
        const reason = formatApiError(err?.response?.data?.err) || (/[一-鿿]/.test(err?.message || '') ? err.message : '確認失敗');
        failures.push(`${koc.name || koc.koc_id}：${reason}`);
      }
      setBatchProgress({ done: index + 1, total: targets.length });
    }
    setBatchProgress(null);

    setPendingList((previous) => previous.filter((koc) => !approvedIds.includes(koc.koc_id)));
    setSelectedIds(new Set());
    if (failures.length) {
      toast.error(`已同意 ${approvedIds.length} 筆，${failures.length} 筆失敗：${failures.join('；')}`);
    } else {
      toast.success(`已同意 ${approvedIds.length} 筆 KOC 申請`);
    }
  };

  const openRejectModal = (koc) => {
    setRejectTarget(koc);
    setRejectReason('');
    setRejectModalOpen(true);
  };

  const closeRejectModal = () => {
    if (actioningId) return;

    setRejectModalOpen(false);
    setRejectTarget(null);
    setRejectReason('');
  };

  const handleReject = async () => {
    if (!rejectTarget) return;

    const adminId = Number(localStorage.getItem('admin_id'));

    setActioningId(rejectTarget.koc_id);

    try {
      const res = await rejectKOC({
        koc_id: rejectTarget.koc_id,
        admin_id: adminId,
        reject_reason: rejectReason.trim(),
      });

      if (res.data.success) {
        setPendingList((prev) =>
          prev.filter(
            (item) => item.koc_id !== rejectTarget.koc_id
          )
        );

        setRejectModalOpen(false);
        setRejectTarget(null);
        setRejectReason('');
      } else {
        toast.error(formatApiError(res.data.err) || '拒絕失敗');
      }
    } catch (err) {
      console.error('拒絕 KOC 申請失敗：', err);
      toast.error('拒絕失敗，請稍後再試');
    } finally {
      setActioningId(null);
    }
  };

  const formatAppliedAt = (value) => {
    if (!value) return '未提供';

    const date = new Date(value);

    if (Number.isNaN(date.getTime())) {
      return value;
    }

    return date.toLocaleString('zh-TW', {
      year: 'numeric',
      month: '2-digit',
      day: '2-digit',
      hour: '2-digit',
      minute: '2-digit',
    });
  };

  return (
    <div className={embedded ? 'space-y-4 md:space-y-6' : 'max-w-7xl mx-auto space-y-4 md:space-y-6 animate-in fade-in duration-500 pb-10'}>
      {/* 頁面標題 */}
      {!embedded && (
      <div className="flex flex-col md:flex-row justify-between items-start md:items-end mb-4 md:mb-8 gap-4">
        <div>
          <p className="font-mono text-brand font-medium text-[10px] md:text-xs tracking-[0.25em] mb-2 md:mb-2.5 uppercase">KOC REVIEW</p>
          <h1 className="text-2xl md:text-[28px] font-display font-bold text-ink flex items-center gap-3">
            KOC 待確認清單

            <span className="text-[10px] md:text-xs font-bold bg-mist text-muted px-2.5 py-1 rounded-md tracking-wider font-sans border border-edge">
              共 {pendingList.length} 筆
            </span>
          </h1>

          <p className="text-muted mt-1.5 md:mt-2 text-xs md:text-sm font-medium">
            確認使用者申請成為 KOC 的資格，檢視社群帳號後同意或婉拒。
          </p>
        </div>
      </div>
      )}

      {/* 列表內容區塊 */}
      <div className="bg-white rounded-[1.5rem] md:rounded-[2rem] shadow-sm border border-edge overflow-hidden">
        {/* 批次同意：全選／打勾選取後一次同意，或直接全部同意 */}
        {!loading && !error && pendingList.length > 0 && (
          <div className="flex flex-col gap-2 border-b border-edge bg-mist px-5 py-3 sm:flex-row sm:items-center sm:justify-between">
            <label className="inline-flex items-center gap-2 text-xs font-bold text-muted cursor-pointer">
              <input
                type="checkbox"
                checked={allSelected}
                disabled={batchRunning}
                onChange={toggleSelectAll}
                className="h-4 w-4 cursor-pointer accent-brand disabled:cursor-not-allowed"
              />
              {batchRunning
                ? `處理中 ${batchProgress.done} / ${batchProgress.total}...`
                : `全選（已選 ${selectedKocs.length} / ${pendingList.length} 筆）`}
            </label>
            <div className="flex flex-wrap gap-2">
              <button
                type="button"
                disabled={batchRunning || selectedKocs.length === 0}
                onClick={() => handleBatchApprove(selectedKocs)}
                className="inline-flex items-center gap-1 rounded-xl border border-brand bg-white px-4 py-2 text-xs font-bold text-brand hover:bg-brand-soft disabled:opacity-50 disabled:cursor-not-allowed"
              >
                <Check size={14} /> 同意所選（{selectedKocs.length}）
              </button>
              <button
                type="button"
                disabled={batchRunning}
                onClick={() => handleBatchApprove(pendingList)}
                className="inline-flex items-center gap-1 rounded-xl bg-brand px-4 py-2 text-xs font-bold text-white hover:bg-brand-dark disabled:opacity-50 disabled:cursor-not-allowed"
              >
                <Check size={14} /> 全部同意（{pendingList.length}）
              </button>
            </div>
          </div>
        )}
        
        <div className="md:hidden flex flex-col divide-y divide-edge">
          {loading && <div className="p-10 text-center text-sm font-bold text-muted">載入中...</div>}
          
          {!loading && error && (
            <div className="p-10 text-center text-sm font-bold text-brand flex flex-col items-center gap-3">
              <p>{error}</p>
              <button type="button" onClick={fetchPendingList} className="rounded-full bg-brand px-6 py-2.5 text-xs font-bold text-white transition-colors hover:bg-brand-dark">
                重新載入
              </button>
            </div>
          )}

          {!loading && !error && pendingList.length === 0 && (
            <div className="p-10 text-center text-sm font-bold text-muted flex flex-col items-center gap-3">
              <Clock size={28} className="text-edge" />
              <span>目前沒有待確認的 KOC 申請</span>
            </div>
          )}

          {!loading && !error && pendingList.map((koc) => {
            const isActioning = actioningId === koc.koc_id;

            return (
              <div key={koc.koc_id} className="p-5 sm:p-6 hover:bg-cream/30 transition-colors">
                {/* 申請人資訊 */}
                <div className="flex items-center gap-3 mb-4">
                  <input
                    type="checkbox"
                    aria-label={`選取 ${koc.name || koc.koc_id}`}
                    checked={selectedIds.has(koc.koc_id)}
                    disabled={batchRunning}
                    onChange={() => toggleSelected(koc.koc_id)}
                    className="h-4 w-4 shrink-0 cursor-pointer accent-brand disabled:cursor-not-allowed"
                  />
                  <div className="w-12 h-12 rounded-full bg-mist text-ink border border-edge flex items-center justify-center font-display font-black text-xl shrink-0 shadow-sm">
                    {koc.name?.charAt(0) || '?'}
                  </div>
                  <div className="flex-1 min-w-0">
                    <div className="font-bold text-ink text-sm truncate">{koc.name || '未提供姓名'}</div>
                    <div className="text-[11px] font-medium text-muted truncate mt-0.5">{koc.email || '未提供 Email'}</div>
                    <div className="text-[10px] font-medium text-muted/70 mt-0.5">KOC ID：{koc.koc_id}</div>
                  </div>
                </div>

                {/* 社群與時間區塊 */}
                <div className="bg-mist rounded-xl p-3.5 mb-4 flex flex-col gap-3 border border-edge/50">
                  <div className="flex flex-col gap-1.5">
                    <span className="text-[10px] font-bold text-muted">社群帳號</span>
                    <div className="flex flex-wrap gap-1.5">
                      {koc.ig_account && (
                        <a href={koc.ig_url || '#'} target={koc.ig_url ? "_blank" : "_self"} rel="noopener noreferrer" 
                           className={`text-[11px] font-bold px-2 py-1 rounded-md flex items-center gap-1 w-fit ${koc.ig_url ? 'text-brand bg-white border border-edge hover:underline shadow-sm' : 'text-muted bg-edge/30'}`}>
                          <Instagram size={12} /> {koc.ig_account}
                        </a>
                      )}
                      {koc.fb_account && (
                        <a href={koc.fb_url || '#'} target={koc.fb_url ? "_blank" : "_self"} rel="noopener noreferrer" 
                           className={`text-[11px] font-bold px-2 py-1 rounded-md flex items-center gap-1 w-fit ${koc.fb_url ? 'text-brand bg-white border border-edge hover:underline shadow-sm' : 'text-muted bg-edge/30'}`}>
                          FB: {koc.fb_account}
                        </a>
                      )}
                      {koc.threads_account && (
                        <a href={koc.threads_url || '#'} target={koc.threads_url ? "_blank" : "_self"} rel="noopener noreferrer" 
                           className={`text-[11px] font-bold px-2 py-1 rounded-md flex items-center gap-1 w-fit ${koc.threads_url ? 'text-brand bg-white border border-edge hover:underline shadow-sm' : 'text-muted bg-edge/30'}`}>
                          Threads: {koc.threads_account}
                        </a>
                      )}
                      {!koc.ig_account && !koc.fb_account && !koc.threads_account && (
                        <span className="text-[11px] font-medium text-muted">未提供社群帳號</span>
                      )}
                    </div>
                  </div>
                  <div className="flex items-center justify-between border-t border-edge pt-2 mt-1">
                    <span className="text-[10px] font-bold text-muted">申請時間</span>
                    <span className="text-[11px] font-bold text-ink">{formatAppliedAt(koc.applied_at)}</span>
                  </div>
                </div>

                {/* 操作按鈕 */}
                <div className="flex gap-2.5">
                  <button type="button" onClick={() => openRejectModal(koc)} disabled={isActioning || batchRunning} className="flex-1 inline-flex justify-center items-center gap-1 bg-white border border-edge text-muted py-2.5 rounded-xl text-xs font-bold hover:border-brand hover:text-brand transition-all shadow-sm disabled:opacity-50">
                    <X size={14} /> 拒絕
                  </button>
                  <button type="button" onClick={() => handleApprove(koc)} disabled={isActioning || batchRunning} className="flex-1 inline-flex justify-center items-center gap-1 bg-brand text-white py-2.5 rounded-xl text-xs font-bold hover:bg-brand-dark transition-all shadow-sm disabled:opacity-50">
                    <Check size={14} /> {isActioning ? '處理中' : '同意申請'}
                  </button>
                </div>
              </div>
            );
          })}
        </div>

        <div className="hidden md:block overflow-x-auto custom-scrollbar">
          <table className="w-full text-left border-collapse whitespace-nowrap">
            <thead>
              <tr className="bg-mist border-b border-edge">
                <th className="pl-6 py-4 w-10">
                  <input
                    type="checkbox"
                    aria-label="全選"
                    checked={allSelected}
                    disabled={pendingList.length === 0 || batchRunning}
                    onChange={toggleSelectAll}
                    className="h-4 w-4 cursor-pointer accent-brand disabled:cursor-not-allowed"
                  />
                </th>
                <th className="px-6 py-4 text-xs font-bold text-muted uppercase tracking-wider">申請人</th>
                <th className="px-6 py-4 text-xs font-bold text-muted uppercase tracking-wider">社群帳號</th>
                <th className="px-6 py-4 text-xs font-bold text-muted uppercase tracking-wider">申請時間</th>
                <th className="px-6 py-4 text-xs font-bold text-muted uppercase tracking-wider text-center">操作</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-edge">
              {loading && <tr><td colSpan={5}><div className="py-20 text-center text-muted font-bold">載入中...</div></td></tr>}
              {!loading && error && (
                <tr>
                  <td colSpan={5}>
                    <div className="py-20 text-center text-brand font-bold flex flex-col items-center gap-3">
                      <p>{error}</p>
                      <button type="button" onClick={fetchPendingList} className="rounded-full bg-brand px-6 py-2.5 text-sm font-bold text-white transition-colors hover:bg-brand-dark">
                        重新載入
                      </button>
                    </div>
                  </td>
                </tr>
              )}
              {!loading && !error && pendingList.length === 0 && (
                <tr>
                  <td colSpan={5}>
                    <div className="py-20 text-center text-muted font-bold flex flex-col items-center gap-3">
                      <Clock size={32} className="text-edge" />
                      <span>目前沒有待確認的 KOC 申請</span>
                    </div>
                  </td>
                </tr>
              )}
              {!loading && !error && pendingList.map((koc) => {
                const isActioning = actioningId === koc.koc_id;
                return (
                  <tr key={koc.koc_id} className={`hover:bg-cream/50 transition-colors group ${selectedIds.has(koc.koc_id) ? 'bg-brand-soft/40' : ''}`}>
                    <td className="pl-6 py-4 w-10">
                      <input
                        type="checkbox"
                        aria-label={`選取 ${koc.name || koc.koc_id}`}
                        checked={selectedIds.has(koc.koc_id)}
                        disabled={batchRunning}
                        onChange={() => toggleSelected(koc.koc_id)}
                        className="h-4 w-4 cursor-pointer accent-brand disabled:cursor-not-allowed"
                      />
                    </td>
                    <td className="px-6 py-4">
                      <div className="flex items-center gap-3">
                        <div className="w-10 h-10 rounded-full bg-mist text-ink border border-edge flex items-center justify-center font-display font-black text-lg">
                          {koc.name?.charAt(0) || '?'}
                        </div>
                        <div>
                          <div className="font-bold text-ink">{koc.name || '未提供姓名'}</div>
                          <div className="text-xs font-medium text-muted">{koc.email || '未提供 Email'}</div>
                          <div className="text-[11px] font-medium text-muted/70 mt-1">KOC ID：{koc.koc_id}</div>
                        </div>
                      </div>
                    </td>
                    <td className="px-6 py-4">
                      <div className="flex flex-wrap gap-1.5 max-w-[300px]">
                        {koc.ig_account && (
                          <a href={koc.ig_url || '#'} target={koc.ig_url ? "_blank" : "_self"} rel="noopener noreferrer" 
                             className={`inline-block whitespace-nowrap text-xs font-bold px-2 py-1 rounded-md flex items-center gap-1 w-fit ${koc.ig_url ? 'text-brand bg-white border border-edge hover:underline shadow-sm' : 'text-muted bg-edge/30'}`}>
                            <Instagram size={11} /> {koc.ig_account}
                          </a>
                        )}
                        {koc.fb_account && (
                          <a href={koc.fb_url || '#'} target={koc.fb_url ? "_blank" : "_self"} rel="noopener noreferrer" 
                             className={`inline-block whitespace-nowrap text-xs font-bold px-2 py-1 rounded-md flex items-center gap-1 w-fit ${koc.fb_url ? 'text-brand bg-white border border-edge hover:underline shadow-sm' : 'text-muted bg-edge/30'}`}>
                            FB: {koc.fb_account}
                          </a>
                        )}
                        {koc.threads_account && (
                          <a href={koc.threads_url || '#'} target={koc.threads_url ? "_blank" : "_self"} rel="noopener noreferrer" 
                             className={`inline-block whitespace-nowrap text-xs font-bold px-2 py-1 rounded-md flex items-center gap-1 w-fit ${koc.threads_url ? 'text-brand bg-white border border-edge hover:underline shadow-sm' : 'text-muted bg-edge/30'}`}>
                            Threads: {koc.threads_account}
                          </a>
                        )}
                        {!koc.ig_account && !koc.fb_account && !koc.threads_account && (
                          <span className="text-xs font-medium text-muted">未提供社群帳號</span>
                        )}
                      </div>
                    </td>
                    <td className="px-6 py-4 text-xs font-bold text-muted">
                      {formatAppliedAt(koc.applied_at)}
                    </td>
                    <td className="px-6 py-4">
                      <div className="flex items-center justify-center gap-2">
                        <button type="button" onClick={() => handleApprove(koc)} disabled={isActioning || batchRunning} className="inline-flex items-center gap-1 bg-brand text-white px-4 py-2.5 rounded-xl text-xs font-bold hover:bg-brand-dark transition-all shadow-sm disabled:opacity-50 disabled:cursor-not-allowed">
                          <Check size={14} /> {isActioning ? '處理中' : '同意'}
                        </button>
                        <button type="button" onClick={() => openRejectModal(koc)} disabled={isActioning || batchRunning} className="inline-flex items-center gap-1 bg-white border border-edge text-muted px-4 py-2.5 rounded-xl text-xs font-bold hover:border-brand hover:text-brand transition-all shadow-sm disabled:opacity-50 disabled:cursor-not-allowed">
                          <X size={14} /> 拒絕
                        </button>
                      </div>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </div>

      {/* 拒絕申請彈窗 */}
      {rejectModalOpen && (
        <div className="fixed inset-0 bg-black/50 backdrop-blur-sm flex items-center justify-center z-[1000] p-4" onClick={closeRejectModal}>
          <div className="bg-white rounded-[1.5rem] sm:rounded-[2rem] p-6 sm:p-8 max-w-md w-full shadow-2xl animate-in zoom-in-95 duration-200" onClick={(event) => event.stopPropagation()}>
            <h3 className="text-lg sm:text-xl font-display font-black text-ink mb-2">拒絕 KOC 申請</h3>
            <p className="text-xs sm:text-sm text-muted mb-5 font-medium leading-relaxed">
              請填寫拒絕原因，將會顯示給申請人參考（<span className="font-bold text-ink">{rejectTarget?.name || '未提供姓名'}</span>）。
            </p>
            <textarea
              rows={4}
              value={rejectReason}
              onChange={(event) => setRejectReason(event.target.value)}
              placeholder="例如：社群帳號未公開、資料不完整等"
              className="w-full rounded-xl border border-edge bg-white px-4 py-3 text-sm outline-none focus:border-brand focus:ring-4 focus:ring-brand/10 resize-none mb-2 transition-all shadow-sm"
            />
            <div className="text-right text-[10px] sm:text-xs font-bold text-muted mb-6">
              {rejectReason.length} 字
            </div>
            <div className="flex gap-3">
              <button type="button" onClick={closeRejectModal} disabled={actioningId === rejectTarget?.koc_id} className="flex-1 rounded-xl border border-edge text-muted py-3 text-xs sm:text-sm font-bold hover:bg-mist hover:text-ink transition-colors disabled:opacity-50">
                取消
              </button>
              <button type="button" onClick={handleReject} disabled={actioningId === rejectTarget?.koc_id} className="flex-1 rounded-xl bg-brand text-white py-3 text-xs sm:text-sm font-bold hover:bg-brand-dark transition-colors shadow-md disabled:opacity-50 disabled:cursor-not-allowed">
                {actioningId === rejectTarget?.koc_id ? '處理中...' : '確認拒絕'}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}