import { API_BASE_URL } from '../config';
import React, { useState, useEffect } from 'react';
import { Heart, ShoppingBag, ArrowRight } from 'lucide-react';
import { trackAddToCart } from '../analytics';
import { addProductToCart, addedToCartMessage } from './cartApi';

const GRADIENTS = [
  "linear-gradient(135deg,#D8D4CC,#C4BDB4)",
  "linear-gradient(135deg,#C4C8D4,#A8AEBB)",
  "linear-gradient(135deg,#C8D4C4,#B0BBA8)",
  "linear-gradient(135deg,#D4C8C4,#BBA8A0)",
];

// 商品資料裡偶爾會有 "無" 這種佔位字串而非真正的網址，這種值要當成沒有圖片處理
const isValidImageUrl = (url) => typeof url === 'string' && /^https?:\/\//.test(url);

export default function FavoritesPage({ onNavigate, onAddToCart }) {
  const [favorites, setFavorites] = useState([]);
  const [loading, setLoading] = useState(true);
  const [toastMsg, setToastMsg] = useState("");

  const showToast = (msg) => {
    setToastMsg(msg);
    window.clearTimeout(showToast._t);
    showToast._t = window.setTimeout(() => setToastMsg(""), 3000);
  };

  const userId = localStorage.getItem("userId");
  const token = localStorage.getItem("token");

  // 載入收藏清單
  useEffect(() => {
    const fetchWishlist = async () => {
      try {
        const res = await fetch(
          `${API_BASE_URL}/api/consumer/wishlist/view?User_id=${userId}`,
          { headers: { Authorization: `Bearer ${token}` } }
        );
        const data = await res.json();
        if (Array.isArray(data)) {
          setFavorites(data.map((item, i) => ({
            id: item.Wishlist_id,
            wishlistId: item.Wishlist_id,
            productId: item.Product_id,
            name: item.product_name || `商品 ${item.Product_id}`,
            price: `NT$${Number(item.price || 0).toLocaleString("zh-TW")}`,
            gradient: GRADIENTS[i % GRADIENTS.length],
            imageUrl: isValidImageUrl(item.image_url) ? item.image_url : "",
            isDelisted: item.product_status !== "active",
            // 商品詳情頁需要的是原始商品欄位格式（Product_id / Product_name / price），
            // 跟這個畫面自己顯示用的格式不一樣，點進商品詳情時要傳這個而不是整個 item
            raw: {
              Product_id: item.Product_id,
              Product_name: item.product_name,
              price: item.price,
              image_url: item.image_url,
              stock: item.stock,
              min_order_quantity: item.min_order_quantity,
            },
          })));
        }
      } catch (err) {
        console.error("收藏清單載入失敗", err);
      } finally {
        setLoading(false);
      }
    };
    if (userId) fetchWishlist();
    else setLoading(false);
  }, [userId]);

  // 移除收藏
  const handleRemoveFavorite = async (id) => {
    const item = favorites.find((f) => f.id === id);
    if (!item) return;
    try {
      await fetch(`${API_BASE_URL}/api/consumer/wishlist/delete`, {
        method: "DELETE",
        headers: {
          "Content-Type": "application/json",
          Authorization: `Bearer ${token}`,
        },
        body: JSON.stringify({
          User_id: userId,
          Product_id: item.productId,
        }),
      });
      setFavorites((prev) => prev.filter((f) => f.id !== id));
    } catch (err) {
      console.error("移除收藏失敗", err);
    }
  };

  // 加入購物車：有選項（例如顏色）的商品自動加入第一個有貨的選項，提示寫出是哪一個
  const handleAddToCart = async (product) => {
    if (product.isDelisted) return;
    try {
      const added = await addProductToCart(product.productId, product.raw?.min_order_quantity || 1);
      if (added) {
        showToast(addedToCartMessage(added));
        trackAddToCart({ id: product.productId, name: product.raw?.Product_name || product.name, price: product.raw?.price });
        onAddToCart?.();
      } else {
        showToast("加入購物車失敗，請再試一次");
      }
    } catch (err) {
      console.error("加入購物車失敗", err);
      showToast("網路錯誤，請稍後再試");
    }
  };

  if (loading) {
    return (
      <div className="animate-in fade-in duration-500 max-w-6xl pb-12 md:pb-24 p-4 md:p-0 mx-auto text-ink">
        <div className="flex items-center justify-between mb-6 md:mb-10">
          <h2 className="text-2xl md:text-[28px] font-display font-bold text-ink">我的收藏</h2>
        </div>
        <div className="py-20 text-center text-muted font-bold text-sm md:text-base">載入中...</div>
      </div>
    );
  }

  return (
    <div className="animate-in fade-in duration-500 max-w-6xl pb-12 md:pb-24 p-4 md:p-0 mx-auto text-ink">
      <div className={`fixed bottom-6 md:bottom-10 left-1/2 z-[999] w-max max-w-[calc(100vw-2rem)] text-center -translate-x-1/2 rounded-xl md:rounded-full bg-ink px-5 md:px-6 py-3 text-xs md:text-sm font-bold tracking-wide text-white shadow-xl transition-all duration-300 ${toastMsg ? 'translate-y-0 opacity-100 scale-100' : 'pointer-events-none translate-y-10 opacity-0 scale-95'}`}>
        {toastMsg}
      </div>

      {/* 標題區塊 */}
      <div className="flex items-center justify-between mb-6 md:mb-10">
        <h2 className="text-2xl md:text-[28px] font-display font-bold text-ink">我的收藏</h2>
        <span className="text-muted font-bold text-xs md:text-sm bg-white px-3 md:px-4 py-1.5 md:py-2 rounded-full shadow-sm border border-edge">
          共 {favorites.length} 件
        </span>
      </div>

      {favorites.length === 0 ? (
        <div className="bg-white rounded-2xl md:rounded-[2.5rem] border border-edge p-8 md:p-16 flex flex-col items-center justify-center text-center shadow-sm mt-4 md:mt-8">
          <div className="w-16 h-16 md:w-24 md:h-24 bg-cream rounded-full flex items-center justify-center mb-4 md:mb-6 text-brand">
            <Heart size={32} className="md:w-10 md:h-10" strokeWidth={1.5} />
          </div>
          <h2 className="text-lg md:text-xl font-bold mb-2 md:mb-3">您的收藏清單目前是空的</h2>
          <p className="text-muted text-xs md:text-sm mb-6 md:mb-8 max-w-sm leading-relaxed">
            看到喜歡的商品時，點擊愛心圖示就能將它們加入收藏，方便日後隨時查看與購買。
          </p>
          <button
            onClick={() => onNavigate?.('shop')}
            className="bg-brand text-white px-6 md:px-8 py-3 md:py-3.5 rounded-full font-bold text-xs md:text-sm transition-all hover:bg-brand-dark hover:-translate-y-0.5 shadow-md flex items-center gap-1.5 md:gap-2"
          >
            去逛逛商品 <ArrowRight size={14} className="md:w-4 md:h-4" />
          </button>
        </div>
      ) : (
        <div className="grid grid-cols-2 md:grid-cols-3 lg:grid-cols-4 gap-3 md:gap-6">
          {favorites.map((product) => (
            <div
              key={product.id}
              className={`min-w-0 bg-white rounded-2xl md:rounded-3xl border border-edge p-3 md:p-4 flex flex-col gap-3 md:gap-4 transition-all group relative ${
                product.isDelisted ? 'opacity-50' : 'hover:shadow-lg hover:border-[#D8D4CC]'
              }`}
            >
              {/* 移除收藏按鈕 */}
              <button
                onClick={() => handleRemoveFavorite(product.id)}
                className="absolute top-5 right-5 md:top-7 md:right-7 z-10 w-7 h-7 md:w-8 md:h-8 bg-white/80 backdrop-blur-sm rounded-full flex items-center justify-center text-brand hover:bg-brand hover:text-white transition-colors shadow-sm"
                title="移除收藏"
              >
                <Heart size={14} className="md:w-4 md:h-4" fill="currentColor" />
              </button>

              {/* 商品圖片 */}
              <div
                onClick={() => !product.isDelisted && onNavigate?.('product_detail', product.raw)}
                className={`relative flex aspect-square w-full items-center justify-center rounded-xl md:rounded-2xl overflow-hidden ${product.isDelisted ? 'grayscale cursor-not-allowed' : 'cursor-pointer'}`}
                style={product.imageUrl ? undefined : { background: product.gradient }}
              >
                {product.imageUrl ? (
                  <img src={product.imageUrl} alt={product.name} className="w-full h-full object-cover group-hover:scale-110 transition-transform duration-500" />
                ) : (
                  <svg className="h-10 w-10 text-black/10 group-hover:scale-110 transition-transform duration-500" fill="currentColor" viewBox="0 0 24 24">
                    <path d="M19 3H5c-1.1 0-2 .9-2 2v14c0 1.1.9 2 2 2h14c1.1 0 2-.9 2-2V5c0-1.1-.9-2-2-2zm-5 4c1.1 0 2 .9 2 2s-.9 2-2 2-2-.9-2-2 .9-2 2-2zm-3 8.5h9V19H5l5.5-7 3.5 4.5z" />
                  </svg>
                )}
              </div>

              {/* 商品資訊 */}
              <div className="min-w-0 flex-1 flex flex-col px-0.5 md:px-1">
                <div
                  className={`text-xs md:text-sm font-bold text-ink mb-1 line-clamp-2 transition-colors leading-snug md:leading-normal ${
                    product.isDelisted ? 'cursor-not-allowed' : 'cursor-pointer hover:text-brand'
                  }`}
                  onClick={() => !product.isDelisted && onNavigate?.('product_detail', product.raw)}
                >
                  {product.name}
                </div>
                {product.isDelisted ? (
                  <span className="w-fit rounded-full bg-edge px-2 py-0.5 text-[10px] font-bold text-muted mt-1">
                    已下架
                  </span>
                ) : (
                  <div className="font-black text-ink text-sm md:text-lg mt-auto pt-1">{product.price}</div>
                )}
              </div>

              {/* 加入購物車按鈕 */}
              <button
                onClick={() => handleAddToCart(product)}
                disabled={product.isDelisted}
                className="w-full py-2.5 md:py-3 rounded-xl border border-ink text-xs md:text-sm font-bold text-ink flex items-center justify-center gap-1.5 md:gap-2 transition-colors hover:bg-ink hover:text-cream disabled:cursor-not-allowed disabled:opacity-50 disabled:hover:bg-transparent disabled:hover:text-ink"
              >
                <ShoppingBag size={14} className="md:w-4 md:h-4" /> {product.isDelisted ? '已下架' : '加入購物車'}
              </button>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}