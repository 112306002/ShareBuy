"""
鏡 10b：KOC 主畫面截圖＋紫色一筆畫圈住「身分別 KOC」，輸出 ui/10b-koc.mp4 給 compose.py 用。

審核通過的通知頁沒有畫面，所以改用 KOC 主畫面截圖（ui/10b-koc.jpg），
在第 START 秒開始用手繪紫線把身分別標籤圈起來（和 part2.html 的鈴鐺「叮」同時）。

用法（在 promo-video/ 裡）：python3 koc_badge.py
需要 Playwright（含 Chromium）和 ffmpeg。
"""
import base64, math, os, subprocess
from playwright.sync_api import sync_playwright

SRC, OUT = 'ui/10b-koc.jpg', 'ui/10b-koc.mp4'
DUR, FPS = 3.6, 30
START, DRAW = 0.45, 0.6           # 圈圈開始畫的秒數、畫多久（T10B+0.45 ～ +1.05）
W, H = 960, 2120                  # 2 倍解析度，compose.py 會縮成 480×1060
SHOT_W, SHOT_H = 1179, 2007       # 截圖原始尺寸
BADGE = (415, 106, 527, 188)      # 截圖裡「身分別 KOC」標籤的範圍（截圖像素）

k = W / SHOT_W
top = (H - SHOT_H * k) / 2        # 上下置中
cx = (BADGE[0] + BADGE[2]) / 2 * k
cy = (BADGE[1] + BADGE[3]) / 2 * k + top
rx = (BADGE[2] - BADGE[0]) / 2 * k + 26
ry = (BADGE[3] - BADGE[1]) / 2 * k + 18

# 手繪感的圈：從右上起筆，繞一圈多一點，半徑慢慢變大，結尾超出起點
pts = []
a0, a1, tilt = -0.55, 2 * math.pi + 0.35, math.radians(-5)
for i in range(81):
    a = a0 + (a1 - a0) * i / 80
    g = 1 + 0.08 * i / 80
    x, y = rx * g * math.cos(a), ry * g * math.sin(a)
    pts.append((cx + x * math.cos(tilt) - y * math.sin(tilt), cy + x * math.sin(tilt) + y * math.cos(tilt)))
d = 'M' + ' L'.join(f'{x:.1f} {y:.1f}' for x, y in pts)

img = base64.b64encode(open(SRC, 'rb').read()).decode()
html = f'''<!doctype html><html><head><style>html,body{{margin:0;background:#F4F3F9}}</style></head><body>
<svg width="{W}" height="{H}" xmlns="http://www.w3.org/2000/svg">
  <defs>
    <filter id="ink" x="-10%" y="-10%" width="120%" height="120%">
      <feTurbulence type="fractalNoise" baseFrequency="0.035" numOctaves="2" seed="3"/>
      <feDisplacementMap in="SourceGraphic" scale="5" xChannelSelector="R" yChannelSelector="G"/>
    </filter>
    <linearGradient id="fadeB" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0" stop-color="#F4F3F9" stop-opacity="0"/><stop offset="1" stop-color="#F4F3F9"/>
    </linearGradient>
  </defs>
  <rect width="{W}" height="{H}" fill="#F4F3F9"/>
  <image href="data:image/jpeg;base64,{img}" x="0" y="{top:.1f}" width="{W}" height="{SHOT_H * k:.1f}"/>
  <rect x="0" y="{top + SHOT_H * k - 160:.1f}" width="{W}" height="161" fill="url(#fadeB)"/>
  <path id="ring" d="{d}" fill="none" stroke="#6E64AF" stroke-width="9" stroke-linecap="round"
        stroke-linejoin="round" pathLength="1" stroke-dasharray="1 1" stroke-dashoffset="1" filter="url(#ink)"/>
</svg></body></html>'''
os.makedirs('build', exist_ok=True)
open('build/koc_badge.html', 'w').write(html)

ease = lambda p: 1 - (1 - p) ** 3
ff = subprocess.Popen(['ffmpeg', '-y', '-loglevel', 'error', '-f', 'image2pipe', '-framerate', str(FPS), '-c:v', 'png', '-i', '-',
                       '-c:v', 'libx264', '-crf', '12', '-preset', 'veryfast', '-pix_fmt', 'yuv420p', OUT], stdin=subprocess.PIPE)
with sync_playwright() as p:
    br = p.chromium.launch(); pg = br.new_page(viewport={'width': W, 'height': H})
    pg.goto('file://' + os.path.abspath('build/koc_badge.html'))
    for i in range(round(DUR * FPS)):
        prog = ease(min(max((i / FPS - START) / DRAW, 0), 1))
        pg.evaluate(f"document.getElementById('ring').setAttribute('stroke-dashoffset', {1 - prog:.4f})")
        ff.stdin.write(pg.screenshot(type='png'))
    br.close()
ff.stdin.close(); ff.wait()
print('ok', OUT)
