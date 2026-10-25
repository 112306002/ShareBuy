import React, { useRef, useState } from 'react';
import { FileText, Loader2, Paperclip, X } from 'lucide-react';
import api from './api/index';
import { getErrorMessage } from './errorMessage';
import { formatFileSize } from './privateFile';

// 跟後端 api/product_description_files.py 的限制一致；後端會再檢查一次
const MAX_FILES = 10;
const MAX_FILE_BYTES = 10 * 1024 * 1024;
const ALLOWED_EXTENSIONS = ['jpg', 'jpeg', 'png', 'webp', 'pdf'];

/**
 * 活動精靈的附件上傳（商品簡介、推廣文案共用；廠商端、平台上架人員共用）：圖片或 PDF。
 * 檔案選了就先上傳拿網址，存檔要等活動送出時跟著 product_description_files／promo_copy_files 一起送。
 * hint：按鈕下方的說明文字（各欄位顯示在哪裡不同）
 * uploadPath：廠商 '/vendor/product/upload-description-file'、平台 '/platform/product/upload-description-file'
 * extraFields：跟檔案一起送的欄位（例如平台端的 Admin_id）
 */
export default function DescriptionFilesEditor({ files, onChange, uploadPath, extraFields = {}, hint }) {
  const inputRef = useRef(null);
  const [uploading, setUploading] = useState(false);
  const [error, setError] = useState('');

  const handlePick = async (event) => {
    const picked = Array.from(event.target.files || []);
    event.target.value = '';
    if (!picked.length) return;

    if (files.length + picked.length > MAX_FILES) {
      setError(`附件最多 ${MAX_FILES} 個`);
      return;
    }
    for (const file of picked) {
      const ext = file.name.includes('.') ? file.name.split('.').pop().toLowerCase() : '';
      if (!ALLOWED_EXTENSIONS.includes(ext)) {
        setError(`「${file.name}」不是圖片或 PDF，只接受 JPG、PNG、WEBP、PDF`);
        return;
      }
      if (file.size > MAX_FILE_BYTES) {
        setError(`「${file.name}」超過 10 MB`);
        return;
      }
    }

    setUploading(true);
    setError('');
    const uploaded = [];
    try {
      for (const file of picked) {
        const formData = new FormData();
        Object.entries(extraFields).forEach(([key, value]) => formData.append(key, value ?? ''));
        formData.append('file', file);
        // api 預設 Content-Type 是 JSON，axios 會把 FormData 轉成 JSON，所以這裡要明確指定
        const res = await api.post(uploadPath, formData, { headers: { 'Content-Type': 'multipart/form-data' } });
        if (!res.data?.success) throw new Error(res.data?.err || '上傳失敗');
        uploaded.push(res.data.file);
      }
    } catch (err) {
      setError(getErrorMessage(err, '上傳失敗，請稍後再試'));
    } finally {
      // 部分成功也保留已上傳的，失敗的那個再重選即可
      if (uploaded.length) onChange([...files, ...uploaded]);
      setUploading(false);
    }
  };

  const remove = (url) => onChange(files.filter((file) => file.url !== url));

  return (
    <div className="flex flex-col gap-2">
      {files.length > 0 && (
        <ul className="grid grid-cols-1 sm:grid-cols-2 gap-2">
          {files.map((file) => (
            <li key={file.url} className="flex items-center gap-2.5 rounded-xl border border-edge bg-white p-2">
              {file.kind === 'image' ? (
                <img src={file.url} alt="" className="w-11 h-11 rounded-lg object-cover bg-mist shrink-0" />
              ) : (
                <span className="w-11 h-11 rounded-lg bg-brand-soft text-brand flex items-center justify-center shrink-0">
                  <FileText size={18} />
                </span>
              )}
              <a href={file.url} target="_blank" rel="noreferrer" className="min-w-0 flex-1">
                <span className="block truncate text-xs font-bold text-ink hover:underline">{file.name}</span>
                <span className="block text-[10px] text-muted">
                  {file.kind === 'pdf' ? 'PDF' : '圖片'}{file.size ? `・${formatFileSize(file.size)}` : ''}
                </span>
              </a>
              <button
                type="button"
                onClick={() => remove(file.url)}
                className="p-1 rounded-md text-muted hover:text-red-600 hover:bg-red-50 shrink-0"
                title="移除"
              >
                <X size={14} />
              </button>
            </li>
          ))}
        </ul>
      )}

      <input
        ref={inputRef}
        type="file"
        multiple
        accept=".jpg,.jpeg,.png,.webp,.pdf,image/jpeg,image/png,image/webp,application/pdf"
        className="hidden"
        onChange={handlePick}
      />
      <button
        type="button"
        onClick={() => inputRef.current?.click()}
        disabled={uploading || files.length >= MAX_FILES}
        className="self-start inline-flex items-center gap-1.5 text-[11px] font-bold text-ink bg-white border border-edge hover:border-brand px-3 py-1.5 rounded-full transition-all disabled:opacity-50"
      >
        {uploading ? <Loader2 size={12} className="animate-spin" /> : <Paperclip size={12} />}
        {uploading ? '上傳中...' : '上傳圖片或 PDF'}
      </button>
      {error && <p className="text-[10px] font-bold text-red-600 ml-1">{error}</p>}
      <p className="text-[10px] text-muted ml-1">
        {hint || '可上傳說明圖或 PDF'}（每個 10 MB 以內，最多 {MAX_FILES} 個）。
      </p>
    </div>
  );
}
