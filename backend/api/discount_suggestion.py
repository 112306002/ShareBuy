"""平台設定優惠碼折扣時的建議值：折完之後，售價扣掉刷卡手續費和 KOC 分潤，還要留得下成本和毛利。

只是帶入表單的建議，平台人員可以改；要調公式的假設改下面的常數。
"""
from decimal import Decimal, ROUND_FLOOR

from api.product_options import active_options, has_varied_option_prices, option_or_product_cost, selling_price

FEE_RATE = Decimal('0.03')  # 刷卡手續費
MAX_KOC_RATE = Decimal('0.07')  # KOC 分潤最高級距（constants.KOC_COMMISSION_TIERS），用最差情況算
MARGIN_RATE = Decimal('0.20')  # 最低毛利：成本的 20%
MARGIN_FLOOR = Decimal('30')  # 最低毛利：每件至少 30 元
SAFETY_FACTOR = Decimal('1')  # 實際折扣取上限的幾成，1 代表直接用上限


def max_discount(price, cost, bulk_tiers):
    """bulk_tiers: [(min_qty, unit_price), ...]，需包含 (1, price)。回傳 (百分比上限, 固定金額上限)"""
    margin = max(MARGIN_FLOOR, MARGIN_RATE * cost)
    need = (cost + margin) / (1 - FEE_RATE - MAX_KOC_RATE)
    rate_max = 1 - need / min(unit_price for _, unit_price in bulk_tiers)
    amount_max = min(quantity * (unit_price - need) for quantity, unit_price in bulk_tiers)
    return max(rate_max, Decimal('0')), max(amount_max, Decimal('0'))


def _round_down(value):
    return int(value.to_integral_value(rounding=ROUND_FLOOR))


def suggest_discount(product):
    """
    回傳 {'percentage': 整數 %, 'fixed': 整數元或 None, 'reason': 無法計算的原因或 ''}。
    選項的售價、成本可能不同，要取最差的那個選項才不會有規格賠錢。
    選項售價不同時不能用固定折扣（見 has_varied_option_prices），fixed 是 None。
    """
    options = list(active_options(product)) or [None]
    rates, amounts = [], []
    for option in options:
        cost = option_or_product_cost(product, option)
        price = selling_price(product, option)
        if cost is None:
            return {'percentage': None, 'fixed': None, 'reason': '尚未設定成本價，無法計算建議折扣'}
        if not price:
            return {'percentage': None, 'fixed': None, 'reason': '尚未設定售價，無法計算建議折扣'}
        price = Decimal(str(price))
        tiers = [(1, price)] + [
            (tier['min_quantity'], Decimal(str(tier['unit_price']))) for tier in product.quantity_prices or []
        ]
        rate_max, amount_max = max_discount(price, Decimal(str(cost)), tiers)
        rates.append(rate_max)
        amounts.append(amount_max)

    return {
        'percentage': _round_down(SAFETY_FACTOR * min(rates) * 100),
        'fixed': None if has_varied_option_prices(product) else _round_down(SAFETY_FACTOR * min(amounts)),
        'reason': '',
    }
