import React, { useCallback, useEffect, useMemo, useState } from 'react'
import {
  AlertCircle,
  Banknote,
  CheckCircle2,
  Download,
  Loader2,
  RefreshCw,
  ReceiptText,
  ShieldCheck,
  TrendingUp,
  XCircle,
} from 'lucide-react'

import {
  getKocPerformance,

  getAdminKocPayouts,
  confirmAdminKocPayout,
  exportKocPayoutTransfers,
  getPayoutSignatures,
  getPayoutSignatureDetail,
} from '../api/platform'
import { getErrorMessage } from '../errorMessage'
import PayoutSignatureModal from './PayoutSignatureModal'
import { buildStatement } from './payoutSignatureStatement'
import {
  money,
  dateText,
  deviceText,
  dateTimeText,
} from './financeUtils'
import {
  StatusBadge,
  SummaryCard,
  EmptyState,
  ActionButton,
} from './financeShared'


const roasText = (roas) =>
  roas === null || roas === undefined
    ? '—'
    : `${Number(roas).toFixed(2)}x`


const normalizeKocList = (data) => {
  if (Array.isArray(data)) return data
  if (Array.isArray(data?.payouts)) return data.payouts
  return []
}


// ======================================================
// 主頁
// ======================================================

export default function AdminKocFinance() {
  const adminId =
    localStorage.getItem('admin_id')

  // 電子簽核視窗：{ title, summary, statement, action, showReference, submit }
  const [signRequest, setSignRequest] =
    useState(null)

  // 簽核紀錄
  const [signatures, setSignatures] =
    useState([])

  const [signatureDetail, setSignatureDetail] =
    useState(null)

  const [signaturesError, setSignaturesError] =
    useState('')

  const [activeTab, setActiveTab] =
    useState('koc')

  const [loading, setLoading] =
    useState(true)

  const [refreshing, setRefreshing] =
    useState(false)

  const [error, setError] =
    useState('')

  const [processingKey] =
    useState('')

  // KOC 合作成效
  const [kocPerformance, setKocPerformance] =
    useState(null)

  const [kocPerformanceError, setKocPerformanceError] =
    useState('')

  // KOC 分潤
  const [kocPayouts, setKocPayouts] =
    useState([])

  // --- 網頁內建彈窗狀態 (Toast) ---
  const [toast, setToast] = useState({ show: false, msg: '', type: 'success' })

  const showToast = (msg, type = 'success') => {
    setToast({ show: true, msg, type })
    setTimeout(() => {
      setToast(prev => ({ ...prev, show: false }))
    }, 3000)
  }

  // ======================================================
  // 載入
  // ======================================================

  const loadAll = useCallback(
    async (showMainLoader = true) => {
      if (!adminId) {
        setError(
          '找不到管理員登入資訊，請重新登入。'
        )
        setLoading(false)
        return
      }

      if (showMainLoader) {
        setLoading(true)
      } else {
        setRefreshing(true)
      }

      setError('')

      try {
        const [
          kocRes,
          signatureRes,
          performanceRes,
        ] = await Promise.all([
          getAdminKocPayouts({
            Admin_id: adminId,
            status: 'pending',
          }),

          // 簽核紀錄載入失敗只影響「撥款簽核紀錄」分頁，不拖垮整個財務頁
          getPayoutSignatures({
            Admin_id: adminId,
            payout_type: 'koc_payout',
          }).catch((err) => {
            console.error('撥款簽核紀錄載入失敗', err)
            return { failed: true, err }
          }),

          getKocPerformance({
            Admin_id: adminId,
          }).catch((err) => {
            console.error('KOC 合作成效載入失敗', err)
            return { failed: true, err }
          }),
        ])

        setKocPayouts(
          normalizeKocList(kocRes.data)
        )

        setSignatures(
          signatureRes.data?.signatures || []
        )

        setSignaturesError(
          signatureRes.failed
            ? getErrorMessage(signatureRes.err, '撥款簽核紀錄載入失敗，請稍後再試。')
            : ''
        )

        setKocPerformance(
          performanceRes.failed ? null : performanceRes.data
        )

        setKocPerformanceError(
          performanceRes.failed
            ? getErrorMessage(performanceRes.err, 'KOC 合作成效載入失敗，請稍後再試。')
            : ''
        )
      } catch (err) {
        console.error(
          'AdminKocFinance 載入失敗',
          err
        )

        setError(
          err.response?.data?.err ||
            '財務資料載入失敗，請稍後再試。'
        )
      } finally {
        setLoading(false)
        setRefreshing(false)
      }
    },
    [adminId]
  )


  useEffect(() => {
    loadAll()
  }, [loadAll])


  // ======================================================
  // 統計
  // ======================================================

  const pendingKocAmount =
    useMemo(
      () =>
        kocPayouts.reduce(
          (sum, item) =>
            sum +
            Number(
              item.Amount ??
                item.amount ??
                0
            ),
          0
        ),
      [kocPayouts]
    )


  // ======================================================
  // KOC 分潤操作
  // ======================================================

  const handleConfirmKocPayout =
    (payout, newStatus) => {
      const payoutId =
        payout.Payout_id ??
        payout.payout_id

      const amount =
        payout.Amount ??
        payout.amount ??
        0

      const payeeName =
        payout.Koc_name ?? ''

      setSignRequest({
        title:
          newStatus === 'completed'
            ? '簽核：確認 KOC 撥款已匯出'
            : '簽核：KOC 撥款匯款失敗',
        action: newStatus,
        successMsg: 'KOC 撥款簽核完成！',
        summary: [
          { label: '撥款單號', value: `#${payoutId}` },
          { label: '收款 KOC', value: payeeName },
          { label: '收款帳戶', value: payout.Bank_display },
          { label: '金額', value: money(amount) },
          { label: '申請日期', value: dateText(payout.Payout_date) },
        ],
        statement: buildStatement({
          typeLabel: 'KOC 分潤撥款',
          refId: payoutId,
          payeeName,
          amount,
          action: newStatus,
        }),
        submit: async (signature) => {
          const res =
            await confirmAdminKocPayout({
              Admin_id: adminId,
              payout_id: payoutId,
              status: newStatus,
              Password: signature.Password,
              Agree: signature.Agree,
              Signature_image: signature.Signature_image,
            })

          if (res.data?.success === false) {
            throw new Error(res.data.err || 'KOC 撥款處理失敗')
          }
        },
      })
    }


  const handleSignSubmit = async (signature) => {
    try {
      await signRequest.submit(signature)
    } catch (err) {
      throw new Error(getErrorMessage(err, '簽核失敗，請稍後再試'))
    }

    showToast(signRequest.successMsg || '簽核完成！', 'success')
    setSignRequest(null)
    await loadAll(false)
  }


  const handleViewSignature = async (signatureId) => {
    try {
      const res =
        await getPayoutSignatureDetail({
          Admin_id: adminId,
          signature_id: signatureId,
        })

      setSignatureDetail(res.data?.signature || null)
    } catch (err) {
      showToast(getErrorMessage(err, '讀取簽核紀錄失敗'), 'error')
    }
  }


  const handleExportKoc = async () => {
    try {
      const res =
        await exportKocPayoutTransfers({
          Admin_id: adminId,
          status: 'pending',
        })

      const blob =
        new Blob([res.data], {
          type: 'text/csv;charset=utf-8;',
        })

      const url =
        window.URL.createObjectURL(blob)

      const link =
        document.createElement('a')

      link.href = url

      link.download =
        `koc_payouts_${new Date()
          .toISOString()
          .slice(0, 10)}.csv`

      document.body.appendChild(link)
      link.click()
      link.remove()

      window.URL.revokeObjectURL(url)
    } catch (err) {
      showToast(err.response?.data?.err || '匯出 KOC 撥款 CSV 失敗', 'error')
    }
  }


  // ======================================================
  // Tabs
  // ======================================================

  const tabs = [
    {
      key: 'koc',
      label: 'KOC 分潤',
      icon: Banknote,
    },
    {
      key: 'performance',
      label: 'KOC 合作成效',
      icon: TrendingUp,
    },
    {
      key: 'signatures',
      label: '撥款簽核紀錄',
      icon: ShieldCheck,
    },
  ]


  // ======================================================
  // Loading
  // ======================================================

  if (loading) {
    return (
      <div className="flex min-h-[520px] flex-col items-center justify-center gap-3 text-muted">
        <Loader2
          size={28}
          className="animate-spin text-brand"
        />

        <p className="text-sm font-bold">
          財務資料載入中...
        </p>
      </div>
    )
  }


  // ======================================================
  // UI
  // ======================================================

  return (
    <div className="space-y-6 animate-in fade-in duration-300 sm:space-y-8 relative">
      {/* Header */}
      <div className="flex flex-col gap-4 lg:flex-row lg:items-start lg:justify-between">
        <div>
          <p className="font-mono text-brand font-medium text-[10px] md:text-xs tracking-[0.25em] mb-2 md:mb-2.5 uppercase">KOC FINANCE</p>
          <h1 className="text-2xl md:text-[28px] font-display font-bold text-ink">
            KOC 財務管理
          </h1>

          <p className="mt-2 max-w-3xl text-[11px] leading-relaxed text-muted sm:text-xs">
            KOC 分潤由平台負擔，依訂單完成情況計算，KOC 申請提領後由財務管理員確認匯款並完成電子簽核。
          </p>
        </div>

        <button
          type="button"
          onClick={() => loadAll(false)}
          disabled={refreshing}
          className="inline-flex items-center justify-center gap-2 rounded-xl border border-edge bg-white px-4 py-2.5 text-xs font-bold text-ink hover:bg-cream disabled:opacity-50"
        >
          <RefreshCw
            size={15}
            className={
              refreshing
                ? 'animate-spin'
                : ''
            }
          />

          更新資料
        </button>
      </div>


      {/* 錯誤 */}
      {error && (
        <div className="flex items-start gap-3 rounded-2xl border border-[#FFD7D2] bg-[#FFF0F0] p-4 text-xs text-[#D93025]">
          <AlertCircle
            size={18}
            className="shrink-0"
          />

          <p className="font-bold">
            {error}
          </p>
        </div>
      )}


      {/* KOC 財務摘要 */}
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
        <SummaryCard
          title="待撥 KOC 分潤"
          value={pendingKocAmount}
          hint={`${kocPayouts.length} 筆待處理`}
          icon={Banknote}
          emphasis
        />

        <SummaryCard
          title="撥款原則"
          value={0}
          hint="KOC 分潤由平台負擔，訂單完成後即可申請提領。"
          icon={CheckCircle2}
        />
      </div>


      {/* Tabs */}
      <div className="flex flex-wrap gap-2 border-b border-edge pb-3">
        {tabs.map((tab) => {
          const Icon = tab.icon

          return (
            <button
              key={tab.key}
              type="button"
              onClick={() =>
                setActiveTab(tab.key)
              }
              className={`inline-flex items-center gap-2 rounded-xl px-4 py-2.5 text-xs font-black transition-colors ${
                activeTab === tab.key
                  ? 'bg-cream text-ink'
                  : 'text-muted hover:bg-mist hover:text-ink'
              }`}
            >
              <Icon size={15} />
              {tab.label}
            </button>
          )
        })}
      </div>


      {/* ==================================================
          KOC 分潤
      ================================================== */}
      {activeTab === 'koc' && (
        <section className="space-y-5">
          <div className="overflow-hidden rounded-[1.5rem] border border-edge bg-white">
            <div className="flex flex-col gap-3 border-b border-edge bg-mist px-5 py-4 sm:flex-row sm:items-center sm:justify-between">
              <div>
                <h2 className="text-sm font-black text-ink">
                  KOC 待撥款
                </h2>

                <p className="mt-1 text-[10px] text-muted">
                  KOC 申請提領後，在這裡確認匯款並完成電子簽核。
                </p>
              </div>

              <ActionButton
                onClick={handleExportKoc}
                disabled={
                  kocPayouts.length === 0
                }
              >
                <span className="inline-flex items-center gap-1.5">
                  <Download size={13} />
                  匯出 CSV
                </span>
              </ActionButton>
            </div>

            {kocPayouts.length === 0 ? (
              <EmptyState>
                目前沒有待撥的 KOC 分潤
              </EmptyState>
            ) : (
              <div className="overflow-x-auto">
                <table className="w-full min-w-[820px]">
                  <thead className="border-b border-edge">
                    <tr className="text-left text-[10px] font-bold text-muted">
                      <th className="px-5 py-3">
                        KOC
                      </th>

                      <th className="px-5 py-3">
                        銀行帳戶
                      </th>

                      <th className="px-5 py-3">
                        撥款金額
                      </th>

                      <th className="px-5 py-3">
                        申請日期
                      </th>

                      <th className="px-5 py-3">
                        狀態
                      </th>

                      <th className="px-5 py-3">
                        操作
                      </th>
                    </tr>
                  </thead>

                  <tbody className="divide-y divide-edge">
                    {kocPayouts.map(
                      (payout) => {
                        const payoutId =
                          payout.Payout_id ??
                          payout.payout_id

                        const name =
                          payout.Koc_name ??
                          payout.koc_name ??
                          '—'

                        const userId =
                          payout.Koc_user_id ??
                          payout.koc_user_id ??
                          ''

                        const bank =
                          payout.Bank_display ??
                          payout.bank_display ??
                          '—'

                        const amount =
                          payout.Amount ??
                          payout.amount ??
                          0

                        const date =
                          payout.Payout_date ??
                          payout.payout_date

                        const status =
                          payout.Status ??
                          payout.status ??
                          'pending'

                        return (
                          <tr
                            key={payoutId}
                          >
                            <td className="px-5 py-4">
                              <p className="text-xs font-black text-ink">
                                {name}
                              </p>

                              <p className="mt-1 text-[10px] text-muted">
                                {userId}
                              </p>
                            </td>

                            <td className="px-5 py-4 text-[10px] text-muted">
                              {bank}
                            </td>

                            <td className="px-5 py-4 text-xs font-black text-ink">
                              {money(
                                amount
                              )}
                            </td>

                            <td className="px-5 py-4 text-[10px] text-muted">
                              {dateText(
                                date
                              )}
                            </td>

                            <td className="px-5 py-4">
                              <StatusBadge
                                status={
                                  status
                                }
                                type="koc"
                              />
                            </td>

                            <td className="px-5 py-4">
                              <div className="flex flex-wrap gap-2">
                                <ActionButton
                                  primary
                                  disabled={
                                    processingKey ===
                                    `koc-${payoutId}`
                                  }
                                  onClick={() =>
                                    handleConfirmKocPayout(
                                      payout,
                                      'completed'
                                    )
                                  }
                                >
                                  確認已匯款
                                </ActionButton>

                                <ActionButton
                                  danger
                                  disabled={
                                    processingKey ===
                                    `koc-${payoutId}`
                                  }
                                  onClick={() =>
                                    handleConfirmKocPayout(
                                      payout,
                                      'failed'
                                    )
                                  }
                                >
                                  匯款失敗
                                </ActionButton>
                              </div>
                            </td>
                          </tr>
                        )
                      }
                    )}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        </section>
      )}


      {/* ==================================================
          KOC 合作成效
      ================================================== */}
      {activeTab === 'performance' && (
        <section className="space-y-5">
          {kocPerformanceError ? (
            <div className="rounded-[1.5rem] border border-edge bg-white">
              <EmptyState>
                {kocPerformanceError}
              </EmptyState>
            </div>
          ) : (
            <>
              <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
                <SummaryCard
                  title="KOC 帶來淨營業額"
                  value={kocPerformance?.total?.net_sales || 0}
                  hint={`${kocPerformance?.total?.net_order_count || 0} 張有效訂單（已扣除取消與退款）`}
                  icon={TrendingUp}
                  emphasis
                />

                <SummaryCard
                  title="平台付出 KOC 分潤"
                  value={kocPerformance?.total?.commission || 0}
                  hint="KOC 分潤全部由平台負擔，已排除退貨收回的部分"
                  icon={Banknote}
                />

                <SummaryCard
                  title="平台毛利"
                  value={kocPerformance?.total?.gross_profit || 0}
                  hint={
                    kocPerformance?.total?.cost_complete === false
                      ? '有商品尚未設定成本價，毛利偏高、僅供參考'
                      : '淨營業額 − 商品成本價 − KOC 分潤'
                  }
                  icon={ReceiptText}
                />

                <SummaryCard
                  title="ROAS"
                  displayValue={roasText(kocPerformance?.total?.roas)}
                  hint="淨營業額 ÷ KOC 分潤；大於 1 代表帶來的營業額高於付出的分潤"
                  icon={CheckCircle2}
                />
              </div>


              <div className="overflow-hidden rounded-[1.5rem] border border-edge bg-white">
                <div className="border-b border-edge bg-mist px-5 py-4">
                  <h2 className="text-sm font-black text-ink">
                    各活動合作成效
                  </h2>

                  <p className="mt-1 text-[10px] text-muted">
                    透過 KOC 優惠碼帶出的銷售。商品成本優先用訂單完成時的成本價，還沒完成的訂單用商品目前的成本價。
                  </p>
                </div>

                {!kocPerformance?.campaigns?.length ? (
                  <EmptyState>
                    目前還沒有 KOC 優惠碼帶出的訂單
                  </EmptyState>
                ) : (
                  <div className="overflow-x-auto">
                    <table className="w-full min-w-[900px]">
                      <thead className="border-b border-edge">
                        <tr className="text-left text-[10px] font-bold text-muted">
                          <th className="px-5 py-3">活動</th>
                          <th className="px-5 py-3 text-right">GMV</th>
                          <th className="px-5 py-3 text-right">淨營業額</th>
                          <th className="px-5 py-3 text-right">商品成本</th>
                          <th className="px-5 py-3 text-right">KOC 分潤</th>
                          <th className="px-5 py-3 text-right">平台毛利</th>
                          <th className="px-5 py-3 text-right">ROAS</th>
                        </tr>
                      </thead>

                      <tbody className="divide-y divide-edge">
                        {kocPerformance.campaigns.map((row) => (
                          <tr key={row.campaign_id} className="text-xs text-ink">
                            <td className="px-5 py-4">
                              <p className="font-bold">{row.campaign_name || '（未命名活動）'}</p>
                              <p className="text-[10px] text-muted">
                                {row.vendor_name || row.vendor_id}・{row.order_count} 單，淨 {row.net_order_count} 單
                              </p>
                            </td>
                            <td className="px-5 py-4 text-right">{money(row.gmv)}</td>
                            <td className="px-5 py-4 text-right font-bold">{money(row.net_sales)}</td>
                            <td className="px-5 py-4 text-right text-muted">
                              {money(row.cost)}
                              {!row.cost_complete && (
                                <p className="text-[9px] font-bold text-brand">成本不完整</p>
                              )}
                            </td>
                            <td className="px-5 py-4 text-right text-muted">{money(row.commission)}</td>
                            <td className={`px-5 py-4 text-right font-bold ${row.gross_profit < 0 ? 'text-[#D93025]' : 'text-[#2F6F45]'}`}>
                              {money(row.gross_profit)}
                            </td>
                            <td className={`px-5 py-4 text-right font-black ${
                              row.roas === null
                                ? 'text-muted'
                                : row.roas >= 1
                                  ? 'text-brand'
                                  : 'text-[#D93025]'
                            }`}>
                              {roasText(row.roas)}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
              </div>
            </>
          )}
        </section>
      )}


      {/* ==================================================
          撥款簽核紀錄
      ================================================== */}
      {activeTab === 'signatures' && (
        <section className="space-y-5">
          <div className="overflow-hidden rounded-[1.5rem] border border-edge bg-white">
            <div className="border-b border-edge bg-mist px-5 py-4">
              <h2 className="text-sm font-black text-ink">
                KOC 分潤電子簽核紀錄
              </h2>

              <p className="mt-1 text-[10px] text-muted">
                每次撥款都由財務管理員重新驗證密碼並手寫簽名，系統保存撥款內容快照與 SHA-256 雜湊；紀錄被竄改時會顯示「驗證失敗」。
              </p>
            </div>

            {signaturesError ? (
              <EmptyState>
                {signaturesError}
              </EmptyState>
            ) : signatures.length === 0 ? (
              <EmptyState>
                目前還沒有撥款簽核紀錄
              </EmptyState>
            ) : (
              <div className="overflow-x-auto">
                <table className="w-full min-w-[820px]">
                  <thead className="border-b border-edge">
                    <tr className="text-left text-[10px] font-bold text-muted">
                      <th className="px-5 py-3">簽核時間</th>
                      <th className="px-5 py-3">類型／單號</th>
                      <th className="px-5 py-3">收款人</th>
                      <th className="px-5 py-3">金額</th>
                      <th className="px-5 py-3">動作</th>
                      <th className="px-5 py-3">簽署人</th>
                      <th className="px-5 py-3">驗證</th>
                      <th className="px-5 py-3">操作</th>
                    </tr>
                  </thead>

                  <tbody className="divide-y divide-edge">
                    {signatures.map((sig) => (
                      <tr key={sig.Signature_id} className="text-xs text-ink">
                        <td className="px-5 py-4 text-[10px] text-muted">
                          {dateTimeText(sig.Signed_at)}
                        </td>
                        <td className="px-5 py-4">
                          <p className="font-bold">{sig.Payout_type_label}</p>
                          <p className="text-[10px] text-muted">#{sig.Payout_ref_id}</p>
                        </td>
                        <td className="px-5 py-4 font-bold">{sig.Payee_name || '—'}</td>
                        <td className="px-5 py-4 font-black">{money(sig.Amount)}</td>
                        <td className="px-5 py-4 text-[10px]">{sig.Action_label}</td>
                        <td className="px-5 py-4">
                          <p className="font-bold">{sig.Signer_name}</p>
                          <p className="text-[10px] text-muted">{sig.Signer_email}</p>
                        </td>
                        <td className="px-5 py-4">
                          {sig.Is_valid ? (
                            <span className="rounded-full bg-[#EEF7F0] px-2 py-1 text-[10px] font-bold text-[#2F6F45]">
                              驗證通過
                            </span>
                          ) : (
                            <span className="rounded-full bg-[#FFF0F0] px-2 py-1 text-[10px] font-bold text-[#D93025]">
                              驗證失敗
                            </span>
                          )}
                        </td>
                        <td className="px-5 py-4">
                          <ActionButton
                            onClick={() =>
                              handleViewSignature(sig.Signature_id)
                            }
                          >
                            查看簽章
                          </ActionButton>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        </section>
      )}


      {signRequest && (
        <PayoutSignatureModal
          title={signRequest.title}
          summary={signRequest.summary}
          statement={signRequest.statement}
          action={signRequest.action}
          showReference={signRequest.showReference}
          onClose={() => setSignRequest(null)}
          onSubmit={handleSignSubmit}
        />
      )}


      {signatureDetail && (
        <div className="fixed inset-0 z-50 flex items-end justify-center bg-black/40 p-0 sm:items-center sm:p-4">
          <div className="max-h-[92vh] w-full max-w-lg overflow-y-auto rounded-t-3xl bg-white p-5 shadow-2xl sm:rounded-3xl sm:p-6">
            <div className="mb-4 flex items-start justify-between gap-3">
              <div className="flex items-center gap-2">
                <ShieldCheck size={20} className="text-brand" />
                <h2 className="text-base font-black text-ink">
                  電子簽核 #{signatureDetail.Signature_id}
                </h2>
              </div>
              <button
                type="button"
                onClick={() => setSignatureDetail(null)}
                className="rounded-lg p-1 text-muted hover:bg-cream"
              >
                <XCircle size={18} />
              </button>
            </div>

            <div className="mb-4 rounded-2xl border border-edge p-4 text-[11px] leading-relaxed text-ink">
              {signatureDetail.Statement}
            </div>

            {signatureDetail.Signature_image ? (
              <img
                src={signatureDetail.Signature_image}
                alt={`${signatureDetail.Signer_name} 的簽名`}
                className="mb-4 w-full rounded-xl border border-edge bg-white"
              />
            ) : (
              <p className="mb-4 rounded-xl bg-[#FFF0F0] px-3 py-6 text-center text-[11px] font-bold text-[#D93025]">
                簽名圖讀取失敗，請稍後再試
              </p>
            )}

            <dl className="grid grid-cols-[auto,1fr] gap-x-4 gap-y-1.5 rounded-2xl bg-mist p-4 text-[11px]">
              {[
                ['簽署人', `${signatureDetail.Signer_name}（${signatureDetail.Signer_email}）`],
                ['簽署時間', dateTimeText(signatureDetail.Signed_at)],
                ['身分驗證', signatureDetail.Auth_method === 'password' ? '密碼驗證成功' : signatureDetail.Auth_method],
                ['IP 位址', signatureDetail.Ip_address],
                ['裝置', deviceText(signatureDetail.User_agent)],
                ['交易編號', signatureDetail.Payload?.transaction_reference],
                ['完整性', signatureDetail.Is_valid
                  ? '驗證通過，紀錄與簽名圖皆未被竄改'
                  : signatureDetail.Image_valid === false
                    ? '驗證失敗，簽名圖與簽署時不一致或無法讀取'
                    : '驗證失敗，紀錄內容與簽署時不一致'],
              ].map(([label, value]) => (
                <React.Fragment key={label}>
                  <dt className="font-bold text-muted">{label}</dt>
                  <dd className="break-all font-bold text-ink">{value || '—'}</dd>
                </React.Fragment>
              ))}
            </dl>
          </div>
        </div>
      )}

      {/* ==================================================
          網頁內建彈出視窗 (Modal) & 提示 (Toast)
      ================================================== */}

      {/* 小提示框 Toast */}
      {toast.show && (
        <div className="fixed left-1/2 top-10 z-[200] -translate-x-1/2 animate-in fade-in slide-in-from-top-5 duration-300">
          <div className={`flex items-center gap-2 rounded-2xl border px-5 py-3 text-sm font-bold shadow-xl transition-all ${
            toast.type === 'success'
              ? 'border-green-200 bg-white text-green-700'
              : 'border-red-200 bg-white text-red-700'
          }`}>
            {toast.type === 'success'
              ? <CheckCircle2 size={18} className="text-green-500" />
              : <AlertCircle size={18} className="text-red-500" />
            }
            {toast.msg}
          </div>
        </div>
      )}
    </div>
  )
}
