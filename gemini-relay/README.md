# Gemini 中繼站

ad-checker 部署在 Render 新加坡，Google 會以 `400 User location is not supported` 拒絕從那裡送出的
Gemini API 請求（付費專案也一樣）。這個中繼站部署在 Vercel 美國區（`iad1`），把 ad-checker 的請求
轉給 Gemini，請求就改從美國送出。

```
KOC 瀏覽器 → ad-checker（Render 新加坡）→ 中繼站（Vercel 美國）→ Gemini API
```

- 真正的 Gemini 金鑰只放在 Vercel；ad-checker 只拿得到中繼密碼。
- 只轉送 Gemini API 的路徑（`v1beta/`、`v1/`），密碼不對回 401，其他路徑回 404。

## 部署（Vercel）

1. Vercel 新增專案，匯入這個 GitHub repo，**Root Directory 選 `gemini-relay`**，Framework 選 Other。
2. 環境變數：
   | 名稱 | 值 |
   |---|---|
   | `GEMINI_API_KEY` | 真正的 Gemini API 金鑰（Google AI Studio） |
   | `RELAY_SECRET` | 自己產生的一長串亂碼，例如 `python -c "import secrets;print(secrets.token_urlsafe(32))"` |
3. 部署完成後記下網址，例如 `sharebuy-gemini-relay.vercel.app`。

## ad-checker（Render）的設定

| 名稱 | 值 |
|---|---|
| `GEMINI_API_ENDPOINT` | 中繼站的主機名稱，例如 `sharebuy-gemini-relay.vercel.app`（不加 https://） |
| `GEMINI_API_KEY` | 改成跟 Vercel 一樣的 `RELAY_SECRET`（不是真正的 Gemini 金鑰） |

重新部署後打開 ad-checker 的 `/health`，應該看到 `"gemini_via_relay": true`。
拿掉 `GEMINI_API_ENDPOINT` 就會改回直接呼叫 Gemini。
