import React, { useState, useEffect } from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import { Search, ClipboardCheck, ChevronRight, Users } from 'lucide-react';
import { getKOCList, getKOCPendingList } from '../api/platform';
import { formatApiError } from '../errorMessage';
import AdminKOCPending from './AdminKOCPending';

// KOC 帳號管理：「已通過的 KOC」與「待審核申請」用分頁切換（網址 ?tab=pending 直接打開待審核），
// 待審核分頁旁標出還有幾筆沒審
export default function AdminKOC() {
  const navigate = useNavigate();
  const [searchParams, setSearchParams] = useSearchParams();
  const tab = searchParams.get('tab') === 'pending' ? 'pending' : 'accounts';
  const setTab = (next) => setSearchParams(next === 'pending' ? { tab: 'pending' } : {}, { replace: true });

  const [kocs, setKocs] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const [keyword, setKeyword] = useState('');
  // 待審核申請數，只用來在分頁旁顯示數字；載入失敗就不顯示，不影響列表
  const [pendingCount, setPendingCount] = useState(null);

  useEffect(() => {
    getKOCPendingList()
      .then((res) => {
        if (res.data.success) setPendingCount((res.data.pending_list || []).length);
      })
      .catch((err) => console.error('載入待審核數量失敗', err));
  }, []);

  // 每次切回「已通過的 KOC」都重新抓，剛在待審核分頁同意的人才會出現
  useEffect(() => {
    if (tab !== 'accounts') return;
    const fetchList = async () => {
      setLoading(true);
      setError(null);
      try {
        const res = await getKOCList();
        if (res.data.success) {
          setKocs(res.data.koc_list || []);
        } else {
          setError(formatApiError(res.data.err) || '載入失敗');
        }
      } catch (err) {
        console.error('載入 KOC 列表失敗', err);
        setError('載入失敗，請稍後再試');
      } finally {
        setLoading(false);
      }
    };
    fetchList();
  }, [tab]);

  const filteredKOCs = kocs.filter((koc) => {
    if (!keyword.trim()) return true;
    const kw = keyword.trim().toLowerCase();
    return (
      koc.name?.toLowerCase().includes(kw) ||
      koc.ig_account?.toLowerCase().includes(kw) ||
      koc.fb_account?.toLowerCase().includes(kw) ||
      koc.threads_account?.toLowerCase().includes(kw)
    );
  });

  const handleViewDetail = (koc) => {
    // 修正路徑以對應 AdminApp.jsx 中的設定
    navigate(`/admin/koc/${koc.koc_id}`, { state: { koc } });
  };

  // 狀態標籤組件
  const renderStatusBadge = (status) => {
    const isEnabled = status === 0;
    return (
      <span className={`inline-flex items-center gap-1.5 text-[10px] md:text-xs font-bold px-2 md:px-2.5 py-1 rounded-md border ${
        isEnabled
          ? 'bg-emerald-50 text-emerald-600 border-emerald-200'
          : 'bg-red-50 text-red-600 border-red-200'
      }`}>
        <div className={`w-1.5 h-1.5 rounded-full ${isEnabled ? 'bg-emerald-500' : 'bg-red-500'}`}></div>
        {isEnabled ? '已啟用' : '已停權'}
      </span>
    );
  };

  return (
    <div className="max-w-7xl mx-auto space-y-4 md:space-y-6 animate-in fade-in duration-500 pb-10">

      {/* 頂部標題與工具列 (自適應排列) */}
      <div className="flex flex-col md:flex-row justify-between items-start md:items-end mb-4 md:mb-8 gap-4">
        <div>
          <p className="font-mono text-brand font-medium text-[10px] md:text-xs tracking-[0.25em] mb-2 md:mb-2.5 uppercase">KOC ACCOUNTS</p>
          <h1 className="text-2xl md:text-[28px] font-display font-bold text-ink flex items-center gap-3">
            KOC 帳號管理
          </h1>
          <p className="text-muted mt-1.5 md:mt-2 text-xs md:text-sm font-medium">
            {tab === 'accounts'
              ? '檢視平台所有已通過審核的 KOC 資料與社群狀態。'
              : '審核使用者申請成為 KOC 的資格，確認社群帳號後同意或拒絕。'}
          </p>
        </div>

        <div className="flex flex-col sm:flex-row items-stretch sm:items-center gap-2 sm:gap-3 w-full md:w-auto">
          {/* 搜尋框（只在已通過的 KOC 分頁） */}
          {tab === 'accounts' && (
          <div className="relative flex-1 sm:w-64">
            <Search size={16} className="absolute left-3.5 top-1/2 -translate-y-1/2 text-muted" />
            <input
              type="text"
              value={keyword}
              onChange={(e) => setKeyword(e.target.value)}
              placeholder="搜尋姓名或社群帳號..."
              className="w-full pl-10 pr-4 py-2.5 bg-white border border-edge rounded-xl text-xs md:text-sm outline-none focus:border-brand focus:ring-2 focus:ring-brand/10 transition-all shadow-sm"
            />
          </div>
          )}
        </div>
      </div>

      {/* 分頁：已通過的 KOC／待審核申請（旁邊標還有幾筆沒審） */}
      <div className="flex gap-1 sm:gap-4 border-b border-edge pb-px overflow-x-auto custom-scrollbar whitespace-nowrap">
        <button
          type="button"
          onClick={() => setTab('accounts')}
          className={`flex items-center gap-1.5 sm:gap-2 px-4 sm:px-6 py-2.5 sm:py-3 font-bold text-xs sm:text-sm border-b-2 transition-all ${
            tab === 'accounts' ? 'border-brand text-brand' : 'border-transparent text-muted hover:text-ink'
          }`}
        >
          <Users size={16} /> 已通過的 KOC
          {tab === 'accounts' && !loading && (
            <span className="text-[10px] sm:text-xs font-bold bg-cream text-muted px-2 py-0.5 rounded-md border border-edge">{filteredKOCs.length}</span>
          )}
        </button>
        <button
          type="button"
          onClick={() => setTab('pending')}
          className={`flex items-center gap-1.5 sm:gap-2 px-4 sm:px-6 py-2.5 sm:py-3 font-bold text-xs sm:text-sm border-b-2 transition-all ${
            tab === 'pending' ? 'border-brand text-brand' : 'border-transparent text-muted hover:text-ink'
          }`}
        >
          <ClipboardCheck size={16} /> 待審核申請
          {pendingCount > 0 && (
            <span className="min-w-[1.25rem] h-5 px-1.5 rounded-full bg-brand text-white text-[10px] sm:text-[11px] font-black flex items-center justify-center" aria-label={`${pendingCount} 筆待審核`}>
              {pendingCount > 99 ? '99+' : pendingCount}
            </span>
          )}
        </button>
      </div>

      {tab === 'pending' && <AdminKOCPending embedded onCountChange={setPendingCount} />}

      {/* 列表內容區塊 */}
      {tab === 'accounts' && (
      <div className="bg-white rounded-[1.5rem] md:rounded-[2rem] shadow-sm border border-edge overflow-hidden">
        
        {/* === 手機版視圖 (卡片式) === */}
        <div className="md:hidden flex flex-col divide-y divide-edge">
          {loading && <div className="p-10 text-center text-sm font-bold text-muted">載入中...</div>}
          {!loading && error && <div className="p-10 text-center text-sm font-bold text-red-500">{error}</div>}
          {!loading && !error && filteredKOCs.length === 0 && (
            <div className="p-10 text-center text-sm font-bold text-muted flex flex-col items-center gap-3">
              <Users size={28} className="text-edge" />
              <span>目前沒有已通過審核的 KOC</span>
            </div>
          )}

          {!loading && !error && filteredKOCs.map((koc) => (
            <div key={koc.koc_id} className="p-5 sm:p-6 hover:bg-brand-soft/30 transition-colors">
              <div className="flex justify-between items-start mb-4">
                <div className="flex items-center gap-3">
                  <div className="w-12 h-12 rounded-full bg-brand text-white flex items-center justify-center font-display font-black text-xl shrink-0 shadow-sm">
                    {koc.name?.charAt(0) || '?'}
                  </div>
                  <div className="flex-1 min-w-0">
                    <div className="font-bold text-ink text-sm truncate">{koc.name}</div>
                    <div className="text-[11px] font-medium text-muted truncate mt-0.5">ID: {koc.koc_id}</div>
                  </div>
                </div>
                {renderStatusBadge(koc.status)}
              </div>

              <div className="bg-mist rounded-xl p-3.5 mb-4 flex flex-col gap-2 border border-edge/50">
                <span className="text-[10px] font-bold text-muted">綁定社群</span>
                <div className="flex flex-wrap gap-1.5">
                  {koc.ig_account && (
                    <span className="text-[11px] font-bold text-muted bg-white border border-edge px-2 py-1 rounded-md shadow-sm">IG @{koc.ig_account}</span>
                  )}
                  {koc.fb_account && (
                    <span className="text-[11px] font-bold text-muted bg-white border border-edge px-2 py-1 rounded-md shadow-sm">FB {koc.fb_account}</span>
                  )}
                  {koc.threads_account && (
                    <span className="text-[11px] font-bold text-muted bg-white border border-edge px-2 py-1 rounded-md shadow-sm">Threads @{koc.threads_account}</span>
                  )}
                  {!koc.ig_account && !koc.fb_account && !koc.threads_account && (
                    <span className="text-[11px] font-medium text-muted">未綁定</span>
                  )}
                </div>
              </div>

              <button
                onClick={() => handleViewDetail(koc)}
                className="w-full flex justify-center items-center gap-1 bg-white border border-edge text-ink px-4 py-2.5 rounded-xl text-xs font-bold hover:border-brand hover:bg-cream transition-all shadow-sm"
              >
                查看數據 <ChevronRight size={14} />
              </button>
            </div>
          ))}
        </div>

        {/* === 電腦版視圖 (表格) === */}
        <div className="hidden md:block overflow-x-auto custom-scrollbar">
          <table className="w-full text-left border-collapse whitespace-nowrap">
            <thead>
              <tr className="bg-mist border-b border-edge">
                <th className="px-6 py-4 text-xs font-bold text-muted uppercase tracking-wider">KOC 用戶</th>
                <th className="px-6 py-4 text-xs font-bold text-muted uppercase tracking-wider">社群帳號</th>
                <th className="px-6 py-4 text-xs font-bold text-muted uppercase tracking-wider">狀態</th>
                <th className="px-6 py-4 text-xs font-bold text-muted uppercase tracking-wider text-center">操作</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-edge">
              {loading && (
                <tr>
                  <td colSpan="4" className="px-6 py-16 text-center text-sm font-bold text-muted">載入中...</td>
                </tr>
              )}

              {!loading && error && (
                <tr>
                  <td colSpan="4" className="px-6 py-16 text-center text-sm font-bold text-red-500">{error}</td>
                </tr>
              )}

              {!loading && !error && filteredKOCs.length === 0 && (
                <tr>
                  <td colSpan="4" className="px-6 py-16 text-center text-sm font-bold text-muted">目前沒有已通過審核的 KOC</td>
                </tr>
              )}

              {!loading && !error && filteredKOCs.map((koc) => (
                <tr key={koc.koc_id} className="hover:bg-brand-soft/30 transition-colors group">
                  <td className="px-6 py-4">
                    <div className="flex items-center gap-3">
                      <div className="w-10 h-10 rounded-full bg-brand text-white flex items-center justify-center font-display font-black text-lg shadow-sm">
                        {koc.name?.charAt(0) || '?'}
                      </div>
                      <div>
                        <div className="font-bold text-ink">{koc.name}</div>
                        <div className="text-xs font-medium text-muted">ID: {koc.koc_id}</div>
                      </div>
                    </div>
                  </td>
                  <td className="px-6 py-4">
                    <div className="flex flex-wrap gap-1.5 max-w-[300px]">
                      {koc.ig_account && (
                        <span className="inline-block whitespace-nowrap text-xs font-bold text-muted bg-mist border border-edge px-2 py-0.5 rounded-md">IG @{koc.ig_account}</span>
                      )}
                      {koc.fb_account && (
                        <span className="inline-block whitespace-nowrap text-xs font-bold text-muted bg-mist border border-edge px-2 py-0.5 rounded-md">FB {koc.fb_account}</span>
                      )}
                      {koc.threads_account && (
                        <span className="inline-block whitespace-nowrap text-xs font-bold text-muted bg-mist border border-edge px-2 py-0.5 rounded-md">Threads @{koc.threads_account}</span>
                      )}
                      {!koc.ig_account && !koc.fb_account && !koc.threads_account && (
                        <span className="text-xs font-medium text-muted">未綁定</span>
                      )}
                    </div>
                  </td>
                  <td className="px-6 py-4">
                    {renderStatusBadge(koc.status)}
                  </td>
                  <td className="px-6 py-4 text-center">
                    <button
                      onClick={() => handleViewDetail(koc)}
                      className="inline-flex items-center gap-1 bg-white border border-edge text-ink px-4 py-2 rounded-lg text-xs font-bold hover:border-brand hover:shadow-sm transition-all"
                    >
                      查看數據 <ChevronRight size={14} />
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
      )}
    </div>
  );
}