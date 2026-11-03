// 優惠碼折扣給 KOC 看的文字：百分比換成台灣習慣的折數（折 15% → 85折、折 10% → 9折、折 12.5% → 87.5折），
// 固定金額是每筆訂單折一次。沒有折扣回傳 null。
export const couponDiscountText = (discountType, discountValue) => {
  const value = Number(discountValue);
  if (!(value > 0)) return null;
  if (discountType === 'fixed') return `每筆訂單折 NT$ ${value.toLocaleString()}`;
  const paid = Math.round((100 - value) * 100) / 100;
  if (paid <= 0) return '免費';
  return `${paid % 10 === 0 ? paid / 10 : paid}折`;
};
