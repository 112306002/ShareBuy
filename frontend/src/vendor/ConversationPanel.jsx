import { useEffect, useMemo, useRef, useState } from 'react'
import { ArrowLeft, Loader2, MessageCircle, RefreshCw, Search, Send } from 'lucide-react'
import { cn } from './lib/utils'
import { getErrorMessage } from '../errorMessage'
import { OrderTag, showsOrderTag } from '../chatTags'
import usePolling, { CHAT_LIST_POLL_EVERY, CHAT_POLL_INTERVAL_MS, hasNewMessages } from '../usePolling'
import { GENERAL_THREAD, ThreadTabs } from '../supportTopics'

function formatTime(value) {
  if (!value) return ''
  return new Date(value).toLocaleString('zh-TW', {
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
  })
}

// 商品詢問從商品頁發起時，訊息會附上商品（只顯示、不連結，廠商端點了不該跳到前台頁面）
function MessageProduct({ product, mine }) {
  if (!product) return null
  return (
    <div
      className={cn(
        'mb-2 flex items-center gap-2.5 rounded-xl p-2 pr-3 border',
        mine ? 'bg-white/10 border-white/15' : 'bg-mist border-edge'
      )}
    >
      <div className="h-10 w-10 shrink-0 overflow-hidden rounded-lg bg-cream">
        {product.image_url && <img src={product.image_url} alt={product.product_name} className="h-full w-full object-cover" />}
      </div>
      <div className="min-w-0">
        <div className={cn('text-[10px] font-bold', mine ? 'text-white/60' : 'text-muted')}>詢問商品</div>
        <div className="text-xs font-bold line-clamp-1">{product.product_name}</div>
      </div>
    </div>
  )
}

/**
 * 通用對話面板（廠商端「顧客訊息」、前台「我的訊息」共用）：
 * 左邊對話列表、右邊訊息與輸入框，跟其他聊天室一樣每 4 秒背景同步。
 *
 * fetchList()            → [{ key, title, subtitle, lastMessage, lastMessageAt, unreadCount }]
 * fetchMessages(conv, thread) → 訊息陣列，或 { messages, threads }（依訂單分頁的對話，見 backend/api/views/inquiry.py）。
 *                          thread 是目前打開的分頁，後端只把那個分頁標已讀；空字串代表還沒選分頁
 * sendMessage(conv, text, topic) → 新訊息物件；topic 是目前分頁的訂單（一般問題為 null）
 * initialKey：從通知點進來時要直接打開的對話
 * mineRole：自己這一方的 sender_role（廠商端 'vendor'，前台消費者 'user'），決定訊息靠右顯示
 */
export default function ConversationPanel({
  fetchList,
  fetchMessages,
  sendMessage,
  initialKey = null,
  searchPlaceholder = '搜尋…',
  emptyListText = '目前沒有對話',
  emptyListHint = '',
  headerExtra = null,
  mineRole = 'vendor',
}) {
  const [conversations, setConversations] = useState([])
  const [listLoading, setListLoading] = useState(true)
  const [listError, setListError] = useState('')
  const [activeKey, setActiveKey] = useState(null)
  const [messages, setMessages] = useState([])
  const [messageLoading, setMessageLoading] = useState(false)
  const [messageError, setMessageError] = useState('')
  const [input, setInput] = useState('')
  const [sending, setSending] = useState(false)
  const [search, setSearch] = useState('')
  // 對話分頁：「一般問題」＋每張訂單一個（訂單結束後後端就不回傳了）
  const [threads, setThreads] = useState([])
  const [threadKey, setThreadKey] = useState(null)
  const threadKeyRef = useRef(threadKey)
  threadKeyRef.current = threadKey
  const bottomRef = useRef(null)

  const messagesRef = useRef(messages)
  messagesRef.current = messages
  const activeKeyRef = useRef(activeKey)
  activeKeyRef.current = activeKey

  const active = conversations.find(c => c.key === activeKey) || null
  const activeThread = threads.find(t => t.key === threadKey) || null
  const shownMessages = threads.length ? messages.filter(m => m.thread === (activeThread?.key || GENERAL_THREAD)) : messages
  const totalUnread = conversations.reduce((sum, c) => sum + Number(c.unreadCount || 0), 0)

  const filtered = useMemo(() => {
    const keyword = search.trim().toLowerCase()
    if (!keyword) return conversations
    return conversations.filter(c =>
      [c.title, c.subtitle, c.lastMessage].some(v => v && String(v).toLowerCase().includes(keyword))
    )
  }, [conversations, search])

  async function loadList({ silent = false } = {}) {
    try {
      if (!silent) {
        setListLoading(true)
        setListError('')
      }
      const list = await fetchList()
      setConversations(list)
      if (!silent && initialKey && list.some(c => String(c.key) === String(initialKey))) {
        setActiveKey(list.find(c => String(c.key) === String(initialKey)).key)
      }
    } catch (error) {
      if (silent) return
      setListError(getErrorMessage(error, '對話列表載入失敗'))
    } finally {
      if (!silent) setListLoading(false)
    }
  }

  async function loadMessages(conv, { silent = false } = {}) {
    if (!conv) return
    try {
      if (!silent) {
        setMessageLoading(true)
        setMessageError('')
      }
      const result = await fetchMessages(conv, threadKeyRef.current ?? '')
      // 抓回來時已經切到別的對話，就丟掉這次結果
      if (activeKeyRef.current !== conv.key) return
      const next = Array.isArray(result) ? result : result.messages || []
      const nextThreads = Array.isArray(result) ? null : result.threads || []
      if (nextThreads) {
        setThreads(nextThreads)
        if (!threadKeyRef.current || !nextThreads.some(t => t.key === threadKeyRef.current)) {
          // 預設打開最近有訊息的分頁
          const latest = [...nextThreads].sort((a, b) => String(b.last_message_at || '').localeCompare(String(a.last_message_at || '')))[0]
          setThreadKey(latest?.key || GENERAL_THREAD)
        }
        const unread = nextThreads.reduce((sum, t) => sum + Number(t.unread_count || 0), 0)
        setConversations(prev => prev.map(c => (c.key === conv.key ? { ...c, unreadCount: unread } : c)))
      }
      if (!silent || hasNewMessages(messagesRef.current, next)) {
        setMessages(next)
        // 打開對話會標記已讀，列表上的未讀數同步歸零（有分頁時用上面各分頁的未讀數）
        if (!nextThreads) setConversations(prev => prev.map(c => (c.key === conv.key ? { ...c, unreadCount: 0 } : c)))
      }
    } catch (error) {
      if (silent) return
      setMessageError(getErrorMessage(error, '訊息載入失敗'))
    } finally {
      if (!silent) setMessageLoading(false)
    }
  }

  useEffect(() => {
    loadList()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [initialKey])

  useEffect(() => {
    setMessages([])
    setThreads([])
    setThreadKey(null)
    threadKeyRef.current = null
    if (active) loadMessages(active)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeKey])

  // 切到別的分頁時重新抓一次，順便把那個分頁的訊息標成已讀
  useEffect(() => {
    if (active && threadKey) loadMessages(active, { silent: true })
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [threadKey])

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: 'smooth' })
  }, [shownMessages.length, activeKey, threadKey])

  const pollTickRef = useRef(0)
  usePolling(async () => {
    pollTickRef.current += 1
    if (active) await loadMessages(active, { silent: true })
    // 清單比較重，隔幾輪才抓一次
    if (pollTickRef.current % CHAT_LIST_POLL_EVERY === 0) {
      await loadList({ silent: true })
    }
  }, CHAT_POLL_INTERVAL_MS)

  async function handleSend() {
    const content = input.trim()
    if (!content || !active || sending) return
    try {
      setSending(true)
      setMessageError('')
      const message = await sendMessage(active, content, activeThread?.topic || null)
      setMessages(prev => [...prev, message])
      setConversations(prev => prev.map(c => (
        c.key === active.key
          ? { ...c, lastMessage: content, lastMessageAt: message.created_at }
          : c
      )))
      setInput('')
    } catch (error) {
      setMessageError(getErrorMessage(error, '訊息傳送失敗'))
    } finally {
      setSending(false)
    }
  }

  return (
    <div className="flex h-full bg-white relative overflow-hidden">
      {/* 左側：對話列表 */}
      <div
        className={cn(
          'w-full sm:w-80 border-r border-edge flex flex-col bg-white shrink-0 absolute sm:relative inset-0 z-10 sm:z-0 transition-transform duration-300',
          activeKey ? '-translate-x-full sm:translate-x-0' : 'translate-x-0'
        )}
      >
        <div className="px-4 py-4 border-b border-edge">
          <div className="flex items-center justify-between mb-3">
            <h2 className="font-bold text-ink text-sm">對話</h2>
            <div className="flex items-center gap-2">
              {totalUnread > 0 && (
                <span className="bg-brand text-white text-[10px] font-bold px-2 py-0.5 rounded-full">{totalUnread}</span>
              )}
              <button
                type="button"
                onClick={() => loadList()}
                disabled={listLoading}
                className="p-1.5 rounded-full text-muted hover:bg-cream hover:text-brand disabled:opacity-50"
                title="重新整理"
              >
                <RefreshCw size={14} className={cn(listLoading ? 'animate-spin' : '')} />
              </button>
            </div>
          </div>
          <div className="flex items-center gap-2 bg-mist border border-edge rounded-xl px-3 py-2">
            <Search size={13} className="text-muted" />
            <input
              value={search}
              onChange={e => setSearch(e.target.value)}
              placeholder={searchPlaceholder}
              className="bg-transparent text-xs text-ink placeholder:text-muted/60 outline-none w-full"
            />
          </div>
          {headerExtra}
        </div>

        <div className="flex-1 overflow-y-auto">
          {listLoading && conversations.length === 0 ? (
            <div className="py-12 flex items-center justify-center gap-2 text-xs font-bold text-muted">
              <Loader2 size={14} className="animate-spin" /> 載入中...
            </div>
          ) : listError ? (
            <div className="py-12 px-4 text-center text-xs font-bold text-brand">{listError}</div>
          ) : filtered.length === 0 ? (
            <div className="py-12 px-6 text-center">
              <MessageCircle size={28} className="mx-auto mb-2 text-edge" />
              <p className="text-xs font-bold text-muted">{search.trim() ? '找不到符合的對話' : emptyListText}</p>
              {!search.trim() && emptyListHint && <p className="text-[11px] text-muted mt-1">{emptyListHint}</p>}
            </div>
          ) : (
            filtered.map(c => (
              <button
                key={c.key}
                type="button"
                onClick={() => setActiveKey(c.key)}
                className={cn(
                  'w-full text-left px-4 py-3 border-b border-cream transition-colors',
                  c.key === activeKey ? 'bg-brand-soft' : 'hover:bg-mist'
                )}
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="text-sm font-bold text-ink truncate">{c.title}</span>
                  <span className="text-[10px] text-muted shrink-0">{formatTime(c.lastMessageAt)}</span>
                </div>
                {c.subtitle && <div className="text-[11px] text-muted truncate mt-0.5">{c.subtitle}</div>}
                <div className="flex items-center justify-between gap-2 mt-1">
                  <span className="text-xs text-muted truncate">{c.lastMessage}</span>
                  {c.unreadCount > 0 && (
                    <span className="bg-brand text-white text-[10px] font-bold px-1.5 py-0.5 rounded-full shrink-0">{c.unreadCount}</span>
                  )}
                </div>
              </button>
            ))
          )}
        </div>
      </div>

      {/* 右側：訊息 */}
      <div className="flex-1 flex flex-col min-w-0">
        {!active ? (
          <div className="flex-1 flex flex-col items-center justify-center text-muted gap-2">
            <MessageCircle size={36} className="text-edge" />
            <p className="text-sm font-bold">選擇左側的對話開始回覆</p>
          </div>
        ) : (
          <>
            <div className="px-4 py-3 border-b border-edge flex items-center gap-3">
              <button
                type="button"
                onClick={() => setActiveKey(null)}
                className="sm:hidden p-1.5 rounded-full text-muted hover:bg-cream"
              >
                <ArrowLeft size={16} />
              </button>
              <div className="min-w-0">
                <div className="text-sm font-bold text-ink truncate">{active.title}</div>
                {active.subtitle && <div className="text-[11px] text-muted truncate">{active.subtitle}</div>}
              </div>
            </div>

            {threads.length > 1 && (
              <ThreadTabs threads={threads} activeKey={activeThread?.key} onSelect={setThreadKey} />
            )}

            <div className="flex-1 overflow-y-auto px-4 py-4 space-y-3 bg-mist">
              {messageLoading && shownMessages.length === 0 ? (
                <div className="py-12 flex items-center justify-center gap-2 text-xs font-bold text-muted">
                  <Loader2 size={14} className="animate-spin" /> 載入中...
                </div>
              ) : shownMessages.length === 0 ? (
                <div className="py-12 text-center text-xs font-bold text-muted">還沒有訊息</div>
              ) : (
                shownMessages.map((m, index) => {
                  const mine = m.sender_role === mineRole
                  return (
                    <div key={m.message_id} className={cn('flex', mine ? 'justify-end' : 'justify-start')}>
                      <div className="max-w-[75%]">
                        <div
                          className={cn(
                            'px-4 py-2.5 rounded-2xl text-sm leading-relaxed whitespace-pre-wrap break-words',
                            mine ? 'bg-brand text-white rounded-br-md' : 'bg-white border border-edge text-ink rounded-bl-md'
                          )}
                        >
                          {/* 依訂單分頁時，訂單分頁本身就是那張訂單，不用再標 */}
                          {!threads.length && showsOrderTag(shownMessages, index) && <OrderTag order={m.order} inverted={mine} />}
                          <MessageProduct product={m.product} mine={mine} />
                          {m.content}
                        </div>
                        <div className={cn('text-[10px] text-muted mt-1', mine ? 'text-right' : 'text-left')}>
                          {formatTime(m.created_at)}
                        </div>
                      </div>
                    </div>
                  )
                })
              )}
              <div ref={bottomRef} />
            </div>

            {messageError && (
              <div className="px-4 py-2 text-xs font-bold text-brand bg-brand-soft">{messageError}</div>
            )}

            <div className="p-3 border-t border-edge flex items-end gap-2">
              <textarea
                value={input}
                onChange={e => setInput(e.target.value)}
                onKeyDown={e => {
                  if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing && e.keyCode !== 229) {
                    e.preventDefault()
                    handleSend()
                  }
                }}
                rows={1}
                placeholder="輸入訊息，Enter 送出、Shift+Enter 換行"
                className="flex-1 resize-none bg-mist border border-edge rounded-xl px-3 py-2.5 text-sm outline-none focus:border-brand max-h-32"
              />
              <button
                type="button"
                onClick={handleSend}
                disabled={!input.trim() || sending}
                className="p-3 rounded-xl bg-brand text-white hover:bg-brand-dark transition-colors disabled:opacity-40"
              >
                {sending ? <Loader2 size={16} className="animate-spin" /> : <Send size={16} />}
              </button>
            </div>
          </>
        )}
      </div>
    </div>
  )
}
