export const API_BASE_URL = import.meta.env.VITE_API_URL || 'http://127.0.0.1:8000';
export const ADGUARD_API_URL = import.meta.env.VITE_ADGUARD_API_URL || 'http://127.0.0.1:8001';

// KOC 推廣連結：用前端自己的網域 /r/<優惠碼>（見 App.jsx KocLinkRoute），
// 落地後才請後端記點擊、換去商品頁，分享出去的網址不會露出後端主機。
export const buildPromoLink = (promoCode) => `${window.location.origin}/r/${encodeURIComponent(promoCode)}`;
