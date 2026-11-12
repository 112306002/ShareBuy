"""
售價由平台決定：平台以成本價向廠商進貨、自己定價賣給消費者，所以廠商端不能設定任何
賣給消費者的價格（售價、優惠價、選項售價、買多優惠、組合售價），只能填「建議售價」給平台參考。

廠商新增的商品先是「待定價」（pending_price）：商城看不到、廠商不能自己上架，
平台定價（platform/product/setPrice，或平台端編輯商品存檔）後才上架。
平台上架人員沿用同一套商品／組合／活動 API，呼叫時帶 platform=True，不受這些限制。
"""
from api.models import ProductOption, Vendor
from api.notifications import create_notification

PENDING_PRICE = 'pending_price'
PENDING_PRICE_ERROR = '這個商品還在等平台定價，定價後才能上架'

# 廠商請求裡要拿掉的欄位（價格只有平台能設定）
VENDOR_PRICE_FIELDS = ('price', 'discounted_price', 'quantity_prices', 'suggested_price')


def parse_suggested_price(data, required):
    """回傳 (建議售價或 None, 錯誤訊息或 None)。舊版前端還是送 price，一樣當成建議售價。"""
    raw = data.get('suggested_price')
    if raw in (None, ''):
        raw = data.get('price')
    if raw in (None, ''):
        return None, ('請填寫建議售價' if required else None)
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return None, '建議售價要填整數'
    if value <= 0:
        return None, '建議售價要大於 0'
    return value, None


def without_vendor_prices(data):
    """複製廠商送來的資料，拿掉價格欄位。"""
    clean = data.copy()
    for key in VENDOR_PRICE_FIELDS:
        clean.pop(key, None)
    return clean


def keep_option_prices(product, options):
    """廠商改選項時，選項售價維持平台設定的值；新增的選項沒有自己的售價（用商品售價）。"""
    existing = {}
    if product is not None:
        existing = dict(ProductOption.objects.filter(product=product).values_list('option_id', 'price'))
    for row in options:
        try:
            option_id = int(row.get('option_id'))
        except (TypeError, ValueError):
            option_id = None
        row['price'] = existing.get(option_id)


def new_product_pricing(product_data, platform):
    """活動精靈裡新建商品的價格與狀態：平台照填的價格上架；廠商的價格只當建議售價，商品待定價。"""
    if platform:
        return {
            'price': product_data['price'],
            'discounted_price': product_data.get('discounted_price'),
            'status': 'active',
        }
    return {
        'price': product_data['price'],
        'discounted_price': None,
        'suggested_price': product_data['price'],
        'status': PENDING_PRICE,
    }


def notify_vendor_priced(product, first_time):
    """平台定價／改價後通知廠商（站內通知，點了到商品管理）。"""
    vendor = Vendor.objects.filter(vendor_id=product.vendor_id).first()
    if vendor is None:
        return
    price_text = f'NT$ {product.price}'
    if product.discounted_price:
        price_text += f'（優惠價 NT$ {product.discounted_price}）'
    if first_time:
        title = '商品已定價上架'
        body = f'平台已為「{product.product_name}」定價：售價 {price_text}，商品已在商城上架。'
    else:
        title = '商品售價已調整'
        body = f'平台已調整「{product.product_name}」的售價：{price_text}。'
    create_notification(
        vendor=vendor, category='product', title=title, body=body,
        reference_type='vendor_product', reference_id=str(product.product_id),
    )
