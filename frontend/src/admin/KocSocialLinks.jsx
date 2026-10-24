import React from 'react';

// lucide 的品牌圖示已停止維護（也沒有 Threads），統一用同一種線條風格的內嵌 SVG
function InstagramIcon(props) {
  return (
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" {...props}>
      <rect x="2" y="2" width="20" height="20" rx="5" />
      <circle cx="12" cy="12" r="4" />
      <line x1="17.5" y1="6.5" x2="17.51" y2="6.5" />
    </svg>
  );
}

function FacebookIcon(props) {
  return (
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" {...props}>
      <path d="M18 2h-3a5 5 0 0 0-5 5v3H7v4h3v8h4v-8h3l1-4h-4V7a1 1 0 0 1 1-1h3z" />
    </svg>
  );
}

function ThreadsIcon(props) {
  return (
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" {...props}>
      <circle cx="12" cy="12" r="4" />
      <path d="M16 8v5a3 3 0 0 0 6 0v-1a10 10 0 1 0-4 8" />
    </svg>
  );
}

const handleOf = (account) => String(account || '').trim().replace(/^@/, '');

// 沒有填連結時，IG / Threads 可以用帳號組出個人頁網址；FB 的帳號常是顯示名稱，組不出網址
const PLATFORMS = [
  {
    key: 'ig',
    label: 'Instagram',
    Icon: InstagramIcon,
    fallbackUrl: (handle) => `https://www.instagram.com/${encodeURIComponent(handle)}/`,
  },
  {
    key: 'fb',
    label: 'Facebook',
    Icon: FacebookIcon,
    fallbackUrl: null,
  },
  {
    key: 'threads',
    label: 'Threads',
    Icon: ThreadsIcon,
    fallbackUrl: (handle) => `https://www.threads.net/@${encodeURIComponent(handle)}`,
  },
];

const isHttpUrl = (url) => /^https?:\/\//i.test(String(url || '').trim());

/**
 * 平台端 KOC 社群帳號：帳號管理、待確認申請共用，一個平台一行、圖示對齊，點了開新分頁到社群頁。
 * koc 需有 ig_account / ig_url、fb_account / fb_url、threads_account / threads_url。
 * horizontal：橫向排列（KOC 詳細頁標題下方用），預設一個平台一行。
 */
export default function KocSocialLinks({ koc, emptyText = '未綁定', horizontal = false }) {
  const entries = PLATFORMS
    .map(platform => {
      const handle = handleOf(koc?.[`${platform.key}_account`]);
      if (!handle) return null;
      const savedUrl = String(koc?.[`${platform.key}_url`] || '').trim();
      const url = isHttpUrl(savedUrl) ? savedUrl : platform.fallbackUrl?.(handle) || null;
      return { ...platform, handle, url };
    })
    .filter(Boolean);

  if (entries.length === 0) {
    return <span className="text-xs font-medium text-muted">{emptyText}</span>;
  }

  return (
    <div className={horizontal ? 'flex flex-wrap items-center gap-1.5' : 'flex flex-col items-start gap-1'}>
      {entries.map(({ key, label, Icon, handle, url }) => {
        const content = (
          <>
            <Icon className="w-3.5 h-3.5 shrink-0" aria-hidden="true" />
            <span className="truncate">{handle}</span>
          </>
        );
        const className = 'inline-flex max-w-[220px] items-center gap-1.5 whitespace-nowrap rounded-md border border-edge bg-white px-2 py-1 text-xs font-bold shadow-sm';
        return url ? (
          <a
            key={key}
            href={url}
            target="_blank"
            rel="noopener noreferrer"
            title={`${label}：${handle}`}
            className={`${className} text-brand hover:border-brand hover:underline`}
          >
            {content}
          </a>
        ) : (
          <span key={key} title={`${label}：${handle}（未提供連結）`} className={`${className} text-muted`}>
            {content}
          </span>
        );
      })}
    </div>
  );
}
