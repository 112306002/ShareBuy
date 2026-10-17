import React, { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { AlertTriangle, ArrowLeft, Check, Copy, Info, KeyRound, Lock, RefreshCw, ShieldCheck } from 'lucide-react'
import { API_BASE_URL } from '../config'
import LogoIcon from '../assets/logo.jpg'
import LogoText from '../assets/ShareBuy.png'

// ======================================================
// ERP 串接 API 說明文件（公開頁面，給廠商的 ERP 工程師看，不用登入）
// 內容對應 backend/api/erp_api.py；改 API 欄位時記得一起改這頁。
// ======================================================

const BASE_URL = `${API_BASE_URL}/api/erp/v1`

const SECTIONS = [
  { id: 'overview', label: '概覽' },
  { id: 'start', label: '開始之前' },
  { id: 'auth', label: '驗證' },
  { id: 'list', label: '讀取訂單列表' },
  { id: 'detail', label: '讀取單張訂單' },
  { id: 'fields', label: '欄位說明' },
  { id: 'statuses', label: '狀態值' },
  { id: 'sync', label: '建議的同步方式' },
  { id: 'errors', label: '錯誤與限制' },
  { id: 'privacy', label: '個資與不提供的資料' },
]

const SAMPLE_RESPONSE = `{
  "success": true,
  "page": 1,
  "page_size": 50,
  "total": 1,
  "next_page": null,
  "server_time": "2026-10-18T10:05:00+08:00",
  "orders": [
    {
      "order_id": "3f2a9c1e-5b7d-4e8a-9f10-2c6b8d4e7a01",
      "created_at": "2026-10-18T09:12:44+08:00",
      "updated_at": "2026-10-18T09:13:02+08:00",
      "status": "to_ship",
      "shipping_status": "unshipped",
      "cancel_requested": false,
      "cancel_reason": null,
      "shipping": {
        "method": "TCAT",
        "method_label": "黑貓宅配",
        "store_id": null,
        "store_name": null,
        "store_address": null,
        "recipient_name": "林小美",
        "recipient_phone": "0911222333",
        "postal_code": "110",
        "address": "台北市信義區松仁路1號",
        "recipient_masked": false
      },
      "logistics": {
        "carrier": null,
        "tracking_number": null,
        "ecpay_logistics_id": null,
        "cvs_payment_no": null,
        "shipped_at": null,
        "delivered_at": null
      },
      "items": [
        {
          "order_item_id": "8d1c…",
          "product_id": 12,
          "vendor_sku": "SUN-001",
          "product_name": "防曬乳",
          "quantity": 2,
          "returned_quantity": 0,
          "unit_cost": 300.0,
          "cost_amount": 600.0,
          "is_bundle": false,
          "bundle_items": []
        },
        {
          "order_item_id": "a42f…",
          "product_id": 30,
          "vendor_sku": "SET-100",
          "product_name": "保養組",
          "quantity": 1,
          "returned_quantity": 0,
          "unit_cost": 450.0,
          "cost_amount": 450.0,
          "is_bundle": true,
          "bundle_items": [
            { "product_id": 12, "vendor_sku": "SUN-001", "product_name": "防曬乳", "quantity": 1 },
            { "product_id": 13, "vendor_sku": "CLN-002", "product_name": "卸妝油", "quantity": 1 }
          ]
        }
      ],
      "cost_amount": 1050.0,
      "returns": [],
      "settlement": null
    }
  ]
}`

const SYNC_CODE = `# 每 5 分鐘執行一次
last_sync = 讀取上次存下來的時間（第一次可以用 30 天前）

page = 1
loop:
    res = GET ${BASE_URL}/orders
              ?updated_since={last_sync}&page={page}&page_size=100
              Authorization: Bearer <API 金鑰>

    for order in res.orders:
        用 order_id 找 ERP 裡的出貨單：沒有就新增，有就更新
        用 items[].vendor_sku 對到 ERP 料號（組合商品看 bundle_items）
        newest = max(newest, order.updated_at)

    if res.next_page is null: break
    page = res.next_page

儲存 last_sync = newest`

// ──────────────────────────────────────────────
// 小元件
// ──────────────────────────────────────────────

function useCopy() {
  const [copied, setCopied] = useState('')
  const copy = async (text, key) => {
    try {
      await navigator.clipboard.writeText(text)
      setCopied(key)
      setTimeout(() => setCopied(current => (current === key ? '' : current)), 1500)
    } catch {
      // 瀏覽器不允許時就讓使用者手動選取
    }
  }
  return [copied, copy]
}

function CopyButton({ text, id, copied, onCopy, tone = 'dark' }) {
  const done = copied === id
  return (
    <button
      type="button"
      onClick={() => onCopy(text, id)}
      className={
        tone === 'dark'
          ? 'inline-flex items-center gap-1 rounded-md px-2 py-1 text-[11px] font-bold text-white/60 hover:text-white hover:bg-white/10 transition-colors'
          : 'inline-flex items-center gap-1 rounded-lg border border-edge bg-white px-2.5 py-1.5 text-[11px] font-bold text-muted hover:text-brand hover:border-brand/40 transition-colors'
      }
    >
      {done ? <Check size={12} /> : <Copy size={12} />}
      {done ? '已複製' : '複製'}
    </button>
  )
}

function CodeBlock({ title, code, id, copied, onCopy }) {
  return (
    <div className="rounded-2xl overflow-hidden bg-[#1F1D2B] shadow-sm">
      <div className="flex items-center justify-between px-4 py-2 border-b border-white/10">
        <span className="text-[11px] font-bold tracking-wider text-white/50">{title}</span>
        <CopyButton text={code} id={id} copied={copied} onCopy={onCopy} />
      </div>
      <pre className="overflow-x-auto px-4 py-4 text-[12px] leading-relaxed text-[#E8E6F3] font-mono"><code>{code}</code></pre>
    </div>
  )
}

function Endpoint({ method = 'GET', path }) {
  return (
    <div className="inline-flex max-w-full items-center gap-2 rounded-xl border border-edge bg-white px-3 py-2 shadow-sm">
      <span className="rounded-md bg-brand px-2 py-0.5 text-[11px] font-black tracking-wider text-white">{method}</span>
      <code className="break-all font-mono text-[13px] font-medium text-ink">{path}</code>
    </div>
  )
}

function Table({ head, rows }) {
  return (
    <>
      {/* 桌面：表格 */}
      <div className="hidden sm:block overflow-hidden rounded-2xl border border-edge bg-white">
        <table className="w-full table-fixed text-left text-[13px]">
          <thead className="bg-mist">
            <tr>
              {head.map((cell, index) => (
                <th
                  key={cell}
                  className={`px-4 py-2.5 text-[11px] font-bold tracking-wider text-muted ${index === 0 ? 'w-[38%]' : ''}`}
                >
                  {cell}
                </th>
              ))}
            </tr>
          </thead>
          <tbody className="divide-y divide-edge">
            {rows.map((row, index) => (
              <tr key={index} className="align-top">
                {row.map((cell, cellIndex) => (
                  <td
                    key={cellIndex}
                    className={cellIndex === 0 ? 'px-4 py-2.5 font-mono text-[12px] font-bold text-brand-dark break-words' : 'px-4 py-2.5 text-ink/90 leading-relaxed'}
                  >
                    {cell}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {/* 手機：一列一張卡，不用左右滑 */}
      <div className="sm:hidden rounded-2xl border border-edge bg-white divide-y divide-edge">
        {rows.map((row, index) => (
          <div key={index} className="px-4 py-3">
            <div className="font-mono text-[12px] font-bold text-brand-dark break-words">{row[0]}</div>
            <div className="mt-1 text-[13px] leading-relaxed text-ink/90">{row[1]}</div>
          </div>
        ))}
      </div>
    </>
  )
}

function Callout({ tone = 'info', children }) {
  const styles = {
    info: { box: 'border-brand-pale bg-brand-softer text-brand-dark', Icon: Info },
    warn: { box: 'border-[#E8D9B5] bg-[#FFF8E7] text-gold-ink', Icon: AlertTriangle },
  }[tone]
  const { Icon } = styles
  return (
    <div className={`flex gap-3 rounded-2xl border px-4 py-3 text-[13px] leading-relaxed ${styles.box}`}>
      <Icon size={16} className="mt-0.5 shrink-0" />
      <div>{children}</div>
    </div>
  )
}

function Section({ id, eyebrow, title, children }) {
  return (
    <section id={id} className="scroll-mt-32 lg:scroll-mt-24 space-y-4">
      <div>
        <p className="font-mono text-[11px] font-medium uppercase tracking-[0.2em] text-brand">{eyebrow}</p>
        <h2 className="mt-1.5 font-display text-xl sm:text-2xl font-bold text-ink">{title}</h2>
      </div>
      <div className="space-y-4 text-[14px] leading-relaxed text-ink/85">{children}</div>
    </section>
  )
}

const Mono = ({ children }) => (
  <code className="rounded-md bg-brand-soft px-1.5 py-0.5 font-mono text-[12px] text-brand-dark">{children}</code>
)

// ──────────────────────────────────────────────
// 頁面
// ──────────────────────────────────────────────

export default function ErpApiDocs() {
  const [copied, copy] = useCopy()
  const [active, setActive] = useState(SECTIONS[0].id)

  useEffect(() => {
    document.title = 'ERP 串接 API｜ShareBuy'
    const observer = new IntersectionObserver(
      entries => {
        const visible = entries.filter(entry => entry.isIntersecting)
        if (visible.length) setActive(visible[0].target.id)
      },
      { rootMargin: '-128px 0px -65% 0px' }
    )
    SECTIONS.forEach(section => {
      const element = document.getElementById(section.id)
      if (element) observer.observe(element)
    })
    return () => observer.disconnect()
  }, [])

  const curlExample = `curl "${BASE_URL}/orders?status=to_ship" \\\n  -H "Authorization: Bearer sbk_你的金鑰"`

  return (
    <div className="min-h-screen bg-cream font-sans text-ink">
      {/* 頂部 */}
      <header className="sticky top-0 z-20 border-b border-edge bg-white/85 backdrop-blur-md">
        <div className="mx-auto flex h-16 max-w-6xl items-center justify-between gap-3 px-4 sm:px-6">
          <div className="flex items-center gap-2.5 min-w-0">
            <img src={LogoIcon} alt="" className="h-8 w-8 rounded-lg object-cover shadow-sm" />
            <img src={LogoText} alt="ShareBuy" className="h-5 w-auto object-contain mix-blend-multiply" />
            <span className="hidden sm:inline-block ml-1 rounded-full bg-brand-soft px-2.5 py-0.5 text-[11px] font-bold text-brand">
              開發者文件
            </span>
          </div>
          <Link
            to="/vendor/settings"
            className="inline-flex items-center gap-1.5 rounded-full border border-edge bg-white px-3.5 py-1.5 text-xs font-bold text-muted hover:text-ink transition-colors"
          >
            <ArrowLeft size={14} /> 回廠商後台
          </Link>
        </div>
      </header>

      {/* 標題區 */}
      <div className="border-b border-edge bg-gradient-to-b from-white to-cream">
        <div className="mx-auto max-w-6xl px-4 sm:px-6 py-10 sm:py-14">
          <p className="font-mono text-[11px] font-medium uppercase tracking-[0.25em] text-brand">ERP API · v1</p>
          <h1 className="mt-3 font-display text-3xl sm:text-4xl font-bold text-ink">ERP 串接 API</h1>
          <p className="mt-3 max-w-2xl text-[15px] leading-relaxed text-muted">
            讓廠商的 ERP 自動讀取 ShareBuy 的出貨單：收件資訊、品項與料號、成本價貨款、退貨與月結狀態。
            資料格式是 JSON，只能讀取，不會修改 ShareBuy 的任何資料。
          </p>
          <div className="mt-6 flex flex-wrap gap-2">
            {[
              { Icon: KeyRound, text: 'API 金鑰驗證' },
              { Icon: RefreshCw, text: '依更新時間增量同步' },
              { Icon: ShieldCheck, text: '只讀、只看自家訂單' },
            ].map(({ Icon, text }) => (
              <span key={text} className="inline-flex items-center gap-1.5 rounded-full border border-edge bg-white px-3 py-1.5 text-xs font-bold text-ink shadow-sm">
                <Icon size={13} className="text-brand" /> {text}
              </span>
            ))}
          </div>
        </div>
      </div>

      {/* 手機版目錄 */}
      <nav className="lg:hidden sticky top-16 z-10 border-b border-edge bg-cream/95 backdrop-blur">
        <div className="mx-auto flex max-w-6xl gap-2 overflow-x-auto px-4 py-2.5">
          {SECTIONS.map(section => (
            <a
              key={section.id}
              href={`#${section.id}`}
              className={`whitespace-nowrap rounded-full px-3 py-1 text-xs font-bold transition-colors ${
                active === section.id ? 'bg-ink text-white' : 'bg-white border border-edge text-muted'
              }`}
            >
              {section.label}
            </a>
          ))}
        </div>
      </nav>

      <div className="mx-auto flex max-w-6xl gap-10 px-4 sm:px-6 py-10">
        {/* 桌面版目錄 */}
        <aside className="hidden lg:block w-52 shrink-0">
          <div className="sticky top-24 space-y-0.5">
            <p className="mb-2 px-3 text-[11px] font-bold tracking-wider text-muted/70">目錄</p>
            {SECTIONS.map(section => (
              <a
                key={section.id}
                href={`#${section.id}`}
                className={`block rounded-full px-3 py-1.5 text-[13px] font-bold transition-colors ${
                  active === section.id ? 'bg-brand-soft text-brand' : 'text-muted hover:text-ink hover:bg-white'
                }`}
              >
                {section.label}
              </a>
            ))}
          </div>
        </aside>

        <main className="min-w-0 flex-1 space-y-14 pb-20">
          <Section id="overview" eyebrow="Overview" title="概覽">
            <p>
              ShareBuy 採「平台買進再賣」：消費者向 ShareBuy 購買，ShareBuy 向廠商進貨，並請廠商直接出貨給消費者（代發貨）。
              所以對廠商 ERP 來說，每張訂單就是一張「ShareBuy 下給您的出貨單」，金額是 ShareBuy 應付給您的成本價貨款。
            </p>
            <div className="grid gap-3 sm:grid-cols-3">
              {[
                { title: '出貨', body: '收件人、配送方式、門市、品項與數量，組合商品已拆成單品。' },
                { title: '帳務', body: '每個品項的成本價 × 件數、退貨件數，以及月結撥款狀態。' },
                { title: '物流與退貨', body: '物流單號、出貨與送達時間，退貨的寄回方式與收貨狀況。' },
              ].map(card => (
                <div key={card.title} className="rounded-2xl border border-edge bg-white p-4 shadow-sm">
                  <div className="text-sm font-bold text-ink">{card.title}</div>
                  <div className="mt-1 text-[13px] text-muted leading-relaxed">{card.body}</div>
                </div>
              ))}
            </div>
          </Section>

          <Section id="start" eyebrow="Getting started" title="開始之前">
            <ol className="space-y-3">
              {[
                <>廠商登入 ShareBuy 廠商後台，到「設定」→「ERP 串接」按「產生金鑰」。</>,
                <>複製金鑰（<Mono>sbk_</Mono> 開頭）。完整金鑰只會顯示這一次，請存在 ERP 的安全設定裡。</>,
                <>所有 API 都在下面這個網址底下：</>,
              ].map((text, index) => (
                <li key={index} className="flex gap-3">
                  <span className="flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-brand text-[12px] font-black text-white">
                    {index + 1}
                  </span>
                  <span className="pt-0.5">{text}</span>
                </li>
              ))}
            </ol>
            <div className="flex flex-col sm:flex-row sm:items-center gap-2 rounded-2xl border border-edge bg-white p-3 shadow-sm">
              <code className="min-w-0 flex-1 break-all px-1 font-mono text-[13px] font-medium text-ink">{BASE_URL}</code>
              <CopyButton text={BASE_URL} id="base" copied={copied} onCopy={copy} tone="light" />
            </div>
          </Section>

          <Section id="auth" eyebrow="Authentication" title="驗證">
            <p>每個請求都要在 HTTP 標頭帶上金鑰：</p>
            <CodeBlock title="HTTP Header" id="auth-header" copied={copied} onCopy={copy} code="Authorization: Bearer sbk_你的金鑰" />
            <Callout tone="warn">
              金鑰等於您這家廠商訂單資料的鑰匙，請不要放在前端網頁、聊天群組或 email 裡。懷疑外流時，到設定頁撤銷，金鑰會立刻失效，再產生一把新的即可。
            </Callout>
          </Section>

          <Section id="list" eyebrow="Endpoint" title="讀取訂單列表">
            <Endpoint path="/api/erp/v1/orders" />
            <p>依更新時間由舊到新排序。只會回傳已付款的訂單，以及您自家的商品品項。</p>
            <Table
              head={['參數', '說明']}
              rows={[
                ['updated_since', <>選填。只回傳這個時間之後有變動的訂單，ISO 8601 格式，例如 <Mono>2026-10-01T00:00:00+08:00</Mono>，也可以只寫日期 <Mono>2026-10-01</Mono>。</>],
                ['status', <>選填。<Mono>to_ship</Mono> 待出貨、<Mono>shipped</Mono> 已出貨、<Mono>delivered</Mono> 已送達、<Mono>cancelled</Mono> 已取消。</>],
                ['page', '選填，預設 1。'],
                ['page_size', '選填，預設 50，最多 100。'],
              ]}
            />
            <CodeBlock title="範例：curl" id="curl" copied={copied} onCopy={copy} code={curlExample} />
            <CodeBlock title="回應" id="sample" copied={copied} onCopy={copy} code={SAMPLE_RESPONSE} />
            <p>
              還有下一頁時 <Mono>next_page</Mono> 是下一頁的頁碼，沒有時是 <Mono>null</Mono>。
              <Mono>server_time</Mono> 是 ShareBuy 伺服器現在的時間，可以拿來校正時差。
            </p>
          </Section>

          <Section id="detail" eyebrow="Endpoint" title="讀取單張訂單">
            <Endpoint path="/api/erp/v1/orders/{order_id}" />
            <p>
              回傳 <Mono>{'{ "success": true, "order": { … } }'}</Mono>，訂單內容跟列表裡的一樣。不是您的訂單、或還沒付款的訂單會回 404。
            </p>
          </Section>

          <Section id="fields" eyebrow="Reference" title="欄位說明">
            <h3 className="text-base font-bold text-ink">訂單</h3>
            <Table
              head={['欄位', '說明']}
              rows={[
                ['order_id', 'ShareBuy 訂單編號（UUID），請用它當 ERP 出貨單的對應鍵。'],
                ['created_at / updated_at', '下單時間／最後更新時間。訂單、物流或退貨有任何變動時 updated_at 都會更新。'],
                ['status', '出貨狀態摘要，見「狀態值」。'],
                ['shipping_status', 'ShareBuy 內部的出貨狀態，見「狀態值」。'],
                ['cancel_requested', '消費者已申請取消、等待處理時是 true；這時請先不要出貨。'],
                ['cost_amount', 'ShareBuy 應付給您的貨款合計（成本價 × 件數）。有品項還沒設定成本價時是 null。'],
                ['settlement', '月結資訊：status（貨款狀態）、amount_due（應撥金額）、payout_batch_id（月結單號）。訂單還沒完成時是 null。'],
              ]}
            />
            <h3 className="pt-2 text-base font-bold text-ink">shipping · 配送</h3>
            <Table
              head={['欄位', '說明']}
              rows={[
                ['method / method_label', <><Mono>UNIMARTC2C</Mono> 7-ELEVEN 取貨、<Mono>TCAT</Mono> 黑貓宅配。</>],
                ['store_id / store_name / store_address', '7-ELEVEN 取貨門市；宅配時是 null。'],
                ['recipient_name / recipient_phone', '收件人姓名、手機。'],
                ['postal_code / address', '宅配地址；超商取貨時是 null。'],
                ['recipient_masked', '收件人資料已遮罩時是 true，見「個資」。'],
              ]}
            />
            <h3 className="pt-2 text-base font-bold text-ink">items · 品項</h3>
            <Table
              head={['欄位', '說明']}
              rows={[
                ['vendor_sku', '您在 ShareBuy 填的廠商料號，用來對應 ERP 的庫存；沒填時是 null。'],
                ['product_id / product_name', 'ShareBuy 商品編號與品名。'],
                ['quantity', '購買數量。'],
                ['returned_quantity', '已完成退款的退貨件數。'],
                ['unit_cost / cost_amount', '單件成本價／這個品項的貨款（成本價 × 數量）。訂單完成時的成本價會鎖定，之後調整不影響。'],
                ['is_bundle / bundle_items', '組合商品時，bundle_items 列出要裝箱的單品與數量（已乘上購買組數）。'],
              ]}
            />
            <h3 className="pt-2 text-base font-bold text-ink">logistics、returns · 物流與退貨</h3>
            <Table
              head={['欄位', '說明']}
              rows={[
                ['logistics.carrier / tracking_number', '物流商與物流單號（您在後台回填的）。'],
                ['logistics.ecpay_logistics_id / cvs_payment_no', '綠界物流編號、7-ELEVEN 寄貨編號。'],
                ['logistics.shipped_at / delivered_at', '出貨時間、送達時間。'],
                ['returns[]', '退貨申請：return_id、order_item_id（整張退貨時是 null）、quantity、status、return_method（home 宅配寄回倉庫／cvs 7-ELEVEN 寄到退貨門市）、received_condition、requested_at、returned_at。'],
              ]}
            />
          </Section>

          <Section id="statuses" eyebrow="Reference" title="狀態值">
            <div className="grid gap-4 md:grid-cols-2">
              <Table
                head={['status', '意思']}
                rows={[
                  ['to_ship', '待出貨（含備貨中）'],
                  ['shipped', '已出貨'],
                  ['delivered', '已送達'],
                  ['cancelled', '已取消，請不要出貨'],
                ]}
              />
              <Table
                head={['returns[].status', '意思']}
                rows={[
                  ['approved', '已核准，等消費者寄回'],
                  ['returning', '消費者已寄出'],
                  ['received', '您已確認收貨'],
                  ['refunding / refunded', 'ShareBuy 退款中／已退款'],
                  ['rejected', '不予退款'],
                ]}
              />
            </div>
            <Table
              head={['settlement.status', '意思']}
              rows={[
                ['pending', '訂單完成，等待撥款資格（過鑑賞期）'],
                ['cost_missing', '有品項還沒設定成本價，暫不列入月結'],
                ['eligible / included', '可列入月結／已列入月結單'],
                ['payout_pending / paid', '月結撥款處理中／已撥款'],
                ['refunded / cancelled', '整張退款或取消，不撥款'],
              ]}
            />
          </Section>

          <Section id="sync" eyebrow="Guide" title="建議的同步方式">
            <p>
              用排程每 5～10 分鐘呼叫一次，帶上次同步到的最後一筆 <Mono>updated_at</Mono>。
              同一張訂單出貨、送達、退貨時都會再出現一次，用 <Mono>order_id</Mono> 更新 ERP 裡的那張出貨單即可。
            </p>
            <CodeBlock title="虛擬碼" id="sync" copied={copied} onCopy={copy} code={SYNC_CODE} />
            <Callout>
              <Mono>updated_since</Mono> 是「大於等於」，邊界上的訂單可能重複出現，請用 <Mono>order_id</Mono> 去重，不要直接新增。
            </Callout>
          </Section>

          <Section id="errors" eyebrow="Reference" title="錯誤與限制">
            <p>錯誤時回應 <Mono>{'{ "success": false, "err": "錯誤說明" }'}</Mono>：</p>
            <Table
              head={['HTTP', '原因']}
              rows={[
                ['400', '參數格式錯誤，例如 updated_since 不是有效時間、status 不是支援的值。'],
                ['401', '沒有帶金鑰、金鑰錯誤或已撤銷。'],
                ['403', '廠商帳號尚未通過審核或已停用。'],
                ['404', '找不到訂單（不是您的訂單或還沒付款）。'],
                ['429', '呼叫太頻繁：每把金鑰每分鐘最多 60 次，請稍後再試。'],
              ]}
            />
          </Section>

          <Section id="privacy" eyebrow="Privacy" title="個資與不提供的資料">
            <div className="flex gap-3 rounded-2xl border border-edge bg-white p-4 shadow-sm">
              <Lock size={18} className="mt-0.5 shrink-0 text-brand" />
              <p className="text-[13px] leading-relaxed">
                訂單完成、取消，或送達超過 30 天後，收件人資料會遮罩（例如 <Mono>林*美</Mono>、<Mono>0911***333</Mono>），地址不再提供。
                需要保留出貨紀錄的話，請在出貨當下存進 ERP。
              </p>
            </div>
            <p>以下資料屬於 ShareBuy 與消費者之間的交易，API 不提供：</p>
            <div className="flex flex-wrap gap-2">
              {['消費者付款金額與售價', '運費', '優惠碼', 'KOC 推廣資訊', '消費者 Email', '付款與交易編號', 'ShareBuy 開給消費者的發票'].map(item => (
                <span key={item} className="rounded-full border border-edge bg-white px-3 py-1 text-xs font-bold text-muted">{item}</span>
              ))}
            </div>
          </Section>
        </main>
      </div>

      <footer className="border-t border-edge bg-white">
        <div className="mx-auto max-w-6xl px-4 sm:px-6 py-6 text-xs text-muted">
          有串接問題請透過廠商後台的客服聊天室聯絡 ShareBuy。
        </div>
      </footer>
    </div>
  )
}
