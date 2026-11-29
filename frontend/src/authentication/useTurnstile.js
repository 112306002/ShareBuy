import { useCallback, useState } from 'react';

// Cloudflare Turnstile 機器人驗證，後端檢查方式見 backend/api/turnstile.py。
// 本機開發沒設定 site key 時用 Cloudflare 的測試 key（一定通過），後端也不設 secret key 就不會檢查。
const TEST_SITE_KEY = '1x00000000000000000000AA';
export const TURNSTILE_SITE_KEY = import.meta.env.VITE_TURNSTILE_SITE_KEY || (import.meta.env.DEV ? TEST_SITE_KEY : '');

export const TURNSTILE_NOT_READY_MESSAGE = '請稍候，機器人驗證完成後再送出';

// 表單用法：
//   const turnstile = useTurnstile();
//   <Turnstile {...turnstile.props} />
//   送出前檢查 turnstile.ready，body 帶 turnstileToken: turnstile.token，收到回應後呼叫 turnstile.reset()
export function useTurnstile() {
  const [token, setToken] = useState('');
  const [resetSignal, setResetSignal] = useState(0);
  const reset = useCallback(() => {
    setToken('');
    setResetSignal((n) => n + 1);
  }, []);
  return {
    token,
    ready: !TURNSTILE_SITE_KEY || Boolean(token),
    reset,
    props: { onToken: setToken, resetSignal },
  };
}
