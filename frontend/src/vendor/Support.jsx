import { useEffect, useRef, useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { Headset, Loader2, Send } from 'lucide-react'

import { getVendorSupportMessages, getVendorSupportTopics, sendVendorSupportMessage } from '../api/vendor'
import { TopicPicker, TopicSeparator, topicFromSearch, topicPayload, withTopicSeparators } from '../supportTopics'
import { cn } from './lib/utils'
import { getErrorMessage } from '../errorMessage'
import usePolling, { CHAT_POLL_INTERVAL_MS, hasNewMessages } from '../usePolling'

function formatTime(value) {
  if (!value) return ''
  return new Date(value).toLocaleString('zh-TW', {
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
  })
}

export default function Support() {
  const [messages, setMessages] = useState([])
  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState('')
  const [input, setInput] = useState('')
  const [sending, setSending] = useState(false)
  const [sendError, setSendError] = useState('')

  const bottomRef = useRef(null)
  const vendorId = localStorage.getItem('vendor_id')
  // 問題主題：任務、活動或訂單（也可以從網址 ?topic_type=&topic_id= 帶進來）
  const [searchParams] = useSearchParams()
  const [topic, setTopic] = useState(() => topicFromSearch(searchParams))
  const [topicGroups, setTopicGroups] = useState(null)

  useEffect(() => {
    loadMessages()
    loadTopics()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  async function loadTopics() {
    if (!vendorId) return
    try {
      const response = await getVendorSupportTopics(vendorId)
      setTopicGroups({
        campaigns: response.data?.campaigns || [],
        missions: response.data?.missions || [],
        orders: response.data?.orders || [],
      })
    } catch {
      // 主題清單載不到不影響聊天，只是不能選主題
    }
  }

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: 'smooth' })
  }, [messages])

  // 背景輪詢比對新舊訊息時要讀最新的 state
  const messagesRef = useRef(messages)
  messagesRef.current = messages

  // 準即時同步：定時抓新訊息，分頁在背景時暫停
  usePolling(() => loadMessages({ silent: true }), CHAT_POLL_INTERVAL_MS, true)

  async function loadMessages({ silent = false } = {}) {
    if (!vendorId) {
      setLoadError('尚未登入廠商帳號')
      setLoading(false)
      return
    }

    try {
      if (!silent) {
        setLoading(true)
        setLoadError('')
      }

      const response = await getVendorSupportMessages(vendorId)

      if (response.data?.success === false) {
        throw new Error(response.data.err || '客服訊息載入失敗')
      }

      const nextMessages = response.data?.messages || []
      if (!silent || hasNewMessages(messagesRef.current, nextMessages)) {
        setMessages(nextMessages)
      }
    } catch (error) {
      if (silent) return
      setLoadError(
        getErrorMessage(error, '客服訊息載入失敗')
      )
    } finally {
      if (!silent) setLoading(false)
    }
  }

  async function handleSend() {
    const content = input.trim()
    if (!content || sending || !vendorId) return

    try {
      setSending(true)
      setSendError('')

      const response = await sendVendorSupportMessage({
        vendor_id: vendorId,
        content,
        ...topicPayload(topic),
      })

      if (response.data?.success === false) {
        throw new Error(response.data.err || '訊息送出失敗')
      }

      setMessages(previous => [...previous, response.data.message])
      setInput('')
    } catch (error) {
      setSendError(
        getErrorMessage(error, '訊息送出失敗')
      )
    } finally {
      setSending(false)
    }
  }

  function handleKeyDown(event) {
    if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing && event.keyCode !== 229) {
      event.preventDefault()
      handleSend()
    }
  }

  return (
    <div className="animate-in fade-in duration-500 max-w-3xl mx-auto pb-4 sm:pb-10 pt-2 px-0 sm:px-4">
      {/* 針對手機版拉高對話框高度，電腦版維持 65vh */}
      <div className="flex flex-col h-[75vh] sm:h-[65vh] rounded-[1.5rem] border border-edge bg-white shadow-sm overflow-hidden">
        
        {loadError && (
          <div className="mx-4 sm:mx-6 mt-4 bg-red-50 border border-red-200 rounded-xl px-4 py-3 text-xs font-bold text-red-600">
            {loadError}
          </div>
        )}

        <div className="flex-1 overflow-y-auto px-4 sm:px-6 py-4 sm:py-5 space-y-3 sm:space-y-4">
          {loading ? (
            <div className="h-full flex flex-col items-center justify-center">
              <Loader2 size={20} className="animate-spin text-brand" />
              <div className="text-[11px] sm:text-xs font-bold text-muted mt-3">訊息載入中...</div>
            </div>
          ) : messages.length > 0 ? (
            withTopicSeparators(messages).map(row => {
              if (row.kind === 'topic') return <TopicSeparator key={row.key} topic={row.topic} />
              const { message } = row
              const isMine = message.sender_role === 'vendor'

              return (
                <div
                  key={message.message_id}
                  className={cn('flex', isMine ? 'justify-end' : 'justify-start')}
                >
                  <div
                    className={cn(
                      'max-w-[85%] sm:max-w-md px-4 py-2.5 rounded-2xl text-[13px] sm:text-sm leading-relaxed whitespace-pre-wrap break-words',
                      isMine
                        ? 'bg-brand text-white rounded-br-sm'
                        : 'bg-white border border-edge text-ink shadow-sm rounded-bl-sm'
                    )}
                  >
                    {message.content}
                    <div
                      className={cn(
                        'text-[9px] sm:text-[10px] mt-1',
                        isMine ? 'text-white/50 text-right' : 'text-muted'
                      )}
                    >
                      {formatTime(message.created_at)}
                    </div>
                  </div>
                </div>
              )
            })
          ) : (
            <div className="flex flex-col items-center justify-center h-full py-20 text-muted">
              <Headset size={28} className="mb-2 sm:mb-3 text-edge" />
              <p className="text-[13px] sm:text-sm font-bold">尚無對話紀錄</p>
              <p className="text-[11px] sm:text-xs mt-1 sm:mt-2">有任何問題都可以在這裡詢問客服，問活動、KOC 任務或訂單時可以先在下方選主題</p>
            </div>
          )}

          <div ref={bottomRef} />
        </div>

        <div className="bg-mist sm:bg-white border-t border-edge px-3 sm:px-6 py-3 sm:py-4 shrink-0">
          {sendError && (
            <div className="mb-2 sm:mb-3 text-[11px] sm:text-xs font-bold text-brand">{sendError}</div>
          )}

          <TopicPicker groups={topicGroups} value={topic} onChange={setTopic} />

          <div className="flex items-end sm:items-center gap-2 sm:gap-3">
            <textarea
              rows={1}
              value={input}
              onChange={event => setInput(event.target.value)}
              onKeyDown={handleKeyDown}
              disabled={sending || loading}
              placeholder="輸入訊息…"
              className="flex-1 max-h-24 sm:max-h-32 resize-none bg-white sm:bg-mist border border-edge rounded-[1.2rem] sm:rounded-xl px-4 py-3 text-[13px] sm:text-sm text-ink placeholder:text-muted/60 outline-none focus:ring-4 focus:ring-brand/10 focus:border-brand transition-all disabled:opacity-60"
            />

            <button
              type="button"
              onClick={handleSend}
              disabled={!input.trim() || sending || loading}
              className="bg-brand text-white p-3 rounded-[1.2rem] sm:rounded-xl hover:bg-brand-dark transition-colors disabled:opacity-40 disabled:cursor-not-allowed shrink-0 h-[46px] w-[46px] flex items-center justify-center"
            >
              {sending ? <Loader2 size={16} className="animate-spin" /> : <Send size={16} className="-ml-0.5" />}
            </button>
          </div>
          <div className="hidden sm:block text-[10px] text-muted mt-2 font-bold text-right pr-14">
            Enter 送出，Shift + Enter 換行
          </div>
        </div>
      </div>
    </div>
  )
}