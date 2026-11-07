# ShareBuy 宣傳影片：一筆畫動畫

畢業專題發表前的社群宣傳影片（直式 9:16，1080×1920，30fps）裡的一筆畫動畫段落。

## 檔案

| 檔案 | 用途 |
| --- | --- |
| `index.html` | 動畫本體（SVG + JavaScript）。用瀏覽器直接打開會循環播放 |
| `timemap.py` | 影片節奏：把輸出時間對應到動畫時間軸（目前為 v2，31 秒） |
| `render.py` | 把動畫一格一格截圖並輸出成 MP4 |
| `sfx.py` | 用程式合成暫用音效（馬林巴琴、鉛筆聲、叮），輸出 `audio.wav`，需 numpy |

字標圖片沿用 `frontend/src/assets/ShareBuy.png`，配色沿用 `frontend/src/index.css` 的主題色。

## 預覽

用 Chrome 打開 `promo-video/index.html` 即可。

## 要改的地方

- 字幕文字與時間：`index.html` 裡的 `SUBS`
- 線條圖形（手機、小店、相機、購物車、愛心）：`index.html` 裡的 `shapes` 區塊
- 各段長短：`timemap.py` 的 `P`，以及 `index.html` 播放模式裡的 `TIMEMAP`（兩邊要一致）

## 輸出成 MP4

需要 Python 3、Playwright（含 Chromium）和 ffmpeg。在 `promo-video/` 裡執行：

```bash
python3 render.py 0 31 animation.mp4
```

三個參數依序是開始秒數、結束秒數、輸出檔名。此指令只輸出畫面。聲音用 `python3 sfx.py` 產生 `audio.wav`，再合併：

```bash
ffmpeg -i animation.mp4 -i audio.wav -map 0:v -map 1:a -c:v copy -c:a aac -shortest final.mp4
```

輸出的影片檔不要推上 git（檔案大），放在雲端硬碟分享即可。
