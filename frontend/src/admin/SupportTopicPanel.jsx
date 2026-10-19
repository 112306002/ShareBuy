import React, { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { ExternalLink, Loader2, X } from 'lucide-react';

import { getAdminSupportTopicContext } from '../api/platform';
import { getErrorMessage } from '../errorMessage';

// 客服聊天室右側的「問題主題資料」：客服點對話裡的主題分隔線時才讀取，
// 顯示那個任務／活動／訂單的重點資料，不用離開聊天室（後端見 backend/api/support_topics.py）。

const dateText = value => (value ? new Date(value).toLocaleString('zh-TW', {
  year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit',
}) : '—');
const money = value => `NT$ ${Number(value || 0).toLocaleString('zh-TW')}`;

function Field({ label, children }) {
  return (
    <div className="py-2 border-b border-cream last:border-0">
      <div className="text-[10px] font-bold text-muted">{label}</div>
      <div className="mt-0.5 text-xs font-bold text-ink break-all">{children ?? '—'}</div>
    </div>
  );
}

const SENDER_LABELS = { vendor: '廠商', koc: 'KOC' };

function MissionDetail({ mission }) {
  return (
    <>
      <Field label="活動">{mission.campaign_name}</Field>
      <Field label="廠商">{mission.vendor_name}</Field>
      <Field label="KOC">{mission.koc_name}</Field>
      <Field label="目前階段">
        {mission.stage_label}{mission.end_reason_label ? `（${mission.end_reason_label}）` : ''}
      </Field>
      <Field label="活動期間">{`${dateText(mission.campaign_start)} ～ ${dateText(mission.campaign_end)}`}</Field>
      <Field label="交件期限">
        {dateText(mission.submission_deadline_at)}
        {mission.missed_publishing_deadline && <span className="ml-1.5 text-red-600">曾逾期</span>}
      </Field>
      <Field label="作品連結">
        {mission.latest_submission?.content_url ? (
          <a href={mission.latest_submission.content_url} target="_blank" rel="noreferrer" className="text-brand hover:underline">
            {mission.latest_submission.content_url}
          </a>
        ) : '尚未交件'}
      </Field>
      <Field label="優惠碼">
        {mission.coupon
          ? `${mission.coupon.promotion_code}・使用 ${mission.coupon.usage_count} 次・點擊 ${mission.coupon.click_count} 次`
          : '—'}
      </Field>
      <Field label="目前累積分潤">{money(mission.earnings_total)}</Field>
      <Field label="KOC 違規次數">
        {mission.koc_violation_count ?? '—'}
        {mission.koc_is_suspended && <span className="ml-1.5 text-red-600">停權中</span>}
      </Field>

      <div className="mt-4">
        <div className="text-[10px] font-bold text-muted mb-1.5">
          舊的廠商-KOC 任務聊天紀錄（雙方已看不到，只有客服可以查）
        </div>
        {mission.legacy_chat?.length ? (
          <div className="space-y-1.5 max-h-60 overflow-y-auto custom-scrollbar">
            {mission.legacy_chat.map((m, index) => (
              <div key={index} className="rounded-lg bg-mist px-2.5 py-1.5 text-[11px] text-ink">
                <span className="font-bold">{SENDER_LABELS[m.sender_role] || m.sender_role}</span>
                <span className="ml-1 text-muted">{dateText(m.created_at)}</span>
                <div className="mt-0.5 whitespace-pre-wrap break-words">{m.content}</div>
              </div>
            ))}
          </div>
        ) : <div className="text-[11px] text-muted">沒有聊天紀錄</div>}
      </div>

    </>
  );
}

const STAGE_LABELS = { writing: '撰寫文案', reviewing: '文案審核中', publishing: '待發佈', promoting: '推廣中', completed: '已結案' };

function CampaignDetail({ campaign }) {
  const counts = Object.entries(campaign.mission_stage_counts || {});
  return (
    <>
      <Field label="活動名稱">{campaign.name}</Field>
      <Field label="狀態">{campaign.status_label}</Field>
      <Field label="活動期間">{`${dateText(campaign.start_date)} ～ ${dateText(campaign.end_date)}`}</Field>
      <Field label="優惠碼效期">{campaign.promo_days != null ? `活動結束後 ${campaign.promo_days} 天` : '—'}</Field>
      <Field label="招募上限">{campaign.recruit_limit ?? '不限'}</Field>
      <Field label="活動商品">{campaign.products?.length ? campaign.products.join('、') : '—'}</Field>
      <Field label="任務數">
        {counts.length ? counts.map(([stage, n]) => `${STAGE_LABELS[stage] || stage} ${n}`).join('・') : '還沒有 KOC 接案'}
      </Field>
      <Field label="待審核的接案申請">{campaign.pending_applications}</Field>
    </>
  );
}

function OrderDetail({ order }) {
  return (
    <>
      <Field label="訂單編號">{order.order_id}</Field>
      <Field label="下單時間">{dateText(order.created_at)}</Field>
      <Field label="買家">{order.buyer_name}</Field>
      <Field label="狀態">{`${order.order_status}・${order.payment_status}・${order.shipping_status}`}</Field>
      <Field label="物流單號">{order.tracking_number}</Field>
      <Field label="金額">{`${money(order.total_amount)}（含運費 ${money(order.shipping_fee)}）`}</Field>
      <Field label="商品">
        {order.items.map((item, index) => (
          <div key={index}>
            {item.product_name}{item.option_name ? `（${item.option_name}）` : ''} × {item.quantity}・{money(item.subtotal)}
          </div>
        ))}
      </Field>
      <Field label="退貨">
        {order.returns.length
          ? order.returns.map((r, index) => <div key={index}>{`${r.status}・${money(r.requested_amount)}・${dateText(r.requested_at)}`}</div>)
          : '沒有退貨'}
      </Field>
      <Link to="/admin/orders" className="mt-4 inline-flex items-center gap-1 text-xs font-bold text-brand hover:underline">
        到訂單管理查看 <ExternalLink size={12} />
      </Link>
    </>
  );
}

export default function SupportTopicPanel({ roomId, topic, onClose }) {
  const [data, setData] = useState(null);
  const [error, setError] = useState('');

  useEffect(() => {
    let cancelled = false;
    setData(null);
    setError('');
    getAdminSupportTopicContext(roomId, topic)
      .then(response => { if (!cancelled) setData(response.data); })
      .catch(err => { if (!cancelled) setError(getErrorMessage(err, '主題資料載入失敗')); });
    return () => { cancelled = true; };
  }, [roomId, topic.type, topic.id]);

  return (
    <div className="flex h-full flex-col">
      <div className="flex items-start justify-between gap-2 border-b border-edge bg-mist px-4 py-3 shrink-0">
        <div className="min-w-0">
          <div className="text-[10px] font-bold text-muted">問題主題</div>
          <div className="text-sm font-bold text-ink truncate">{topic.label}</div>
        </div>
        <button type="button" onClick={onClose} className="shrink-0 p-1.5 rounded-lg text-muted hover:bg-edge hover:text-ink" aria-label="關閉">
          <X size={16} />
        </button>
      </div>
      <div className="flex-1 overflow-y-auto custom-scrollbar px-4 py-3">
        {error ? (
          <div className="rounded-xl bg-red-50 px-3 py-2 text-xs font-bold text-red-600">{error}</div>
        ) : !data ? (
          <div className="flex justify-center py-10"><Loader2 size={20} className="animate-spin text-brand" /></div>
        ) : data.type === 'mission' ? (
          <MissionDetail mission={data.mission} />
        ) : data.type === 'campaign' ? (
          <CampaignDetail campaign={data.campaign} />
        ) : (
          <OrderDetail order={data.order} />
        )}
      </div>
    </div>
  );
}
