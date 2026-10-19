import React, { useState, useEffect } from 'react';
import { Search, ClipboardList, TrendingUp, Clock, Edit, ChevronRight, Users } from 'lucide-react';
import { getAllMissions, getEarningsTracking } from '../api/platform';
import MissionActionModal from './MissionActionModal';
import CommissionTracking from './CommissionTracking';
import { formatApiError } from '../errorMessage';

const STAGE_LABELS = { 0: '撰寫文案', 1: '文案審核中', 2: '待發佈', 3: '推廣中', 4: '已結案' };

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


export default function AdminMissions() {
  const [activeTab, setActiveTab] = useState('missions');
  const [selectedMission, setSelectedMission] = useState(null);

  const [missions, setMissions] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const [keyword, setKeyword] = useState('');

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
      </div>

      {/* 任務進度：依活動分組，點活動展開看接案的 KOC */}
      {activeTab === 'missions' && (
        <div className="bg-white rounded-[1.5rem] md:rounded-[2rem] shadow-sm border border-edge overflow-hidden animate-in fade-in slide-in-from-bottom-2">
          <div className="p-4 sm:p-5 border-b border-edge flex justify-end bg-mist">
            <div className="relative w-full sm:w-72">
              <Search size={16} className="absolute left-3.5 top-1/2 -translate-y-1/2 text-muted" />
              <input
                type="text"
                value={keyword}
                onChange={(e) => handleKeywordChange(e.target.value)}
                placeholder="搜尋活動、廠商或 KOC..."
                className="w-full pl-10 pr-4 py-2.5 bg-white border border-edge rounded-xl text-xs sm:text-sm outline-none focus:border-brand focus:ring-2 focus:ring-brand/10 transition-all shadow-sm"
              />
            </div>
          </div>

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
        />
      )}

    </div>
  );
}