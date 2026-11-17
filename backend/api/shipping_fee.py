"""
出貨運費由誰付（Vendor.shipping_fee_payer），以廠商為單位設定，廠商和平台都可以改：

- consumer（預設）：消費者結帳時付運費（宅配 SHIPPING_FEE_HOME、超商 SHIPPING_FEE_CVS），
  廠商用平台的綠界物流開單出貨
- vendor：消費者免運；廠商自己安排物流、自己付運費，出貨時填物流業者和單號，
  不能用平台的綠界物流開單（不然運費會變成平台付）

下單當下的設定存進 Order.shipping_fee_payer，之後廠商改設定不影響已成立的訂單。
"""
from decimal import Decimal

CONSUMER = 'consumer'
VENDOR = 'vendor'
SHIPPING_FEE_PAYER_CHOICES = [
    (CONSUMER, '消費者付運費'),
    (VENDOR, '廠商付運費（消費者免運）'),
]
SHIPPING_FEE_PAYERS = {value for value, _ in SHIPPING_FEE_PAYER_CHOICES}

# 運費後端自己算，不採信前端傳的金額；要跟 CheckoutPage.jsx 的 shippingAmount 保持一致
SHIPPING_FEE_HOME = Decimal('130')
SHIPPING_FEE_CVS = Decimal('65')

VENDOR_SHIPS_ERROR = '這筆訂單的運費由廠商負擔，請自行安排物流出貨，並在訂單填寫物流業者與單號'


def vendor_pays_shipping(vendor):
    return bool(vendor) and vendor.shipping_fee_payer == VENDOR


def order_shipping(vendors, shipping_method):
    """
    依訂單裡的廠商決定 (運費, 誰付)。購物車一次只能結帳一家廠商；
    萬一一張訂單有多家廠商，只要有一家是消費者付，就照常收運費。
    """
    if vendors and all(vendor_pays_shipping(vendor) for vendor in vendors):
        return Decimal('0.00'), VENDOR
    return (SHIPPING_FEE_CVS if shipping_method == 'cvs' else SHIPPING_FEE_HOME), CONSUMER
