import { useCallback, useEffect, useRef, useState } from 'react';

// 平台管理員閒置多久自動登出、登出前多久跳提醒
export const ADMIN_IDLE_LIMIT_MS = 30 * 60 * 1000;
const WARNING_BEFORE_MS = 60 * 1000;
const CHECK_INTERVAL_MS = 1000;
// 滑鼠移動很頻繁，最多每 10 秒記一次活動時間
const ACTIVITY_THROTTLE_MS = 10 * 1000;
// 最後活動時間存在 localStorage，同時開好幾個分頁時，任一分頁有操作都算（不會只把沒在用的分頁登出）
const LAST_ACTIVITY_KEY = 'admin_last_activity';
const ACTIVITY_EVENTS = ['mousemove', 'mousedown', 'keydown', 'scroll', 'touchstart', 'wheel'];

// 登出原因帶到登入頁顯示（AdminLogin 讀取後清掉）
export const ADMIN_LOGOUT_REASON_KEY = 'admin_logout_reason';

const readLastActivity = () => {
  try {
    return Number(localStorage.getItem(LAST_ACTIVITY_KEY)) || Date.now();
  } catch {
    return Date.now();
  }
};

const writeLastActivity = (time) => {
  try {
    localStorage.setItem(LAST_ACTIVITY_KEY, String(time));
  } catch {
    // 無痕模式等寫不進 localStorage 時，只用這個分頁自己的記錄
  }
};

// 登入 token（JWT）的到期時間（毫秒）；讀不到回傳 null。後端也會檢查，這裡只是到期當下就主動登出
const tokenExpiresAt = () => {
  try {
    const token = localStorage.getItem('admin_token') || '';
    const payload = JSON.parse(atob(token.split('.')[1].replace(/-/g, '+').replace(/_/g, '/')));
    return payload.exp ? payload.exp * 1000 : null;
  } catch {
    return null;
  }
};

/**
 * 平台端登入時間限制：
 * - 閒置 30 分鐘自動登出，剩 1 分鐘時回傳 secondsLeft 讓畫面跳提醒，按「繼續使用」或任何操作就重新計時
 * - 登入超過 8 小時（後端 token 到期，見 auth_tokens.ADMIN_TOKEN_LIFETIME）主動登出
 * onTimeout(reason) 由呼叫端清掉登入資料並導回登入頁。
 */
export default function useAdminSessionTimeout({ enabled, onTimeout }) {
  const [secondsLeft, setSecondsLeft] = useState(null);
  const lastWriteRef = useRef(0);
  const onTimeoutRef = useRef(onTimeout);
  onTimeoutRef.current = onTimeout;

  const markActive = useCallback((force = false) => {
    const now = Date.now();
    if (!force && now - lastWriteRef.current < ACTIVITY_THROTTLE_MS) return;
    lastWriteRef.current = now;
    writeLastActivity(now);
    setSecondsLeft(null);
  }, []);

  useEffect(() => {
    if (!enabled) return undefined;
    markActive(true);

    const handleActivity = () => markActive();
    ACTIVITY_EVENTS.forEach((event) => window.addEventListener(event, handleActivity, { passive: true }));

    const timer = window.setInterval(() => {
      const now = Date.now();
      const expiresAt = tokenExpiresAt();
      if (expiresAt && now >= expiresAt) {
        onTimeoutRef.current('登入已超過 8 小時，為了帳號安全請重新登入。');
        return;
      }
      const idle = now - readLastActivity();
      if (idle >= ADMIN_IDLE_LIMIT_MS) {
        onTimeoutRef.current('已閒置超過 30 分鐘，系統已自動登出，請重新登入。');
        return;
      }
      const remaining = ADMIN_IDLE_LIMIT_MS - idle;
      setSecondsLeft(remaining <= WARNING_BEFORE_MS ? Math.ceil(remaining / 1000) : null);
    }, CHECK_INTERVAL_MS);

    return () => {
      ACTIVITY_EVENTS.forEach((event) => window.removeEventListener(event, handleActivity));
      window.clearInterval(timer);
    };
  }, [enabled, markActive]);

  return { secondsLeft, stayActive: () => markActive(true) };
}
