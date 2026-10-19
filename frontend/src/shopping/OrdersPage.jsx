import { API_BASE_URL } from '../config';
import React, { useMemo, useState, useEffect } from "react";
import usePolling, { ORDER_SYNC_INTERVAL_MS } from "../usePolling";
import { MessageCircle, ShoppingBag, ClipboardCheck, PackageSearch, Truck, CheckCircle2, XCircle } from "lucide-react";

function formatNTD(amount) {
  const value = Number(amount);
  return `NT$${Number.isFinite(value) ? Math.round(value).toLocaleString("zh-TW") : "0"}`;
}

function IconClock(props) {
  return (
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" {...props}>
      <circle cx="12" cy="12" r="10" />
      <polyline points="12 6 12 12 16 14" />
    </svg>
  );
}
function IconCalendar(props) {
  return (
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" {...props}>
      <rect x="3" y="4" width="18" height="18" rx="2" />
      <line x1="16" y1="2" x2="16" y2="6" />
      <line x1="8" y1="2" x2="8" y2="6" />
      <line x1="3" y1="10" x2="21" y2="10" />
    </svg>
  );
}
function IconChevronDown(props) {
  return (
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" {...props}>
      <path d="M6 9l6 6 6-6" />
    </svg>
  );
}

function StatusBadge({ status }) {
  const map = {
    complete: { text: "訂單已完成", className: "bg-[#E8F5E8] text-[#4A9B4A]" },
    cancelled: { text: "已取消", className: "bg-[#F5EAE8] text-brand" },
    shipping: { text: "運送中", className: "bg-[#E8EEF5] text-[#4A6A9B]" },
    requested: { text: "退貨審核中", className: "bg-[#FFF8E7] text-[#9A6700]" },
    approved: { text: "已同意退貨", className: "bg-[#FFF8E7] text-[#9A6700]" },
    rejected: { text: "退貨被拒絕", className: "bg-[#F5EAE8] text-brand" },
    disputed: { text: "爭議處理中", className: "bg-brand-soft text-brand" },
    returning: { text: "退貨中", className: "bg-[#E8EEF5] text-[#4A6A9B]" },
    received: { text: "廠商已收貨", className: "bg-[#E8EEF5] text-[#4A6A9B]" },
    refunding: { text: "退款處理中", className: "bg-[#FFF8E7] text-[#9A6700]" },
    refunded: { text: "已退款", className: "bg-[#E8F5E8] text-[#4A9B4A]" },
  };
  const s = map[status] || { text: "狀態未知", className: "bg-cream text-muted" };
  return (
    <span className={`rounded-full px-3 py-1 font-mono text-[10px] md:text-[11px] tracking-[0.07em] font-bold ${s.className}`}>
      {s.text}
    </span>
  );
}

function OrderCard({ vendorName, items = [], totalAmount, onTrack, onChat, shippingStatus, orderStatus }) {
  return (
    <div className="cursor-pointer flex flex-col gap-4 md:gap-5 rounded-2xl md:rounded-[1.5rem] border border-edge bg-white p-5 md:p-6 transition-all hover:-translate-y-[2px] hover:border-gold hover:shadow-[0_8px_28px_rgba(26,26,24,0.06)]">
      <div className="flex items-center justify-between">
        <span className="text-sm font-bold text-ink tracking-wide">{vendorName || "賣家"}</span>
        <button
          type="button"
          onClick={(e) => {
            e.stopPropagation();
            onChat?.();
          }}
          title="與賣家聯絡"
          className="flex items-center gap-1.5 rounded-full border border-edge bg-white px-3 py-1.5 text-xs font-bold text-muted transition-colors hover:border-brand hover:text-brand"
        >
          <MessageCircle size={14} />
          聯絡賣家
        </button>
      </div>

      {shippingStatus === "delivered" && orderStatus !== "completed" && (
        <div className="rounded-xl bg-[#FFF8E7] px-4 py-3 text-[11px] md:text-xs font-bold text-[#9A6700]">
          商品已送達，完成訂單後即可解鎖對應商品的代言任務
        </div>
      )}

      <div className="flex items-center gap-3 border-t border-edge pt-4 md:pt-5">
        <div className="flex flex-col gap-3 flex-1 min-w-0">
          {items.map((it, idx) => (
            <div key={idx} className="flex items-center gap-3">
              <div className="h-12 w-12 shrink-0 overflow-hidden rounded-xl border border-edge bg-cream">
                {it.image && (
                  <img src={it.image} alt={it.name} className="h-full w-full object-cover" />
                )}
              </div>
              <span className="text-sm font-bold text-ink line-clamp-2 leading-snug">{it.name}</span>
            </div>
          ))}
        </div>
        {totalAmount != null && (
          <div className="shrink-0 text-right">
            <div className="text-[10px] font-bold text-muted mb-0.5">總金額</div>
            <div className="text-base font-black text-ink whitespace-nowrap">{formatNTD(totalAmount)}</div>
          </div>
        )}
      </div>

      <div className="flex justify-end border-t border-edge pt-4 md:pt-5 mt-2 md:mt-0">
        <button
          type="button"
          onClick={(e) => {
            e.stopPropagation();
            onTrack?.();
          }}
          className="w-full md:w-auto whitespace-nowrap rounded-xl md:rounded-full bg-brand px-6 py-3 md:py-3 text-xs md:text-sm font-bold text-white transition-colors hover:bg-brand-dark shadow-sm"
        >
          追蹤訂單
        </button>
      </div>
    </div>
  );
}

function HistoryCard({ order, onOpenDetail }) {
  const [moreOpen, setMoreOpen] = useState(Boolean(order.moreDefaultOpen));
  const [detailOpen, setDetailOpen] = useState(false);

  const shownItems = moreOpen ? order.items : order.items.slice(0, 2);
  const extraCount = Math.max(0, order.items.length - 2);

  return (
    <div className="rounded-2xl md:rounded-[1.5rem] border border-edge bg-white p-5 md:p-6 transition-shadow hover:shadow-[0_8px_28px_rgba(26,26,24,0.04)]">
      <div className="mb-4 flex flex-col md:flex-row md:items-center justify-between gap-2 md:gap-0">
        <span className="text-sm font-bold text-ink tracking-wide">
          {order.vendorName || order.title || "廠商"}
        </span>
        <div className="self-start md:self-auto">
          {order.status && <StatusBadge status={order.status} />}
        </div>
      </div>

      <div className="mb-5 md:mb-6 flex flex-wrap items-center gap-4 md:gap-5 text-xs md:text-sm font-medium text-muted">
        <div className="flex items-center gap-1.5 md:gap-2">
          <IconCalendar className="h-3.5 w-3.5 md:h-4 md:w-4" />
          {order.date}
        </div>
        <div className="flex items-center gap-1.5 md:gap-2">
          <IconClock className="h-3.5 w-3.5 md:h-4 md:w-4" />
          {order.time}
        </div>
      </div>

      {/* items */}
      <div className="mb-5 md:mb-6">
        {shownItems.map((it, idx) => (
          <div
            key={`${it.name}-${idx}`}
            className={`flex items-center gap-3 md:gap-4 py-2.5 md:py-3 ${idx !== shownItems.length - 1 ? "border-b border-edge" : ""}`}
          >
            <span className="min-w-6 text-center font-mono text-xs md:text-sm font-bold text-ink bg-cream rounded-md py-1">
              {it.qty}
            </span>
            <span className="text-xs md:text-sm font-bold text-ink line-clamp-1">{it.name}</span>
          </div>
        ))}
      </div>

      {/* more toggle */}
      {extraCount > 0 && (
        <button
          type="button"
          onClick={() => setMoreOpen((v) => !v)}
          className="mb-5 md:mb-6 flex w-full items-center justify-between border-t border-edge pt-4 text-xs md:text-sm font-bold text-muted transition-colors hover:text-brand"
        >
          <span>{extraCount} 更多項目</span>
          <IconChevronDown
            className={`h-4 w-4 transition-transform duration-200 ${moreOpen ? "rotate-180" : ""}`}
          />
        </button>
      )}

      {/* actions */}
      <div className="flex flex-col sm:flex-row gap-3 md:gap-4">
        <button
          type="button"
          onClick={() => {
            onOpenDetail?.(order.id);
            setDetailOpen((v) => !v);
          }}
          className="w-full md:w-auto rounded-xl md:rounded-full bg-brand px-6 py-3 text-xs md:text-sm font-bold text-white transition-colors hover:bg-brand-dark shadow-sm"
        >
          {detailOpen ? "收起細節" : "訂單細節"}
        </button>

        <button
          type="button"
          className="w-full md:w-auto rounded-xl md:rounded-full border border-edge bg-white px-6 py-3 text-xs md:text-sm font-bold text-muted transition-all hover:border-ink hover:text-ink"
        >
          幫助
        </button>
      </div>

      {/* expandable detail panel */}
      {order.detail && (
        <div className={`mt-5 md:mt-6 border-t border-edge pt-5 md:pt-6 ${detailOpen ? "block" : "hidden"}`}>
          <div className="grid grid-cols-1 gap-5 sm:gap-6 md:grid-cols-2 bg-mist p-5 md:p-6 rounded-2xl">
            <div>
              <div className="mb-1.5 md:mb-2 text-[10px] md:text-xs font-bold uppercase tracking-wider text-muted">送貨地址</div>
              <p className="text-xs md:text-sm font-bold text-ink leading-relaxed">{order.detail.address}</p>
            </div>
            <div>
              <div className="mb-1.5 md:mb-2 text-[10px] md:text-xs font-bold uppercase tracking-wider text-muted">付款方式</div>
              <p className="text-xs md:text-sm font-bold text-ink leading-relaxed">{order.detail.payment}</p>
            </div>
            <div>
              <div className="mb-1.5 md:mb-2 text-[10px] md:text-xs font-bold uppercase tracking-wider text-muted">訂單金額</div>
              <p className="text-xs md:text-sm font-bold text-brand leading-relaxed">{order.detail.amount}</p>
            </div>
            <div>
              <div className="mb-1.5 md:mb-2 text-[10px] md:text-xs font-bold uppercase tracking-wider text-muted">
                {order.detail.reason ? "取消原因" : "配送方式"}
              </div>
              <p className="text-xs md:text-sm font-bold text-ink leading-relaxed">
                {order.detail.reason || order.detail.shipping}
              </p>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

export default function OrdersPage({
  onTrackOrder,
  onOpenOrderDetail,
  onOpenChat,
}) {
  const [orders, setOrders] = useState([]);
  const [loading, setLoading] = useState(true);
  const [returnByOrder, setReturnByOrder] = useState({});
  const [activeCategory, setActiveCategory] = useState("established");

  const userId = localStorage.getItem("userId");

  // 已完成／已取消不像其他分類單純顯示總筆數，而是「有新的才顯示角標」：
  // 用 localStorage 記住看過的訂單 id（依使用者區分），點進該分類就把
  // 目前看到的全部記為已讀，角標會消失，之後只有新出現的訂單才會再冒出來。
  const seenStorageKey = (category) => `orders_seen_${category}_${userId || "guest"}`;
  const readSeenIds = (category) => {
    try {
      const raw = localStorage.getItem(seenStorageKey(category));
      return raw ? new Set(JSON.parse(raw)) : new Set();
    } catch {
      return new Set();
    }
  };
  const [seenIds, setSeenIds] = useState(() => ({
    completed: readSeenIds("completed"),
    cancelled: readSeenIds("cancelled"),
  }));

  const markCategorySeen = (category, ids) => {
    setSeenIds((prev) => {
      const merged = new Set(prev[category]);
      ids.forEach((id) => merged.add(id));
      try {
        localStorage.setItem(seenStorageKey(category), JSON.stringify([...merged]));
      } catch {
        // localStorage 寫入失敗（例如無痕模式）不影響當前畫面顯示，忽略即可
      }
      return { ...prev, [category]: merged };
    });
  };

  // 背景同步也用這支（不顯示載入中），廠商出貨、綠界回報送達後不用重新整理
  const fetchOrders = async () => {
      try {
        // 訂單與退貨狀態同時抓，不要等訂單回來才抓退貨狀態
        const returnsPromise = fetch(
          `${API_BASE_URL}/api/consumer/order/return/list?User_id=${userId}`
        )
          .then((returnRes) => returnRes.json())
          .catch((returnErr) => {
            console.error("退貨退款狀態載入失敗", returnErr);
            return null;
          });
        const res = await fetch(
          `${API_BASE_URL}/api/consumer/order/view?User_id=${userId}`
        );
        const data = await res.json();
        if (Array.isArray(data)) {
          setOrders(data);

          const returnData = await returnsPromise;
          if (Array.isArray(returnData)) {
            const map = {};
            returnData.forEach((item) => {
              if (!map[item.order_id]) map[item.order_id] = item;
            });
            setReturnByOrder(map);
          }
        }
      } catch (err) {
        console.error("訂單載入失敗", err);
      } finally {
        setLoading(false);
      }
    };

  useEffect(() => {
    if (userId) fetchOrders();
    else setLoading(false);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [userId]);

  usePolling(fetchOrders, ORDER_SYNC_INTERVAL_MS, Boolean(userId));

  const toActiveItem = (o) => ({
    id: o.Order_id,
    vendorId: o.vendor_id,
    vendorName: o.vendor_name,
    shippingStatus: o.shipping_status,
    orderStatus: o.order_status,
    totalAmount: o.total_amount,
    items: (o.items || []).map((item) => ({
      name: `${item.product_name || `商品 ${item.Product_id}`}${item.option_name ? `（${item.option_name}）` : ''}`,
      image: item.image_url,
    })),
  });

  const toHistoryItem = (o) => ({
    id: o.Order_id,
    vendorName: o.vendor_name,
    status:
      returnByOrder[o.Order_id]?.status ||
      (o.payment_status === "refunded"
        ? "refunded"
        : o.order_status === "completed"
          ? "complete"
          : "cancelled"),
    date: new Date(o.created_at).toLocaleDateString("zh-TW"),
    time: new Date(o.created_at).toLocaleTimeString("zh-TW"),
    items: (o.items || []).map(item => ({
      qty: item.quantity,
      name: `${item.product_name || `商品 ${item.Product_id}`}${item.option_name ? `（${item.option_name}）` : ''}`,
    })),
    detail: {
      address: o.Address_id || "未填寫",
      payment: o.payment_status,
      amount: formatNTD(o.total_amount),
      shipping: o.shipping_status,
    },
  });

  const hasReturn = (o) => Boolean(returnByOrder[o.Order_id]);

  // 訂單依狀態分成五類：已成立（尚未備貨）、備貨中、已出貨（含已送達但還沒
  // 按確認收貨）、已完成（消費者已確認收貨，且沒有退貨/退款）、已取消
  // （含取消、已退款、退貨流程進行中，細節仍靠卡片上的 StatusBadge 顯示）。
  const establishedOrders = orders.filter(
    (o) => o.order_status === "pending" && o.shipping_status === "unshipped"
  ).map(toActiveItem);

  const preparingOrders = orders.filter(
    (o) => o.order_status === "pending" && o.shipping_status === "preparing"
  ).map(toActiveItem);

  const shippedOrders = orders.filter(
    (o) =>
      o.order_status === "pending" &&
      (o.shipping_status === "shipped" || o.shipping_status === "delivered")
  ).map(toActiveItem);

  const completedOrders = orders.filter(
    (o) => o.order_status === "completed" && o.payment_status !== "refunded" && !hasReturn(o)
  ).map(toHistoryItem);

  const cancelledOrders = orders.filter(
    (o) => o.order_status === "cancelled" || o.payment_status === "refunded" || hasReturn(o)
  ).map(toHistoryItem);

  const newCompletedCount = completedOrders.filter((o) => !seenIds.completed.has(o.id)).length;
  const newCancelledCount = cancelledOrders.filter((o) => !seenIds.cancelled.has(o.id)).length;

  const ORDER_CATEGORIES = [
    { key: "established", label: "已成立", icon: ClipboardCheck, list: establishedOrders, type: "active", badgeCount: establishedOrders.length },
    { key: "preparing", label: "備貨中", icon: PackageSearch, list: preparingOrders, type: "active", badgeCount: preparingOrders.length },
    { key: "shipped", label: "已出貨", icon: Truck, list: shippedOrders, type: "active", badgeCount: shippedOrders.length },
    { key: "completed", label: "已完成", icon: CheckCircle2, list: completedOrders, type: "history", badgeCount: newCompletedCount },
    { key: "cancelled", label: "已取消", icon: XCircle, list: cancelledOrders, type: "history", badgeCount: newCancelledCount },
  ];

  const handleSelectCategory = (category) => {
    setActiveCategory(category.key);
    if (category.key === "completed" || category.key === "cancelled") {
      markCategorySeen(category.key, category.list.map((o) => o.id));
    }
  };

  if (loading) {
    return (
      <div className="max-w-5xl animate-in fade-in duration-500 space-y-12 p-4 md:p-0 mx-auto">
        <div className="py-20 text-center text-muted font-bold">訂單載入中...</div>
      </div>
    );
  }

  // 判斷是否完全沒有訂單紀錄
  const hasNoOrdersAtAll = ORDER_CATEGORIES.every((c) => c.list.length === 0);
  const activeCategoryData = ORDER_CATEGORIES.find((c) => c.key === activeCategory) || ORDER_CATEGORIES[0];

  return (
    <div className="max-w-5xl animate-in fade-in duration-500 p-4 md:p-0 mx-auto pb-12">

      <h2 className="text-2xl md:text-[28px] font-display font-bold mb-6 md:mb-10 text-ink">
        我的訂單
      </h2>

      {/* 當完全沒有資料時顯示的空狀態 */}
      {hasNoOrdersAtAll ? (
        <div className="bg-white rounded-2xl md:rounded-[2rem] border border-edge p-8 md:p-16 flex flex-col items-center justify-center text-center shadow-sm">
          <div className="w-16 h-16 md:w-20 md:h-20 bg-mist rounded-full flex items-center justify-center mb-4 md:mb-6 text-muted">
            <ShoppingBag size={32} className="md:w-10 md:h-10" />
          </div>
          <h2 className="text-xl md:text-2xl font-display font-bold text-ink mb-2">目前沒有訂單紀錄</h2>
          <p className="text-sm text-muted font-medium mb-6 md:mb-8">
            您還沒有在 ShareBuy 購買過任何商品<br className="hidden md:block"/>歡迎前往購物頁面探索！
          </p>
          <a
            href="/shop"
            className="bg-brand text-white px-8 py-3.5 md:py-4 rounded-xl md:rounded-2xl text-sm font-bold hover:bg-brand-dark transition-all shadow-md active:scale-95"
          >
            前往購物頁面
          </a>
        </div>
      ) : (
        <div>
          {/* 分類圖示列：點選才會展開對應的訂單清單 */}
          <div className="bg-white p-1.5 md:p-2 rounded-2xl shadow-sm border border-edge mb-6 md:mb-8 flex justify-start md:justify-between overflow-x-auto hide-scrollbar gap-1 md:gap-0">
            {ORDER_CATEGORIES.map((category) => {
              const Icon = category.icon;
              const isActive = activeCategory === category.key;
              return (
                <button
                  key={category.key}
                  onClick={() => handleSelectCategory(category)}
                  className={`flex-shrink-0 min-w-[90px] md:flex-1 md:min-w-[120px] flex flex-col items-center justify-center py-3 md:py-4 rounded-xl transition-all relative ${isActive ? 'bg-brand-soft/50 border border-brand/10' : 'hover:bg-mist border border-transparent'}`}
                >
                  {category.badgeCount > 0 && (
                    <span className="absolute top-2 right-3 md:top-3 md:right-6 w-4 h-4 md:w-5 md:h-5 bg-brand text-white text-[9px] md:text-[10px] font-black rounded-full flex items-center justify-center shadow-sm">
                      {category.badgeCount}
                    </span>
                  )}
                  <Icon size={18} className={`mb-1.5 md:mb-2 md:w-5 md:h-5 ${isActive ? 'text-brand' : 'text-muted'}`} />
                  <span className={`text-xs md:text-sm font-bold ${isActive ? 'text-ink' : 'text-muted'}`}>{category.label}</span>
                </button>
              );
            })}
          </div>

          {/* 目前選取分類的訂單清單 */}
          {activeCategoryData.list.length === 0 ? (
            <div className="bg-white rounded-2xl md:rounded-[2rem] border border-edge border-dashed p-10 md:p-16 text-center text-sm md:text-base font-bold text-muted">
              目前沒有「{activeCategoryData.label}」的訂單
            </div>
          ) : activeCategoryData.type === "active" ? (
            <div className="grid grid-cols-1 gap-4 md:gap-6 md:grid-cols-2">
              {activeCategoryData.list.map((o) => (
                <OrderCard
                  key={o.id}
                  vendorName={o.vendorName}
                  items={o.items}
                  totalAmount={o.totalAmount}
                  shippingStatus={o.shippingStatus}
                  orderStatus={o.orderStatus}
                  onTrack={() => onTrackOrder?.(o.id)}
                  onChat={() => onOpenChat?.(o.id)}
                />
              ))}
            </div>
          ) : (
            <div className="flex flex-col gap-4 md:gap-6">
              {activeCategoryData.list.map((order) => (
                <HistoryCard
                  key={order.id}
                  order={order}
                  onOpenDetail={(orderId) => onOpenOrderDetail?.(orderId)}
                />
              ))}
            </div>
          )}
        </div>
      )}

    </div>
  );
}