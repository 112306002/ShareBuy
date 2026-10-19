// 客服聊天的「對話分頁」共用元件：「一般問題」一個分頁，每張訂單、每個任務（廠商還有活動）各自一個分頁
// （後端見 backend/api/support_topics.py）。訂單／任務結束後分頁在使用者端就不見了，客服端顯示「已結束」唯讀。
// 消費者／KOC、廠商、平台客服三個聊天畫面共用。
import React, { useEffect, useRef, useState } from 'react'
import { Plus } from 'lucide-react'

import { getErrorMessage } from './errorMessage'
import { hasNewMessages } from './usePolling'

const GROUP_LABELS = { missions: '任務', campaigns: '活動', orders: '訂單' }

export const GENERAL_THREAD = 'general'

export const threadKeyOf = topic => (topic ? `${topic.type}:${topic.id}` : GENERAL_THREAD)

export const threadLabel = thread => (thread.key === GENERAL_THREAD ? '一般問題' : thread.topic?.label || '對話')

// 送訊息時帶的主題（一般問題不帶）
export const topicPayload = topic => (topic ? { topic_type: topic.type, topic_id: topic.id } : {})

// 網址帶的預設主題：?topic_type=mission&topic_id=12（從任務頁、訂單頁點「詢問客服」）
export function topicFromSearch(searchParams) {
  const type = searchParams.get('topic_type')
  const id = searchParams.get('topic_id')
  return type && id ? { type, id, label: '' } : null
}

// 預設打開最近有訊息的分頁
function latestThreadKey(threads) {
  let latest = null
  for (const thread of threads) {
    if (thread.last_message_at && (!latest || thread.last_message_at > latest.last_message_at)) latest = thread
  }
  return latest ? latest.key : GENERAL_THREAD
}

function CountDot({ count }) {
  if (!count) return null
  return (
    <span className="shrink-0 bg-brand text-white text-[9px] min-w-[16px] h-4 px-1 flex items-center justify-center rounded-full font-bold">
      {count > 99 ? '99+' : count}
    </span>
  )
}

// 分頁列：groups 是後端 topics API 回傳的 {missions, campaigns, orders}，用來開新的對話分頁
export function ThreadTabs({ threads, activeKey, onSelect, groups, onStartThread }) {
  const existing = new Set(threads.map(thread => thread.key))
  const options = Object.entries(groups || {})
    .map(([group, items]) => [group, (items || []).filter(item => !existing.has(threadKeyOf(item)))])
    .filter(([, items]) => items.length)
  const all = options.flatMap(([, items]) => items)

  return (
    <div className="flex items-center gap-2 border-b border-edge bg-mist px-3 sm:px-4 py-2 shrink-0">
      <div className="flex flex-1 min-w-0 gap-1.5 overflow-x-auto custom-scrollbar">
        {threads.map(thread => (
          <button
            key={thread.key}
            type="button"
            onClick={() => onSelect(thread.key)}
            title={threadLabel(thread)}
            className={`flex max-w-[220px] shrink-0 items-center gap-1.5 rounded-full border px-3 py-1.5 text-[11px] sm:text-xs font-bold transition-colors ${
              thread.key === activeKey
                ? 'border-brand bg-brand-soft text-brand'
                : 'border-edge bg-white text-muted hover:text-ink'
            }`}
          >
            <span className="truncate">{threadLabel(thread)}</span>
            {thread.closed && <span className="shrink-0 rounded bg-edge px-1 text-[9px] text-muted">已結束</span>}
            <CountDot count={thread.unread_count} />
          </button>
        ))}
      </div>
      {onStartThread && all.length > 0 && (
        <label className="relative shrink-0 inline-flex items-center gap-1 rounded-full border border-dashed border-edge bg-white px-3 py-1.5 text-[11px] sm:text-xs font-bold text-ink hover:border-brand cursor-pointer">
          <Plus size={12} />新的問題
          <select
            value=""
            onChange={event => {
              const item = all.find(entry => threadKeyOf(entry) === event.target.value)
              if (item) onStartThread({ type: item.type, id: item.id, label: item.label })
            }}
            className="absolute inset-0 opacity-0 cursor-pointer"
            aria-label="選擇要詢問的訂單或任務"
          >
            <option value="">選擇要詢問的訂單／任務…</option>
            {options.map(([group, items]) => (
              <optgroup key={group} label={GROUP_LABELS[group] || group}>
                {items.map(item => (
                  <option key={threadKeyOf(item)} value={threadKeyOf(item)}>
                    {item.label}{item.sub ? `（${item.sub}）` : ''}
                  </option>
                ))}
              </optgroup>
            ))}
          </select>
        </label>
      )}
    </div>
  )
}

const EMPTY_THREAD = { key: GENERAL_THREAD, topic: null, closed: false, unread_count: 0, last_message_at: null }

// 消費者／KOC、廠商的客服聊天：載入分頁與訊息、切換分頁、開新的分頁、送訊息。
// loadPage(thread) → {threads, messages}；thread 是空字串代表還沒選分頁（後端不標已讀）；send(content, topic) → message；loadTopics() → groups
export function useSupportThreads({ enabled, loadPage, send, loadTopics, initialTopic }) {
  const [serverThreads, setServerThreads] = useState([EMPTY_THREAD])
  const [messages, setMessages] = useState([])
  const [drafts, setDrafts] = useState(() => (initialTopic ? [{ ...EMPTY_THREAD, key: threadKeyOf(initialTopic), topic: initialTopic }] : []))
  const [activeKey, setActiveKey] = useState(() => (initialTopic ? threadKeyOf(initialTopic) : null))
  const [groups, setGroups] = useState(null)
  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState('')
  const [notice, setNotice] = useState('')

  const activeKeyRef = useRef(activeKey)
  activeKeyRef.current = activeKey
  const loadedRef = useRef(false)

  async function load({ silent = false } = {}) {
    if (!enabled) {
      setLoading(false)
      return
    }
    try {
      if (!silent) {
        setLoading(true)
        setLoadError('')
      }
      // 還沒決定打開哪個分頁（第一次載入）就傳空字串，後端先不標已讀
      const data = await loadPage(activeKeyRef.current ?? '')
      const threads = data.threads?.length ? data.threads : [EMPTY_THREAD]
      setServerThreads(threads)
      const nextMessages = data.messages || []
      setMessages(previous => (hasNewMessages(previous, nextMessages) ? nextMessages : previous))
      if (!activeKeyRef.current) {
        const key = latestThreadKey(threads)
        activeKeyRef.current = key
        setActiveKey(key)
      }
      loadedRef.current = true
    } catch (error) {
      if (!silent) setLoadError(getErrorMessage(error, '客服訊息載入失敗'))
    } finally {
      if (!silent) setLoading(false)
    }
  }

  useEffect(() => {
    load()
    loadTopics?.().then(setGroups).catch(() => {
      // 主題清單載不到不影響聊天，只是不能開新的分頁
    })
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  // 切到別的分頁時重新抓一次，順便把那個分頁的客服訊息標成已讀
  useEffect(() => {
    if (loadedRef.current && activeKey) load({ silent: true })
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeKey])

  // 網址帶進來的主題：補上名稱；如果已經結束（主題清單沒有、也沒有舊對話）就退回一般問題
  useEffect(() => {
    if (!groups || !loadedRef.current || !drafts.length) return
    const all = Object.values(groups).flat()
    let closedKey = null
    const next = drafts.flatMap(draft => {
      if (serverThreads.some(thread => thread.key === draft.key)) return []
      const item = all.find(entry => threadKeyOf(entry) === draft.key)
      if (!item) {
        closedKey = draft.key
        return []
      }
      return [draft.topic?.label ? draft : { ...draft, topic: { type: item.type, id: item.id, label: item.label } }]
    })
    if (closedKey) {
      setNotice('這個訂單／任務已經結束，對話已關閉；如有其他問題請在「一般問題」詢問')
      if (activeKeyRef.current === closedKey) setActiveKey(GENERAL_THREAD)
    }
    if (next.length !== drafts.length || next.some((draft, index) => draft !== drafts[index])) setDrafts(next)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [groups, serverThreads])

  const threads = [
    ...serverThreads,
    ...drafts.filter(draft => !serverThreads.some(thread => thread.key === draft.key)),
  ]
  const activeThread = threads.find(thread => thread.key === activeKey) || threads[0]
  const activeMessages = messages.filter(message => message.thread === activeThread.key)

  const selectThread = key => {
    setNotice('')
    setActiveKey(key)
  }

  const startThread = topic => {
    const key = threadKeyOf(topic)
    setDrafts(previous => (previous.some(draft => draft.key === key) ? previous : [...previous, { ...EMPTY_THREAD, key, topic }]))
    selectThread(key)
  }

  async function sendMessage(content) {
    const message = await send(content, activeThread.topic)
    setMessages(previous => [...previous, message])
    load({ silent: true })
    return message
  }

  return {
    threads, activeThread, activeMessages, groups, loading, loadError, notice,
    selectThread, startThread, sendMessage, reload: load,
  }
}
