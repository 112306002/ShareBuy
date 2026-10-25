import { API_BASE_URL } from '../config';
import React, { useEffect, useRef, useState } from 'react';
import { ArrowLeft, MessageCircle, Loader2, Send, Package } from 'lucide-react';
import { getErrorMessage } from '../errorMessage';
import { InquiryProductCard } from './InquiryChatPage';
import usePolling, { CHAT_POLL_INTERVAL_MS, hasNewMessages } from '../usePolling';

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

function formatNTD(amount) {
  const value = Number(amount);
  return `NT$${Number.isFinite(value) ? Math.round(value).toLocaleString("zh-TW") : "0"}`;
}

export default function OrderChatPage({ orderId, onBack }) {
  const [messages, setMessages] = useState([]);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState('');
  const [input, setInput] = useState('');
  const [sending, setSending] = useState(false);
  const [sendError, setSendError] = useState('');
  const [orderSummary, setOrderSummary] = useState(null);
  // 訂單結束（取消、或完成且過了退貨期）後對話就關閉，不能再傳
  const [closed, setClosed] = useState(false);

  const bottomRef = useRef(null);
  const userId = localStorage.getItem('userId');

  useEffect(() => {
    loadMessages();
    loadOrderSummary();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [orderId]);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: 'smooth' });
  }, [messages]);

  // 背景輪詢比對新舊訊息時要讀最新的 state
  const messagesRef = useRef(messages);
  messagesRef.current = messages;

  // 準即時同步：定時抓新訊息，分頁在背景時暫停
  usePolling(() => loadMessages({ silent: true }), CHAT_POLL_INTERVAL_MS, Boolean(userId && orderId));

  async function loadMessages({ silent = false } = {}) {
    if (!userId || !orderId) {
      setLoadError('尚未登入');
      setLoading(false);
      return;
    }

    try {
      if (!silent) {
        setLoading(true);
        setLoadError('');
      }

      const res = await fetch(
        `${API_BASE_URL}/api/user/orderChat/getMessages?order_id=${orderId}&user_id=${userId}`
      );
      const data = await res.json();

      if (!res.ok || data.success === false) {
        throw new Error(data.err || '訊息載入失敗');
      }

      setClosed(Boolean(data.closed));
      const nextMessages = data.messages || [];
      if (!silent || hasNewMessages(messagesRef.current, nextMessages)) {
        setMessages(nextMessages);
      }
    } catch (err) {
      if (silent) return;
      setLoadError(getErrorMessage(err, '訊息載入失敗'));
    } finally {
      if (!silent) setLoading(false);
    }
  }

  async function loadOrderSummary() {
    if (!orderId) return;

    try {
      const res = await fetch(
        `${API_BASE_URL}/api/consumer/order/view?Order_id=${orderId}`
      );
      const data = await res.json();

      if (Array.isArray(data) && data.length > 0) {
        const order = data[0];
        setOrderSummary({
          items: order.items || [],
          totalAmount: order.total_amount,
        });
      }
    } catch (err) {
      console.error('訂單商品資訊載入失敗', err);
    }
  }

  async function handleSend() {
    const content = input.trim();
    if (!content || sending || !userId || !orderId) return;

    try {
      setSending(true);
      setSendError('');

      const res = await fetch(`${API_BASE_URL}/api/user/orderChat/sendMessage`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ order_id: orderId, user_id: userId, content }),
      });
      const data = await res.json();

      if (!res.ok || data.success === false) {
        throw new Error(data.err || '訊息送出失敗');
      }

      setMessages((prev) => [...prev, data.message]);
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
    <div className="animate-in fade-in duration-500 max-w-3xl mx-auto">
      <button
        onClick={onBack}
        className="mb-6 flex items-center gap-2 text-muted hover:text-brand transition-colors font-bold text-sm group w-fit"
      >
        <ArrowLeft size={16} className="transition-transform group-hover:-translate-x-1" />
        返回訂單列表
      </button>

      <div className="flex items-center gap-3 mb-6">
        <div className="w-10 h-10 rounded-full bg-brand-soft flex items-center justify-center">
          <MessageCircle size={20} className="text-brand" />
        </div>
        <div>
          <h2 className="text-[28px] font-display font-bold text-ink">聯絡廠商</h2>
          <p className="text-xs font-mono font-bold text-muted">訂單 {orderId}</p>
        </div>
      </div>

      {orderSummary && orderSummary.items.length > 0 && (
        <div className="mb-6 rounded-[1.5rem] border border-edge bg-white p-5">
          <div className="flex items-center gap-2 text-xs font-bold text-muted tracking-wider mb-4">
            <Package size={14} />
            訂單商品
          </div>

          <div className="flex flex-col gap-3">
            {orderSummary.items.map((item, idx) => (
              <div key={idx} className="flex items-center gap-3">
                <div className="h-10 w-10 shrink-0 overflow-hidden rounded-lg border border-edge bg-cream">
                  {item.image_url && (
                    <img src={item.image_url} alt={item.product_name} className="h-full w-full object-cover" />
                  )}
                </div>
                <span className="flex-1 text-sm font-bold text-ink line-clamp-1">
                  {item.product_name || `商品 ${item.Product_id}`}
                </span>
                <span className="text-xs font-mono font-bold text-muted">x{item.quantity}</span>
                <span className="text-sm font-mono font-bold text-brand w-20 text-right">
                  {formatNTD(item.subtotal)}
                </span>
              </div>
            ))}
          </div>

          <div className="mt-4 flex items-center justify-between border-t border-edge pt-4">
            <span className="text-sm font-bold text-muted">訂單總金額</span>
            <span className="text-lg font-black text-brand">{formatNTD(orderSummary.totalAmount)}</span>
          </div>
        </div>
      )}

      <div className="flex flex-col h-[65vh] rounded-[2rem] border border-edge bg-white shadow-sm overflow-hidden">
        {loadError && (
          <div className="mx-6 mt-4 bg-red-50 border border-red-200 rounded-xl px-4 py-3 text-xs font-bold text-red-600">
            {loadError}
          </div>
        )}

        <div className="flex-1 overflow-y-auto px-6 py-5 space-y-3">
          {loading ? (
            <div className="h-full flex flex-col items-center justify-center">
              <Loader2 size={20} className="animate-spin text-brand" />
              <div className="text-xs font-bold text-muted mt-3">訊息載入中...</div>
            </div>
          ) : messages.length > 0 ? (
            messages.map((message, index) => {
              const isMine = message.sender_role === 'user';

              return (
                <div
                  key={message.message_id}
                  className={cn('flex', isMine ? 'justify-end' : 'justify-start')}
                >
                  <div
                    className={cn(
                      'max-w-[75%] sm:max-w-md px-4 py-2.5 rounded-2xl text-sm leading-relaxed whitespace-pre-wrap break-words',
                      isMine
                        ? 'bg-ink text-white rounded-br-sm'
                        : 'bg-white border border-edge text-ink shadow-sm rounded-bl-sm'
                    )}
                  >
                    {/* 這裡是跟這家廠商的完整對話，標出每段是在講哪張訂單、哪個商品 */}
                    <InquiryProductCard product={message.product} inverted={isMine} />
                    {message.content}
                    <div
                      className={cn(
                        'text-[10px] mt-1',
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
            <div className="flex flex-col items-center justify-center h-full py-20 text-muted">
              <MessageCircle size={28} className="mb-3 text-edge" />
              <p className="text-sm font-bold">{closed ? '這筆訂單的對話已關閉' : '尚無對話紀錄'}</p>
              <p className="text-xs mt-2 text-center px-4">
                {closed
                  ? '訂單已經結束，如果還有問題，可以從廠商頁詢問廠商或聯絡平台客服'
                  : '有任何關於這筆訂單的問題都可以在這裡詢問廠商，訂單結束後這個對話會自動關閉'}
              </p>
            </div>
          )}

          <div ref={bottomRef} />
        </div>

        <div className="bg-white border-t border-edge px-6 py-4 shrink-0">
          {sendError && (
            <div className="mb-3 text-xs font-bold text-brand">{sendError}</div>
          )}

          {closed ? (
            <div className="py-2 text-center text-xs font-bold text-muted">這筆訂單已經結束，對話已關閉</div>
          ) : (
          <div className="flex items-center gap-3">
            <textarea
              rows={1}
              value={input}
              onChange={(event) => setInput(event.target.value)}
              onKeyDown={handleKeyDown}
              disabled={sending || loading}
              placeholder="輸入訊息…（Enter 送出，Shift + Enter 換行）"
              className="flex-1 max-h-32 resize-none bg-mist border border-edge rounded-xl px-4 py-3 text-sm text-ink placeholder:text-muted/60 outline-none focus:ring-4 focus:ring-brand/10 focus:border-brand transition-all disabled:opacity-60"
            />

            <button
              type="button"
              onClick={handleSend}
              disabled={!input.trim() || sending || loading}
              className="bg-brand text-white p-3 rounded-xl hover:bg-brand-dark transition-colors disabled:opacity-40 disabled:cursor-not-allowed shrink-0"
            >
              {sending ? <Loader2 size={17} className="animate-spin" /> : <Send size={17} />}
            </button>
          </div>
          )}
        </div>
      </div>
    </div>
  );
}
