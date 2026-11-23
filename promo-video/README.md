# ShareBuy 宣傳影片：一筆畫動畫

畢業專題發表前的社群宣傳影片（直式 9:16，1080×1920，30fps）裡的一筆畫動畫段落。

## 檔案

| 檔案 | 用途 |
| --- | --- |
| `index.html` | 第一段（分鏡 1–8，31 秒）動畫本體（SVG + JavaScript）。用瀏覽器直接打開會循環播放 |
| `part2.html` | 第二段（分鏡 9–18，約 119 秒），接在第一段最後一格之後。用瀏覽器直接打開會循環播放 |
| `timemap.py` | 第一段的節奏：把輸出時間對應到動畫時間軸（目前為 v2，31 秒） |
| `render.py` | 把動畫一格一格截圖並輸出成 MP4 |
| `compose.py` | 把 `ui/` 裡的錄屏剪輯、加速後貼進手機螢幕，輸出有聲成品 `part2_final.mp4` |
| `koc_badge.py` | 鏡 10b：把 KOC 主畫面截圖加上紫線圈，輸出 `ui/10b-koc.mp4`（compose 前先跑） |
| `sound.py` | 第二段的配樂與音效（程式合成，60 BPM、C 大調馬林巴琴，接續第一段的節拍） |

字標圖片沿用 `frontend/src/assets/ShareBuy.png`，配色沿用 `frontend/src/index.css` 的主題色。

## 預覽

用 Chrome 打開 `promo-video/index.html` 或 `promo-video/part2.html` 即可。
`part2.html?guide` 會在手機螢幕區顯示錄屏對位框。

## 要改的地方

第一段（`index.html`）：

- 字幕文字與時間：`index.html` 裡的 `SUBS`，格式為 `[開始秒, 結束秒, 中文, 英文]`，英文字幕顯示在中文下方、字比較小
- 線條圖形（手機、小店、相機、購物車、愛心）：`index.html` 裡的 `shapes` 區塊
- 各段長短：`timemap.py` 的 `P`，以及 `index.html` 播放模式裡的 `TIMEMAP`（兩邊要一致）

第二段（`part2.html`，設定都集中在 `<script>` 最上面）：

- 各鏡頭開始秒數：`T9`、`T10`、`T10A`、`T10B`…`T18`（後面所有時間都由它們推算；`sound.py` 開頭的同名常數要一起改）
- UI 錄屏時段：`SCREENS`

- 發表會日期、地點：`EVENT`
- 貼文卡片上的示範優惠碼：`COUPON`
- 手機框外的身分標籤（消費者／KOC／朋友）：`ROLES`
- 字幕：`SUBS`，格式為 `[開始秒, 結束秒, 中文, 英文]`（中英文的 `*Earn*` 這種寫法都會變金色斜體）
- 點擊圈：`CLICKS`，錄好 UI 畫面後依實際按鈕位置調整秒數 `t` 和高度 `y`
- 金色括號（優惠碼、成交、分潤）：`HIGHLIGHTS`
- 第二段的時間軸就是輸出秒數，不經過 `timemap`

## 第二段的流程

情境：某天隨手買了一樣東西 → 用了一陣子覺得意外地好用 → 看到 KOC 計畫並申請 → 審核通過成為 KOC → 剛好它正在找人推薦 → 申請 → 優惠碼 → 分享 → 上傳連結 → 朋友用碼下單（朋友也喜歡，兩支手機繞成一圈）→ 分潤 → 團隊與發表資訊。

「只有買過的人才能申請推廣」不直接講，只靠畫面呈現（接案申請列表裡就是剛買的商品），並在加分段用一句字幕帶出：「每一則推薦，都來自真的用過的人」。

## 第二段的 UI 鏡頭

手機框內是白色螢幕，錄屏放在剪輯軟體的上層，對齊螢幕區域即可：

- 螢幕區域：x 284、y 314、寬 512、高 1092（以 1080×1920 為準），圓角 46
- 點擊圈、金色括號都畫在框外，不會被錄屏蓋住；要畫在螢幕裡的圈（鏡 10b 的身分別、鏡 12 的優惠碼）由 `koc_badge.py` 和 `compose.py` 的 `rings` 處理

| 鏡 | 錄屏放在 part2 的時間 | 內容 | 帳號 |
| --- | --- | --- | --- |
| 9 | 1.3–13.3 秒 | 商城 → 商品頁 → 加入購物車 → 結帳 → 付款完成 | 新帳號（還不是 KOC） |
| 10a | 18.0–33.7 秒 | KOC 介紹頁 `/koc-intro` → 立即免費申請 → 填表送出 | 同一帳號 |
| 10b | 33.9–37.5 秒 | KOC 主畫面截圖 `ui/10b-koc.jpg`，紫線圈住「身分別 KOC」（`python3 koc_badge.py` 產生 `ui/10b-koc.mp4`） | 同一帳號（已通過） |
| 11 | 37.5–約 45.5 秒 | 接案中心「接案申請」，裡面是剛買的商品 → 任務 → 申請 | KOC |
| 12 | 約 45.6–54.0 秒 | 任務詳情：專屬優惠碼，用金色手繪線圈起來（`compose.py` 的 `rings`） | KOC |
| 13a | 54.1–67.9 秒 | AI 文案審核：文案撰寫區 → 貼上文案 → AI 文案檢測 → 風險句子、可以改用的說法（紫線圈）→ 儲存草稿 | KOC |
| 14 | 74.8–78.9 秒 | 同一個任務詳情的「上傳作品」：貼上連結 → 確認上傳 → 推廣中 | KOC |
| 16 | 84.9–90.9 秒 | 商品頁 → 立即訂購 → 貼上優惠碼 → 套用（折抵 NT$20、總額 NT$309，金括號） | 朋友（另一個帳號） |
| 17 | 97.0–103.2 秒 | 任務詳情往下捲：目前累積分潤 → 本月累進式分潤 → 推廣效益分析（金括號） | KOC |

10a 到 12 是同一段連續的白色螢幕，可以剪成一條錄屏，也可以分段接上。

錄製順序要照故事走：新帳號買東西 → 把訂單設成「已完成」→ 申請 KOC → 用管理員帳號通過 → 錄通知頁與接案申請 → 確認代言任務申請已通過（廠商審核或自動通過）→ 錄優惠碼與上傳連結。

錄屏注意：KOC 示範帳號要先有一筆**已完成**（`order_status='completed'`）的訂單，且該商品有進行中的代言活動，「接案申請」才會出現任務；鏡 9 買的商品要和鏡 11 申請的是同一個。

## 輸出成 MP4

需要 Python 3、Playwright（含 Chromium）和 ffmpeg。在 `promo-video/` 裡執行：

```bash
python3 render.py 0 31 animation.mp4             # 第一段
python3 render.py 0 119.15 part2.mp4 part2.html    # 第二段
```

參數依序是開始秒數、結束秒數、輸出檔名，以及要輸出的頁面（省略時為 `index.html`）。此指令只輸出畫面。兩段直接首尾相接即為完整約 120 秒動畫。

第二段的聲音（只需要 numpy）：

```bash
python3 sound.py part2_audio.wav
ffmpeg -i part2.mp4 -i part2_audio.wav -c:v copy -c:a aac -b:a 192k -shortest part2_sound.mp4
```

`sound.py` 開頭的 `T10`…`T18` 要和 `part2.html` 一致；改了點擊圈等時間，`sound.py`「事件」段落也要一起改。

貼上 UI 錄屏（錄屏放在 `ui/`，不進版控）：

```bash
python3 compose.py --map     # 列出錄屏裡的點擊等時間點換算到 part2 的秒數，用來填 CLICKS / HIGHLIGHTS
python3 compose.py           # 輸出 part2_final.mp4（需要先有 part2.mp4 和 part2_audio.wav）
```

每個 UI 鏡頭在 `compose.py` 的 `SHOTS` 裡設定：錄屏從第幾秒剪到第幾秒、加速倍率、底部要裁掉的瀏覽器工具列高度。

合成完整成片（第一段＋第二段，約 150 秒）：

```bash
python3 render.py 0 31 animation.mp4             # 第一段畫面
python3 sfx.py                                   # 第一段聲音 → audio.wav
ffmpeg -i animation.mp4 -i audio.wav -map 0:v -map 1:a -c:v copy -c:a aac -b:a 192k -ac 2 -shortest part1_final.mp4
printf "file 'part1_final.mp4'\nfile 'part2_final.mp4'\n" > list.txt
ffmpeg -f concat -safe 0 -i list.txt -c copy ShareBuy_宣傳影片_完整版.mp4
```

`-ac 2` 不能省：`sfx.py` 輸出的是單聲道，`sound.py` 是雙聲道，兩段聲道數不同的話用 `-c copy` 接起來，第二段的聲音可能會出問題。

字幕字體為 Noto Serif CJK TC，輸出前請確認電腦已安裝，否則會換成系統字體。

輸出的影片檔不要推上 git（檔案大），放在雲端硬碟分享即可。
