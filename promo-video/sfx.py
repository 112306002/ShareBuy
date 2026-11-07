# ShareBuy 一筆畫動畫：暫用音效合成程式（v2 節奏，31 秒）
# 用 numpy 直接算出聲波，不使用任何音檔素材：
#   馬林巴琴（變形時）、鉛筆沙沙聲（畫線時）、小 tick（廣告卡片彈出）、鈴聲「叮」（字標、金點）、低音量節拍底
# 執行：python3 sfx.py  → 產生 audio.wav（需 numpy，並和 timemap.py 放在同一資料夾）
import numpy as np, wave
from timemap import to_new as T
sr=44100; D=31.0; out=np.zeros(int(sr*D))
def add(sig,t,g=1.0):
    i=int(t*sr); n=min(len(sig),len(out)-i); out[i:i+n]+=sig[:n]*g
def marimba(f,dur=1.2):
    t=np.arange(int(sr*dur))/sr
    s=np.sin(2*np.pi*f*t)*np.exp(-t*6)+0.35*np.sin(2*np.pi*f*3.99*t)*np.exp(-t*22)+0.12*np.sin(2*np.pi*f*10*t)*np.exp(-t*60)
    return s*np.minimum(1,t/0.002)
def bell(f,dur=2.0):
    t=np.arange(int(sr*dur))/sr
    return (np.sin(2*np.pi*f*t)+0.5*np.sin(2*np.pi*f*2.76*t)*np.exp(-t*3)+0.25*np.sin(2*np.pi*f*5.4*t)*np.exp(-t*6))*np.exp(-t*2.5)*np.minimum(1,t/0.003)
rng=np.random.default_rng(3)
def pencil(t0,t1,g=0.05,rate=9):
    n=int((t1-t0)*sr); t=np.arange(n)/sr
    x=np.diff(np.concatenate([[0],rng.standard_normal(n)])); x=np.convolve(x,np.ones(6)/6,'same')
    env=(0.55+0.45*np.abs(np.sin(np.pi*rate*t)))*np.minimum(1,t/0.05)*np.minimum(1,(t[-1]-t+1e-9)/0.08)
    add(x*env,t0,g)
def tick(t0):
    t=np.arange(int(sr*0.08))/sr; add(np.sin(2*np.pi*1800*t)*np.exp(-t*70),t0,0.12)
C4,E4,G4,A4,C5,E5,G5,A5,C6,E6,G6=261.6,329.6,392,440,523.3,659.3,784,880,1046.5,1318.5,1568
# 節拍底（每 0.5 秒一下）
pat=[C4,G4,E4,G4,A4,E4,C4,E4]; bt=0.5
for i in range(int(30.4/bt)):
    tt=i*bt
    if T(31.0)<tt<T(32.0): continue
    add(marimba(pat[i%8]/2,0.9),tt,0.10)
    if i%2==0: add(marimba(pat[(i//2)%8]/4,1.2),tt,0.12)
# 以下時間都寫「動畫原始時間軸」的秒數，T() 會換算成 v2 影片的秒數
for s,e in [(0,1.0),(13.0,14.1),(18.0,19.1),(23.0,24.1),(27.4,29.0),(32.0,33.9),(36.8,38.1)]: pencil(T(s),T(e))
pencil(T(7.0),T(9.2),0.09,16)
for tm in [1.0,1.7,2.3,2.8,3.2,3.55,3.85,4.1,4.32,4.52,4.7,4.86,5.0,5.13,5.25,5.36,5.46]: tick(T(tm))
for tm,f in [(9.2,C5),(10.6,E5),(12.0,E5),(17.0,G5),(22.0,A5),(27.4,C5),(27.7,E5),(28.0,G5),(28.3,C6),(31.0,G4),(36.85,C5),(37.1,E5)]: add(marimba(f),T(tm),0.45)
add(bell(E6),T(33.9),0.18); add(bell(C6),T(34.4),0.28); add(bell(G6),T(34.42),0.12); add(bell(C6*1.5),T(36.0),0.22)
fo=int(sr*0.8); out[-fo:]*=np.linspace(1,0,fo); out=out/np.max(np.abs(out))*0.85
w=wave.open('audio.wav','wb'); w.setnchannels(1); w.setsampwidth(2); w.setframerate(sr); w.writeframes((out*32767).astype(np.int16).tobytes()); w.close()
