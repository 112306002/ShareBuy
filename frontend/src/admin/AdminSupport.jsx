import React, { useEffect, useRef, useState } from 'react';
import { Headset, Info, Loader2, Search, Send, Store, Tag, User, ArrowLeft } from 'lucide-react';

import {
  getAdminSupportRooms,
  getAdminSupportMessages,
  sendAdminSupportMessage,
  markAdminSupportRead,
} from '../api/platform';
import { getErrorMessage } from '../errorMessage';
import usePolling, { CHAT_POLL_INTERVAL_MS, hasNewMessages } from '../usePolling';
import { GENERAL_THREAD, ThreadTabs, topicPayload } from '../supportTopics';
import SupportTopicPanel from './SupportTopicPanel';

function formatTime(value) {
  if (!value) return '';
  return new Date(value).toLocaleString('zh-TW', {
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
  });
}

export default function AdminSupport() {
  const adminId = localStorage.getItem('admin_id');

  const [participantType, setParticipantType] = useState('vendor');
  const [rooms, setRooms] = useState([]);
  const [roomsLoading, setRoomsLoading] = useState(true);
  const [roomsError, setRoomsError] = useState('');
  const [roomKeyword, setRoomKeyword] = useState('');

  const [selectedRoom, setSelectedRoom] = useState(null);
  const [messages, setMessages] = useState([]);
  // 對話分頁：一般問題＋每張訂單／每個任務／活動各一個；已結束的對方看不到，這裡唯讀
  const [threads, setThreads] = useState([]);
  const [activeKey, setActiveKey] = useState(GENERAL_THREAD);
  const [messagesLoading, setMessagesLoading] = useState(false);
  const [messageError, setMessageError] = useState('');

  const [input, setInput] = useState('');
  const [sending, setSending] = useState(false);
  // 右側的問題主題資料面板：客服點分頁的「查看資料」（任務／活動／訂單）時打開
  const [openTopic, setOpenTopic] = useState(null);

  useEffect(() => {
    loadRooms(participantType);
    setRoomKeyword('');
    setSelectedRoom(null);
    setMessages([]);
    setThreads([]);
    setOpenTopic(null);
  }, [participantType]);

  // 聊天室列表搜尋：比對對象名稱／編號、最新問題主題、最後一則訊息
  const normalizedRoomKeyword = roomKeyword.trim().toLowerCase();
  const shownRooms = normalizedRoomKeyword
    ? rooms.filter((room) =>
        [room.participant_name, room.participant_id, room.latest_topic?.label, room.last_message]
          .some((text) => String(text || '').toLowerCase().includes(normalizedRoomKeyword))
      )
    : rooms;

  const activeThread = threads.find((t) => t.key === activeKey) || threads[0] || { key: GENERAL_THREAD, topic: null, closed: false };
  const threadMessages = messages.filter((m) => m.thread === activeThread.key);
  const activeKeyRef = useRef(activeKey);
  activeKeyRef.current = activeKey;

  // 切分頁：那個分頁的訊息標已讀、資料面板跟著換
  async function selectThread(key) {
    setActiveKey(key);
    const thread = threads.find((t) => t.key === key);
    setOpenTopic((current) => (current && thread?.topic ? thread.topic : null));
    if (selectedRoom && thread?.unread_count > 0) {
      setThreads((previous) => previous.map((t) => (t.key === key ? { ...t, unread_count: 0 } : t)));
      await markAdminSupportRead(selectedRoom.room_id, key).catch(() => {});
      await loadRooms(participantType, { silent: true });
    }
  }

  // 背景輪詢比對新舊訊息時要讀最新的 state
  const messagesRef = useRef(messages);
  messagesRef.current = messages;
  const selectedRoomIdRef = useRef(null);
  selectedRoomIdRef.current = selectedRoom?.room_id ?? null;

  // 準即時同步：打開的聊天室定時抓新訊息，聊天室列表同步最後一則訊息與未讀數
  usePolling(async () => {
    if (selectedRoom) await refreshSelectedRoom(selectedRoom.room_id);
    await loadRooms(participantType, { silent: true });
  }, CHAT_POLL_INTERVAL_MS);

  // silent：背景輪詢用，不顯示載入中與錯誤
  async function loadRooms(type, { silent = false } = {}) {
    try {
      if (!silent) {
        setRoomsLoading(true);
        setRoomsError('');
      }

      const response = await getAdminSupportRooms(type);

      if (response.data?.success === false) {
        throw new Error(response.data.err || '聊天室列表載入失敗');
      }

      setRooms(response.data?.rooms || []);
    } catch (error) {
      if (silent) return;
      setRoomsError(
        getErrorMessage(error, '聊天室列表載入失敗')
      );
    } finally {
      if (!silent) setRoomsLoading(false);
    }
  }

  // 背景抓目前打開的聊天室有沒有新訊息；有的話更新畫面並標記已讀
  async function refreshSelectedRoom(roomId) {
    try {
      const response = await getAdminSupportMessages(roomId);
      if (response.data?.success === false) return;
      // 抓回來時使用者已經切到別的聊天室，就丟掉這次結果
      if (selectedRoomIdRef.current !== roomId) return;
      const nextMessages = response.data?.messages || [];
      const nextThreads = response.data?.threads || [];
      if (!hasNewMessages(messagesRef.current, nextMessages)) return;
      setMessages(nextMessages);
      // 正在看的分頁有新訊息就直接標已讀，其他分頁留著未讀數
      const key = activeKeyRef.current;
      if (nextThreads.some((t) => t.key === key && t.unread_count > 0)) {
        await markAdminSupportRead(roomId, key);
        setThreads(nextThreads.map((t) => (t.key === key ? { ...t, unread_count: 0 } : t)));
      } else {
        setThreads(nextThreads);
      }
    } catch {
      // 背景更新失敗就等下一輪
    }
  }

  async function openRoom(room) {
    setSelectedRoom(room);
    setMessageError('');
    setOpenTopic(null);

    try {
      setMessagesLoading(true);

      const response = await getAdminSupportMessages(room.room_id);

      if (response.data?.success === false) {
        throw new Error(response.data.err || '聊天室訊息載入失敗');
      }

      const nextThreads = response.data?.threads || [];
      setMessages(response.data?.messages || []);

      // 先打開有未讀的分頁，沒有的話打開最近有訊息的
      const byLatest = [...nextThreads].sort((a, b) => (b.last_message_at || '').localeCompare(a.last_message_at || ''));
      const first = byLatest.find((t) => t.unread_count > 0) || byLatest[0];
      const key = first?.key || GENERAL_THREAD;
      setActiveKey(key);

      if (first?.unread_count > 0) {
        await markAdminSupportRead(room.room_id, key);
        setThreads(nextThreads.map((t) => (t.key === key ? { ...t, unread_count: 0 } : t)));
        await loadRooms(participantType, { silent: true });
      } else {
        setThreads(nextThreads);
      }
    } catch (error) {
      setMessageError(
        getErrorMessage(error, '聊天室訊息載入失敗')
      );
    } finally {
      setMessagesLoading(false);
    }
  }

  async function handleSend() {
    const content = input.trim();
    if (!content || !selectedRoom || sending || !adminId) return;

    try {
      setSending(true);
      setMessageError('');

      const response = await sendAdminSupportMessage({
        room_id: selectedRoom.room_id,
        admin_id: adminId,
        content,
        // 回覆在目前這個分頁
        ...topicPayload(activeThread.topic),
      });

      if (response.data?.success === false) {
        throw new Error(response.data.err || '訊息送出失敗');
      }

      const message = response.data.message;
      setMessages((previous) => [...previous, message]);
      setThreads((previous) =>
        previous.map((t) => (t.key === message.thread ? { ...t, last_message: message.content, last_message_at: message.created_at } : t))
      );
      setInput('');

      setRooms((previous) =>
        previous.map((r) =>
          r.room_id === selectedRoom.room_id
            ? { ...r, last_message: message.content, last_message_time: message.created_at, last_sender_role: 'admin' }
            : r
        )
      );
    } catch (error) {
      setMessageError(
        getErrorMessage(error, '訊息送出失敗')
      );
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
    <div className="max-w-7xl mx-auto animate-in fade-in duration-500 pb-6 md:pb-10 h-full flex flex-col">
      
      <div className="mb-4 md:mb-6 shrink-0">
        <h2 className="text-2xl md:text-3xl font-display font-black text-ink">客服聊天室</h2>
        <p className="text-muted mt-1.5 md:mt-2 text-xs md:text-sm font-medium">
          即時回覆廠商、消費者與 KOC 的問題及需求。每張訂單、每個任務／活動各自一個分頁，結束後對方就看不到（這裡保留唯讀紀錄）。
        </p>
      </div>

      <div className="flex gap-4 md:gap-6 h-[75vh] md:h-[70vh]">
        
        {/* 分頁 + 聊天室列表 */}
        <div className={`w-full md:w-80 shrink-0 flex-col rounded-[1.5rem] md:rounded-[2rem] border border-edge bg-white shadow-sm overflow-hidden ${selectedRoom ? 'hidden md:flex' : 'flex'}`}>
          <div className="flex border-b border-edge shrink-0">
            <button
              type="button"
              onClick={() => setParticipantType('vendor')}
              className={`flex-1 flex items-center justify-center gap-1.5 sm:gap-2 py-3.5 text-xs sm:text-sm font-bold transition-colors ${
                participantType === 'vendor'
                  ? 'text-brand border-b-2 border-brand'
                  : 'text-muted hover:text-ink'
              }`}
            >
              <Store size={16} className="w-4 h-4 sm:w-[18px] sm:h-[18px]" />
              廠商端
            </button>
            <button
              type="button"
              onClick={() => setParticipantType('user')}
              className={`flex-1 flex items-center justify-center gap-1.5 sm:gap-2 py-3.5 text-xs sm:text-sm font-bold transition-colors ${
                participantType === 'user'
                  ? 'text-brand border-b-2 border-brand'
                  : 'text-muted hover:text-ink'
              }`}
            >
              <User size={16} className="w-4 h-4 sm:w-[18px] sm:h-[18px]" />
              消費者／KOC
            </button>
          </div>

          <div className="px-3 py-2.5 border-b border-edge shrink-0">
            <div className="relative">
              <Search size={14} className="absolute left-3 top-1/2 -translate-y-1/2 text-muted" />
              <input
                type="search"
                value={roomKeyword}
                onChange={(e) => setRoomKeyword(e.target.value)}
                placeholder={participantType === 'vendor' ? '搜尋廠商、主題或訊息' : '搜尋消費者／KOC、主題或訊息'}
                className="w-full pl-8 pr-3 py-2 bg-mist border border-edge rounded-lg text-xs outline-none focus:border-brand focus:bg-white transition-colors"
              />
            </div>
          </div>

          <div className="flex-1 overflow-y-auto custom-scrollbar">
            {roomsError && (
              <div className="m-4 bg-red-50 border border-red-200 rounded-xl px-4 py-3 text-xs font-bold text-red-600">
                {roomsError}
              </div>
            )}

            {roomsLoading ? (
              <div className="h-full flex flex-col items-center justify-center py-16">
                <Loader2 size={24} className="animate-spin text-brand" />
              </div>
            ) : shownRooms.length > 0 ? (
              shownRooms.map((room) => (
                <button
                  key={room.room_id}
                  type="button"
                  onClick={() => openRoom(room)}
                  className={`w-full text-left px-4 sm:px-5 py-3 sm:py-4 border-b border-cream transition-colors ${
                    selectedRoom?.room_id === room.room_id ? 'bg-brand-soft' : 'hover:bg-mist'
                  }`}
                >
                  <div className="flex items-center justify-between gap-2 mb-1">
                    <span className="text-sm font-bold text-ink truncate">
                      {room.participant_name || room.participant_id}
                      {room.participant_kind === 'koc' && (
                        <span className="ml-1.5 px-1.5 py-0.5 rounded-md bg-brand-soft text-[9px] font-bold text-brand align-middle">KOC</span>
                      )}
                    </span>
                    {room.unread_count > 0 && (
                      <span className="shrink-0 bg-brand text-white text-[9px] sm:text-[10px] w-4 h-4 sm:w-5 sm:h-5 flex items-center justify-center rounded-full font-bold">
                        {room.unread_count}
                      </span>
                    )}
                  </div>
                  {room.latest_topic && (
                    <div className="mb-1 inline-flex max-w-full items-center gap-1 rounded-md bg-brand-soft px-1.5 py-0.5 text-[10px] font-bold text-brand">
                      <Tag size={10} className="shrink-0" />
                      <span className="truncate">{room.latest_topic.label}</span>
                    </div>
                  )}
                  <div className="text-[11px] sm:text-xs text-muted truncate">
                    {room.last_message || '尚無訊息'}
                  </div>
                </button>
              ))
            ) : (
              <div className="flex flex-col items-center justify-center h-full py-16 text-muted">
                <Headset size={24} className="mb-2 text-edge" />
                <p className="text-xs sm:text-sm font-bold">
                  {normalizedRoomKeyword ? `找不到符合「${roomKeyword.trim()}」的聊天室` : '目前沒有聊天室'}
                </p>
              </div>
            )}
          </div>
        </div>

        {/* 聊天面板 */}
        <div className={`flex-1 flex-col rounded-[1.5rem] md:rounded-[2rem] border border-edge bg-white shadow-sm overflow-hidden ${!selectedRoom ? 'hidden md:flex' : 'flex'}`}>
          {!selectedRoom ? (
            <div className="h-full flex flex-col items-center justify-center text-muted">
              <Headset size={36} className="mb-3 text-edge" />
              <p className="text-sm font-bold">請從左側選擇一個聊天室</p>
            </div>
          ) : (
            <>
              {/* 聊天對象標題列 */}
              <div className="px-4 sm:px-6 py-3 sm:py-4 border-b border-edge shrink-0 bg-mist flex items-center gap-3">
                <button 
                  className="md:hidden p-1.5 -ml-1.5 text-muted hover:text-ink hover:bg-edge rounded-lg transition-colors"
                  onClick={() => setSelectedRoom(null)}
                >
                  <ArrowLeft size={20} />
                </button>
                <div className="flex-1 min-w-0">
                  <div className="text-sm font-bold text-ink">
                    {selectedRoom.participant_name || selectedRoom.participant_id}
                  </div>
                  <div className="text-[10px] sm:text-xs text-muted mt-0.5">
                    {participantType === 'vendor' ? '廠商' : selectedRoom.participant_kind === 'koc' ? 'KOC' : '消費者'}・{selectedRoom.participant_id}
                  </div>
                </div>
                {activeThread.topic && (
                  <button
                    type="button"
                    onClick={() => setOpenTopic(activeThread.topic)}
                    className="shrink-0 inline-flex items-center gap-1 rounded-full border border-brand/30 bg-brand-soft px-3 py-1.5 text-[11px] font-bold text-brand hover:border-brand"
                  >
                    <Info size={12} />查看資料
                  </button>
                )}
              </div>

              <ThreadTabs threads={threads} activeKey={activeThread.key} onSelect={selectThread} />

              {messageError && (
                <div className="mx-4 sm:mx-6 mt-3 sm:mt-4 bg-red-50 border border-red-200 rounded-xl px-4 py-3 text-xs font-bold text-red-600">
                  {messageError}
                </div>
              )}

              {/* 訊息顯示區塊 */}
              <div className="flex-1 overflow-y-auto px-4 sm:px-6 py-4 sm:py-5 space-y-3 sm:space-y-4 custom-scrollbar bg-white">
                {messagesLoading ? (
                  <div className="h-full flex flex-col items-center justify-center">
                    <Loader2 size={24} className="animate-spin text-brand" />
                  </div>
                ) : threadMessages.length > 0 ? (
                  threadMessages.map((message) => {
                    const isMine = message.sender_role === 'admin';

                    return (
                      <div key={message.message_id} className={`flex ${isMine ? 'justify-end' : 'justify-start'}`}>
                        <div
                          className={`max-w-[85%] sm:max-w-[75%] md:max-w-md px-3.5 sm:px-4 py-2.5 rounded-2xl text-[13px] sm:text-sm leading-relaxed whitespace-pre-wrap break-words ${
                            isMine
                              ? 'bg-brand text-white rounded-br-sm shadow-md'
                              : 'bg-mist border border-edge text-ink rounded-bl-sm'
                          }`}
                        >
                          {message.content}
                          <div className={`text-[9px] sm:text-[10px] mt-1.5 ${isMine ? 'text-white/50 text-right' : 'text-muted'}`}>
                            {formatTime(message.created_at)}
                          </div>
                        </div>
                      </div>
                    );
                  })
                ) : (
                  <div className="flex flex-col items-center justify-center h-full py-16 text-muted">
                    <p className="text-xs sm:text-sm font-bold">尚無對話紀錄</p>
                  </div>
                )}
              </div>

              {/* 訊息輸入區塊 */}
              <div className="bg-white border-t border-edge px-4 sm:px-6 py-3 sm:py-4 shrink-0">
                {activeThread.closed ? (
                  <div className="flex items-center justify-center gap-1.5 py-2 text-xs font-bold text-muted">
                    <Tag size={12} />這個訂單／任務已經結束，對方看不到這個對話，紀錄僅供查閱
                  </div>
                ) : (
                <div className="flex items-center gap-2 sm:gap-3">
                  <textarea
                    rows={1}
                    value={input}
                    onChange={(event) => setInput(event.target.value)}
                    onKeyDown={handleKeyDown}
                    disabled={sending}
                    placeholder="輸入訊息…（Enter 送出，Shift + Enter 換行）"
                    className="flex-1 max-h-24 sm:max-h-32 resize-none bg-mist border border-edge rounded-xl px-3 sm:px-4 py-2.5 sm:py-3 text-xs sm:text-sm text-ink placeholder:text-muted/60 outline-none focus:ring-4 focus:ring-brand/10 focus:border-brand transition-all disabled:opacity-60 custom-scrollbar"
                  />

                  <button
                    type="button"
                    onClick={handleSend}
                    disabled={!input.trim() || sending}
                    className="bg-brand text-white p-2.5 sm:p-3 rounded-xl hover:bg-brand-dark transition-colors disabled:opacity-40 disabled:cursor-not-allowed shrink-0 shadow-sm"
                  >
                    {sending ? <Loader2 size={16} className="animate-spin sm:w-4 sm:h-4" /> : <Send size={16} className="sm:w-4 sm:h-4" />}
                  </button>
                </div>
                )}
              </div>
            </>
          )}
        </div>

        {/* 問題主題資料：電腦版在右側，手機版蓋在聊天面板上 */}
        {selectedRoom && openTopic && (
          <div className="fixed inset-0 z-40 bg-white md:static md:z-auto md:w-80 md:shrink-0 md:rounded-[2rem] md:border md:border-edge md:shadow-sm overflow-hidden">
            <SupportTopicPanel roomId={selectedRoom.room_id} topic={openTopic} onClose={() => setOpenTopic(null)} />
          </div>
        )}
      </div>
    </div>
  );
}