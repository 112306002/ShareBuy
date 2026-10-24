import api from './api/index';

// 開啟需要登入才能看的檔案（例如勞務報酬單）：檔案由後端驗權限後回傳，不能直接用 <a href>
// （連結不會帶登入 token），所以先用 api 抓回來，再用暫時的 blob 網址在新分頁開啟。
// 新分頁要在點擊當下就打開，等檔案抓完才開會被瀏覽器當成彈出視窗擋掉。
export async function openPrivateFile(path, params) {
  const tab = window.open('', '_blank');
  try {
    const res = await api.get(path, { params, responseType: 'blob' });
    const url = URL.createObjectURL(res.data);
    if (tab) {
      tab.location.href = url;
    } else {
      window.location.href = url;
    }
    // 分頁載入後就不需要這個暫時網址了
    setTimeout(() => URL.revokeObjectURL(url), 60 * 1000);
  } catch (err) {
    tab?.close();
    // responseType 是 blob 時錯誤內容也是 blob，轉回 JSON 讓 getErrorMessage 讀得到後端的錯誤訊息
    const data = err?.response?.data;
    if (data instanceof Blob) {
      try {
        err.response.data = JSON.parse(await data.text());
      } catch {
        // 不是 JSON 就維持原樣，呼叫端顯示預設訊息
      }
    }
    throw err;
  }
}

export function formatFileSize(bytes) {
  if (!bytes) return '';
  if (bytes < 1024 * 1024) return `${Math.max(1, Math.round(bytes / 1024))} KB`;
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
}
