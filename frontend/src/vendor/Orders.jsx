import React, { useEffect, useMemo, useState } from 'react'
import {
  X,
  Package,
  CreditCard,
  Truck,
  User,
  Ticket,
  Loader2,
  ChevronRight,
  AlertTriangle,
  MapPin,
  Store,
  MessageCircle,
  Download,
  Info
} from 'lucide-react'

import OrderChatModal from './OrderChatModal'

import {
  getVendorOrders,
  getVendorOrderDetail,
  updateVendorShipping,
  respondVendorCancelRequest,
  createVendorLogistics,
  queryVendorLogistics,
  getVendorReturns,
  reviewVendorReturn,
  confirmVendorReturnReceived,
  processVendorReturnRefund,
  raiseVendorReturnDispute,
  uploadVendorImage,
  uploadVendorInvoice,
  getVendorOrderChatList,
  fillVendorShipment,
  downloadVendorReportCsv,
  toDateInputValue
} from '../api/vendor'

import { formatCurrency, cn } from './lib/utils'
import { useToast } from './components/ui/Toast'
import { useConfirm } from './components/ui/ConfirmDialog'
import { getErrorMessage } from '../errorMessage'
import usePolling, { UNREAD_POLL_INTERVAL_MS } from '../usePolling'

const shippingFilters = [
  'all',
  'unshipped',
  'preparing',
  'shipped',
  'delivered',
  'cancelled'
]

const shippingLabels = {
  all: '全部',
  unshipped: '待出貨',
  preparing: '備貨中',
  shipped: '已出貨',
  delivered: '已送達',
  cancelled: '已取消'
}

// 出貨回填的物流商選項；選「其他」可以自己輸入
const CARRIER_OPTIONS = [
  '黑貓宅急便',
  '新竹物流',
  '中華郵政',
  '嘉里大榮',
  '宅配通',
  '7-ELEVEN 交貨便',
  '全家店到店',
  '萊爾富',
  'OK 超商'
]
const OTHER_CARRIER = '__other__'

const TRACKING_NUMBER_PATTERN = /^[A-Za-z0-9-]{4,50}$/

// 匯出 CSV 時，日期區間後端最多 366 天
const EXPORT_MAX_DAYS = 366

const paymentLabels = {
  pending: '待付款',
  unpaid: '未付款',
  paid: '已付款',
  failed: '付款失敗',
  refunded: '已退款',
  refund_pending: '待退款',
  cancelled: '已取消'
}

const orderLabels = {
  pending: '待處理',
  processing: '處理中',
  completed: '已完成',
  cancelled: '已取消',
  refunded: '已退款',
  paid: '已付款'
}

function Card({ children, className = '' }) {
  return (
    <div
      className={cn(
        'bg-white rounded-[1.5rem] border border-edge shadow-sm',
        className
      )}
    >
      {children}
    </div>
  )
}

function Button({ variant = 'default', className, children, ...props }) {
  const variants = {
    brand: 'bg-brand text-white hover:bg-brand-dark',
    outline: 'border border-edge bg-white text-ink hover:bg-mist',
    danger: 'border border-red-200 bg-red-50 text-red-600 hover:bg-red-600 hover:text-white',
    default: 'bg-cream text-ink hover:bg-edge'
  }

  return (
    <button
      type="button"
      className={cn(
        'inline-flex items-center justify-center px-4 py-2 rounded-full text-sm font-bold transition-all disabled:opacity-50 disabled:cursor-not-allowed whitespace-nowrap',
        variants[variant],
        className
      )}
      {...props}
    >
      {children}
    </button>
  )
}

function ShippingBadge({ status }) {
  const config = {
    unshipped: { label: '待出貨', cls: 'bg-brand-soft text-brand', dot: 'bg-brand' },
    preparing: { label: '備貨中', cls: 'bg-[#FFF8E7] text-[#9A6700]', dot: 'bg-[#9A6700]' },
    shipped: { label: '已出貨', cls: 'bg-cream text-ink', dot: 'bg-brand' },
    delivered: { label: '已送達', cls: 'bg-green-50 text-green-700', dot: 'bg-green-600' },
    cancelled: { label: '已取消', cls: 'bg-red-50 text-red-600', dot: 'bg-red-500' }
  }

  const current = config[status] || {
    label: status || '未知',
    cls: 'bg-mist text-muted',
    dot: 'bg-muted/50'
  }

  return (
    <span
      className={cn(
        'inline-flex items-center gap-1.5 px-2.5 sm:px-3 py-1 sm:py-1.5 rounded-full text-[10px] sm:text-[11px] font-bold whitespace-nowrap',
        current.cls
      )}
    >
      <span className={cn('w-1.5 h-1.5 rounded-full', current.dot)} />
      {current.label}
    </span>
  )
}

function PaymentBadge({ status }) {
  const isPaid = status === 'paid'
  const isRefundPending = status === 'refund_pending'

  return (
    <span
      className={cn(
        'inline-flex items-center px-2 sm:px-2.5 py-1 rounded-full text-[10px] sm:text-[11px] font-bold whitespace-nowrap',
        isPaid
          ? 'bg-green-50 text-green-700'
          : isRefundPending
          ? 'bg-amber-50 text-amber-700'
          : 'bg-mist text-muted'
      )}
    >
      {paymentLabels[status] || status || '未知'}
    </span>
  )
}

function OrderDetailModal({
  order,
  open,
  loading,
  updating,
  logisticsCreating,
  logisticsQuerying,
  onClose,
  onUpdateShipping,
  onCreateLogistics,
  onQueryLogistics,
  onUploadInvoice,
  onFillShipment,
  shipmentSaving,
  vendorId
}) {
  const [nextShippingStatus, setNextShippingStatus] = useState('')
  const [invoiceNumberInput, setInvoiceNumberInput] = useState('')
  const [invoiceUploading, setInvoiceUploading] = useState(false)
  const [invoiceUploadMsg, setInvoiceUploadMsg] = useState('')

  // 出貨回填
  const [carrierChoice, setCarrierChoice] = useState('')
  const [carrierOther, setCarrierOther] = useState('')
  const [trackingInput, setTrackingInput] = useState('')
  const [shipmentMsg, setShipmentMsg] = useState('')

  useEffect(() => {
    setNextShippingStatus(order?.shippingStatus || '')
    setInvoiceNumberInput(order?.invoiceNumber || '')
    setInvoiceUploadMsg('')

    const savedCarrier = order?.shippingCarrier || ''
    if (!savedCarrier) {
      setCarrierChoice('')
      setCarrierOther('')
    } else if (CARRIER_OPTIONS.includes(savedCarrier)) {
      setCarrierChoice(savedCarrier)
      setCarrierOther('')
    } else {
      setCarrierChoice(OTHER_CARRIER)
      setCarrierOther(savedCarrier)
    }
    setTrackingInput(order?.trackingNumber || '')
    setShipmentMsg('')
  }, [order])

  const carrierValue =
    carrierChoice === OTHER_CARRIER ? carrierOther.trim() : carrierChoice
  const trackingValue = trackingInput.trim()
  const hasEcpayLogistics = Boolean(order?.shipment?.ecpayLogisticsId)
  const canEditShipment =
    order &&
    order.orderStatus !== 'cancelled' &&
    order.shippingStatus !== 'cancelled'
  const isPaid = ['paid', 'completed'].includes(order?.paymentStatus)

  function validateShipmentInput(requireTracking) {
    if (carrierChoice === OTHER_CARRIER && !carrierOther.trim()) {
      return '請輸入物流商名稱'
    }
    if (requireTracking && !trackingValue) {
      return '請填寫物流單號'
    }
    if (trackingValue && !TRACKING_NUMBER_PATTERN.test(trackingValue)) {
      return '物流單號只能包含英文、數字與「-」，長度 4～50 字'
    }
    return ''
  }

  async function submitShipment(markShipped) {
    const message = validateShipmentInput(markShipped)
    setShipmentMsg(message)
    if (message) return

    await onFillShipment({
      shippingCarrier: carrierValue,
      trackingNumber: trackingValue,
      markShipped
    })
  }

  function handleSaveStatus() {
    if (
      nextShippingStatus === 'shipped' &&
      !order.trackingNumber &&
      !hasEcpayLogistics
    ) {
      setShipmentMsg('標記為已出貨前，請先在上方「出貨回填」填寫物流單號')
      return
    }
    onUpdateShipping(nextShippingStatus)
  }

  if (!open) return null

  return (
    <div className="fixed inset-0 z-[100] flex items-center justify-center p-2 sm:p-4">
      <div
        className="absolute inset-0 bg-ink/50 backdrop-blur-sm"
        onClick={onClose}
      />

      <div className="relative w-full max-w-4xl max-h-[95vh] sm:max-h-[92vh] overflow-y-auto bg-white rounded-[1.5rem] sm:rounded-[2rem] shadow-2xl border border-edge">
        <div className="sticky top-0 z-10 flex items-center justify-between px-4 sm:px-8 py-4 sm:py-6 bg-mist border-b border-edge">
          <div>
            <h2 className="text-xl sm:text-2xl font-display font-bold text-ink">
              訂單詳細資料
            </h2>
            <div className="text-[11px] sm:text-xs font-mono font-bold text-muted mt-1">
              {order?.orderId || '讀取中'}
            </div>
          </div>

          <button
            type="button"
            onClick={onClose}
            className="p-2 rounded-full text-muted hover:bg-edge hover:text-ink -mr-2 sm:mr-0"
          >
            <X size={20} />
          </button>
        </div>

        {loading ? (
          <div className="py-24 text-center">
            <div className="inline-flex items-center gap-2 text-sm font-bold text-muted">
              <Loader2 size={18} className="animate-spin" />
              訂單詳細資料載入中...
            </div>
          </div>
        ) : order ? (
          <div className="px-4 sm:px-8 py-5 sm:py-7 space-y-5 sm:space-y-7">
            <div className="grid grid-cols-1 sm:grid-cols-2 md:grid-cols-3 gap-3 sm:gap-4">
              <Card className="p-4 sm:p-5">
                <div className="flex items-center gap-2 text-[11px] sm:text-xs font-bold text-muted mb-2 sm:mb-3">
                  <User size={15} />
                  顧客
                </div>
                <div className="text-sm font-bold text-ink">
                  {order.userId
                    ? `會員 ${order.userId}`
                    : order.guestId
                    ? `訪客 ${order.guestId}`
                    : '一般顧客'}
                </div>
              </Card>

              <Card className="p-4 sm:p-5">
                <div className="flex items-center gap-2 text-[11px] sm:text-xs font-bold text-muted mb-2 sm:mb-3">
                  <CreditCard size={15} />
                  付款狀態
                </div>
                <PaymentBadge status={order.paymentStatus} />
              </Card>

              <Card className="p-4 sm:p-5">
                <div className="flex items-center gap-2 text-[11px] sm:text-xs font-bold text-muted mb-2 sm:mb-3">
                  <Truck size={15} />
                  出貨狀態
                </div>
                <ShippingBadge status={order.shippingStatus} />
              </Card>
            </div>

            {order.orderStatus === 'cancel_requested' && (
              <div className="p-4 sm:p-5 rounded-[1.5rem] bg-amber-50 border border-amber-200">
                <div className="text-[11px] sm:text-xs font-bold text-amber-700 mb-1.5">
                  買家申請取消訂單
                </div>
                <div className="text-xs sm:text-sm text-ink">
                  {order.cancelReason
                    ? `取消原因：${order.cancelReason}`
                    : '買家未填寫取消原因'}
                </div>
              </div>
            )}

            <Card className="overflow-hidden">
              <div className="px-4 sm:px-6 py-3 sm:py-4 bg-mist border-b border-edge">
                <div className="flex items-center gap-2 text-sm font-bold text-ink">
                  <Package size={17} />
                  商品明細
                </div>
              </div>

              <div className="divide-y divide-edge">
                {(order.items || []).map(item => (
                  <div
                    key={item.orderItemId}
                    className="grid grid-cols-1 sm:grid-cols-[1fr_auto_auto_auto] gap-2 sm:gap-4 px-4 sm:px-6 py-4 sm:py-5 items-start sm:items-center"
                  >
                    <div>
                      <div className="text-sm font-bold text-ink flex items-center gap-1.5 flex-wrap">
                        {item.isBundle && (
                          <span className="text-[10px] font-bold px-1.5 py-0.5 rounded bg-cream text-ink">
                            組合
                          </span>
                        )}
                        {item.productName}
                      </div>
                      <div className="text-[10px] sm:text-xs text-muted mt-1">
                        商品編號：{item.productId}
                      </div>
                      {item.isBundle && item.bundleItems?.length > 0 && (
                        <div className="mt-2 rounded-lg border border-dashed border-edge bg-mist px-3 py-2">
                          <div className="text-[10px] font-bold text-muted mb-1">
                            出貨內容（{item.quantity} 組合計）
                          </div>
                          <ul className="space-y-0.5">
                            {item.bundleItems.map(component => (
                              <li
                                key={component.productId}
                                className="text-xs text-ink flex justify-between gap-3"
                              >
                                <span>{component.productName}</span>
                                <span className="font-bold">x{component.quantity}</span>
                              </li>
                            ))}
                          </ul>
                        </div>
                      )}
                    </div>

                    <div className="text-xs sm:text-sm text-muted flex justify-between sm:block mt-1 sm:mt-0">
                      <span className="sm:hidden font-bold">單價</span>
                      {formatCurrency(item.unitPrice)}
                    </div>

                    <div className="text-xs sm:text-sm font-bold text-ink flex justify-between sm:block">
                      <span className="sm:hidden">數量</span>
                      × {item.quantity}
                    </div>

                    <div className="text-sm sm:text-base font-black text-brand flex justify-between sm:block border-t sm:border-0 border-edge pt-2 sm:pt-0 mt-1 sm:mt-0">
                      <span className="sm:hidden text-xs font-bold text-muted">小計</span>
                      {formatCurrency(item.subtotal)}
                    </div>
                  </div>
                ))}
              </div>
            </Card>

            <div className="grid grid-cols-1 md:grid-cols-2 gap-4 sm:gap-5">
              <Card className="p-5 sm:p-6">
                <div className="flex items-center gap-2 text-[11px] sm:text-xs font-bold text-muted uppercase tracking-wider mb-4">
                  <Ticket size={15} />
                  優惠碼
                </div>

                {order.promotionCode ? (
                  <div>
                    <div className="inline-flex px-3 py-2 rounded-xl bg-brand-soft text-brand font-mono font-bold text-xs sm:text-sm">
                      {order.promotionCode}
                    </div>
                    <div className="text-[10px] sm:text-xs text-muted mt-3">
                      此訂單透過 KOC 或活動優惠碼完成
                    </div>
                  </div>
                ) : (
                  <div className="text-xs sm:text-sm font-bold text-muted">
                    未使用優惠碼
                  </div>
                )}
              </Card>

              <Card className="p-5 sm:p-6">
                <div className="text-[11px] sm:text-xs font-bold text-muted uppercase tracking-wider mb-4">
                  金額摘要
                </div>

                <div className="flex items-end justify-between">
                  <span className="text-xs sm:text-sm font-bold text-muted">
                    本店商品小計
                  </span>
                  <span className="text-xl sm:text-2xl font-black text-brand">
                    {formatCurrency(order.vendorAmount)}
                  </span>
                </div>

                <div className="text-[10px] sm:text-xs text-muted mt-2">
                  只計算您的商品，不含運費
                  {order.isMultiVendor ? '與同一張訂單中其他賣家的商品' : ''}
                </div>
              </Card>
            </div>

            {order.payment && (
              <Card className="p-5 sm:p-6">
                <div className="text-sm font-bold text-ink mb-4">
                  付款資訊
                </div>

                <div className="grid grid-cols-1 sm:grid-cols-3 gap-4 text-xs sm:text-sm">
                  <div>
                    <div className="text-[10px] sm:text-xs font-bold text-muted mb-1">
                      付款方式
                    </div>
                    <div className="font-bold text-ink">
                      {order.payment.paymentMethod || '—'}
                    </div>
                  </div>
                  <div>
                    <div className="text-[10px] sm:text-xs font-bold text-muted mb-1">
                      付款狀態
                    </div>
                    <div className="font-bold text-ink">
                      {paymentLabels[order.payment.paymentStatus] ||
                        order.payment.paymentStatus ||
                        '—'}
                    </div>
                  </div>
                  <div>
                    <div className="text-[10px] sm:text-xs font-bold text-muted mb-1">
                      交易編號
                    </div>
                    <div className="font-mono font-bold text-ink break-all">
                      {order.payment.transactionId || '—'}
                    </div>
                  </div>
                </div>
              </Card>
            )}

            <Card className="p-5 sm:p-6">
              <div className="flex items-center gap-2 text-sm font-bold text-ink mb-4 sm:mb-5">
                <Truck size={17} />
                配送與收件資訊
              </div>

              <div className="grid grid-cols-1 sm:grid-cols-2 gap-4 sm:gap-5 text-xs sm:text-sm">
                <div>
                  <div className="text-[10px] sm:text-xs font-bold text-muted mb-1">
                    收件人
                  </div>
                  <div className="font-bold text-ink">
                    {order.shippingInfo?.recipientName || '—'}
                  </div>
                </div>

                <div>
                  <div className="text-[10px] sm:text-xs font-bold text-muted mb-1">
                    聯絡電話
                  </div>
                  <div className="font-bold text-ink">
                    {order.shippingInfo?.recipientPhone || '—'}
                  </div>
                </div>

                {order.shipment?.logisticsType === 'CVS' ? (
                  <>
                    <div>
                      <div className="text-[10px] sm:text-xs font-bold text-muted mb-1">
                        配送方式
                      </div>
                      <div className="font-bold text-ink flex items-center gap-2">
                        <Store size={15} className="text-brand" />
                        {order.shipment.logisticsSubType === 'UNIMARTC2C'
                          ? '7-ELEVEN 超商取貨'
                          : '超商取貨'}
                      </div>
                    </div>

                    <div>
                      <div className="text-[10px] sm:text-xs font-bold text-muted mb-1">
                        取貨門市
                      </div>
                      <div className="font-bold text-ink">
                        {order.shipment.storeName || '—'}
                        {order.shipment.storeId && (
                          <span className="ml-2 text-[10px] sm:text-xs font-mono text-muted">
                            ({order.shipment.storeId})
                          </span>
                        )}
                      </div>
                    </div>

                    <div className="sm:col-span-2">
                      <div className="text-[10px] sm:text-xs font-bold text-muted mb-1">
                        門市地址
                      </div>
                      <div className="font-bold text-ink flex items-start gap-2">
                        <MapPin size={15} className="mt-0.5 shrink-0 text-brand" />
                        {order.shipment.storeAddress || '—'}
                      </div>
                    </div>
                  </>
                ) : (
                  <div className="sm:col-span-2">
                    <div className="text-[10px] sm:text-xs font-bold text-muted mb-1">
                      宅配地址
                    </div>
                    {order.shippingInfo?.address ? (
                      <div className="font-bold text-ink flex items-start gap-2">
                        <MapPin size={15} className="mt-0.5 shrink-0 text-brand" />
                        <span>
                          {order.shippingInfo.address.postalCode && (
                            <span className="font-mono text-muted mr-1">
                              {order.shippingInfo.address.postalCode}
                            </span>
                          )}
                          {order.shippingInfo.address.city}
                          {order.shippingInfo.address.district}
                          {order.shippingInfo.address.detailAddress}
                        </span>
                      </div>
                    ) : (
                      <div className="flex items-center gap-2 bg-brand-soft text-brand rounded-xl px-4 py-3 font-bold text-xs sm:text-sm">
                        此宅配訂單尚未留有配送地址
                      </div>
                    )}
                  </div>
                )}

                {order.shipment?.merchantTradeNo && (
                  <div>
                    <div className="text-[10px] sm:text-xs font-bold text-muted mb-1">
                      平台物流交易編號
                    </div>
                    <div className="font-mono font-bold text-ink break-all">
                      {order.shipment.merchantTradeNo}
                    </div>
                  </div>
                )}

                {order.shipment?.ecpayLogisticsId && (
                  <div>
                    <div className="text-[10px] sm:text-xs font-bold text-muted mb-1">
                      綠界物流編號
                    </div>
                    <div className="font-mono font-bold text-ink break-all">
                      {order.shipment.ecpayLogisticsId}
                    </div>
                  </div>
                )}

                {order.shipment?.cvsPaymentNo && (
                  <div>
                    <div className="text-[10px] sm:text-xs font-bold text-muted mb-1">
                      7-ELEVEN 寄貨編號
                    </div>
                    <div className="font-mono font-bold text-ink">
                      {order.shipment.cvsPaymentNo}
                    </div>
                  </div>
                )}

                {order.shipment?.cvsValidationNo && (
                  <div>
                    <div className="text-[10px] sm:text-xs font-bold text-muted mb-1">
                      7-ELEVEN 驗證碼
                    </div>
                    <div className="font-mono font-bold text-ink">
                      {order.shipment.cvsValidationNo}
                    </div>
                  </div>
                )}

                {order.shipment?.cvsPaymentNo &&
                  order.shipment?.cvsValidationNo && (
                    <div className="sm:col-span-2">
                      <div className="text-[10px] sm:text-xs font-bold text-muted mb-1">
                        7-ELEVEN 交貨便代碼
                      </div>
                      <div className="inline-flex items-center px-4 py-3 rounded-xl bg-cream font-mono font-black text-brand tracking-wider break-all">
                        {order.shipment.cvsPaymentNo}
                        {order.shipment.cvsValidationNo}
                      </div>
                    </div>
                  )}

                {order.shipment?.logisticsType === 'HOME' &&
                  order.shipment?.bookingNote && (
                    <div className="sm:col-span-2">
                      <div className="text-[10px] sm:text-xs font-bold text-muted mb-1">
                        黑貓宅配託運單號
                      </div>
                      <div className="inline-flex items-center px-4 py-3 rounded-xl bg-cream font-mono font-black text-brand tracking-wider break-all">
                        {order.shipment.bookingNote}
                      </div>
                    </div>
                  )}

                {order.shipment && (
                  <div className="sm:col-span-2">
                    <div className="text-[10px] sm:text-xs font-bold text-muted mb-1">
                      物流單狀態
                    </div>
                    <div className="font-bold text-ink">
                      {order.shipment.shippingStatus === 'pending'
                        ? '待建立物流單'
                        : order.shipment.shippingStatus === 'created'
                        ? '物流單已建立'
                        : order.shipment.shippingStatus === 'preparing'
                        ? '準備出貨'
                        : order.shipment.shippingStatus === 'shipped'
                        ? '已出貨'
                        : order.shipment.shippingStatus === 'in_transit'
                        ? '運送中'
                        : order.shipment.shippingStatus === 'arrived'
                        ? '已到店'
                        : order.shipment.shippingStatus === 'picked_up'
                        ? '已取貨'
                        : order.shipment.shippingStatus === 'delivered'
                        ? '已送達'
                        : order.shipment.shippingStatus === 'cancelled'
                        ? '已取消'
                        : order.shipment.shippingStatus || '—'}
                    </div>
                  </div>
                )}

                {order.shipment &&
                  !order.shipment?.ecpayLogisticsId &&
                  (order.shipment?.logisticsType === 'CVS' ||
                    order.shipment?.logisticsType === 'HOME') && (
                    <div className="sm:col-span-2 pt-2">
                      <Button
                        variant="brand"
                        disabled={
                          logisticsCreating || order.paymentStatus !== 'paid'
                        }
                        onClick={onCreateLogistics}
                        className="gap-2 w-full sm:w-auto"
                      >
                        {logisticsCreating ? (
                          <>
                            <Loader2 size={15} className="animate-spin" />
                            建立物流單中...
                          </>
                        ) : (
                          <>
                            <Truck size={15} />
                            {order.shipment?.logisticsType === 'HOME'
                              ? '建立黑貓宅配物流單'
                              : '建立 7-ELEVEN 物流單'}
                          </>
                        )}
                      </Button>

                      {order.paymentStatus !== 'paid' && (
                        <div className="text-[10px] sm:text-xs font-bold text-brand mt-2">
                          訂單需完成付款後才能建立物流單
                        </div>
                      )}
                    </div>
                  )}

                {order.shipment?.logisticsType === 'CVS' &&
                  order.shipment?.ecpayLogisticsId &&
                  !(
                    order.shipment?.cvsPaymentNo &&
                    order.shipment?.cvsValidationNo
                  ) && (
                    <div className="sm:col-span-2 pt-2">
                      <Button
                        variant="outline"
                        disabled={logisticsQuerying}
                        onClick={onQueryLogistics}
                        className="gap-2 w-full sm:w-auto"
                      >
                        {logisticsQuerying ? (
                          <>
                            <Loader2 size={15} className="animate-spin" />
                            查詢寄貨編號中...
                          </>
                        ) : (
                          <>
                            <Store size={15} />
                            取得 7-ELEVEN 寄貨編號
                          </>
                        )}
                      </Button>
                    </div>
                  )}
              </div>
            </Card>

            <Card className="p-5 sm:p-6">
              <div className="text-sm font-bold text-ink mb-4">
                發票管理
              </div>

              {order.invoiceNumber ? (
                <div className="text-xs sm:text-sm">
                  <div className="text-[10px] sm:text-xs font-bold text-muted mb-1">
                    發票號碼
                  </div>
                  <div className="font-bold text-ink">
                    {order.invoiceNumber}
                  </div>
                </div>
              ) : (
                <div className="flex flex-col sm:flex-row gap-3">
                  <input
                    type="text"
                    value={invoiceNumberInput}
                    onChange={event =>
                      setInvoiceNumberInput(event.target.value)
                    }
                    placeholder="請輸入發票號碼（例如 AB12345678）"
                    className="flex-1 bg-mist border border-edge rounded-xl px-4 py-3 text-sm font-bold text-ink outline-none focus:border-brand"
                  />
                  <Button
                    variant="brand"
                    disabled={invoiceUploading}
                    onClick={() =>
                      onUploadInvoice(
                        invoiceNumberInput,
                        order.orderId,
                        vendorId,
                        setInvoiceUploading,
                        setInvoiceUploadMsg
                      )
                    }
                    className="gap-2 w-full sm:w-auto"
                  >
                    {invoiceUploading ? (
                      <>
                        <Loader2 size={15} className="animate-spin" />
                        上傳中...
                      </>
                    ) : (
                      '上傳發票號碼'
                    )}
                  </Button>
                </div>
              )}

              {invoiceUploadMsg && (
                <div className="text-[10px] sm:text-xs font-bold text-brand mt-2">
                  {invoiceUploadMsg}
                </div>
              )}
            </Card>

            <Card className="p-5 sm:p-6">
              <div className="flex items-center gap-2 text-sm font-bold text-ink mb-1">
                <Truck size={17} />
                出貨回填
              </div>
              <div className="text-[10px] sm:text-xs text-muted mb-4">
                自行寄送（不透過上方建立綠界物流單）時，填寫物流商與物流單號；按「填入並標記已出貨」會一併通知買家單號。
              </div>

              {order.shippedAt && (
                <div className="text-[10px] sm:text-xs font-bold text-muted mb-3">
                  出貨時間：{new Date(order.shippedAt).toLocaleString('zh-TW')}
                </div>
              )}

              {canEditShipment ? (
                <>
                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                    <select
                      value={carrierChoice}
                      onChange={event => setCarrierChoice(event.target.value)}
                      className="bg-mist border border-edge rounded-xl px-4 py-3 text-sm font-bold text-ink outline-none focus:border-brand"
                    >
                      <option value="">選擇物流商（選填）</option>
                      {CARRIER_OPTIONS.map(name => (
                        <option key={name} value={name}>
                          {name}
                        </option>
                      ))}
                      <option value={OTHER_CARRIER}>其他</option>
                    </select>

                    {carrierChoice === OTHER_CARRIER && (
                      <input
                        type="text"
                        value={carrierOther}
                        maxLength={30}
                        onChange={event => setCarrierOther(event.target.value)}
                        placeholder="輸入物流商名稱"
                        className="bg-mist border border-edge rounded-xl px-4 py-3 text-sm font-bold text-ink outline-none focus:border-brand"
                      />
                    )}

                    <input
                      type="text"
                      value={trackingInput}
                      maxLength={50}
                      onChange={event => setTrackingInput(event.target.value)}
                      placeholder="物流單號（英數字與 -）"
                      className={cn(
                        'bg-mist border border-edge rounded-xl px-4 py-3 text-sm font-mono font-bold text-ink outline-none focus:border-brand',
                        carrierChoice === OTHER_CARRIER ? 'sm:col-span-2' : ''
                      )}
                    />
                  </div>

                  <div className="flex flex-col sm:flex-row gap-3 mt-3">
                    <Button
                      variant="outline"
                      disabled={shipmentSaving}
                      onClick={() => submitShipment(false)}
                      className="gap-2 w-full sm:w-auto"
                    >
                      儲存單號
                    </Button>

                    {!['shipped', 'delivered'].includes(order.shippingStatus) && (
                      <Button
                        variant="brand"
                        disabled={shipmentSaving || !isPaid}
                        onClick={() => submitShipment(true)}
                        className="gap-2 w-full sm:w-auto"
                      >
                        {shipmentSaving ? (
                          <Loader2 size={15} className="animate-spin" />
                        ) : (
                          <Truck size={15} />
                        )}
                        填入並標記已出貨
                      </Button>
                    )}
                  </div>

                  {!isPaid && (
                    <div className="text-[10px] sm:text-xs font-bold text-brand mt-2">
                      訂單需完成付款後才能標記已出貨
                    </div>
                  )}
                </>
              ) : (
                <div className="text-xs sm:text-sm font-bold text-muted">
                  {order.trackingNumber
                    ? `${order.shippingCarrier || ''} ${order.trackingNumber}`
                    : '此訂單已取消，無法回填出貨資料'}
                </div>
              )}

              {shipmentMsg && (
                <div className="text-[10px] sm:text-xs font-bold text-brand mt-2">
                  {shipmentMsg}
                </div>
              )}
            </Card>

            <Card className="p-5 sm:p-6">
              <div className="text-sm font-bold text-ink mb-4">
                更新出貨狀態
              </div>

              {order.isMultiVendor && (
                <div className="flex items-start gap-2 rounded-xl bg-amber-50 border border-amber-200 px-4 py-3 mb-3 text-[11px] sm:text-xs font-bold text-amber-700">
                  <Info size={14} className="mt-0.5 shrink-0" />
                  這張訂單還有其他賣家的商品，出貨狀態與物流單號是整張訂單共用的。
                </div>
              )}

              <div className="flex flex-col sm:flex-row gap-3">
                <select
                  value={nextShippingStatus}
                  onChange={event => setNextShippingStatus(event.target.value)}
                  className="flex-1 bg-mist border border-edge rounded-xl px-4 py-3 text-sm font-bold text-ink outline-none focus:border-brand"
                >
                  <option value="unshipped">待出貨</option>
                  <option value="preparing">備貨中</option>
                  <option value="shipped">已出貨</option>
                  <option value="delivered">已送達</option>
                  <option value="cancelled">已取消</option>
                </select>

                <Button
                  variant="brand"
                  disabled={
                    updating ||
                    !nextShippingStatus ||
                    nextShippingStatus === order.shippingStatus
                  }
                  onClick={handleSaveStatus}
                  className="px-7 gap-2 w-full sm:w-auto"
                >
                  {updating && <Loader2 size={15} className="animate-spin" />}
                  儲存出貨狀態
                </Button>
              </div>
            </Card>

            <div className="text-[10px] sm:text-xs text-muted text-right">
              建立時間：
              {order.createdAt
                ? new Date(order.createdAt).toLocaleString('zh-TW')
                : '—'}
            </div>
          </div>
        ) : (
          <div className="py-24 text-center text-sm font-bold text-muted">
            找不到訂單資料
          </div>
        )}
      </div>
    </div>
  )
}

const RETURN_STATUS_LABELS = {
  requested: '待審核',
  approved: '已同意退貨',
  rejected: '已拒絕',
  disputed: '平台爭議處理中',
  returning: '商品退回中',
  received: '已收到退貨',
  refunding: '退款處理中',
  refunded: '退款完成',
  cancelled: '已取消'
}

const RETURN_REASON_LABELS = {
  defective: '商品瑕疵',
  mismatched: '商品與描述不符',
  wrong_size: '尺寸不合',
  no_longer_needed: '不符合需求',
  other: '其他'
}

const VENDOR_REJECT_REASON_OPTIONS = [
  { value: 'exception', label: '商品屬依法排除七日解除權之例外' },
  { value: 'damaged', label: '商品有非必要檢查造成的毀損或變更' },
  { value: 'invalid_info', label: '訂單／退貨申請資料不符' },
  { value: 'expired', label: '已超過平台可申請退貨期限' },
  { value: 'other', label: '其他' }
]

// 需要廠商動作的退貨狀態：待審核、待確認收貨、待退款
const RETURN_PENDING_STATUSES = ['requested', 'approved', 'returning', 'received']

function ReturnManagementPanel({ vendorId, onPendingCountChange }) {
  const { toast } = useToast()
  const confirm = useConfirm()
  const [returns, setReturns] = useState([])
  const [loadingReturns, setLoadingReturns] = useState(true)
  const [actingId, setActingId] = useState(null)

  const [disputeModalOpen, setDisputeModalOpen] = useState(false)
  const [disputeTarget, setDisputeTarget] = useState(null)
  const [disputeDescription, setDisputeDescription] = useState('')
  const [disputePhotoUrls, setDisputePhotoUrls] = useState([])
  const [disputePhotoUploading, setDisputePhotoUploading] = useState(false)
  const [disputeSubmitting, setDisputeSubmitting] = useState(false)
  const [rejectModalOpen, setRejectModalOpen] = useState(false)
  const [rejectTarget, setRejectTarget] = useState(null)
  const [rejectReason, setRejectReason] = useState('')
  const [rejectDescription, setRejectDescription] = useState('')

  const loadReturns = async () => {
    if (!vendorId) return
    try {
      setLoadingReturns(true)
      const response = await getVendorReturns(vendorId)
      if (response.data?.success === false) {
        throw new Error(response.data.err || '退貨申請載入失敗')
      }
      setReturns(Array.isArray(response.data) ? response.data : [])
    } catch (error) {
      toast.error(
        getErrorMessage(error, '退貨申請載入失敗')
      )
    } finally {
      setLoadingReturns(false)
    }
  }

  useEffect(() => {
    loadReturns()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [vendorId])

  const reviewReturn = async (item, action) => {
    if (action === 'reject') {
      setRejectTarget(item)
      setRejectReason('')
      setRejectDescription('')
      setRejectModalOpen(true)
      return
    }

    const ok = await confirm({
      title: '同意這筆整單退貨？',
      description: '同意後，消費者將進入商品退回流程。',
      confirmText: '同意退貨'
    })

    if (!ok) return

    try {
      setActingId(item.return_id)
      const response = await reviewVendorReturn({
        vendor_id: vendorId,
        return_id: item.return_id,
        action: 'approve',
        vendor_note: ''
      })

      if (response.data?.success === false) {
        throw new Error(response.data.err || '處理失敗')
      }

      toast.success('已同意退貨申請')
      await loadReturns()
    } catch (error) {
      toast.error(
        getErrorMessage(error, '處理失敗')
      )
    } finally {
      setActingId(null)
    }
  }

  const closeRejectModal = () => {
    if (actingId) return
    setRejectModalOpen(false)
    setRejectTarget(null)
    setRejectReason('')
    setRejectDescription('')
  }

  const submitRejectReturn = async () => {
    if (!rejectTarget) return

    if (!rejectReason) {
      toast.error('請先選擇拒絕原因')
      return
    }

    if (rejectReason === 'other' && !rejectDescription.trim()) {
      toast.error('選擇「其他」時請填寫補充說明')
      return
    }

    const selectedReason = VENDOR_REJECT_REASON_OPTIONS.find(
      item => item.value === rejectReason
    )

    const vendorNote = [
      `拒絕原因：${selectedReason?.label || rejectReason}`,
      rejectDescription.trim() ? `補充說明：${rejectDescription.trim()}` : ''
    ]
      .filter(Boolean)
      .join('\n')

    const ok = await confirm({
      title: '確認提出拒絕？',
      description: '拒絕理由會提供給消費者查看；消費者之後仍可提出爭議，由平台管理員判定。',
      confirmText: '確認提出拒絕'
    })

    if (!ok) return

    try {
      setActingId(rejectTarget.return_id)
      const response = await reviewVendorReturn({
        vendor_id: vendorId,
        return_id: rejectTarget.return_id,
        action: 'reject',
        vendor_note: vendorNote
      })

      if (response.data?.success === false) {
        throw new Error(response.data.err || '拒絕退貨失敗')
      }

      toast.success('已提出拒絕')
      setRejectModalOpen(false)
      setRejectTarget(null)
      setRejectReason('')
      setRejectDescription('')
      await loadReturns()
    } catch (error) {
      toast.error(
        getErrorMessage(error, '拒絕退貨失敗')
      )
    } finally {
      setActingId(null)
    }
  }

  const confirmReceived = async item => {
    const ok = await confirm({
      title: '確認已收到退回商品？',
      description: '確認後此案件會進入可執行退款階段。',
      confirmText: '確認收到'
    })
    if (!ok) return

    try {
      setActingId(item.return_id)
      const response = await confirmVendorReturnReceived({
        vendor_id: vendorId,
        return_id: item.return_id
      })
      if (response.data?.success === false) {
        throw new Error(response.data.err || '確認收貨失敗')
      }
      toast.success('已確認收到退回商品')
      await loadReturns()
    } catch (error) {
      toast.error(
        getErrorMessage(error, '確認收貨失敗')
      )
    } finally {
      setActingId(null)
    }
  }

  const processRefund = async item => {
    const ok = await confirm({
      title: `執行整張訂單全額退款 NT$ ${Number(
        item.requested_amount || 0
      ).toLocaleString()}？`,
      description: '此版本僅支援整張訂單全額退款。若尚未串接綠界自動退款 API，請先確認外部退款作業，再執行平台內部帳務收回。',
      confirmText: '執行全額退款'
    })
    if (!ok) return

    try {
      setActingId(item.return_id)
      const response = await processVendorReturnRefund({
        vendor_id: vendorId,
        return_id: item.return_id
      })
      if (response.data?.success === false) {
        throw new Error(response.data.err || '退款處理失敗')
      }
      toast.success('退款帳務已完成')
      await loadReturns()
    } catch (error) {
      toast.error(
        getErrorMessage(error, '退款處理失敗')
      )
    } finally {
      setActingId(null)
    }
  }

  const openDisputeModal = (item) => {
    setDisputeTarget(item)
    setDisputeDescription('')
    setDisputePhotoUrls([])
    setDisputeModalOpen(true)
  }

  const closeDisputeModal = () => {
    if (disputeSubmitting) return
    setDisputeModalOpen(false)
    setDisputeTarget(null)
  }

  const handleDisputePhotoFiles = async (files) => {
    const remaining = 5 - disputePhotoUrls.length
    const filesToUpload = Array.from(files).slice(0, remaining)
    if (filesToUpload.length === 0) return

    setDisputePhotoUploading(true)
    try {
      const uploaded = []
      for (const file of filesToUpload) {
        const formData = new FormData()
        formData.append('image', file)
        const response = await uploadVendorImage(formData)
        if (response.data?.success && response.data?.image_url) {
          uploaded.push(response.data.image_url)
        }
      }
      setDisputePhotoUrls((prev) => [...prev, ...uploaded])
    } catch (error) {
      toast.error('圖片上傳失敗，請再試一次')
    } finally {
      setDisputePhotoUploading(false)
    }
  }

  const removeDisputePhotoUrl = (url) => {
    setDisputePhotoUrls((prev) => prev.filter((u) => u !== url))
  }

  const submitDispute = async () => {
    if (!disputeTarget) return
    if (!disputeDescription.trim()) {
      toast.error('請說明商品的問題')
      return
    }
    if (disputePhotoUrls.length === 0) {
      toast.error('請至少上傳一張佐證照片')
      return
    }

    try {
      setDisputeSubmitting(true)
      const response = await raiseVendorReturnDispute({
        vendor_id: vendorId,
        return_id: disputeTarget.return_id,
        description: disputeDescription.trim(),
        photo_urls: disputePhotoUrls,
      })
      if (response.data?.success === false) {
        throw new Error(response.data.err || '提出爭議失敗')
      }
      toast.success('已提出爭議，交由平台判定')
      setDisputeModalOpen(false)
      setDisputeTarget(null)
      await loadReturns()
    } catch (error) {
      toast.error(getErrorMessage(error, '提出爭議失敗'))
    } finally {
      setDisputeSubmitting(false)
    }
  }

  const activeReturns = returns.filter(item => item.status !== 'cancelled')

  // 回報待處理筆數給上層，顯示在「退貨退款」頁籤的紅點
  useEffect(() => {
    onPendingCountChange?.(
      returns.filter(item => RETURN_PENDING_STATUSES.includes(item.status)).length
    )
  }, [returns, onPendingCountChange])

  return (
    <div className="bg-white rounded-[1.5rem] sm:rounded-[2rem] border border-edge shadow-sm overflow-hidden w-full">
      <div className="px-4 sm:px-7 py-4 sm:py-5 bg-mist border-b border-edge flex flex-col sm:flex-row items-start sm:items-center justify-between gap-2 sm:gap-0">
        <div>
          <h2 className="text-base sm:text-lg font-display font-black text-ink">
            退貨退款管理
          </h2>
          <p className="text-[11px] sm:text-xs text-muted font-medium mt-1">
            第一版僅支援單一廠商訂單的整張訂單全額退貨退款
          </p>
        </div>
        <span className="text-[10px] sm:text-xs font-bold bg-white border border-edge rounded-full px-3 py-1.5 text-muted">
          {activeReturns.length} 筆
        </span>
      </div>

      {loadingReturns ? (
        <div className="py-12 text-center text-xs sm:text-sm font-bold text-muted">
          <Loader2 size={16} className="inline mr-2 animate-spin" />
          退貨申請載入中...
        </div>
      ) : activeReturns.length === 0 ? (
        <div className="py-12 text-center text-xs sm:text-sm font-bold text-muted">
          目前沒有退貨退款申請
        </div>
      ) : (
        <div className="divide-y divide-edge">
          {activeReturns.map(item => (
            <div key={item.return_id} className="px-4 sm:px-7 py-4 sm:py-5">
              <div className="flex flex-col lg:flex-row lg:items-center justify-between gap-4">
                <div className="min-w-0">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="text-xs sm:text-sm font-mono font-bold text-ink">
                      訂單 {item.order_id}
                    </span>
                    <span className="text-[10px] sm:text-[11px] font-bold rounded-full bg-brand-soft text-brand px-2.5 sm:px-3 py-1">
                      {RETURN_STATUS_LABELS[item.status] || item.status}
                    </span>
                  </div>

                  <div className="mt-2 text-[11px] sm:text-xs text-muted space-y-1">
                    <div>
                      原因：
                      {RETURN_REASON_LABELS[item.reason] || item.reason}
                      {item.description ? `｜${item.description}` : ''}
                    </div>
                    <div>
                      申請退款：NT${' '}
                      {Number(item.requested_amount || 0).toLocaleString()}
                      {item.refunded_amount != null
                        ? `｜已退款 NT$ ${Number(
                            item.refunded_amount
                          ).toLocaleString()}`
                        : ''}
                    </div>
                    <div>消費者：{item.user_id || '—'}</div>

                    {item.vendor_note && (
                      <div className="mt-2 rounded-xl bg-mist border border-edge px-3 sm:px-4 py-2.5 sm:py-3 text-ink whitespace-pre-line text-[11px] sm:text-xs">
                        <span className="font-bold">廠商處理說明：</span>{' '}
                        {item.vendor_note}
                      </div>
                    )}
                  </div>
                </div>

                <div className="flex flex-wrap sm:flex-nowrap gap-2 shrink-0 mt-2 lg:mt-0">
                  {item.status === 'requested' && (
                    <>
                      <Button
                        variant="outline"
                        disabled={actingId === item.return_id}
                        onClick={() => reviewReturn(item, 'reject')}
                        className="flex-1 sm:flex-none"
                      >
                        提出拒絕
                      </Button>
                      <Button
                        variant="brand"
                        disabled={actingId === item.return_id}
                        onClick={() => reviewReturn(item, 'approve')}
                        className="flex-1 sm:flex-none"
                      >
                        同意退貨
                      </Button>
                    </>
                  )}

                  {['approved', 'returning'].includes(item.status) && (
                    <Button
                      variant="brand"
                      disabled={actingId === item.return_id}
                      onClick={() => confirmReceived(item)}
                      className="w-full sm:w-auto"
                    >
                      確認收到退貨
                    </Button>
                  )}

                  {item.status === 'received' && (
                    <>
                      <Button
                        variant="outline"
                        disabled={actingId === item.return_id}
                        onClick={() => openDisputeModal(item)}
                      >
                        提出爭議
                      </Button>
                      <Button
                        variant="brand"
                        disabled={actingId === item.return_id}
                        onClick={() => processRefund(item)}
                      >
                        執行全額退款
                      </Button>
                      {item.vendor_dispute_deadline && (
                        <div className="w-full text-[11px] font-bold text-muted mt-1">
                          可提出爭議期限：{new Date(item.vendor_dispute_deadline).toLocaleString('zh-TW')}
                        </div>
                      )}
                    </>
                  )}

                  {item.status === 'disputed' && (
                    <span className="text-[11px] sm:text-xs font-bold text-brand bg-brand-soft rounded-xl px-4 py-2 sm:py-3 w-full sm:w-auto text-center">
                      等待平台判定
                    </span>
                  )}

                  {item.status === 'refunded' && (
                    <span className="text-[11px] sm:text-xs font-bold text-green-700 bg-green-50 rounded-xl px-4 py-2 sm:py-3 w-full sm:w-auto text-center">
                      退款完成
                    </span>
                  )}
                </div>
              </div>
            </div>
          ))}
        </div>
      )}

      {rejectModalOpen && rejectTarget && (
        <div className="fixed inset-0 z-[160] flex items-center justify-center p-2 sm:p-4">
          <div
            className="absolute inset-0 bg-ink/50 backdrop-blur-sm"
            onClick={closeRejectModal}
          />

          <div className="relative w-full max-w-lg rounded-[1.5rem] sm:rounded-[2rem] border border-edge bg-white p-5 sm:p-7 shadow-2xl">
            <div className="flex items-start justify-between gap-4">
              <div>
                <h3 className="text-lg sm:text-xl font-display font-black text-ink">
                  提出退貨拒絕
                </h3>
                <p className="mt-1.5 sm:mt-2 text-[11px] sm:text-sm leading-relaxed text-muted">
                  請提供具體拒絕依據。拒絕後，消費者仍可提出爭議並交由平台審核。
                </p>
              </div>

              <button
                type="button"
                onClick={closeRejectModal}
                disabled={Boolean(actingId)}
                className="shrink-0 rounded-full p-2 text-muted hover:bg-cream hover:text-ink -mr-2 sm:mr-0"
              >
                <X size={18} />
              </button>
            </div>

            <div className="mt-4 sm:mt-5 rounded-xl bg-mist px-3 sm:px-4 py-2.5 sm:py-3 text-[10px] sm:text-xs font-mono font-bold text-muted break-all">
              訂單 {rejectTarget.order_id}
            </div>

            <label className="mt-4 sm:mt-6 block text-xs sm:text-sm font-bold text-ink">
              拒絕原因
              <span className="ml-1 text-brand">*</span>
            </label>

            <select
              value={rejectReason}
              onChange={event => setRejectReason(event.target.value)}
              className="mt-1.5 sm:mt-2 w-full rounded-xl border border-edge bg-mist px-3 sm:px-4 py-2.5 sm:py-3 text-xs sm:text-sm font-bold text-ink outline-none focus:border-brand"
            >
              <option value="">請選擇拒絕原因</option>
              {VENDOR_REJECT_REASON_OPTIONS.map(item => (
                <option key={item.value} value={item.value}>
                  {item.label}
                </option>
              ))}
            </select>

            <label className="mt-4 sm:mt-5 block text-xs sm:text-sm font-bold text-ink">
              補充說明
              {rejectReason === 'other' && (
                <span className="ml-1 text-brand">*</span>
              )}
            </label>

            <textarea
              value={rejectDescription}
              onChange={event => setRejectDescription(event.target.value)}
              rows={4}
              placeholder="請說明拒絕退貨的具體原因或商品狀況..."
              className="mt-1.5 sm:mt-2 w-full resize-none rounded-xl border border-edge bg-mist px-3 sm:px-4 py-2.5 sm:py-3 text-xs sm:text-sm outline-none focus:border-brand"
            />

            <div className="mt-3 flex items-start gap-2 rounded-xl bg-[#FFF8E7] px-3 sm:px-4 py-2.5 sm:py-3 text-[10px] sm:text-xs leading-relaxed text-[#9A6700]">
              <AlertTriangle size={15} className="mt-0.5 shrink-0" />
              廠商不應任意拒絕符合退貨資格的申請；此處的理由將保留供消費者與平台後續爭議審核。
            </div>

            <div className="mt-5 sm:mt-6 flex flex-col sm:flex-row gap-2 sm:gap-3">
              <Button
                variant="outline"
                disabled={Boolean(actingId)}
                onClick={closeRejectModal}
                className="flex-1 order-2 sm:order-1"
              >
                取消
              </Button>

              <Button
                variant="danger"
                disabled={
                  Boolean(actingId) ||
                  !rejectReason ||
                  (rejectReason === 'other' && !rejectDescription.trim())
                }
                onClick={submitRejectReturn}
                className="flex-[2] gap-2 order-1 sm:order-2"
              >
                {actingId === rejectTarget.return_id && (
                  <Loader2 size={15} className="animate-spin" />
                )}
                確認提出拒絕
              </Button>
            </div>
          </div>
        </div>
      )}

      {disputeModalOpen && disputeTarget && (
        <div className="fixed inset-0 z-[160] flex items-center justify-center p-4 overflow-y-auto py-8">
          <div
            className="absolute inset-0 bg-ink/50 backdrop-blur-sm"
            onClick={closeDisputeModal}
          />

          <div className="relative w-full max-w-lg rounded-[2rem] border border-edge bg-white p-7 shadow-2xl">
            <h3 className="text-lg font-bold text-ink mb-1">提出退貨爭議</h3>
            <p className="text-xs font-bold text-muted mb-4">
              請說明收到的退回商品有什麼問題，並附上照片佐證，交由平台判定。
            </p>

            {disputeTarget.packing_proof_urls?.length > 0 && (
              <div className="mb-5">
                <div className="text-xs font-bold text-muted mb-2">消費者提供的打包證明</div>
                <div className="flex flex-wrap gap-2">
                  {disputeTarget.packing_proof_urls.map((url) => (
                    <a key={url} href={url} target="_blank" rel="noopener noreferrer">
                      <img src={url} alt="消費者打包證明" className="h-16 w-16 rounded-xl border border-edge object-cover" />
                    </a>
                  ))}
                </div>
              </div>
            )}

            <label className="block text-sm font-bold text-ink mb-2">商品問題說明</label>
            <textarea
              rows={4}
              value={disputeDescription}
              onChange={(e) => setDisputeDescription(e.target.value)}
              placeholder="請描述收到的商品有什麼問題（例如：外觀損壞、缺配件、非原商品等）"
              className="w-full resize-none bg-mist border border-edge rounded-xl px-4 py-3 text-sm text-ink placeholder:text-muted/60 outline-none focus:ring-4 focus:ring-brand/10 focus:border-brand transition-all mb-4"
            />

            <label className="block text-sm font-bold text-ink mb-2">
              佐證照片（1~5 張，必填）
            </label>
            <div className="flex flex-wrap gap-3 mb-6">
              {disputePhotoUrls.map((url) => (
                <div key={url} className="relative h-20 w-20 overflow-hidden rounded-xl border border-edge">
                  <img src={url} alt="爭議佐證" className="h-full w-full object-cover" />
                  <button
                    type="button"
                    onClick={() => removeDisputePhotoUrl(url)}
                    className="absolute right-1 top-1 flex h-5 w-5 items-center justify-center rounded-full bg-ink/70 text-xs text-white"
                  >
                    ×
                  </button>
                </div>
              ))}

              {disputePhotoUrls.length < 5 && (
                <label className="flex h-20 w-20 cursor-pointer items-center justify-center rounded-xl border-2 border-dashed border-edge text-xs font-bold text-muted hover:border-brand hover:text-brand">
                  {disputePhotoUploading ? "上傳中..." : "＋ 新增"}
                  <input
                    type="file"
                    accept="image/*"
                    multiple
                    className="hidden"
                    disabled={disputePhotoUploading}
                    onChange={(e) => {
                      if (e.target.files?.length) {
                        handleDisputePhotoFiles(e.target.files)
                      }
                      e.target.value = ''
                    }}
                  />
                </label>
              )}
            </div>

            <div className="flex gap-3">
              <Button
                variant="outline"
                onClick={closeDisputeModal}
                disabled={disputeSubmitting}
                className="flex-1"
              >
                取消
              </Button>
              <Button
                variant="brand"
                onClick={submitDispute}
                disabled={disputeSubmitting || disputePhotoUploading}
                className="flex-[2]"
              >
                {disputeSubmitting ? '送出中...' : '提出爭議'}
              </Button>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}

export default function Orders() {
  const { toast } = useToast()
  const confirm = useConfirm()

  const vendorId = localStorage.getItem('vendor_id')

  const [orders, setOrders] = useState([])
  // 頁面上方分頁：訂單 / 退貨退款（退貨不再固定擋在訂單列表上面）
  const [pageTab, setPageTab] = useState('orders')
  const [pendingReturnCount, setPendingReturnCount] = useState(0)
  const [filter, setFilter] = useState('all')
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')

  const [selectedOrder, setSelectedOrder] = useState(null)
  const [detailLoading, setDetailLoading] = useState(false)
  const [shippingUpdating, setShippingUpdating] = useState(false)
  const [cancelRespondingId, setCancelRespondingId] = useState(null)
  const [logisticsCreating, setLogisticsCreating] = useState(false)
  const [logisticsQuerying, setLogisticsQuerying] = useState(false)
  const [shipmentSaving, setShipmentSaving] = useState(false)

  // 下單日期篩選（空字串 = 不限）
  const [startDate, setStartDate] = useState('')
  const [endDate, setEndDate] = useState('')
  const [exporting, setExporting] = useState(false)

  const [chatOrder, setChatOrder] =
    useState(null)

  // 各訂單消費者傳來、廠商還沒讀的訊息數（聊天按鈕上的紅點）
  const [chatUnreadByOrder, setChatUnreadByOrder] = useState({})

  const refreshChatUnread = async () => {
    if (!vendorId) return
    try {
      const response = await getVendorOrderChatList(vendorId)
      const next = {}
      for (const room of response.data?.rooms || []) {
        if (room.unread_count > 0) next[String(room.order_id)] = room.unread_count
      }
      setChatUnreadByOrder(next)
    } catch {
      // 紅點只是提示，讀不到就等下一輪
    }
  }

  useEffect(() => {
    refreshChatUnread()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [vendorId])

  usePolling(refreshChatUnread, UNREAD_POLL_INTERVAL_MS, Boolean(vendorId))

  const [selectedOrderIds, setSelectedOrderIds] = useState([])
  const [bulkStatus, setBulkStatus] = useState('preparing')
  const [bulkUpdating, setBulkUpdating] = useState(false)

  useEffect(() => {
    async function loadOrders() {
      if (!vendorId) {
        setError('尚未登入廠商帳號')
        setLoading(false)
        return
      }

      try {
        setLoading(true)
        setError('')

        const response = await getVendorOrders(vendorId)

        if (response.data?.success === false) {
          throw new Error(response.data.err || '訂單載入失敗')
        }

        const orderData = response.data?.orders || []

        setOrders(
          orderData.map(order => ({
            orderId: order.order_id,
            userId: order.user_id,
            guestId: order.guest_id,
            promotionCode: order.promotion_code || '',
            totalAmount: Number(order.total_amount || 0),
            // 廠商端顯示與加總一律用自家商品小計（舊後端沒有這個欄位時退回 total_amount）
            vendorAmount: Number(order.vendor_amount ?? order.total_amount ?? 0),
            isMultiVendor: Boolean(order.is_multi_vendor),
            orderStatus: order.order_status,
            cancelReason: order.cancel_reason,
            paymentStatus: order.payment_status,
            shippingStatus: order.shipping_status,
            invoiceNumber: order.invoice_number || '',
            shippingCarrier: order.shipping_carrier || '',
            trackingNumber: order.tracking_number || '',
            shippedAt: order.shipped_at || null,
            ecpayLogisticsId: order.ecpay_logistics_id || '',
            hasAddress: Boolean(order.has_address),
            hasShippingInfo: Boolean(order.has_shipping_info),
            logisticsType: order.logistics_type || '',
            logisticsSubType: order.logistics_sub_type || '',
            storeName: order.store_name || '',
            shipmentStatus: order.shipment_status || '',
            createdAt: order.created_at,
            items: (order.items || []).map(item => ({
              orderItemId: item.order_item_id,
              productId: item.product_id,
              productName: item.product_name,
              isBundle: Boolean(item.is_bundle),
              bundleItems: (item.bundle_items || []).map(component => ({
                productId: component.product_id,
                productName: component.product_name,
                quantity: Number(component.quantity || 0)
              })),
              quantity: Number(item.quantity || 0),
              unitPrice: Number(item.unit_price || 0),
              subtotal: Number(item.subtotal || 0),
              applyStatus: item.apply_status
            }))
          }))
        )
      } catch (error) {
        console.error('訂單載入失敗：', error)
        setError(
          getErrorMessage(error, '訂單載入失敗')
        )
      } finally {
        setLoading(false)
      }
    }

    loadOrders()
  }, [vendorId])

  useEffect(() => {
    setSelectedOrderIds([])
  }, [filter, startDate, endDate])

  const filteredOrders = useMemo(() => {
    const base = orders.filter(order => {
      if (filter !== 'all' && order.shippingStatus !== filter) return false

      if (startDate || endDate) {
        if (!order.createdAt) return false
        // 用瀏覽器本地日期比對（台灣時間），跟日期輸入框一致
        const day = toDateInputValue(new Date(order.createdAt))
        if (startDate && day < startDate) return false
        if (endDate && day > endDate) return false
      }

      return true
    })

    return [...base].sort(
      (a, b) => new Date(b.createdAt) - new Date(a.createdAt)
    )
  }, [orders, filter, startDate, endDate])

  const totalAmount = useMemo(
    () =>
      filteredOrders.reduce(
        (sum, order) => sum + Number(order.vendorAmount || 0),
        0
      ),
    [filteredOrders]
  )

  // 匯出範圍：沒選日期時，從最早一筆訂單到今天（後端上限 366 天，超過就只匯最近 366 天）
  function resolveExportRange() {
    const today = toDateInputValue(new Date())
    const end = endDate || today

    let start = startDate
    if (!start) {
      const earliest = orders.reduce((min, order) => {
        if (!order.createdAt) return min
        const day = toDateInputValue(new Date(order.createdAt))
        return !min || day < min ? day : min
      }, '')
      start = earliest || end
    }

    const endTime = new Date(`${end}T00:00:00`).getTime()
    const startTime = new Date(`${start}T00:00:00`).getTime()
    const spanDays = Math.round((endTime - startTime) / 86400000) + 1

    let clipped = false
    if (spanDays > EXPORT_MAX_DAYS) {
      const limited = new Date(endTime - (EXPORT_MAX_DAYS - 1) * 86400000)
      start = toDateInputValue(limited)
      clipped = true
    }

    return { start, end, clipped }
  }

  async function handleExportCsv() {
    if (startDate && endDate && startDate > endDate) {
      toast.error('開始日期不能晚於結束日期')
      return
    }

    const { start, end, clipped } = resolveExportRange()

    try {
      setExporting(true)
      await downloadVendorReportCsv(vendorId, 'orders', {
        startDate: start,
        endDate: end,
        shippingStatus: filter === 'all' ? '' : filter
      })
      toast.success(
        clipped
          ? `已匯出 ${start} ～ ${end} 的訂單（單次最多 ${EXPORT_MAX_DAYS} 天）`
          : '訂單 CSV 已下載'
      )
    } catch (error) {
      toast.error(getErrorMessage(error, 'CSV 匯出失敗'))
    } finally {
      setExporting(false)
    }
  }

  async function handleOpenOrder(order) {
    try {
      setSelectedOrder(order)
      setDetailLoading(true)
      setError('')

      const response = await getVendorOrderDetail(vendorId, order.orderId)

      if (response.data?.success === false) {
        throw new Error(response.data.err || '訂單詳細資料載入失敗')
      }

      const detail = response.data.order

      setSelectedOrder({
        orderId: detail.order_id,
        userId: detail.user_id,
        guestId: detail.guest_id,
        promotionCode: detail.promotion_code || '',
        totalAmount: Number(detail.total_amount || 0),
        vendorAmount: Number(detail.vendor_amount ?? detail.total_amount ?? 0),
        isMultiVendor: Boolean(detail.is_multi_vendor),
        orderStatus: detail.order_status,
        cancelReason: detail.cancel_reason,
        paymentStatus: detail.payment_status,
        shippingStatus: detail.shipping_status,
        invoiceNumber: detail.invoice_number || '',
        shippingCarrier: detail.shipping_carrier || '',
        trackingNumber: detail.tracking_number || '',
        shippedAt: detail.shipped_at || null,
        deliveredAt: detail.delivered_at || null,
        addressId: detail.address_id,
        shippingInfo: detail.shipping_info
          ? {
              recipientName: detail.shipping_info.recipient_name || '',
              recipientPhone: detail.shipping_info.recipient_phone || '',
              address: detail.shipping_info.address
                ? {
                    city: detail.shipping_info.address.city || '',
                    district: detail.shipping_info.address.district || '',
                    detailAddress:
                      detail.shipping_info.address.detail_address || '',
                    postalCode: detail.shipping_info.address.postal_code || ''
                  }
                : null
            }
          : null,
        shipment: detail.shipment
          ? {
              shipmentId: detail.shipment.shipment_id,
              provider: detail.shipment.provider || '',
              logisticsType: detail.shipment.logistics_type || '',
              logisticsSubType: detail.shipment.logistics_sub_type || '',
              storeId: detail.shipment.store_id || '',
              storeName: detail.shipment.store_name || '',
              storeAddress: detail.shipment.store_address || '',
              merchantTradeNo: detail.shipment.merchant_trade_no || '',
              ecpayLogisticsId: detail.shipment.ecpay_logistics_id || '',
              cvsPaymentNo: detail.shipment.cvs_payment_no || '',
              cvsValidationNo: detail.shipment.cvs_validation_no || '',
              bookingNote: detail.shipment.booking_note || '',
              shippingStatus: detail.shipment.shipping_status || ''
            }
          : null,
        createdAt: detail.created_at,
        items: (detail.items || []).map(item => ({
          orderItemId: item.order_item_id,
          productId: item.product_id,
          productName: item.product_name,
          isBundle: Boolean(item.is_bundle),
          bundleItems: (item.bundle_items || []).map(component => ({
            productId: component.product_id,
            productName: component.product_name,
            quantity: Number(component.quantity || 0)
          })),
          quantity: Number(item.quantity || 0),
          unitPrice: Number(item.unit_price || 0),
          subtotal: Number(item.subtotal || 0),
          applyStatus: item.apply_status
        })),
        payment: detail.payment
          ? {
              paymentId: detail.payment.payment_id,
              paymentMethod: detail.payment.payment_method,
              paymentStatus: detail.payment.payment_status,
              transactionId: detail.payment.transaction_id,
              promotionCode: detail.payment.promotion_code
            }
          : null
      })
    } catch (error) {
      setError(
        getErrorMessage(error, '訂單詳細資料載入失敗')
      )
      setSelectedOrder(null)
    } finally {
      setDetailLoading(false)
    }
  }

  async function handleUpdateShipping(shippingStatus) {
    if (!selectedOrder) return

    const confirmed = await confirm({
      title: `將出貨狀態改為「${shippingLabels[shippingStatus]}」？`,
      confirmText: '確認更新'
    })

    if (!confirmed) return

    try {
      setShippingUpdating(true)

      const response = await updateVendorShipping({
        vendor_id: vendorId,
        order_id: selectedOrder.orderId,
        shipping_status: shippingStatus
      })

      if (response.data?.success === false) {
        throw new Error(response.data.err || '更新出貨狀態失敗')
      }

      const updatedStatus = response.data?.shipping_status || shippingStatus
      const updatedShippedAt = response.data?.shipped_at

      setOrders(previous =>
        previous.map(order =>
          order.orderId === selectedOrder.orderId
            ? {
                ...order,
                shippingStatus: updatedStatus,
                shippedAt: updatedShippedAt ?? order.shippedAt
              }
            : order
        )
      )

      setSelectedOrder(previous =>
        previous
          ? {
              ...previous,
              shippingStatus: updatedStatus,
              shippedAt: updatedShippedAt ?? previous.shippedAt,
              shipment: previous.shipment
                ? {
                    ...previous.shipment,
                    shippingStatus:
                      response.data?.shipment_status ||
                      previous.shipment.shippingStatus
                  }
                : previous.shipment
            }
          : previous
      )

      toast.success('出貨狀態已更新')
    } catch (error) {
      toast.error(
        getErrorMessage(error, '更新出貨狀態失敗')
      )
    } finally {
      setShippingUpdating(false)
    }
  }

  // 出貨回填：存物流商／物流單號；markShipped 時同時把狀態改成已出貨
  async function handleFillShipment({ shippingCarrier, trackingNumber, markShipped }) {
    if (!selectedOrder) return

    if (markShipped) {
      const confirmed = await confirm({
        title: '填入物流單號並標記為已出貨？',
        description: `物流單號：${shippingCarrier ? `${shippingCarrier} ` : ''}${trackingNumber}，買家會收到出貨通知。`,
        confirmText: '確認出貨'
      })
      if (!confirmed) return
    }

    try {
      setShipmentSaving(true)

      const response = await fillVendorShipment({
        vendorId,
        orderId: selectedOrder.orderId,
        shippingStatus: markShipped ? 'shipped' : undefined,
        shippingCarrier,
        trackingNumber
      })

      const data = response.data || {}

      if (data.success === false) {
        throw new Error(data.err || '出貨資料更新失敗')
      }

      const patch = {
        shippingStatus: data.shipping_status || selectedOrder.shippingStatus,
        shippingCarrier: data.shipping_carrier || '',
        trackingNumber: data.tracking_number || '',
        shippedAt: data.shipped_at || null
      }

      setOrders(previous =>
        previous.map(order =>
          order.orderId === selectedOrder.orderId
            ? { ...order, ...patch }
            : order
        )
      )

      setSelectedOrder(previous =>
        previous
          ? {
              ...previous,
              ...patch,
              shipment: previous.shipment && data.shipment_status
                ? { ...previous.shipment, shippingStatus: data.shipment_status }
                : previous.shipment
            }
          : previous
      )

      toast.success(markShipped ? '已回填物流單號並標記為已出貨' : '物流單號已儲存')
    } catch (error) {
      toast.error(getErrorMessage(error, '出貨資料更新失敗'))
    } finally {
      setShipmentSaving(false)
    }
  }

  async function handleUploadInvoice(
    invoiceNumber,
    orderId,
    vendorId,
    setUploading,
    setMsg
  ) {
    if (!invoiceNumber || !invoiceNumber.trim()) {
      setMsg('請輸入發票號碼')
      return
    }

    try {
      setUploading(true)
      setMsg('')

      const response = await uploadVendorInvoice({
        vendor_id: vendorId,
        order_id: orderId,
        invoice_number: invoiceNumber.trim()
      })

      if (response.data?.success === false) {
        throw new Error(response.data.err || '上傳發票號碼失敗')
      }

      setOrders(previous =>
        previous.map(order =>
          order.orderId === orderId
            ? { ...order, invoiceNumber: invoiceNumber.trim() }
            : order
        )
      )

      setSelectedOrder(previous =>
        previous
          ? { ...previous, invoiceNumber: invoiceNumber.trim() }
          : previous
      )

      toast.success('發票號碼已上傳，已通知消費者')
    } catch (error) {
      setMsg(
        getErrorMessage(error, '上傳發票號碼失敗')
      )
    } finally {
      setUploading(false)
    }
  }

  async function handleRespondCancelRequest(order, approve) {
    const confirmed = await confirm({
      title: approve ? '核准這筆訂單的取消申請？' : '拒絕這筆訂單的取消申請？',
      description: approve
        ? '核准後訂單將標記為已取消，商品庫存會加回去。'
        : '拒絕後訂單會退回備貨中，繼續原本的出貨流程。',
      confirmText: approve ? '核准取消' : '拒絕申請'
    })

    if (!confirmed) return

    try {
      setCancelRespondingId(order.orderId)

      const response = await respondVendorCancelRequest({
        vendor_id: vendorId,
        order_id: order.orderId,
        approve
      })

      if (response.data?.success === false) {
        throw new Error(response.data.err || '處理取消申請失敗')
      }

      const updatedOrderStatus = response.data?.order_status
      const updatedShippingStatus = response.data?.shipping_status

      setOrders(previous =>
        previous.map(o =>
          o.orderId === order.orderId
            ? {
                ...o,
                orderStatus: updatedOrderStatus,
                shippingStatus: updatedShippingStatus
              }
            : o
        )
      )

      toast.success(
        approve ? '已核准取消，訂單狀態更新為已取消' : '已拒絕取消申請'
      )
    } catch (error) {
      toast.error(
        getErrorMessage(error, '處理取消申請失敗')
      )
    } finally {
      setCancelRespondingId(null)
    }
  }

  async function handleCreateLogistics() {
    if (!selectedOrder) return

    const isHome = selectedOrder.shipment?.logisticsType === 'HOME'

    const confirmed = await confirm({
      title: isHome ? '建立黑貓宅配物流單？' : '建立 7-ELEVEN 物流單？',
      description: isHome
        ? '系統將使用廠商寄件資料與此訂單的收件地址，向綠界建立黑貓宅配物流單。'
        : '系統將使用此訂單的超商門市與收件資料，向綠界建立 7-ELEVEN C2C 物流單。',
      confirmText: '建立物流單'
    })

    if (!confirmed) return

    try {
      setLogisticsCreating(true)

      const response = await createVendorLogistics({
        vendor_id: vendorId,
        order_id: selectedOrder.orderId
      })

      if (response.data?.success === false) {
        throw new Error(response.data.err || '建立綠界物流單失敗')
      }

      const logisticsId = response.data?.ecpay_logistics_id || ''
      const merchantTradeNo = response.data?.merchant_trade_no || ''
      const shipmentStatus = response.data?.shipment_status || 'created'
      const bookingNote = response.data?.booking_note || ''

      setSelectedOrder(previous =>
        previous
          ? {
              ...previous,
              shipment: previous.shipment
                ? {
                    ...previous.shipment,
                    ecpayLogisticsId: logisticsId,
                    merchantTradeNo: merchantTradeNo,
                    bookingNote: bookingNote,
                    shippingStatus: shipmentStatus
                  }
                : previous.shipment
            }
          : previous
      )

      setOrders(previous =>
        previous.map(order =>
          order.orderId === selectedOrder.orderId
            ? { ...order, shipmentStatus: shipmentStatus }
            : order
        )
      )

      if (response.data?.already_created) {
        toast.info('此訂單已建立過綠界物流單')
      } else if (isHome) {
        toast.success(
          bookingNote
            ? `黑貓物流單建立成功，託運單號：${bookingNote}`
            : logisticsId
            ? `黑貓物流單建立成功，綠界物流編號：${logisticsId}`
            : '黑貓宅配物流單建立成功'
        )
      } else {
        toast.success(
          logisticsId
            ? `7-ELEVEN 物流單建立成功，物流編號：${logisticsId}`
            : '7-ELEVEN 物流單建立成功'
        )
      }
    } catch (error) {
      toast.error(
        getErrorMessage(error, '建立綠界物流單失敗')
      )
    } finally {
      setLogisticsCreating(false)
    }
  }

  async function handleQueryLogistics() {
    if (!selectedOrder) return

    try {
      setLogisticsQuerying(true)

      const response = await queryVendorLogistics({
        vendor_id: vendorId,
        order_id: selectedOrder.orderId
      })

      if (response.data?.success === false) {
        throw new Error(response.data.err || '查詢 7-ELEVEN 寄貨編號失敗')
      }

      const cvsPaymentNo = response.data?.cvs_payment_no || ''
      const cvsValidationNo = response.data?.cvs_validation_no || ''

      setSelectedOrder(previous =>
        previous
          ? {
              ...previous,
              shipment: previous.shipment
                ? {
                    ...previous.shipment,
                    cvsPaymentNo,
                    cvsValidationNo
                  }
                : previous.shipment
            }
          : previous
      )

      if (cvsPaymentNo && cvsValidationNo) {
        toast.success(`已取得交貨便代碼：${cvsPaymentNo}${cvsValidationNo}`)
      } else {
        toast.info(
          '物流單已查詢成功，但目前尚未取得完整的 7-ELEVEN 寄貨編號'
        )
      }
    } catch (error) {
      toast.error(
        getErrorMessage(error, '查詢 7-ELEVEN 寄貨編號失敗')
      )
    } finally {
      setLogisticsQuerying(false)
    }
  }

  function toggleSelectOrder(orderId) {
    setSelectedOrderIds(previous =>
      previous.includes(orderId)
        ? previous.filter(id => id !== orderId)
        : [...previous, orderId]
    )
  }

  function toggleSelectAll(event) {
    if (event.target.checked) {
      setSelectedOrderIds(filteredOrders.map(order => order.orderId))
    } else {
      setSelectedOrderIds([])
    }
  }

  async function handleBulkUpdateShipping() {
    if (selectedOrderIds.length === 0) return

    const confirmed = await confirm({
      title: `批次更新 ${selectedOrderIds.length} 筆訂單？`,
      description: `出貨狀態將改為「${shippingLabels[bulkStatus]}」。`,
      confirmText: '確認更新'
    })

    if (!confirmed) return

    try {
      setBulkUpdating(true)

      const results = await Promise.allSettled(
        selectedOrderIds.map(orderId =>
          updateVendorShipping({
            vendor_id: vendorId,
            order_id: orderId,
            shipping_status: bulkStatus
          })
        )
      )

      const succeededIds = []
      let failedCount = 0

      results.forEach((result, index) => {
        const orderId = selectedOrderIds[index]
        if (
          result.status === 'fulfilled' &&
          result.value?.data?.success !== false
        ) {
          succeededIds.push(orderId)
        } else {
          failedCount += 1
        }
      })

      setOrders(previous =>
        previous.map(order =>
          succeededIds.includes(order.orderId)
            ? { ...order, shippingStatus: bulkStatus }
            : order
        )
      )

      setSelectedOrderIds([])

      if (failedCount === 0) {
        toast.success(`已更新 ${succeededIds.length} 筆訂單的出貨狀態`)
      } else {
        toast.error(
          `已更新 ${succeededIds.length} 筆，${failedCount} 筆更新失敗，請個別確認`
        )
      }
    } finally {
      setBulkUpdating(false)
    }
  }

  if (loading) {
    return (
      <div className="py-24 text-center">
        <div className="inline-flex items-center gap-2 text-sm font-bold text-muted">
          <Loader2 size={18} className="animate-spin" />
          訂單載入中...
        </div>
      </div>
    )
  }

  return (
    <div className="space-y-6 sm:space-y-8 animate-in fade-in duration-300 p-4 sm:p-0">
      <div className="flex items-center gap-1 border-b border-edge">
        {[
          { key: 'orders', label: '訂單' },
          { key: 'returns', label: '退貨退款' },
        ].map(tab => (
          <button
            key={tab.key}
            type="button"
            onClick={() => setPageTab(tab.key)}
            className={cn(
              'relative inline-flex items-center gap-2 px-4 sm:px-5 py-3 text-sm sm:text-base font-bold transition-colors -mb-px border-b-2',
              pageTab === tab.key
                ? 'border-brand text-brand'
                : 'border-transparent text-muted hover:text-ink'
            )}
          >
            {tab.label}
            {tab.key === 'returns' && pendingReturnCount > 0 && (
              <span className="min-w-[20px] h-5 px-1.5 rounded-full bg-brand text-white text-[11px] font-bold inline-flex items-center justify-center">
                {pendingReturnCount}
              </span>
            )}
          </button>
        ))}
      </div>

      {/* 用 hidden 切換而不是卸載，這樣停在「訂單」分頁時退貨待處理數仍會更新 */}
      <div className={pageTab === 'returns' ? '' : 'hidden'}>
        <ReturnManagementPanel
          vendorId={vendorId}
          onPendingCountChange={setPendingReturnCount}
        />
      </div>

      {pageTab === 'orders' && pendingReturnCount > 0 && (
        <button
          type="button"
          onClick={() => setPageTab('returns')}
          className="w-full flex items-center justify-between gap-3 rounded-xl border border-brand/30 bg-brand-soft px-4 py-2.5 text-xs sm:text-sm font-bold text-brand hover:bg-brand-pale transition-colors"
        >
          <span>有 {pendingReturnCount} 筆退貨退款等待處理</span>
          <span className="inline-flex items-center gap-1">前往處理<ChevronRight size={14} /></span>
        </button>
      )}

      <div className={pageTab === 'orders' ? 'space-y-6 sm:space-y-8' : 'hidden'}>

      <div className="flex flex-col sm:flex-row items-start sm:items-center justify-between gap-3 sm:gap-4 w-full">
        {/* 手機版橫向滾動頁籤 */}
        <div className="flex gap-2 p-1 bg-edge/30 rounded-full w-full sm:w-auto overflow-x-auto scrollbar-hide shrink-0">
          {shippingFilters.map(status => (
            <button
              key={status}
              type="button"
              onClick={() => setFilter(status)}
              className={cn(
                'px-4 sm:px-5 py-2 rounded-full text-[13px] sm:text-sm font-bold whitespace-nowrap transition-all',
                filter === status
                  ? 'bg-brand text-white shadow-sm'
                  : 'text-muted hover:text-ink'
              )}
            >
              {shippingLabels[status]}
            </button>
          ))}
        </div>

        <div className="bg-white border border-edge px-4 sm:px-6 py-2 sm:py-2.5 rounded-full shadow-sm text-xs sm:text-sm font-bold text-muted flex items-center justify-center gap-2 w-full sm:w-auto">
          共 <span className="text-ink">{filteredOrders.length}</span> 筆訂單
          <span className="w-1 h-1 bg-edge rounded-full mx-1 sm:mx-2" />
          本店商品{' '}
          <span className="text-brand text-base sm:text-lg tracking-tight ml-1">
            {formatCurrency(totalAmount)}
          </span>
        </div>
      </div>

      <div className="flex flex-col sm:flex-row items-stretch sm:items-center gap-2 sm:gap-3 w-full">
        <span className="text-xs sm:text-sm font-bold text-muted shrink-0">
          下單日期
        </span>
        <div className="flex items-center gap-2 flex-1 sm:flex-none">
          <input
            type="date"
            value={startDate}
            max={endDate || undefined}
            onChange={event => setStartDate(event.target.value)}
            className="flex-1 sm:flex-none bg-white border border-edge rounded-xl px-3 py-2 text-xs sm:text-sm font-bold text-ink outline-none focus:border-brand"
          />
          <span className="text-muted text-xs">～</span>
          <input
            type="date"
            value={endDate}
            min={startDate || undefined}
            onChange={event => setEndDate(event.target.value)}
            className="flex-1 sm:flex-none bg-white border border-edge rounded-xl px-3 py-2 text-xs sm:text-sm font-bold text-ink outline-none focus:border-brand"
          />
        </div>

        {(startDate || endDate) && (
          <button
            type="button"
            onClick={() => {
              setStartDate('')
              setEndDate('')
            }}
            className="text-xs font-bold text-muted hover:text-ink"
          >
            清除日期
          </button>
        )}

        <Button
          variant="outline"
          disabled={exporting || orders.length === 0}
          onClick={handleExportCsv}
          className="gap-2 sm:ml-auto"
          title="依目前的出貨狀態頁籤與日期區間匯出（每個商品一列）"
        >
          {exporting ? (
            <Loader2 size={15} className="animate-spin" />
          ) : (
            <Download size={15} />
          )}
          匯出 CSV
        </Button>
      </div>

      {selectedOrderIds.length > 0 && (
        <div className="flex flex-col sm:flex-row items-start sm:items-center gap-3 flex-wrap bg-brand-soft border border-brand/20 rounded-2xl px-4 sm:px-6 py-3 sm:py-4 w-full">
          <span className="text-sm font-bold text-brand shrink-0">
            已選取 {selectedOrderIds.length} 筆訂單
          </span>

          <select
            value={bulkStatus}
            onChange={e => setBulkStatus(e.target.value)}
            className="bg-white border border-edge rounded-xl px-4 py-2 text-sm font-bold text-ink outline-none focus:border-brand w-full sm:w-auto"
          >
            {shippingFilters
              .filter(status => status !== 'all')
              .map(status => (
                <option key={status} value={status}>
                  批次改為「{shippingLabels[status]}」
                </option>
              ))}
          </select>

          <Button
            variant="brand"
            disabled={bulkUpdating}
            onClick={handleBulkUpdateShipping}
            className="gap-2 w-full sm:w-auto"
          >
            {bulkUpdating && <Loader2 size={15} className="animate-spin" />}
            套用
          </Button>

          {bulkStatus === 'shipped' && (
            <span className="text-[11px] font-bold text-brand w-full sm:w-auto">
              還沒有物流單號的訂單會更新失敗，請先個別回填單號
            </span>
          )}

          <button
            type="button"
            onClick={() => setSelectedOrderIds([])}
            className="text-xs font-bold text-muted hover:text-ink sm:ml-auto w-full sm:w-auto text-center mt-2 sm:mt-0"
          >
            取消選取
          </button>
        </div>
      )}

      {error && (
        <div className="bg-red-50 border border-red-200 rounded-2xl px-5 py-4 text-sm font-bold text-red-600">
          {error}
        </div>
      )}

      <div className="bg-white rounded-[1.5rem] sm:rounded-[2rem] border border-edge shadow-sm overflow-hidden w-full">
        {/* 手機版橫向滾動 Table */}
        <div className="overflow-x-auto w-full">
          <table className="w-full text-left border-collapse min-w-[1000px]">
            <thead>
              <tr className="bg-mist border-b border-edge">
                <th className="p-4 sm:p-5 pl-5 sm:pl-6 w-10">
                  <input
                    type="checkbox"
                    onChange={toggleSelectAll}
                    checked={
                      filteredOrders.length > 0 &&
                      selectedOrderIds.length === filteredOrders.length
                    }
                    className="w-4 h-4 rounded border-edge text-brand focus:ring-brand cursor-pointer accent-brand"
                  />
                </th>
                {[
                  '訂單編號',
                  '顧客',
                  '優惠碼',
                  '商品',
                  '本店金額',
                  '付款狀態',
                  '出貨狀態',
                  '日期',
                  ''
                ].map((header, index) => (
                  <th
                    key={`${header}-${index}`}
                    className="p-4 sm:p-5 text-[11px] sm:text-xs font-bold text-muted tracking-widest whitespace-nowrap"
                  >
                    {header}
                  </th>
                ))}
              </tr>
            </thead>

            <tbody className="divide-y divide-edge">
              {filteredOrders.length > 0 ? (
                filteredOrders.map(order => {
                  const productSummary = order.items
                    .map(item => (item.isBundle ? `［組合］${item.productName}` : item.productName))
                    .join('、')

                  return (
                    <tr
                      key={order.orderId}
                      onClick={() => handleOpenOrder(order)}
                      className="hover:bg-mist transition-colors cursor-pointer group"
                    >
                      <td
                        className="p-4 sm:p-5 pl-5 sm:pl-6"
                        onClick={e => e.stopPropagation()}
                      >
                        <input
                          type="checkbox"
                          checked={selectedOrderIds.includes(order.orderId)}
                          onChange={() => toggleSelectOrder(order.orderId)}
                          className="w-4 h-4 rounded border-edge text-brand focus:ring-brand cursor-pointer accent-brand"
                        />
                      </td>

                      <td className="p-4 sm:p-5 text-xs sm:text-sm font-mono font-medium text-muted">
                        {order.orderId}
                      </td>

                      <td className="p-4 sm:p-5 text-xs sm:text-sm">
                        {order.userId ? (
                          <div>
                            <div className="font-bold text-ink">會員</div>
                            <div className="text-[10px] text-muted font-mono mt-1">
                              {order.userId}
                            </div>
                          </div>
                        ) : order.guestId ? (
                          <div>
                            <div className="font-bold text-ink">訪客</div>
                            <div className="text-[10px] text-muted font-mono mt-1">
                              {order.guestId}
                            </div>
                          </div>
                        ) : (
                          <span className="font-medium text-muted bg-cream px-2 py-1 rounded-md text-[11px] sm:text-xs whitespace-nowrap">
                            一般顧客
                          </span>
                        )}
                      </td>

                      <td className="p-4 sm:p-5">
                        {order.promotionCode ? (
                          <span className="text-[11px] sm:text-xs font-mono font-bold text-brand bg-brand-soft px-2.5 sm:px-3 py-1 sm:py-1.5 rounded-lg whitespace-nowrap">
                            {order.promotionCode}
                          </span>
                        ) : (
                          <span className="text-[11px] sm:text-xs font-medium text-muted">
                            無
                          </span>
                        )}
                      </td>

                      <td className="p-4 sm:p-5 text-xs sm:text-sm font-medium text-muted max-w-[200px] sm:max-w-[220px]">
                        <div className="line-clamp-2">
                          {productSummary || '—'}
                        </div>
                        {order.items.length > 1 && (
                          <div className="text-[10px] font-bold text-brand mt-1">
                            共{order.items.length}項商品
                          </div>
                        )}
                      </td>

                      <td className="p-4 sm:p-5 text-xs sm:text-sm font-black text-ink whitespace-nowrap">
                        {formatCurrency(order.vendorAmount)}
                        {order.isMultiVendor && (
                          <div
                            className="text-[10px] font-bold text-muted mt-1"
                            title="這張訂單還有其他賣家的商品，這裡只算您的商品"
                          >
                            含其他賣家商品
                          </div>
                        )}
                      </td>

                      <td className="p-4 sm:p-5">
                        <PaymentBadge status={order.paymentStatus} />
                      </td>

                      <td className="p-4 sm:p-5">
                        <div className="flex items-center gap-2">
                          <ShippingBadge status={order.shippingStatus} />
                          {!order.hasShippingInfo &&
                            order.shippingStatus !== 'cancelled' && (
                              <span title="尚無配送資訊">
                                <AlertTriangle
                                  size={14}
                                  className="text-brand shrink-0"
                                />
                              </span>
                            )}
                        </div>

                        {order.trackingNumber && (
                          <div
                            className="text-[10px] font-mono font-bold text-muted mt-1.5 max-w-[180px] truncate"
                            title={`${order.shippingCarrier || ''} ${order.trackingNumber}`}
                          >
                            {order.shippingCarrier ? `${order.shippingCarrier}・` : ''}
                            {order.trackingNumber}
                          </div>
                        )}

                        {order.orderStatus === 'cancel_requested' && (
                          <div
                            className="mt-2 flex flex-col items-start gap-1.5"
                            onClick={e => e.stopPropagation()}
                          >
                            <span className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-[10px] sm:text-xs font-bold bg-amber-50 text-amber-700 whitespace-nowrap">
                              買家申請取消訂單
                            </span>
                            {order.cancelReason && (
                              <span className="text-[10px] sm:text-[11px] text-muted max-w-[150px] sm:max-w-[200px] leading-snug truncate">
                                取消原因：{order.cancelReason}
                              </span>
                            )}
                            <div className="flex flex-nowrap items-center gap-1.5 mt-1">
                              <Button
                                variant="outline"
                                className="px-2.5 py-1 text-[10px] sm:text-[11px] whitespace-nowrap"
                                disabled={
                                  cancelRespondingId === order.orderId
                                }
                                onClick={() =>
                                  handleRespondCancelRequest(order, true)
                                }
                              >
                                核准
                              </Button>
                              <Button
                                variant="danger"
                                className="px-2.5 py-1 text-[10px] sm:text-[11px] whitespace-nowrap"
                                disabled={
                                  cancelRespondingId === order.orderId
                                }
                                onClick={() =>
                                  handleRespondCancelRequest(order, false)
                                }
                              >
                                拒絕
                              </Button>
                            </div>
                          </div>
                        )}
                      </td>

                      <td className="p-4 sm:p-5 text-[11px] sm:text-sm font-medium text-muted whitespace-nowrap">
                        {order.createdAt
                          ? new Date(order.createdAt).toLocaleDateString('zh-TW')
                          : '—'}
                      </td>

                      <td className="p-4 sm:p-5">
                        <div className="flex items-center gap-2">
                          <button
                            type="button"
                            title={chatUnreadByOrder[String(order.orderId)] ? '買家傳來新訊息' : '聯絡買家'}
                            onClick={event => {
                              event.stopPropagation()
                              setChatOrder(order)
                            }}
                            className={cn(
                              'relative p-2 rounded-full transition-colors hover:bg-brand-soft hover:text-brand',
                              chatUnreadByOrder[String(order.orderId)] ? 'text-brand' : 'text-muted'
                            )}
                          >
                            <MessageCircle size={16} />
                            {chatUnreadByOrder[String(order.orderId)] > 0 && (
                              <span className="absolute top-1 right-1 w-2.5 h-2.5 rounded-full bg-brand ring-2 ring-white" />
                            )}
                          </button>

                          <ChevronRight
                            size={17}
                            className="text-muted group-hover:text-brand"
                          />
                        </div>
                      </td>
                    </tr>
                  )
                })
              ) : (
                <tr>
                  <td
                    colSpan={10}
                    className="py-20 text-center text-xs sm:text-sm font-bold text-muted"
                  >
                    目前沒有符合狀態的訂單記錄
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </div>
      </div>

      <OrderDetailModal
        open={Boolean(selectedOrder)}
        order={selectedOrder}
        loading={detailLoading}
        updating={shippingUpdating}
        logisticsCreating={logisticsCreating}
        logisticsQuerying={logisticsQuerying}
        onClose={() => setSelectedOrder(null)}
        onUpdateShipping={handleUpdateShipping}
        onCreateLogistics={handleCreateLogistics}
        onQueryLogistics={handleQueryLogistics}
        onUploadInvoice={handleUploadInvoice}
        onFillShipment={handleFillShipment}
        shipmentSaving={shipmentSaving}
        vendorId={vendorId}
      />

      <OrderChatModal
        open={Boolean(chatOrder)}
        orderId={chatOrder?.orderId}
        vendorId={vendorId}
        items={chatOrder?.items}
        totalAmount={chatOrder?.vendorAmount}
        onClose={() => {
          setChatOrder(null)
          refreshChatUnread()
        }}
      />
    </div>
  )
}