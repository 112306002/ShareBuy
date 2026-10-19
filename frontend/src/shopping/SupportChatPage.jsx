import { API_BASE_URL } from '../config';
import React, { useEffect, useRef, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { Headset, Loader2, Send } from 'lucide-react';
import { ThreadTabs, threadLabel, topicFromSearch, topicPayload, useSupportThreads } from '../supportTopics';
import { formatApiError, getErrorMessage } from '../errorMessage';
import usePolling, { CHAT_POLL_INTERVAL_MS } from '../usePolling';

function cn(...classes) {
  return classes.filter(Boolean).join(' ');
}

function formatTime(value) {
  if (!value) return '';
  return new Date(value).toLocaleString('zh-TW', {
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
  });
}

async function fetchJson(url, options, fallback) {
  const res = await fetch(url, options);
  const data = await res.json();
  if (!res.ok || data.success === false) throw new Error(formatApiError(data.err) || fallback);
  return data;
}

export default function SupportChatPage({ onBack }) {
  const [input, setInput] = useState('');
  const [sending, setSending] = useState(false);
  const [sendError, setSendError] = useState('');

  const bottomRef = useRef(null);
  const userId = localStorage.getItem('userId');
  // 從任務頁、訂單頁點「詢問客服」會帶主題進來（?topic_type=&topic_id=），直接打開那個分頁
  const [searchParams] = useSearchParams();

  const chat = useSupportThreads({
    enabled: Boolean(userId),
    initialTopic: topicFromSearch(searchParams),
    loadPage: (thread) => {
      const params = new URLSearchParams({ user_id: userId });
      if (thread !== undefined) params.set('thread', thread);
      return fetchJson(`${API_BASE_URL}/api/user/support/getMessages?${params}`, undefined, '客服訊息載入失敗');
    },
    send: async (content, topic) => {
      const data = await fetchJson(`${API_BASE_URL}/api/user/support/sendMessage`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ user_id: userId, content, ...topicPayload(topic) }),
      }, '訊息送出失敗');
      return data.message;
    },
    loadTopics: async () => {
      const data = await fetchJson(`${API_BASE_URL}/api/user/support/topics?user_id=${userId}`, undefined, '');
      return { orders: data.orders || [], missions: data.missions || [] };
    },
  });
  const { activeThread, activeMessages: messages, loading } = chat;
  const loadError = userId ? chat.loadError : '尚未登入';

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: 'smooth' });
  }, [messages.length, activeThread.key]);

  // 準即時同步：定時抓新訊息，分頁在背景時暫停
  usePolling(() => chat.reload({ silent: true }), CHAT_POLL_INTERVAL_MS, Boolean(userId));

  async function handleSend() {
    const content = input.trim();
    if (!content || sending || !userId) return;

    try {
      setSending(true);
      setSendError('');
      await chat.sendMessage(content);
      setInput('');
    } catch (err) {
      setSendError(getErrorMessage(err, '訊息送出失敗'));
    } finally {
      setSending(false);
    }
  }

  function handleKeyDown(event) {
    if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing && event.keyCode !== 229) {
      event.preventDefault();
      handleSend();
    }
  }

  return (
    // [RWD 優化] 手機版 p-4，平板以上 p-0 mx-auto
    <div className="animate-in fade-in duration-500 max-w-4xl p-4 md:p-0 mx-auto w-full pb-12">
      
      {/* [RWD 優化] 手機版標題字體微調 */}
      <div className="mb-6 md:mb-8 flex items-center justify-between">
        <h2 className="text-2xl md:text-[28px] font-display font-bold text-ink">客服諮詢</h2>
      </div>

      {/* [RWD 優化] 動態高度計算：手機版使用 dvh 避免鍵盤遮擋，並設定 min-h 確保對話區不會被擠壓到消失 */}
      <div className="flex flex-col h-[calc(100dvh-180px)] md:h-[65vh] min-h-[400px] rounded-2xl md:rounded-[2rem] border border-edge bg-white shadow-sm overflow-hidden">
        
        <ThreadTabs
          threads={chat.threads}
          activeKey={activeThread.key}
          onSelect={chat.selectThread}
          groups={chat.groups}
          onStartThread={chat.startThread}
        />

        {chat.notice && (
          <div className="mx-4 md:mx-6 mt-3 md:mt-4 bg-mist border border-edge rounded-xl md:rounded-2xl px-3 md:px-4 py-2.5 md:py-3 text-xs font-bold text-muted shadow-sm shrink-0">
            {chat.notice}
          </div>
        )}

        {loadError && (
          <div className="mx-4 md:mx-6 mt-3 md:mt-4 bg-red-50 border border-red-200 rounded-xl md:rounded-2xl px-3 md:px-4 py-2.5 md:py-3 text-xs font-bold text-red-600 shadow-sm shrink-0">
            {loadError}
          </div>
        )}

        {/* 訊息區 */}
        {/* [RWD 優化] 手機版 px-3 py-4 */}
        <div className="flex-1 overflow-y-auto px-3 md:px-6 py-4 md:py-5 space-y-3 md:space-y-4 custom-scrollbar">
          {loading ? (
            <div className="h-full flex flex-col items-center justify-center">
              <Loader2 size={24} className="animate-spin text-brand" />
              <div className="text-xs md:text-sm font-bold text-muted mt-3">訊息載入中...</div>
            </div>
          ) : messages.length > 0 ? (
            messages.map((message) => {
              const isMine = message.sender_role === 'user';

              return (
                <div
                  key={message.message_id}
                  className={cn('flex w-full', isMine ? 'justify-end' : 'justify-start')}
                >
                  <div
                    className={cn(
                      'max-w-[85%] sm:max-w-md px-3.5 md:px-4 py-2.5 md:py-3 rounded-2xl text-[13px] md:text-sm leading-relaxed whitespace-pre-wrap break-words shadow-sm',
                      isMine
                        ? 'bg-ink text-white rounded-br-sm'
                        : 'bg-white border border-edge text-ink rounded-bl-sm'
                    )}
                  >
                    {message.content}
                    <div
                      className={cn(
                        'text-[9px] md:text-[10px] mt-1 md:mt-1.5 font-medium',
                        isMine ? 'text-white/50 text-right' : 'text-muted'
                      )}
                    >
                      {formatTime(message.created_at)}
                    </div>
                  </div>
                </div>
              );
            })
          ) : (
            <div className="flex flex-col items-center justify-center h-full py-10 md:py-20 text-muted">
              <Headset size={36} className="mb-3 text-edge" />
              <p className="text-sm font-bold text-ink">{activeThread.topic ? `${threadLabel(activeThread)}` : '尚無對話紀錄'}</p>
              <p className="text-xs mt-1.5 font-medium text-center px-4">
                {activeThread.topic
                  ? '在下方輸入這筆的問題，客服會在這個分頁回覆您；結束後這個對話會自動關閉'
                  : '有任何問題都可以在這裡詢問客服；要問某張訂單或某個任務，可以點右上「新的問題」開一個分頁'}
              </p>
            </div>
          )}

          <div ref={bottomRef} />
        </div>

        {/* 輸入區 */}
        {/* [RWD 優化] 輸入區背景陰影與高度調整 */}
        <div className="bg-white border-t border-edge px-3 md:px-6 py-2.5 md:py-4 shrink-0 shadow-[0_-4px_10px_rgba(0,0,0,0.02)]">
          {sendError && (
            <div className="mb-2.5 md:mb-3 text-[11px] md:text-xs font-bold text-brand px-1">{sendError}</div>
          )}

          <div className="flex items-end gap-2 md:gap-3">
            <textarea
              rows={1}
              value={input}
              onChange={(event) => setInput(event.target.value)}
              onKeyDown={handleKeyDown}
              disabled={sending || loading}
              placeholder="輸入訊息…"
              className="flex-1 max-h-24 md:max-h-32 min-h-[40px] md:min-h-[48px] resize-none bg-mist border border-edge rounded-2xl px-4 py-2.5 md:py-3 text-[13px] md:text-sm text-ink placeholder:text-muted/60 outline-none focus:ring-4 focus:ring-brand/10 focus:border-brand transition-all disabled:opacity-60 custom-scrollbar"
            />

            <button
              type="button"
              onClick={handleSend}
              disabled={!input.trim() || sending || loading}
              className="bg-brand text-white h-[40px] w-[40px] md:h-[48px] md:w-[48px] rounded-full flex items-center justify-center hover:bg-brand-dark transition-colors disabled:opacity-40 disabled:cursor-not-allowed shrink-0 shadow-sm"
            >
              {sending ? <Loader2 size={18} className="animate-spin" /> : <Send size={18} className="-ml-0.5" />}
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}