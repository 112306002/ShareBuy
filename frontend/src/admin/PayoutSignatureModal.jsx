import React, { useCallback, useEffect, useRef, useState } from 'react'
import { Eraser, Loader2, PenLine, ShieldCheck, X } from 'lucide-react'

// ======================================================
// 撥款電子簽核視窗
//
// 金流管理員確認撥款前必須：核對撥款內容 → 勾選聲明 → 重新輸入密碼 → 手寫簽名。
// 送出後由後端驗證密碼、保存簽名圖與撥款內容快照（PayoutSignature），
// 聲明文字以後端產生的版本為準，這裡顯示的是同一套句型（payoutSignatureStatement.js）
// 讓簽署人先看過。
// ======================================================

const CANVAS_HEIGHT = 170

function SignaturePad({ onChange }) {
  const canvasRef = useRef(null)
  const drawingRef = useRef(false)
  const lastPointRef = useRef(null)
  const inkRef = useRef(false)
  const [hasInk, setHasInk] = useState(false)

  // 只處理畫布本身（尺寸、白底、筆刷），不動 React state，才能放在 effect 裡初始化
  const paintBlankCanvas = useCallback(() => {
    const canvas = canvasRef.current
    if (!canvas) return
    const ratio = window.devicePixelRatio || 1
    const width = canvas.parentElement.clientWidth
    canvas.width = width * ratio
    canvas.height = CANVAS_HEIGHT * ratio
    canvas.style.width = `${width}px`
    canvas.style.height = `${CANVAS_HEIGHT}px`
    const ctx = canvas.getContext('2d')
    ctx.setTransform(ratio, 0, 0, ratio, 0, 0)
    ctx.fillStyle = '#FFFFFF'
    ctx.fillRect(0, 0, width, CANVAS_HEIGHT)
    ctx.lineWidth = 2.2
    ctx.lineCap = 'round'
    ctx.lineJoin = 'round'
    ctx.strokeStyle = '#1A1A18'
    inkRef.current = false
  }, [])

  useEffect(() => {
    paintBlankCanvas()
  }, [paintBlankCanvas])

  const handleClear = () => {
    paintBlankCanvas()
    setHasInk(false)
    onChange('')
  }

  const pointOf = (event) => {
    const rect = canvasRef.current.getBoundingClientRect()
    return { x: event.clientX - rect.left, y: event.clientY - rect.top }
  }

  const handlePointerDown = (event) => {
    event.preventDefault()
    canvasRef.current.setPointerCapture(event.pointerId)
    drawingRef.current = true
    lastPointRef.current = pointOf(event)
  }

  const handlePointerMove = (event) => {
    if (!drawingRef.current) return
    const ctx = canvasRef.current.getContext('2d')
    const point = pointOf(event)
    ctx.beginPath()
    ctx.moveTo(lastPointRef.current.x, lastPointRef.current.y)
    ctx.lineTo(point.x, point.y)
    ctx.stroke()
    lastPointRef.current = point
    if (!inkRef.current) {
      inkRef.current = true
      setHasInk(true)
    }
  }

  const handlePointerUp = () => {
    if (!drawingRef.current) return
    drawingRef.current = false
    if (inkRef.current) onChange(canvasRef.current.toDataURL('image/png'))
  }

  return (
    <div>
      <div className="relative overflow-hidden rounded-xl border border-dashed border-[#C9C2B6] bg-white">
        <canvas
          ref={canvasRef}
          className="block touch-none cursor-crosshair"
          onPointerDown={handlePointerDown}
          onPointerMove={handlePointerMove}
          onPointerUp={handlePointerUp}
          onPointerLeave={handlePointerUp}
        />
        {!hasInk && (
          <div className="pointer-events-none absolute inset-0 flex items-center justify-center gap-2 text-xs font-bold text-[#C9C2B6]">
            <PenLine size={16} />
            請在此處簽名
          </div>
        )}
        <div className="pointer-events-none absolute bottom-8 left-6 right-6 border-b border-[#E2DDD4]" />
      </div>
      <button
        type="button"
        onClick={handleClear}
        className="mt-2 inline-flex items-center gap-1 text-[10px] font-bold text-[#8C8880] hover:text-[#1A1A18]"
      >
        <Eraser size={12} />
        清除重簽
      </button>
    </div>
  )
}

// 由呼叫端在需要簽核時才掛載（{request && <PayoutSignatureModal />}），
// 每次打開都是全新的 state，不會殘留上一筆的密碼或簽名。
export default function PayoutSignatureModal({
  title,
  summary = [],
  statement,
  action,
  showReference = false,
  onClose,
  onSubmit,
}) {
  const [password, setPassword] = useState('')
  const [agree, setAgree] = useState(false)
  const [signatureImage, setSignatureImage] = useState('')
  const [reference, setReference] = useState('')
  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState('')

  const danger = action !== 'completed'
  const canSubmit = agree && password && signatureImage && !submitting

  const handleSubmit = async () => {
    if (!canSubmit) return
    setSubmitting(true)
    setError('')
    try {
      await onSubmit({
        Password: password,
        Agree: true,
        Signature_image: signatureImage,
        reference: reference.trim(),
      })
    } catch (err) {
      setError(err?.message || '簽核失敗，請稍後再試')
      setSubmitting(false)
    }
  }

  return (
    <div className="fixed inset-0 z-50 flex items-end justify-center bg-black/40 p-0 sm:items-center sm:p-4">
      <div className="max-h-[92vh] w-full max-w-lg overflow-y-auto rounded-t-3xl bg-white p-5 shadow-2xl sm:rounded-3xl sm:p-6">
        <div className="mb-4 flex items-start justify-between gap-3">
          <div className="flex items-center gap-2">
            <ShieldCheck size={20} className="text-[#C8522A]" />
            <h2 className="text-base font-black text-[#1A1A18]">{title}</h2>
          </div>
          <button
            type="button"
            onClick={onClose}
            disabled={submitting}
            className="rounded-lg p-1 text-[#8C8880] hover:bg-[#F5F0E8]"
          >
            <X size={18} />
          </button>
        </div>

        <dl className="mb-4 grid grid-cols-[auto,1fr] gap-x-4 gap-y-1.5 rounded-2xl bg-[#F8F6F2] p-4 text-xs">
          {summary.map(({ label, value }) => (
            <React.Fragment key={label}>
              <dt className="font-bold text-[#8C8880]">{label}</dt>
              <dd className="break-all font-bold text-[#1A1A18]">{value || '—'}</dd>
            </React.Fragment>
          ))}
        </dl>

        {showReference && (
          <label className="mb-4 block">
            <span className="mb-1 block text-[11px] font-bold text-[#1A1A18]">銀行交易編號／匯款備註（選填）</span>
            <input
              type="text"
              value={reference}
              onChange={(e) => setReference(e.target.value)}
              maxLength={100}
              className="w-full rounded-xl border border-[#E2DDD4] px-3 py-2 text-xs outline-none focus:border-[#C8522A]"
            />
          </label>
        )}

        <div className="mb-4 rounded-2xl border border-[#E2DDD4] p-4 text-[11px] leading-relaxed text-[#1A1A18]">
          {statement}
        </div>

        <label className="mb-4 flex cursor-pointer items-start gap-2 text-[11px] font-bold text-[#1A1A18]">
          <input
            type="checkbox"
            checked={agree}
            onChange={(e) => setAgree(e.target.checked)}
            className="mt-0.5 accent-[#C8522A]"
          />
          我已閱讀並同意上述簽署聲明
        </label>

        <div className="mb-4">
          <span className="mb-1 block text-[11px] font-bold text-[#1A1A18]">手寫簽名</span>
          <SignaturePad onChange={setSignatureImage} />
        </div>

        <label className="mb-4 block">
          <span className="mb-1 block text-[11px] font-bold text-[#1A1A18]">輸入登入密碼以驗證身分</span>
          <input
            type="password"
            value={password}
            autoComplete="current-password"
            onChange={(e) => setPassword(e.target.value)}
            onKeyDown={(e) => e.key === 'Enter' && handleSubmit()}
            className="w-full rounded-xl border border-[#E2DDD4] px-3 py-2 text-xs outline-none focus:border-[#C8522A]"
          />
        </label>

        {error && (
          <p className="mb-3 rounded-xl bg-[#FFF0F0] px-3 py-2 text-[11px] font-bold text-[#D93025]">{error}</p>
        )}

        <div className="flex justify-end gap-2">
          <button
            type="button"
            onClick={onClose}
            disabled={submitting}
            className="rounded-xl border border-[#E2DDD4] bg-white px-4 py-2.5 text-xs font-bold text-[#1A1A18] hover:bg-[#F5F0E8]"
          >
            取消
          </button>
          <button
            type="button"
            onClick={handleSubmit}
            disabled={!canSubmit}
            className={`inline-flex items-center gap-2 rounded-xl px-4 py-2.5 text-xs font-bold text-white disabled:cursor-not-allowed disabled:opacity-50 ${
              danger ? 'bg-[#D93025] hover:bg-[#B8261D]' : 'bg-[#C8522A] hover:bg-[#B44825]'
            }`}
          >
            {submitting && <Loader2 size={14} className="animate-spin" />}
            簽署並送出
          </button>
        </div>
      </div>
    </div>
  )
}
