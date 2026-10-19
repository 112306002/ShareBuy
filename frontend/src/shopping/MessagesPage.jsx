import React from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { ChevronRight, Headset, MessageCircle } from 'lucide-react';
import { API_BASE_URL } from '../config';
import ConversationPanel from '../vendor/ConversationPanel';

const TABS = [
  { key: 'inquiry', label: '廠商訊息' },
];

async function getJson(url, options) {
  const res = await fetch(url, options);
  const data = await res.json().catch(() => null);
  if (!res.ok || data?.success === false) {
    throw new Error(data?.err || '讀取失敗');
  }
  return data;
}

// 前台「我的訊息」：跟廠商的所有對話集中在這裡
// - 廠商訊息：每家廠商一個對話，對話裡依訂單分頁：「一般問題」（從廠商頁、商品頁發起的商品詢問）一個分頁，
//   每張訂單（從訂單頁發起）一個分頁；訂單結束後那個分頁就不見了
// 以前 KOC 還有「接案聊天」（跟廠商的任務對話），已經拿掉：任務有疑問改找客服（客服聊天可以選是哪個任務）
// 網址參數 ?vendor= 直接打開某個對話
export default function MessagesPage() {
  const userId = localStorage.getItem('userId');
  const isKoc = localStorage.getItem('role') === '1';
  const tabs = TABS;
  const defaultTab = tabs[0].key;
  const [searchParams, setSearchParams] = useSearchParams();
  const tab = tabs.some((t) => t.key === searchParams.get('tab')) ? searchParams.get('tab') : defaultTab;

  return (
    <div className="animate-in fade-in duration-500 max-w-5xl mx-auto">
      <div className="flex flex-wrap items-center justify-between gap-3 mb-5 md:mb-6">
      <div className="flex items-center gap-3">
        <div className="w-10 h-10 rounded-full bg-brand-soft flex items-center justify-center shrink-0">
          <MessageCircle size={20} className="text-brand" />
        </div>
        <div>
          <h2 className="text-2xl md:text-[28px] font-display font-bold text-ink">我的訊息</h2>
          <p className="text-xs text-muted">
            {isKoc ? '與廠商間的商品諮詢皆可於此查看；如有任務相關疑問，請洽平台客服協助。' : '跟每家廠商的對話都在這裡，每張訂單各自一個分頁，訂單結束後會自動關閉'}
          </p>
        </div>
      </div>

        {/* 客服對話不放在這裡（客服有自己的入口），只放一個捷徑，找不到客服的人點這裡就到 */}
        <Link
          to="/support"
          className="inline-flex items-center gap-1.5 rounded-full border border-edge bg-white px-4 py-2 text-xs font-bold text-muted transition-colors hover:border-brand hover:text-brand"
        >
          <Headset size={14} />
          {isKoc ? '任務或訂單有問題？前往客服諮詢' : '訂單有問題？前往客服諮詢'}
          <ChevronRight size={14} />
        </Link>
      </div>

      {/* 只有一種對話（非 KOC）時不用顯示分頁列 */}
      <div className={`flex gap-1 mb-3 border-b border-edge ${tabs.length < 2 ? 'hidden' : ''}`}>
        {tabs.map((t) => (
          <button
            key={t.key}
            type="button"
            onClick={() => setSearchParams(t.key === defaultTab ? {} : { tab: t.key })}
            className={`px-4 py-2.5 text-sm font-bold border-b-2 transition-colors ${
              tab === t.key ? 'border-brand text-brand' : 'border-transparent text-muted hover:text-ink'
            }`}
          >
            {t.label}
          </button>
        ))}
      </div>

      <div className="h-[70vh] rounded-2xl md:rounded-[2rem] border border-edge overflow-hidden shadow-sm bg-white">
        {tab === 'inquiry' && (
          <ConversationPanel
            key="inquiry"
            mineRole="user"
            initialKey={searchParams.get('vendor')}
            searchPlaceholder="搜尋廠商或訊息…"
            emptyListText="還沒有跟廠商的對話"
            emptyListHint="在廠商頁、商品頁或訂單頁聯絡廠商，對話就會出現在這裡"
            fetchList={async () => {
              const data = await getJson(`${API_BASE_URL}/api/consumer/inquiry/list?user_id=${encodeURIComponent(userId)}`);
              return (data.rooms || []).map((r) => ({
                key: r.vendor_id,
                title: r.vendor_name || '廠商',
                lastMessage: r.last_message,
                lastMessageAt: r.last_message_at,
                unreadCount: r.unread_count,
              }));
            }}
            fetchMessages={async (conv, thread) => {
              const params = new URLSearchParams({ user_id: userId, vendor_id: conv.key });
              if (thread !== undefined) params.set('thread', thread);
              const data = await getJson(`${API_BASE_URL}/api/consumer/inquiry/getMessages?${params}`);
              return { messages: data.messages || [], threads: data.threads || [] };
            }}
            sendMessage={async (conv, content, topic) => {
              const data = await getJson(`${API_BASE_URL}/api/consumer/inquiry/sendMessage`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                  user_id: userId, vendor_id: conv.key, content,
                  ...(topic?.type === 'order' ? { order_id: topic.id } : {}),
                }),
              });
              return data.message;
            }}
          />
        )}
      </div>
    </div>
  );
}
