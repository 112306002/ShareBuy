"""
第二段（part2.html，分鏡 9–18）的配樂與音效，全部用程式合成。
風格沿用第一段：60 BPM（每秒一拍）、C 大調馬林巴琴、鉛筆沙沙聲、金色「叮」。
節拍接續第一段（第一段 31 秒，所以這裡從第 31 拍開始算），兩段直接相接不會掉拍。

用法：python3 sound.py part2_audio.wav
只需要 numpy。「事件」段落的時間要和 part2.html 裡的動畫時間一致（改了 CLICKS 等，這裡也要一起改）。
"""
import sys, wave
import numpy as np

SR = 44100
DUR = 119.15          # 和 part2.html 的 DURATION 一致
OFFSET = 31.0            # 第一段長度：節拍、旋律接續用
rng = np.random.default_rng(7)
out = np.zeros(int(SR * (DUR + 2)))

def add(sig, t, gain=1.0):
    i = int(t * SR)
    if i < 0: sig, i = sig[-i:], 0
    n = min(len(sig), len(out) - i)
    if n > 0: out[i:i+n] += sig[:n] * gain

def env(n, a=0.004, d=0.6):
    t = np.arange(n) / SR
    return np.minimum(t / a, 1) * np.exp(-t / d)

def hz(note):  # 'C5' -> Hz
    names = {'C':0,'D':2,'E':4,'F':5,'G':7,'A':9,'B':11}
    return 440 * 2 ** ((names[note[0]] + 12 * (int(note[-1]) + 1) - 69) / 12)

def marimba(note, dur=1.2, d=0.35):
    f = hz(note) if isinstance(note, str) else note
    t = np.arange(int(SR * dur)) / SR
    s = np.sin(2*np.pi*f*t) + 0.25*np.sin(2*np.pi*f*3.93*t)*np.exp(-t/0.05) + 0.06*np.sin(2*np.pi*f*9.2*t)*np.exp(-t/0.02)
    return s * env(len(t), 0.003, d)

def bell(notes, dur=2.5):
    t = np.arange(int(SR * dur)) / SR; s = np.zeros_like(t)
    for n in notes:
        f = hz(n)
        s += (np.sin(2*np.pi*f*t) + 0.35*np.sin(2*np.pi*f*2.76*t)*np.exp(-t/0.3) + 0.15*np.sin(2*np.pi*f*5.4*t)*np.exp(-t/0.12))
    return s * env(len(t), 0.002, 0.9) / len(notes)

def kick():
    t = np.arange(int(SR * 0.45)) / SR
    f = 45 + 80 * np.exp(-t / 0.04)
    return np.sin(2*np.pi*np.cumsum(f)/SR) * env(len(t), 0.002, 0.16)

def band_noise(n, lo, hi):
    x = rng.standard_normal(n); X = np.fft.rfft(x); f = np.fft.rfftfreq(n, 1/SR)
    X[(f < lo) | (f > hi)] = 0
    y = np.fft.irfft(X, n); return y / (np.abs(y).max() + 1e-9)

def pencil(t0, t1, gain=0.10):      # 鉛筆沙沙：一筆一筆的高頻雜訊
    n = int((t1 - t0) * SR); y = band_noise(n, 2500, 7500)
    tt = np.arange(n) / SR; strokes = 0.6 + 0.4*np.sin(2*np.pi*(7 + rng.random()*3)*tt)**2
    fade = np.minimum(1, np.minimum(tt / 0.05, (tt[-1] - tt) / 0.08))
    add(y * strokes * fade, t0, gain)

def click(t):                        # UI 點擊
    n = int(SR * 0.06); add(band_noise(n, 1500, 6000) * env(n, 0.0005, 0.008), t, 0.35)
    add(marimba(1800, 0.15, 0.03), t, 0.10)

def whoosh(t0, dur, gain=0.18):      # 咻
    n = int(SR * dur); tt = np.arange(n) / SR
    y = band_noise(n, 600, 5000) * np.sin(np.pi * tt / dur) ** 2
    add(y, t0, gain)

def paper(t0, dur=0.8):              # 紙張翻動
    n = int(SR * dur); tt = np.arange(n) / SR
    flutter = (np.sin(2*np.pi*14*tt) > 0.2) * 0.7 + 0.3
    add(band_noise(n, 900, 6500) * flutter * np.sin(np.pi*tt/dur)**1.5, t0, 0.16)

def keys(t0, t1):                    # 鍵盤聲
    t = t0
    while t < t1:
        n = int(SR * 0.04); add(band_noise(n, 2000, 8000) * env(n, 0.0003, 0.006), t, 0.22 + rng.random()*0.1)
        add(marimba(220 + rng.random()*60, 0.08, 0.015), t, 0.05)
        t += 0.07 + rng.random() * 0.11

# ---------- 各鏡頭開始秒數（和 part2.html 最上面的 T9…T18 一致） ----------
T10, T10A, T10B, T11, T13A, T13, T14, T15, T16, TB, T17, T18 = 13.6, 17.8, 33.85, 37.45, 54.05, 67.85, 73.85, 78.85, 83.85, 90.85, 94.35, 103.15
U = T18 - 44          # 鏡 18 沿用舊版 44–62 秒的數字，加上 U 換到新時間

# ---------- 背景：踢鼓（每拍）＋ 低音馬林巴八分音符 ----------
OSTINATO = ['C3','G3','E3','G3','A3','E3','C3','E3']   # 和第一段相同的 4 秒循環
MUSIC_END = 56.0 + U
for k in range(int(DUR * 2)):
    t = k / 2
    if t >= MUSIC_END: break
    if 50.0 + U <= t < 51.0 + U: continue  # 收進字標前停一拍
    T = t + OFFSET
    if k % 2 == 0: add(kick(), t, 0.45)
    add(marimba(OSTINATO[int(T * 2) % 8], 0.8, 0.22), t, 0.08)

# ---------- 事件（時間對應 part2.html） ----------
# 點擊圈（part2.html 的 CLICKS）
for c in [2.05, 3.10, 3.70, 4.85, 7.45, 9.65, T10A+1.02, T10A+12.65, T10A+14.69, T11+5.60, T11+7.84, T11+8.34, T11+9.29, T11+11.21, T11+12.24, T13A+0.85, T13A+1.43, T13A+3.45, T13A+12.60, T14+2.40, T14+3.08, T16+2.35, T16+3.18, T16+4.15, T16+5.05]: click(c)
pencil(0.2, 1.0, 0.06)                                                    # 手機框放大
add(bell(['E6']), 10.8, 0.35); add(bell(['C6','G6']), 11.05, 0.3)           # 鏡 9 付款成功
# 鏡 10：包裹打開 → 愛心越來越大、跳兩下 → 飄回手機
paper(T10, 0.9); add(marimba('G4'), T10, 0.45)                            # 揉成包裹
add(marimba('E5', 0.6, 0.15), T10+1.2, 0.25); add(marimba('G5', 0.6, 0.15), T10+1.35, 0.25)  # 盒蓋打開
add(marimba('C6'), T10+2.0, 0.45)                                         # 冒出愛心
add(marimba('C4', 0.5, 0.12), T10+2.6, 0.4); add(marimba('C4', 0.5, 0.12), T10+3.0, 0.45)  # 心跳兩下
add(marimba('E5'), T10+3.2, 0.4); whoosh(T10+3.3, 0.8, 0.10)              # 變回手機、愛心飄走
pencil(T10B+0.45, T10B+1.05, 0.08)                                       # 鏡 10b 紫線圈住「身分別 KOC」
add(bell(['G6']), T10B+0.6, 0.3); add(bell(['C7']), T10B+0.8, 0.18)       # 鏡 10b 審核通過通知「叮叮」
for i, n in enumerate(['C5','E5','G5']): add(marimba(n), T10B+1.2 + i*0.15, 0.3)  # 成為 KOC
pencil(T11+11.44, T11+12.04, 0.07)                                         # 鏡 12 金線圈住優惠碼
add(bell(['E6']), T11+11.44, 0.45); add(bell(['C6','G6']), T11+11.69, 0.4)  # 鏡 12 優惠碼「叮」
# 鏡 13a：AI 文案檢測
pencil(T10A+4.9, T10A+5.5, 0.07); add(marimba('A5'), T10A+4.9, 0.3)                            # 鏡 10a 紫線圈住「KOC（就是你！）」
pencil(T11+3.1, T11+3.7, 0.07); add(marimba('C6'), T11+3.1, 0.3)                              # 鏡 11 紫線圈住旅行枕
for i, n in enumerate(['E5','G5','C6']): add(marimba(n, 0.6, 0.15), T13A+3.6 + i*0.12, 0.25)   # 檢測結果出來
pencil(T13A+5.6, T13A+6.2, 0.07); add(marimba('A5'), T13A+5.6, 0.3)                            # 紫線圈住風險句子
pencil(T13A+11.0, T13A+11.6, 0.07); add(marimba('C6'), T13A+11.0, 0.3)                         # 紫線圈住可以改用的說法
paper(T13); add(marimba('G5'), T13, 0.5)                                  # 鏡 13 紙張翻動
pencil(T13+1.0, T13+2.5)                                                  # 畫卡片細節
add(marimba('C6'), T13+2.7, 0.45); add(bell(['E6']), T13+3.1, 0.25)       # 愛心、優惠碼標籤
add(marimba('E5'), T14, 0.5); whoosh(T14+3.15, 0.45)                      # 鏡 14 變回手機；確認上傳後「咻」
for i, n in enumerate(['C5','E5','G5','A5','C6']): add(marimba(n), T15 + i*0.12, 0.4)  # 鏡 15 音樂過門
pencil(T15+0.8, T15+2.5)                                                  # 連線＋朋友的手機
whoosh(T15+2.7, 1.3, 0.14); add(marimba('G5'), T15+4.0, 0.45)             # 卡片飛過去
add(marimba('C5'), T16+0.2, 0.4)                                          # 朋友的手機放大
add(bell(['E6']), T16+5.8, 0.5); add(bell(['C6','E6','G6']), T16+6.05, 0.5)  # 鏡 16 優惠碼折抵「叮」
# 加分：朋友也喜歡，兩支手機繞成一圈
add(marimba('G5'), TB, 0.4); pencil(TB+0.2, TB+1.1, 0.07)
add(marimba('C6'), TB+1.0, 0.4)                                           # 朋友手機冒出小愛心
add(marimba('C4', 0.5, 0.12), TB+1.5, 0.35); add(marimba('C4', 0.5, 0.12), TB+1.8, 0.4)  # 心跳兩下
pencil(TB+1.9, TB+2.7, 0.07)
for i, n in enumerate(['C5','E5','G5','C6']): add(marimba(n), TB+1.9 + i*0.2, 0.35)  # 繞成一圈
# 鏡 17：金點回來、分潤
for i, n in enumerate(['C5','D5','E5','G5','A5','C6','D6','E6']): add(marimba(n), T17+0.2 + i*0.125, 0.35)
add(bell(['C6','G6','C7']), T17+1.6, 0.55)                                # 琴音高點
pencil(T17+6.8, T17+7.4, 0.07)                                           # 金線圈住有效訂單數、累積分潤
add(bell(['E6']), T17+6.8, 0.35); add(bell(['C6','G6']), T17+7.05, 0.3)   # 推廣效益分析「叮」
# 鏡 18：團隊、字標、發表資訊
add(marimba('C5'), 44.0+U, 0.45); keys(44.6+U, 47.4+U)                    # 筆電＋鍵盤聲
for t, n in zip([45.3, 45.7, 46.1, 46.5], ['C5','E5','G5','C6']): add(marimba(n), t + 0.9 + U, 0.35)  # 四個人
pencil(47.6+U, 49.4+U, 0.09)                                              # 寫「第 3A 組」
for i, n in enumerate(['G5','E5','C5']): add(marimba(n), 50.4+U + i*0.15, 0.35)  # 收回字標
add(kick(), 51.0+U, 0.6); add(bell(['C5','E5','G5','C6']), 51.0+U, 0.7)   # 字標登場
pencil(52.4+U, 55.8+U, 0.07)                                              # 寫發表資訊
for t, g in [(56.436, 0.55), (56.873, 0.3), (57.09, 0.16), (57.2, 0.08)]: add(marimba('C6', 0.6, 0.12), t+U, g)  # 金點彈跳
add(bell(['C5','G5','C6','E6']), 57.2+U, 0.6)                             # 最後一顆金點
# 尾聲和弦
t = np.arange(int(SR * 3.5)) / SR
pad = sum(np.sin(2*np.pi*hz(n)*t) for n in ['C3','G3','C4','E4']) / 4 * np.minimum(t/0.4, 1) * np.clip((3.5 - t)/2.0, 0, 1)
add(pad, 57.2+U, 0.18)

# ---------- 輸出 ----------
y = out[:int(SR * DUR)]
y = y / np.abs(y).max() * 0.70      # 平均音量約 -22 dB，和第一段相同
fade = np.ones_like(y); fade[:int(SR*0.01)] = np.linspace(0, 1, int(SR*0.01)); y *= fade
stereo = np.stack([y, y], 1)
pcm = (stereo * 32767).astype('<i2')
with wave.open(sys.argv[1] if len(sys.argv) > 1 else 'part2_audio.wav', 'wb') as w:
    w.setnchannels(2); w.setsampwidth(2); w.setframerate(SR); w.writeframes(pcm.tobytes())
print('ok', DUR, 's')
