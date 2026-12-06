# ShareBuy

ShareBuy 是一個串連「廠商、KOC、消費者」的分潤導購平台：

- **廠商**上架商品、發起 KOC 推廣活動
- **KOC** 申請接案，拿到專屬優惠碼與短連結去推廣，依帶來的訂單抽分潤
- **消費者**在商城購物，使用 KOC 優惠碼享折扣
- **平台**負責審核、上架、客服、退貨、對帳與撥款

## 專案結構

```
ShareBuy/
├── backend/        Django REST API（主系統）
│   ├── config/     settings、urls
│   ├── api/        主要商業邏輯（models、views、各種服務模組、測試）
│   └── payments/   綠界金流
├── frontend/       React + Vite 前端（消費者、KOC、廠商、平台後台都在這裡）
└── ad-checker/     廣告文案合規檢測服務（FastAPI，獨立服務，見 ad-checker/README.md）
```

前端依網址分成四個入口：

| 網址 | 對象 |
|---|---|
| `/` | 消費者商城、KOC 專區 |
| `/vendor/*`（登入 `/vendor-login`） | 廠商後台 |
| `/admin/*`（登入 `/admin-login`） | 平台後台 |
| `/developers/erp` | 廠商 ERP API 文件 |

## 技術

- 後端：Python、Django 6、Django REST Framework、MySQL（PyMySQL）、gunicorn
- 前端：React 19、Vite 7、Tailwind CSS 4、React Router 7、axios、Recharts
- 外部服務：綠界（金流、物流、電子發票）、Cloudflare R2（圖片與檔案）、Google Analytics 4、Brevo／SendGrid／SMTP 寄信

## 本機開發

### 後端

```bash
cd backend
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
# 在 backend/ 建立 .env，至少要填資料庫連線（見下方「環境變數」）
python manage.py migrate
python manage.py runserver          # http://127.0.0.1:8000
```

### 前端

```bash
cd frontend
npm install
npm run dev                         # http://localhost:5173
```

前端預設連 `http://127.0.0.1:8000` 的後端。要連別的位置，請在 `frontend/.env` 設定 `VITE_API_URL`。

### 廣告文案檢測（選用）

只有使用「AI 文案檢測」功能時才需要。後端預設連 `http://127.0.0.1:8001`，所以要用 8001 埠啟動，避免跟 Django 的 8000 衝突：

```bash
cd ad-checker/backend
pip install -r requirements.txt
uvicorn main:app --reload --port 8001
```

## 環境變數

後端讀 `backend/.env`（透過 python-dotenv）。**金鑰不要 commit 進版本庫。**

| 類別 | 變數 | 說明 |
|---|---|---|
| 基本 | `SECRET_KEY` | Django 金鑰，正式環境一定要設 |
| 資料庫 | `DB_NAME`、`DB_USER`、`DB_PASSWORD`、`DB_HOST`、`DB_PORT` | MySQL 連線 |
| 網址 | `FRONTEND_BASE_URL` | 前端網址，信件與付款完成後的導回用 |
| 綠界金流 | `ECPAY_MERCHANT_ID`、`ECPAY_HASH_KEY`、`ECPAY_HASH_IV`、`ECPAY_ENV`（`stage`／正式）、`ECPAY_RETURN_URL`、`ECPAY_ORDER_RESULT_URL`、`ECPAY_CLIENT_BACK_URL`、`ECPAY_AUTO_REFUND_ENABLED` | 付款與退款 |
| 綠界物流 | `ECPAY_LOGISTICS_*`（商店代號、金鑰、寄件人、回傳網址等） | 超商與宅配出貨、退貨 |
| 綠界發票 | `ECPAY_INVOICE_MERCHANT_ID`、`ECPAY_INVOICE_HASH_KEY`、`ECPAY_INVOICE_HASH_IV`、`ECPAY_INVOICE_BASE_URL`、`ECPAY_INVOICE_ENABLED` | 電子發票 |
| 檔案儲存 | `R2_ACCOUNT_ID`、`R2_ACCESS_KEY_ID`、`R2_SECRET_ACCESS_KEY`、`R2_ENDPOINT_URL`、`R2_BUCKET_NAME`、`R2_PRIVATE_BUCKET_NAME`、`R2_PUBLIC_URL` | 商品圖、退貨照片、勞報單等 |
| 寄信 | `BREVO_API_KEY`（優先）或 `SENDGRID_API_KEY`，或 `EMAIL_HOST`、`EMAIL_PORT`、`EMAIL_HOST_USER`、`EMAIL_HOST_PASSWORD`、`EMAIL_USE_TLS`、`DEFAULT_FROM_EMAIL` | 通知信 |
| 數據 | `GA4_PROPERTY_ID`、`GA4_CREDENTIALS_JSON` | 後台成效分析讀 GA4 |
| 文案檢測 | `ADGUARD_API_URL`、`AI_CHECK_SHARED_SECRET` | 連 ad-checker 服務 |
| 費用 | `RETURN_SHIPPING_FEE_HOME`、`RETURN_SHIPPING_FEE_CVS`、`CREDIT_CARD_FEE_RATE_PERCENT` | 退貨運費、刷卡手續費率 |
| 部署 | `WEB_CONCURRENCY`、`GUNICORN_THREADS` | gunicorn worker／執行緒數（見 `backend/gunicorn.conf.py`） |

前端讀 `frontend/.env`：

| 變數 | 說明 |
|---|---|
| `VITE_API_URL` | 後端網址 |
| `VITE_ADGUARD_API_URL` | 文案檢測服務網址 |
| `VITE_GTM_ID` | Google Tag Manager ID；沒設就不載入 GA |

## 平台後台角色

平台管理員分成幾種角色，各自只看得到自己負責的頁面：

| 角色 | 負責 |
|---|---|
| `super_admin` 超級管理員 | 全部 |
| `reviewer` 審核員 | 廠商與 KOC 帳號審核、任務與活動追蹤、優惠碼停用申請 |
| `catalog` 上架人員 | 代廠商上架商品、組合商品、推廣活動（含活動的接案審核方式） |
| `finance` 財務管理 | 對帳、廠商月結、KOC 撥款 |
| `support` 平台客服 | 客服聊天、退貨處理 |

## 開發流程

### 改資料庫

```bash
# 1. 改 backend/api/models.py
python manage.py makemigrations
python manage.py migrate
# 2. 寫 view → 3. 加到 backend/api/urls.py → 4. 前端在 frontend/src/api/ 加呼叫函式
```

多人同時改 model 時，常會出現兩個同編號的 migration，`migrate` 時會報錯：

```
Conflicting migrations detected; multiple leaf nodes in the migration graph
```

這時請先把最新的主分支合併進來，再跑 `python manage.py makemigrations --merge`，產生的合併檔要一起 commit。

### 測試

```bash
cd backend
python manage.py test api payments      # 後端測試
cd ../frontend
npm run build                           # 前端至少要能成功打包
npm run lint
```

### 分支

主分支是 `koc-frontend`，請開自己的分支再發 PR 合併。

## 沒有排程的定期工作

平台目前沒有設定排程（cron），需要「時間到就處理」的事情，都是在相關頁面被打開時順便處理（lazy job），而且有節流，不會每次都跑：

- 送達滿 7 天的訂單自動完成，同時建立廠商貨款與 KOC 分潤
- 退貨期限到了自動處理（例如廠商驗收逾期就自動退款）
- 待付款訂單向綠界查詢、對帳
- 廠商自己審核的活動：KOC 申請超過 72 小時沒處理，自動通過
- 優惠碼效期到了，推廣中的任務自動結案
- 綠界物流單還沒送達的訂單，向綠界查目前的物流狀態，補救貨態通知沒送到的情況（每張物流單 15 分鐘最多查一次，見 `refresh_open_ecpay_shipments`）

另外 `backend/api/management/commands/` 有幾支可以手動執行，或之後交給排程執行的指令：

| 指令 | 用途 |
|---|---|
| `expire_return_shipments` | 退貨超過 7 天寄件期限仍未寄出，自動取消（7-ELEVEN 會先向綠界確認是否其實已寄出） |
| `complete_due_orders` | 送達滿 7 天仍未確認收貨的訂單自動完成，建立廠商貨款與 KOC 分潤（跟上面「打開訂單頁面」的 lazy job 共用同一套邏輯，差別是這支不依賴使用者行為觸發，可以排程當保底） |
| `mark_overdue_publishing` | 待發佈超過 7 天仍未交貼文連結的任務，標記為曾逾期（計入 KOC 失信紀錄） |
| `cleanup_click_history` | 刪除超過 90 天的每日點擊資料（終身累積點擊數不受影響） |
| `hash_admin_passwords` | 把舊的平台管理員明碼密碼改成雜湊 |

執行方式：`python manage.py <指令名稱>`，每支指令都支援 `--dry-run`，可以先看會處理哪些資料。

Render 的 Cron Job 要付費，`complete_due_orders` 另外多做了一層 HTTP 介面
`POST /api/cron/completeDueOrders`，可以用免費的外部排程服務（例如 GitHub Actions
排程、cron-job.org）定時呼叫，效果跟排程執行 management command 一樣。這個端點不走
一般的身分驗證，改用 `X-Cron-Token` 這個 header 驗證，要跟後端環境變數
`VENDOR_PAYOUT_CRON_TOKEN` 設成同一個值，沒設定或帶錯一律回 403。排程設定（例如
GitHub Actions 的 workflow 檔案）之後再補。

## 出貨狀態怎麼更新

訂單的出貨狀態（`Order.shipping_status`）只會往前走：待出貨 → 備貨中 → 已出貨 → 已送達。消費者、KOC、廠商三邊看的都是這個欄位。

| 情況 | 訂單出貨狀態 |
|---|---|
| 廠商建立綠界物流單 | 備貨中 |
| 綠界回報寄出、運送中（7-ELEVEN 寄件、物流中心、到店；黑貓收件、配送中） | 已出貨 |
| 綠界回報買家取貨、黑貓配完 | 已送達，寫入 `delivered_at`，開始算 7 天鑑賞期 |
| 廠商自行寄送 | 廠商在訂單管理手動改狀態（改成已出貨要先填物流單號） |

綠界物流狀態代碼與平台狀態的對照表在 `backend/api/views/shipping.py` 的 `SHIPMENT_LOGISTICS_STATUS`。綠界測試環境不會送貨態通知，所以只能在正式環境看到自動同步。

## 畫面自動更新

以下畫面會在背景定時重抓資料，另一邊改了不用手動重新整理。瀏覽器分頁切到背景時會暫停。間隔都定義在 `frontend/src/usePolling.js`。

| 畫面 | 間隔 |
|---|---|
| 聊天室（客服、廠商與顧客） | 4 秒 |
| 未讀紅點 | 10 秒 |
| 廠商端／平台端的商品管理、推廣活動總覽 | 30 秒（`CATALOG_SYNC_INTERVAL_MS`） |
| 消費者訂單列表、訂單詳情，廠商訂單管理 | 30 秒（`ORDER_SYNC_INTERVAL_MS`） |
