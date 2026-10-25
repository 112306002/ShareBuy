import React, { useEffect, useState } from 'react';
import { ArrowLeft } from 'lucide-react';
import api from '../api/index';

function formatDateTime(value) {
  if (!value) return '-';
  return new Date(value).toLocaleString('zh-TW', {
    year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit',
  });
}

const STATUS_BADGE = {
  pending: { label: '撥款處理中', cls: 'bg-gold-soft text-gold-ink' },
  completed: { label: '已撥款', cls: 'bg-green-50 text-green-700' },
  failed: { label: '撥款失敗', cls: 'bg-red-50 text-red-600' },
};

function PayoutRow({ payout }) {
  const badge = STATUS_BADGE[payout.status] || { label: payout.status, cls: 'bg-cream text-muted' };

  return (
    <div className="grid grid-cols-3 gap-2 px-4 py-4 md:px-8 md:py-5 items-center text-xs md:text-sm border-b border-edge last:border-0 hover:bg-mist transition-colors">
      <div className="font-black text-brand">NT$ {(payout.amount || 0).toLocaleString()}</div>
      <div>
        <span className={`inline-block px-2.5 py-1 rounded-md text-xs font-bold ${badge.cls}`}>
          {badge.label}
        </span>
      </div>
      <div className="text-muted font-medium">{formatDateTime(payout.payout_date)}</div>
    </div>
  );
}

export default function PayoutRecordsPage({ onBack }) {
  const user_id = localStorage.getItem('userId');
  const [loading, setLoading] = useState(true);
  const [payouts, setPayouts] = useState([]);

  useEffect(() => {
    const fetchRecords = async () => {
      try {
        setLoading(true);
        const res = await api.get('/koc/revenue/getPayoutRecords', {
          params: { user_id },
        });
        if (res.data.success) {
          setPayouts(res.data.payouts || []);
        }
      } catch (err) {
        console.error('載入撥款紀錄失敗', err);
      } finally {
        setLoading(false);
      }
    };
    fetchRecords();
  }, [user_id]);

  return (
    <div className="max-w-5xl animate-in fade-in duration-500 p-4 md:p-0 mx-auto">
      <button
        onClick={onBack}
        className="mb-6 flex items-center gap-2 text-muted hover:text-brand transition-colors font-bold text-sm group w-fit"
      >
        <ArrowLeft size={16} className="transition-transform group-hover:-translate-x-1" />
        返回我的收益
      </button>

      <h2 className="text-2xl md:text-[28px] font-display font-bold mb-6 md:mb-10 text-ink">撥款紀錄</h2>

      {loading ? (
        <div className="py-16 text-center text-muted font-bold">載入中...</div>
      ) : (
        <div className="w-full bg-white rounded-2xl md:rounded-3xl border border-edge shadow-sm overflow-hidden">
          <div className="grid grid-cols-3 gap-2 px-4 py-3 md:px-8 md:py-4 bg-mist border-b border-edge text-muted text-xs md:text-sm font-bold">
            <span>實付金額</span>
            <span>狀態</span>
            <span>申請日期</span>
          </div>
          {payouts.length === 0 ? (
            <div className="py-16 text-center text-muted font-bold">目前沒有撥款紀錄</div>
          ) : (
            payouts.map((payout) => <PayoutRow key={payout.payout_id} payout={payout} />)
          )}
        </div>
      )}
    </div>
  );
}
