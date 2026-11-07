import sys, subprocess, os
from timemap import to_orig
from playwright.sync_api import sync_playwright
a,b,out=float(sys.argv[1]),float(sys.argv[2]),sys.argv[3]
tmp=out[:-4]+'.part.mp4'
ff=subprocess.Popen(['ffmpeg','-y','-loglevel','error','-f','image2pipe','-framerate','30','-c:v','mjpeg','-i','-',
  '-c:v','libx264','-crf','18','-preset','veryfast','-pix_fmt','yuv420p','-r','30',tmp],stdin=subprocess.PIPE)
with sync_playwright() as p:
    br=p.chromium.launch(); pg=br.new_page(viewport={'width':1080,'height':1920})
    pg.goto('file://'+os.path.abspath('index.html')+'?render'); pg.wait_for_function('window.ready===true'); pg.evaluate('document.fonts.ready')
    n=round((b-a)*30)
    for i in range(n):
        pg.evaluate(f'render({to_orig(a+i/30):.5f})'); ff.stdin.write(pg.screenshot(type='jpeg',quality=92))
    br.close()
ff.stdin.close()
if ff.wait()==0: os.rename(tmp,out); print('ok',out,n)
