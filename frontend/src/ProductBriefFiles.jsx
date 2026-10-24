import React from 'react';
import { ExternalLink, FileText } from 'lucide-react';
import { formatFileSize } from './privateFile';

// 商品簡介附件的顯示（商城商品頁、KOC 任務頁共用）：
// 圖片直接整張顯示；PDF 在電腦版直接嵌入預覽，手機瀏覽器多半無法嵌入，一律附「開啟 PDF」按鈕。
// files：[{url, name, kind: image|pdf, size}]，見 backend/api/product_description_files.py
export default function ProductBriefFiles({ files }) {
  if (!files?.length) return null;
  return (
    <div className="space-y-3">
      {files.map((file) =>
        file.kind === 'image' ? (
          <a key={file.url} href={file.url} target="_blank" rel="noreferrer" className="block">
            <img
              src={file.url}
              alt={file.name || '商品說明圖'}
              loading="lazy"
              className="w-full h-auto rounded-xl border border-edge bg-mist"
            />
          </a>
        ) : (
          <div key={file.url} className="rounded-xl border border-edge overflow-hidden bg-white">
            <div className="flex items-center justify-between gap-3 px-3.5 py-2.5 bg-mist border-b border-edge">
              <span className="flex items-center gap-2 min-w-0">
                <FileText size={16} className="text-brand shrink-0" />
                <span className="truncate text-xs md:text-sm font-bold text-ink">{file.name || '商品說明 PDF'}</span>
                {file.size > 0 && <span className="shrink-0 text-[10px] text-muted">{formatFileSize(file.size)}</span>}
              </span>
              <a
                href={file.url}
                target="_blank"
                rel="noreferrer"
                className="shrink-0 inline-flex items-center gap-1 text-[11px] font-bold text-brand hover:underline"
              >
                開啟 PDF <ExternalLink size={11} />
              </a>
            </div>
            <iframe
              src={file.url}
              title={file.name || '商品說明 PDF'}
              className="hidden md:block w-full h-[520px] bg-white"
            />
          </div>
        )
      )}
    </div>
  );
}
