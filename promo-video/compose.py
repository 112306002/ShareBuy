"""
把 UI 錄屏剪輯、加速後貼進 part2 的手機螢幕，輸出有聲成品。

用法（在 promo-video/ 裡）：
  python3 compose.py            # 輸出 part2_final.mp4（需要先有 part2.mp4、part2_audio.wav）
  python3 compose.py --map      # 只列出 MARKS 在成品裡的秒數（用來填 part2.html 的 CLICKS / HIGHLIGHTS）

錄屏放在 promo-video/ui/（不進版控）。需要 ffmpeg 和 numpy。
"""
import os, sys, subprocess
import numpy as np

# 螢幕區域（和 part2.html 的 screen 一致）：x284 y314 512×1092；錄屏四周留白 16px，上下置中
# 點擊圈的 y ＝ 錄屏 y × 480/886 ＋ 330 ＋ (1060 − 裁切後內容高 × 480/886) / 2
BOX_X, BOX_Y, W, H = 300, 330, 480, 1060
RADIUS = 30
FADE = 0.3

# 每個 UI 鏡頭：at = 錄屏在 part2 裡開始的秒數
# segments = (檔案, 從第幾秒, 到第幾秒, 速度倍率, 底部裁掉的像素＝瀏覽器工具列[, 最後一格停留秒數])
# marks = (說明, 檔案, 原始錄屏裡的秒數) → --map 會換算成 part2 的秒數
# rings = 畫在螢幕裡的手繪圈：t＝開始畫的 part2 秒數，cx/cy/rx/ry＝螢幕座標（480×1060，左上角＝螢幕左上角）
#         選填 n（形狀：2＝橢圓，4＝圓角方框）、tilt（傾斜角度）、grow（收筆時半徑多放大多少）、until（圈消失的 part2 秒數，預設到鏡頭結束）
SHOTS = {
    '09': {
        'at': 1.3,
        'segments': [
            ('ui/9-1.mov', 0.00, 0.45, 0.6, 110),       # 商城列表（放慢一點讓觀眾看清楚）
            ('ui/9-1.mov', 1.55, 4.45, 1.0, 110),       # 商品頁：選紅色、一入 → 立即訂購
            ('ui/9-1.mov', 4.50, 5.20, 1.0, 250, 0.8),  # 結帳頁：付款詳情（停一下，看得到總額）
            ('ui/9-2.mov', 0.00, 0.45, 1.0, 250),       # 確認並支付 → 處理中
            ('ui/9-2.mov', 1.60, 4.45, 1.0, 250),       # 綠界：選 iPASS MONEY → 前往付款
            ('ui/9-2.mov', 4.45, 5.10, 1.0, 250),       # 交易資料傳輸中
            ('ui/9-2.mov', 14.50, 16.20, 1.0, 260, 1.2),# 確認付款結果 → 付款成功（跳過約 10 秒的等待，最後停住）
        ],
        'marks': [
            ('點商品', 'ui/9-1.mov', 0.45), ('選紅色', 'ui/9-1.mov', 2.60), ('選一入', 'ui/9-1.mov', 3.20),
            ('立即訂購', 'ui/9-1.mov', 4.35), ('選 iPASS', 'ui/9-2.mov', 2.15), ('前往付款', 'ui/9-2.mov', 4.35),
            ('付款成功出現', 'ui/9-2.mov', 14.75),
        ],
    },
    # 鏡 10a：KOC 介紹 → 立即免費申請 → 填表 → 送出（10a.mov 介紹頁＋空白表單，10b.mov 填好的表單送出）
    '10a': {
        'at': 18.0,
        'segments': [
            ('ui/10a.mov', 0.30, 1.20, 1.0, 110),   # 商城的 KOC 橫幅 → 看看怎麼開始
            ('ui/10a.mov', 1.30, 2.60, 1.0, 110),   # KOC 介紹頁開頭：想透過分享好物，獲得額外回饋嗎？
            ('ui/10a.mov', 2.60, 4.90, 1.0, 110, 1.5),  # KOC 是什麼？原速捲到「KOC（就是你！）真的用過、願意分享的一般人」，停住
            ('ui/10a.mov', 4.90, 5.50, 1.0, 110),   # 「其實你已經在當 KOC 了」
            ('ui/10a.mov', 5.50, 6.50, 2.0, 110),   # 捲到「在 ShareBuy 怎麼開始？」
            ('ui/10a.mov', 6.50, 10.50, 1.3, 110),  # 四個步驟：免費申請 → 等待開通 → 挑商品領優惠碼 → 分享獲得回饋
            ('ui/10a.mov', 10.50, 13.25, 2.0, 110), # 加入有什麼好處、常見問題
            ('ui/10a.mov', 13.25, 14.25, 1.0, 110), # 底部「立即免費申請」
            ('ui/10a.mov', 14.30, 15.20, 1.0, 110), # 申請表（帶入 email）
            ('ui/10b.mov', 0.20, 2.90, 1.2, 110),   # 填好的表單 → 確認送出申請 → 申請已送出
        ],
        'marks': [
            ('看看怎麼開始', 'ui/10a.mov', 1.12), ('立即免費申請', 'ui/10a.mov', 14.15),
            ('確認送出申請', 'ui/10b.mov', 1.45), ('申請已送出', 'ui/10b.mov', 1.90),
        ],
        # 紫線：「KOC（就是你！）」卡片（10a.mov 第 4.9 秒 x24–864、y640–1090）
        'rings': [{'t': 22.7, 'until': 24.2, 'cx': 240, 'cy': 543, 'rx': 226, 'ry': 128, 'n': 4, 'tilt': 0, 'grow': 0.03}],
    },
    # 鏡 10b：KOC 主畫面截圖＋紫線圈「身分別 KOC」（由 koc_badge.py 從 ui/10b-koc.jpg 產生）
    '10b': {
        'at': 33.85,
        'segments': [('ui/10b-koc.mp4', 0.0, 3.6, 1.0, 0)],
        'marks': [],
    },
    # 鏡 11–12：接案申請（剛買的旅行枕）→ 同意條款 → 申請成功 → 上傳作品 → 任務詳情的專屬優惠碼（金線圈起來）
    '11': {
        'at': 37.45,
        'segments': [
            ('ui/11.mov', 0.60, 2.60, 1.0, 110, 3.0),  # 我的接案：捲到剛買的旅行枕，停住
            ('ui/11.mov', 2.60, 3.25, 1.0, 110),    # 申請案件
            ('ui/11.mov', 3.30, 8.70, 3.5, 110),    # 申請分享任務：條款快速捲過
            ('ui/11.mov', 8.70, 12.10, 1.0, 110),   # 勾兩個同意 → 確認並申請任務 → 已申請成功
            ('ui/12.mov', 0.35, 1.00, 1.0, 110),    # 上傳作品分頁 → 上傳作品連結
            ('ui/12.mov', 2.95, 4.85, 1.0, 110, 3.38),  # 任務詳情：專屬優惠碼 → 複製推廣連結（跳過載入，最後一格停住）
        ],
        'marks': [
            ('申請案件', 'ui/11.mov', 3.20), ('勾選第一項', 'ui/11.mov', 9.35), ('勾選第二項', 'ui/11.mov', 9.85),
            ('確認並申請任務', 'ui/11.mov', 10.80), ('申請成功', 'ui/11.mov', 11.20),
            ('上傳作品連結', 'ui/12.mov', 0.97), ('優惠碼出現', 'ui/12.mov', 2.95), ('複製推廣連結', 'ui/12.mov', 3.95),
        ],
        # 紫線：旅行枕卡片（11.mov 第 2.6 秒 x70–815、y620–1390）；金線：優惠碼 KOC00022-348（12.mov 裡 x122–366、y716）
        'rings': [{'t': 40.55, 'until': 42.45, 'cx': 240, 'cy': 619, 'rx': 214, 'ry': 214, 'n': 4, 'tilt': 0, 'grow': 0.03},
                  {'t': 48.89, 'cx': 127, 'cy': 461, 'rx': 76, 'ry': 26, 'color': '#A8803A'}],
    },
    # 鏡 13a：AI 文案審核：文案撰寫區 → 貼上文案 → AI 文案檢測 → 風險句子＋修改建議 → 儲存草稿
    '13a': {
        'at': 54.05,
        'segments': [
            ('ui/13a-1.mov', 2.60, 3.48, 1.0, 110),        # 任務頁：文案撰寫區·AI 文案檢測
            ('ui/13a-1.mov', 6.40, 7.40, 1.0, 110),        # 貼上文案
            ('ui/13a-1.mov', 8.60, 11.15, 1.5, 300),       # 收鍵盤 → AI 文案檢測（裁掉 Safari 工具列）
            ('ui/13a-2.mov', 0.00, 3.00, 1.5, 110, 1.8),   # 檢測結果：高風險·4 處要確認，停在兩句涉及醫療效能的句子
            ('ui/13a-2.mov', 3.00, 12.50, 3.0, 110),       # 快速捲過 AI 判定、整體評估
            ('ui/13a-2.mov', 12.50, 12.90, 1.0, 110, 1.6), # 停在修改建議、可以改用的說法
            ('ui/13a-2.mov', 12.90, 14.15, 1.0, 110),      # 儲存草稿 → 草稿已成功儲存
        ],
        'marks': [
            ('文案撰寫區', 'ui/13a-1.mov', 3.45), ('貼上', 'ui/13a-1.mov', 6.95), ('AI 文案檢測', 'ui/13a-1.mov', 10.95),
            ('檢測結果', 'ui/13a-2.mov', 0.00), ('快速捲動', 'ui/13a-2.mov', 3.00), ('可以改用的說法', 'ui/13a-2.mov', 12.50),
            ('儲存草稿', 'ui/13a-2.mov', 12.95), ('儲存成功', 'ui/13a-2.mov', 13.50),
        ],
        # 紫線：兩句涉及醫療效能的句子（13a-2 第 3 秒 x120–780、y510–800）；可以改用的說法（第 12.8 秒 x90–800、y626–824）
        'rings': [
            {'t': 59.65, 'until': 61.43, 'cx': 244, 'cy': 428, 'rx': 205, 'ry': 98, 'n': 4, 'tilt': 0, 'grow': 0.03},
            {'t': 65.05, 'until': 66.60, 'cx': 241, 'cy': 465, 'rx': 215, 'ry': 70, 'n': 6, 'tilt': 0, 'grow': 0.03},
        ],
    },
    # 鏡 14：同一個任務頁的上傳區 → 貼上 IG 連結 → 確認上傳作品連結 → 回到我的接案「推廣中」
    '14': {
        'at': 74.75,
        'segments': [
            ('ui/14.mov', 1.90, 3.70, 1.0, 110),    # 輸入框 → 貼上連結
            ('ui/14.mov', 4.30, 5.40, 1.0, 110),    # 收鍵盤 → 確認上傳作品連結
            ('ui/14.mov', 8.60, 9.80, 1.0, 110),    # 推廣中：旅行好夥伴促銷、目前累積分潤
        ],
        'marks': [('貼上', 'ui/14.mov', 3.40), ('確認上傳作品連結', 'ui/14.mov', 4.68), ('推廣中', 'ui/14.mov', 8.60)],
    },
    # 鏡 16：朋友帳號（消費者）→ 立即訂購 → 結帳頁貼上優惠碼 → 套用 → 折抵 NT$20、總額 NT$309
    '16': {
        'at': 84.85,
        'segments': [
            ('ui/16.mov', 0.00, 1.45, 1.0, 110),    # 商品頁（藍色、一入）→ 立即訂購
            ('ui/16.mov', 1.50, 2.60, 1.5, 110),    # 結帳頁付款詳情 → 點輸入優惠碼
            ('ui/16.mov', 2.60, 4.30, 1.5, 110),    # 鍵盤 → 貼上 KOC00022-348
            ('ui/16.mov', 4.30, 5.50, 1.5, 110),    # 套用
            ('ui/16.mov', 5.50, 6.15, 1.0, 110),    # 套用成功
            ('ui/16.mov', 7.75, 9.00, 1.0, 110),    # 收鍵盤後的付款詳情：優惠碼折抵 −NT$20、總付款金額 NT$309
        ],
        'marks': [('立即訂購', 'ui/16.mov', 1.35), ('點輸入框', 'ui/16.mov', 2.60), ('貼上', 'ui/16.mov', 4.05),
                  ('套用', 'ui/16.mov', 5.40), ('套用成功', 'ui/16.mov', 5.75), ('付款詳情', 'ui/16.mov', 7.75)],
    },
    # 鏡 17：任務詳情往下捲：目前累積分潤 NT$5 → 本月累進式分潤 → 推廣效益分析（有效訂單 1、累積分潤 NT$5）
    '17': {
        'at': 96.95,
        'segments': [
            ('ui/17.mov', 0.00, 1.20, 1.0, 110),        # 任務詳情上方：優惠碼、目前累積分潤 NT$5
            ('ui/17.mov', 1.20, 7.60, 3.0, 110),        # 快速捲過本月累進式分潤
            ('ui/17.mov', 7.60, 8.49, 1.0, 110, 1.98),  # 推廣效益分析，最後一格停住
        ],
        'marks': [('推廣效益分析', 'ui/17.mov', 7.60)],
        # 有效訂單數 1、累積分潤 NT$5 兩張卡（17.mov 最後一格 x130–757、y1340–1495）
        'rings': [{'t': 101.15, 'cx': 240, 'cy': 843, 'rx': 222, 'ry': 47, 'n': 4, 'tilt': 0, 'grow': 0.03, 'color': '#A8803A'}],
    },
}

RING_DRAW = 0.6   # 圈圈畫多久（秒）

def render_ring(name, i, ring, end):
    """用和 part2.html 一樣的手繪抖動濾鏡畫一個圈，輸出帶透明度的 mov（2 倍解析度）。"""
    import math
    from playwright.sync_api import sync_playwright
    cx, cy, rx, ry = ring['cx'] * 2, ring['cy'] * 2, ring['rx'] * 2, ring['ry'] * 2
    n, grow = ring.get('n', 2), ring.get('grow', 0.08)
    pts, a0, a1, tilt = [], -0.55, 2 * math.pi + 0.35, math.radians(ring.get('tilt', -4))
    sp = lambda v: math.copysign(abs(v) ** (2 / n), v)
    for k in range(121):
        a = a0 + (a1 - a0) * k / 120; g = 1 + grow * k / 120
        x, y = rx * g * sp(math.cos(a)), ry * g * sp(math.sin(a))
        pts.append((cx + x * math.cos(tilt) - y * math.sin(tilt), cy + x * math.sin(tilt) + y * math.cos(tilt)))
    d = 'M' + ' L'.join(f'{x:.1f} {y:.1f}' for x, y in pts)
    html = (f'<html><body style="margin:0;background:transparent"><svg width="{W*2}" height="{H*2}" xmlns="http://www.w3.org/2000/svg">'
            '<defs><filter id="ink" x="-10%" y="-10%" width="120%" height="120%">'
            '<feTurbulence type="fractalNoise" baseFrequency="0.035" numOctaves="2" seed="3"/>'
            '<feDisplacementMap in="SourceGraphic" scale="5" xChannelSelector="R" yChannelSelector="G"/></filter></defs>'
            f'<path id="r" d="{d}" fill="none" stroke="{ring.get("color", "#6E64AF")}" stroke-width="9" stroke-linecap="round" '
            'stroke-linejoin="round" pathLength="1" stroke-dasharray="1 1" stroke-dashoffset="1" filter="url(#ink)"/></svg></body></html>')
    page, out = f'build/ring{name}_{i}.html', f'build/ring{name}_{i}.mov'
    open(page, 'w').write(html)
    ff = subprocess.Popen(['ffmpeg', '-y', '-loglevel', 'error', '-f', 'image2pipe', '-framerate', '30', '-c:v', 'png', '-i', '-',
                           '-c:v', 'qtrle', '-pix_fmt', 'argb', out], stdin=subprocess.PIPE)
    with sync_playwright() as p:
        br = p.chromium.launch(); pg = br.new_page(viewport={'width': W * 2, 'height': H * 2})
        pg.goto('file://' + os.path.abspath(page))
        end = ring.get('until', end); nf = round((end - ring['t']) * 30)
        for f in range(nf):
            pr = min(f / 30 / RING_DRAW, 1); pr = 1 - (1 - pr) ** 3
            op = min(1, (nf - f) / 6) if 'until' in ring else 1      # 提早消失的圈最後 0.2 秒淡出
            pg.evaluate(f"const r=document.getElementById('r');r.setAttribute('stroke-dashoffset', {1 - pr:.4f});r.setAttribute('opacity', {op:.3f})")
            ff.stdin.write(pg.screenshot(type='png', omit_background=True))
        br.close()
    ff.stdin.close(); ff.wait()
    return out

def seg_len(seg):
    return (seg[2] - seg[1]) / seg[3] + (seg[5] if len(seg) > 5 else 0)

def duration(shot):
    return sum(seg_len(s) for s in shot['segments'])

def map_time(shot, f, t):
    out = shot['at']
    for seg in shot['segments']:
        sf, a, b, sp = seg[:4]
        if sf == f and a <= t <= b: return out + (t - a) / sp
        out += seg_len(seg)
    return None

def build_shot(name, shot):
    os.makedirs('build', exist_ok=True)
    out = f'build/shot{name}.mp4'
    files = sorted({s[0] for s in shot['segments']})
    args = ['ffmpeg', '-y', '-loglevel', 'error']
    for f in files: args += ['-i', f]
    parts = []
    for i, seg in enumerate(shot['segments']):
        f, a, b, sp, cb = seg[:5]
        hold = f',tpad=stop_mode=clone:stop_duration={seg[5]}' if len(seg) > 5 else ''
        k = files.index(f)
        parts.append(f'[{k}:v]trim={a}:{b},setpts=(PTS-STARTPTS)/{sp},fps=30{hold},crop=iw:ih-{cb}:0:0,'
                     f'scale={W}:-2:flags=lanczos,pad={W}:{H}:0:(oh-ih)/2:white,setsar=1,format=yuv420p[s{i}]')
    n = len(shot['segments'])
    fc = ';'.join(parts) + ';' + ''.join(f'[s{i}]' for i in range(n)) + f'concat=n={n}:v=1:a=0[v]'
    last = 'v'
    for j, ring in enumerate(shot.get('rings', [])):
        args += ['-i', render_ring(name, j, ring, shot['at'] + duration(shot))]
        off = ring['t'] - shot['at']
        fc += (f';[{len(files)+j}:v]scale={W}:{H}:flags=lanczos,format=rgba,setpts=PTS-STARTPTS+{off:.3f}/TB[r{j}]'
               f';[{last}][r{j}]overlay=0:0:eof_action=pass,format=yuv420p[w{j}]'); last = f'w{j}'
    args += ['-filter_complex', fc, '-map', f'[{last}]', '-c:v', 'libx264', '-crf', '14', '-preset', 'veryfast', out]
    subprocess.run(args, check=True)
    return out

def make_mask():
    y, x = np.mgrid[0:H, 0:W]
    cx = np.clip(x, RADIUS, W - 1 - RADIUS); cy = np.clip(y, RADIUS, H - 1 - RADIUS)
    a = (np.hypot(x - cx, y - cy) <= RADIUS).astype(np.uint8) * 255
    with open('build/mask.pgm', 'wb') as fh:
        fh.write(f'P5 {W} {H} 255\n'.encode()); fh.write(a.tobytes())
    return 'build/mask.pgm'

def main():
    if '--map' in sys.argv:
        for name, shot in SHOTS.items():
            print(f'鏡 {name}：{shot["at"]:.2f}–{shot["at"] + duration(shot):.2f} 秒')
            for label, f, t in shot['marks']:
                print(f'  {label}: {map_time(shot, f, t):.2f}')
        return
    clips = {name: build_shot(name, shot) for name, shot in SHOTS.items()}
    mask = make_mask()
    args = ['ffmpeg', '-y', '-loglevel', 'error', '-i', 'part2.mp4', '-i', 'part2_audio.wav', '-loop', '1', '-i', mask]
    for c in clips.values(): args += ['-i', c]
    fc, last = [], '0:v'
    fc.append('[2:v]format=gray,split=%d%s' % (len(clips), ''.join(f'[m{i}]' for i in range(len(clips)))))
    for i, (name, shot) in enumerate(SHOTS.items()):
        d, at = duration(shot), shot['at']
        fc.append(f'[{3+i}:v]format=rgba[c{i}];[c{i}][m{i}]alphamerge=shortest=1,'
                  f'fade=t=in:st=0:d={FADE}:alpha=1,fade=t=out:st={d-FADE:.3f}:d={FADE}:alpha=1,'
                  f'setpts=PTS-STARTPTS+{at}/TB[o{i}]')
        fc.append(f'[{last}][o{i}]overlay={BOX_X}:{BOX_Y}:eof_action=pass[v{i}]'); last = f'v{i}'
    args += ['-filter_complex', ';'.join(fc), '-map', f'[{last}]', '-map', '1:a',
             '-c:v', 'libx264', '-crf', '18', '-preset', 'veryfast', '-pix_fmt', 'yuv420p',
             '-c:a', 'aac', '-b:a', '192k', '-shortest', 'part2_final.mp4']
    subprocess.run(args, check=True)
    print('ok part2_final.mp4')

if __name__ == '__main__':
    main()
