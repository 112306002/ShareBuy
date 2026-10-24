import React, { useEffect, useRef, useState } from 'react';
import { ChevronDown, ChevronUp } from 'lucide-react';

/**
 * 內容超過 maxHeight 時先截斷、底部淡出，按「展開全部」看完整內容。
 * fadeClass：淡出遮罩的顏色，要跟外層背景一樣（預設白底）。
 * 圖片、PDF 頁面是陸續載入的，高度會一直變，所以用 ResizeObserver 持續判斷要不要顯示展開按鈕。
 */
export default function CollapsibleContent({ maxHeight = 640, fadeClass = 'from-white', children }) {
  const innerRef = useRef(null);
  const [expanded, setExpanded] = useState(false);
  const [overflowing, setOverflowing] = useState(false);

  useEffect(() => {
    const el = innerRef.current;
    if (!el) return undefined;
    const check = () => setOverflowing(el.scrollHeight > maxHeight + 24);
    check();
    const observer = new ResizeObserver(check);
    observer.observe(el);
    return () => observer.disconnect();
  }, [maxHeight]);

  const collapsed = overflowing && !expanded;

  return (
    <div>
      <div className="relative overflow-hidden" style={collapsed ? { maxHeight } : undefined}>
        <div ref={innerRef}>{children}</div>
        {collapsed && (
          <div className={`pointer-events-none absolute inset-x-0 bottom-0 h-24 bg-gradient-to-t ${fadeClass} to-transparent`} />
        )}
      </div>
      {overflowing && (
        <div className="mt-3 flex justify-center">
          <button
            type="button"
            onClick={() => setExpanded((value) => !value)}
            className="inline-flex items-center gap-1.5 rounded-full border border-edge bg-white px-5 py-2 text-xs md:text-sm font-bold text-ink hover:bg-cream transition-colors"
          >
            {expanded ? (<>收起 <ChevronUp size={14} /></>) : (<>展開全部 <ChevronDown size={14} /></>)}
          </button>
        </div>
      )}
    </div>
  );
}
