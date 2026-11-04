import React, { useCallback, useEffect, useMemo, useState } from 'react'
import {
  AlertCircle,
  AlertTriangle,
  ArrowDownToLine,
  CheckCircle2,
  ChevronRight,
  Clock3,
  Download,
  Loader2,
  RefreshCw,
  ReceiptText,
  ShieldCheck,
  XCircle,
  X
} from 'lucide-react'

import {
  getMonthlyPayoutReadyVendors,
  generateVendorPayoutBatch,
  getVendorPayoutBatches,
  confirmVendorPayoutBatch,

  getProductCosts,
  updateProductCost,
  retryFeeInvoice,
  getPendingVendorAdjustments,
  getFinanceVendorList,

  exportVendorPayoutTransfers,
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


const previousMonthValue = () => {
  const now = new Date()

  const year = now.getFullYear()
  const month = now.getMonth()

  const previous = new Date(year, month - 1, 1)

  return `${previous.getFullYear()}-${String(
    previous.getMonth() + 1
  ).padStart(2, '0')}`
}


const monthLabel = (value) => {
  if (!value) return '—'

  const [year, month] = value.split('-')

  if (!year || !month) return value

  return `${year} 年 ${Number(month)} 月`
}


// ======================================================
// 主頁
// ======================================================

export default function AdminVendorFinance() {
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
    useState('goods')

  const [selectedMonth, setSelectedMonth] =
    useState(previousMonthValue())

  const [loading, setLoading] =
    useState(true)

  const [refreshing, setRefreshing] =
    useState(false)

  const [error, setError] =
    useState('')

  const [processingKey, setProcessingKey] =
    useState('')

  // 貨款
  const [readyVendors, setReadyVendors] =
    useState([])

  const [payoutBatches, setPayoutBatches] =
    useState([])

  const [goodsVendorFilter, setGoodsVendorFilter] =
    useState('')

  // 「指定廠商」篩選用的完整廠商清單（平台上所有廠商，不限於已有貨款資料的）
  const [allVendors, setAllVendors] =
    useState([])

  // 廠商待扣欠款：退貨扣回貨款等還沒被扣的項目，等廠商下一次月結單才會扣除；
  // 若廠商之後沒有符合資格的訂單，這筆欠款會一直卡著
  const [pendingAdjustments, setPendingAdjustments] =
    useState([])

  const [pendingAdjustmentsError, setPendingAdjustmentsError] =
    useState('')

  // 商品成本價
  const [productCosts, setProductCosts] =
    useState([])

  const [productCostsError, setProductCostsError] =
    useState('')

  const [costDrafts, setCostDrafts] =
    useState({})

  const [costVendorFilter, setCostVendorFilter] =
    useState('')

  const [costMissingOnly, setCostMissingOnly] =
    useState(false)

  const [costKeyword, setCostKeyword] =
    useState('')

  // --- 網頁內建彈窗狀態 (Modal & Toast) ---
  const [toast, setToast] = useState({ show: false, msg: '', type: 'success' })
  const [modal, setModal] = useState({
    show: false,
    type: 'confirm', // 'confirm' 或 'prompt'
    title: '',
    msg: '',
    danger: false,
    requireInput: false,
    placeholder: '',
    onConfirm: null,
  })
  const [promptValue, setPromptValue] = useState('')

  const showToast = (msg, type = 'success') => {
    setToast({ show: true, msg, type })
    setTimeout(() => {
      setToast(prev => ({ ...prev, show: false }))
    }, 3000)
  }

  const openModal = (config) => {
    setPromptValue('')
    setModal({ ...config, show: true })
  }

  const closeModal = () => {
    setModal(prev => ({ ...prev, show: false }))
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
          readyRes,
          batchRes,
          signatureRes,
          costRes,
          pendingAdjustmentsRes,
          vendorListRes,
        ] = await Promise.all([
          getMonthlyPayoutReadyVendors({
            Admin_id: adminId,
            month: selectedMonth,
          }),

          getVendorPayoutBatches({
            Admin_id: adminId,
          }),

          // 簽核紀錄載入失敗只影響「撥款簽核紀錄」分頁，不拖垮整個財務頁
          getPayoutSignatures({
            Admin_id: adminId,
            payout_type: 'vendor_payout_batch',
          }).catch((err) => {
            console.error('撥款簽核紀錄載入失敗', err)
            return { failed: true, err }
          }),

          // 成本價列表同樣獨立，失敗只影響「商品成本價」分頁
          getProductCosts({
            Admin_id: adminId,
          }).catch((err) => {
            console.error('商品成本價載入失敗', err)
            return { failed: true, err }
          }),

          // 待扣欠款列表同樣獨立，失敗只影響該區塊
          getPendingVendorAdjustments({
            Admin_id: adminId,
          }).catch((err) => {
            console.error('廠商待扣欠款載入失敗', err)
            return { failed: true, err }
          }),

          // 廠商清單只影響「指定廠商」篩選選單，失敗不拖垮整頁
          getFinanceVendorList({
            Admin_id: adminId,
          }).catch((err) => {
            console.error('廠商清單載入失敗', err)
            return { failed: true, err }
          }),
        ])

        setReadyVendors(
          readyRes.data?.vendors || []
        )

        setPayoutBatches(
          batchRes.data?.batches || []
        )

        setAllVendors(
          vendorListRes.data?.vendors || []
        )

        setSignatures(
          signatureRes.data?.signatures || []
        )

        setSignaturesError(
          signatureRes.failed
            ? getErrorMessage(signatureRes.err, '撥款簽核紀錄載入失敗，請稍後再試。')
            : ''
        )

        setProductCosts(
          costRes.data?.products || []
        )

        setProductCostsError(
          costRes.failed
            ? getErrorMessage(costRes.err, '商品成本價載入失敗，請稍後再試。')
            : ''
        )

        setPendingAdjustments(
          pendingAdjustmentsRes.data?.adjustments || []
        )

        setPendingAdjustmentsError(
          pendingAdjustmentsRes.failed
            ? getErrorMessage(pendingAdjustmentsRes.err, '廠商待扣欠款載入失敗，請稍後再試。')
            : ''
        )
      } catch (err) {
        console.error(
          'AdminVendorFinance 載入失敗',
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
    [adminId, selectedMonth]
  )


  useEffect(() => {
    loadAll()
  }, [loadAll])


  // ======================================================
  // 統計
  // ======================================================

  const summarizeGoods = (vendors, batches) => {
    let readyAmount = 0
    let pendingAmount = 0
    let paidAmount = 0
    let failedAmount = 0

    vendors.forEach((item) => {
      readyAmount += Number(
        item.Amount_due || 0
      )
    })

    batches.forEach((batch) => {
      const amount = Number(
        batch.Amount_due || 0
      )

      if (
        batch.Status === 'ready' ||
        batch.Status === 'draft' ||
        batch.Status === 'adjusted'
      ) {
        pendingAmount += amount
      }

      if (batch.Status === 'paid') {
        paidAmount += amount
      }

      if (batch.Status === 'failed') {
        failedAmount += amount
      }
    })

    return {
      readyAmount,
      pendingAmount,
      paidAmount,
      failedAmount,
    }
  }

  const goodsSummary = useMemo(
    () => summarizeGoods(readyVendors, payoutBatches),
    [readyVendors, payoutBatches]
  )

  // 廠商下拉選單：從待產生與已產生的貨款紀錄裡收集出現過的廠商
  // 「指定廠商」選單列出平台上所有廠商，不只限於已經有貨款資料的
  const goodsVendorOptions = useMemo(
    () =>
      allVendors.map((vendor) => ({
        id: vendor.Vendor_id,
        name: vendor.Vendor_name || vendor.Vendor_id,
      })),
    [allVendors]
  )

  const filteredReadyVendors = useMemo(
    () =>
      goodsVendorFilter
        ? readyVendors.filter((item) => item.Vendor_id === goodsVendorFilter)
        : readyVendors,
    [readyVendors, goodsVendorFilter]
  )

  const filteredPayoutBatches = useMemo(
    () =>
      goodsVendorFilter
        ? payoutBatches.filter((item) => item.Vendor_id === goodsVendorFilter)
        : payoutBatches,
    [payoutBatches, goodsVendorFilter]
  )

  // 選了特定廠商時，貨款分頁裡的統計與列表都只看這個廠商
  const filteredGoodsSummary = useMemo(
    () => summarizeGoods(filteredReadyVendors, filteredPayoutBatches),
    [filteredReadyVendors, filteredPayoutBatches]
  )

  const stuckAdjustmentsSummary = useMemo(() => {
    const stuckItems = pendingAdjustments.filter((item) => item.Stuck)
    return {
      count: stuckItems.length,
      amount: stuckItems.reduce((sum, item) => sum + Number(item.amount || 0), 0),
    }
  }, [pendingAdjustments])

  // 待扣欠款依廠商分組，金額最多的廠商排最前面；點了才展開看明細
  const groupedPendingAdjustments = useMemo(() => {
    const map = new Map()
    pendingAdjustments.forEach((item) => {
      if (!map.has(item.Vendor_id)) {
        map.set(item.Vendor_id, {
          vendorId: item.Vendor_id,
          vendorName: item.Vendor_name,
          items: [],
          total: 0,
          stuckCount: 0,
        })
      }
      const group = map.get(item.Vendor_id)
      group.items.push(item)
      group.total += Number(item.amount || 0)
      if (item.Stuck) group.stuckCount += 1
    })
    return Array.from(map.values()).sort((a, b) => b.total - a.total)
  }, [pendingAdjustments])

  const [expandedAdjustmentVendorIds, setExpandedAdjustmentVendorIds] =
    useState(() => new Set())

  const toggleAdjustmentVendor = (vendorId) => {
    setExpandedAdjustmentVendorIds((prev) => {
      const next = new Set(prev)
      if (next.has(vendorId)) next.delete(vendorId)
      else next.add(vendorId)
      return next
    })
  }


  const costVendors = useMemo(() => {
    const map = new Map()
    productCosts.forEach((item) => {
      if (!map.has(item.Vendor_id)) {
        map.set(item.Vendor_id, item.Vendor_name || item.Vendor_id)
      }
    })
    return Array.from(map, ([id, name]) => ({ id, name }))
  }, [productCosts])


  const missingCostCount = useMemo(
    () => productCosts.filter((item) => item.Cost_price === null).length,
    [productCosts]
  )


  const filteredProductCosts = useMemo(() => {
    const keyword = costKeyword.trim().toLowerCase()
    return productCosts.filter((item) =>
      (!costVendorFilter || item.Vendor_id === costVendorFilter) &&
      (!costMissingOnly || item.Cost_price === null) &&
      (!keyword || (item.Product_name || '').toLowerCase().includes(keyword))
    )
  }, [productCosts, costVendorFilter, costMissingOnly, costKeyword])


  // ======================================================
  // 貨款月結操作
  // ======================================================

  const handleGenerateGoodsBatch = (vendor) => {
    const vendorId = vendor.Vendor_id
    const vendorName = vendor.Vendor_name
    const amount = vendor.Amount_due

    openModal({
      type: 'confirm',
      title: '產生貨款月結單',
      msg: `確定要產生 ${vendorName} 的 ${monthLabel(selectedMonth)}貨款月結單嗎？\n\n本期應撥：${money(amount)}`,
      onConfirm: async () => {
        closeModal()
        const key = `goods-generate-${vendorId}`
        setProcessingKey(key)

        try {
          const res = await generateVendorPayoutBatch({
            Admin_id: adminId,
            vendor_id: vendorId,
            month: selectedMonth,
          })

          if (res.data?.success === false) {
            throw new Error(res.data.err || '產生貨款月結單失敗')
          }

          showToast(`${monthLabel(selectedMonth)}貨款月結單已產生。`, 'success')
          await loadAll(false)
        } catch (err) {
          showToast(getErrorMessage(err, '產生貨款月結單失敗'), 'error')
        } finally {
          setProcessingKey('')
        }
      }
    })
  }


  const handleGenerateAllGoods = () => {
    openModal({
      type: 'confirm',
      title: '批次產生月結單',
      msg: `確定要產生 ${monthLabel(selectedMonth)} 所有符合資格廠商的貨款月結單嗎？`,
      onConfirm: async () => {
        closeModal()
        const key = 'goods-generate-all'
        setProcessingKey(key)

        try {
          const res = await generateVendorPayoutBatch({
            Admin_id: adminId,
            month: selectedMonth,
          })

          if (res.data?.success === false) {
            throw new Error(res.data.err || '批次產生貨款月結單失敗')
          }

          const batches = res.data?.batches || []
          const successCount = batches.filter(
            (item) => !item.skipped && !item.already_existed
          ).length

          showToast(`已產生 ${successCount} 張貨款月結單。`, 'success')
          await loadAll(false)
        } catch (err) {
          showToast(getErrorMessage(err, '批次產生貨款月結單失敗'), 'error')
        } finally {
          setProcessingKey('')
        }
      }
    })
  }


  const handleConfirmGoodsBatch =
    (batch, newStatus) => {
      const batchId =
        batch.Batch_id

      const vendorName =
        batch.Vendor_name

      const amount =
        batch.Amount_due

      const success =
        newStatus === 'completed'

      setSignRequest({
        title: success
          ? '簽核：確認廠商貨款已匯出'
          : '簽核：廠商貨款匯款失敗',
        action: newStatus,
        showReference: success,
        successMsg: '廠商貨款簽核完成！',
        summary: [
          { label: '月結單號', value: `#${batchId}` },
          { label: '收款廠商', value: vendorName },
          {
            label: '收款帳戶',
            value: [
              batch.Bank_code,
              batch.Bank_account_last5 && `帳號末碼 ${batch.Bank_account_last5}`,
              batch.Bank_account_name,
            ].filter(Boolean).join('／'),
          },
          { label: '金額', value: money(amount) },
        ],
        statement: buildStatement({
          typeLabel: '廠商貨款月結',
          refId: batchId,
          payeeName: vendorName,
          amount,
          action: newStatus,
        }),
        submit: async (signature) => {
          const res =
            await confirmVendorPayoutBatch({
              Admin_id: adminId,
              batch_id: batchId,
              status: newStatus,
              transaction_reference:
                signature.reference,
              Password: signature.Password,
              Agree: signature.Agree,
              Signature_image: signature.Signature_image,
            })

          if (res.data?.success === false) {
            throw new Error(res.data.err || '處理貨款月結失敗')
          }
        },
      })
    }


  // ======================================================
  // 商品成本價
  // ======================================================

  const handleSaveCost = async (product) => {
    const productId = product.Product_id
    const draft = costDrafts[productId]
    const value = Number(draft)

    if (draft === undefined || draft === '' || !Number.isFinite(value) || value < 0) {
      showToast('成本價必須是 0 以上的數字', 'error')
      return
    }

    const key = `cost-${productId}`
    setProcessingKey(key)

    try {
      const res = await updateProductCost({
        Admin_id: adminId,
        product_id: productId,
        cost_price: draft,
      })

      if (res.data?.success === false) {
        throw new Error(res.data.err || '設定成本價失敗')
      }

      const resolved = res.data?.resolved_receivable_count || 0
      showToast(
        res.data?.warning ||
          (resolved
            ? `已設定成本價，並重算 ${resolved} 筆待處理的貨款`
            : '已設定成本價'),
        res.data?.warning ? 'error' : 'success'
      )

      setCostDrafts((prev) => {
        const next = { ...prev }
        delete next[productId]
        return next
      })

      await loadAll(false)
    } catch (err) {
      showToast(getErrorMessage(err, '設定成本價失敗'), 'error')
    } finally {
      setProcessingKey('')
    }
  }


  // ======================================================
  // 簽核紀錄
  // ======================================================

  const handleRetryFeeInvoice = async (batch) => {
    const key = `fee-invoice-${batch.Batch_id}`
    setProcessingKey(key)
    try {
      await retryFeeInvoice({
        Admin_id: adminId,
        batch_id: batch.Batch_id,
      })
      showToast('手續費發票已開立', 'success')
      await loadAll(false)
    } catch (err) {
      showToast(getErrorMessage(err, '手續費發票開立失敗'), 'error')
    } finally {
      setProcessingKey('')
    }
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


  const downloadCsv = (res, prefix) => {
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
        `${prefix}_${new Date()
          .toISOString()
          .slice(0, 10)}.csv`

      document.body.appendChild(link)
      link.click()
      link.remove()

      window.URL.revokeObjectURL(url)
  }

  const handleExportVendor = async () => {
    try {
      const res =
        await exportVendorPayoutTransfers({
          Admin_id: adminId,
          status: 'ready',
          ...(goodsVendorFilter ? { vendor_id: goodsVendorFilter } : {}),
        })

      downloadCsv(res, 'vendor_payouts')
    } catch (err) {
      showToast(err.response?.data?.err || '匯出廠商貨款 CSV 失敗', 'error')
    }
  }


  // ======================================================
  // Tabs
  // ======================================================

  const tabs = [
    {
      key: 'goods',
      label: '廠商貨款',
      icon: ArrowDownToLine,
    },
    {
      key: 'costs',
      label: '商品成本價',
      icon: ReceiptText,
    },
    {
      key: 'adjustments',
      label: '廠商待扣欠款',
      icon: AlertTriangle,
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
          <p className="font-mono text-brand font-medium text-[10px] md:text-xs tracking-[0.25em] mb-2 md:mb-2.5 uppercase">VENDOR FINANCE</p>
          <h1 className="text-2xl md:text-[28px] font-display font-bold text-ink">
            廠商財務管理
          </h1>

          <p className="mt-2 max-w-3xl text-[11px] leading-relaxed text-muted sm:text-xs">
            消費者付款由 ShareBuy 代收，平台依跟廠商談好的收貨成本價，
            每月結算撥款給廠商；售價與成本價的差額是平台收入。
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


      {/* 廠商財務摘要 */}
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-3">
        <SummaryCard
          title="待撥廠商貨款"
          value={
            goodsSummary.pendingAmount
          }
          hint="已產生月結單、平台尚未完成撥款"
          icon={ArrowDownToLine}
          emphasis
        />

        <SummaryCard
          title="待設定成本價商品"
          displayValue={`${missingCostCount} 項`}
          hint="未設定成本價的商品賣出後，貨款會暫停月結"
          icon={ReceiptText}
        />

        <SummaryCard
          title="累計已撥廠商貨款"
          value={
            goodsSummary.paidAmount
          }
          hint="平台已完成的貨款月結撥款"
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
          廠商貨款
      ================================================== */}
      {activeTab === 'goods' && (
        <section className="space-y-5">
          {/* 月份與廠商工具列 */}
          <div className="flex flex-col gap-3 rounded-[1.5rem] border border-edge bg-white p-5 sm:flex-row sm:items-end sm:justify-between">
            <div className="flex flex-col gap-3 sm:flex-row sm:items-end">
              <div>
                <p className="text-[10px] font-bold tracking-wider text-muted">
                  月結月份
                </p>

                <input
                  type="month"
                  value={selectedMonth}
                  onChange={(event) =>
                    setSelectedMonth(
                      event.target.value
                    )
                  }
                  className="mt-2 rounded-xl border border-edge bg-white px-3 py-2 text-sm font-bold text-ink outline-none focus:border-gold"
                />
              </div>

              <div>
                <p className="text-[10px] font-bold tracking-wider text-muted">
                  指定廠商
                </p>

                <select
                  value={goodsVendorFilter}
                  onChange={(event) =>
                    setGoodsVendorFilter(event.target.value)
                  }
                  className="mt-2 rounded-xl border border-edge bg-white px-3 py-2 text-sm font-bold text-ink outline-none focus:border-gold"
                >
                  <option value="">全部廠商</option>
                  {goodsVendorOptions.map((vendor) => (
                    <option key={vendor.id} value={vendor.id}>
                      {vendor.name}
                    </option>
                  ))}
                </select>
              </div>
            </div>

            <div className="text-[10px] leading-relaxed text-muted sm:text-right">
              <p>
                本期：
                <span className="font-bold text-ink">
                  {monthLabel(
                    selectedMonth
                  )}
                </span>
              </p>

              <p>
                只納入該月份取得結算資格的訂單。
              </p>
            </div>
          </div>


          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
            <SummaryCard
              title={`${monthLabel(
                selectedMonth
              )}待產生月結`}
              value={
                filteredGoodsSummary.readyAmount
              }
              hint={`${filteredReadyVendors.length} 個廠商`}
              icon={Clock3}
            />

            <SummaryCard
              title="已產生待撥貨款"
              value={
                filteredGoodsSummary.pendingAmount
              }
              hint="已建立貨款月結單"
              icon={ArrowDownToLine}
              emphasis
            />

            <SummaryCard
              title="累計已撥貨款"
              value={
                filteredGoodsSummary.paidAmount
              }
              hint="所有月份累計"
              icon={CheckCircle2}
            />

            <SummaryCard
              title="撥款異常"
              value={
                filteredGoodsSummary.failedAmount
              }
              hint="需要重新確認銀行撥款"
              icon={XCircle}
            />
          </div>


          {/* 待產生貨款月結 */}
          <div className="overflow-hidden rounded-[1.5rem] border border-edge bg-white">
            <div className="flex flex-col gap-3 border-b border-edge bg-mist px-5 py-4 sm:flex-row sm:items-center sm:justify-between">
              <div>
                <h2 className="text-sm font-black text-ink">
                  待產生貨款月結
                </h2>

                <p className="mt-1 text-[10px] text-muted">
                  {monthLabel(
                    selectedMonth
                  )}符合資格、尚未加入月結單的貨款。
                </p>
              </div>

              {!goodsVendorFilter && readyVendors.length >
                0 && (
                <ActionButton
                  primary
                  disabled={
                    processingKey ===
                    'goods-generate-all'
                  }
                  onClick={
                    handleGenerateAllGoods
                  }
                >
                  {processingKey ===
                  'goods-generate-all'
                    ? '產生中...'
                    : '全部產生月結'}
                </ActionButton>
              )}
            </div>

            {filteredReadyVendors.length === 0 ? (
              <EmptyState>
                {goodsVendorFilter
                  ? '這個廠商這個月份沒有符合資格的貨款'
                  : '目前沒有符合此月份貨款月結資格的廠商'}
              </EmptyState>
            ) : (
              <div className="overflow-x-auto">
                <table className="w-full min-w-[760px]">
                  <thead className="border-b border-edge bg-white">
                    <tr className="text-left text-[10px] font-bold text-muted">
                      <th className="px-5 py-3">
                        廠商
                      </th>

                      <th className="px-5 py-3">
                        訂單數
                      </th>

                      <th className="px-5 py-3">
                        本期貨款
                      </th>

                      <th className="px-5 py-3">
                        收款帳戶
                      </th>

                      <th className="px-5 py-3">
                        操作
                      </th>
                    </tr>
                  </thead>

                  <tbody className="divide-y divide-edge">
                    {filteredReadyVendors.map(
                      (vendor) => (
                        <tr
                          key={
                            vendor.Vendor_id
                          }
                        >
                          <td className="px-5 py-4">
                            <p className="text-xs font-black text-ink">
                              {
                                vendor.Vendor_name
                              }
                            </p>

                            <p className="mt-1 text-[10px] text-muted">
                              {
                                vendor.Vendor_id
                              }
                            </p>
                          </td>

                          <td className="px-5 py-4 text-xs font-bold text-ink">
                            {
                              vendor.Receivable_count
                            }
                          </td>

                          <td className="px-5 py-4 text-xs font-black text-brand">
                            {money(
                              vendor.Amount_due
                            )}
                          </td>

                          <td className="px-5 py-4 text-[10px] text-muted">
                            {vendor.Has_bank_account ? (
                              <>
                                <p className="font-bold text-ink">
                                  {
                                    vendor.Bank_code
                                  }{' '}
                                  ****
                                  {
                                    vendor.Bank_account_last5
                                  }
                                </p>

                                <p className="mt-1">
                                  {
                                    vendor.Bank_account_name
                                  }
                                </p>
                              </>
                            ) : (
                              <span className="font-bold text-[#D93025]">
                                尚未設定銀行帳戶
                              </span>
                            )}
                          </td>

                          <td className="px-5 py-4">
                            <ActionButton
                              disabled={
                                !vendor.Has_bank_account ||
                                processingKey ===
                                  `goods-generate-${vendor.Vendor_id}`
                              }
                              onClick={() =>
                                handleGenerateGoodsBatch(
                                  vendor
                                )
                              }
                            >
                              {processingKey ===
                              `goods-generate-${vendor.Vendor_id}`
                                ? '產生中...'
                                : '產生月結單'}
                            </ActionButton>
                          </td>
                        </tr>
                      )
                    )}
                  </tbody>
                </table>
              </div>
            )}
          </div>


          {/* 已產生貨款月結 */}
          <div className="overflow-hidden rounded-[1.5rem] border border-edge bg-white">
            <div className="flex flex-wrap items-center justify-between gap-3 border-b border-edge bg-mist px-5 py-4">
              <div>
                <h2 className="text-sm font-black text-ink">
                  貨款月結紀錄
                </h2>

                <p className="mt-1 text-[10px] text-muted">
                  每個廠商每個月份一張貨款月結單。匯出待撥款月結單的完整帳號，匯出會留下操作紀錄。
                </p>
              </div>

              <ActionButton
                onClick={handleExportVendor}
                disabled={
                  filteredPayoutBatches.filter((batch) => batch.Status === 'ready').length === 0
                }
              >
                <span className="inline-flex items-center gap-1.5">
                  <Download size={13} />
                  匯出 CSV
                </span>
              </ActionButton>
            </div>

            {filteredPayoutBatches.length ===
            0 ? (
              <EmptyState>
                {goodsVendorFilter ? '這個廠商尚無貨款月結紀錄' : '尚無貨款月結紀錄'}
              </EmptyState>
            ) : (
              <div className="overflow-x-auto">
                <table className="w-full min-w-[980px]">
                  <thead className="border-b border-edge">
                    <tr className="text-left text-[10px] font-bold text-muted">
                      <th className="px-5 py-3">
                        月份
                      </th>

                      <th className="px-5 py-3">
                        廠商
                      </th>

                      <th className="px-5 py-3">
                        訂單數
                      </th>

                      <th className="px-5 py-3">
                        應撥貨款
                      </th>

                      <th className="px-5 py-3">
                        預計撥款日
                      </th>

                      <th className="px-5 py-3">
                        收款帳戶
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
                    {filteredPayoutBatches.map(
                      (batch) => (
                        <tr
                          key={
                            batch.Batch_id
                          }
                        >
                          <td className="px-5 py-4 text-xs font-black text-ink">
                            {monthLabel(
                              batch.Month
                            )}
                          </td>

                          <td className="px-5 py-4">
                            <p className="text-xs font-black text-ink">
                              {
                                batch.Vendor_name
                              }
                            </p>

                            <p className="mt-1 text-[10px] text-muted">
                              {
                                batch.Vendor_id
                              }
                            </p>
                          </td>

                          <td className="px-5 py-4 text-xs font-bold text-ink">
                            {
                              batch.Receivable_count
                            }
                          </td>

                          <td className="px-5 py-4 text-xs font-black text-ink">
                            {money(
                              batch.Amount_due
                            )}
                            {batch.Deductions?.length > 0 && (
                              <p className="mt-1 text-[10px] font-bold text-[#D93025]">
                                已扣 {money(batch.Deductions.reduce((sum, item) => sum + Number(item.amount || 0), 0))}
                                （{batch.Deductions.map(item => item.type_label).filter((label, index, all) => all.indexOf(label) === index).join('、')}）
                              </p>
                            )}
                            {batch.Fee_invoice && (
                              <p className="mt-0.5 text-[10px] font-bold text-muted">
                                手續費發票：
                                {batch.Fee_invoice.status === 'issued' ? (
                                  batch.Fee_invoice.invoice_number
                                ) : (
                                  <button
                                    type="button"
                                    onClick={() => handleRetryFeeInvoice(batch)}
                                    disabled={processingKey === `fee-invoice-${batch.Batch_id}`}
                                    className="font-bold text-brand underline disabled:opacity-50"
                                    title={batch.Fee_invoice.error_message || ''}
                                  >
                                    開立失敗，重新開立
                                  </button>
                                )}
                              </p>
                            )}
                          </td>

                          <td className="px-5 py-4 text-[10px] text-muted">
                            {dateText(
                              batch.Scheduled_payout_date
                            )}
                          </td>

                          <td className="px-5 py-4 text-[10px] text-muted">
                            <p className="font-bold text-ink">
                              {
                                batch.Bank_code
                              }{' '}
                              ****
                              {
                                batch.Bank_account_last5
                              }
                            </p>

                            <p className="mt-1">
                              {
                                batch.Bank_account_name
                              }
                            </p>
                          </td>

                          <td className="px-5 py-4">
                            <StatusBadge
                              status={
                                batch.Status
                              }
                            />
                          </td>

                          <td className="px-5 py-4">
                            {batch.Status ===
                            'ready' ? (
                              <div className="flex flex-wrap gap-2">
                                <ActionButton
                                  primary
                                  disabled={
                                    processingKey ===
                                    `goods-confirm-${batch.Batch_id}`
                                  }
                                  onClick={() =>
                                    handleConfirmGoodsBatch(
                                      batch,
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
                                    `goods-confirm-${batch.Batch_id}`
                                  }
                                  onClick={() =>
                                    handleConfirmGoodsBatch(
                                      batch,
                                      'failed'
                                    )
                                  }
                                >
                                  匯款失敗
                                </ActionButton>
                              </div>
                            ) : batch.Status ===
                              'failed' ? (
                              <ActionButton
                                primary
                                disabled={
                                  processingKey ===
                                  `goods-confirm-${batch.Batch_id}`
                                }
                                onClick={() =>
                                  handleConfirmGoodsBatch(
                                    batch,
                                    'completed'
                                  )
                                }
                              >
                                重新確認匯款
                              </ActionButton>
                            ) : (
                              <span className="text-[10px] text-muted">
                                {batch.Transaction_reference
                                  ? `交易編號：${batch.Transaction_reference}`
                                  : '—'}
                              </span>
                            )}
                          </td>
                        </tr>
                      )
                    )}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        </section>
      )}


      {/* ==================================================
          商品成本價
      ================================================== */}
      {activeTab === 'costs' && (
        <section className="space-y-5">
          <div className="overflow-hidden rounded-[1.5rem] border border-edge bg-white">
            <div className="flex flex-col gap-4 border-b border-edge bg-mist px-5 py-4 lg:flex-row lg:items-end lg:justify-between">
              <div>
                <h2 className="text-sm font-black text-ink">
                  商品收貨成本價
                </h2>

                <p className="mt-1 max-w-2xl text-[10px] leading-relaxed text-muted">
                  每月撥給廠商的貨款 = 賣出件數 × 成本價。調整成本價只影響之後完成的訂單，已經算好的貨款不會被改寫；
                  還沒設定成本價的商品賣出後，貨款會停在「待設定成本價」，設定後自動重算。
                </p>
              </div>

              <div className="flex flex-col gap-2 sm:flex-row sm:items-center">
                <input
                  type="search"
                  value={costKeyword}
                  onChange={(e) => setCostKeyword(e.target.value)}
                  placeholder="搜尋商品名稱"
                  className="rounded-xl border border-edge bg-white px-3 py-2 text-xs outline-none focus:border-brand"
                />

                <select
                  value={costVendorFilter}
                  onChange={(e) => setCostVendorFilter(e.target.value)}
                  className="rounded-xl border border-edge bg-white px-3 py-2 text-xs outline-none focus:border-brand"
                >
                  <option value="">全部廠商</option>
                  {costVendors.map((vendor) => (
                    <option key={vendor.id} value={vendor.id}>
                      {vendor.name}
                    </option>
                  ))}
                </select>

                <label className="inline-flex cursor-pointer items-center gap-2 text-[11px] font-bold text-ink">
                  <input
                    type="checkbox"
                    checked={costMissingOnly}
                    onChange={(e) => setCostMissingOnly(e.target.checked)}
                    className="accent-brand"
                  />
                  只看未設定（{missingCostCount}）
                </label>
              </div>
            </div>

            {productCostsError ? (
              <EmptyState>
                {productCostsError}
              </EmptyState>
            ) : filteredProductCosts.length === 0 ? (
              <EmptyState>
                {productCosts.length === 0
                  ? '目前沒有任何商品'
                  : '沒有符合條件的商品'}
              </EmptyState>
            ) : (
              <div className="overflow-x-auto">
                <table className="w-full min-w-[860px]">
                  <thead className="border-b border-edge">
                    <tr className="text-left text-[10px] font-bold text-muted">
                      <th className="px-5 py-3">商品</th>
                      <th className="px-5 py-3">廠商</th>
                      <th className="px-5 py-3">售價</th>
                      <th className="px-5 py-3">成本價</th>
                      <th className="px-5 py-3">每件毛利</th>
                      <th className="px-5 py-3">等待中的貨款</th>
                      <th className="px-5 py-3">操作</th>
                    </tr>
                  </thead>

                  <tbody className="divide-y divide-edge">
                    {filteredProductCosts.map((item) => {
                      const productId = item.Product_id
                      const salePrice = Number(item.Discounted_price ?? item.Price ?? 0)
                      const draft = costDrafts[productId]
                      const shownCost = draft ?? (item.Cost_price ?? '')
                      const costNumber = shownCost === '' ? null : Number(shownCost)
                      const margin =
                        costNumber === null || !Number.isFinite(costNumber)
                          ? null
                          : salePrice - costNumber
                      const dirty =
                        draft !== undefined &&
                        draft !== String(item.Cost_price ?? '')
                      const saving = processingKey === `cost-${productId}`

                      return (
                        <tr key={productId} className="text-xs text-ink">
                          <td className="px-5 py-4">
                            <p className="font-bold">
                              {item.Product_name}
                              {item.Is_bundle && (
                                <span className="ml-2 rounded-md bg-cream px-1.5 py-0.5 text-[9px] font-bold text-gold-ink">
                                  組合
                                </span>
                              )}
                            </p>
                            <p className="text-[10px] text-muted">#{productId}</p>
                          </td>

                          <td className="px-5 py-4 text-[11px]">
                            {item.Vendor_name || item.Vendor_id}
                          </td>

                          <td className="px-5 py-4 font-bold">
                            {money(salePrice)}
                            {item.Discounted_price !== null &&
                              item.Discounted_price !== undefined &&
                              item.Discounted_price !== item.Price && (
                                <p className="text-[10px] font-normal text-muted line-through">
                                  {money(item.Price)}
                                </p>
                              )}
                          </td>

                          <td className="px-5 py-4">
                            <div className="flex items-center gap-1.5">
                              <span className="text-[10px] text-muted">NT$</span>
                              <input
                                type="number"
                                min="0"
                                step="1"
                                inputMode="decimal"
                                value={shownCost}
                                placeholder="未設定"
                                onChange={(e) =>
                                  setCostDrafts((prev) => ({
                                    ...prev,
                                    [productId]: e.target.value,
                                  }))
                                }
                                onKeyDown={(e) => {
                                  if (e.key === 'Enter' && dirty) handleSaveCost(item)
                                }}
                                className={`w-24 rounded-lg border px-2 py-1.5 text-xs outline-none focus:border-brand ${
                                  item.Cost_price === null && !dirty
                                    ? 'border-brand-pale bg-brand-soft'
                                    : 'border-edge bg-white'
                                }`}
                              />
                            </div>
                          </td>

                          <td className="px-5 py-4">
                            {margin === null ? (
                              <span className="text-[10px] text-muted">—</span>
                            ) : (
                              <span className={`text-[11px] font-bold ${margin < 0 ? 'text-[#D93025]' : 'text-[#2F6F45]'}`}>
                                {money(margin)}
                                {salePrice > 0 && (
                                  <span className="ml-1 text-[10px] font-normal text-muted">
                                    （{Math.round((margin / salePrice) * 100)}%）
                                  </span>
                                )}
                              </span>
                            )}
                          </td>

                          <td className="px-5 py-4">
                            {item.Waiting_receivable_count > 0 ? (
                              <span className="rounded-full bg-brand-soft px-2 py-1 text-[10px] font-bold text-brand">
                                {item.Waiting_receivable_count} 筆待計算
                              </span>
                            ) : (
                              <span className="text-[10px] text-muted">—</span>
                            )}
                          </td>

                          <td className="px-5 py-4">
                            <ActionButton
                              primary
                              disabled={!dirty || saving}
                              onClick={() => handleSaveCost(item)}
                            >
                              {saving ? '儲存中...' : '儲存'}
                            </ActionButton>
                          </td>
                        </tr>
                      )
                    })}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        </section>
      )}


      {/* ==================================================
          廠商待扣欠款
      ================================================== */}
      {activeTab === 'adjustments' && (
        <section className="space-y-5">
          <div className="overflow-hidden rounded-[1.5rem] border border-edge bg-white">
            <div className="border-b border-edge bg-mist px-5 py-4">
              <h2 className="text-sm font-black text-ink">
                廠商待扣欠款
              </h2>

              <p className="mt-1 text-[10px] text-muted">
                撥款後才發生的退貨扣回貨款、退貨運費、金流手續費，會在廠商下一次產生貨款月結單時自動扣除。
                {stuckAdjustmentsSummary.count > 0 && (
                  <span className="ml-1 font-bold text-[#D93025]">
                    其中 {stuckAdjustmentsSummary.count} 筆（共 {money(stuckAdjustmentsSummary.amount)}）目前沒有排隊等撥款的訂單，可能永遠扣不到，需要另外跟廠商對帳。
                  </span>
                )}
              </p>
            </div>

            {pendingAdjustmentsError ? (
              <EmptyState>
                {pendingAdjustmentsError}
              </EmptyState>
            ) : groupedPendingAdjustments.length === 0 ? (
              <EmptyState>
                目前沒有待扣的款項
              </EmptyState>
            ) : (
              <div className="divide-y divide-edge">
                {groupedPendingAdjustments.map((group) => {
                  const isOpen = expandedAdjustmentVendorIds.has(group.vendorId)
                  return (
                    <div key={group.vendorId}>
                      <button
                        type="button"
                        onClick={() => toggleAdjustmentVendor(group.vendorId)}
                        className="w-full text-left px-4 py-4 sm:px-6 sm:py-5 hover:bg-mist transition-colors flex items-start gap-3"
                      >
                        <ChevronRight
                          size={18}
                          className={`mt-0.5 shrink-0 text-muted transition-transform ${isOpen ? 'rotate-90' : ''}`}
                        />

                        <div className="flex-1 min-w-0">
                          <div className="flex flex-wrap items-center gap-2">
                            <span className="font-black text-ink text-sm truncate">{group.vendorName}</span>
                            <span className="text-[10px] text-muted">{group.vendorId}</span>
                            {group.stuckCount > 0 && (
                              <span className="rounded-full bg-[#FFF0F0] px-2 py-0.5 text-[10px] font-bold text-[#D93025]">
                                {group.stuckCount} 筆卡住
                              </span>
                            )}
                          </div>
                          <p className="mt-1 text-[10px] font-bold text-muted">
                            共 {group.items.length} 筆待扣
                          </p>
                        </div>

                        <div className="shrink-0 text-right text-sm font-black text-[#D93025]">
                          − {money(group.total)}
                        </div>
                      </button>

                      {isOpen && (
                        <div className="bg-cream/40 border-t border-edge overflow-x-auto">
                          <table className="w-full min-w-[640px]">
                            <thead className="border-b border-edge">
                              <tr className="text-left text-[10px] font-bold text-muted">
                                <th className="px-5 py-3">類型</th>
                                <th className="px-5 py-3">金額</th>
                                <th className="px-5 py-3">關聯訂單</th>
                                <th className="px-5 py-3">建立時間</th>
                                <th className="px-5 py-3">狀態</th>
                              </tr>
                            </thead>

                            <tbody className="divide-y divide-edge">
                              {group.items.map((item) => (
                                <tr key={item.adjustment_id} className="text-xs text-ink">
                                  <td className="px-5 py-4">{item.type_label}</td>
                                  <td className="px-5 py-4 font-black text-[#D93025]">
                                    − {money(item.amount)}
                                  </td>
                                  <td className="px-5 py-4 text-[10px] text-muted">
                                    {item.order_id ? `#${item.order_id}` : '—'}
                                  </td>
                                  <td className="px-5 py-4 text-[10px] text-muted">
                                    {dateText(item.created_at)}
                                  </td>
                                  <td className="px-5 py-4">
                                    {item.Stuck ? (
                                      <span className="rounded-full bg-[#FFF0F0] px-2 py-1 text-[10px] font-bold text-[#D93025]">
                                        卡住，無法自動扣回
                                      </span>
                                    ) : (
                                      <span className="rounded-full bg-cream px-2 py-1 text-[10px] font-bold text-gold-ink">
                                        等待下期月結扣除
                                      </span>
                                    )}
                                  </td>
                                </tr>
                              ))}
                            </tbody>
                          </table>
                        </div>
                      )}
                    </div>
                  )
                })}
              </div>
            )}
          </div>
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
                廠商貨款電子簽核紀錄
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

      {/* 對話框 Modal (Confirm / Prompt) */}
      {modal.show && (
        <div className="fixed inset-0 z-[100] flex items-center justify-center bg-ink/50 p-4 backdrop-blur-sm animate-in fade-in duration-200">
          <div className="w-full max-w-sm rounded-[2rem] border border-edge bg-white p-6 shadow-2xl animate-in zoom-in-95 duration-300">
            <div className="mb-4 flex items-center justify-between">
              <h3 className={`text-lg font-black ${modal.danger ? 'text-[#D93025]' : 'text-ink'}`}>
                {modal.title}
              </h3>
              <button onClick={closeModal} className="text-muted hover:text-ink transition-colors">
                <X size={20} />
              </button>
            </div>

            <div className="mb-6 space-y-2 text-sm leading-relaxed text-muted">
              {modal.msg.split('\n').map((line, idx) => (
                <p key={idx}>{line}</p>
              ))}
            </div>

            {modal.type === 'prompt' && (
              <input
                type="text"
                autoFocus
                placeholder={modal.placeholder}
                value={promptValue}
                onChange={(e) => setPromptValue(e.target.value)}
                className="mb-6 w-full rounded-xl border border-edge px-4 py-3 text-sm font-bold text-ink outline-none placeholder:font-normal placeholder:text-muted/70 focus:border-brand focus:ring-2 focus:ring-brand/20"
              />
            )}

            <div className="flex gap-3">
              <button
                onClick={closeModal}
                className="flex-1 rounded-xl border border-edge bg-white py-3 text-sm font-bold text-muted hover:bg-mist hover:text-ink transition-all"
              >
                取消
              </button>
              <button
                disabled={modal.requireInput && !promptValue.trim()}
                onClick={() => modal.onConfirm?.(modal.type === 'prompt' ? promptValue.trim() : undefined)}
                className={`flex-1 rounded-xl py-3 text-sm font-bold text-white transition-all disabled:opacity-50 ${
                  modal.danger
                    ? 'bg-[#D93025] hover:bg-[#B3261D]'
                    : 'bg-brand hover:bg-brand-dark'
                }`}
              >
                確認
              </button>
            </div>
          </div>
        </div>
      )}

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
