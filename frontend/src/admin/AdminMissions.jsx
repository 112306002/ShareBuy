import React, { useState, useEffect, useCallback } from 'react';
import { useSearchParams } from 'react-router-dom';
import { Search, ClipboardList, TrendingUp, Clock, Edit, ChevronRight, Users, Ban, CheckCircle2, Loader2, RefreshCw, XCircle } from 'lucide-react';
import { getAllMissions, getEarningsTracking, getCouponDisableRequests, reviewCouponDisableRequest } from '../api/platform';
import MissionActionModal from './MissionActionModal';
import CommissionTracking from './CommissionTracking';
import { formatApiError, getErrorMessage } from '../errorMessage';

const STAGE_LABELS = { 0: '撰寫文案', 1: '文案確認中', 2: '待發佈', 3: '推廣中', 4: '已結案' };

function groupByCampaign(missions) {
  const map = new Map();
  for (const mission of missions) {
    const id = mission.campaign_id || 'unknown';
    if (!map.has(id)) {
      map.set(id, {
        id,
        name: mission.campaign_name || '未命名活動',
        vendorName: mission.vendor_name || '',
        statusLabel: mission.campaign_status_label,
        start: mission.campaign_start,
        end: mission.deadline,
        missions: [],
      });
    }
    map.get(id).missions.push(mission);
  }
  return [...map.values()].sort((a, b) => (b.start || '').localeCompare(a.start || ''));
}

// 各階段人數，依階段順序
function countStages(missions) {
  const counts = {};
  for (const m of missions) counts[m.stage] = (counts[m.stage] || 0) + 1;
  return Object.entries(counts).sort(([a], [b]) => Number(a) - Number(b));
}


// ======================================================
// 廠商停用優惠碼申請（任務與活動追蹤頁的分頁）
// 廠商不能直接停用 KOC 優惠碼，要填理由送審；審核員核准才會停用，退回要寫理由通知廠商。
// 後端：GET platform/coupon/disableRequests、POST platform/coupon/disableRequests/review
// ======================================================

const STATUS_TABS = [
  { key: 'pending', label: '待確認' },
  { key: 'approved', label: '已核准' },
  { key: 'rejected', label: '已退回' },
  { key: 'all', label: '全部' },
];

const STATUS_STYLE = {
  pending: 'bg-[#FFF8E7] text-[#9A6700]',
  approved: 'bg-red-50 text-red-600',
  rejected: 'bg-mist text-muted',
};

const COUPON_STATUS_LABELS = {
  active: '啟用中',
  inactive: '未啟用',
  expired: '已過期',
  disabled: '已停用',
};

const DISABLE_STAGE_LABELS = {
  writing: '撰寫文案',
  reviewing: '文案確認中',
  publishing: '待發佈',
  promoting: '推廣中',
  completed: '已結案',
};

const dateTimeText = (value) => {
  if (!value) return '—';
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? '—' : date.toLocaleString('zh-TW');
};

function ReviewPanel({ request, onDone }) {
  const [note, setNote] = useState('');
  const [submitting, setSubmitting] = useState('');
  const [error, setError] = useState('');

  const submit = async (action) => {
    if (action === 'reject' && !note.trim()) {
      setError('退回時請填寫退回理由，會通知廠商');
      return;
    }
    try {
      setSubmitting(action);
      setError('');
      const res = await reviewCouponDisableRequest({
        request_id: request.request_id,
        action,
        review_note: note.trim(),
      });
      if (res.data?.success === false) {
        throw new Error(res.data.err || '確認失敗');
      }
      onDone();
    } catch (err) {
      setError(getErrorMessage(err, '確認失敗'));
    } finally {
      setSubmitting('');
    }
  };

  return (
    <div className="mt-3 space-y-2">
      <textarea
        value={note}
        onChange={(e) => setNote(e.target.value.slice(0, 500))}
        rows={2}
        placeholder="備註（退回時必填，會通知廠商）"
        className="w-full bg-white border border-edge rounded-xl px-3 py-2 text-xs sm:text-sm outline-none focus:border-brand resize-y"
      />
      {error && <p className="text-[11px] font-bold text-red-600">{error}</p>}
      <div className="flex flex-wrap justify-end gap-2">
        <button
          type="button"
          disabled={Boolean(submitting)}
          onClick={() => submit('reject')}
          className="inline-flex items-center gap-1.5 px-4 py-2 rounded-full border border-edge bg-white text-xs font-bold text-ink hover:bg-cream disabled:opacity-50"
        >
          {submitting === 'reject' ? <Loader2 size={13} className="animate-spin" /> : <XCircle size={13} />}
          退回（維持啟用）
        </button>
        <button
          type="button"
          disabled={Boolean(submitting)}
          onClick={() => submit('approve')}
          className="inline-flex items-center gap-1.5 px-4 py-2 rounded-full bg-red-600 text-white text-xs font-bold hover:bg-red-700 disabled:opacity-50"
        >
          {submitting === 'approve' ? <Loader2 size={13} className="animate-spin" /> : <CheckCircle2 size={13} />}
          核准停用
        </button>
      </div>
    </div>
  );
}

// 關鍵字比對優惠碼、廠商、活動、KOC、停用理由（搜尋框在頁面標題列，跟任務進度共用位置）
const matchesDisableRequest = (req, keyword) =>
  [req.promotion_code, req.vendor_name, req.vendor_id, req.campaign_name, req.koc_name, req.koc_id, req.reason]
    .some((text) => String(text || '').toLowerCase().includes(keyword));

function CouponDisableRequests({ onPendingCountChange, keyword = '' }) {
  const [statusTab, setStatusTab] = useState('pending');
  const [requests, setRequests] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');

  const load = useCallback(async () => {
    try {
      setLoading(true);
      setError('');
      const res = await getCouponDisableRequests(statusTab);
      if (res.data?.success === false) {
        throw new Error(res.data.err || '載入失敗');
      }
      setRequests(res.data?.requests || []);
      onPendingCountChange?.(res.data?.pending_count || 0);
    } catch (err) {
      setError(getErrorMessage(err, '停用申請載入失敗'));
    } finally {
      setLoading(false);
    }
  }, [statusTab, onPendingCountChange]);

  useEffect(() => {
    load();
  }, [load]);

  const normalizedKeyword = keyword.trim().toLowerCase();
  const shownRequests = normalizedKeyword
    ? requests.filter((req) => matchesDisableRequest(req, normalizedKeyword))
    : requests;

  return (
    <div className="bg-white rounded-[1.5rem] md:rounded-[2rem] shadow-sm border border-edge overflow-hidden animate-in fade-in slide-in-from-bottom-2">
      <div className="p-4 sm:p-5 border-b border-edge bg-mist flex flex-col sm:flex-row sm:items-center justify-between gap-3">
        <div>
          <p className="text-sm font-black text-ink">廠商停用優惠碼申請</p>
          <p className="text-[11px] text-muted mt-1">
            廠商不能直接停用 KOC 的優惠碼。核准後優惠碼立即停用並通知 KOC 與廠商；退回則優惠碼維持啟用。
          </p>
        </div>
        <div className="flex items-center gap-2">
          <div className="flex gap-1 p-1 bg-edge/30 rounded-full overflow-x-auto">
            {STATUS_TABS.map((tab) => (
              <button
                key={tab.key}
                type="button"
                onClick={() => setStatusTab(tab.key)}
                className={`px-3 py-1.5 rounded-full text-xs font-bold whitespace-nowrap transition-all ${
                  statusTab === tab.key ? 'bg-brand text-white shadow-sm' : 'text-muted hover:text-ink'
                }`}
              >
                {tab.label}
              </button>
            ))}
          </div>
          <button
            type="button"
            onClick={load}
            disabled={loading}
            className="p-2 rounded-xl border border-edge bg-white text-muted hover:text-ink disabled:opacity-50"
            title="重新整理"
          >
            {loading ? <Loader2 size={14} className="animate-spin" /> : <RefreshCw size={14} />}
          </button>
        </div>
      </div>

      {loading && requests.length === 0 ? (
        <div className="p-10 text-center text-sm font-bold text-muted">載入中...</div>
      ) : error ? (
        <div className="p-10 text-center text-sm font-bold text-red-500">{error}</div>
      ) : shownRequests.length === 0 ? (
        <div className="p-10 text-center text-sm font-bold text-muted">
          {normalizedKeyword
            ? `找不到符合「${keyword.trim()}」的停用申請`
            : statusTab === 'pending' ? '目前沒有待確認的停用申請' : '沒有資料'}
        </div>
      ) : (
        <ul className="divide-y divide-edge">
          {shownRequests.map((req) => (
            <li key={req.request_id} className="p-4 sm:px-6 sm:py-5">
              <div className="flex flex-col sm:flex-row sm:items-start justify-between gap-2">
                <div className="min-w-0">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="font-mono text-sm font-black text-ink">{req.promotion_code}</span>
                    <span className={`px-2 py-0.5 rounded-full text-[10px] font-bold ${STATUS_STYLE[req.status] || 'bg-mist text-muted'}`}>
                      {req.status_label}
                    </span>
                    <span className="px-2 py-0.5 rounded-full text-[10px] font-bold bg-mist text-muted">
                      優惠碼目前：{COUPON_STATUS_LABELS[req.coupon_status] || req.coupon_status}
                    </span>
                  </div>
                  <p className="mt-1.5 text-xs text-ink font-bold truncate">
                    {req.vendor_name || req.vendor_id}・{req.campaign_name || '—'}
                  </p>
                  <p className="mt-0.5 text-[11px] text-muted">
                    KOC：{req.koc_name || req.koc_id || '—'}
                    {req.mission_stage ? `（${DISABLE_STAGE_LABELS[req.mission_stage] || req.mission_stage}）` : ''}
                    ・已使用 {req.usage_count ?? 0} 次
                    {req.kocmission_id ? `・任務 #${req.kocmission_id}` : ''}
                  </p>
                </div>
                <span className="text-[10px] font-bold text-muted shrink-0">申請時間 {dateTimeText(req.created_at)}</span>
              </div>

              <div className="mt-3 rounded-xl bg-mist border border-edge px-3 py-2.5">
                <p className="text-[10px] font-bold text-muted">廠商停用理由</p>
                <p className="mt-1 text-xs sm:text-sm text-ink whitespace-pre-wrap break-words">{req.reason}</p>
              </div>

              {req.status !== 'pending' && (
                <p className="mt-2 text-[11px] text-muted">
                  {req.reviewed_by || '—'} 於 {dateTimeText(req.reviewed_at)} 處理
                  {req.review_note ? `：${req.review_note}` : ''}
                </p>
              )}

              {req.status === 'pending' && req.coupon_status !== 'active' && (
                <p className="mt-2 text-[11px] font-bold text-[#9A6700]">
                  這張優惠碼已經不是啟用中（可能活動已結束），核准只會結案這筆申請，不會再改優惠碼狀態。
                </p>
              )}

              {req.status === 'pending' && <ReviewPanel request={req} onDone={load} />}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}


export default function AdminMissions() {
  // ?tab=coupon_disable 可以直接開「停用優惠碼申請」分頁（審核工作台的卡片會帶）
  const [searchParams] = useSearchParams();
  const [activeTab, setActiveTab] = useState(() =>
    ['missions', 'performance', 'coupon_disable'].includes(searchParams.get('tab'))
      ? searchParams.get('tab')
      : 'missions'
  );
  const [pendingDisableCount, setPendingDisableCount] = useState(0);
  const [selectedMission, setSelectedMission] = useState(null);

  const [missions, setMissions] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const [keyword, setKeyword] = useState('');
  const [disableKeyword, setDisableKeyword] = useState('');
  const [trackingKeyword, setTrackingKeyword] = useState('');

  const fetchMissions = async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await getAllMissions();
      if (res.data.success) {
        setMissions(res.data.missions || []);
      } else {
        setError(formatApiError(res.data.err) || '載入失敗');
      }
    } catch (err) {
      console.error('載入任務列表失敗', err);
      setError('載入失敗，請稍後再試');
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    fetchMissions();
  }, []);

  const [expandedIds, setExpandedIds] = useState(() => new Set());
  // 搜尋時活動預設展開，這裡記使用者在搜尋中手動收起的活動；換關鍵字就重來
  const [searchCollapsedIds, setSearchCollapsedIds] = useState(() => new Set());
  const toggleIn = (setter, id) => {
    setter((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  };
  const handleKeywordChange = (value) => {
    setKeyword(value);
    setSearchCollapsedIds(new Set());
  };

  // 依活動分組；活動依開始日期新到舊
  const campaigns = groupByCampaign(missions);
  const kw = keyword.trim().toLowerCase();
  const searching = Boolean(kw);
  const toggleExpanded = (id) => toggleIn(searching ? setSearchCollapsedIds : setExpandedIds, id);
  const isExpanded = (id) => (searching ? !searchCollapsedIds.has(id) : expandedIds.has(id));
  // 搜尋活動或廠商名稱時顯示整個活動；搜尋 KOC 時只留符合的 KOC
  const filteredCampaigns = !searching ? campaigns : campaigns
    .map((campaign) => {
      const campaignHit = campaign.name.toLowerCase().includes(kw) || campaign.vendorName.toLowerCase().includes(kw);
      if (campaignHit) return campaign;
      const hits = campaign.missions.filter((m) =>
        m.koc_name?.toLowerCase().includes(kw) || m.kocmission_id?.toLowerCase().includes(kw)
      );
      return hits.length ? { ...campaign, missions: hits } : null;
    })
    .filter(Boolean);

  const [tracking, setTracking] = useState([]);
  const [trackingLoading, setTrackingLoading] = useState(true);
  const [trackingError, setTrackingError] = useState(null);

  useEffect(() => {
    const fetchTracking = async () => {
      setTrackingLoading(true);
      setTrackingError(null);
      try {
        const res = await getEarningsTracking();
        if (res.data.success) {
          setTracking(res.data.tracking || []);
        } else {
          setTrackingError(formatApiError(res.data.err) || '載入失敗');
        }
      } catch (err) {
        console.error('載入分潤追蹤資料失敗', err);
        setTrackingError('載入失敗，請稍後再試');
      } finally {
        setTrackingLoading(false);
      }
    };
    fetchTracking();
  }, []);

  const handleUpdateClick = (mission) => {
    setSelectedMission(mission);
  };

  return (
    <div className="max-w-7xl mx-auto space-y-4 md:space-y-6 animate-in fade-in duration-500 relative pb-10">

      {/* 任務例外處理（強制結案 / 退回上一階段） */}
      {selectedMission && (
        <MissionActionModal
          mission={{
            id: selectedMission.kocmission_id,
            stage: Number(selectedMission.stage),
            title: selectedMission.koc_name,
          }}
          onClose={() => setSelectedMission(null)}
          onDone={() => {
            setSelectedMission(null);
            fetchMissions();
          }}
        />
      )}

      <div className="flex flex-col md:flex-row justify-between items-start md:items-end mb-4 gap-4">
        <div>
          <p className="font-mono text-brand font-medium text-[10px] md:text-xs tracking-[0.25em] mb-2 md:mb-2.5 uppercase">MISSIONS</p>
          <h1 className="text-2xl md:text-[28px] font-display font-bold text-ink">任務與活動追蹤</h1>
          <p className="text-muted mt-1.5 md:mt-2 text-xs md:text-sm font-medium">管理 KOC 的接案進度與推薦碼轉換成效。</p>
        </div>

        {/* 搜尋框：位置同其他管理頁（標題列右側），三個分頁共用位置、各自記住關鍵字 */}
        <div className="relative w-full md:w-64">
          <Search size={16} className="absolute left-3.5 top-1/2 -translate-y-1/2 text-muted" />
          <input
            type="text"
            value={{ missions: keyword, performance: trackingKeyword, coupon_disable: disableKeyword }[activeTab]}
            onChange={(e) => {
              if (activeTab === 'missions') handleKeywordChange(e.target.value);
              else if (activeTab === 'performance') setTrackingKeyword(e.target.value);
              else setDisableKeyword(e.target.value);
            }}
            placeholder={{
              missions: '搜尋活動、廠商或 KOC...',
              performance: '搜尋 KOC、推薦碼、活動或廠商...',
              coupon_disable: '搜尋優惠碼、廠商、活動或 KOC...',
            }[activeTab]}
            className="w-full pl-10 pr-4 py-2.5 bg-white border border-edge rounded-xl text-xs md:text-sm outline-none focus:border-brand focus:ring-2 focus:ring-brand/10 transition-all shadow-sm"
          />
        </div>
      </div>

      <div className="flex gap-1 sm:gap-4 border-b border-edge pb-px overflow-x-auto custom-scrollbar whitespace-nowrap">
        <button
          onClick={() => setActiveTab('missions')}
          className={`flex items-center gap-1.5 sm:gap-2 px-4 sm:px-6 py-2.5 sm:py-3 font-bold text-xs sm:text-sm border-b-2 transition-all ${
            activeTab === 'missions' ? 'border-brand text-brand' : 'border-transparent text-muted hover:text-ink'
          }`}
        >
          <ClipboardList size={16} className="sm:w-[18px] sm:h-[18px]" /> KOC 任務進度
        </button>
        <button
          onClick={() => setActiveTab('performance')}
          className={`flex items-center gap-1.5 sm:gap-2 px-4 sm:px-6 py-2.5 sm:py-3 font-bold text-xs sm:text-sm border-b-2 transition-all ${
            activeTab === 'performance' ? 'border-brand text-brand' : 'border-transparent text-muted hover:text-ink'
          }`}
        >
          <TrendingUp size={16} className="sm:w-[18px] sm:h-[18px]" /> 成效與分潤追蹤
        </button>
        <button
          onClick={() => setActiveTab('coupon_disable')}
          className={`flex items-center gap-1.5 sm:gap-2 px-4 sm:px-6 py-2.5 sm:py-3 font-bold text-xs sm:text-sm border-b-2 transition-all ${
            activeTab === 'coupon_disable' ? 'border-brand text-brand' : 'border-transparent text-muted hover:text-ink'
          }`}
        >
          <Ban size={16} className="sm:w-[18px] sm:h-[18px]" /> 停用優惠碼申請
          {pendingDisableCount > 0 && (
            <span className="ml-1 min-w-[18px] h-[18px] px-1 rounded-full bg-brand text-white text-[10px] font-black inline-flex items-center justify-center">
              {pendingDisableCount}
            </span>
          )}
        </button>
      </div>

      {/* 廠商停用優惠碼申請：廠商不能直接停用，送平台審核 */}
      {activeTab === 'coupon_disable' && (
        <CouponDisableRequests onPendingCountChange={setPendingDisableCount} keyword={disableKeyword} />
      )}

      {/* 任務進度：依活動分組，點活動展開看接案的 KOC */}
      {activeTab === 'missions' && (
        <div className="bg-white rounded-[1.5rem] md:rounded-[2rem] shadow-sm border border-edge overflow-hidden animate-in fade-in slide-in-from-bottom-2">
          <div className="flex flex-col divide-y divide-edge">
            {loading && <div className="p-10 text-center text-sm font-bold text-muted">載入中...</div>}
            {!loading && error && <div className="p-10 text-center text-sm font-bold text-red-500">{error}</div>}
            {!loading && !error && filteredCampaigns.length === 0 && (
              <div className="p-10 text-center text-sm font-bold text-muted">目前沒有任務資料</div>
            )}
            {!loading && !error && filteredCampaigns.map((campaign) => {
              const isOpen = isExpanded(campaign.id);
              const stageCounts = countStages(campaign.missions);
              return (
                <div key={campaign.id}>
                  <button
                    type="button"
                    onClick={() => toggleExpanded(campaign.id)}
                    className="w-full text-left p-4 sm:px-6 sm:py-5 hover:bg-mist transition-colors flex items-start gap-3"
                  >
                    <ChevronRight size={18} className={`mt-0.5 shrink-0 text-muted transition-transform ${isOpen ? 'rotate-90' : ''}`} />
                    <div className="flex-1 min-w-0">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="font-black text-ink text-sm sm:text-base truncate">{campaign.name}</span>
                        {campaign.statusLabel && (
                          <span className="bg-brand-soft text-brand px-2 py-0.5 rounded-md text-[10px] sm:text-xs font-bold">{campaign.statusLabel}</span>
                        )}
                      </div>
                      <div className="mt-1 text-xs font-bold text-muted flex flex-wrap items-center gap-x-3 gap-y-1">
                        <span>{campaign.vendorName}</span>
                        <span className="flex items-center gap-1">
                          <Clock size={12} /> {campaign.start || '未設定'} ～ {campaign.end || '未設定'}
                        </span>
                      </div>
                      <div className="mt-2 flex flex-wrap gap-1.5">
                        {stageCounts.map(([stage, n]) => (
                          <span key={stage} className="bg-white border border-edge px-2 py-0.5 rounded-md text-[10px] sm:text-xs font-bold text-ink">
                            {STAGE_LABELS[stage] ?? '未知'} {n}
                          </span>
                        ))}
                      </div>
                    </div>
                    <div className="shrink-0 flex items-center gap-1 text-xs sm:text-sm font-bold text-ink">
                      <Users size={14} className="text-muted" /> {campaign.missions.length} 位 KOC
                    </div>
                  </button>

                  {isOpen && (
                    <div className="bg-cream/40 border-t border-edge px-4 sm:px-6 py-3 space-y-2">
                      {campaign.missions.map((mission) => (
                        <div key={mission.kocmission_id} className="bg-white border border-edge rounded-xl px-4 py-3 flex flex-col sm:flex-row sm:items-center gap-3">
                          <div className="flex-1 min-w-0">
                            <div className="text-sm font-bold text-brand truncate">{mission.koc_name || '未指派'}</div>
                            <div className="text-[10px] sm:text-xs font-bold text-muted mt-0.5">任務編號 {mission.kocmission_id}</div>
                          </div>
                          <span className="self-start sm:self-auto bg-white border border-edge px-3 py-1 rounded-md text-xs font-bold text-ink shadow-sm whitespace-nowrap">
                            {STAGE_LABELS[mission.stage] ?? '未知'}
                          </span>
                          <button
                            onClick={() => handleUpdateClick(mission)}
                            className="inline-flex items-center justify-center gap-1.5 bg-brand text-white px-4 py-2 rounded-lg text-xs font-bold hover:bg-brand-dark transition-all shadow-sm whitespace-nowrap"
                          >
                            <Edit size={12} /> 例外處理
                          </button>
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        </div>
      )}

      {/* 成效追蹤表格 (Performance) */}
      {activeTab === 'performance' && (
        <CommissionTracking
          tracking={tracking}
          loading={trackingLoading}
          error={trackingError}
          search={trackingKeyword}
        />
      )}

    </div>
  );
}