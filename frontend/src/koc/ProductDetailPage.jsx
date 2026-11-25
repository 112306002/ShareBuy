import { API_BASE_URL } from '../config';
import React, { useState, useEffect } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { ArrowLeft, Heart, ShoppingBag, Store, ChevronLeft, ChevronRight, MessageCircle, Lock, Truck } from 'lucide-react';
import api from '../api/index';
import { trackAddToCart } from '../analytics';
import ProductBriefFiles from '../ProductBriefFiles';
import CollapsibleContent from '../CollapsibleContent';
import { quantityUnitPrice } from '../shopping/quantityPrice';
import { couponDiscountText } from './couponDiscount';

// 商品選項按鈕（一層、兩層共用）：售完的灰掉、劃線、不能點
function OptionButton({ label, active, soldOut, onClick }) {
  return (
    <button
      type="button"
      disabled={soldOut}
      onClick={onClick}
      className={`max-w-full rounded-full border px-4 py-2 text-xs md:text-sm font-bold transition-colors [overflow-wrap:anywhere] ${
        active ? 'border-ink bg-ink text-white'
          : soldOut ? 'border-edge bg-mist text-muted/60 line-through cursor-not-allowed'
            : 'border-edge bg-white text-ink hover:border-ink'
      }`}
    >
      {label}{soldOut ? '（售完）' : ''}
    </button>
  );
}

export default function ProductDetailPage({
  onBack, onGoCart, onBuyNow, onAddToCart, userRole, onNavigate, product,
}) {
  const navigate = useNavigate();
  const [toastMsg, setToastMsg] = useState("");
  const [quantity, setQuantity] = useState(1);
  const [activeTab, setActiveTab] = useState('description');
  const [relatedProducts, setRelatedProducts] = useState([]);
  const [campaignData, setCampaignData] = useState(null);
  const [isFavorited, setIsFavorited] = useState(false);

  const [productDetail, setProductDetail] = useState(null);
  // 商品頁輪播照片與選項（例如顏色）：從商品詳情 API 拿，列表傳進來的資料沒有這些
  const [images, setImages] = useState([]);
  const [activeImage, setActiveImage] = useState(0);
  const [optionLabel, setOptionLabel] = useState("");
  // 第二層選項名稱（例如「尺寸」）：有值就是兩層選項，每個 option 是一種組合（value1 × value2）
  const [optionLabel2, setOptionLabel2] = useState("");
  const [options, setOptions] = useState([]);
  const [selectedOptionId, setSelectedOptionId] = useState(null);
  const [selectedValue1, setSelectedValue1] = useState(null);
  const [selectedValue2, setSelectedValue2] = useState(null);
  const twoLevel = Boolean(optionLabel2);
  const values1 = [...new Set(options.map(option => option.value1 || option.name))];
  const values2 = twoLevel ? [...new Set(options.map(option => option.value2).filter(Boolean))] : [];
  const comboOf = (value1, value2) =>
    options.find(option => (option.value1 || option.name) === value1 && option.value2 === value2) || null;
  // 選了選項就跳到廠商指定的照片（照片跟著第一層走）；沒指定的選項照片不動
  const showImageOf = value1 => {
    const imageUrl = options.find(option => (option.value1 || option.name) === value1 && option.image_url)?.image_url;
    const index = imageUrl ? images.indexOf(imageUrl) : -1;
    if (index >= 0) setActiveImage(index);
  };
  const selectedOption = twoLevel
    ? comboOf(selectedValue1, selectedValue2)
    : options.find(option => option.option_id === selectedOptionId) || null;
  // 實際單價：選好選項就用選項的售價（選項可以有不同售價），還沒選用商品售價
  const basePrice = selectedOption?.price ?? productDetail?.rawPrice ?? 0;
  // 買多優惠：達到件數就換成級距的單價
  const quantityPrices = productDetail?.quantityPrices || [];
  const unitPrice = quantityUnitPrice(basePrice, quantityPrices, Number(quantity) || 1);
  // 價格顯示：選好選項顯示那個價格；各選項價格不同又還沒選時顯示範圍
  const priceDisplay = (() => {
    if (!productDetail) return '';
    if (unitPrice !== basePrice) return `NTD$ ${unitPrice}`;
    if (selectedOption) return `NTD$ ${selectedOption.price}`;
    const { priceMin, priceMax } = productDetail;
    // 買多優惠有自己的級距說明，這裡還是顯示買一件的價格；範圍只給選項不同價的商品用
    if (!quantityPrices.length && priceMin && priceMax && priceMax > priceMin) return `NTD$ ${priceMin} – ${priceMax}`;
    return productDetail.price;
  })();
  const hasOptions = options.length > 0;
  // 每筆訂單最少要買幾件（同商品不同選項合併計算）；沒有選項時數量不能低於它
  const minOrderQuantity = productDetail?.minOrderQuantity || 1;
  const quantityFloor = hasOptions ? 1 : minOrderQuantity;
  // 有選項時，庫存看選到的那個選項；還沒選就看全部加總
  const availableStock = hasOptions
    ? (selectedOption ? selectedOption.stock : options.reduce((sum, option) => sum + option.stock, 0))
    : (productDetail?.stock ?? 0);

  useEffect(() => {
    window.scrollTo(0, 0);

    // 拉所有商品作為推薦
    fetch(`${API_BASE_URL}/api/consumer/products`)
      .then(res => res.json())
      .then(data => {
        if (Array.isArray(data)) {
          // 排除當前商品，取前4筆
          const filtered = data
            .filter(p => p.Product_id !== productDetail?.id)
            .sort(() => Math.random() - 0.5)
            .slice(0, 4)
            .map((p, i) => ({
              id: p.Product_id,
              name: p.Product_name,
              price: `NTD$ ${p.discounted_price || p.price}`,
              gradient: ["linear-gradient(135deg,#C4C8D4,#A8AEBB)", "linear-gradient(135deg,#C8D4C4,#B0BBA8)", "linear-gradient(135deg,#D4C8C0,#B8ACA4)", "linear-gradient(135deg,#C0C8D4,#A4ACB8)"][i % 4],
              raw: p,
            }));
          setRelatedProducts(filtered);
        }
      })
      .catch(() => { });

    if (product) {
      setProductDetail({
        id: product.Product_id,
        name: product.Product_name,
        price: `NTD$ ${product.discounted_price || product.price}`,
        rawPrice: Number(product.discounted_price || product.price) || 0,
        stock: Number(product.stock ?? 0),
        description: product.description || "",
        vendorId: product.Vendor_id || "",
        vendorName: product.Vendor_name || product.Vendor_id || "",
        promoDesc: "",
        gradient: product.gradient || "linear-gradient(135deg,#D8D4CC,#C4BDB4)",
        imageUrl: product.image_url || "",
        status: product.status || "active",
        minOrderQuantity: Number(product.min_order_quantity) || 1,
        // 廠商設定運費由廠商付：這個商品消費者免運
        vendorPaysShipping: Boolean(product.vendor_pays_shipping),
      });
    }
  }, [product]);

  useEffect(() => {
    setImages(product?.image_url ? [product.image_url] : []);
    setActiveImage(0);
    setQuantity(1);
    setOptions([]);
    setOptionLabel("");
    setOptionLabel2("");
    setSelectedOptionId(null);
    setSelectedValue1(null);
    setSelectedValue2(null);
    if (!product?.Product_id) return;

    let cancelled = false;
    fetch(`${API_BASE_URL}/api/consumer/product/detail?Product_id=${product.Product_id}`)
      .then(res => (res.ok ? res.json() : null))
      .then(data => {
        if (cancelled || !data) return;
        if (Array.isArray(data.image_urls) && data.image_urls.length) setImages(data.image_urls);
        setOptions(Array.isArray(data.options) ? data.options : []);
        setOptionLabel(data.option_label || "");
        setOptionLabel2(data.option_label2 || "");
        setProductDetail(prev => (prev ? {
          ...prev,
          priceMin: data.price_min,
          priceMax: data.price_max,
          quantityPrices: Array.isArray(data.quantity_prices) ? data.quantity_prices : [],
          stock: Number(data.stock ?? prev.stock),
          description: data.description ?? prev.description,
          descriptionFiles: Array.isArray(data.description_files) ? data.description_files : [],
          minOrderQuantity: Number(data.min_order_quantity) || 1,
          vendorPaysShipping: Boolean(data.vendor_pays_shipping),
        } : prev));
        // 沒有選項的商品，數量直接從最低購買數量起跳；有選項的不同選項可以合併計算，交給結帳時檢查
        if (!(Array.isArray(data.options) && data.options.length)) {
          setQuantity(q => Math.max(q, Number(data.min_order_quantity) || 1));
        }
      })
      .catch(() => { });
    return () => { cancelled = true; };
  }, [product?.Product_id, product?.image_url]);

  const requireOption = () => {
    if (hasOptions && !selectedOption) {
      const missing = twoLevel
        ? [!selectedValue1 && optionLabel, !selectedValue2 && optionLabel2].filter(Boolean).join("、")
        : optionLabel;
      showToast(`請先選擇${missing || "商品選項"}`);
      return false;
    }
    if (selectedOption && selectedOption.stock < (Number(quantity) || 1)) {
      showToast(`${selectedOption.name} 庫存只剩 ${selectedOption.stock} 件`);
      return false;
    }
    return true;
  };

  // 依實際登入的使用者，向後端查詢這個商品是否已在收藏清單內
  useEffect(() => {
    const userId = localStorage.getItem("userId");
    if (userRole === 'guest' || !userId || !productDetail?.id) return;

    let cancelled = false;
    fetch(`${API_BASE_URL}/api/consumer/wishlist/view?User_id=${userId}`)
      .then(res => res.json())
      .then(data => {
        if (cancelled || !Array.isArray(data)) return;
        setIsFavorited(data.some(item => String(item.Product_id) === String(productDetail?.id)));
      })
      .catch(() => { });

    return () => { cancelled = true; };
  }, [productDetail?.id, userRole]);

  useEffect(() => {
    if (!product?.Product_id) {
      setCampaignData(null);
      return;
    }

    let cancelled = false;

    const fetchCampaign = async () => {
      try {
        // 用帶登入 token 的 api 呼叫：後端依登入者判斷能不能看優惠折扣
        const res = await api.get('/consumer/product/campaign', {
          params: { Product_id: product.Product_id },
        });
        const data = res.data;
        if (!cancelled) {
          setCampaignData(data?.campaign_id ? data : null);
        }
      } catch (err) {
        console.error("取得商品活動失敗：", err);
        if (!cancelled) setCampaignData(null);
      }
    };

    fetchCampaign();

    return () => {
      cancelled = true;
    };
  }, [product?.Product_id, userRole]);

  const showToast = (msg) => {
    setToastMsg(msg);
    setTimeout(() => setToastMsg(""), 3500);
  };

  const handleAddCart = async () => {
    if (userRole === 'guest') {
      showToast("需先登入或註冊才能加入購物車喔！");
      return;
    }

    if (productDetail.status !== "active") {
      showToast("此商品已下架，無法加入購物車");
      return;
    }

    if (!requireOption()) return;

    const userId = localStorage.getItem("userId");

    try {
      const cartRes = await fetch(`${API_BASE_URL}/api/consumer/cart/create`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ User_id: userId }),
      });
      const cartData = await cartRes.json();
      const cartId = cartData.Cart_id;

      const addRes = await fetch(`${API_BASE_URL}/api/consumer/cart/item/add`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          Cart_id: cartId,
          Product_id: productDetail.id,
          Quantity: Number(quantity) || 1,
          Option_id: selectedOption?.option_id || null,
        }),
      });

      if (addRes.ok) {
        if (onAddToCart) onAddToCart();
        showToast("✓ 已成功加入購物車！");

        // GA4：加入購物車事件，用於計算「有多少人對商品產生興趣」
        trackAddToCart({
          id: productDetail.id,
          name: productDetail.name,
          price: unitPrice,
          quantity: Number(quantity) || 1,
          variant: selectedOption?.name,
        });
      } else {
        showToast("加入購物車失敗，請再試一次");
      }
    } catch (err) {
      showToast("網路錯誤，請稍後再試");
    }
  };

  const handleBuyNow = () => {
    if (userRole === 'guest') {
      showToast("需先登入或註冊才能直接結帳喔！");
      return;
    }

    const productId = Number(productDetail.id);
    const price = Number(basePrice);
    const qty = Number(quantity) || 1;

    if (!Number.isInteger(productId) || productId <= 0) {
      showToast("找不到商品資料，請重新整理後再試");
      return;
    }

    if (productDetail.status !== "active") {
      showToast("此商品已下架，無法購買");
      return;
    }

    if (!Number.isFinite(price) || price < 0) {
      showToast("商品價格異常，暫時無法結帳");
      return;
    }

    if (!requireOption()) return;

    if (qty < minOrderQuantity) {
      showToast(`這個商品每筆訂單至少要買 ${minOrderQuantity} 件`);
      return;
    }

    onBuyNow?.({
      productId,
      optionId: selectedOption?.option_id || null,
      optionName: selectedOption?.name || '',
      productName: productDetail.name,
      name: selectedOption ? `${productDetail.name}（${selectedOption.name}）` : productDetail.name,
      price,
      qty,
      quantityPrices,
      // 選項有指定照片就帶那張，結帳頁跟購物車一樣顯示選到的款式
      imageUrl: (selectedOption?.image_url && images.includes(selectedOption.image_url) ? selectedOption.image_url : productDetail.imageUrl) || "",
      vendorPaysShipping: Boolean(productDetail.vendorPaysShipping),
      buyNow: true,
    });
  };

  // 推薦商品直接換到那個商品的網址，照片、選項、活動、收藏狀態才會跟著重新載入
  // （以前只在這頁換文字，照片和選項還停在上一個商品）
  const handleRecommendClick = (p) => {
    window.scrollTo({ top: 0, behavior: 'smooth' });
    onNavigate?.('product_detail', p);
  };

  const handleContactVendor = () => {
    if (userRole === 'guest') {
      showToast("需先登入或註冊才能傳訊息給廠商喔！");
      return;
    }
    // 帶上商品編號，詢問頁會把這個商品附在第一則訊息上
    navigate(`/inquiry/${productDetail.vendorId}?product=${productDetail.id}`);
  };

  const handleHeartClick = async () => {
    if (userRole === 'guest') {
      showToast("需先登入或註冊才能加入收藏清單喔！");
      return;
    }

    const userId = localStorage.getItem("userId");

    try {
      // 後端確認成功才更新愛心，避免畫面顯示已收藏、重新整理後卻不見
      if (!isFavorited) {
        const res = await fetch(`${API_BASE_URL}/api/consumer/wishlist/add`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ User_id: userId, Product_id: productDetail.id }),
        });
        if (!res.ok) throw new Error(`wishlist add failed: ${res.status}`);
        setIsFavorited(true);
        showToast("✓ 已加入收藏清單");
      } else {
        const res = await fetch(`${API_BASE_URL}/api/consumer/wishlist/delete`, {
          method: "DELETE",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ User_id: userId, Product_id: productDetail.id }),
        });
        if (!res.ok) throw new Error(`wishlist delete failed: ${res.status}`);
        setIsFavorited(false);
        showToast("已從收藏清單移除");
      }
    } catch {
      showToast("操作失敗，請稍後再試");
    }
  };

  if (!productDetail) {
    return (
      <div className="min-h-screen bg-cream flex items-center justify-center">
        <p className="text-muted font-bold text-sm md:text-base">商品載入中...</p>
      </div>
    );
  }
  return (
    <div className="min-h-screen bg-cream font-sans text-ink pb-24 relative">
      <div className="max-w-5xl mx-auto px-4 py-6 md:px-6 md:py-12">
        
        <button
          onClick={() => onBack?.()}
          className="mb-4 md:mb-6 flex items-center gap-1.5 md:gap-2 text-muted hover:text-ink transition-colors font-bold text-xs md:text-sm group w-fit bg-white md:bg-transparent px-3 md:px-0 py-1.5 md:py-0 rounded-full border border-edge md:border-transparent shadow-sm md:shadow-none"
        >
          <ArrowLeft size={16} className="md:w-4 md:h-4 transition-transform group-hover:-translate-x-1" />
          返回商品列表
        </button>

        <div className={`flex flex-col md:flex-row gap-5 md:gap-12 lg:gap-16 mb-10 md:mb-16`}>

          <div className="w-full min-w-0 md:w-[45%] flex flex-col gap-2 md:gap-3">
            <div className="w-full aspect-square rounded-2xl md:rounded-3xl flex items-center justify-center shadow-sm relative overflow-hidden transition-all duration-500" style={images[activeImage] ? undefined : { background: productDetail.gradient }}>
              {images[activeImage] ? (
                <img src={images[activeImage]} alt={productDetail.name} className="w-full h-full object-cover" />
              ) : (
                <svg className="h-16 w-16 md:h-24 md:w-24 text-black/10" fill="currentColor" viewBox="0 0 24 24"><path d="M19 3H5c-1.1 0-2 .9-2 2v14c0 1.1.9 2 2 2h14c1.1 0 2-.9 2-2V5c0-1.1-.9-2-2-2zm-5 4c1.1 0 2 .9 2 2s-.9 2-2 2-2-.9-2-2 .9-2 2-2zm-3 8.5h9V19H5l5.5-7 3.5 4.5z" /></svg>
              )}
              {images.length > 1 && (
                <>
                  <button
                    type="button"
                    onClick={() => setActiveImage((activeImage - 1 + images.length) % images.length)}
                    className="absolute left-2 top-1/2 -translate-y-1/2 flex h-8 w-8 items-center justify-center rounded-full bg-white/80 text-ink shadow hover:bg-white"
                    aria-label="上一張"
                  >
                    <ChevronLeft size={18} />
                  </button>
                  <button
                    type="button"
                    onClick={() => setActiveImage((activeImage + 1) % images.length)}
                    className="absolute right-2 top-1/2 -translate-y-1/2 flex h-8 w-8 items-center justify-center rounded-full bg-white/80 text-ink shadow hover:bg-white"
                    aria-label="下一張"
                  >
                    <ChevronRight size={18} />
                  </button>
                </>
              )}
            </div>
            {images.length > 1 && (
              <div className="flex gap-2 overflow-x-auto hide-scrollbar">
                {images.map((url, index) => (
                  <button
                    key={url}
                    type="button"
                    onClick={() => setActiveImage(index)}
                    className={`h-14 w-14 md:h-16 md:w-16 shrink-0 overflow-hidden rounded-lg md:rounded-xl border-2 ${index === activeImage ? 'border-ink' : 'border-transparent opacity-70 hover:opacity-100'}`}
                  >
                    <img src={url} alt={`${productDetail.name} ${index + 1}`} className="h-full w-full object-cover" />
                  </button>
                ))}
              </div>
            )}
          </div>

          <div className="w-full min-w-0 md:w-[55%] flex flex-col justify-center">
            {productDetail.vendorId && (
              <div className="mb-2 md:mb-3 flex flex-wrap items-center gap-x-4 gap-y-1">
                <Link
                  to={`/store/${productDetail.vendorId}`}
                  className="inline-flex min-w-0 max-w-full items-center gap-1.5 w-fit text-xs md:text-sm font-bold text-muted hover:text-brand transition-colors group"
                  title={productDetail.vendorName || undefined}
                >
                  <Store size={14} className="shrink-0 md:w-4 md:h-4" />
                  <span className="truncate">{productDetail.vendorName}</span>
                  <ChevronRight size={14} className="shrink-0 transition-transform group-hover:translate-x-0.5" />
                </Link>
                <button
                  type="button"
                  onClick={handleContactVendor}
                  className="inline-flex items-center gap-1 text-xs md:text-sm font-bold text-brand hover:underline"
                >
                  <MessageCircle size={14} className="md:w-4 md:h-4" /> 詢問廠商
                </button>
              </div>
            )}

            <div className="flex items-start justify-between gap-4 mb-3 md:mb-4">
              <h1 className="min-w-0 font-display text-xl md:text-3xl leading-snug pr-2 [overflow-wrap:anywhere]">{productDetail.name}</h1>
              <button
                onClick={handleHeartClick}
                className={`flex-shrink-0 p-2 md:p-2.5 rounded-full border transition-all ${isFavorited ? 'bg-brand-soft border-brand text-brand' : 'bg-white border-edge text-muted hover:border-ink hover:text-ink'}`}
              >
                <Heart size={18} className="md:w-5 md:h-5" fill={isFavorited ? "currentColor" : "none"} />
              </button>
            </div>

            <div className={`font-black text-xl md:text-2xl text-ink ${quantityPrices.length ? 'mb-2' : 'mb-4 md:mb-6'}`}>{priceDisplay}</div>

            {quantityPrices.length > 0 && (
              <ul className="flex flex-wrap gap-2 mb-4 md:mb-6 text-xs font-bold text-brand">
                {quantityPrices.map(tier => (
                  <li key={tier.min_quantity} className="px-2.5 py-1 rounded-full bg-brand-soft">
                    買 {tier.min_quantity} 件起每件 NTD$ {tier.unit_price}
                  </li>
                ))}
              </ul>
            )}

            {/* 廠商設定運費由廠商付：跟價格放在一起，用站上的淡紫色系 */}
            {productDetail.vendorPaysShipping && (
              <div className="mb-4 md:mb-6 flex w-fit items-center gap-2.5 rounded-xl md:rounded-2xl border border-brand-pale bg-brand-softer py-2 pl-2 pr-4">
                <span className="flex h-8 w-8 md:h-9 md:w-9 shrink-0 items-center justify-center rounded-full bg-brand-soft text-brand">
                  <Truck size={16} className="md:w-[18px] md:h-[18px]" />
                </span>
                <span className="leading-tight">
                  <span className="block text-xs md:text-sm font-bold text-ink">免運費</span>
                  <span className="block text-[11px] md:text-xs text-muted mt-0.5">運費由廠商負擔，結帳不另收</span>
                </span>
              </div>
            )}

            {hasOptions && !twoLevel && (
              <div className="mb-4 md:mb-6">
                <label className="block text-[11px] md:text-xs font-bold text-muted mb-2 uppercase">
                  {optionLabel || "選項"}{selectedOption ? `：${selectedOption.name}` : ""}
                </label>
                <div className="flex flex-wrap gap-2">
                  {options.map(option => (
                    <OptionButton
                      key={option.option_id}
                      label={option.name}
                      active={option.option_id === selectedOptionId}
                      soldOut={option.stock <= 0}
                      onClick={() => { setSelectedOptionId(option.option_id); setQuantity(1); showImageOf(option.value1 || option.name); }}
                    />
                  ))}
                </div>
              </div>
            )}

            {/* 兩層選項：先選第一層再選第二層；某個值底下的組合都沒庫存就不能選 */}
            {hasOptions && twoLevel && (
              <div className="mb-4 md:mb-6 space-y-4">
                <div>
                  <label className="block text-[11px] md:text-xs font-bold text-muted mb-2 uppercase">
                    {optionLabel}{selectedValue1 ? `：${selectedValue1}` : ""}
                  </label>
                  <div className="flex flex-wrap gap-2">
                    {values1.map(value1 => {
                      const soldOut = !options.some(option => (option.value1 || option.name) === value1 && option.stock > 0);
                      return (
                        <OptionButton
                          key={value1}
                          label={value1}
                          active={value1 === selectedValue1}
                          soldOut={soldOut}
                          onClick={() => {
                            setSelectedValue1(value1);
                            // 換了第一層，原本選的第二層在這個組合沒庫存就清掉
                            const combo = comboOf(value1, selectedValue2);
                            if (!combo || combo.stock <= 0) setSelectedValue2(null);
                            setQuantity(1);
                            showImageOf(value1);
                          }}
                        />
                      );
                    })}
                  </div>
                </div>
                <div>
                  <label className="block text-[11px] md:text-xs font-bold text-muted mb-2 uppercase">
                    {optionLabel2}{selectedValue2 ? `：${selectedValue2}` : ""}
                  </label>
                  <div className="flex flex-wrap gap-2">
                    {values2.map(value2 => {
                      const soldOut = selectedValue1
                        ? !((comboOf(selectedValue1, value2)?.stock || 0) > 0)
                        : !options.some(option => option.value2 === value2 && option.stock > 0);
                      return (
                        <OptionButton
                          key={value2}
                          label={value2}
                          active={value2 === selectedValue2}
                          soldOut={soldOut}
                          onClick={() => { setSelectedValue2(value2); setQuantity(1); }}
                        />
                      );
                    })}
                  </div>
                </div>
              </div>
            )}

            <div className="mb-6 md:mb-8">
              <label className="block text-[11px] md:text-xs font-bold text-muted mb-2 uppercase">數量</label>
              <div className="flex items-center bg-white border border-edge rounded-full w-fit overflow-hidden h-10 md:h-12">
                <button onClick={() => setQuantity(Math.max(quantityFloor, quantity - 1))} className="w-10 md:w-12 h-full text-muted hover:bg-cream hover:text-ink transition-colors flex items-center justify-center font-bold text-base md:text-lg">-</button>
                <span className="w-8 md:w-10 text-center font-bold text-ink text-sm md:text-base">{quantity}</span>
                <button onClick={() => setQuantity(Math.min(Math.max(availableStock, 1), quantity + 1))} className="w-10 md:w-12 h-full text-muted hover:bg-cream hover:text-ink transition-colors flex items-center justify-center font-bold text-base md:text-lg">+</button>
              </div>
              {minOrderQuantity > 1 && (
                <p className="mt-2 text-[11px] md:text-xs font-bold text-muted">
                  每筆訂單至少購買 {minOrderQuantity} 件{hasOptions ? `，不同${optionLabel || '選項'}可以合併計算` : ''}
                </p>
              )}
            </div>

            <div className="flex flex-col sm:flex-row gap-3 md:gap-4">
              {productDetail.status !== "active" ? (
                <div className="flex-1 bg-gray-200 text-gray-500 py-3.5 md:py-4 rounded-xl md:rounded-full font-bold tracking-wide text-center text-sm md:text-base">
                  此商品已下架
                </div>
              ) : availableStock <= 0 ? (
                <div className="flex-1 bg-gray-200 text-gray-500 py-3.5 md:py-4 rounded-xl md:rounded-full font-bold tracking-wide text-center text-sm md:text-base">
                  已售完
                </div>
              ) : (
                <>
                  <button onClick={handleBuyNow} className="flex-1 bg-brand text-white py-3.5 md:py-4 rounded-xl md:rounded-full font-bold tracking-wide hover:bg-brand-dark hover:-translate-y-0.5 transition-all shadow-md text-sm md:text-base">立即訂購</button>
                  <button onClick={handleAddCart} className="flex-1 bg-white border border-ink text-ink py-3.5 md:py-4 rounded-xl md:rounded-full font-bold tracking-wide hover:bg-cream hover:-translate-y-0.5 transition-all flex justify-center items-center gap-2 text-sm md:text-base"><ShoppingBag size={16} className="md:w-[18px] md:h-[18px]" /> 加入購物車</button>
                </>
              )}
            </div>
          </div>
        </div>

        <div className="border-b border-edge flex gap-6 md:gap-8 mb-6 md:mb-8 overflow-x-auto hide-scrollbar whitespace-nowrap custom-scrollbar">
          <button onClick={() => setActiveTab('description')} className={`pb-2.5 md:pb-3 text-sm md:text-base font-bold transition-colors ${activeTab === 'description' ? 'border-b-2 border-ink text-ink' : 'text-muted hover:text-ink'}`}>商品描述</button>
          <button onClick={() => setActiveTab('vendor')} className={`pb-2.5 md:pb-3 text-sm md:text-base font-bold transition-colors ${activeTab === 'vendor' ? 'border-b-2 border-ink text-ink' : 'text-muted hover:text-ink'}`}>推廣活動詳情</button>
        </div>

        <div className="bg-white rounded-2xl md:rounded-3xl border border-edge p-5 md:p-8 mb-10 md:mb-16 min-h-[150px] md:min-h-[200px]">
          {activeTab === 'vendor' && (
            <div className="text-xs md:text-sm text-muted leading-relaxed space-y-4">
              <div>
                <h3 className="font-bold text-ink mb-1 md:mb-2">廠商</h3>
                {productDetail.vendorId ? (
                  <Link to={`/store/${productDetail.vendorId}`} className="text-brand font-bold hover:underline">
                    {productDetail.vendorName}
                  </Link>
                ) : (
                  <p>{productDetail.vendorName}</p>
                )}
              </div>
              {campaignData ? (
                <>
                  <div>
                    <h3 className="font-bold text-ink mb-1 md:mb-2">活動名稱</h3>
                    <p>{campaignData.name}</p>
                  </div>
                  {/* 優惠折扣只給這個活動接案成功的 KOC 看（後端決定）；還沒接案的 KOC 顯示解鎖提示，消費者不顯示 */}
                  {campaignData.discount_unlocked ? (
                    <div>
                      <h3 className="font-bold text-ink mb-1 md:mb-2">優惠碼折扣</h3>
                      <p className="text-brand font-medium">
                        {couponDiscountText(campaignData.discount_type, campaignData.discount_value) || '—'}
                      </p>
                    </div>
                  ) : userRole === 'koc' && (
                    <div>
                      <h3 className="font-bold text-ink mb-1 md:mb-2">優惠碼折扣</h3>
                      <p className="inline-flex items-center gap-1.5 text-muted">
                        <Lock size={13} className="shrink-0" /> 接案成功後解鎖
                      </p>
                    </div>
                  )}
                  <div>
                    <h3 className="font-bold text-ink mb-1 md:mb-2">活動期間</h3>
                    <p>{new Date(campaignData.start_date).toLocaleDateString("zh-TW")} ~ {new Date(campaignData.end_date).toLocaleDateString("zh-TW")}</p>
                  </div>
                </>
              ) : (
                <p>此商品目前無對應活動</p>
              )}
            </div>
          )}
          {activeTab === 'description' && (
            <CollapsibleContent maxHeight={640}>
            <div className="space-y-4">
              {(productDetail.description || !productDetail.descriptionFiles?.length) && (
                <div className="text-xs md:text-sm text-muted leading-relaxed whitespace-pre-line">
                  {productDetail.description || "暫無詳細描述"}
                </div>
              )}
              {/* 廠商提供的商品說明圖、型錄 PDF，跟文字介紹一起顯示 */}
              <ProductBriefFiles files={productDetail.descriptionFiles} />
            </div>
            </CollapsibleContent>
          )}
        </div>

        <div>
          <h2 className="font-display text-lg md:text-xl text-ink mb-4 md:mb-6 font-bold">您可能也會喜歡...</h2>
          <div className="grid grid-cols-2 md:grid-cols-4 gap-3 md:gap-6">
            {relatedProducts.map((p) => (
              <div key={p.id} onClick={() => handleRecommendClick(p.raw)} className="group cursor-pointer overflow-hidden flex flex-col gap-2.5 md:gap-3">
                <div className="relative flex aspect-square w-full items-center justify-center rounded-xl md:rounded-2xl overflow-hidden" style={p.raw?.image_url ? undefined : { background: p.gradient }}>
                  {p.raw?.image_url ? (
                    <img src={p.raw.image_url} alt={p.name} className="w-full h-full object-cover group-hover:scale-105 transition-transform duration-500" />
                  ) : (
                    <svg className="h-8 w-8 text-black/10" fill="currentColor" viewBox="0 0 24 24"><path d="M19 3H5c-1.1 0-2 .9-2 2v14c0 1.1.9 2 2 2h14c1.1 0 2-.9 2-2V5c0-1.1-.9-2-2-2zm-5 4c1.1 0 2 .9 2 2s-.9 2-2 2-2-.9-2-2 .9-2 2-2zm-3 8.5h9V19H5l5.5-7 3.5 4.5z" /></svg>
                  )}
                </div>
                <div className="px-1">
                  <div className="text-xs md:text-sm font-medium text-ink mb-1 line-clamp-2 leading-snug">{p.name}</div>
                  <div className="font-black text-sm md:text-base text-ink">{p.price}</div>
                </div>
              </div>
            ))}
          </div>
        </div>

      </div>

      {/* Toast */}
      <div className={`fixed bottom-6 md:bottom-10 left-1/2 z-[999] flex w-[92%] sm:w-max max-w-md -translate-x-1/2 items-center justify-between md:justify-center gap-3 md:gap-4 rounded-xl md:rounded-full bg-ink pl-4 md:pl-6 ${userRole === 'guest' && toastMsg.includes("登入") ? "pr-2 py-2" : "pr-4 md:pr-6 py-3"} text-[11px] md:text-sm font-bold tracking-wide text-white shadow-xl transition-all duration-300 font-sans ${toastMsg ? "translate-y-0 opacity-100 scale-100" : "pointer-events-none translate-y-10 opacity-0 scale-95"}`}>
        <span className="min-w-0 line-clamp-2 leading-relaxed break-words">{toastMsg}</span>
        {userRole === 'guest' && toastMsg.includes("登入") && (
          <button onClick={() => onNavigate?.('login')} className="flex-shrink-0 whitespace-nowrap rounded-lg md:rounded-full bg-brand px-3.5 md:px-5 py-2 md:py-2.5 text-[11px] md:text-xs transition-colors hover:bg-brand-dark">
            前往登入
          </button>
        )}
      </div>
    </div>
  );
}