import React, { useState, useEffect } from 'react';
import { ArrowLeft } from 'lucide-react';
import api from '../api/index';

// Earnings.status 對外的 integer code：0=待轉帳(withdrawable), 1=已轉帳(transferred)
const STATUS_LABEL = { 0: '待轉帳', 1: '已轉帳' };

// 分潤比例：顯示這筆實際套用的級距（累進制跨層時拆開，例如「3% × 2 件、5% × 2 件」）；
// 後端拿不到級距（舊資料）時才用金額換算的比例
function rateText(item) {
  const segments = item.breakdown?.segments || [];
  if (segments.length === 1) return `${segments[0].rate}%`;
  if (segments.length > 1) return segments.map(s => `${s.rate}% × ${s.quantity} 件`).join('、');
  return item.commissionRate ? `${item.commissionRate}%` : '—';
}

function unitRangeText(item) {
  const { first_unit: first, last_unit: last } = item.breakdown || {};
  if (!first) return '';
  return first === last ? `本月第 ${first} 件` : `本月第 ${first}–${last} 件`;
}

export default function EarningsDetailPage({ onBack }) {
  const user_id = localStorage.getItem('userId'); // 每次渲染重新讀取，避免登入前就被凍結
  const [loading, setLoading] = useState(true);
  const [details, setDetails] = useState([]);

  useEffect(() => {
    const fetchHistory = async () => {
      try {
        const res = await api.get('/koc/revenue/getHistory', {
          params: { user_id }
        });
        if (res.data.success) {
          setDetails(res.data.history.map(item => ({
            amount: `$${item.amount}`,
            task: item.campaign_name || '-',
            status: STATUS_LABEL[item.status],
            commissionRate: item.commission_rate,
            breakdown: item.commission_breakdown,
          })));
        }
      } catch (err) {
        console.error('載入分潤詳情失敗', err);
      } finally {
        setLoading(false);
      }
    };
    fetchHistory();
  }, []);

  return (
    <div className="max-w-5xl animate-in fade-in duration-500 p-4 md:p-0 mx-auto">
      
      <button 
        onClick={onBack} 
        className="mb-4 md:mb-6 flex items-center gap-1.5 md:gap-2 text-muted hover:text-brand transition-colors font-bold text-xs md:text-sm group w-fit bg-white md:bg-transparent px-3 md:px-0 py-1.5 md:py-0 rounded-full border border-edge md:border-transparent shadow-sm md:shadow-none"
      >
        <ArrowLeft size={16} className="md:w-4 md:h-4 transition-transform group-hover:-translate-x-1" />
        返回我的收益
      </button>

      <h2 className="text-2xl md:text-[28px] font-display font-bold mb-6 md:mb-10 text-ink">分潤詳情</h2>

      <div className="w-full bg-white rounded-2xl md:rounded-3xl border border-edge shadow-sm overflow-hidden">

        <div className="hidden md:grid grid-cols-4 px-10 py-5 bg-mist border-b border-edge text-muted text-sm font-bold">
          <span>收款金額</span>
          <span>接案名稱</span>
          <span>分潤比例</span>
          <span>狀態</span>
        </div>

        {/* 列表內容 */}
        <div className="flex flex-col">
          {loading ? (
            <div className="py-16 text-center text-muted font-bold text-sm md:text-base">載入中...</div>
          ) : details.length === 0 ? (
            <div className="py-16 text-center text-muted font-bold text-sm md:text-base">目前沒有分潤詳情</div>
          ) : (
            details.map((item, index) => (
              <div
                key={index}
                className={`px-5 py-4 md:px-10 md:py-6 transition-colors hover:bg-mist ${
                  index !== details.length - 1 ? 'border-b border-edge' : ''
                }`}
              >
                {/* ======== 手機版排版 (卡片式直排) ======== */}
                <div className="md:hidden flex flex-col gap-2.5">
                  <div className="flex justify-between items-start gap-4">
                    <div className="font-bold text-ink text-sm leading-snug line-clamp-2">{item.task}</div>
                    <div className="font-bold text-brand whitespace-nowrap text-base">{item.amount}</div>
                  </div>
                  <div className="flex justify-between items-end mt-1">
                    <div className="flex flex-col gap-1">
                      <span className="text-[10px] text-muted font-medium">
                        分潤比例 {rateText(item)}
                      </span>
                      {unitRangeText(item) && (
                        <span className="text-[10px] text-muted/70">{unitRangeText(item)}</span>
                      )}
                    </div>
                    <div className={`text-[10px] font-bold px-2 py-1 rounded-md ${
                      item.status === '待轉帳' ? 'text-brand bg-brand-soft' : 'text-muted bg-cream'
                    }`}>
                      {item.status}
                    </div>
                  </div>
                </div>

                {/* ======== 電腦版排版 (傳統表格橫排) ======== */}
                <div className="hidden md:grid grid-cols-4 items-center text-sm gap-4">
                  {/* 金額使用焦糖橘色強調 */}
                  <div className="font-bold text-brand text-base">{item.amount}</div>
                  <div className="font-bold text-ink truncate pr-4">{item.task}</div>
                  <div className="text-muted font-medium">
                    <div>{rateText(item)}</div>
                    {unitRangeText(item) && (
                      <div className="text-[11px] text-muted/70 mt-0.5">{unitRangeText(item)}</div>
                    )}
                  </div>
                  {/* 根據狀態變色 */}
                  <div className={`font-bold ${item.status === '待轉帳' ? 'text-brand' : 'text-ink'}`}>
                    {item.status}
                  </div>
                </div>

              </div>
            ))
          )}
        </div>
      </div>
    </div>
  );
}