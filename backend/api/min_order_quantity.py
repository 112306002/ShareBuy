"""
每筆訂單的最低購買數量（Product.min_order_quantity）。

廠商和平台都可以在商品上設定，預設 1 件（沒有限制）。同一個商品不同選項的件數合併計算，
例如最少 2 件時，粉色 1 件 + 藍色 1 件也算達到。下單時由 create_order 檢查；
購物車不擋，結帳頁會先提醒，最後以下單時的檢查為準。
"""
from collections import OrderedDict


def min_quantity_shortfalls(lines):
    """
    lines: [(Product, 數量), ...]（同一個商品可以出現多次，例如不同選項）。
    回傳沒達到最低購買數量的提示清單，例如 ['保溫水壺 每筆訂單至少要買 2 件']；都有達到回傳空清單。
    """
    totals = OrderedDict()
    for product, quantity in lines:
        product_total = totals.setdefault(product.product_id, [product, 0])
        product_total[1] += quantity
    return [
        f'{product.product_name} 每筆訂單至少要買 {product.min_order_quantity} 件'
        for product, total in totals.values()
        if total < (product.min_order_quantity or 1)
    ]
