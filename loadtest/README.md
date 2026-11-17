# 壓力測試

用 [Locust](https://locust.io/) 模擬大量使用者，量測後端在跟 Render 相同設定（gunicorn 1 個 worker）下的承載量，並檢查搶購時會不會超賣。

**只能在本機跑，不要對正式環境壓測**：會拖垮免費方案的資料庫、留下假訂單和假點擊。
`config.loadtest_settings` 只允許連本機資料庫，連到其他主機會直接拒絕啟動。

## 檔案

| 檔案 | 用途 |
|---|---|
| `locustfile.py` | 測試情境：`Shopper`（一般流量）、`HotSaleBuyer`（搶購） |
| `check_oversell.py` | 搶購跑完後檢查有沒有超賣 |
| `backend/config/loadtest_settings.py` | 壓測用設定：本機 MySQL、不寄信、不開發票、關掉登入次數限制 |
| `backend/api/management/commands/seed_loadtest.py` | 建立假資料：200 個商品、1 個搶購商品（庫存 50）、20 位 KOC、500 位消費者 |

## 步驟

1. 準備本機 MySQL 8.4，監聽 `127.0.0.1:3307`，建立資料庫：
   ```sql
   CREATE DATABASE sharebuy_loadtest CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
   ```
   帳號密碼不是 root／空密碼時，用 `LOADTEST_DB_USER`、`LOADTEST_DB_PASSWORD` 設定。
2. 建立資料表和假資料（在 `backend/` 底下）：
   ```bash
   python manage.py migrate --settings=config.loadtest_settings
   python manage.py seed_loadtest --settings=config.loadtest_settings
   ```
3. 用跟 Render 一樣的方式啟動後端：
   ```bash
   DJANGO_SETTINGS_MODULE=config.loadtest_settings gunicorn config.wsgi:application --bind 127.0.0.1:8100 --workers 1
   ```
4. 另開終端機，在 `loadtest/` 底下跑測試：
   ```bash
   pip install locust==2.37.10
   # 一般流量：100 人、每秒增加 20 人、跑 60 秒
   locust -f locustfile.py Shopper --headless -u 100 -r 20 -t 60s --host http://127.0.0.1:8100
   # 搶購：跑之前先重新 seed，跑完檢查超賣
   locust -f locustfile.py HotSaleBuyer --headless -u 200 -r 100 -t 30s --host http://127.0.0.1:8100
   python check_oversell.py
   ```
   拿掉 `--headless` 可以開 http://localhost:8089 看即時圖表。

## 結果（2026-11-16，MacBook 本機）

### 一般流量（Shopper）

| 同時在線 | 每秒請求數 | 回應時間中位數 | 95% 的請求在多久內回應 | 錯誤率 |
|---|---|---|---|---|
| 50 人 | 27 | 16 ms | 1.0 秒 | 0.2% |
| 100 人 | 51 | 16 ms | 2.1 秒 | 0.2% |
| 200 人 | **84（最高）** | 120 ms | 4.1 秒 | 0.4% |
| 400 人 | 62 | 2.1 秒 | 11 秒 | 0.3% |

- 單一 worker 大約在 **200 人同時在線、每秒 80 多個請求**達到上限；再加人，處理量反而下降，大家都在排隊。
- **最慢的是登入**：單次約 300 ms，其他 API 約 10～20 ms。密碼雜湊故意設計得很慢來防破解，但它佔住唯一的 worker 時，其他請求都要等。很多人同時登入（例如活動開賣）時影響最大。
- 錯誤都是連線被重設，出現在負載最高時，比例低於 0.5%。

### 搶購（HotSaleBuyer）

庫存 50 件的商品，200 人同時搶：

| | 成立訂單 | 結果 |
|---|---|---|
| 修正前（跑 3 次） | 每次 52 筆 | **超賣 2 件** |
| 修正後（跑 3 次） | 每次 50 筆 | 沒有超賣 |

原因：`create_order` 先檢查庫存，再進交易扣庫存；檢查時沒有鎖住商品，兩個請求可能同時通過檢查。扣庫存時又把數量夾在 0，所以庫存不會變負數，但多出來的訂單仍然成立。

修正：`deduct_stock_for_lines` 鎖住商品後再確認一次庫存，不夠就丟 `StockShortageError`；`create_order` 在交易一開始就扣庫存，不夠就在建立任何資料前回「庫存不足」（測試見 `backend/api/test_stock_oversell.py`）。

### 登入次數限制

保留次數限制（`LOADTEST_KEEP_RATE_LIMIT=1`）時，同一個 IP 一分鐘超過 20 次登入就回 429，防暴力破解的機制有效。
因為壓測的虛擬使用者都從 127.0.0.1 連線，一般壓測時會關掉這層限制。

## 注意

本機硬體跟 Render 不同，數字**不等於線上承載量**，看的是相同設定下的相對結果和瓶頸位置。
