import React, { useState, useEffect } from 'react';
import { Routes, Route, Navigate, useNavigate, useLocation } from 'react-router-dom';
import {
  LayoutDashboard, Users, Store, UserCheck,
  ClipboardList, CreditCard, Banknote, LogOut, History,
  ShieldAlert, Headset, FileText, Menu, X,
  ChevronLeft, ChevronRight, ShieldCheck, Package, Megaphone, RotateCcw, ShoppingBag
} from 'lucide-react';

import LogoIcon from './assets/logo.jpg';
import LogoText from './assets/ShareBuy.png';

// 引入切好的各個頁面元件
import AdminOverview from './admin/AdminOverview';
import AdminKOC from './admin/AdminKOC';
import AdminKocDetail from './admin/AdminKOCDetail';
import AdminConsumers from './admin/AdminConsumers';
import AdminConsumerDetail from './admin/AdminConsumerDetail';
import AdminVendors from './admin/AdminVendors';
import AdminVendorDetail from './admin/AdminVendorDetail';
import AdminProducts from './admin/AdminProducts';
import AdminCampaigns from './admin/AdminCampaigns';
import AdminReturns from './admin/AdminReturns';
import AdminOrders from './admin/AdminOrders';
import AdminMissions from './admin/AdminMissions';
import AdminVendorFinance from './admin/AdminVendorFinance';
import AdminKocFinance from './admin/AdminKocFinance';
import AdminLogs from './admin/AdminLogs';
import AdminSupport from './admin/AdminSupport';
import AdminTaxForms from './admin/AdminTaxForms';
import AdminSecurity from './admin/AdminSecurity';
import { ToastProvider } from './vendor/components/ui/Toast';
import { ConfirmProvider } from './vendor/components/ui/ConfirmDialog';
import { useToast } from './vendor/components/ui/Toast';
import useAdminSessionTimeout, { ADMIN_LOGOUT_REASON_KEY } from './admin/useAdminSessionTimeout';

// 路由保護元件：定義在元件外層，避免每次 AdminApp 重新渲染（例如側邊欄收合、
// 個人選單開關）就產生一個全新的元件型別，導致 React 把底下的頁面整個卸載重掛，
// 讓頁面內部狀態（例如分頁選擇、已載入的資料）無故被重置。
// 管理員角色的中文名稱（跟平台總覽的 ADMIN_ROLE_LABELS 一致）
const ADMIN_ROLE_NAMES = {
  super_admin: '超級管理員',
  finance: '財務管理',
  reviewer: '營運專員',
  catalog: '上架人員',
  support: '平台客服',
};

function ProtectedRoute({ allowedRoles, adminRole, children }) {
  const navigate = useNavigate();

  if (!allowedRoles.includes(adminRole)) {
    return (
      <div className="flex flex-col items-center justify-center h-[60vh] bg-white rounded-[1.5rem] border border-edge shadow-sm animate-in fade-in px-4 text-center">
        <div className="w-20 h-20 bg-brand-soft text-brand rounded-full flex items-center justify-center mb-6 border-4 border-brand/10">
          <ShieldAlert size={36} />
        </div>
        <h3 className="text-2xl font-display font-black text-ink mb-2">權限不足</h3>
        <p className="text-muted font-medium">您的帳號角色 <span className="font-bold text-ink">{ADMIN_ROLE_NAMES[adminRole] || adminRole}</span> 無法存取此管理模組。</p>
        <button
          onClick={() => navigate('/admin')}
          className="mt-6 px-6 py-3 bg-brand text-white rounded-xl font-bold text-sm hover:bg-brand-dark transition-all shadow-md"
        >
          返回平台總覽
        </button>
      </div>
    );
  }
  return children;
}

export default function AdminApp() {
  const { toast } = useToast();
  const navigate = useNavigate();
  const location = useLocation();
  const [isAuthenticated, setIsAuthenticated] = useState(false);
  const [adminEmail, setAdminEmail] = useState('');
  const [adminName, setAdminName] = useState('');
  
  // 管理員身分狀態
  const [adminRole, setAdminRole] = useState('super_admin');
  
  // 控制手機版側邊選單與右上角個人選單開關的狀態
  const [isMobileMenuOpen, setIsMobileMenuOpen] = useState(false);
  const [isProfileMenuOpen, setIsProfileMenuOpen] = useState(false);
  // 桌面版側邊欄收合狀態：收合後釋放寬度給內容區（例如財務頁面的寬表格）
  const [isSidebarCollapsed, setIsSidebarCollapsed] = useState(false);

  useEffect(() => {
    const token = localStorage.getItem('admin_token');
    const email = localStorage.getItem('admin_email');

    if (!token) {
      toast.info("請先登入平台管理端！");
      navigate('/admin-login');
    } else {
      setIsAuthenticated(true);
      setAdminEmail(email || 'Admin');
      setAdminName(localStorage.getItem('admin_name') || '');
      const role = localStorage.getItem('admin_role');
      if (role) setAdminRole(role);
    }
  }, [navigate]);

  // 當路由改變時，自動收起手機版側邊欄與個人選單
  useEffect(() => {
    setIsMobileMenuOpen(false);
    setIsProfileMenuOpen(false);
  }, [location.pathname]);

  // 切換到新頁面時捲回頁頭
  useEffect(() => {
    window.scrollTo({ top: 0, left: 0, behavior: 'instant' });
  }, [location.pathname]);

  const handleLogout = (reason) => {
    // 自動登出時把原因帶到登入頁顯示（一般按「登出」不帶）
    if (typeof reason === 'string') {
      try { sessionStorage.setItem(ADMIN_LOGOUT_REASON_KEY, reason); } catch { /* 寫不進去就不顯示原因 */ }
    }
    localStorage.removeItem('admin_token');
    localStorage.removeItem('admin_email');
    localStorage.removeItem('admin_role');
    localStorage.removeItem('admin_name');
    // admin_id 也要清，不然換帳號登入前殘留的會是上一位管理員的 id
    localStorage.removeItem('admin_id');
    navigate('/admin-login');
  };

  // 閒置 30 分鐘或登入超過 8 小時自動登出（見 admin/useAdminSessionTimeout.js）
  const { secondsLeft, stayActive } = useAdminSessionTimeout({
    enabled: isAuthenticated,
    onTimeout: handleLogout,
  });

  if (!isAuthenticated) return null;

  // 舊的登入沒有存 admin_name，退回用信箱 @ 前面那段
  const displayName = adminName || adminEmail.split('@')[0];

  // 根據角色定義左側選單與允許的路由。
  // group 是側邊欄的分組：看得到三組以上功能的人（實際上只有 super_admin）才顯示組名，
  // 其他角色選單本來就短（財務會跨訂單客服、財務兩組，但只有幾項），不加組名；
  // 'system' 是每個角色都有的操作紀錄、安全性，用分隔線放在最下面；沒有 group 的放最上面。
  const allMenuItems = [
    { id: 'overview', label: '平台總覽', icon: <LayoutDashboard size={20} />, path: '/admin', roles: ['super_admin', 'finance', 'reviewer', 'catalog', 'support'] },
    { id: 'vendors', group: '營運管理', label: '廠商管理', icon: <Store size={20} />, path: '/admin/vendors', roles: ['super_admin', 'reviewer'] },
    { id: 'koc', group: '營運管理', label: 'KOC 管理', icon: <UserCheck size={20} />, path: '/admin/koc', roles: ['super_admin', 'reviewer'] },
    { id: 'consumers', group: '營運管理', label: '一般使用者', icon: <Users size={20} />, path: '/admin/consumers', roles: ['super_admin', 'reviewer'] },
    { id: 'missions', group: '營運管理', label: '任務與活動追蹤', icon: <ClipboardList size={20} />, path: '/admin/missions', roles: ['super_admin', 'reviewer'] },
    { id: 'products', group: '商品上架', label: '商品管理', icon: <Package size={20} />, path: '/admin/products', roles: ['super_admin', 'catalog'] },
    { id: 'campaigns', group: '商品上架', label: '活動管理', icon: <Megaphone size={20} />, path: '/admin/campaigns', roles: ['super_admin', 'catalog'] },
    { id: 'support', group: '訂單客服', label: '客服聊天室', icon: <Headset size={20} />, path: '/admin/support', roles: ['super_admin', 'support'] },
    { id: 'orders', group: '訂單客服', label: '訂單管理', icon: <ShoppingBag size={20} />, path: '/admin/orders', roles: ['super_admin', 'support', 'finance'] },
    { id: 'returns', group: '訂單客服', label: '退貨處理', icon: <RotateCcw size={20} />, path: '/admin/returns', roles: ['super_admin', 'support'] },
    { id: 'vendorFinance', group: '財務', label: '廠商財務管理', icon: <CreditCard size={20} />, path: '/admin/finance/vendor', roles: ['super_admin', 'finance'] },
    { id: 'kocFinance', group: '財務', label: 'KOC 財務管理', icon: <Banknote size={20} />, path: '/admin/finance/koc', roles: ['super_admin', 'finance'] },
    { id: 'taxForms', group: '財務', label: '勞報單審核', icon: <FileText size={20} />, path: '/admin/tax-forms', roles: ['super_admin', 'finance'] },
    { id: 'logs', group: 'system', label: '操作紀錄', icon: <History size={20} />, path: '/admin/logs', roles: ['super_admin', 'reviewer', 'finance', 'catalog', 'support'] },
    { id: 'security', group: 'system', label: '登入與安全性', icon: <ShieldCheck size={20} />, path: '/admin/security', roles: ['super_admin', 'reviewer', 'finance', 'catalog', 'support'] },
  ];

  const allowedMenuItems = allMenuItems.filter(item => item.roles.includes(adminRole));

  // 依 group 切成區塊（選單本身已照分組排好）
  const menuSections = allowedMenuItems.reduce((sections, item) => {
    const group = item.group || null;
    const last = sections[sections.length - 1];
    if (last && last.group === group) last.items.push(item);
    else sections.push({ group, items: [item] });
    return sections;
  }, []);
  const showGroupHeadings = new Set(
    allowedMenuItems.map(item => item.group).filter(group => group && group !== 'system')
  ).size >= 3;

  return (
    <div className="min-h-screen bg-cream flex font-sans text-ink overflow-x-hidden">
      {secondsLeft !== null && (
        <div className="fixed inset-0 z-[200] flex items-center justify-center bg-ink/50 backdrop-blur-sm p-4">
          <div className="w-full max-w-sm rounded-[1.5rem] border border-edge bg-white p-6 text-center shadow-2xl">
            <h3 className="text-lg font-bold text-ink">即將自動登出</h3>
            <p className="mt-2 text-sm text-muted">
              你已經一段時間沒有操作，系統將在 <span className="font-black text-brand">{secondsLeft}</span> 秒後自動登出。
            </p>
            <div className="mt-5 flex gap-3">
              <button
                type="button"
                onClick={() => handleLogout()}
                className="flex-1 rounded-xl border border-edge bg-white py-2.5 text-sm font-bold text-muted hover:bg-mist"
              >
                立即登出
              </button>
              <button
                type="button"
                onClick={stayActive}
                className="flex-[2] rounded-xl bg-brand py-2.5 text-sm font-bold text-white hover:bg-brand-dark"
              >
                繼續使用
              </button>
            </div>
          </div>
        </div>
      )}

      {isMobileMenuOpen && (
        <div 
          className="fixed inset-0 bg-black/40 backdrop-blur-sm z-20 lg:hidden transition-opacity"
          onClick={() => setIsMobileMenuOpen(false)}
        />
      )}

      {/* 側邊欄 (支援響應式滑動，桌面版可收合) */}
      <aside className={`${isSidebarCollapsed ? 'lg:w-20' : 'lg:w-64'} w-64 bg-white border-r border-edge flex flex-col fixed h-full z-30 transition-all duration-300 ease-in-out ${isMobileMenuOpen ? 'translate-x-0' : '-translate-x-full'} lg:translate-x-0`}>
        <button
          onClick={() => setIsSidebarCollapsed(v => !v)}
          className="hidden lg:flex absolute top-20 -right-3 w-6 h-6 bg-white border border-edge rounded-full items-center justify-center shadow-sm hover:bg-cream transition-colors z-40"
        >
          {isSidebarCollapsed ? <ChevronRight size={14} /> : <ChevronLeft size={14} />}
        </button>

        <div className="h-16 md:h-20 flex items-center px-4 border-b border-edge cursor-pointer" onClick={() => navigate('/admin')}>

          <div className={`bg-cream w-full px-2.5 py-2 rounded-xl flex items-center gap-2 hover:bg-edge transition-colors shadow-sm ${isSidebarCollapsed ? 'lg:justify-center' : ''}`}>
            <img
              src={LogoIcon}
              alt="ShareBuy Logo"
              className="h-7 w-7 md:h-8 md:w-8 object-cover rounded-lg shadow-sm flex-shrink-0"
            />
            {!isSidebarCollapsed && (
              <>
                <img
                  src={LogoText}
                  alt="ShareBuy Text"
                  className="h-5 md:h-6 w-auto object-contain mix-blend-multiply"
                />
                <span className="text-[10px] bg-brand text-white px-2 py-0.5 rounded-full font-bold tracking-wider ml-auto flex-shrink-0">
                  ADMIN
                </span>
              </>
            )}
          </div>

        </div>

        <nav className="flex-1 overflow-y-auto py-6 px-4">
          {menuSections.map((section, index) => {
            const isSystem = section.group === 'system';
            const heading = showGroupHeadings && section.group && !isSystem ? section.group : null;

            return (
              <div key={section.group || 'top'} className={index > 0 && (heading || isSystem) ? 'mt-4' : ''}>
                {/* 桌面版收合時只剩圖示，組名改成一條細線 */}
                {heading && isSidebarCollapsed && (
                  <div className="hidden lg:block mx-3 mb-2 border-t border-edge" />
                )}
                {heading && (
                  <div className={`px-4 pb-1.5 text-[11px] font-bold tracking-wider text-muted/70 ${isSidebarCollapsed ? 'lg:hidden' : ''}`}>
                    {heading}
                  </div>
                )}
                {isSystem && showGroupHeadings && <div className="mx-3 mb-3 border-t border-edge" />}
                <div className="space-y-1">
                  {section.items.map((item) => {
                    const isActive = location.pathname.startsWith(item.path) && (item.path !== '/admin' || location.pathname === '/admin' || location.pathname === '/admin/');

                    return (
                      <button
                        key={item.id}
                        onClick={() => navigate(item.path)}
                        title={isSidebarCollapsed ? item.label : undefined}
                        className={`w-full flex items-center gap-3 ${isSidebarCollapsed ? 'lg:justify-center' : ''} px-4 py-3 md:py-3.5 rounded-full font-bold text-sm transition-all ${isActive
                            ? 'bg-brand-soft text-brand'
                            : 'text-muted hover:bg-cream hover:text-ink'
                          }`}
                      >
                        <span className={isActive ? 'text-brand' : ''}>{item.icon}</span>
                        {!isSidebarCollapsed && item.label}
                      </button>
                    );
                  })}
                </div>
              </div>
            );
          })}
        </nav>

        <div className="p-4 border-t border-edge">
          <button
            onClick={handleLogout}
            title={isSidebarCollapsed ? '登出系統' : undefined}
            className="w-full flex items-center justify-center gap-2 px-4 py-3 rounded-xl font-bold text-sm text-muted border border-edge hover:bg-brand-soft hover:text-brand hover:border-brand/30 transition-all"
          >
            <LogOut size={16} /> {!isSidebarCollapsed && '登出系統'}
          </button>
        </div>
      </aside>

      {/* 主要內容區 */}
      <main className={`flex-1 min-w-0 w-full ${isSidebarCollapsed ? 'lg:ml-20' : 'lg:ml-64'} flex flex-col min-h-screen transition-all duration-300`}>

        {/* 頂部 Header */}
        <header className="h-16 md:h-20 bg-white/80 backdrop-blur-md border-b border-edge sticky top-0 z-10 flex items-center justify-between lg:justify-end px-4 md:px-10">
          
          <button 
            className="lg:hidden p-2 text-ink hover:bg-cream rounded-lg transition-colors"
            onClick={() => setIsMobileMenuOpen(true)}
          >
            <Menu size={24} />
          </button>

          <div className="flex items-center gap-3 md:gap-5">
            <div className="hidden md:block text-sm font-bold text-muted pr-5 border-r border-edge">
              系統時間：{new Date().toLocaleDateString('zh-TW')}
            </div>
            
            <div 
              className="relative"
              onMouseEnter={() => setIsProfileMenuOpen(true)}
              onMouseLeave={() => setIsProfileMenuOpen(false)}
            >
              <button 
                onClick={() => setIsProfileMenuOpen(!isProfileMenuOpen)}
                className="flex items-center gap-3 hover:opacity-80 transition-opacity focus:outline-none py-2"
              >
                <div className="text-right hidden sm:block">
                  <div className="text-sm font-black text-ink">{displayName}</div>
                  <div className="text-[10px] font-bold text-brand tracking-wider uppercase">{adminRole}</div>
                </div>
                <div className="w-8 h-8 md:w-10 md:h-10 rounded-full bg-brand text-white flex items-center justify-center font-bold uppercase text-sm md:text-base shadow-sm">
                  {displayName.charAt(0)}
                </div>
              </button>

              {/* 下拉選單內容 */}
              {isProfileMenuOpen && (
                <div className="absolute right-0 top-full pt-1 z-50">
                  <div className="w-44 bg-white rounded-xl shadow-[0_8px_30px_rgb(0,0,0,0.12)] border border-edge overflow-hidden animate-in fade-in zoom-in-95 duration-200">
                    <div className="p-1.5">
                      <button
                        onClick={() => navigate('/admin/security')}
                        className="w-full flex items-center gap-2.5 px-3 py-2.5 text-sm font-bold text-ink hover:bg-cream rounded-lg transition-colors"
                      >
                        <ShieldCheck size={16} />
                        登入與安全性
                      </button>
                      <button
                        onClick={handleLogout}
                        className="w-full flex items-center gap-2.5 px-3 py-2.5 text-sm font-bold text-brand hover:bg-brand-soft rounded-lg transition-colors"
                      >
                        <LogOut size={16} />
                        登出系統
                      </button>
                    </div>
                  </div>
                </div>
              )}
            </div>
          </div>
        </header>

        {/* 頁面內容區 */}
        {/* 商品/活動管理頁面沿用 vendor 端的 useToast/useConfirm，兩個 Provider
            要包在這裡，不然那兩個 hook 一掛載就會直接 throw，整頁變空白。 */}
        <div className="p-4 sm:p-6 md:p-10 flex-1 overflow-x-hidden">
          <ToastProvider>
          <ConfirmProvider>
          <Routes>
            <Route path="/" element={
              <ProtectedRoute allowedRoles={['super_admin', 'finance', 'reviewer', 'catalog', 'support']} adminRole={adminRole}>
                <AdminOverview currentRole={adminRole} />
              </ProtectedRoute>
            } />

            <Route path="/vendors" element={
              <ProtectedRoute allowedRoles={['super_admin', 'reviewer']} adminRole={adminRole}>
                <AdminVendors />
              </ProtectedRoute>
            } />
            <Route path="/vendors/:id" element={
              <ProtectedRoute allowedRoles={['super_admin', 'reviewer']} adminRole={adminRole}>
                <AdminVendorDetail />
              </ProtectedRoute>
            } />

            <Route path="/products" element={
              <ProtectedRoute allowedRoles={['super_admin', 'catalog']} adminRole={adminRole}>
                <AdminProducts />
              </ProtectedRoute>
            } />

            <Route path="/campaigns" element={
              <ProtectedRoute allowedRoles={['super_admin', 'catalog']} adminRole={adminRole}>
                <AdminCampaigns />
              </ProtectedRoute>
            } />

            <Route path="/koc" element={
              <ProtectedRoute allowedRoles={['super_admin', 'reviewer']} adminRole={adminRole}>
                <AdminKOC />
              </ProtectedRoute>
            } />
            {/* 待審核申請已併進「KOC 帳號管理」的分頁，舊網址導過去 */}
            <Route path="/koc/pending" element={<Navigate to="/admin/koc?tab=pending" replace />} />
            
            <Route path="/koc/:id" element={
              <ProtectedRoute allowedRoles={['super_admin', 'reviewer']} adminRole={adminRole}>
                <AdminKocDetail />
              </ProtectedRoute>
            } />

            <Route path="/consumers" element={
              <ProtectedRoute allowedRoles={['super_admin', 'reviewer']} adminRole={adminRole}>
                <AdminConsumers />
              </ProtectedRoute>
            } />
            <Route path="/consumers/:id" element={
              <ProtectedRoute allowedRoles={['super_admin', 'reviewer']} adminRole={adminRole}>
                <AdminConsumerDetail />
              </ProtectedRoute>
            } />

            <Route path="/missions" element={
              <ProtectedRoute allowedRoles={['super_admin', 'reviewer']} adminRole={adminRole}>
                <AdminMissions />
              </ProtectedRoute>
            } />

            <Route path="/finance/vendor" element={
              <ProtectedRoute allowedRoles={['super_admin', 'finance']} adminRole={adminRole}>
                <AdminVendorFinance />
              </ProtectedRoute>
            } />

            <Route path="/finance/koc" element={
              <ProtectedRoute allowedRoles={['super_admin', 'finance']} adminRole={adminRole}>
                <AdminKocFinance />
              </ProtectedRoute>
            } />

            <Route path="/tax-forms" element={
              <ProtectedRoute allowedRoles={['super_admin', 'finance']} adminRole={adminRole}>
                <AdminTaxForms />
              </ProtectedRoute>
            } />

            <Route path="/orders" element={
              <ProtectedRoute allowedRoles={['super_admin', 'support', 'finance']} adminRole={adminRole}>
                <AdminOrders />
              </ProtectedRoute>
            } />

            <Route path="/returns" element={
              <ProtectedRoute allowedRoles={['super_admin', 'support']} adminRole={adminRole}>
                <AdminReturns />
              </ProtectedRoute>
            } />

            <Route path="/support" element={
              <ProtectedRoute allowedRoles={['super_admin', 'support']} adminRole={adminRole}>
                <AdminSupport />
              </ProtectedRoute>
            } />

            <Route path="/logs" element={
              <ProtectedRoute allowedRoles={['super_admin', 'reviewer', 'finance', 'catalog', 'support']} adminRole={adminRole}>
                <AdminLogs />
              </ProtectedRoute>
            } />

            <Route path="/security" element={
              <ProtectedRoute allowedRoles={['super_admin', 'reviewer', 'finance', 'catalog', 'support']} adminRole={adminRole}>
                <AdminSecurity onLogout={handleLogout} />
              </ProtectedRoute>
            } />
          </Routes>
          </ConfirmProvider>
          </ToastProvider>
        </div>

      </main>
    </div>
  );
}