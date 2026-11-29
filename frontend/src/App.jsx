import { API_BASE_URL } from './config';
import { captureKocRef } from './kocRef';
import React, { useState, useEffect, useRef } from 'react';
import { Routes, Route, Navigate, useNavigate, useLocation, useParams } from 'react-router-dom';
import { User, Lock, Ticket, Coins, FileText, Briefcase, TrendingUp, Sparkles, ChevronDown, Heart, MessageCircle } from 'lucide-react';

// === KOC 相關頁面 ===
import Header from './koc/Header';
import HomePage from './koc/HomePage';
import TaskDetailPage from './koc/TaskDetailPage';
import EarningsPage from './koc/EarningsPage';
import TaxFormRecordsPage from './koc/TaxFormRecordsPage';
import PayoutRecordsPage from './koc/PayoutRecordsPage';
import EarningsDetailPage from './koc/EarningsDetailPage';
import ProductDetailPage from './koc/ProductDetailPage';
import ApplyKOCPage from './koc/ApplyKOCPage';
import KocIntroPage from './shopping/KocIntroPage';
import TaxFormPrintView from './koc/TaxFormPrintView';

// === Shopping 相關頁面 ===
import WelcomePage from './shopping/WelcomePage';
import ShopPage from './shopping/ShopPage';
import SiteFooter from './shopping/SiteFooter';
import VendorStorePage from './shopping/VendorStorePage';
import CartPage from './shopping/CartPage';
import CheckoutPage from './shopping/CheckoutPage';
import PaymentResultPage from './shopping/PaymentResultPage';
import ECPayStoreResult from './shopping/ECPayStoreResult';
import ErpApiDocs from './developers/ErpApiDocs';
import OrdersPage from './shopping/OrdersPage';
import OrderChatPage from './shopping/OrderChatPage';
import InquiryChatPage from './shopping/InquiryChatPage';
import MessagesPage from './shopping/MessagesPage';
import OrderDetailPage from './shopping/OrderDetailPage';
import FavoritesPage from './shopping/FavoritesPage';
import SupportChatPage from './shopping/SupportChatPage';
import NotificationsPage from './shopping/NotificationsPage';

// === Authentication & Vendor ===
import LoginPage from './authentication/LoginPage';
import ProfilePage from './authentication/ProfilePage';
import SecurityPage from './authentication/SecurityPage';
import VendorApp from './VendorApp';
import VendorLogin from './authentication/VendorLogin';

// === 平台管理端 (Admin) 相關頁面 ===
import AdminLogin from './admin/AdminLogin';
import AdminApp from './AdminApp';
import { quantityUnitPrice } from './shopping/quantityPrice';

// 路由對應表：view 名稱（沿用給子元件用的字串） <-> 實際網址
const VIEW_TO_PATH = {
  welcome: '/welcome',
  login: '/login',
  shop: '/shop',
  cart: '/cart',
  checkout: '/checkout',
  // 以前的「接案聊天」頁已停用，任務問題改找客服
  chat: '/support',
  home: '/home',
  task_detail: '/task',
  profile: '/profile',
  security: '/security',
  orders: '/orders',
  earnings: '/earnings',
  earnings_detail: '/earnings/detail',
  tax_form_records: '/earnings/tax-forms',
  payout_records: '/earnings/payouts',
  favorites: '/favorites',
  messages: '/messages',
  support: '/support',
  applyKoc: '/apply-koc',
  kocIntro: '/koc-intro',  
  review: '/review',
};

// 會顯示 SiteFooter 的頁面（/store/:id 另外判斷）
const FOOTER_VIEWS = new Set([
  'shop', 'product_detail', 'kocIntro', 'favorites', 'cart', 'orders', 'order_detail',
  'home', 'task_detail', 'earnings', 'earnings_detail', 'tax_form_records', 'payout_records',
  'profile', 'security', 'applyKoc', 'notifications_order', 'notifications_koc',
]);

// 根據目前網址反查對應的 view 名稱，給 Sidebar/Header 判斷 active 狀態用
function getViewKeyFromPath(pathname) {
  if (pathname.startsWith('/product/')) return 'product_detail';
  if (pathname.endsWith('/chat') && pathname.startsWith('/orders/')) return 'order_chat';
  if (pathname.startsWith('/orders/') && pathname !== '/orders') return 'order_detail';
  if (pathname === '/notifications/order') return 'notifications_order';
  if (pathname === '/notifications/koc') return 'notifications_koc';
  for (const [key, path] of Object.entries(VIEW_TO_PATH)) {
    if (pathname === path) return key;
  }
  const trimmed = pathname.replace(/^\//, '');
  return trimmed || 'welcome';
}

function Sidebar({ currentView, onNavigate, userRole }) {
  const [expandedMenu, setExpandedMenu] = useState('home');

  // group：KOC 工作（接案、收益）／購物／帳號設定，不同組之間畫分隔線（手機版選單 koc/Header.jsx 同樣分組）
  const allMenuItems = [
    { icon: <Briefcase size={18} />, label: '我的接案', view: 'home', role: 'koc', group: 'koc' },
    { icon: <TrendingUp size={18} />, label: '我的收益', view: 'earnings', role: 'koc', group: 'koc' },
    { icon: <Sparkles size={18} />, label: '申請成為KOC', view: 'applyKoc', role: 'shopper', group: 'shop' },
    { icon: <FileText size={18} />, label: '我的訂單', view: 'orders', group: 'shop' },
    { icon: <MessageCircle size={18} />, label: '我的訊息', view: 'messages', group: 'shop' },
    { icon: <Heart size={18} />, label: '我的收藏', view: 'favorites', group: 'shop' },
    { icon: <User size={18} />, label: '個人資訊', view: 'profile', group: 'account' },
    { icon: <Lock size={18} />, label: '登入與安全', view: 'security', group: 'account' },
  ];

  const menuItems = allMenuItems.filter(item => {
    if (item.role === 'koc' && userRole !== 'koc') return false;
    if (item.role === 'shopper' && userRole !== 'shopper') return false;
    return true;
  });      

  return (
    <aside className="hidden lg:block w-60 xl:w-64 bg-white rounded-[1.75rem] p-4 h-fit shrink-0 sticky top-28 self-start">
      <nav className="space-y-2">
        {menuItems.map((item, index) => {
          const isActive = currentView === item.view || (item.subItems && item.subItems.some(sub => sub.view === currentView));
          const isExpanded = expandedMenu === item.view;
          const startsNewGroup = index > 0 && menuItems[index - 1].group !== item.group;

          return (
            <div key={index} className="flex flex-col">
              {startsNewGroup && <div className="mx-3 mb-2 border-t border-edge" />}
              <div
                onClick={() => {
                  if (item.subItems) {
                    setExpandedMenu(isExpanded ? null : item.view);
                    onNavigate(item.subItems[0].view);
                  } else {
                    setExpandedMenu(null);
                    onNavigate(item.view);
                  }
                }}
                className={`flex items-center justify-between p-3.5 rounded-2xl cursor-pointer transition-all font-bold ${isActive ? 'text-brand bg-brand-soft' : 'text-muted hover:text-ink hover:bg-cream'
                  }`}
              >
                <div className="flex items-center gap-4">
                  <div className={isActive ? 'text-brand' : 'text-muted'}>{item.icon}</div>
                  <span className="text-sm tracking-wide">{item.label}</span>
                </div>
                {item.subItems && <ChevronDown size={16} className={`transition-transform duration-200 ${isExpanded ? 'rotate-180' : ''}`} />}
              </div>

              {item.subItems && isExpanded && (
                <div className="mt-1 ml-10 space-y-1 overflow-hidden animate-in slide-in-from-top-2 fade-in duration-200">
                  {item.subItems.map((sub, subIdx) => (
                    <div
                      key={subIdx}
                      onClick={() => onNavigate(sub.view)}
                      className={`p-2.5 rounded-xl cursor-pointer text-sm font-bold transition-colors ${currentView === sub.view ? 'text-brand bg-brand-soft' : 'text-muted hover:text-ink hover:bg-cream/50'
                        }`}
                    >
                      {sub.label}
                    </div>
                  ))}
                </div>
              )}
            </div>
          );
        })}
      </nav>
    </aside>
  );
}

// 商品詳細頁：從網址拿 productId，優先用路由 state 帶來的完整商品資料（點擊進入時最快），
// 沒有的話（例如重新整理）就用 id 重新打 API 拿。
function LegacyKocChatRedirect() {
  const location = useLocation();
  const mission = new URLSearchParams(location.search).get('mission');
  return <Navigate to={mission ? `/support?topic_type=mission&topic_id=${encodeURIComponent(mission)}` : '/support'} replace />;
}

// KOC 推廣連結 /r/<優惠碼>：請後端記一次點擊、拿到要去的商品頁路徑（帶 ref/utm），
// 再原地換頁。查不到或後端掛掉就去商城，公開分享的連結不能卡在空白頁。
function KocLinkRoute() {
  const { code } = useParams();
  const navigate = useNavigate();
  // 開發模式 StrictMode 會跑兩次 effect，避免同一次造訪被記兩次點擊
  const resolved = useRef(false);

  useEffect(() => {
    if (resolved.current) return;
    resolved.current = true;
    fetch(`${API_BASE_URL}/api/link/${encodeURIComponent(code)}`)
      .then(res => (res.ok ? res.json() : null))
      .then(data => navigate(data?.path || '/shop', { replace: true }))
      .catch(() => navigate('/shop', { replace: true }));
  }, [code, navigate]);

  return (
    <div className="min-h-screen bg-cream flex items-center justify-center">
      <p className="text-muted">前往商品頁...</p>
    </div>
  );
}

function ProductDetailRoute({ userRole, onAddToCart, onBuyNow, favorites, onToggleFavorite }) {
  const { id } = useParams();
  const location = useLocation();
  const navigate = useNavigate();
  const [product, setProduct] = useState(location.state?.product || null);

  // KOC 短連結（見 backend koc_link_redirect）落地時會帶 ?koc_id=&ref=<優惠碼>，
  // 這裡記下連結歸因並送 GA4 落地事件，做行銷維度分析用（流量來源、裝置、地區），
  // 不影響戰報上的點擊數/EPC——那是後端 CouponNew.click_count 算的，兩邊資料源分開。
  // 注意要用 gtag()：直接 dataLayer.push 物件只有 GTM 看得懂，gtag.js 不會送出。
  useEffect(() => {
    const ref = captureKocRef(location.search);
    if (ref && typeof window.gtag === 'function') {
      window.gtag('event', 'koc_link_landing', {
        promotion_id: ref.code,
        koc_id: ref.kocId,
      });
    }
  }, [location.search]);

  useEffect(() => {
    if (location.state?.product) {
      setProduct(location.state.product);
      return;
    }
    let cancelled = false;
    const fetchProduct = async () => {
      try {
        // 直接查單一商品（而不是撈整個商城列表再用 id 比對）：KOC 推廣連結、分享連結
        // 都是這樣落地的，商品只要還在「活動結束後的寬限期」內就查得到，不受商城
        // 列表只顯示「活動仍在進行中」商品的較嚴格篩選影響。
        const res = await fetch(`${API_BASE_URL}/api/consumer/product/detail?Product_id=${encodeURIComponent(id)}`)
        const data = res.ok ? await res.json() : null
        if (!cancelled) {
          if (data && data.Product_id) setProduct(data);
          else navigate('/shop', { replace: true });
        }
      } catch (err) {
        if (!cancelled) navigate('/shop', { replace: true });
      }
    };
    fetchProduct();
    return () => { cancelled = true; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [id]);

  if (!product) {
    return (
      <div className="min-h-screen bg-cream flex items-center justify-center">
        <p className="text-muted">商品載入中...</p>
      </div>
    );
  }

  return (
    <ProductDetailPage
      onBack={() => navigate('/shop')}
      onGoCart={() => navigate('/cart')}
      onBuyNow={onBuyNow}
      onNavigate={(targetView, data) => {
        // 商品詳細頁裡「您可能也會喜歡」等推薦商品點擊，直接換到另一個商品網址
        if (targetView === 'product_detail' && data) {
          localStorage.setItem('lastProductId', data.Product_id);
          navigate(`/product/${data.Product_id}`, { state: { product: data } });
          return;
        }
        navigate(VIEW_TO_PATH[targetView] || '/shop');
      }}
      userRole={userRole}
      onAddToCart={onAddToCart}
      product={product}
    />
  );
}

// 訂單詳細頁：id 直接來自網址
function OrderDetailRoute() {
  const { id } = useParams();
  const navigate = useNavigate();
  return <OrderDetailPage onBack={() => navigate('/orders')} orderId={id} />;
}

// 訂單聊天頁（消費者跟廠商溝通）：id 直接來自網址
function OrderChatRoute() {
  const { id } = useParams();
  const navigate = useNavigate();
  return <OrderChatPage onBack={() => navigate('/orders')} orderId={id} />;
}

// 商品詢問頁（消費者不用下單就能問廠商）：廠商 id 來自網址
function InquiryChatRoute() {
  const { vendorId } = useParams();
  const navigate = useNavigate();
  return <InquiryChatPage onBack={() => navigate(-1)} vendorId={vendorId} />;
}

// 任務詳情頁需要「整包資料」才能顯示、沒有簡單 fetch-by-id API，一律靠路由 state
// 傳資料；重新整理後資料會遺失，此時導回上一層列表頁（跟原本行為一致）。
function TaskDetailRoute({ onJumpHome }) {
  const location = useLocation();
  const navigate = useNavigate();
  const task = location.state?.task;

  useEffect(() => {
    if (!task) navigate('/home', { replace: true });
  }, [task, navigate]);

  if (!task) return null;

  return (
    <TaskDetailPage
      // 換到別的任務時重新掛載，文案草稿（sessionStorage）才會換成那個任務的
      key={task.id}
      task={task}
      onBack={(targetStage) => {
        onJumpHome(targetStage);
        navigate('/home');
      }}
    />
  );
}

function MainSystem() {
  const navigate = useNavigate();
  const location = useLocation();

  const [homeJumpStage, setHomeJumpStage] = useState(null);

  const [userRole, setUserRole] = useState(() => {
    const token = localStorage.getItem('token');
    const role = localStorage.getItem('role');
    if (token && role) return Number(role) === 1 ? 'koc' : 'shopper';
    return 'guest';
  });
  const [cartCount, setCartCount] = useState(0);
  const [supportUnreadCount, setSupportUnreadCount] = useState(0);
  const [notifications, setNotifications] = useState({ unreadCount: 0, orderUnreadCount: 0, kocUnreadCount: 0, order: [], koc: [] });

  // 從後端同步購物車數量
  const syncCartCount = async () => {
    const userId = localStorage.getItem("userId");
    if (!userId) return;
    try {
      const res = await fetch(`${API_BASE_URL}/api/consumer/cart/view?User_id=${userId}`);
      const data = await res.json();
      if (data.items) {
        // 算品項數：同一個商品的不同選項（例如粉色、藍色）是不同品項，跟購物車頁的件數一致
        setCartCount(data.items.length);
      }
    } catch (err) {
      console.error("購物車數量同步失敗", err);
    }
  };

  // 從後端同步客服未讀訊息數
  const syncSupportUnreadCount = async () => {
    const userId = localStorage.getItem("userId");
    if (!userId) return;
    try {
      const res = await fetch(`${API_BASE_URL}/api/user/support/unreadCount?user_id=${userId}`);
      const data = await res.json();
      setSupportUnreadCount(data.unread_count || 0);
    } catch (err) {
      console.error("客服未讀數同步失敗", err);
    }
  };

  // 從後端同步站內通知（訂單相關 + KOC 接案相關）
  const syncNotifications = async () => {
    const userId = localStorage.getItem("userId");
    if (!userId) return;
    try {
      const res = await fetch(`${API_BASE_URL}/api/notifications/list?user_id=${userId}`);
      const data = await res.json();
      if (data.success) {
        setNotifications({
          unreadCount: data.unread_count || 0,
          orderUnreadCount: data.order_unread_count || 0,
          kocUnreadCount: data.koc_unread_count || 0,
          order: data.order_notifications || [],
          koc: data.koc_notifications || [],
        });
      }
    } catch (err) {
      console.error("通知同步失敗", err);
    }
  };

  // 點擊一則通知：標記已讀、並依 reference_type 導去對應頁面
  const handleOpenNotification = async (notification) => {
    const userId = localStorage.getItem("userId");

    if (!notification.is_read && userId) {
      setNotifications((prev) => ({
        ...prev,
        unreadCount: Math.max(0, prev.unreadCount - 1),
        orderUnreadCount: notification.category === "order" ? Math.max(0, prev.orderUnreadCount - 1) : prev.orderUnreadCount,
        kocUnreadCount: notification.category === "koc" ? Math.max(0, prev.kocUnreadCount - 1) : prev.kocUnreadCount,
        order: prev.order.map((n) => n.notification_id === notification.notification_id ? { ...n, is_read: true } : n),
        koc: prev.koc.map((n) => n.notification_id === notification.notification_id ? { ...n, is_read: true } : n),
      }));
      try {
        await fetch(`${API_BASE_URL}/api/notifications/markRead`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ user_id: userId, notification_id: notification.notification_id }),
        });
      } catch (err) {
        console.error("通知標記已讀失敗", err);
      }
    }

    switch (notification.reference_type) {
      case "order":
        handleNavigate("order_detail", notification.reference_id);
        break;
      case "order_chat":
        handleNavigate("order_chat", notification.reference_id);
        break;
      case "inquiry":
        navigate(`/messages?tab=inquiry&vendor=${encodeURIComponent(notification.reference_id)}`);
        break;
      case "koc_chat":
        handleNavigate("koc_chat", notification.reference_id);
        break;
      case "koc_home":
        handleNavigate("home");
        break;
      case "tax_form_records":
        handleNavigate("tax_form_records");
        break;
      default:
        break;
    }
  };

  const [cartItems, setCartItems] = useState([]);
  const [checkoutSummary, setCheckoutSummary] = useState(null);
  const [appToast, setAppToast] = useState("");
  const [shopKey, setShopKey] = useState(0);
  const [roleSyncing, setRoleSyncing] = useState(true);

  // 換頁時回到頁首：單頁應用預設會停在上一頁的捲動位置。網址帶 #錨點 時交給瀏覽器處理。
  useEffect(() => {
    if (location.hash) return;
    window.scrollTo({ top: 0, left: 0, behavior: 'instant' });
  }, [location.pathname]);

  // GA4 頁面瀏覽追蹤：React Router 換頁不會觸發瀏覽器原生的 page_view，
  // 所以每次路由變化時手動送出一次 page_view 事件給 GA4。
  useEffect(() => {
    if (typeof window.gtag === 'function') {
      // GA4 的 page_view 看 page_location（完整網址）；page_path 是舊版 Universal Analytics 的參數
      window.gtag('event', 'page_view', {
        page_location: window.location.href,
        page_path: location.pathname + location.search,
        page_title: document.title,
      });
    }
  }, [location.pathname, location.search]);

  // 頁面載入時，重新確認 KOC 審核狀態是否有變化（例如剛被 Admin 核准）
  useEffect(() => {
    const syncUserRole = async () => {
      const userId = localStorage.getItem("userId");
      const token = localStorage.getItem("token");
      if (!userId || !token) {
        setRoleSyncing(false);
        return;
      }

      try {
        const res = await fetch(`${API_BASE_URL}/api/koc/profile/getProfile?user_id=${userId}`);
        const data = await res.json();
        if (data.success && data.koc_id && data.approval_status === 'approved') {
          if (userRole !== 'koc') {
            localStorage.setItem('role', '1');
            setUserRole('koc');
            // 如果剛好停留在申請頁，導向 KOC 首頁
            if (location.pathname === '/apply-koc') {
              navigate('/home', { replace: true });
            }
          }
        }
      } catch (err) {
        console.error("同步身分失敗", err);
      } finally {
        setRoleSyncing(false);
      }
    };
    syncUserRole();
    syncSupportUnreadCount();
    syncNotifications();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // 剛進站、還沒有指定路徑時（"/"），依登入狀態導去合理的預設頁
  useEffect(() => {
    if (roleSyncing) return;
    if (location.pathname === '/' || location.pathname === '') {
      const token = localStorage.getItem('token');
      if (!token) {
        navigate('/welcome', { replace: true });
      } else {
        navigate(userRole === 'koc' ? '/home' : '/shop', { replace: true });
      }
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [roleSyncing, location.pathname]);

  // roleOverride：登入/註冊成功當下 setUserRole 還沒 flush，導航判斷要用新角色而非舊的 state 閉包
  const handleNavigate = (targetView, data = null, roleOverride = null) => {
    const protectedViews = [
      'profile', 'security', 'coupons', 'points', 'orders', 'order_detail', 'order_chat',
      'home', 'earnings', 'earnings_detail', 'tax_form_records', 'payout_records', 'applyKoc', 'checkout', 'cart', 'review', 'favorites', 'chat', 'support', 'notifications', 'messages'
    ];
    const effectiveRole = roleOverride ?? userRole;

    if (targetView === 'shop') setShopKey(prev => prev + 1);

    if (effectiveRole === 'guest' && protectedViews.includes(targetView)) {
      setAppToast("需先登入或註冊才能使用此功能喔！");
      setTimeout(() => setAppToast(""), 3500);
      return;
    }

    // 商品詳細頁：id 進網址，完整資料順便用路由 state 帶過去（避免多打一次 API）
    if (targetView === 'product_detail' && data) {
      localStorage.setItem('lastProductId', data.Product_id);
      navigate(`/product/${data.Product_id}`, { state: { product: data } });
      return;
    }

    // 訂單詳細頁：id 直接進網址
    if (targetView === 'order_detail') {
      navigate(`/orders/${data}`);
      return;
    }

    // 訂單聊天頁（跟廠商溝通）：id 直接進網址
    if (targetView === 'order_chat') {
      navigate(`/orders/${data}/chat`);
      return;
    }

    // 舊的 KOC 接案聊天通知：接案聊天已停用，改開客服聊天並預先選好這個任務當問題主題
    if (targetView === 'koc_chat') {
      navigate(`/support?topic_type=mission&topic_id=${encodeURIComponent(data)}`);
      return;
    }

    // 通知頁：訂單通知／接案通知是分開的兩個頁面，category 直接進網址
    if (targetView === 'notifications') {
      navigate(`/notifications/${data || 'order'}`);
      return;
    }

    // 任務詳情：資料整包用路由 state 帶過去
    if (targetView === 'task_detail' && data) {
      navigate('/task', { state: { task: data } });
      return;
    }

    navigate(VIEW_TO_PATH[targetView] || '/shop');
  };

  const view = getViewKeyFromPath(location.pathname);

  const shellViews = [
    'home', 'earnings', 'earnings_detail', 'profile',
    'security', 'orders', 'order_detail', 'order_chat', 'applyKoc',
    'review', 'task_detail', 'favorites', 'messages'
  ];

  const getSidebarActiveView = () => {
    if (['home', 'review', 'task_detail'].includes(view)) return 'home';
    if (['earnings', 'earnings_detail', 'tax_form_records', 'payout_records'].includes(view)) return 'earnings';
    if (['orders', 'order_detail', 'order_chat'].includes(view)) return 'orders';
    return view;
  };

  const handleLogout = () => {
    localStorage.removeItem('token');
    localStorage.removeItem('userId');
    localStorage.removeItem('role');
    localStorage.removeItem('lastProductId');
    setUserRole('guest');
    setCartCount(0);
    // 通知角標/客服未讀數是上個登入者的資料，只清 localStorage 不夠——
    // App 只掛載一次，這兩個 state 不會自己重新同步，登出要手動歸零，
    // 不然訪客模式會一直看到上一位使用者的通知內容。
    setNotifications({ unreadCount: 0, orderUnreadCount: 0, kocUnreadCount: 0, order: [], koc: [] });
    setSupportUnreadCount(0);
    navigate('/welcome', { replace: true });
  };

  // 閒置 30 分鐘自動登出
  useEffect(() => {
    const IDLE_LIMIT_MS = 30 * 60 * 1000; // 30 分鐘
    const token = localStorage.getItem('token');
    if (!token) return;

    let idleTimer = null;

    const resetIdleTimer = () => {
      if (idleTimer) clearTimeout(idleTimer);
      idleTimer = setTimeout(() => {
        handleLogout();
        setAppToast("閒置時間過長，已自動登出，請重新登入。");
        setTimeout(() => setAppToast(""), 4000);
      }, IDLE_LIMIT_MS);
    };

    const activityEvents = ['mousemove', 'mousedown', 'keydown', 'scroll', 'touchstart'];
    activityEvents.forEach(evt => window.addEventListener(evt, resetIdleTimer));

    resetIdleTimer();

    return () => {
      if (idleTimer) clearTimeout(idleTimer);
      activityEvents.forEach(evt => window.removeEventListener(evt, resetIdleTimer));
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [userRole]);

  if (roleSyncing) {
    return (
      <div className="min-h-screen bg-cream flex items-center justify-center">
        <p className="text-muted">載入中...</p>
      </div>
    );
  }

  const showHeader = !['welcome', 'login'].includes(view) && !location.pathname.startsWith('/tax-form-print') && !location.pathname.startsWith('/r/');
  // 聊天類（滿版高度）和結帳頁不放頁尾，其他有 Header 的頁面都放
  const showFooter = showHeader && (FOOTER_VIEWS.has(view) || location.pathname.startsWith('/store/'));

  return (
    <div className="min-h-screen bg-cream font-sans text-slate-800 relative">
      {showHeader && <Header activeTab={view} onNavigate={handleNavigate} userRole={userRole} cartCount={cartCount} supportUnreadCount={supportUnreadCount} onLogout={handleLogout} notifications={notifications} onRefreshNotifications={syncNotifications} onOpenNotification={handleOpenNotification} />}

      <Routes>
        <Route path="/" element={null} />

        <Route path="/welcome" element={
          <WelcomePage
            onSelectSeller={() => navigate('/vendor-login')}
            onSelectKoc={() => handleNavigate('login')}
            onSkipToShop={() => { setUserRole('guest'); handleNavigate('shop'); }}
          />
        } />

        <Route path="/login" element={
          <LoginPage
            onBack={() => handleNavigate('welcome')}
            onLoginSuccess={({ userId, role, token }) => {
              const mappedRole = role === 1 ? 'koc' : 'shopper';
              setUserRole(mappedRole);
              syncCartCount();
              handleNavigate(mappedRole === 'koc' ? 'home' : 'shop', null, mappedRole);
            }}
            onRegisterSuccess={() => {
              handleNavigate('login');
            }}
            onSkipToShop={() => {
              setUserRole('guest');
              handleNavigate('shop');
            }}
          />
        } />

        <Route path="/shop" element={
          <ShopPage key={shopKey} onNavigate={handleNavigate} userRole={userRole} onAddToCart={() => syncCartCount()} />
        } />

        <Route path="/store/:vendorId" element={
          <VendorStorePage userRole={userRole} onAddToCart={() => syncCartCount()} />
        } />

        <Route path="/product/:id" element={
          <ProductDetailRoute
            userRole={userRole}
            onAddToCart={() => syncCartCount()}
            onBuyNow={(item) => {
              const price = Number(item.price) || 0;
              const qty = Number(item.qty) || 1;
              const subtotal = quantityUnitPrice(price, item.quantityPrices, qty) * qty;

              const checkoutItem = {
                productId: item.productId,
                optionId: item.optionId || null,
                optionName: item.optionName || '',
                productName: item.productName || item.name,
                name: item.name,
                price,
                qty,
                quantityPrices: item.quantityPrices || [],
                imageUrl: item.imageUrl || "",
                // 廠商設定運費由廠商付時免運，結帳頁的運費依這個顯示
                vendorPaysShipping: Boolean(item.vendorPaysShipping),
                buyNow: true,
              };

              const summary = {
                subtotal,
                couponDiscount: 0,
                pointsDiscount: 0,
                grandTotal: subtotal,
                items: [checkoutItem],
              };

              setCartItems([checkoutItem]);
              setCheckoutSummary(summary);
              navigate('/checkout');
            }}
          />
        } />

        <Route path="/cart" element={
          <CartPage
            onContinueShopping={() => handleNavigate('shop')}
            onCheckout={(data) => { setCartItems(data?.items || []); setCheckoutSummary(data); handleNavigate('checkout'); }}
          />
        } />

        <Route path="/checkout" element={
          <CheckoutPage
            cartItems={cartItems}
            onPaid={() => handleNavigate('orders')}
            onBack={() => handleNavigate('cart')}
            initialSummary={checkoutSummary ? {
              items: `$${checkoutSummary.subtotal} x ${checkoutSummary.items?.length}`,
              itemsAmount: checkoutSummary.subtotal,
              shippingAmount: 0,
              couponDiscount: checkoutSummary.couponDiscount || 0,
              pointsDiscount: 0,
              currency: "NTD",
              total: checkoutSummary.grandTotal,
            } : undefined}
          />
        } />

        <Route path="/checkout/result" element={
          <PaymentResultPage onCartCleared={() => syncCartCount()} />
        } />

        <Route
          path="/ecpay-store-result"
          element={<ECPayStoreResult />}
        />

        {/* 舊的接案聊天網址：接案聊天已停用，帶任務的話直接進客服聊天並選好這個任務 */}
        <Route path="/chat" element={<LegacyKocChatRedirect />} />
        <Route path="/r/:code" element={<KocLinkRoute />} />

        <Route path="/tax-form-print" element={<TaxFormPrintView />} />
        <Route path="/tax-form-print/:formId" element={<TaxFormPrintView />} />

        <Route path="/home" element={
          <ShellLayout userRole={userRole} activeView={getSidebarActiveView()} onNavigate={handleNavigate}>
            <HomePage
              onNavigate={handleNavigate}
              jumpToStage={homeJumpStage}
              onJumpHandled={() => setHomeJumpStage(null)}
            />
          </ShellLayout>
        } />

        <Route path="/task" element={
          <ShellLayout userRole={userRole} activeView={getSidebarActiveView()} onNavigate={handleNavigate}>
            <TaskDetailRoute onJumpHome={(stage) => { if (stage) setHomeJumpStage(stage); }} />
          </ShellLayout>
        } />

        <Route path="/profile" element={
          <ShellLayout userRole={userRole} activeView={getSidebarActiveView()} onNavigate={handleNavigate}>
            <ProfilePage isKOC={userRole === 'koc'} />
          </ShellLayout>
        } />

        <Route path="/security" element={
          <ShellLayout userRole={userRole} activeView={getSidebarActiveView()} onNavigate={handleNavigate}>
            <SecurityPage onLogout={handleLogout} />
          </ShellLayout>
        } />

        <Route path="/orders" element={
          <ShellLayout userRole={userRole} activeView={getSidebarActiveView()} onNavigate={handleNavigate}>
            <OrdersPage
              onTrackOrder={(id) => handleNavigate('order_detail', id)}
              onOpenOrderDetail={(id) => handleNavigate('order_detail', id)}
              onOpenChat={(id) => handleNavigate('order_chat', id)}
            />
          </ShellLayout>
        } />

        <Route path="/orders/:id" element={
          <ShellLayout userRole={userRole} activeView={getSidebarActiveView()} onNavigate={handleNavigate}>
            <OrderDetailRoute />
          </ShellLayout>
        } />

        <Route path="/messages" element={
          <ShellLayout userRole={userRole} activeView={getSidebarActiveView()} onNavigate={handleNavigate}>
            <MessagesPage />
          </ShellLayout>
        } />

        <Route path="/inquiry/:vendorId" element={
          <ShellLayout userRole={userRole} activeView={getSidebarActiveView()} onNavigate={handleNavigate}>
            <InquiryChatRoute />
          </ShellLayout>
        } />

        <Route path="/orders/:id/chat" element={
          <ShellLayout userRole={userRole} activeView={getSidebarActiveView()} onNavigate={handleNavigate}>
            <OrderChatRoute />
          </ShellLayout>
        } />

        <Route path="/earnings" element={
          <ShellLayout userRole={userRole} activeView={getSidebarActiveView()} onNavigate={handleNavigate}>
            <EarningsPage
              onDetail={() => handleNavigate('earnings_detail')}
              onTaxFormRecords={() => handleNavigate('tax_form_records')}
              onPayoutRecords={() => handleNavigate('payout_records')}
            />
          </ShellLayout>
        } />

        <Route path="/earnings/detail" element={
          <ShellLayout userRole={userRole} activeView={getSidebarActiveView()} onNavigate={handleNavigate}>
            <EarningsDetailPage onBack={() => handleNavigate('earnings')} />
          </ShellLayout>
        } />

        <Route path="/earnings/tax-forms" element={
          <ShellLayout userRole={userRole} activeView={getSidebarActiveView()} onNavigate={handleNavigate}>
            <TaxFormRecordsPage onBack={() => handleNavigate('earnings')} />
          </ShellLayout>
        } />

        <Route path="/earnings/payouts" element={
          <ShellLayout userRole={userRole} activeView={getSidebarActiveView()} onNavigate={handleNavigate}>
            <PayoutRecordsPage onBack={() => handleNavigate('earnings')} />
          </ShellLayout>
        } />

        <Route path="/favorites" element={
          <ShellLayout userRole={userRole} activeView={getSidebarActiveView()} onNavigate={handleNavigate}>
            <FavoritesPage
              onAddToCart={() => syncCartCount()}
              onNavigate={handleNavigate}
            />
          </ShellLayout>
        } />

        <Route path="/support" element={
          <ShellLayout userRole={userRole} activeView={getSidebarActiveView()} onNavigate={handleNavigate}>
            <SupportChatPage
              onBack={() => { syncSupportUnreadCount(); handleNavigate(userRole === 'koc' ? 'home' : 'shop'); }}
            />
          </ShellLayout>
        } />

        <Route path="/notifications/order" element={
          <ShellLayout userRole={userRole} activeView={getSidebarActiveView()} onNavigate={handleNavigate}>
            <NotificationsPage
              category="order"
              notifications={notifications}
              onRefresh={syncNotifications}
              onOpenNotification={handleOpenNotification}
              onBack={() => handleNavigate(userRole === 'koc' ? 'home' : 'shop')}
            />
          </ShellLayout>
        } />

        <Route path="/notifications/koc" element={
          <ShellLayout userRole={userRole} activeView={getSidebarActiveView()} onNavigate={handleNavigate}>
            <NotificationsPage
              category="koc"
              notifications={notifications}
              onRefresh={syncNotifications}
              onOpenNotification={handleOpenNotification}
              onBack={() => handleNavigate(userRole === 'koc' ? 'home' : 'shop')}
            />
          </ShellLayout>
        } />

        <Route path="/koc-intro" element={
          <KocIntroPage
            isKoc={userRole === 'koc'}
            onApply={() => handleNavigate(userRole === 'koc' ? 'home' : 'applyKoc')}
            onBack={() => handleNavigate('shop')}
          />
        } />

        <Route path="/apply-koc" element={
          // 已經是 KOC 就不用再申請，直接導到接案中心
          userRole === 'koc' ? <Navigate to="/home" replace /> :
          <ShellLayout userRole={userRole} activeView={getSidebarActiveView()} onNavigate={handleNavigate}>
            <ApplyKOCPage
              onSubmit={() => {
                handleNavigate('shop');
              }}
              onViewIntro={() => handleNavigate('kocIntro')}
            />
          </ShellLayout>
        } />

        <Route path="*" element={null} />
      </Routes>

      {showFooter && <SiteFooter onNavigate={handleNavigate} userRole={userRole} />}

      <div className={`fixed bottom-6 md:bottom-10 left-1/2 z-[9999] flex w-max max-w-[calc(100vw-2rem)] -translate-x-1/2 items-center gap-3 md:gap-4 rounded-2xl md:rounded-full bg-ink pl-4 md:pl-6 pr-2 py-2 text-sm font-bold tracking-wide text-white shadow-xl transition-all duration-300 ${appToast ? "translate-y-0 opacity-100" : "pointer-events-none translate-y-10 opacity-0"}`}>
        <span className="min-w-0 break-words leading-relaxed">{appToast}</span>
        {appToast && <button onClick={() => { setAppToast(""); navigate('/login'); }} className="shrink-0 whitespace-nowrap rounded-full bg-brand px-5 py-2.5 text-xs transition-colors hover:bg-brand-dark">前往登入</button>}
      </div>
    </div>
  );
}

function ShellLayout({ userRole, activeView, onNavigate, children }) {
  return (
    <div className="flex p-4 md:p-6 lg:p-8 max-w-7xl mx-auto w-full">
      <Sidebar userRole={userRole} currentView={activeView} onNavigate={onNavigate} />
      <main className="flex-1 w-full lg:ml-8 xl:ml-12 min-w-0">
        {children}
      </main>
    </div>
  );
}

export default function App() {
  return (
    <Routes>
      <Route path="/*" element={<MainSystem />} />
      <Route path="/vendor-login" element={<VendorLogin />} />
      <Route path="/vendor/*" element={<VendorApp />} />
      {/* 廠商 ERP 串接 API 說明（公開頁面，給廠商的工程師看） */}
      <Route path="/developers/erp" element={<ErpApiDocs />} />

      <Route path="/admin-login" element={<AdminLogin />} />
      <Route path="/admin/*" element={<AdminApp />} />

    </Routes>
  );
}