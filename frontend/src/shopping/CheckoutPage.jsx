import { API_BASE_URL } from '../config';
import { getKocRef } from '../kocRef';
import React, { useEffect, useMemo, useRef, useState } from "react";
import {
  TAIWAN_CITIES,
  getDistrictsByCity,
  getPostalCode,
} from "../taiwanAddress";
import { formatApiError, getErrorMessage } from '../errorMessage';

function CheckIcon({ className = "" }) {
  return (
    <svg
      viewBox="0 0 24 24"
      className={className}
      fill="none"
      stroke="currentColor"
      strokeWidth="2.5"
    >
      <polyline points="20 6 9 17 4 12" />
    </svg>
  );
}

function ArrowRightIcon({ className = "" }) {
  return (
    <svg
      viewBox="0 0 24 24"
      className={className}
      fill="none"
      stroke="currentColor"
      strokeWidth="2"
    >
      <path d="M5 12h14" />
      <path d="M12 5l7 7-7 7" />
    </svg>
  );
}

function CardIcon() {
  return (
    <svg
      viewBox="0 0 24 24"
      className="h-4 w-4"
      fill="none"
      stroke="currentColor"
      strokeWidth="2"
    >
      <rect x="1" y="4" width="22" height="16" rx="2" />
      <line x1="1" y1="10" x2="23" y2="10" />
    </svg>
  );
}

function TransferIcon() {
  return (
    <svg
      viewBox="0 0 24 24"
      className="h-4 w-4"
      fill="none"
      stroke="currentColor"
      strokeWidth="2"
    >
      <path d="M12 2C6.48 2 2 6.48 2 12s4.48 10 10 10 10-4.48 10-10S17.52 2 12 2z" />
      <path d="M7 10h10M7 14h6" />
    </svg>
  );
}

function CodIcon() {
  return (
    <svg
      viewBox="0 0 24 24"
      className="h-4 w-4"
      fill="none"
      stroke="currentColor"
      strokeWidth="2"
    >
      <circle cx="12" cy="12" r="10" />
      <path d="M12 6v6l4 2" />
    </svg>
  );
}

function ShieldIcon() {
  return (
    <svg
      viewBox="0 0 24 24"
      className="h-[14px] w-[14px]"
      fill="none"
      stroke="currentColor"
      strokeWidth="2"
    >
      <path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z" />
    </svg>
  );
}

const METHODS = [
  { key: "card", label: "信用卡", Icon: CardIcon },
  { key: "transfer", label: "轉帳", Icon: TransferIcon },
  { key: "cod", label: "貨到付款", Icon: CodIcon },
];

function digitsOnly(s) {
  return (s || "").replace(/\D/g, "");
}

function formatNTD(amount) {
  const value = Number(amount);

  return `NT$${
    Number.isFinite(value)
      ? Math.round(value).toLocaleString("zh-TW")
      : "0"
  }`;
}

function isValidReceiverName(name) {
  const value = String(name || "").trim();

  // 中文姓名：2～5 個中文字
  if (/^[\u4e00-\u9fff]{2,5}$/.test(value)) {
    return true;
  }

  // 英文姓名：4～10 個字元，可使用半形英文字母與單一空白分隔
  // 例如 John / Amy Chen；不接受前後空白或連續兩個以上空白。
  if (/^[A-Za-z]+(?: [A-Za-z]+)*$/.test(value) && value.length >= 4 && value.length <= 10) {
    return true;
  }

  return false;
}

function submitEcpayForm({ action, method, fields }) {
  const form = document.createElement("form");
  form.method = method || "POST";
  form.action = action;
  form.style.display = "none";

  Object.entries(fields || {}).forEach(([key, value]) => {
    const input = document.createElement("input");
    input.type = "hidden";
    input.name = key;
    input.value = value;
    form.appendChild(input);
  });

  document.body.appendChild(form);
  form.submit();
}

export default function CheckoutPage({
  onPaid,
  onBack,
  onGoToLogin,
  cartItems = [],
}) {
  const userId = localStorage.getItem("userId");
  const isLoggedIn = Boolean(userId);

  // ============================
  // 支付方式
  // ============================
  const [method, setMethod] = useState("card");

  const [submitState, setSubmitState] = useState("idle");
  const [payError, setPayError] = useState("");

  // ============================
  // 收件資訊
  // ============================
  const [recipient, setRecipient] = useState("");
  const [recipientPhone, setRecipientPhone] = useState("");

  // 宅配完整地址
  const [recipientPostalCode, setRecipientPostalCode] = useState("");
  const [recipientCity, setRecipientCity] = useState("");
  const [recipientDistrict, setRecipientDistrict] = useState("");
  const [recipientAddress, setRecipientAddress] = useState("");

  const recipientDistrictOptions = useMemo(
    () => getDistrictsByCity(recipientCity),
    [recipientCity]
  );

  const handleRecipientCityChange = (event) => {
    const city = event.target.value;

    setRecipientCity(city);
    setRecipientDistrict("");
    setRecipientPostalCode("");
  };

  const handleRecipientDistrictChange = (event) => {
    const district = event.target.value;

    setRecipientDistrict(district);
    setRecipientPostalCode(
      getPostalCode(recipientCity, district)
    );
  };

  // ============================
  // 配送方式
  // ============================
  const [shippingMethod, setShippingMethod] = useState("home");

  // 綠界選店結果
  const [selectedStore, setSelectedStore] = useState(null);

  // 保存 popup
  const storeWindowRef = useRef(null);

  // ============================
  // 監聽 ECPayStoreResult.jsx
  // 寫入 localStorage 的結果
  // ============================
  useEffect(() => {
    const applyStore = (storeData) => {
      if (!storeData?.store_id) {
        return;
      }

      console.log(
        "取得綠界門市：",
        storeData
      );

      setSelectedStore(storeData);

      if (
        storeWindowRef.current &&
        !storeWindowRef.current.closed
      ) {
        try {
          storeWindowRef.current.close();
        } catch (error) {
          console.warn(
            "關閉綠界 popup 失敗：",
            error
          );
        }
      }

      storeWindowRef.current = null;
    };

    const readSelectedStore = () => {
      const raw = localStorage.getItem(
        "ecpaySelectedStore"
      );

      if (!raw) {
        return;
      }

      try {
        const storeData =
          JSON.parse(raw);

        applyStore(storeData);

      } catch (error) {
        console.error(
          "讀取綠界門市資料失敗：",
          error
        );
      }
    };

    const handleStorage = (event) => {
      if (
        event.key ===
        "ecpaySelectedStoreUpdatedAt"
      ) {
        readSelectedStore();
      }
    };

    const handleMessage = (event) => {
      if (
        event.origin !==
        window.location.origin
      ) {
        return;
      }

      if (
        event.data?.type !==
        "ECPAY_STORE_SELECTED"
      ) {
        return;
      }

      applyStore(
        event.data.store
      );
    };

    const handleFocus = () => {
      readSelectedStore();
    };

    window.addEventListener(
      "storage",
      handleStorage
    );

    window.addEventListener(
      "message",
      handleMessage
    );

    window.addEventListener(
      "focus",
      handleFocus
    );

    const pollTimer = setInterval(() => {
      if (
        storeWindowRef.current &&
        !storeWindowRef.current.closed
      ) {
        readSelectedStore();
      }
    }, 400);

    return () => {
      window.removeEventListener(
        "storage",
        handleStorage
      );

      window.removeEventListener(
        "message",
        handleMessage
      );

      window.removeEventListener(
        "focus",
        handleFocus
      );

      clearInterval(pollTimer);
    };
  }, []);

  // ============================
  // 優惠碼
  // ============================
  const [couponCode, setCouponCode] = useState("");
  const [appliedCoupon, setAppliedCoupon] = useState(null);

  const [couponMsg, setCouponMsg] = useState({
    text: "",
    ok: false,
    show: false,
  });

  const [couponLoading, setCouponLoading] = useState(false);

  // ============================
  // 購物車資料整理
  // ============================
  const normalizedCartItems = useMemo(() => {
    return (cartItems || []).map((item) => ({
      ...item,

      productId:
        item.productId ??
        item.Product_id ??
        item.product_id ??
        item.id,

      name:
        item.name ??
        item.Product_name ??
        item.product_name ??
        "未命名商品",

      price: Number(
        item.price ??
        item.unit_price ??
        item.Unit_price ??
        0
      ),

      qty: Number(
        item.qty ??
        item.quantity ??
        item.Quantity ??
        1
      ),
    }));
  }, [cartItems]);

  // ============================
  // 商品折扣
  // ============================
  const getItemDiscountedSubtotal = (item) => {
    const baseSubtotal =
      item.price * item.qty;

    const rule =
      appliedCoupon?.productDiscounts.find(
        (pd) =>
          pd.product_id === item.productId
      );

    if (!rule) {
      return baseSubtotal;
    }

    if (rule.discount_type === "percentage") {
      return Math.max(
        0,
        baseSubtotal *
          (1 - rule.discount_value / 100)
      );
    }

    return Math.max(
      0,
      baseSubtotal - rule.discount_value
    );
  };

  const rawItemsTotal =
    normalizedCartItems.reduce(
      (sum, item) =>
        sum + item.price * item.qty,
      0
    );

  const itemsTotal =
    normalizedCartItems.reduce(
      (sum, item) =>
        sum + getItemDiscountedSubtotal(item),
      0
    );

  const couponDiscount =
    rawItemsTotal - itemsTotal;

  const shippingAmount = shippingMethod === "cvs" ? 65 : 130;

  const grandTotal =
    itemsTotal +
    shippingAmount;

  // ============================
  // 配送資料驗證
  // ============================
  const phoneDigits = digitsOnly(recipientPhone);

  const recipientPhoneValid =
    phoneDigits.length === 10 &&
    phoneDigits.startsWith("09");

  const homeAddressValid =
    recipientPostalCode.trim().length >= 3 &&
    recipientCity.trim().length > 0 &&
    recipientDistrict.trim().length > 0 &&
    recipientAddress.trim().length > 0;

  const receiverNameValid =
    isValidReceiverName(recipient);

  const shippingValid =
    receiverNameValid &&
    recipientPhoneValid &&
    (
      shippingMethod === "home"
        ? homeAddressValid
        : Boolean(selectedStore?.store_id)
    );

  const canPay = isLoggedIn && shippingValid;

  // ============================
  // 開啟綠界選店 popup
  // ============================
  const handleSelectStore = () => {
    localStorage.removeItem(
      "ecpaySelectedStore"
    );

    localStorage.removeItem(
      "ecpaySelectedStoreUpdatedAt"
    );

    const url =
      `${API_BASE_URL}/api/shipping/ecpay/map/`;

    const width = 700;
    const height = 700;

    const left =
      window.screenX +
      (window.outerWidth - width) / 2;

    const top =
      window.screenY +
      (window.outerHeight - height) / 2;

    const popup = window.open(
      url,
      "ecpayStoreMap",
      `width=${width},height=${height},left=${left},top=${top},scrollbars=yes,resizable=yes`
    );

    if (!popup) {
      alert(
        "瀏覽器阻擋了彈出視窗，請允許彈出視窗後再試一次。"
      );
      return;
    }

    storeWindowRef.current = popup;

    try {
      popup.focus();
    } catch {
      // ignore
    }
  };

  // ============================
  // 套用優惠碼
  // ============================
  // auto = true：消費者從 KOC 推廣連結進站，自動帶入那組優惠碼。
  // 自動套用失敗（購物車沒有活動商品、已用過、是自己的推廣碼…）時不顯示錯誤，
  // 消費者沒有自己輸入，突然跳紅字反而奇怪；需要的話他仍可手動輸入。
  const applyCouponCode = async (rawCode, { auto = false } = {}) => {
    const code = (rawCode || "").trim();
    if (!code) {
      return;
    }

    if (appliedCoupon) {
      if (auto) return;
      setCouponMsg({
        text: "請先移除目前的優惠碼再套用新的",
        ok: false,
        show: true,
      });

      return;
    }

    setCouponLoading(true);

    setCouponMsg({
      text: "",
      ok: false,
      show: false,
    });

    try {
      const res = await fetch(
        `${API_BASE_URL}/api/consumer/coupon/verify`,
        {
          method: "POST",

          headers: {
            "Content-Type": "application/json",
          },

          body: JSON.stringify({
            Promotion_code: code,
            User_id: userId,
          }),
        }
      );

      const data = await res.json();

      if (res.ok) {
        const matchedItems =
          normalizedCartItems.filter(
            (item) =>
              data.applicable_product_ids.includes(
                item.productId
              )
          );

        if (matchedItems.length === 0) {
          if (auto) return;
          setCouponMsg({
            text:
              "此優惠碼不適用於購物車中的商品",
            ok: false,
            show: true,
          });

          return;
        }

        // GA4：消費者成功套用 KOC 優惠碼，視為「導流連結點擊/使用」事件
        if (typeof window.gtag === 'function') {
          window.gtag('event', 'select_promotion', {
            promotion_id: data.Promotion_code,
            promotion_name: data.Campaign_name,
            creative_slot: auto ? 'koc_promo_link' : 'checkout_coupon_input',
          });
        }

        setAppliedCoupon({
          code: data.Promotion_code,
          couponId: data.Coupon_id,
          campaignName: data.Campaign_name,
          productDiscounts:
            data.product_discounts,
          matchedItemNames:
            matchedItems.map(
              (item) => item.name
            ),
        });

        setCouponCode("");

        setCouponMsg({
          text:
            `✓ ${auto ? "已自動套用推廣連結的優惠碼，" : ""}已套用於：${matchedItems
              .map((item) => item.name)
              .join("、")}`,
          ok: true,
          show: true,
        });

      } else {
        if (auto) return;
        setCouponMsg({
          text:
            formatApiError(data.err) ||
            "優惠碼無效或已過期",
          ok: false,
          show: true,
        });
      }

    } catch (err) {
      if (auto) return;
      setCouponMsg({
        text:
          "驗證失敗，請稍後再試",
        ok: false,
        show: true,
      });

    } finally {
      setCouponLoading(false);
    }
  };

  const handleApplyCoupon = () => applyCouponCode(couponCode);

  // 從 KOC 推廣連結進站的消費者（見 kocRef.js，30 天內有效），結帳時自動帶入優惠碼。
  // 每次進入結帳頁只自動套用一次；消費者自己移除後不會再套回去。
  const autoAppliedRef = useRef(false);
  useEffect(() => {
    if (autoAppliedRef.current || appliedCoupon || !userId) return;
    if (normalizedCartItems.length === 0) return;
    const refCode = getKocRef();
    if (!refCode) return;
    autoAppliedRef.current = true;
    applyCouponCode(refCode, { auto: true });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [normalizedCartItems, appliedCoupon, userId]);

  const handleRemoveCoupon = () => {
    setAppliedCoupon(null);

    setCouponMsg({
      text: "",
      ok: false,
      show: false,
    });
  };

  // ============================
  // 建立訂單 + 付款
  // ============================
  const handlePay = async () => {
    if (!isLoggedIn) {
      onGoToLogin?.();
      return;
    }

    if (!receiverNameValid) {
      setPayError("收件人姓名格式不正確：中文請輸入 2～5 個字，英文請輸入 4～10 個字元。");
      return;
    }

    if (!recipientPhoneValid) {
      setPayError("請輸入 09 開頭的 10 碼手機號碼。");
      return;
    }

    if (shippingMethod === "home" && !homeAddressValid) {
      setPayError("請完整填寫宅配地址。");
      return;
    }

    if (shippingMethod === "cvs" && !selectedStore?.store_id) {
      setPayError("請先選擇 7-ELEVEN 取貨門市。");
      return;
    }

    if (!canPay) {
      return;
    }

    setSubmitState("loading");
    setPayError("");

    const token =
      localStorage.getItem("token");

    const orderItems =
      normalizedCartItems.map(
        (item) => ({
          Product_id:
            item.productId ??
            item.Product_id ??
            item.product_id ??
            item.id,

          Quantity:
            item.qty ??
            item.quantity ??
            item.Quantity ??
            1,
        })
      );

    try {
      const orderRes = await fetch(
        `${API_BASE_URL}/api/consumer/order/create`,
        {
          method: "POST",

          headers: {
            "Content-Type":
              "application/json",

            Authorization:
              `Bearer ${token}`,
          },

          body: JSON.stringify({
            User_id: userId,

            total_amount: grandTotal,

            Promotion_code:
              appliedCoupon
                ? appliedCoupon.code
                : null,

            recipient: recipient,

            recipient_phone:
              recipientPhone,

            recipient_address:
              shippingMethod === "home"
                ? recipientAddress
                : "",

            recipient_postal_code:
              shippingMethod === "home"
                ? recipientPostalCode.trim()
                : "",

            recipient_city:
              shippingMethod === "home"
                ? recipientCity.trim()
                : "",

            recipient_district:
              shippingMethod === "home"
                ? recipientDistrict.trim()
                : "",

            shipping_method:
              shippingMethod,

            logistics_type:
              shippingMethod === "cvs"
                ? "CVS"
                : "HOME",

            logistics_sub_type:
              shippingMethod === "cvs"
                ? (
                    selectedStore?.logistics_sub_type
                    || "UNIMARTC2C"
                  )
                : "TCAT",

            store_id:
              shippingMethod === "cvs"
                ? selectedStore?.store_id
                : null,

            store_name:
              shippingMethod === "cvs"
                ? selectedStore?.store_name
                : null,

            store_address:
              shippingMethod === "cvs"
                ? selectedStore?.store_address
                : null,

            items: orderItems,
          }),
        }
      );

      const orderData =
        await orderRes.json();

      if (!orderRes.ok) {
        throw new Error(
          orderData.err ||
          "建立訂單失敗"
        );
      }

      const orderId =
        orderData.Order_id ||
        orderData.orderId;

      // GA4：訂單建立成功、即將進入付款流程，視為 begin_checkout
      if (typeof window.gtag === 'function') {
        window.gtag('event', 'begin_checkout', {
          currency: 'TWD',
          value: grandTotal,
          coupon: appliedCoupon ? appliedCoupon.code : undefined,
          link_ref: getKocRef(),
          items: normalizedCartItems.map((item) => ({
            item_id: String(item.productId ?? item.Product_id ?? item.product_id ?? item.id),
            item_name: item.name ?? item.productName ?? '',
            price: item.price ?? 0,
            quantity: item.qty ?? item.quantity ?? item.Quantity ?? 1,
          })),
        });
      }

      if (method === "card") {
        const paymentRes = await fetch(`${API_BASE_URL}/api/payments/create/`, {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            Authorization: `Bearer ${token}`,
          },
          body: JSON.stringify({ Order_id: orderId }),
        });
        const paymentData = await paymentRes.json();
        if (!paymentRes.ok || !paymentData.success) {
          throw new Error(paymentData.err || "建立綠界付款失敗");
        }

        submitEcpayForm(paymentData);
        return; 
      }

      const txRes = await fetch(
        `${API_BASE_URL}/api/consumer/transaction/create`,
        {
          method: "POST",

          headers: {
            "Content-Type":
              "application/json",
          },

          body: JSON.stringify({
            wallet_type: "koc",

            Wallets_id: 1,

            Type: "pay",

            Amount:
              Math.round(grandTotal),

            Reference_type:
              "order",

            Reference_id:
              orderId,
          }),
        }
      );

      const txData =
        await txRes
          .json()
          .catch(() => ({}));

      await fetch(
        `${API_BASE_URL}/api/consumer/payment/update`,
        {
          method: "POST",

          headers: {
            "Content-Type":
              "application/json",

            Authorization:
              `Bearer ${token}`,
          },

          body: JSON.stringify({
            Order_id:
              orderId,

            payment_method:
              method,

            payment_status:
              "paid",

            transaction_id:
              txData.Transaction_ID,
          }),
        }
      );

      await fetch(
        `${API_BASE_URL}/api/consumer/payments/result`,
        {
          method: "POST",

          headers: {
            "Content-Type":
              "application/json",

            Authorization:
              `Bearer ${token}`,
          },

          body: JSON.stringify({
            Order_id:
              orderId,

            payment_status:
              "paid",
          }),
        }
      );

      // GA4：轉帳／貨到付款不會經過綠界付款結果頁（PaymentResultPage），
      // 在這裡標記為已付款後直接送 purchase，否則這些訂單只會被算成「開始結帳」
      if (typeof window.gtag === 'function') {
        window.gtag('event', 'purchase', {
          transaction_id: String(orderId),
          currency: 'TWD',
          value: grandTotal,
          coupon: appliedCoupon ? appliedCoupon.code : undefined,
          link_ref: getKocRef(),
          payment_type: method,
          items: normalizedCartItems.map((item) => ({
            item_id: String(item.productId ?? item.Product_id ?? item.product_id ?? item.id),
            item_name: item.name ?? item.productName ?? '',
            price: item.price ?? 0,
            quantity: item.qty ?? item.quantity ?? item.Quantity ?? 1,
          })),
        });
      }

      for (
        const item
        of normalizedCartItems
      ) {
        const cartItemId =
          item.cartItemId ??
          item.id;

        if (
          !cartItemId ||
          item.buyNow
        ) {
          continue;
        }

        await fetch(
          `${API_BASE_URL}/api/consumer/cart/item/delete`,
          {
            method: "DELETE",

            headers: {
              "Content-Type":
                "application/json",
            },

            body: JSON.stringify({
              Cart_item_id:
                cartItemId,
            }),
          }
        ).catch(() => {});
      }

      setSubmitState("success");

      setTimeout(() => {
        setSubmitState("idle");

        onPaid?.({
          orderId,
        });
      }, 2000);

    } catch (err) {
      setSubmitState("error");

      setPayError(
        getErrorMessage(err, "付款失敗，請再試一次")
      );

      setTimeout(() => {
        setSubmitState("idle");
      }, 3000);
    }
  };

  const badgeText =
    METHODS.find(
      (item) =>
        item.key === method
    )?.label ?? "信用卡";

  return (
    <div className="min-h-screen bg-cream text-ink font-display">

      <div className="mx-auto max-w-[1000px] px-4 md:px-6 pb-12 md:pb-20 pt-6 md:pt-12">
        
        {/* 🌟 獨立抽出來的返回按鈕，永遠在最上方 */}
        <button
          type="button"
          onClick={() => onBack?.()}
          className="mb-4 md:mb-6 flex items-center gap-1.5 md:gap-2 text-muted hover:text-ink transition-colors font-bold text-xs md:text-sm group w-fit"
        >
          <svg
            viewBox="0 0 24 24"
            className="h-3.5 w-3.5 md:h-4 md:w-4 transition-transform group-hover:-translate-x-1"
            fill="none"
            stroke="currentColor"
            strokeWidth="2"
          >
            <path d="M19 12H5" />
            <path d="M12 5l-7 7 7 7" />
          </svg>
          返回購物車
        </button>

        {/* 網格區塊 */}
        <div className="grid grid-cols-1 lg:grid-cols-[1fr_320px] gap-8 md:gap-10 lg:gap-14 items-start">
          
          {/* ================= RIGHT (手機版改放上方) ================= */}
          <aside className="lg:sticky lg:top-20 order-1 lg:order-2">

            <div className="rounded-[1.25rem] md:rounded-[16px] border border-edge bg-white p-5 md:p-7 shadow-sm">

              <div className="relative inline-block font-['DM_Serif_Display'] text-xl md:text-[22px] mb-4 md:mb-6">

                付款詳情

                <span className="absolute left-0 -bottom-1 h-[2px] w-7 rounded bg-gold" />

              </div>

              <div className="text-[13px] text-muted">

                {normalizedCartItems.map(
                  (item, idx) => {

                    const baseSubtotal =
                      item.price *
                      item.qty;

                    const discountedSubtotal =
                      getItemDiscountedSubtotal(
                        item
                      );

                    const hasDiscount =
                      discountedSubtotal <
                      baseSubtotal;

                    return (
                      <div
                        key={idx}
                        className="flex items-start justify-between py-2 md:py-2.5 gap-2"
                      >

                        <span className="leading-snug">
                          {item.name} <span className="whitespace-nowrap">× {item.qty}</span>
                        </span>

                        <span className="font-mono text-ink whitespace-nowrap">

                          {hasDiscount && (
                            <span className="line-through text-muted mr-2">

                              {formatNTD(
                                baseSubtotal
                              )}

                            </span>
                          )}

                          {formatNTD(
                            discountedSubtotal
                          )}

                        </span>

                      </div>
                    );
                  }
                )}

                <div className="flex items-center justify-between border-b border-t border-edge py-2 md:py-2.5 mt-2">

                  <span>
                    運費
                  </span>

                  <span className="font-mono text-ink">

                    {formatNTD(
                      shippingAmount
                    )}

                  </span>

                </div>

                <div className="flex items-center justify-between py-2 md:py-2.5">

                  <span>
                    優惠碼已折抵（已反映於商品金額）
                  </span>

                  <span
                    className={`font-mono ${
                      couponDiscount > 0
                        ? "text-[#6BBF6B]"
                        : "text-muted"
                    }`}
                  >

                    {couponDiscount > 0
                      ? `−${formatNTD(
                          couponDiscount
                        )}`
                      : "NT$0"}

                  </span>

                </div>

              </div>

              {/* 優惠碼 */}
              <div className="mt-4 border-t border-edge pt-4">

                <label className="mb-2 block text-[11px] tracking-[0.1em] uppercase text-muted">
                  輸入優惠碼
                </label>

                {appliedCoupon ? (

                  <div className="flex items-center justify-between rounded-[10px] border border-[#6BBF6B] bg-[#F0FBF0] px-4 py-2.5">

                    <div>

                      <div className="font-mono text-[13px] font-bold text-[#6BBF6B]">
                        {appliedCoupon.code}
                      </div>

                      <div className="text-[11px] text-muted">

                        適用於：

                        {appliedCoupon.matchedItemNames.join(
                          "、"
                        )}

                      </div>

                    </div>

                    <button
                      type="button"
                      onClick={
                        handleRemoveCoupon
                      }
                      className="text-[11px] text-muted underline hover:text-brand"
                    >
                      移除
                    </button>

                  </div>

                ) : (

                  <div className="flex gap-2">

                    <input
                      value={
                        couponCode
                      }
                      onChange={(e) =>
                        setCouponCode(
                          e.target.value.toUpperCase()
                        )
                      }
                      placeholder="輸入優惠碼"
                      className="flex-1 w-full rounded-[10px] border-[1.5px] border-edge bg-white px-3 md:px-4 py-2 md:py-2.5 font-mono text-[13px] outline-none focus:border-ink tracking-[0.08em]"
                    />

                    <button
                      type="button"
                      onClick={
                        handleApplyCoupon
                      }
                      disabled={
                        couponLoading ||
                        !couponCode.trim()
                      }
                      className="rounded-[10px] bg-brand px-4 md:px-2.5 py-2 md:py-2.5 text-[12px] font-bold text-white transition-colors hover:bg-brand-dark disabled:opacity-50 disabled:cursor-not-allowed whitespace-nowrap"
                    >

                      {couponLoading
                        ? "驗證中"
                        : "套用"}

                    </button>

                  </div>
                )}

                {couponMsg.show && (

                  <p
                    className={`mt-2 text-[12px] font-bold ${
                      couponMsg.ok
                        ? "text-[#6BBF6B]"
                        : "text-brand"
                    }`}
                  >

                    {couponMsg.text}

                  </p>

                )}

              </div>

              {/* 總額 */}
              <div className="mt-4 flex items-center justify-between rounded-[10px] bg-cream px-4 py-3 md:py-3.5">

                <div className="text-xs md:text-[13px] font-bold text-ink">

                  總付款金額{" "}

                  <span className="ml-1 text-[10px] md:text-[11px] font-normal text-muted">
                    (TWD)
                  </span>

                </div>

                <div className="font-mono text-base md:text-[18px] font-bold text-ink">

                  {formatNTD(
                    grandTotal
                  )}

                </div>

              </div>

              <div className="mt-4 md:mt-5 border-t border-edge pt-3 md:pt-4 flex items-center gap-1.5 md:gap-2 text-[10px] md:text-[11px] tracking-[0.05em] text-muted">

                <span className="text-[#6BBF6B]">
                  <ShieldIcon />
                </span>

                SSL 加密安全付款保障

              </div>

            </div>

          </aside>


          {/* ================= LEFT (手機版改放下方) ================= */}
          <div className="order-2 lg:order-1">

            <h1 className="font-['DM_Serif_Display'] text-3xl md:text-[40px] leading-none mb-5 md:mb-7">
              結帳
            </h1>

            {!isLoggedIn && (
              <div className="mb-5 md:mb-7 flex flex-col md:flex-row md:items-center justify-between gap-3 md:gap-4 rounded-[14px] border-[1.5px] border-brand bg-[#FBEAE3] px-4 md:px-5 py-3 md:py-4">

                <span className="text-xs md:text-[14px] text-ink">
                  需要登入會員才能結帳，目前不提供訪客結帳。
                </span>

                <button
                  type="button"
                  onClick={() =>
                    onGoToLogin?.()
                  }
                  className="w-full md:w-auto whitespace-nowrap rounded-lg md:rounded-full bg-brand px-5 py-2.5 md:py-2 text-xs md:text-[13px] font-bold text-white transition-colors hover:bg-brand-dark"
                >
                  前往登入
                </button>

              </div>
            )}

            <div className="h-px bg-edge mb-5 md:mb-7" />

            {/* ================= 配送資訊 ================= */}
            <div className="mb-5 md:mb-7">

              <div className="text-base md:text-[18px] font-bold mb-4 md:mb-5">
                配送資訊
              </div>

              {/* 配送方式 */}
              <div className="mb-4 md:mb-5">

                <label className="mb-2 block text-[10px] md:text-[11px] tracking-[0.1em] uppercase text-muted">
                  配送方式
                </label>

                <div className="flex gap-2.5 md:gap-3">

                  <button
                    type="button"
                    onClick={() =>
                      setShippingMethod(
                        "home"
                      )
                    }
                    className={`flex-1 md:flex-none rounded-xl md:rounded-full border-[1.5px] px-4 py-2.5 md:px-5 md:py-2.5 text-xs md:text-[13px] transition-all ${
                      shippingMethod === "home"
                        ? "border-ink bg-ink text-white"
                        : "border-edge bg-white text-muted hover:border-ink hover:text-ink"
                    }`}
                  >
                    宅配
                  </button>

                  <button
                    type="button"
                    onClick={() =>
                      setShippingMethod(
                        "cvs"
                      )
                    }
                    className={`flex-1 md:flex-none rounded-xl md:rounded-full border-[1.5px] px-4 py-2.5 md:px-5 md:py-2.5 text-xs md:text-[13px] transition-all ${
                      shippingMethod === "cvs"
                        ? "border-ink bg-ink text-white"
                        : "border-edge bg-white text-muted hover:border-ink hover:text-ink"
                    }`}
                  >
                    超商取貨
                  </button>

                </div>

              </div>

              {/* 收件人姓名 */}
              <div className="mb-4">

                <label className="mb-2 block text-[10px] md:text-[11px] tracking-[0.1em] uppercase text-muted">
                  收件人姓名
                </label>

                <input
                  value={recipient}
                  onChange={(e) =>
                    setRecipient(
                      e.target.value.slice(0, 10)
                    )
                  }
                  maxLength={10}
                  placeholder="中文 2～5 字，英文 4～10 字元"
                  className={`w-full rounded-[10px] border-[1.5px] px-3.5 md:px-4 py-3 md:py-[13px] text-xs md:text-sm outline-none transition-colors ${
                    recipient.trim() && receiverNameValid
                      ? "border-[#6BBF6B] bg-white"
                      : recipient.trim() && !receiverNameValid
                      ? "border-brand bg-white"
                      : "border-edge bg-slate-100 focus:border-ink focus:bg-white"
                  }`}
                />

                <p
                  className={`mt-1.5 md:mt-2 text-[10px] md:text-[11px] ${
                    recipient.trim() && !receiverNameValid
                      ? "font-bold text-brand"
                      : "text-muted"
                  }`}
                >
                  收件人姓名需為中文 2～5 個字，或英文 4～10 個字元。
                </p>

              </div>

              {/* 收件人電話 */}
              <div className="mb-4">

                <label className="mb-2 block text-[10px] md:text-[11px] tracking-[0.1em] uppercase text-muted">
                  收件人電話
                </label>

                <input
                  value={
                    recipientPhone
                  }
                  onChange={(e) =>
                    setRecipientPhone(
                      e.target.value
                        .replace(/\D/g, "")
                        .slice(0, 10)
                    )
                  }
                  inputMode="tel"
                  maxLength={10}
                  placeholder="請輸入 09 開頭的 10 碼手機號碼"
                  className={`w-full rounded-[10px] border-[1.5px] px-3.5 md:px-4 py-3 md:py-[13px] text-xs md:text-sm outline-none transition-colors ${
                    recipientPhoneValid
                      ? "border-[#6BBF6B] bg-white"
                      : "border-edge bg-slate-100 focus:border-ink focus:bg-white"
                  }`}
                />

              </div>

              {/* ================= 宅配 ================= */}
              {shippingMethod === "home" ? (

                <div className="mb-4 space-y-4">

                  <div className="grid grid-cols-2 sm:grid-cols-2 gap-3 md:gap-4">

                    <div>
                      <label className="mb-2 block text-[10px] md:text-[11px] tracking-[0.1em] uppercase text-muted">
                        縣市
                      </label>

                      <select
                        value={recipientCity}
                        onChange={handleRecipientCityChange}
                        className={`w-full rounded-[10px] border-[1.5px] px-3.5 md:px-4 py-3 md:py-[13px] text-xs md:text-sm outline-none transition-colors appearance-none ${
                          recipientCity
                            ? "border-[#6BBF6B] bg-white"
                            : "border-edge bg-slate-100 focus:border-ink focus:bg-white"
                        }`}
                      >
                        <option value="">請選擇縣市</option>

                        {TAIWAN_CITIES.map(city => (
                          <option key={city} value={city}>
                            {city}
                          </option>
                        ))}
                      </select>
                    </div>

                    <div>
                      <label className="mb-2 block text-[10px] md:text-[11px] tracking-[0.1em] uppercase text-muted">
                        鄉鎮市區
                      </label>

                      <select
                        value={recipientDistrict}
                        onChange={handleRecipientDistrictChange}
                        disabled={!recipientCity}
                        className={`w-full rounded-[10px] border-[1.5px] px-3.5 md:px-4 py-3 md:py-[13px] text-xs md:text-sm outline-none transition-colors disabled:cursor-not-allowed disabled:opacity-60 appearance-none ${
                          recipientDistrict
                            ? "border-[#6BBF6B] bg-white"
                            : "border-edge bg-slate-100 focus:border-ink focus:bg-white"
                        }`}
                      >
                        <option value="">
                          {recipientCity
                            ? "請選擇"
                            : "請先選擇縣市"}
                        </option>

                        {recipientDistrictOptions.map(item => (
                          <option
                            key={`${item.district}-${item.postalCode}`}
                            value={item.district}
                          >
                            {item.district}
                          </option>
                        ))}
                      </select>
                    </div>

                  </div>

                  <div>
                    <label className="mb-2 block text-[10px] md:text-[11px] tracking-[0.1em] uppercase text-muted">
                      郵遞區號
                    </label>

                    <input
                      value={recipientPostalCode}
                      readOnly
                      placeholder="選擇鄉鎮市區後帶入"
                      className={`w-full rounded-[10px] border-[1.5px] px-3.5 md:px-4 py-3 md:py-[13px] text-xs md:text-sm outline-none ${
                        recipientPostalCode
                          ? "border-[#6BBF6B] bg-mist"
                          : "border-edge bg-slate-100"
                      }`}
                    />
                  </div>

                  <div>
                    <label className="mb-2 block text-[10px] md:text-[11px] tracking-[0.1em] uppercase text-muted">
                      詳細地址
                    </label>

                    <input
                      value={recipientAddress}
                      onChange={(e) =>
                        setRecipientAddress(
                          e.target.value
                        )
                      }
                      placeholder="例如 光復路二段100號"
                      className={`w-full rounded-[10px] border-[1.5px] px-3.5 md:px-4 py-3 md:py-[13px] text-xs md:text-sm outline-none transition-colors ${
                        recipientAddress.trim()
                          ? "border-[#6BBF6B] bg-white"
                          : "border-edge bg-slate-100 focus:border-ink focus:bg-white"
                      }`}
                    />
                  </div>

                </div>

              ) : (

                /* ================= 超商取貨 ================= */
                <div className="mb-4">

                  <label className="mb-2 block text-[10px] md:text-[11px] tracking-[0.1em] uppercase text-muted">
                    取貨門市
                  </label>

                  {!selectedStore ? (

                    <button
                      type="button"
                      onClick={
                        handleSelectStore
                      }
                      className="w-full rounded-[10px] border-[1.5px] border-edge bg-white px-3.5 md:px-4 py-3 md:py-[13px] text-left text-xs md:text-sm transition-colors hover:border-ink"
                    >

                      <div className="font-bold text-ink">
                        選擇 7-ELEVEN 取貨門市
                      </div>

                      <div className="mt-1 text-[11px] md:text-[12px] text-muted">
                        點擊後將開啟綠界超商選店
                      </div>

                    </button>

                  ) : (

                    <div className="rounded-[12px] border-[1.5px] border-[#6BBF6B] bg-white p-3.5 md:p-4">

                      <div className="flex items-start justify-between gap-3 md:gap-4">

                        <div>

                          <div className="mb-1 flex items-center gap-1.5 md:gap-2 text-sm md:text-[14px] font-bold text-ink">

                            <span className="flex h-4 w-4 md:h-5 md:w-5 items-center justify-center rounded-full bg-[#6BBF6B] text-white">
                              <CheckIcon className="h-2.5 w-2.5 md:h-3 md:w-3" />
                            </span>

                            7-ELEVEN{" "}
                            {selectedStore.store_name}

                          </div>

                          <div className="mt-2 text-[11px] md:text-[12px] text-muted">
                            門市代號：
                            {selectedStore.store_id}
                          </div>

                          <div className="mt-1 text-[11px] md:text-[12px] leading-5 text-muted pr-2">
                            {selectedStore.store_address}
                          </div>

                        </div>

                        <button
                          type="button"
                          onClick={
                            handleSelectStore
                          }
                          className="whitespace-nowrap text-[11px] md:text-[12px] font-bold text-brand hover:underline shrink-0"
                        >
                          更換門市
                        </button>

                      </div>

                    </div>
                  )}

                </div>
              )}

            </div>

            <div className="h-px bg-edge mb-5 md:mb-7" />

            {/* ================= 支付方式 ================= */}
            <div className="flex items-center justify-between mb-4 md:mb-5">

              <div className="text-base md:text-[18px] font-bold">
                支付方式
              </div>

              <span className="rounded-full bg-ink px-3 py-1 text-[10px] md:text-[12px] tracking-[0.06em] text-cream font-mono">
                {badgeText}
              </span>

            </div>

            <div className="flex flex-wrap gap-2 md:gap-2.5 mb-5 md:mb-7">

              {METHODS.map(
                ({
                  key,
                  label,
                  Icon,
                }) => {

                  const active =
                    method === key;

                  return (
                    <button
                      key={key}
                      type="button"
                      onClick={() =>
                        setMethod(key)
                      }
                      className={`flex-1 sm:flex-none inline-flex items-center justify-center sm:justify-start gap-1.5 md:gap-2 rounded-xl md:rounded-full border-[1.5px] px-3 md:px-4 py-2 md:py-[9px] text-[12px] md:text-[13px] transition-all ${
                        active
                          ? "border-ink bg-cream text-ink"
                          : "border-edge bg-white text-muted hover:text-ink"
                      }`}
                    >
                      <Icon />
                      <span className="whitespace-nowrap">{label}</span>
                    </button>
                  );
                }
              )}

            </div>

            {method === "card" && (
              <div className="mb-6 md:mb-7 flex items-start gap-2.5 md:gap-3 rounded-[12px] md:rounded-[14px] border-[1.5px] border-edge bg-cream px-4 md:px-5 py-3 md:py-4">
                <span className="mt-0.5 shrink-0 text-[#6BBF6B]">
                  <ShieldIcon />
                </span>
                <p className="text-[11px] md:text-[13px] text-muted leading-relaxed">
                  按下「確認並支付」後會導向綠界金流的安全刷卡頁面填寫卡片資訊，本頁不會收集您的卡號。
                </p>
              </div>
            )}

            {/* ================= Submit ================= */}
            <button
              type="button"
              onClick={
                handlePay
              }
              disabled={
                !canPay ||
                submitState ===
                  "success" ||
                submitState ===
                  "loading"
              }
              className={`w-full md:w-auto inline-flex items-center justify-center gap-2 rounded-xl md:rounded-full px-6 md:px-9 py-3.5 md:py-[15px] text-sm md:text-[16px] tracking-[0.05em] transition-all mt-4 md:mt-0
                ${
                  !canPay ||
                  submitState ===
                    "success" ||
                  submitState ===
                    "loading"
                    ? "opacity-80"
                    : "hover:-translate-y-[1px]"
                }
                ${
                  submitState ===
                  "success"
                    ? "bg-[#6BBF6B] text-cream"
                    : submitState ===
                      "error"
                    ? "bg-brand text-cream"
                    : "bg-brand text-white hover:bg-brand-dark"
                }`}
            >

              {submitState ===
              "success" ? (

                <>
                  <CheckIcon className="h-4 w-4 md:h-[18px] md:w-[18px]" />
                  付款成功！
                </>

              ) : submitState ===
                "loading" ? (

                <>
                  處理中...
                </>

              ) : submitState ===
                "error" ? (

                <>
                  {payError ||
                    "付款失敗，請再試一次"}
                </>

              ) : (

                <>
                  確認並支付
                  <ArrowRightIcon className="h-4 w-4 md:h-[18px] md:w-[18px]" />
                </>

              )}

            </button>

            {!isLoggedIn ? (

              <p className="mt-3 text-[11px] md:text-[12px] text-brand font-bold text-center md:text-left">
                請先登入會員才能結帳。
              </p>

            ) : !shippingValid ? (

              <p className="mt-3 text-[11px] md:text-[12px] text-muted text-center md:text-left">

                {!receiverNameValid
                  ? "收件人姓名需為中文 2～5 個字，或英文 4～10 個字元。"
                  : shippingMethod === "home"
                  ? "請填寫 09 開頭手機號碼，選擇縣市與鄉鎮市區，並填寫詳細地址。"
                  : "請填寫 09 開頭手機號碼，並選擇取貨門市。"}

              </p>

            ) : null}

          </div>
        </div>

      </div>

    </div>
  );
}