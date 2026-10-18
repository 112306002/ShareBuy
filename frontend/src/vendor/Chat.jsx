import { useSearchParams } from 'react-router-dom'

import {
  getVendorInquiryList,
  getVendorInquiryMessages,
  sendVendorInquiryMessage
} from '../api/vendor'

import ConversationPanel from './ConversationPanel'

// ─── 廠商聊天室：顧客訊息 ─────────────────────
// 每位顧客一個對話，商品詢問和訂單訊息都在裡面（訊息上會標出是哪個商品、哪張訂單）。
// 以前還有「KOC 任務」分頁（廠商跟 KOC 針對任務的聊天室），已經拿掉：
// KOC 對任務有疑問改找平台客服，廠商對任務或活動有疑問也一樣找客服（客服聊天可以標記是哪個任務）。
// 網址參數：?room= 直接打開某個對話（站內通知點進來時使用）

const throwIfFailed = (response, fallback) => {
  if (response.data?.success === false) throw new Error(response.data.err || fallback)
  return response.data
}

export default function Chat() {
  const vendorId = localStorage.getItem('vendor_id')
  const [searchParams] = useSearchParams()

  return (
    <div className="flex flex-col h-[calc(100vh-100px)] sm:h-[calc(100vh-65px)] bg-white">
      <div className="flex-1 min-h-0">
        <ConversationPanel
          key="inquiry"
          initialKey={searchParams.get('room')}
          searchPlaceholder="搜尋消費者或訊息…"
          emptyListText="目前沒有顧客訊息"
          emptyListHint="顧客從您的商店頁、商品頁或訂單頁傳訊息給您時，會出現在這裡"
          fetchList={async () => {
            const data = throwIfFailed(await getVendorInquiryList(vendorId), '顧客訊息載入失敗')
            return (data.rooms || []).map(r => ({
              key: String(r.room_id),
              title: r.user_name || '消費者',
              lastMessage: r.last_message,
              lastMessageAt: r.last_message_at,
              unreadCount: r.unread_count,
            }))
          }}
          fetchMessages={async conv => {
            const data = throwIfFailed(await getVendorInquiryMessages(vendorId, conv.key), '訊息載入失敗')
            return data.messages || []
          }}
          sendMessage={async (conv, content) => {
            const data = throwIfFailed(
              await sendVendorInquiryMessage({ vendor_id: vendorId, room_id: conv.key, content }),
              '訊息傳送失敗'
            )
            return data.message
          }}
        />
      </div>
    </div>
  )
}
