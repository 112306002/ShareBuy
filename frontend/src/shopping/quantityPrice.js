// 買多優惠：買 N 件起每件 X 元，同一筆訂單同商品不同選項的件數合計（後端規則見 product_options.quantity_unit_price）。
// 購物車、結帳頁的 price 是原本的單價，要依這次實際結帳的件數換算；金額最後以後端下單時算的為準。

export const quantityUnitPrice = (basePrice, quantityPrices, totalQuantity) =>
  (quantityPrices || []).reduce(
    (price, tier) => (totalQuantity >= tier.min_quantity ? tier.unit_price : price),
    basePrice
  );

export const productQuantityTotals = (items) =>
  items.reduce((totals, item) => {
    totals[item.productId] = (totals[item.productId] || 0) + item.qty;
    return totals;
  }, {});
