import React, { useEffect, useRef, useState } from 'react';
import { ExternalLink, Loader2 } from 'lucide-react';
import { API_BASE_URL } from './config';

// 超過這麼多頁只畫前面幾頁，其餘請使用者開啟完整 PDF（避免型錄太厚拖慢頁面）
const MAX_RENDERED_PAGES = 30;

// pdf.js 很大，只在頁面上真的有 PDF 時才載入
let pdfjsPromise = null;
function loadPdfjs() {
  if (!pdfjsPromise) {
    pdfjsPromise = Promise.all([
      import('pdfjs-dist'),
      import('pdfjs-dist/build/pdf.worker.min.mjs?url'),
    ]).then(([pdfjs, worker]) => {
      pdfjs.GlobalWorkerOptions.workerSrc = worker.default;
      return pdfjs;
    });
  }
  return pdfjsPromise;
}

// 經由後端轉送，pdf.js 才抓得到（直接抓 R2 公開網址會被瀏覽器跨網域限制擋下）
const proxiedUrl = (url) => `${API_BASE_URL}/api/consumer/product/descriptionFile?url=${encodeURIComponent(url)}`;

// 單一頁：捲到附近才繪製，寬度改變時用新寬度重畫（依螢幕像素密度放大，文字才清楚）
function PdfPage({ pdf, pageNumber, width }) {
  const wrapRef = useRef(null);
  const canvasRef = useRef(null);
  const pageRef = useRef(null);
  const [aspect, setAspect] = useState(1 / Math.SQRT2); // 寬 / 高，先用 A4 比例佔位
  const [visible, setVisible] = useState(false);

  useEffect(() => {
    let cancelled = false;
    pdf.getPage(pageNumber).then((page) => {
      if (cancelled) return;
      pageRef.current = page;
      const viewport = page.getViewport({ scale: 1 });
      setAspect(viewport.width / viewport.height);
    });
    return () => { cancelled = true; };
  }, [pdf, pageNumber]);

  useEffect(() => {
    const el = wrapRef.current;
    if (!el) return undefined;
    const observer = new IntersectionObserver(
      ([entry]) => {
        if (entry.isIntersecting) {
          setVisible(true);
          observer.disconnect();
        }
      },
      { rootMargin: '800px 0px' }
    );
    observer.observe(el);
    return () => observer.disconnect();
  }, []);

  useEffect(() => {
    const page = pageRef.current;
    const canvas = canvasRef.current;
    if (!visible || !width || !page || !canvas) return undefined;

    const ratio = window.devicePixelRatio || 1;
    const baseWidth = page.getViewport({ scale: 1 }).width;
    const viewport = page.getViewport({ scale: (width / baseWidth) * ratio });
    canvas.width = Math.floor(viewport.width);
    canvas.height = Math.floor(viewport.height);
    const task = page.render({ canvasContext: canvas.getContext('2d'), viewport });
    task.promise.catch(() => {}); // 換寬度時取消上一次繪製會丟出例外，忽略即可
    return () => task.cancel();
  }, [visible, width, aspect]);

  return (
    <div
      ref={wrapRef}
      style={{ aspectRatio: aspect }}
      className="w-full bg-white rounded-lg shadow-sm ring-1 ring-edge overflow-hidden"
    >
      <canvas ref={canvasRef} className="block w-full h-full" aria-label={`第 ${pageNumber} 頁`} />
    </div>
  );
}

/**
 * 把 PDF 每一頁畫成白色紙頁直接顯示在頁面上（沒有瀏覽器 PDF 檢視器的深色工具列與灰底），
 * 手機也能看。載入失敗時退回只顯示「開啟 PDF」按鈕。
 * file：{url}
 */
export default function PdfPages({ file }) {
  const containerRef = useRef(null);
  const [pdf, setPdf] = useState(null);
  const [failed, setFailed] = useState(false);
  const [width, setWidth] = useState(0);

  useEffect(() => {
    let cancelled = false;
    let loaded = null;
    setPdf(null);
    setFailed(false);
    loadPdfjs()
      .then((pdfjs) => pdfjs.getDocument({ url: proxiedUrl(file.url) }).promise)
      .then((doc) => {
        loaded = doc;
        if (cancelled) doc.destroy();
        else setPdf(doc);
      })
      .catch(() => { if (!cancelled) setFailed(true); });
    return () => {
      cancelled = true;
      loaded?.destroy();
    };
  }, [file.url]);

  useEffect(() => {
    const el = containerRef.current;
    if (!el) return undefined;
    const observer = new ResizeObserver(([entry]) => setWidth(Math.floor(entry.contentRect.width)));
    observer.observe(el);
    return () => observer.disconnect();
  }, []);

  const pageCount = pdf ? Math.min(pdf.numPages, MAX_RENDERED_PAGES) : 0;

  return (
    <div className="rounded-xl bg-mist/60 p-2.5 sm:p-3">
      {/* 不顯示檔名（廠商的檔名常是內部命名），只留開啟原檔的按鈕 */}
      <div className="flex justify-end px-1 pb-2">
        <a
          href={file.url}
          target="_blank"
          rel="noreferrer"
          className="shrink-0 inline-flex items-center gap-1 text-[11px] font-bold text-brand hover:underline"
        >
          開啟 PDF <ExternalLink size={11} />
        </a>
      </div>

      <div ref={containerRef} className="space-y-2.5">
        {failed ? (
          <p className="py-6 text-center text-xs text-muted">無法在頁面上預覽這份 PDF，請點右上角「開啟 PDF」查看。</p>
        ) : !pdf ? (
          <div className="flex items-center justify-center gap-2 py-10 text-xs font-bold text-muted">
            <Loader2 size={14} className="animate-spin" /> PDF 載入中...
          </div>
        ) : (
          Array.from({ length: pageCount }, (_, index) => (
            <PdfPage key={index} pdf={pdf} pageNumber={index + 1} width={width} />
          ))
        )}
        {pdf && pdf.numPages > MAX_RENDERED_PAGES && (
          <p className="text-center text-[11px] text-muted">
            只顯示前 {MAX_RENDERED_PAGES} 頁，完整內容請點「開啟 PDF」。
          </p>
        )}
      </div>
    </div>
  );
}
