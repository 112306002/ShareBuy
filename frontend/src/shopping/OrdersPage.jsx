import { API_BASE_URL } from '../config';
import React, { useMemo, useState, useEffect } from "react";
import usePolling, { ORDER_SYNC_INTERVAL_MS } from "../usePolling";
import { MessageCircle, ShoppingBag, ClipboardCheck, PackageSearch, Truck, CheckCircle2, XCircle, LayoutGrid, List, Search, X } from "lucide-react";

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

function StatusBadge({ status }) {
  const map = {
    established: { text: "已成立", className: "bg-cream text-ink" },
    preparing: { text: "備貨中", className: "bg-[#FFF8E7] text-[#9A6700]" },
    delivered: { text: "已送達", className: "bg-[#E8EEF5] text-[#4A6A9B]" },
    complete: { text: "訂單已完成", className: "bg-[#E8F5E8] text-[#4A9B4A]" },
    cancelled: { text: "已取消", className: "bg-[#F5EAE8] text-brand" },
    shipping: { text: "運送中", className: "bg-[#E8EEF5] text-[#4A6A9B]" },
    requested: { text: "退貨申請處理中", className: "bg-[#FFF8E7] text-[#9A6700]" },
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

// 圖卡和條列共用的小元件：每張訂單都顯示一樣的資訊（廠商、狀態、下單時間、商品、金額），
// 只是排版不同。「查看訂單」跟「追蹤訂單」以前分兩個按鈕，其實都是進訂單詳情頁，合併成一個。
function OrderDate({ order }) {
  return (
    <div className="flex flex-wrap items-center gap-3 text-xs font-medium text-muted">
      <span className="flex items-center gap-1.5">
        <IconCalendar className="h-3.5 w-3.5" />
        {order.date}
      </span>
      <span className="flex items-center gap-1.5">
        <IconClock className="h-3.5 w-3.5" />
        {order.time}
      </span>
    </div>
  );
}

function ItemThumb({ item, className = "h-12 w-12" }) {
  return (
    <div className={`${className} shrink-0 overflow-hidden rounded-xl border border-edge bg-cream`}>
      {item?.image && <img src={item.image} alt={item.name} className="h-full w-full object-cover" />}
    </div>
  );
}

function DeliveredHint({ order }) {
  if (order.shippingStatus !== "delivered" || order.orderStatus === "completed") return null;
  return (
    <div className="rounded-xl bg-[#FFF8E7] px-4 py-3 text-[11px] md:text-xs font-bold text-[#9A6700]">
      商品已送達，完成訂單後即可解鎖對應商品的代言任務
    </div>
  );
}

function OrderActions({ onOpen, onChat, compact = false }) {
  const size = compact ? "px-4 py-2 text-xs" : "px-6 py-3 text-xs md:text-sm";
  return (
    <div className="flex gap-2 md:gap-3">
      <button
        type="button"
        onClick={(e) => {
          e.stopPropagation();
          onChat?.();
        }}
        title="與賣家聯絡"
        className={`flex flex-1 md:flex-none items-center justify-center gap-1.5 whitespace-nowrap rounded-xl md:rounded-full border border-edge bg-white font-bold text-muted transition-colors hover:border-brand hover:text-brand ${size}`}
      >
        <MessageCircle size={14} />
        聯絡賣家
      </button>
      <button
        type="button"
        onClick={(e) => {
          e.stopPropagation();
          onOpen?.();
        }}
        className={`flex-1 md:flex-none whitespace-nowrap rounded-xl md:rounded-full bg-brand font-bold text-white shadow-sm transition-colors hover:bg-brand-dark ${size}`}
      >
        查看訂單
      </button>
    </div>
  );
}

function OrderGridCard({ order, onOpen, onChat }) {
  const shownItems = order.items.slice(0, 3);
  const extraCount = order.items.length - shownItems.length;
  return (
    <div
      onClick={onOpen}
      className="cursor-pointer flex flex-col gap-4 rounded-2xl md:rounded-[1.5rem] border border-edge bg-white p-5 md:p-6 transition-all hover:-translate-y-[2px] hover:border-gold hover:shadow-[0_8px_28px_rgba(26,26,24,0.06)]"
    >
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <div className="text-sm font-bold text-ink tracking-wide truncate">{order.vendorName || "賣家"}</div>
          <div className="mt-1.5"><OrderDate order={order} /></div>
        </div>
        <div className="shrink-0"><StatusBadge status={order.status} /></div>
      </div>

      <DeliveredHint order={order} />

      <div className="flex flex-col gap-3 border-t border-edge pt-4">
        {shownItems.map((it, idx) => (
          <div key={idx} className="flex items-center gap-3">
            <ItemThumb item={it} />
            <span className="flex-1 min-w-0 text-sm font-bold text-ink line-clamp-2 leading-snug">{it.name}</span>
            <span className="shrink-0 font-mono text-xs font-bold text-muted">×{it.qty}</span>
          </div>
        ))}
        {extraCount > 0 && (
          <div className="text-xs font-bold text-muted">還有 {extraCount} 項商品</div>
        )}
      </div>

      <div className="mt-auto flex flex-col md:flex-row md:items-center justify-between gap-3 border-t border-edge pt-4">
        <div>
          <span className="text-[10px] font-bold text-muted mr-2">總金額</span>
          <span className="text-base font-black text-ink whitespace-nowrap">{formatNTD(order.totalAmount)}</span>
        </div>
        <OrderActions onOpen={onOpen} onChat={onChat} />
      </div>
    </div>
  );
}

function OrderListRow({ order, onOpen, onChat }) {
  const first = order.items[0];
  const itemSummary = order.items.length > 1
    ? `${first?.name} 等 ${order.items.length} 項`
    : first?.name || "";
  return (
    <div
      onClick={onOpen}
      className="cursor-pointer flex flex-col md:flex-row md:items-center gap-3 md:gap-5 border-b border-edge last:border-b-0 px-4 py-4 md:px-5 transition-colors hover:bg-mist"
    >
      <div className="flex items-center gap-3 flex-1 min-w-0">
        <ItemThumb item={first} />
        <div className="flex-1 min-w-0">
          <div className="text-sm font-bold text-ink line-clamp-1">{itemSummary}</div>
          <div className="mt-0.5 text-xs font-bold text-muted truncate">{order.vendorName || "賣家"}</div>
        </div>
      </div>
      <div className="flex items-center justify-between md:justify-start gap-4 md:gap-5 md:shrink-0">
        <OrderDate order={order} />
        <span className="text-sm font-black text-ink whitespace-nowrap md:w-24 md:text-right">{formatNTD(order.totalAmount)}</span>
      </div>
      <div className="flex items-center justify-between md:justify-end gap-3 md:shrink-0">
        <StatusBadge status={order.status} />
        <OrderActions onOpen={onOpen} onChat={onChat} compact />
      </div>
    </div>
  );
}

export default function OrdersPage({
  onOpenOrderDetail,
  onOpenChat,
}) {
  const [orders, setOrders] = useState([]);
  const [loading, setLoading] = useState(true);
  const [returnByOrder, setReturnByOrder] = useState({});
  const [activeCategory, setActiveCategory] = useState("established");
  // 圖卡／條列：記在 localStorage，下次進來維持上次選的
  const [viewMode, setViewMode] = useState(() => {
    try {
      return localStorage.getItem("orders_view_mode") === "list" ? "list" : "grid";
    } catch {
      return "grid";
    }
  });
  const [keyword, setKeyword] = useState("");
  const [searchDate, setSearchDate] = useState("");

  const changeViewMode = (mode) => {
    setViewMode(mode);
    try {
      localStorage.setItem("orders_view_mode", mode);
    } catch {
      // 無痕模式寫不進去也沒關係，只是下次不會記得
    }
  };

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

  const hasReturn = (o) => Boolean(returnByOrder[o.Order_id]);

  // 訂單依狀態分成五類：已成立（尚未備貨）、備貨中、已出貨（含已送達但還沒
  // 按確認收貨）、已完成（消費者已確認收貨，且沒有退貨/退款）、已取消
  // （含取消、已退款、退貨流程進行中，細節仍靠卡片上的 StatusBadge 顯示）。
  const categoryOf = (o) => {
    if (o.order_status === "cancelled" || o.payment_status === "refunded" || hasReturn(o)) return "cancelled";
    if (o.order_status === "completed") return "completed";
    if (o.order_status === "pending") {
      if (o.shipping_status === "unshipped") return "established";
      if (o.shipping_status === "preparing") return "preparing";
      if (o.shipping_status === "shipped" || o.shipping_status === "delivered") return "shipped";
    }
    return null;
  };

  const statusOf = (o, category) => {
    if (category === "established" || category === "preparing") return category;
    if (category === "shipped") return o.shipping_status === "delivered" ? "delivered" : "shipping";
    if (category === "completed") return "complete";
    return returnByOrder[o.Order_id]?.status || (o.payment_status === "refunded" ? "refunded" : "cancelled");
  };

  // 後端已經照下單時間由新到舊排好，這裡保持原順序
  const allOrders = orders
    .map((o) => {
      const category = categoryOf(o);
      if (!category) return null;
      const createdAt = new Date(o.created_at);
      return {
        id: o.Order_id,
        category,
        status: statusOf(o, category),
        vendorName: o.vendor_name,
        shippingStatus: o.shipping_status,
        orderStatus: o.order_status,
        totalAmount: o.total_amount,
        date: createdAt.toLocaleDateString("zh-TW"),
        time: createdAt.toLocaleTimeString("zh-TW", { hour: "2-digit", minute: "2-digit" }),
        // <input type="date"> 的值是 YYYY-MM-DD（本地時間），用來比對下單日期
        dateKey: [
          createdAt.getFullYear(),
          String(createdAt.getMonth() + 1).padStart(2, "0"),
          String(createdAt.getDate()).padStart(2, "0"),
        ].join("-"),
        items: (o.items || []).map((item) => ({
          qty: item.quantity,
          name: `${item.product_name || `商品 ${item.Product_id}`}${item.option_name ? `（${item.option_name}）` : ''}`,
          image: item.image_url,
        })),
      };
    })
    .filter(Boolean);

  const listOf = (key) => allOrders.filter((o) => o.category === key);
  const establishedOrders = listOf("established");
  const preparingOrders = listOf("preparing");
  const shippedOrders = listOf("shipped");
  const completedOrders = listOf("completed");
  const cancelledOrders = listOf("cancelled");

  // 搜尋：商品名稱、賣家名稱、下單日期（文字也能打 2026/10/22 或 10/22）。
  // 有在搜尋時跨所有分類找，不然使用者還要先猜訂單在哪一類
  const normalizedKeyword = keyword.trim().toLowerCase();
  const isSearching = Boolean(normalizedKeyword || searchDate);
  const searchResults = isSearching
    ? allOrders.filter((o) => {
        if (searchDate && o.dateKey !== searchDate) return false;
        if (!normalizedKeyword) return true;
        return [o.vendorName, o.date, o.dateKey, ...o.items.map((it) => it.name)]
          .some((text) => (text || "").toLowerCase().includes(normalizedKeyword));
      })
    : [];

  const newCompletedCount = completedOrders.filter((o) => !seenIds.completed.has(o.id)).length;
  const newCancelledCount = cancelledOrders.filter((o) => !seenIds.cancelled.has(o.id)).length;

  const ORDER_CATEGORIES = [
    { key: "established", label: "已成立", icon: ClipboardCheck, list: establishedOrders, badgeCount: establishedOrders.length },
    { key: "preparing", label: "備貨中", icon: PackageSearch, list: preparingOrders, badgeCount: preparingOrders.length },
    { key: "shipped", label: "已出貨", icon: Truck, list: shippedOrders, badgeCount: shippedOrders.length },
    { key: "completed", label: "已完成", icon: CheckCircle2, list: completedOrders, badgeCount: newCompletedCount },
    { key: "cancelled", label: "已取消", icon: XCircle, list: cancelledOrders, badgeCount: newCancelledCount },
  ];

  const handleSelectCategory = (category) => {
    setActiveCategory(category.key);
    // 點分類代表要看那一類，清掉搜尋條件
    setKeyword("");
    setSearchDate("");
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

          {/* 搜尋與檢視方式 */}
          <div className="mb-4 md:mb-6 flex flex-col sm:flex-row gap-2 sm:gap-3">
            <div className="relative flex-1">
              <Search size={16} className="absolute left-4 top-1/2 -translate-y-1/2 text-muted" />
              <input
                type="search"
                value={keyword}
                onChange={(e) => setKeyword(e.target.value)}
                placeholder="搜尋商品、賣家或下單日期"
                className="w-full rounded-xl border border-edge bg-white py-2.5 pl-10 pr-4 text-sm font-medium text-ink placeholder:text-muted focus:border-brand focus:outline-none"
              />
            </div>
            <div className="flex gap-2">
              <input
                type="date"
                value={searchDate}
                onChange={(e) => setSearchDate(e.target.value)}
                aria-label="下單日期"
                className="flex-1 sm:flex-none rounded-xl border border-edge bg-white px-3 py-2.5 text-sm font-medium text-ink focus:border-brand focus:outline-none"
              />
              <div className="flex shrink-0 rounded-full border border-edge bg-white p-1 shadow-sm">
                <button
                  type="button"
                  onClick={() => changeViewMode("grid")}
                  title="圖卡檢視"
                  aria-pressed={viewMode === "grid"}
                  className={`rounded-full p-2 transition-colors ${viewMode === "grid" ? "bg-cream text-ink" : "text-muted hover:text-ink"}`}
                >
                  <LayoutGrid size={16} />
                </button>
                <button
                  type="button"
                  onClick={() => changeViewMode("list")}
                  title="條列檢視"
                  aria-pressed={viewMode === "list"}
                  className={`rounded-full p-2 transition-colors ${viewMode === "list" ? "bg-cream text-ink" : "text-muted hover:text-ink"}`}
                >
                  <List size={16} />
                </button>
              </div>
            </div>
          </div>

          {isSearching && (
            <div className="mb-4 flex items-center justify-between gap-3 text-xs md:text-sm font-bold text-muted">
              <span>在所有訂單中找到 {searchResults.length} 筆</span>
              <button
                type="button"
                onClick={() => {
                  setKeyword("");
                  setSearchDate("");
                }}
                className="flex items-center gap-1 transition-colors hover:text-brand"
              >
                <X size={14} />
                清除搜尋
              </button>
            </div>
          )}

          {/* 目前選取分類（或搜尋結果）的訂單清單 */}
          {(() => {
            const list = isSearching ? searchResults : activeCategoryData.list;
            if (list.length === 0) {
              return (
                <div className="bg-white rounded-2xl md:rounded-[2rem] border border-edge border-dashed p-10 md:p-16 text-center text-sm md:text-base font-bold text-muted">
                  {isSearching ? "找不到符合的訂單" : `目前沒有「${activeCategoryData.label}」的訂單`}
                </div>
              );
            }
            const open = (id) => onOpenOrderDetail?.(id);
            const chat = (id) => onOpenChat?.(id);
            return viewMode === "list" ? (
              <div className="overflow-hidden rounded-2xl md:rounded-[1.5rem] border border-edge bg-white">
                {list.map((o) => (
                  <OrderListRow key={o.id} order={o} onOpen={() => open(o.id)} onChat={() => chat(o.id)} />
                ))}
              </div>
            ) : (
              <div className="grid grid-cols-1 gap-4 md:gap-6 md:grid-cols-2">
                {list.map((o) => (
                  <OrderGridCard key={o.id} order={o} onOpen={() => open(o.id)} onChat={() => chat(o.id)} />
                ))}
              </div>
            );
          })()}
        </div>
      )}

    </div>
  );
}