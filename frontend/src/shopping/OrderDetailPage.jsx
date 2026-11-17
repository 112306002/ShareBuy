import { API_BASE_URL } from '../config';
import React, { useState, useEffect } from "react";
import usePolling, { ORDER_SYNC_INTERVAL_MS } from "../usePolling";
import { Link } from "react-router-dom";
import {
  ArrowLeft,
  Headset,
  FileText,
  Box,
  Truck,
  Heart,
  Smartphone,
  MapPin,
  Store,
  Home,
  UserRound,
  Phone,
  RotateCcw,
  AlertTriangle,
  CheckCircle2,
} from "lucide-react";
import { formatApiError, getErrorMessage } from '../errorMessage';
import { useToast } from "../vendor/components/ui/Toast";
import { useConfirm } from "../vendor/components/ui/ConfirmDialog";

function formatNTD(amount) {
  const value = Number(amount);
  return `NT$${Number.isFinite(value) ? Math.round(value).toLocaleString("zh-TW") : "0"}`;
}

const isValidImageUrl = (url) =>
  typeof url === "string" && /^https?:\/\//.test(url);

function getDeliveryMethodLabel(shipment) {
  if (!shipment) return "未建立物流資料";

  if (shipment.logistics_type === "CVS") {
    if (shipment.logistics_sub_type === "UNIMARTC2C") {
      return "7-ELEVEN 超商取貨";
    }
    return "超商取貨";
  }

  if (shipment.logistics_type === "HOME") {
    return "宅配";
  }

  return shipment.logistics_type || "未設定";
}


function getFullRecipientAddress(recipient) {
  if (!recipient) return "未提供";

  const parts = [
    recipient.city,
    recipient.district,
    recipient.detail_address,
  ]
    .map((value) => String(value || "").trim())
    .filter(Boolean);

  return parts.length > 0 ? parts.join("") : "未提供";
}


const RETURN_REASON_OPTIONS = [
  { value: "defective", label: "商品瑕疵" },
  { value: "mismatched", label: "商品與描述不符" },
  { value: "wrong_size", label: "尺寸不合" },
  { value: "no_longer_needed", label: "不符合需求" },
  { value: "other", label: "其他" },
];

const RETURN_STATUS_LABELS = {
  requested: "退貨申請處理中",
  approved: "退貨已核准，請寄回商品",
  rejected: "退貨不予退款",
  disputed: "平台處理中",
  returning: "商品寄回中",
  received: "已收到退貨，等待平台退款",
  refunding: "平台退款處理中",
  refunded: "退款完成",
  cancelled: "退貨申請已取消",
};

// 退貨怎麼寄回：依原訂單運送方式由平台自動安排
function ReturnShippingGuide({ item }) {
  if (!["approved", "returning"].includes(item.status)) return null;
  if (item.return_logistics_error) {
    return (
      <div className="mt-2 rounded-lg bg-brand-soft px-3 py-2 text-[11px] md:text-xs font-bold text-brand">
        退貨寄件遇到問題，平台客服會與您聯繫安排寄回。
      </div>
    );
  }
  if (item.return_method === "cvs") {
    return (
      <div className="mt-2 rounded-lg bg-white border border-edge px-3 py-2 text-[11px] md:text-xs text-ink space-y-0.5">
        <div className="font-bold">請到任一間 7-ELEVEN 用 ibon 寄出（交貨便）</div>
        <div>寄貨編號：<span className="font-mono font-bold">{item.ecpay_return_order_no || "—"}</span></div>
        {item.return_cvs_validation_no && (
          <div>驗證碼：<span className="font-mono font-bold">{item.return_cvs_validation_no}</span></div>
        )}
        <div className="text-muted">在 ibon 選「寄件」→「交貨便」輸入以上號碼，印出單據後連同包裹交給櫃台，不需付運費。</div>
        {item.return_ship_deadline && (
          <div className="text-muted">請在 {new Date(item.return_ship_deadline).toLocaleDateString("zh-TW")} 前寄出</div>
        )}
      </div>
    );
  }
  return (
    <div className="mt-2 rounded-lg bg-white border border-edge px-3 py-2 text-[11px] md:text-xs text-ink">
      <div className="font-bold">黑貓宅急便會到府收件</div>
      <div className="text-muted">請把商品與配件包裝好，黑貓會依原收件地址聯繫您取件，不需另外付運費。</div>
    </div>
  );
}

export default function OrderDetailPage({ onBack, orderId }) {
  const { toast } = useToast();
  const confirm = useConfirm();
  const [orderData, setOrderData] = useState(null);
  const [loading, setLoading] = useState(true);
  const [returnRequests, setReturnRequests] = useState([]);
  const [returnLoading, setReturnLoading] = useState(false);
  const [returnSubmitting, setReturnSubmitting] = useState(false);
  const [showReturnModal, setShowReturnModal] = useState(false);
  const [returnReason, setReturnReason] = useState("defective");
  const [returnDescription, setReturnDescription] = useState("");
  const [returnItemId, setReturnItemId] = useState("");
  const [returnQuantity, setReturnQuantity] = useState(1);
  const [packingProofUrls, setPackingProofUrls] = useState([]);
  const [packingProofUploading, setPackingProofUploading] = useState(false);
  const [completingOrder, setCompletingOrder] = useState(false);
  const [cancelSubmitting, setCancelSubmitting] = useState(false);
  const [cancelError, setCancelError] = useState("");
  const [cancelModalOpen, setCancelModalOpen] = useState(false);
  const [cancelReason, setCancelReason] = useState("");

  const token = localStorage.getItem("token");

  // 背景同步也用這支（不顯示載入中），廠商出貨、綠界回報送達後不用重新整理
  const fetchOrder = async () => {
      if (!orderId) {
        setLoading(false);
        return;
      }
      try {
        const res = await fetch(
          `${API_BASE_URL}/api/consumer/order/view?Order_id=${orderId}`,
          {
            headers: {
              Authorization: `Bearer ${token}`,
            },
          }
        );

        const data = await res.json();

        if (Array.isArray(data) && data.length > 0) {
          const currentOrder = data[0];
          setOrderData(currentOrder);

        }
      } catch (err) {
        console.error("訂單詳情載入失敗", err);
      } finally {
        setLoading(false);
      }
    };

  useEffect(() => {
    fetchOrder();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [orderId, token]);

  usePolling(fetchOrder, ORDER_SYNC_INTERVAL_MS, Boolean(orderId));

  const userId = localStorage.getItem("userId");

  const fetchReturnRequests = async () => {
    if (!orderId || !userId) return;
    try {
      setReturnLoading(true);
      const res = await fetch(
        `${API_BASE_URL}/api/consumer/order/return/list?Order_id=${orderId}&User_id=${userId}`
      );
      const data = await res.json();
      if (Array.isArray(data)) {
        setReturnRequests(data);
      }
    } catch (err) {
      console.error("退貨退款資料載入失敗", err);
    } finally {
      setReturnLoading(false);
    }
  };

  useEffect(() => {
    fetchReturnRequests();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [orderId, userId]);

  const latestReturn = returnRequests[0] || null;
  const hasOpenReturn = latestReturn && !["rejected", "refunded", "cancelled"].includes(latestReturn.status);

  // 沒申請過、上一筆已取消，或上一筆是單一商品退款完成（其他商品還能退）時可以再申請；
  // 剩下能退的件數、整張能不能退由後端判斷
  const canCreateReturn =
    orderData?.shipping_status === "delivered" &&
    ["paid", "completed"].includes(orderData?.payment_status) &&
    orderData?.payment_status !== "refunded" &&
    !hasOpenReturn &&
    (!latestReturn || ["cancelled", "refunded"].includes(latestReturn.status));
  const canCancelReturn = latestReturn && ["requested", "approved"].includes(latestReturn.status);
  const [returnCancelling, setReturnCancelling] = useState(false);

  const handleCancelReturn = async () => {
    if (!latestReturn) return;
    if (!(await confirm({
      title: "確定要取消這筆退貨申請嗎？",
      description: "取消後商品不需要寄回，也不會退款。",
      confirmText: "取消退貨申請",
      cancelText: "先不要",
      danger: true,
    }))) return;
    setReturnCancelling(true);
    try {
      const res = await fetch(`${API_BASE_URL}/api/consumer/order/return/cancel`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ Return_id: latestReturn.return_id, User_id: userId }),
      });
      const data = await res.json();
      if (!res.ok || data.success === false) {
        toast.error(formatApiError(data.err) || "取消退貨申請失敗，請再試一次");
        return;
      }
      await fetchReturnRequests();
    } catch (err) {
      toast.error("取消退貨申請失敗，請再試一次");
    } finally {
      setReturnCancelling(false);
    }
  };

  const handleUploadPackingProofFiles = async (files) => {
    const remaining = 5 - packingProofUrls.length;
    const filesToUpload = Array.from(files).slice(0, remaining);
    if (filesToUpload.length === 0) return;

    setPackingProofUploading(true);
    try {
      const uploaded = [];
      for (const file of filesToUpload) {
        const formData = new FormData();
        formData.append("image", file);
        const res = await fetch(`${API_BASE_URL}/api/consumer/upload-image`, {
          method: "POST",
          body: formData,
        });
        const data = await res.json();
        if (data.success && data.image_url) {
          uploaded.push(data.image_url);
        }
      }
      setPackingProofUrls((prev) => [...prev, ...uploaded]);
    } catch (err) {
      toast.error("圖片上傳失敗，請再試一次");
    } finally {
      setPackingProofUploading(false);
    }
  };

  const handleRemovePackingProofUrl = (url) => {
    setPackingProofUrls((prev) => prev.filter((u) => u !== url));
  };

  const handleCreateReturn = async () => {
    if (!userId || !orderId || returnSubmitting) return;
    if (!returnItemId) {
      toast.error("請選擇要退貨的商品");
      return;
    }
    if (packingProofUrls.length === 0) {
      toast.error("請至少上傳一張打包證明照片");
      return;
    }
    try {
      setReturnSubmitting(true);
      const res = await fetch(`${API_BASE_URL}/api/consumer/order/return/create`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          Order_id: orderId,
          User_id: userId,
          reason: returnReason,
          description: returnDescription.trim(),
          Order_item_id: returnItemId,
          quantity: returnQuantity,
        }),
      });
      const data = await res.json();
      if (!res.ok || data.success === false) {
        throw new Error(data.err || "申請退貨退款失敗");
      }

      // 申請成功後，馬上把已經上傳好的打包證明照片綁定到這筆退貨申請
      await fetch(`${API_BASE_URL}/api/consumer/order/return/uploadPackingProof`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          Return_id: data.return_id,
          User_id: userId,
          photo_urls: packingProofUrls,
        }),
      });

      setShowReturnModal(false);
      setReturnDescription("");
      setReturnItemId("");
      setReturnQuantity(1);
      setPackingProofUrls([]);
      await fetchReturnRequests();
    } catch (err) {
      toast.error(getErrorMessage(err, "申請退貨退款失敗"));
    } finally {
      setReturnSubmitting(false);
    }
  };

  const handleCompleteOrder = async () => {
    if (!orderId || !orderData || completingOrder) return;

    try {
      setCompletingOrder(true);

      const res = await fetch(
        `${API_BASE_URL}/api/consumer/order/update`,
        {
          method: "PATCH",
          headers: {
            "Content-Type": "application/json",
          },
          body: JSON.stringify({
            Order_id: orderId,
            User_id: orderData.User_id,
            order_status: "completed",
          }),
        }
      );

      const data = await res.json();

      if (!res.ok || data.success === false) {
        throw new Error(data.err || "完成訂單失敗");
      }

      setOrderData((prev) => ({
        ...prev,
        order_status: "completed",
        completed_at: data.completed_at || prev?.completed_at,
      }));
    } catch (err) {
      console.error("完成訂單失敗", err);
      toast.error(getErrorMessage(err, "完成訂單失敗"));
    } finally {
      setCompletingOrder(false);
    }
  };

  const openCancelModal = () => {
    setCancelError("");
    setCancelReason("");
    setCancelModalOpen(true);
  };

  const handleCancelOrder = async () => {
    if (!cancelReason.trim()) {
      setCancelError("請填寫取消原因");
      return;
    }

    setCancelError("");
    setCancelSubmitting(true);

    try {
      const res = await fetch(`${API_BASE_URL}/api/consumer/order/cancel`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
        },
        body: JSON.stringify({
          order_id: orderId,
          user_id: orderData.User_id,
          reason: cancelReason.trim(),
        }),
      });

      const data = await res.json();

      if (!res.ok) {
        throw new Error(data.err || "取消訂單失敗");
      }

      setOrderData((prev) => ({
        ...prev,
        order_status: data.order_status,
        shipping_status: data.shipping_status,
      }));
      setCancelModalOpen(false);
    } catch (err) {
      setCancelError(getErrorMessage(err, "取消訂單失敗，請稍後再試"));
    } finally {
      setCancelSubmitting(false);
    }
  };

  const shippingStatus = orderData?.shipping_status || "unshipped";

  const isCancelled =
    shippingStatus === "cancelled" ||
    orderData?.order_status === "cancelled";

  const step =
    shippingStatus === "unshipped"
      ? 0
      : shippingStatus === "preparing"
      ? 1
      : shippingStatus === "shipped" ||
        shippingStatus === "in_transit"
      ? 2
      : shippingStatus === "arrived" ||
        shippingStatus === "delivered" ||
        shippingStatus === "completed"
      ? 3
      : 0;

  const fillWidth =
    ["0%", "33%", "66%", "100%"][step] ?? "0%";

  const steps = [
    { label: "訂單成立", icon: FileText },
    { label: "備貨中", icon: Box },
    { label: "配送中", icon: Truck },
    { label: "已送達", icon: Heart },
  ];

  const totalAmount = orderData?.total_amount ?? 0;
  const shippingFee = orderData?.shipping_fee ?? 0;

  const items = orderData?.items || [];
  const itemsSubtotal = items.reduce((sum, item) => sum + Number(item.subtotal || 0), 0);
  const itemsRawTotal = items.reduce(
    (sum, item) => sum + Number(item.Unit_price || 0) * Number(item.quantity || 0),
    0
  );
  const couponDiscount = Math.max(0, itemsRawTotal - itemsSubtotal);

  const createdAt = orderData?.created_at
    ? new Date(orderData.created_at)
    : new Date();

  const createdDate = createdAt.toLocaleDateString("zh-TW", {
    year: "numeric",
    month: "long",
    day: "numeric",
  });

  const createdTime = createdAt.toLocaleTimeString("zh-TW", {
    hour: "2-digit",
    minute: "2-digit",
  });

  const shipment = orderData?.shipment;
  const recipient = orderData?.recipient;

  const isCVS = shipment?.logistics_type === "CVS";
  const isHome = shipment?.logistics_type === "HOME";

  if (loading) {
    return (
      <div className="animate-in fade-in duration-500 max-w-5xl p-4 md:p-0 mx-auto">
        <button
          onClick={onBack}
          className="mb-6 flex items-center gap-1.5 md:gap-2 text-muted hover:text-brand transition-colors font-bold text-xs md:text-sm group w-fit bg-white md:bg-transparent px-3 md:px-0 py-1.5 md:py-0 rounded-full border border-edge md:border-transparent shadow-sm md:shadow-none"
        >
          <ArrowLeft size={16} className="md:w-4 md:h-4 transition-transform group-hover:-translate-x-1" />
          返回訂單列表
        </button>

        <div className="py-20 text-center text-muted font-bold text-sm md:text-base">
          訂單載入中...
        </div>
      </div>
    );
  }

  if (!orderData) {
    return (
      <div className="animate-in fade-in duration-500 max-w-5xl p-4 md:p-0 mx-auto">
        <button
          onClick={onBack}
          className="mb-6 flex items-center gap-1.5 md:gap-2 text-muted hover:text-brand transition-colors font-bold text-xs md:text-sm group w-fit bg-white md:bg-transparent px-3 md:px-0 py-1.5 md:py-0 rounded-full border border-edge md:border-transparent shadow-sm md:shadow-none"
        >
          <ArrowLeft size={16} className="md:w-4 md:h-4 transition-transform group-hover:-translate-x-1" />
          返回訂單列表
        </button>

        <div className="py-20 text-center text-muted font-bold text-sm md:text-base">
          找不到訂單資料，請返回訂單列表重新查看
        </div>
      </div>
    );
  }

  return (
    <div className="animate-in fade-in duration-500 max-w-5xl p-4 md:p-0 mx-auto pb-12">
      <button
        onClick={onBack}
        className="mb-4 md:mb-6 flex items-center gap-1.5 md:gap-2 text-muted hover:text-brand transition-colors font-bold text-xs md:text-sm group w-fit bg-white md:bg-transparent px-3 md:px-0 py-1.5 md:py-0 rounded-full border border-edge md:border-transparent shadow-sm md:shadow-none"
      >
        <ArrowLeft size={16} className="md:w-4 md:h-4 transition-transform group-hover:-translate-x-1" />
        返回訂單列表
      </button>

      <div className="mb-6 md:mb-8 flex flex-wrap items-center justify-between gap-3">
        <h2 className="text-2xl md:text-[28px] font-display font-bold text-ink">
          訂單細節
        </h2>
        {/* 問平台客服：客服聊天會預先選好這張訂單當問題主題，客服點開就看得到訂單資料 */}
        <Link
          to={`/support?topic_type=order&topic_id=${encodeURIComponent(orderId)}`}
          className="inline-flex items-center gap-1.5 rounded-full border border-edge bg-white px-4 py-2 text-xs md:text-sm font-bold text-muted transition-colors hover:border-brand hover:text-brand"
        >
          <Headset size={14} />
          這張訂單有問題？詢問客服
        </Link>
      </div>

      {/* 第一區塊：進度條 */}
      <div className="mb-6 md:mb-16 rounded-2xl md:rounded-[2rem] border border-edge bg-white px-4 md:px-6 py-6 md:py-8 shadow-sm">
        {isCancelled ? (
          <div className="flex flex-col items-center justify-center gap-2 md:gap-3 py-2">
            <div className="grid h-10 w-10 md:h-12 md:w-12 place-items-center rounded-full border-[3px] md:border-4 border-brand text-brand">
              <Box size={18} className="md:w-5 md:h-5" />
            </div>
            <div className="text-sm md:text-base font-bold text-brand">
              訂單已取消
            </div>
          </div>
        ) : (
          <div className="relative px-2 md:px-4 max-w-2xl mx-auto">
            {/* [RWD 優化] 手機版進度條線條調整位置與寬度 */}
            <div className="absolute left-8 right-8 md:left-10 md:right-10 top-[18px] md:top-[22px] h-1 md:h-1.5 rounded-full bg-cream" />
            <div
              className="absolute left-8 md:left-10 top-[18px] md:top-[22px] h-1 md:h-1.5 rounded-full bg-brand transition-all duration-700 ease-out"
              style={{ width: `calc(${fillWidth} - 2rem)` }}
            />

            <div className="relative z-10 flex items-start justify-between">
              {steps.map((s, i) => {
                const DotIcon = s.icon;
                const isDone = i < step;
                const isActive = i === step;

                return (
                  <div
                    key={s.label}
                    className="flex w-16 md:w-24 flex-col items-center gap-2 md:gap-4"
                  >
                    <div
                      className={`grid h-10 w-10 md:h-12 md:w-12 place-items-center rounded-full border-[3px] md:border-4 transition-all duration-500 ${
                        isDone
                          ? "border-brand bg-brand text-white shadow-[0_0_10px_rgba(110,100,175,0.3)] md:shadow-[0_0_15px_rgba(110,100,175,0.3)]"
                          : isActive
                          ? "border-brand bg-white text-brand shadow-sm"
                          : "border-edge bg-white text-muted"
                      }`}
                    >
                      <DotIcon
                        size={16}
                        className={`md:w-5 md:h-5 ${isDone ? "text-white" : ""}`}
                      />
                    </div>

                    <div
                      className={`text-center text-[10px] md:text-sm font-bold transition-colors ${
                        i <= step
                          ? "text-ink"
                          : "text-muted"
                      }`}
                    >
                      {s.label}
                    </div>
                  </div>
                );
              })}
            </div>
          </div>
        )}

      </div>

      {/* 第二區塊：訂單操作 */}
      <div className="mb-6 md:mb-8 rounded-2xl md:rounded-[2rem] border border-edge bg-white p-5 md:p-8 shadow-sm">
        <h3 className="mb-4 md:mb-5 text-base md:text-lg font-bold text-ink flex items-center gap-2 md:gap-3">
          <span className="w-1.5 h-5 md:h-6 bg-brand rounded-full inline-block" />
          訂單操作
        </h3>

        {shippingStatus !== "delivered" ? (
          <div className="text-xs md:text-sm text-muted leading-relaxed">
            商品送達後，可在這裡確認完成訂單或申請退貨退款。
          </div>
        ) : (
          <div className="space-y-4 md:space-y-5">
            <div className="rounded-xl md:rounded-2xl border border-edge bg-mist p-4 md:p-5">
              <div className="flex flex-col md:flex-row md:items-center justify-between gap-4">
                <div>
                  <div className="font-bold text-ink text-sm md:text-base">
                    {orderData.order_status === "completed" ? "✓ 訂單已完成" : "商品已送達"}
                  </div>

                  <div className="mt-1 md:mt-1.5 text-[11px] md:text-xs leading-relaxed text-muted">
                    {orderData.order_status === "completed"
                      ? "你已確認收到商品；若仍在退貨申請期限內，仍可依規則提出退貨退款。完成訂單後，對應商品的代言任務也會開放申請。"
                      : "確認收到商品後可完成訂單，完成後即可解鎖對應商品的代言任務。若商品有問題，也可在期限內申請退貨退款。"}
                  </div>
                </div>

                {orderData.order_status !== "completed" && (
                  <button
                    type="button"
                    onClick={handleCompleteOrder}
                    disabled={completingOrder || Boolean(hasOpenReturn)}
                    className="w-full md:w-auto shrink-0 rounded-xl md:rounded-full bg-brand px-6 md:px-7 py-3 text-xs md:text-sm font-bold text-white shadow-sm transition-all hover:bg-brand-dark disabled:cursor-not-allowed disabled:opacity-40"
                  >
                    {completingOrder ? "處理中..." : "完成訂單"}
                  </button>
                )}
              </div>

              {hasOpenReturn && orderData.order_status !== "completed" && (
                <div className="mt-3 text-[11px] md:text-xs font-bold text-brand">
                  此訂單目前有退貨退款申請處理中，暫不開放完成訂單。
                </div>
              )}
            </div>

            <div className="border-t border-edge pt-4 md:pt-5">
              <div className="mb-2 md:mb-3 text-xs md:text-sm font-bold text-ink">退貨退款</div>

              {returnLoading ? (
                <div className="text-xs md:text-sm text-muted">退貨退款資料載入中...</div>
              ) : latestReturn ? (
                <div className="rounded-xl md:rounded-2xl bg-mist border border-edge p-4 md:p-5">
                  <div className="flex flex-col md:flex-row md:items-center justify-between gap-4">
                    <div>
                      <div className="flex items-center gap-1.5 md:gap-2">
                        {latestReturn.status === "refunded" ? (
                          <CheckCircle2 size={16} className="text-green-600 md:w-[18px] md:h-[18px]" />
                        ) : latestReturn.status === "rejected" ? (
                          <AlertTriangle size={16} className="text-brand md:w-[18px] md:h-[18px]" />
                        ) : (
                          <RotateCcw size={16} className="text-brand md:w-[18px] md:h-[18px]" />
                        )}
                        <span className="text-sm font-bold text-ink">
                          {RETURN_STATUS_LABELS[latestReturn.status] || latestReturn.status}
                        </span>
                      </div>

                      <div className="mt-2 text-[11px] md:text-xs text-muted space-y-1">
                        <div>申請退款金額：{formatNTD(latestReturn.requested_amount)}</div>
                        {latestReturn.refunded_amount != null && (
                          <div>實際退款金額：{formatNTD(latestReturn.refunded_amount)}</div>
                        )}
                        {latestReturn.admin_note && <div>平台說明：{latestReturn.admin_note}</div>}
                        {latestReturn.status === "cancelled" && (
                          <div>
                            {latestReturn.cancelled_by === "system"
                              ? "超過寄件期限沒有寄出，申請已自動取消。"
                              : "您已取消這筆退貨申請。"}
                          </div>
                        )}
                        {latestReturn.status === "refunded" && <div>款項會退回原付款信用卡，實際入帳時間依發卡銀行而定。</div>}
                      </div>
                      <ReturnShippingGuide item={latestReturn} />
                    </div>

                    {latestReturn.status === "rejected" && (
                      <div className="text-[11px] md:text-xs font-bold text-muted md:max-w-[200px]">
                        對結果有疑問，請透過客服聊天室聯繫平台客服。
                      </div>
                    )}

                    {canCancelReturn && (
                      <button
                        type="button"
                        onClick={handleCancelReturn}
                        disabled={returnCancelling}
                        className="w-full md:w-auto shrink-0 rounded-xl md:rounded-full border border-edge bg-white px-6 py-3 text-xs md:text-sm font-bold text-muted transition-colors hover:border-ink hover:text-ink disabled:opacity-50"
                      >
                        {returnCancelling ? "取消中..." : "取消退貨申請"}
                      </button>
                    )}
                  </div>

                  {canCreateReturn && (
                    <div className="mt-4 flex flex-col md:flex-row md:items-center justify-between gap-3 border-t border-edge pt-4">
                      <div className="text-[11px] md:text-xs text-muted">收到商品 7 天內，可以再申請退貨。</div>
                      <button
                        type="button"
                        onClick={() => setShowReturnModal(true)}
                        className="w-full md:w-auto shrink-0 rounded-xl md:rounded-full border border-ink bg-white px-6 py-3 text-xs md:text-sm font-bold text-ink transition-colors hover:bg-ink hover:text-white"
                      >
                        重新申請退貨
                      </button>
                    </div>
                  )}
                </div>
              ) : canCreateReturn ? (
                <div className="flex flex-col md:flex-row md:items-center justify-between gap-4">
                  <div className="text-[11px] md:text-sm text-muted leading-relaxed">
                    收到商品 7 天內可申請退貨，符合規定會自動核准，平台會安排寄回並退款到原信用卡。
                  </div>
                  <button
                    type="button"
                    onClick={() => setShowReturnModal(true)}
                    className="w-full md:w-auto shrink-0 rounded-xl md:rounded-full border border-ink bg-white px-6 md:px-7 py-3 text-xs md:text-sm font-bold text-ink transition-colors hover:bg-ink hover:text-white"
                  >
                    申請退貨退款
                  </button>
                </div>
              ) : orderData.payment_status === "refunded" ? (
                <div className="text-xs md:text-sm font-bold text-green-700">此訂單已完成退款。</div>
              ) : (
                <div className="text-[11px] md:text-sm text-muted">
                  此訂單目前沒有可操作的退貨退款申請。
                </div>
              )}
            </div>
          </div>
        )}

        {!isCancelled && orderData.order_status === "cancel_requested" && (
          <div className="mt-6 md:mt-8 border-t border-edge pt-5 md:pt-6 text-center">
            <div className="text-xs md:text-sm font-bold text-[#9A6700]">
              取消申請處理中
            </div>

            <div className="mt-1 text-[10px] md:text-xs text-muted">
              廠商已開始備貨，正在等待廠商確認是否同意取消
            </div>
          </div>
        )}

        {!isCancelled &&
          orderData.order_status === "pending" &&
          orderData.cancel_rejected &&
          (shippingStatus === "unshipped" || shippingStatus === "preparing") && (
            <div className="mt-6 md:mt-8 border-t border-edge pt-5 md:pt-6 text-center">
              <div className="text-xs md:text-sm font-bold text-brand">
                賣家已拒絕取消訂單
              </div>

              <div className="mt-1 text-[10px] md:text-xs text-muted">
                此訂單將依原訂流程繼續處理，無法再次申請取消
              </div>
            </div>
          )}

        {!isCancelled &&
          !orderData.cancel_rejected &&
          orderData.order_status === "pending" &&
          (shippingStatus === "unshipped" || shippingStatus === "preparing") && (
            <div className="mt-6 md:mt-8 border-t border-edge pt-5 md:pt-6">
              <div className="flex flex-col items-center justify-center gap-3 md:gap-4 text-center">
                <div>
                  <div className="text-xs md:text-sm font-bold text-ink">
                    {shippingStatus === "unshipped" ? "尚未開始備貨，可取消訂單" : "已開始備貨，取消需經廠商同意"}
                  </div>

                  {shippingStatus === "preparing" && (
                    <div className="mt-1 text-[10px] md:text-xs text-muted">
                      送出申請後，需等待廠商核准才會正式取消
                    </div>
                  )}
                </div>

                <button
                  type="button"
                  onClick={openCancelModal}
                  className="w-full md:w-auto rounded-xl md:rounded-full border border-brand px-8 py-3 text-xs md:text-sm font-bold text-brand shadow-sm transition-all hover:-translate-y-0.5 hover:bg-brand-soft disabled:opacity-50"
                >
                  {shippingStatus === "unshipped" ? "取消訂單" : "申請取消訂單"}
                </button>
              </div>
            </div>
          )}
      </div>

      {/* 第三區塊：配送資訊 */}
      <div className="mb-6 md:mb-8 rounded-2xl md:rounded-[2rem] border border-edge bg-white p-5 md:p-8 shadow-sm">
        <h3 className="mb-4 md:mb-6 text-base md:text-lg font-bold text-ink flex items-center gap-2 md:gap-3">
          <span className="w-1.5 h-5 md:h-6 bg-brand rounded-full inline-block" />
          配送資訊
        </h3>

        {!shipment ? (
          <div className="rounded-xl md:rounded-2xl bg-mist px-4 md:px-5 py-3 md:py-4 text-xs md:text-sm text-muted">
            此訂單目前沒有物流資料。
          </div>
        ) : (
          <div className="grid grid-cols-1 md:grid-cols-2 gap-x-10 gap-y-4 md:gap-y-5 text-xs md:text-sm">
            <div className="flex items-start gap-2.5 md:gap-3">
              {isCVS ? (
                <Store size={16} className="mt-0.5 text-brand md:w-[18px] md:h-[18px]" />
              ) : (
                <Home size={16} className="mt-0.5 text-brand md:w-[18px] md:h-[18px]" />
              )}

              <div>
                <div className="mb-0.5 md:mb-1 text-[10px] md:text-xs font-bold tracking-wider text-muted">
                  配送方式
                </div>
                <div className="font-bold text-ink">
                  {getDeliveryMethodLabel(shipment)}
                </div>
              </div>
            </div>

            {isCVS && (
              <>
                <div className="flex items-start gap-2.5 md:gap-3">
                  <Store size={16} className="mt-0.5 text-muted md:w-[18px] md:h-[18px]" />

                  <div>
                    <div className="mb-0.5 md:mb-1 text-[10px] md:text-xs font-bold tracking-wider text-muted">
                      取貨門市
                    </div>
                    <div className="font-bold text-ink">
                      {shipment.store_name || "未提供"}
                    </div>
                    {shipment.store_id && (
                      <div className="mt-1 text-[10px] md:text-xs text-muted">
                        門市代號：{shipment.store_id}
                      </div>
                    )}
                  </div>
                </div>

                <div className="flex items-start gap-2.5 md:gap-3">
                  <MapPin size={16} className="mt-0.5 text-muted md:w-[18px] md:h-[18px]" />

                  <div>
                    <div className="mb-0.5 md:mb-1 text-[10px] md:text-xs font-bold tracking-wider text-muted">
                      門市地址
                    </div>
                    <div className="font-bold leading-relaxed text-ink">
                      {shipment.store_address || "未提供"}
                    </div>
                  </div>
                </div>
              </>
            )}

            {isHome && (
              <div className="flex items-start gap-2.5 md:gap-3 md:col-span-2">
                <MapPin size={16} className="mt-0.5 text-muted md:w-[18px] md:h-[18px]" />
                <div>
                  <div className="mb-0.5 md:mb-1 text-[10px] md:text-xs font-bold tracking-wider text-muted">
                    配送地址
                  </div>
                  <div className="font-bold leading-relaxed text-ink">
                    {getFullRecipientAddress(recipient)}
                  </div>
                </div>
              </div>
            )}

            {shipment.ecpay_logistics_id && (
              <div className="flex items-start gap-2.5 md:gap-3 md:col-span-2">
                <FileText size={16} className="mt-0.5 text-muted md:w-[18px] md:h-[18px]" />

                <div>
                  <div className="mb-0.5 md:mb-1 text-[10px] md:text-xs font-bold tracking-wider text-muted">
                    綠界物流編號
                  </div>
                  <div className="font-mono font-bold text-ink">
                    {shipment.ecpay_logistics_id}
                  </div>
                </div>
              </div>
            )}
          </div>
        )}
      </div>

      {/* 第四區塊：收件資訊 */}
      <div className="mb-6 md:mb-8 rounded-2xl md:rounded-[2rem] border border-edge bg-white p-5 md:p-8 shadow-sm">
        <h3 className="mb-4 md:mb-6 text-base md:text-lg font-bold text-ink flex items-center gap-2 md:gap-3">
          <span className="w-1.5 h-5 md:h-6 bg-muted rounded-full inline-block" />
          收件資訊
        </h3>

        <div className="space-y-3 md:space-y-4 text-xs md:text-sm font-medium">
          <div className="flex items-start">
            <span className="w-24 md:w-28 flex-shrink-0 text-muted flex items-center gap-1.5 md:gap-2">
              <UserRound size={14} className="md:w-[15px] md:h-[15px]" />
              收件人
            </span>
            <span className="text-ink font-bold">
              {recipient?.recipient_name || "未填寫"}
            </span>
          </div>

          <div className="flex items-start">
            <span className="w-24 md:w-28 flex-shrink-0 text-muted flex items-center gap-1.5 md:gap-2">
              <Phone size={14} className="md:w-[15px] md:h-[15px]" />
              聯絡電話
            </span>
            <span className="text-ink font-bold">
              {recipient?.phone || "未填寫"}
            </span>
          </div>

          {isHome && (
            <div className="flex items-start">
              <span className="w-24 md:w-28 flex-shrink-0 text-muted pl-[22px] md:pl-[23px]">
                配送地址
              </span>
              <span className="text-ink font-bold leading-relaxed">
                {getFullRecipientAddress(recipient) === "未提供" ? "未填寫" : getFullRecipientAddress(recipient)}
              </span>
            </div>
          )}

          <div className="flex items-start pt-2 border-t border-cream md:pt-0 md:border-0">
            <span className="w-24 md:w-28 text-muted">付款狀態</span>
            <span className="text-ink font-bold">
              {orderData.payment_status === "paid" ? "已付款" : "未付款"}
            </span>
          </div>

          {orderData.Promotion_code && (
            <div className="flex items-start">
              <span className="w-24 md:w-28 text-muted">優惠碼</span>
              <span className="text-ink font-bold">
                {orderData.Promotion_code}
              </span>
            </div>
          )}
        </div>
      </div>

      {/* 第五區塊：訂單資訊明細 */}
      <div className="mb-6 md:mb-8 rounded-2xl md:rounded-[2rem] border border-edge bg-white p-5 md:p-8 shadow-sm overflow-hidden">
        <h3 className="mb-4 md:mb-6 text-base md:text-lg font-bold text-ink flex items-center gap-2 md:gap-3">
          <span className="w-1.5 h-5 md:h-6 bg-brand rounded-full inline-block" />
          訂單資訊
        </h3>

        {/* 手機版：卡片式堆疊 */}
        <div className="md:hidden flex flex-col gap-4 border-b border-edge pb-4 mb-4">
          {(orderData.items || []).length === 0 ? (
            <div className="py-4 text-center text-xs text-muted">無商品資料</div>
          ) : (
            (orderData.items || []).map((item, idx) => (
              <div key={idx} className="flex gap-3 bg-mist p-3 rounded-xl">
                <div className="h-16 w-16 flex-shrink-0 rounded-xl bg-white flex items-center justify-center border border-edge overflow-hidden">
                  {isValidImageUrl(item.image_url) ? (
                    <img src={item.image_url} alt={item.product_name || ""} className="h-full w-full object-cover" />
                  ) : (
                    <Smartphone size={20} className="text-muted" />
                  )}
                </div>
                <div className="flex-1 min-w-0 flex flex-col justify-between gap-1">
                  <div className="text-[13px] font-bold text-ink leading-snug line-clamp-2 break-words">
                    {item.product_name || `商品 ${item.Product_id}`}{item.option_name ? `（${item.option_name}）` : ''}
                  </div>
                  <div className="flex justify-between items-end">
                    <div className="text-xs font-mono font-bold text-muted">
                      {formatNTD(item.Unit_price)} x {item.quantity}
                    </div>
                    <div className="font-mono text-sm font-black text-brand">
                      {formatNTD(item.subtotal)}
                    </div>
                  </div>
                </div>
              </div>
            ))
          )}
        </div>

        {/* 電腦/平板版：表格 */}
        <div className="hidden md:block overflow-x-auto">
          <table className="w-full text-left">
            <thead className="border-b border-edge">
              <tr className="text-xs font-bold text-muted tracking-wider">
                <th className="pb-4 pr-4">商品名稱</th>
                <th className="pb-4 px-4 text-center">價格</th>
                <th className="pb-4 px-4 text-center">數量</th>
                <th className="pb-4 pl-4 text-right">小計</th>
              </tr>
            </thead>

            <tbody>
              {(orderData.items || []).length === 0 ? (
                <tr>
                  <td colSpan={4} className="py-6 text-center text-muted">
                    無商品資料
                  </td>
                </tr>
              ) : (
                (orderData.items || []).map((item, idx) => (
                  <tr
                    key={idx}
                    className="border-b border-cream last:border-0 hover:bg-mist transition-colors"
                  >
                    <td className="py-6 pr-4">
                      <div className="flex items-center gap-5">
                        <div className="h-16 w-16 flex-shrink-0 rounded-2xl bg-cream flex items-center justify-center border border-edge overflow-hidden">
                          {isValidImageUrl(item.image_url) ? (
                            <img
                              src={item.image_url}
                              alt={item.product_name || ""}
                              className="h-full w-full object-cover"
                            />
                          ) : (
                            <Smartphone size={24} className="text-muted" />
                          )}
                        </div>

                        <div className="text-sm font-bold text-ink max-w-sm leading-relaxed">
                          {item.product_name || `商品 ${item.Product_id}`}{item.option_name ? `（${item.option_name}）` : ''}
                        </div>
                      </div>
                    </td>

                    <td className="py-6 px-4 text-center font-mono text-sm font-bold text-muted">
                      {formatNTD(item.Unit_price)}
                    </td>

                    <td className="py-6 px-4 text-center font-mono text-sm font-bold text-muted">
                      x{item.quantity}
                    </td>

                    <td className="py-6 pl-4 text-right font-mono text-base font-black text-brand">
                      {formatNTD(item.subtotal)}
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>

        {/* 結算金額區 */}
        <div className="space-y-1.5 md:space-y-2 md:border-t md:border-edge md:pt-6 text-xs md:text-sm font-medium">
          <div className="flex items-center justify-between">
            <span className="text-muted">商品小計</span>
            <span className="font-mono font-bold text-ink">
              {formatNTD(itemsRawTotal)}
            </span>
          </div>

          {couponDiscount > 0 && (
            <div className="flex items-center justify-between">
              <span className="text-muted">
                優惠券折抵
                <span className="hidden md:inline">{orderData.Promotion_code ? `（${orderData.Promotion_code}）` : ""}</span>
              </span>
              <span className="font-mono font-bold text-brand">
                -{formatNTD(couponDiscount)}
              </span>
            </div>
          )}

          <div className="flex items-center justify-between">
            <span className="text-muted">運費</span>
            <span className="font-mono font-bold text-ink">
              {/* 廠商付運費的訂單運費是 0，顯示免運 */}
              {Number(shippingFee) > 0 ? formatNTD(shippingFee) : '免運'}
            </span>
          </div>

          <div className="flex items-center justify-between md:justify-end gap-3 border-t border-edge pt-3 md:pt-4 mt-2">
            <span className="text-sm md:text-base font-bold text-ink">訂單金額：</span>
            <span className="font-mono text-lg md:text-xl font-black text-brand">
              {formatNTD(totalAmount)}
            </span>
          </div>
        </div>
      </div>

      {/* 底部總覽卡片 */}
      <div className="mb-8 flex flex-col md:flex-row md:items-center justify-between rounded-2xl md:rounded-[2rem] border border-edge bg-white p-5 md:p-6 shadow-sm gap-2 md:gap-0">
        <div>
          <div className="mb-1 md:mb-2 font-mono text-sm md:text-base font-bold text-ink">
            訂單編號：#{orderData.Order_id}
          </div>
          {orderData.invoice_number && (
            <div className="mb-1 md:mb-2 text-xs md:text-sm font-medium text-muted">
              電子發票：<span className="font-mono font-bold text-ink">{orderData.invoice_number}</span>（已存入綠界載具，並寄到您的信箱）
            </div>
          )}

          <div className="flex flex-wrap items-center gap-2 md:gap-3 text-xs md:text-sm font-medium text-muted">
            <span>訂購於 {createdDate}</span>
            <span className="hidden md:inline">•</span>
            <span>{createdTime}</span>
          </div>
        </div>

        <div className="font-mono text-lg md:text-xl font-black text-brand text-right md:text-left">
          {formatNTD(totalAmount)}
        </div>
      </div>

      {/* 退貨申請彈窗 */}
      {showReturnModal && (
        <div className="fixed inset-0 z-[200] flex items-center justify-center bg-ink/50 p-4 backdrop-blur-sm overflow-y-auto py-8">
          <div className="w-full max-w-lg rounded-2xl md:rounded-[2rem] bg-white p-5 sm:p-8 shadow-2xl">
            <h3 className="text-xl font-display font-black text-ink">申請退貨退款</h3>
            <p className="mt-2 text-sm text-muted">
              請選擇要退貨的商品與數量，退款金額依商品實付金額（已扣優惠碼折扣）計算；單一商品退貨不退運費，整張訂單退貨才會連運費一起退。
            </p>

            <label className="mt-6 block text-sm font-bold text-ink">退貨商品</label>
            <select
              value={returnItemId}
              onChange={(e) => { setReturnItemId(e.target.value); setReturnQuantity(1); }}
              className="mt-2 w-full rounded-xl border border-edge bg-mist px-4 py-3 text-sm outline-none focus:border-brand"
            >
              <option value="">請選擇商品</option>
              {(orderData.items || []).map((item) => (
                <option key={item.Order_item_id} value={item.Order_item_id}>
                  {item.product_name}{item.option_name ? `（${item.option_name}）` : ''}（已購買 {item.quantity} 件）
                </option>
              ))}
            </select>

            {returnItemId && (
              <>
                <label className="mt-5 block text-sm font-bold text-ink">退貨數量</label>
                <input
                  type="number"
                  min={1}
                  max={(orderData.items || []).find((i) => i.Order_item_id === returnItemId)?.quantity || 1}
                  value={returnQuantity}
                  onChange={(e) => setReturnQuantity(Number(e.target.value))}
                  className="mt-2 w-full rounded-xl border border-edge bg-mist px-4 py-3 text-sm outline-none focus:border-brand"
                />
              </>
            )}

            <label className="mt-5 block text-sm font-bold text-ink">退貨原因</label>
            <select
              value={returnReason}
              onChange={(e) => setReturnReason(e.target.value)}
              className="mt-1.5 md:mt-2 w-full rounded-xl border border-edge bg-mist px-3.5 md:px-4 py-2.5 md:py-3 text-sm outline-none focus:border-brand"
            >
              {RETURN_REASON_OPTIONS.map((item) => (
                <option key={item.value} value={item.value}>{item.label}</option>
              ))}
            </select>

            <label className="mt-4 md:mt-5 block text-xs md:text-sm font-bold text-ink">補充說明</label>
            <textarea
              value={returnDescription}
              onChange={(e) => setReturnDescription(e.target.value)}
              rows={4}
              placeholder="可補充商品狀況或退貨原因..."
              className="mt-1.5 md:mt-2 w-full resize-none rounded-xl border border-edge bg-mist px-3.5 md:px-4 py-2.5 md:py-3 text-sm outline-none focus:border-brand"
            />

            <label className="mt-5 block text-sm font-bold text-ink">
              打包證明照片（1~5 張，必填）
            </label>
            <p className="mt-1 text-xs text-muted">
              寄出退貨商品前，請拍下裝箱時商品外觀完好、配件齊全、緩衝材包好的照片，作為爭議發生時的舉證。
            </p>

            <div className="mt-3 flex flex-wrap gap-3">
              {packingProofUrls.map((url) => (
                <div key={url} className="relative h-20 w-20 overflow-hidden rounded-xl border border-edge">
                  <img src={url} alt="打包證明" className="h-full w-full object-cover" />
                  <button
                    type="button"
                    onClick={() => handleRemovePackingProofUrl(url)}
                    className="absolute right-1 top-1 flex h-5 w-5 items-center justify-center rounded-full bg-ink/70 text-xs text-white"
                  >
                    ×
                  </button>
                </div>
              ))}

              {packingProofUrls.length < 5 && (
                <label className="flex h-20 w-20 cursor-pointer items-center justify-center rounded-xl border-2 border-dashed border-edge text-xs font-bold text-muted hover:border-brand hover:text-brand">
                  {packingProofUploading ? "上傳中..." : "＋ 新增"}
                  <input
                    type="file"
                    accept="image/*"
                    multiple
                    className="hidden"
                    disabled={packingProofUploading}
                    onChange={(e) => {
                      if (e.target.files?.length) {
                        handleUploadPackingProofFiles(e.target.files);
                      }
                      e.target.value = "";
                    }}
                  />
                </label>
              )}
            </div>

            <div className="mt-7 flex gap-3">
              <button
                type="button"
                onClick={() => setShowReturnModal(false)}
                disabled={returnSubmitting}
                className="flex-1 rounded-xl border border-edge py-2.5 md:py-3 text-xs md:text-sm font-bold text-muted"
              >
                取消
              </button>
              <button
                type="button"
                onClick={handleCreateReturn}
                disabled={returnSubmitting || packingProofUploading}
                className="flex-[2] rounded-xl bg-brand py-3 text-sm font-bold text-white hover:bg-brand-dark disabled:opacity-50"
              >
                {returnSubmitting ? "送出中..." : "確認申請退貨"}
              </button>
            </div>
          </div>
        </div>
      )}

      {/* 取消訂單彈窗 */}
      {cancelModalOpen && (
        <div
          className="fixed inset-0 bg-ink/50 backdrop-blur-sm flex items-center justify-center z-[100] p-4"
          onClick={() => !cancelSubmitting && setCancelModalOpen(false)}
        >
          <div
            className="bg-white rounded-2xl md:rounded-[2rem] p-6 md:p-8 max-w-sm w-full shadow-2xl border border-edge animate-in zoom-in-95 duration-200"
            onClick={(e) => e.stopPropagation()}
          >
            <h3 className="text-base md:text-lg font-bold text-ink mb-1">
              {shippingStatus === "unshipped" ? "取消訂單" : "申請取消訂單"}
            </h3>
            <p className="text-[11px] md:text-xs font-bold text-muted mb-4">
              請告訴我們取消原因，方便我們了解並改善服務
            </p>

            <textarea
              rows={4}
              value={cancelReason}
              onChange={(e) => setCancelReason(e.target.value)}
              placeholder="請輸入取消原因"
              className="w-full resize-none bg-mist border border-edge rounded-xl px-3.5 md:px-4 py-2.5 md:py-3 text-xs md:text-sm text-ink placeholder:text-muted/60 outline-none focus:ring-4 focus:ring-brand/10 focus:border-brand transition-all mb-3"
            />

            {cancelError && (
              <div className="mb-3 text-[11px] md:text-xs font-bold text-brand">
                {cancelError}
              </div>
            )}

            <div className="flex gap-2.5 md:gap-3">
              <button
                type="button"
                onClick={() => setCancelModalOpen(false)}
                disabled={cancelSubmitting}
                className="flex-1 rounded-xl md:rounded-2xl border border-edge py-2.5 md:py-3 text-xs md:text-sm font-bold text-muted transition-colors hover:bg-mist disabled:opacity-50"
              >
                返回
              </button>
              <button
                type="button"
                onClick={handleCancelOrder}
                disabled={cancelSubmitting}
                className="flex-1 rounded-xl md:rounded-2xl bg-brand py-2.5 md:py-3 text-xs md:text-sm font-bold text-white transition-all hover:bg-brand-dark disabled:opacity-50"
              >
                {cancelSubmitting ? "處理中..." : "確認送出"}
              </button>
            </div>
          </div>
        </div>
      )}

    </div>
  );
}