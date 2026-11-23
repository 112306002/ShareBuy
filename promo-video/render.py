import sys, subprocess, os
from timemap import to_orig
from playwright.sync_api import sync_playwright
# 用法：python3 render.py 開始秒 結束秒 輸出檔 [頁面，預設 index.html]
# index.html 的時間會經過 timemap 換算；其他頁面（例如 part2.html）直接用輸出秒數
a,b,out=float(sys.argv[1]),float(sys.argv[2]),sys.argv[3]
page=sys.argv[4] if len(sys.argv)>4 else 'index.html'
tmap=to_orig if page=='index.html' else (lambda t:t)
tmp=out[:-4]+'.part.mp4'
ff=subprocess.Popen(['ffmpeg','-y','-loglevel','error','-f','image2pipe','-framerate','30','-c:v','mjpeg','-i','-',
  '-c:v','libx264','-crf','18','-preset','veryfast','-pix_fmt','yuv420p','-r','30',tmp],stdin=subprocess.PIPE)
with sync_playwright() as p:
    br=p.chromium.launch(); pg=br.new_page(viewport={'width':1080,'height':1920})
    pg.goto('file://'+os.path.abspath(page)+'?render'); pg.wait_for_function('window.ready===true'); pg.evaluate('document.fonts.ready')
    n=round((b-a)*30)
    for i in range(n):
        # 第二個參數＝輸出秒數（index.html 的 OUT_SUBS 用）
        pg.evaluate(f'render({tmap(a+i/30):.5f},{a+i/30:.5f})'); ff.stdin.write(pg.screenshot(type='jpeg',quality=92))
    br.close()
ff.stdin.close()
if ff.wait()==0: os.rename(tmp,out); print('ok',out,n)
else: sys.exit('ffmpeg 輸出失敗：'+out)
