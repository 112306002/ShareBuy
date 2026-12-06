import React, { useEffect, useRef, useState } from "react";
import { Sparkles, Package, Wallet, Clock, ArrowRight, ChevronLeft, ChevronRight, Heart, Plus, RotateCcw } from "lucide-react";

import KOCVideo from '../assets/KOC_ad.mp4';
import { SectionDivider } from './SiteFooter';

// 這頁用到的小動畫（只在這頁生效）
const PAGE_CSS = `
.koc-rv{opacity:0;transform:translateY(28px);transition:opacity .7s ease,transform .7s cubic-bezier(.2,.7,.2,1)}
.koc-rv.koc-l{transform:translateX(-40px)}
.koc-rv.koc-r{transform:translateX(40px)}
.koc-rv.koc-in{opacity:1;transform:none}
.koc-float{animation:koc-float 6s ease-in-out infinite}
.koc-float-rev{animation:koc-float 5s ease-in-out infinite reverse}
@keyframes koc-float{50%{transform:translateY(-10px) rotate(-1deg)}}
.koc-blob{animation:koc-drift 12s ease-in-out infinite alternate}
@keyframes koc-drift{to{transform:translate(30px,-20px) scale(1.08)}}
.koc-mark{position:relative;white-space:nowrap}
.koc-mark::after{content:"";position:absolute;left:0;right:0;bottom:.12em;height:.32em;background:var(--color-gold-soft);z-index:-1;transform-origin:left;transform:scaleX(0);animation:koc-mark .9s .9s cubic-bezier(.2,.7,.2,1) forwards}
@keyframes koc-mark{to{transform:scaleX(1)}}
.koc-pulse::after{content:"";position:absolute;inset:-2px;border-radius:inherit;border:2px solid var(--color-brand);opacity:0;animation:koc-ring 2.4s ease-out infinite;pointer-events:none}
@keyframes koc-ring{0%{opacity:.6;transform:scale(1)}100%{opacity:0;transform:scale(1.05)}}
.koc-caret::after{content:"▍";color:var(--color-brand);animation:koc-blink 1s steps(1) infinite}
@keyframes koc-blink{50%{opacity:0}}
.koc-spark{animation:koc-tw 3s ease-in-out infinite}
@keyframes koc-tw{50%{opacity:1;transform:scale(1.3) rotate(20deg)}}
.koc-page{transform-origin:50% 0;backface-visibility:hidden;transition:transform .75s cubic-bezier(.45,.05,.25,1),visibility 0s 0s}
.koc-page.koc-flipped{transform:rotateX(-178deg);visibility:hidden;transition:transform .75s cubic-bezier(.45,.05,.25,1),visibility 0s .75s}
.koc-holes{background:radial-gradient(circle,var(--color-cream) 5px,transparent 6px) 0 0/25% 14px repeat-x}
@media (prefers-reduced-motion:reduce){
  .koc-rv{opacity:1;transform:none;transition:none}
  .koc-float,.koc-float-rev,.koc-blob,.koc-spark,.koc-pulse::after{animation:none}
  .koc-mark::after{animation:none;transform:scaleX(1)}
  .koc-page,.koc-page.koc-flipped{transition:none}
}
`;

// 捲動到畫面中才淡入
function useReveal() {
  useEffect(() => {
    const els = document.querySelectorAll('.koc-rv');
    const io = new IntersectionObserver((entries) => {
      entries.forEach((e) => {
        if (e.isIntersecting) { e.target.classList.add('koc-in'); io.unobserve(e.target); }
      });
    }, { threshold: 0.18 });
    els.forEach((el) => io.observe(el));
    return () => io.disconnect();
  }, []);
}

// 元素第一次出現在畫面時觸發一次
function useOnceVisible(threshold = 0.5) {
  const ref = useRef(null);
  const [visible, setVisible] = useState(false);
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const io = new IntersectionObserver(([e]) => {
      if (e.isIntersecting) { setVisible(true); io.disconnect(); }
    }, { threshold });
    io.observe(el);
    return () => io.disconnect();
  }, [threshold]);
  return [ref, visible];
}

function SectionHeading({ label, title, children, className = '' }) {
  return (
    <div className={`koc-rv text-center ${className || 'mb-8 md:mb-12'}`}>
      <span className="font-mono text-[10px] md:text-xs tracking-[0.25em] text-brand font-medium">{label}</span>
      <h2 className="mt-2 md:mt-3 font-display text-[28px] md:text-[38px] font-bold text-ink">{title}</h2>
      {children}
    </div>
  );
}

function TypingQuote() {
  const text = '「這支防曬我擦了一整個月，真的不黏！」';
  const [ref, visible] = useOnceVisible(0.6);
  const [shown, setShown] = useState('');
  useEffect(() => {
    if (!visible) return;
    let i = 0;
    const t = setInterval(() => {
      i += 1;
      setShown(text.slice(0, i));
      if (i >= text.length) clearInterval(t);
    }, 70);
    return () => clearInterval(t);
  }, [visible]);
  return (
    <div ref={ref} className="koc-rv mt-5 md:mt-6 rounded-[1.5rem_1.5rem_1.5rem_0.4rem] border-[1.5px] border-dashed border-brand-pale bg-white px-5 py-4 md:px-7 md:py-5">
      <p className="text-sm md:text-[15px] leading-relaxed text-muted">
        <b className={`text-ink ${shown.length < text.length ? 'koc-caret' : ''}`}>{shown || ' '}</b>
        <br />
        像這樣跟朋友分享愛用的東西，其實你已經在當 KOC 了。
      </p>
    </div>
  );
}

function CountUp({ end = 1280 }) {
  const [ref, visible] = useOnceVisible(0.5);
  const [value, setValue] = useState(0);
  useEffect(() => {
    if (!visible) return;
    let raf;
    const start = performance.now();
    const step = (t) => {
      const p = Math.min(1, (t - start) / 1400);
      setValue(Math.round(end * (1 - Math.pow(1 - p, 3))));
      if (p < 1) raf = requestAnimationFrame(step);
    };
    raf = requestAnimationFrame(step);
    return () => cancelAnimationFrame(raf);
  }, [visible, end]);
  return (
    <div ref={ref} className="font-display text-2xl md:text-[30px] font-bold text-gold-bright">
      NT$ {value.toLocaleString()}
    </div>
  );
}

function CompareCard({ tag, title, items, highlight = false, side }) {
  return (
    <div className={`koc-rv ${side} relative flex flex-col gap-3 md:gap-4 rounded-[1.5rem] md:rounded-[2rem] bg-white p-6 md:p-8 ${highlight ? 'koc-pulse border-2 border-brand-pale' : ''}`}>
      <span className={`self-start rounded-full px-3 py-1 text-xs font-bold ${highlight ? 'bg-brand text-white' : 'bg-cream text-muted'}`}>{tag}</span>
      <h3 className="text-base md:text-lg font-bold text-ink">{title}</h3>
      <ul className="list-disc pl-5 text-xs md:text-sm leading-loose text-muted">
        {items.map((it) => <li key={it}>{it}</li>)}
      </ul>
    </div>
  );
}

const STEPS = [
  { number: '01', title: '免費申請', desc: '填寫基本資料和你常用的社群帳號，IG、Threads、Facebook 都可以。' },
  { number: '02', title: '等待開通', desc: '平台確認資料後就會幫你開通，通常幾個工作天內完成，結果會用通知告訴你。' },
  { number: '03', title: '挑商品、領優惠碼', desc: '從活動中挑選你買過、真心推薦的商品，領取屬於你的專屬優惠碼。' },
  { number: '04', title: '分享、獲得回饋', desc: '把優惠碼和使用心得分享出去，有人下單成交，分潤就會自動累積到「我的收益」。' },
];

// 活頁夾：點擊頁面或左右箭頭翻頁
function StepsBinder() {
  const total = STEPS.length + 1; // 封面 + 4 步驟
  const last = total - 1;
  const [cur, setCur] = useState(0);
  const go = (n) => setCur(Math.max(0, Math.min(last, n)));

  const arrowCls = 'flex h-9 w-9 md:h-12 md:w-12 shrink-0 items-center justify-center rounded-full bg-white text-brand shadow-[0_6px_16px_rgba(63,56,112,0.10)] transition-colors hover:bg-brand-soft disabled:opacity-30 disabled:hover:bg-white';
  const pageBase = 'koc-page absolute inset-0 flex flex-col justify-center gap-3 rounded-[6px_6px_28px_28px] px-6 pb-7 pt-14 md:px-10 md:pb-9 md:pt-14 shadow-[0_2px_0_var(--color-edge),0_18px_40px_rgba(63,56,112,0.12)]';

  return (
    <div className="koc-rv">
      <div className="mt-10 md:mt-14 flex items-center justify-center gap-2 md:gap-7">
        <button type="button" aria-label="上一頁" onClick={() => go(cur - 1)} disabled={cur === 0} className={arrowCls}>
          <ChevronLeft size={20} />
        </button>

        <div
          role="button"
          tabIndex={0}
          aria-label="合作流程，點擊翻頁"
          onClick={() => go(cur === last ? 0 : cur + 1)}
          onKeyDown={(e) => {
            if (e.key === 'ArrowRight') go(cur + 1);
            if (e.key === 'ArrowLeft') go(cur - 1);
            if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); go(cur === last ? 0 : cur + 1); }
          }}
          className="relative h-[380px] md:h-[360px] w-full max-w-[560px] cursor-pointer select-none outline-none [perspective:1600px]"
        >
          {/* 鐵環 */}
          <div className="absolute inset-x-0 -top-[22px] z-20 flex justify-around px-5 md:px-10 pointer-events-none">
            {[0, 1, 2, 3].map((i) => (
              <div key={i} className="h-11 w-[18px] rounded-xl border-4 border-[#9A98A6] shadow-[inset_0_0_0_1px_rgba(255,255,255,0.6),1px_2px_2px_rgba(0,0,0,0.15)]" />
            ))}
          </div>

          {/* 封面 */}
          <div className={`${pageBase} items-center bg-brand text-center ${cur > 0 ? 'koc-flipped' : ''}`} style={{ zIndex: total }}>
            <div className="koc-holes absolute inset-x-10 top-3.5 h-3.5" />
            <span className="font-mono text-[10px] md:text-xs tracking-[0.25em] text-gold-soft">4 STEPS</span>
            <h3 className="font-display text-[28px] md:text-[34px] font-bold leading-snug text-white">四個步驟<br />就能開始</h3>
            <p className="text-sm text-white/75">點一下翻開看看 →</p>
          </div>

          {STEPS.map((s, i) => {
            const idx = i + 1;
            return (
              <div key={s.number} className={`${pageBase} bg-white ${cur > idx ? 'koc-flipped' : ''}`} style={{ zIndex: total - idx }}>
                <div className="koc-holes absolute inset-x-10 top-3.5 h-3.5" />
                <div className="font-wordmark text-5xl md:text-[64px] leading-none text-gold-bright">{s.number}</div>
                <h3 className="text-[22px] md:text-[26px] font-bold text-ink">{s.title}</h3>
                <p className="max-w-[420px] text-sm md:text-base leading-relaxed text-muted">{s.desc}</p>
                {idx === last && (
                  <span className="mt-1 inline-flex items-center gap-1 text-[13px] font-bold text-brand">
                    <RotateCcw size={13} /> 從頭再看一次
                  </span>
                )}
              </div>
            );
          })}
        </div>

        <button type="button" aria-label="下一頁" onClick={() => go(cur + 1)} disabled={cur === last} className={arrowCls}>
          <ChevronRight size={20} />
        </button>
      </div>

      <div className="mt-7 flex justify-center gap-2">
        {Array.from({ length: total }).map((_, i) => (
          <button
            key={i}
            type="button"
            aria-label={i === 0 ? '封面' : `步驟 ${i}`}
            onClick={() => go(i)}
            className={`h-1.5 rounded-full transition-all ${i === cur ? 'w-11 bg-brand' : 'w-7 bg-brand-pale'}`}
          />
        ))}
      </div>
      <p className="mt-3.5 text-center text-xs text-muted">點擊頁面或左右箭頭翻頁</p>
    </div>
  );
}

function BenefitCard({ icon: Icon, title, desc, gold = false, delay = 0, children }) {
  return (
    <div
      className="koc-rv flex flex-col gap-3 md:gap-4 rounded-[1.5rem] md:rounded-[2rem] bg-white p-6 md:p-8 transition-[transform,box-shadow] duration-300 hover:-translate-y-1.5 hover:shadow-[0_16px_36px_rgba(63,56,112,0.12)]"
      style={{ transitionDelay: `${delay}s` }}
    >
      <div className={`flex h-12 w-12 md:h-14 md:w-14 items-center justify-center rounded-2xl ${gold ? 'bg-gold-soft text-gold-ink' : 'bg-brand-soft text-brand'}`}>
        <Icon size={24} className="md:w-[26px] md:h-[26px]" strokeWidth={2.2} />
      </div>
      <h3 className="text-base md:text-lg font-bold text-ink">{title}</h3>
      <p className="text-xs md:text-sm leading-relaxed text-muted">{desc}</p>
      {children}
    </div>
  );
}

function FaqItem({ q, a, defaultOpen = false }) {
  const [open, setOpen] = useState(defaultOpen);
  return (
    <div className="border-b border-edge last:border-b-0">
      <button type="button" onClick={() => setOpen((v) => !v)} className="flex w-full items-center justify-between gap-4 py-5 md:py-6 text-left text-sm md:text-base font-bold text-ink">
        {q}
        <Plus size={18} className={`shrink-0 text-brand transition-transform duration-300 ${open ? 'rotate-45' : ''}`} />
      </button>
      <div className={`grid transition-[grid-template-rows] duration-300 ${open ? 'grid-rows-[1fr]' : 'grid-rows-[0fr]'}`}>
        <div className="overflow-hidden">
          <p className="pb-5 md:pb-6 text-xs md:text-sm leading-relaxed text-muted">{a}</p>
        </div>
      </div>
    </div>
  );
}

export default function KocIntroPage({ onApply, onBack, isKoc = false }) {
  // 已經是 KOC 的人不需要再申請，按鈕改成前往接案
  const applyLabel = isKoc ? '前往接案' : '立即免費申請';
  const scrollToWhat = () => document.getElementById('what-is-koc')?.scrollIntoView({ behavior: 'smooth' });
  useReveal();

  return (
    <div className="min-h-screen bg-cream font-sans text-ink overflow-x-clip">
      <style>{PAGE_CSS}</style>

      <div className="mx-auto max-w-6xl px-4 md:px-6 pt-6 md:pt-8">
        <button
          onClick={onBack}
          className="mb-5 md:mb-6 flex w-max items-center gap-1.5 rounded-full bg-white px-4 py-2 md:px-5 md:py-2.5 text-xs md:text-sm font-bold text-muted transition-colors hover:text-brand"
        >
          <ChevronLeft size={16} className="md:w-[18px] md:h-[18px]" />
          返回商品頁
        </button>

        {/* 首屏 */}
        <section className="relative isolate overflow-hidden rounded-[2rem] md:rounded-[2.5rem_7.5rem_2.5rem_2.5rem] bg-brand-soft px-6 pt-10 pb-14 md:px-14 md:py-16 grid grid-cols-1 lg:grid-cols-2 items-center gap-10 lg:gap-12">
          <div className="koc-blob pointer-events-none absolute -left-24 -bottom-32 h-72 w-72 rounded-full bg-white/60" />
          <div className="koc-blob pointer-events-none absolute right-[36%] -top-16 h-40 w-40 rounded-full bg-brand-pale/60 [animation-duration:9s]" />

          <div className="relative max-w-xl text-center lg:text-left mx-auto lg:mx-0">
            <div className="koc-rv mb-5 md:mb-6 inline-flex items-center gap-1.5 md:gap-2 rounded-full bg-white px-3 py-1.5 md:px-4 md:py-2 text-[10px] md:text-xs font-mono tracking-widest text-brand">
              <Sparkles size={12} className="md:w-3.5 md:h-3.5" />
              KOC PARTNER PROGRAM
            </div>

            <h1 className="koc-rv relative z-0 mb-5 md:mb-6 font-display text-[30px] md:text-5xl lg:text-[50px] font-bold leading-[1.28] text-brand-dark">
              想透過<span className="koc-mark">分享好物</span>，
              <br />
              獲得額外回饋嗎？
            </h1>

            <p className="koc-rv mb-8 md:mb-9 text-sm md:text-base leading-relaxed text-brand-dark/80">
              不需要很多粉絲。把你買過、真心喜歡的商品推薦給親友，有人用你的專屬優惠碼下單，你就能拿到分潤回饋。
            </p>

            <div className="koc-rv flex flex-col sm:flex-row items-center justify-center lg:justify-start gap-1 sm:gap-3">
              <button
                onClick={onApply}
                className="w-full sm:w-auto inline-flex items-center justify-center gap-2 rounded-full bg-brand px-7 py-3.5 md:px-8 md:py-4 text-sm font-bold text-white transition-[background-color,transform] hover:-translate-y-0.5 hover:bg-brand-dark"
              >
                {applyLabel}
                <ArrowRight size={16} />
              </button>
              <button
                onClick={scrollToWhat}
                className="w-full sm:w-auto inline-flex items-center justify-center rounded-full px-5 py-3.5 md:py-4 text-sm font-bold text-brand hover:text-brand-dark transition-colors"
              >
                先了解什麼是 KOC
              </button>
            </div>
          </div>

          <div className="koc-rv koc-r relative w-full max-w-[470px] mx-auto lg:mx-0 lg:justify-self-end">
            <div className="rounded-[1.6rem] md:rounded-[2rem] bg-white p-2.5 md:p-3 shadow-[0_20px_44px_rgba(63,56,112,0.16)]">
              <video src={KOCVideo} autoPlay loop muted playsInline className="block w-full aspect-video object-cover rounded-[1.1rem] md:rounded-[1.4rem]" />
            </div>
            <span className="absolute -right-1.5 -top-4 md:-right-6 md:top-5 inline-flex items-center gap-1 rounded-full bg-white px-3.5 py-2 text-xs md:text-[13px] font-bold text-brand shadow-[0_10px_24px_rgba(63,56,112,0.14)] whitespace-nowrap">
              <Heart size={13} className="fill-current" /> 朋友說好用
            </span>
          </div>
        </section>
      </div>

      {/* KOC 是什麼 */}
      <section id="what-is-koc" className="scroll-mt-28 mx-auto max-w-6xl px-4 md:px-6 pt-16 md:pt-28">
        <SectionHeading label="WHAT IS KOC" title="KOC 是什麼？">
          <p className="mx-auto mt-3 md:mt-4 max-w-xl text-sm md:text-base leading-relaxed text-muted">
            簡單說，KOC 就是<b className="text-ink bg-[linear-gradient(transparent_62%,var(--color-gold-soft)_62%)]">真的用過、也願意分享心得的一般消費者</b>。
          </p>
        </SectionHeading>

        <div className="grid grid-cols-1 md:grid-cols-[1fr_auto_1fr] items-stretch gap-3 md:gap-6">
          <CompareCard side="koc-l" tag="網紅（KOL）" title="粉絲很多的專業創作者" items={['通常有數萬到數十萬粉絲', '以拍片、寫文為主要工作', '品牌找他們做大規模曝光']} />
          <div className="koc-rv flex h-12 w-12 items-center justify-center self-center justify-self-center rounded-full bg-white text-sm font-black text-muted">VS</div>
          <CompareCard side="koc-r" highlight tag="KOC（就是你！）" title="真的用過、願意分享的一般人" items={['粉絲不用多，親友、同學、同事都算', '分享的是自己的真實使用心得', '因為真實，身邊的人更願意相信']} />
        </div>

        <TypingQuote />
      </section>

      {/* 怎麼開始：活頁夾 */}
      <section id="how-it-works" className="scroll-mt-28 mx-auto max-w-6xl px-4 md:px-6 pt-16 md:pt-28">
        <SectionHeading label="HOW IT WORKS" title="在 ShareBuy 怎麼開始？" className="mb-0" />
        <StepsBinder />
      </section>

      {/* 好處 */}
      <section className="mx-auto max-w-6xl px-4 md:px-6 pt-16 md:pt-28">
        <SectionHeading label="WHY JOIN" title="加入有什麼好處？" />
        <div className="grid grid-cols-1 gap-4 md:gap-6 md:grid-cols-3">
          <BenefitCard gold icon={Wallet} title="每筆成交都有回饋" desc="用你優惠碼成交的每一筆訂單都有分潤，在「我的收益」隨時查得到。">
            <CountUp end={1280} />
          </BenefitCard>
          <BenefitCard icon={Package} delay={0.12} title="不用囤貨、不用出貨" desc="出貨、退換貨都由廠商和平台處理，你只需要負責分享使用心得。" />
          <BenefitCard icon={Clock} delay={0.24} title="時間自己安排" desc="想推廣幾個商品、什麼時候分享都由你決定，不影響原本的生活。" />
        </div>
      </section>

      <SectionDivider className="my-16 md:my-24" />

      {/* FAQ */}
      <section className="mx-auto max-w-3xl px-4 md:px-6">
        <SectionHeading label="FAQ" title="常見問題" />
        <div className="koc-rv rounded-[1.5rem] md:rounded-[2rem] bg-white px-6 md:px-8 py-1">
          <FaqItem defaultOpen q="我的粉絲不多，也可以申請嗎？" a="可以！KOC 重視的是真實的使用心得，不是粉絲數。只要有公開的社群帳號，都歡迎申請。" />
          <FaqItem q="一定要買過才能推廣嗎？" a="是的。為了讓推薦更真實，需要先買過、用過這項商品，才能申請推廣它。" />
          <FaqItem q="申請需要付費嗎？" a="不需要，申請和使用 KOC 功能都完全免費。" />
          <FaqItem q="申請後多久可以開始？" a="平台會由專人確認你的資料，一般幾個工作天內完成，結果會透過系統通知你。" />
          <FaqItem q="分潤什麼時候可以領？" a="每筆成交訂單都會即時累積到「我的收益」，實際撥款時間依平台結算週期公告為準。" />
          <FaqItem q="可以同時推廣很多商品嗎？" a="可以，你可以自由申請多個品牌的活動，數量沒有上限。" />
        </div>
      </section>

      {/* 底部 Call To Action */}
      <section className="mx-auto max-w-6xl px-4 md:px-6 pt-16 md:pt-24">
        <div className="koc-rv relative overflow-hidden rounded-[2rem] md:rounded-[7.5rem_2.5rem_2.5rem_2.5rem] bg-brand px-6 py-12 md:px-8 md:py-16 text-center text-white">
          <span className="koc-spark pointer-events-none absolute left-[8%] top-[22%] text-gold-soft opacity-50">✦</span>
          <span className="koc-spark pointer-events-none absolute right-[10%] top-[30%] text-gold-soft opacity-50 [animation-delay:1s]">✦</span>
          <span className="koc-spark pointer-events-none absolute left-[18%] bottom-[18%] text-gold-soft opacity-50 [animation-delay:2s]">✦</span>
          <p className="mb-4 font-mono text-[10px] md:text-xs tracking-[0.25em] text-gold-soft">免費加入 · 不用處理出貨</p>
          <h2 className="mx-auto max-w-md font-display text-[26px] md:text-[38px] font-bold leading-snug">
            {isKoc ? <>繼續分享<br />你喜歡的好物吧！</> : <>準備好開始<br />分享你的好物了嗎？</>}
          </h2>
          <button
            onClick={onApply}
            className="w-full sm:w-auto mt-7 md:mt-8 inline-flex items-center justify-center gap-2 rounded-full bg-white px-8 py-4 md:px-10 text-sm md:text-base font-bold text-brand transition-colors hover:bg-brand-soft"
          >
            {applyLabel}
            <ArrowRight size={18} />
          </button>
        </div>
      </section>
    </div>
  );
}
