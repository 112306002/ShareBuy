// 客服聊天的「問題主題」共用元件：訊息可以標記在問哪個任務／活動／訂單
// （後端見 backend/api/support_topics.py）。消費者／KOC、廠商、平台客服三個聊天畫面共用。
import React from 'react'
import { ChevronRight, Tag, X } from 'lucide-react'

const GROUP_LABELS = { missions: '任務', campaigns: '活動', orders: '訂單' }

export const topicKey = topic => (topic ? `${topic.type}:${topic.id}` : '')

// 把訊息排成畫面要顯示的樣子：主題換了的地方插入一條分隔線。
// 客服的訊息不帶主題，延續前面的對話，不會打斷。
export function withTopicSeparators(messages) {
  const rows = []
  let current = ''
  for (const message of messages) {
    const key = topicKey(message.topic)
    if (key && key !== current) {
      rows.push({ kind: 'topic', key: `topic-${message.message_id}`, topic: message.topic })
      current = key
    }
    rows.push({ kind: 'message', key: message.message_id, message })
  }
  return rows
}

export function TopicSeparator({ topic, onClick }) {
  const content = (
    <>
      <Tag size={11} className="shrink-0" />
      <span className="truncate">關於{topic.label}</span>
      {onClick && <ChevronRight size={12} className="shrink-0" />}
    </>
  )
  return (
    <div className="flex items-center gap-2 py-1">
      <div className="h-px flex-1 bg-edge" />
      {onClick ? (
        <button
          type="button"
          onClick={onClick}
          className="inline-flex max-w-[80%] items-center gap-1 rounded-full border border-brand/30 bg-brand-soft px-3 py-1 text-[11px] font-bold text-brand hover:border-brand"
          title="查看詳細資料"
        >
          {content}
        </button>
      ) : (
        <span className="inline-flex max-w-[80%] items-center gap-1 rounded-full bg-mist px-3 py-1 text-[11px] font-bold text-muted">
          {content}
        </span>
      )}
      <div className="h-px flex-1 bg-edge" />
    </div>
  )
}

// 輸入框上方的主題選擇：groups 是後端 topics API 回傳的 {missions, campaigns, orders}
export function TopicPicker({ groups, value, onChange }) {
  const options = Object.entries(groups || {})
    .filter(([, items]) => Array.isArray(items) && items.length)
  if (!options.length && !value) return null

  const all = options.flatMap(([, items]) => items)
  const selected = value && (all.find(item => topicKey(item) === topicKey(value)) || value)

  return (
    <div className="mb-2 flex flex-wrap items-center gap-2">
      <span className="inline-flex items-center gap-1 text-[11px] font-bold text-muted">
        <Tag size={12} />問題主題
      </span>
      {selected ? (
        <span className="inline-flex max-w-full items-center gap-1 rounded-full bg-brand-soft px-3 py-1 text-[11px] font-bold text-brand">
          <span className="truncate">正在詢問：{selected.label}</span>
          <button type="button" onClick={() => onChange(null)} className="shrink-0 hover:text-ink" aria-label="不指定主題">
            <X size={12} />
          </button>
        </span>
      ) : (
        <span className="text-[11px] text-muted">一般問題</span>
      )}
      {options.length > 0 && (
        <select
          value=""
          onChange={event => {
            const item = all.find(entry => topicKey(entry) === event.target.value)
            if (item) onChange({ type: item.type, id: item.id, label: item.label })
          }}
          className="max-w-[60%] rounded-full border border-edge bg-white px-3 py-1 text-[11px] font-bold text-ink outline-none focus:border-brand"
        >
          <option value="">{selected ? '改問其他…' : '選擇任務／訂單…'}</option>
          {options.map(([group, items]) => (
            <optgroup key={group} label={GROUP_LABELS[group] || group}>
              {items.map(item => (
                <option key={topicKey(item)} value={topicKey(item)}>
                  {item.label}{item.sub ? `（${item.sub}）` : ''}
                </option>
              ))}
            </optgroup>
          ))}
        </select>
      )}
    </div>
  )
}

// 網址帶的預設主題：?topic_type=mission&topic_id=12（從任務頁、訂單頁點「詢問客服」）
export function topicFromSearch(searchParams) {
  const type = searchParams.get('topic_type')
  const id = searchParams.get('topic_id')
  return type && id ? { type, id, label: '' } : null
}

export const topicPayload = topic => (topic ? { topic_type: topic.type, topic_id: topic.id } : {})
