import React, { useState, useEffect, useMemo } from 'react';
import { getAdminAuditLogs } from '../api/platform';
import { getErrorMessage } from '../errorMessage';
import { AUDIT_ACTION_LABELS, getAuditActionLabel } from './auditActionLabels';
import { Search, ShieldAlert, CheckCircle, Edit, History, AlertCircle, X } from 'lucide-react';

const ALL = 'all';
// 「操作類型」選單裡的「舊功能的紀錄」：已經不會再寫入的類型集中在這一項
const LEGACY = 'legacy';
const PAGE_SIZE = 20;

const ROLE_STYLES = {
  super_admin: 'bg-ink text-white',
  reviewer: 'bg-brand-soft text-brand',
  finance: 'bg-gold-soft text-gold-ink',
  catalog: 'bg-cream text-ink',
  support: 'bg-mist text-muted border border-edge',
};

const normalizeRole = (value) => (value || '').trim().toLowerCase().replace(/ /g, '_');

// 依 action_type 代碼判斷徽章樣式：成功類（核准、撥款完成、同意退款）、
// 負面類（退回、失敗、維持拒絕），其餘為一般狀態變更
const getActionTone = (type = '') => {
  if (type.startsWith('reject') || type.endsWith('_reject') || type.includes('failed')) {
    return 'negative';
  }
  if (
    type.startsWith('approve') ||
    type.endsWith('_approve') ||
    type.endsWith('_paid') ||
    type.endsWith('_completed') ||
    type === 'confirm_vendor_monthly_payout'
  ) {
    return 'positive';
  }
  return 'neutral';
};

const ACTION_BADGES = {
  positive: { Icon: CheckCircle, color: 'text-gold bg-cream border-gold/30' },
  negative: { Icon: ShieldAlert, color: 'text-brand bg-brand-soft border-brand/20' },
  neutral: { Icon: Edit, color: 'text-ink bg-white border-edge' },
};

function ActionBadge({ log }) {
  const { Icon, color } = ACTION_BADGES[getActionTone(log.actionType)];
  return (
    <span className={`inline-flex items-center gap-1.5 text-xs font-bold px-2.5 py-1 rounded-md border whitespace-nowrap ${color}`}>
      <Icon size={13} className="shrink-0" />
      {log.actionLabel}
    </span>
  );
}

function RoleBadge({ log }) {
  if (!log.roleLabel) return null;
  return (
    <span className={`inline-block text-[10px] font-bold px-1.5 py-0.5 rounded whitespace-nowrap ${ROLE_STYLES[log.role] || 'bg-mist text-muted'}`}>
      {log.roleLabel}
    </span>
  );
}

// 操作對象：一個對象一行，例如「廠商　水壺廠」「退貨單　8f2c…」
function Targets({ targets }) {
  if (targets.length === 0) return <span className="text-xs text-muted">—</span>;
  return (
    <div className="space-y-1">
      {targets.map((target) => (
        <div key={`${target.label}-${target.value}`} className="flex items-baseline gap-2 text-xs min-w-0">
          <span className="shrink-0 font-bold text-muted">{target.label}</span>
          <span className="font-bold text-ink truncate max-w-[200px]" title={String(target.value)}>{target.value}</span>
        </div>
      ))}
    </div>
  );
}

const selectClass =
  'w-full px-3.5 py-2.5 bg-white border border-edge rounded-xl text-xs md:text-sm font-bold text-ink outline-none focus:border-brand cursor-pointer';

export default function AdminLogs() {
  const isSuperAdmin = normalizeRole(localStorage.getItem('admin_role')) === 'super_admin';
  const [logs, setLogs] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [page, setPage] = useState(1);
  const [search, setSearch] = useState('');
  const [filterType, setFilterType] = useState(ALL);
  const [filterRole, setFilterRole] = useState(ALL);
  const [filterAdmin, setFilterAdmin] = useState(ALL);

  useEffect(() => {
    const fetchLogs = async () => {
      try {
        // 後端依登入者決定範圍：超級管理員拿到所有人的紀錄，其他角色只拿到自己的
        const response = await getAdminAuditLogs();
        const data = Array.isArray(response.data) ? response.data : [];
        const sorted = [...data].sort((a, b) => new Date(b.created_at) - new Date(a.created_at));

        setLogs(sorted.map((log) => ({
          logId: log.Log_id,
          adminId: String(log.Admin_id),
          adminName: log.Admin_name || `管理員 #${log.Admin_id}`,
          role: normalizeRole(log.Admin_role),
          roleLabel: log.Admin_role_label || '',
          actionType: log.Action_type,
          actionLabel: getAuditActionLabel(log),
          isLegacy: log.Is_legacy_action ?? !AUDIT_ACTION_LABELS[log.Action_type],
          targets: log.Targets || [],
          actionReason: log.Action_reason || '',
          createdAt: log.created_at
            ? new Date(log.created_at).toLocaleString('zh-TW', { hour12: false })
            : '-',
        })));
      } catch (err) {
        console.error('操作紀錄載入失敗', err);
        setError(getErrorMessage(err, '操作紀錄載入失敗，請稍後再試'));
      } finally {
        setLoading(false);
      }
    };
    fetchLogs();
  }, []);

  // 角色、管理員選單只列出紀錄裡出現過的；選了角色後，管理員選單只列該角色的人
  const roleOptions = useMemo(
    () => Array.from(new Map(logs.map((log) => [log.role, log.roleLabel])).entries()).filter(([, label]) => label),
    [logs]
  );
  const adminOptions = useMemo(
    () => Array.from(
      new Map(
        logs
          .filter((log) => filterRole === ALL || log.role === filterRole)
          .map((log) => [log.adminId, log.adminName])
      ).entries()
    ),
    [logs, filterRole]
  );
  const hasLegacyLogs = logs.some((log) => log.isLegacy);

  const keyword = search.trim().toLowerCase();
  const filtered = logs.filter((log) => {
    if (filterType === LEGACY ? !log.isLegacy : filterType !== ALL && log.actionType !== filterType) return false;
    if (filterRole !== ALL && log.role !== filterRole) return false;
    if (filterAdmin !== ALL && log.adminId !== filterAdmin) return false;
    if (!keyword) return true;
    return [
      log.adminName,
      log.actionLabel,
      log.actionReason,
      ...log.targets.flatMap((target) => [target.label, String(target.value)]),
    ].some((text) => (text || '').toLowerCase().includes(keyword));
  });

  const hasFilters = keyword || filterType !== ALL || filterRole !== ALL || filterAdmin !== ALL;
  const clearFilters = () => {
    setSearch('');
    setFilterType(ALL);
    setFilterRole(ALL);
    setFilterAdmin(ALL);
  };

  const totalPages = Math.max(1, Math.ceil(filtered.length / PAGE_SIZE));
  // 篩選後筆數變少時，目前頁碼可能超出範圍
  const currentPage = Math.min(page, totalPages);
  const pageLogs = filtered.slice((currentPage - 1) * PAGE_SIZE, currentPage * PAGE_SIZE);

  // 換篩選條件或搜尋時回到第 1 頁
  useEffect(() => {
    setPage(1);
  }, [search, filterType, filterRole, filterAdmin]);

  const emptyText = hasFilters ? '沒有符合篩選條件的操作紀錄' : '目前沒有操作紀錄';

  return (
    <div className="max-w-7xl mx-auto space-y-4 md:space-y-6 animate-in fade-in duration-500 pb-10">

      <div>
        <p className="font-mono text-brand font-medium text-[10px] md:text-xs tracking-[0.25em] mb-2 md:mb-2.5 uppercase">SYSTEM LOGS</p>
        <h1 className="text-2xl md:text-[28px] font-display font-bold text-ink">系統操作紀錄</h1>
        <p className="text-muted mt-1.5 md:mt-2 text-xs md:text-sm font-medium">
          {isSuperAdmin
            ? '所有管理員的核准、撥款、退貨與帳號變更紀錄，可依角色或管理員篩選。'
            : '你自己的核准、撥款、退貨等操作紀錄。超級管理員可以查看所有管理員的紀錄。'}
        </p>
      </div>

      {/* 篩選列 */}
      <div className="bg-white rounded-2xl border border-edge shadow-sm p-3 md:p-4">
        <div className={`grid grid-cols-1 sm:grid-cols-2 gap-2 md:gap-3 ${isSuperAdmin ? 'lg:grid-cols-[1fr_1fr_1fr_1.5fr]' : 'lg:grid-cols-[1fr_2fr]'}`}>
          <label className="block">
            <span className="block text-[10px] font-bold text-muted mb-1">操作類型</span>
            <select value={filterType} onChange={(e) => setFilterType(e.target.value)} className={selectClass}>
              <option value={ALL}>全部類型</option>
              {Object.entries(AUDIT_ACTION_LABELS).map(([type, label]) => (
                <option key={type} value={type}>{label}</option>
              ))}
              {hasLegacyLogs && <option value={LEGACY}>舊功能的紀錄</option>}
            </select>
          </label>

          {isSuperAdmin && (
            <>
              <label className="block">
                <span className="block text-[10px] font-bold text-muted mb-1">角色</span>
                <select
                  value={filterRole}
                  onChange={(e) => {
                    setFilterRole(e.target.value);
                    setFilterAdmin(ALL);
                  }}
                  className={selectClass}
                >
                  <option value={ALL}>全部角色</option>
                  {roleOptions.map(([role, label]) => (
                    <option key={role} value={role}>{label}</option>
                  ))}
                </select>
              </label>
              <label className="block">
                <span className="block text-[10px] font-bold text-muted mb-1">管理員</span>
                <select value={filterAdmin} onChange={(e) => setFilterAdmin(e.target.value)} className={selectClass}>
                  <option value={ALL}>全部管理員</option>
                  {adminOptions.map(([id, name]) => (
                    <option key={id} value={id}>{name}</option>
                  ))}
                </select>
              </label>
            </>
          )}

          <label className="block">
            <span className="block text-[10px] font-bold text-muted mb-1">搜尋</span>
            <div className="relative">
              <Search size={16} className="absolute left-3.5 top-1/2 -translate-y-1/2 text-muted" />
              <input
                type="search"
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                placeholder={isSuperAdmin ? '管理員、廠商、KOC、說明…' : '廠商、KOC、說明…'}
                className="w-full pl-10 pr-4 py-2.5 bg-white border border-edge rounded-xl text-xs md:text-sm outline-none focus:border-brand focus:ring-2 focus:ring-brand/10 transition-all"
              />
            </div>
          </label>
        </div>

        {hasFilters && (
          <div className="mt-3 flex items-center justify-between gap-3 text-xs font-bold text-muted">
            <span>符合條件 {filtered.length} 筆</span>
            <button type="button" onClick={clearFilters} className="inline-flex items-center gap-1 hover:text-ink">
              <X size={14} /> 清除篩選
            </button>
          </div>
        )}
      </div>

      {/* 紀錄列表 */}
      <div className="bg-white rounded-[1.5rem] md:rounded-[2rem] shadow-sm border border-edge overflow-hidden flex flex-col">
        {loading ? (
          <div className="py-20 text-center text-sm font-bold text-muted">載入中...</div>
        ) : error ? (
          <div className="py-20 flex flex-col items-center justify-center gap-3 text-brand">
            <AlertCircle size={28} />
            <span className="text-sm font-bold">{error}</span>
            <button
              type="button"
              onClick={() => window.location.reload()}
              className="px-4 py-2 text-xs font-bold text-ink border border-edge rounded-xl bg-white hover:bg-mist transition-colors"
            >
              重新載入
            </button>
          </div>
        ) : filtered.length === 0 ? (
          <div className="py-16 text-center text-sm font-bold text-muted flex flex-col items-center gap-3">
            <History size={28} className="text-edge" />
            <span>{emptyText}</span>
          </div>
        ) : (
          <>
            {/* 手機版：卡片 */}
            <div className="md:hidden flex flex-col divide-y divide-edge">
              {pageLogs.map((log) => (
                <div key={log.logId} className="p-4 sm:p-5 space-y-3">
                  <div className="flex items-start justify-between gap-3">
                    <ActionBadge log={log} />
                    <span className="text-[11px] font-medium text-muted whitespace-nowrap">{log.createdAt}</span>
                  </div>
                  {isSuperAdmin && (
                    <div className="flex items-center gap-2">
                      <span className="text-xs font-bold text-ink">{log.adminName}</span>
                      <RoleBadge log={log} />
                    </div>
                  )}
                  <Targets targets={log.targets} />
                  {log.actionReason && (
                    <p className="text-xs text-muted leading-relaxed break-words whitespace-pre-wrap bg-mist rounded-xl px-3 py-2.5">
                      {log.actionReason}
                    </p>
                  )}
                </div>
              ))}
            </div>

            {/* 電腦版：表格 */}
            <div className="hidden md:block overflow-x-auto">
              <table className="w-full text-left border-collapse">
                <thead>
                  <tr className="bg-mist border-b border-edge">
                    <th className="px-5 py-3.5 text-xs font-bold text-muted whitespace-nowrap">時間</th>
                    {isSuperAdmin && <th className="px-5 py-3.5 text-xs font-bold text-muted whitespace-nowrap">操作人員</th>}
                    <th className="px-5 py-3.5 text-xs font-bold text-muted whitespace-nowrap">操作類型</th>
                    <th className="px-5 py-3.5 text-xs font-bold text-muted whitespace-nowrap">操作對象</th>
                    <th className="px-5 py-3.5 text-xs font-bold text-muted whitespace-nowrap">說明</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-edge">
                  {pageLogs.map((log) => {
                    const [datePart, timePart] = log.createdAt.split(' ');
                    return (
                      <tr key={log.logId} className="align-top hover:bg-cream/40 transition-colors">
                        <td className="px-5 py-4 whitespace-nowrap">
                          <div className="text-sm font-bold text-ink">{datePart}</div>
                          <div className="text-xs text-muted mt-0.5">{timePart}</div>
                        </td>
                        {isSuperAdmin && (
                          <td className="px-5 py-4 whitespace-nowrap">
                            <div className="text-sm font-bold text-ink">{log.adminName}</div>
                            <div className="mt-1"><RoleBadge log={log} /></div>
                          </td>
                        )}
                        <td className="px-5 py-4">
                          <ActionBadge log={log} />
                        </td>
                        <td className="px-5 py-4">
                          <Targets targets={log.targets} />
                        </td>
                        <td className="px-5 py-4 min-w-[240px] max-w-md">
                          <p className="text-xs text-muted leading-relaxed break-words whitespace-pre-wrap">
                            {log.actionReason || '—'}
                          </p>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>

            {/* 分頁 */}
            <div className="p-4 sm:p-5 border-t border-edge bg-mist flex flex-col sm:flex-row justify-between items-center gap-3 text-xs sm:text-sm font-medium text-muted">
              <span>共 {filtered.length} 筆紀錄・第 {currentPage} / {totalPages} 頁</span>
              <div className="flex gap-2">
                {[
                  { label: '上一頁', target: currentPage - 1, disabled: currentPage <= 1 },
                  { label: '下一頁', target: currentPage + 1, disabled: currentPage >= totalPages },
                ].map(({ label, target, disabled }) => (
                  <button
                    key={label}
                    type="button"
                    disabled={disabled}
                    onClick={() => setPage(target)}
                    className={`px-3 py-1.5 border border-edge rounded-lg bg-white transition-colors ${
                      disabled
                        ? 'text-edge cursor-not-allowed'
                        : 'text-ink hover:bg-brand-soft hover:text-brand'
                    }`}
                  >
                    {label}
                  </button>
                ))}
              </div>
            </div>
          </>
        )}
      </div>
    </div>
  );
}
