import React from 'react';
import PdfPages from './PdfPages';

// 商品簡介附件的顯示（商城商品頁）：
// 圖片直接整張顯示；PDF 每一頁畫成白色紙頁直接顯示（見 PdfPages），另附「開啟 PDF」按鈕。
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
          <PdfPages key={file.url} file={file} />
        )
      )}
    </div>
  );
}
