import { API_BASE_URL } from '../config';

// 把商品加入目前登入使用者的購物車（購物車不存在時後端會建立）。
// 商品列表、我的最愛這類不開商品頁的「加入購物車」用：有選項（例如顏色）的商品由後端自動挑
// 第一個有貨的選項（Auto_option），回傳資料裡的 option_name 是實際加入的選項。
// 成功回傳後端的回應（{ option_name, ... }）；後端拒絕回傳 false；網路錯誤會丟出例外，由呼叫端顯示提示。
export async function addProductToCart(productId, quantity = 1) {
  const userId = localStorage.getItem('userId');
  const token = localStorage.getItem('token');
  const headers = {
    'Content-Type': 'application/json',
    Authorization: `Bearer ${token}`,
  };

  const cartRes = await fetch(`${API_BASE_URL}/api/consumer/cart/create`, {
    method: 'POST',
    headers,
    body: JSON.stringify({ User_id: userId }),
  });
  const cartData = await cartRes.json();

  const addRes = await fetch(`${API_BASE_URL}/api/consumer/cart/item/add`, {
    method: 'POST',
    headers,
    body: JSON.stringify({
      Cart_id: cartData.Cart_id,
      Product_id: productId,
      Quantity: quantity,
      Auto_option: true,
    }),
  });
  if (!addRes.ok) return false;
  return (await addRes.json().catch(() => null)) || {};
}

// 加入成功的提示：有選項的商品寫出加入的是哪一個
export const addedToCartMessage = added =>
  added?.option_name ? `✓ 已加入購物車（${added.option_name}）` : '✓ 已成功加入購物車！';
