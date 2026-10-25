"""
綠界電子發票（平台買進再賣：平台是賣方）。

只有兩種情況會開發票：
1. 銷售發票（B2C）：消費者付款成功後，平台開給消費者；退款時對原發票開折讓。
2. 手續費發票（B2B）：退貨期間的運費與金流手續費從廠商貨款扣除後，平台開給廠商。

API 規格（綠界開發者文件）：
- B2C 開立：{BASE}/B2CInvoice/Issue
- B2C 折讓（一般開立折讓）：{BASE}/B2CInvoice/Allowance
- B2B 開立：{BASE}/B2BInvoice/Issue
請求是 JSON：{MerchantID, RqHeader{Timestamp}, Data}，Data 是業務參數 JSON →
URL encode → AES-128-CBC（HashKey/HashIV）→ Base64；回應的 Data 用同樣方式解回來。
TransCode=1 只代表傳輸成功，業務結果要看解密後的 RtnCode=1。

每個函式都回傳 (success, result_dict, message)，不丟例外：開發票失敗不能讓付款／退款本身失敗，
呼叫端把失敗記下來，讓客服或財務之後重開。
"""
import base64
import json
import logging
import time
import urllib.parse
from decimal import Decimal, ROUND_HALF_UP

import requests
from Crypto.Cipher import AES
from django.conf import settings

logger = logging.getLogger(__name__)

TAX_RATE = Decimal('0.05')


def _pkcs7_pad(data: bytes, block_size: int = 16) -> bytes:
    pad_len = block_size - (len(data) % block_size)
    return data + bytes([pad_len]) * pad_len


def _pkcs7_unpad(data: bytes) -> bytes:
    return data[:-data[-1]]


def _cipher():
    return AES.new(
        settings.ECPAY_INVOICE_HASH_KEY.encode('utf-8'),
        AES.MODE_CBC,
        settings.ECPAY_INVOICE_HASH_IV.encode('utf-8'),
    )


def encrypt_data(data_dict: dict) -> str:
    json_str = json.dumps(data_dict, ensure_ascii=False, separators=(',', ':'))
    url_encoded = urllib.parse.quote_plus(json_str)
    encrypted = _cipher().encrypt(_pkcs7_pad(url_encoded.encode('utf-8')))
    return base64.b64encode(encrypted).decode('utf-8')


def decrypt_data(encrypted_b64: str) -> dict:
    decrypted = _pkcs7_unpad(_cipher().decrypt(base64.b64decode(encrypted_b64)))
    return json.loads(urllib.parse.unquote_plus(decrypted.decode('utf-8')))


def _call(path: str, data: dict):
    """呼叫綠界發票 API，回傳 (success, decrypted_data, message)。"""
    if not settings.ECPAY_INVOICE_ENABLED:
        return False, {}, '電子發票功能未啟用（ECPAY_INVOICE_ENABLED=false）'

    merchant_id = settings.ECPAY_INVOICE_MERCHANT_ID
    body = {
        'MerchantID': merchant_id,
        'RqHeader': {'Timestamp': int(time.time())},
        'Data': encrypt_data({'MerchantID': merchant_id, **data}),
    }
    try:
        response = requests.post(f'{settings.ECPAY_INVOICE_BASE_URL}{path}', json=body, timeout=20)
        response.raise_for_status()
        result = response.json()
    except Exception as error:
        logger.exception('呼叫綠界電子發票 API 失敗：%s', path)
        return False, {}, f'無法連線綠界電子發票：{error}'

    if result.get('TransCode') != 1:
        return False, {}, result.get('TransMsg') or '綠界電子發票傳輸失敗'
    try:
        decrypted = decrypt_data(result['Data'])
    except Exception:
        logger.exception('綠界電子發票回應解密失敗：%s', path)
        return False, {}, '綠界電子發票回應無法解密'

    if decrypted.get('RtnCode') == 1:
        return True, decrypted, decrypted.get('RtnMsg') or '成功'
    return False, decrypted, decrypted.get('RtnMsg') or '綠界電子發票處理失敗'


def _money_int(value) -> int:
    return int(Decimal(str(value or 0)).quantize(Decimal('1'), rounding=ROUND_HALF_UP))


def order_invoice_items(order):
    """
    銷售發票品項：每個訂單品項一列，再加上運費。
    ItemAmount 用 OrderItem.subtotal（已扣優惠碼折扣）；件數除不盡時改成 1 式、品名註明件數，
    確保 ItemPrice × ItemCount = ItemAmount、且全部加總等於訂單金額。
    """
    items = []
    for item in order.items.select_related('product').all():
        amount = _money_int(item.subtotal)
        from api.product_options import item_display_name
        name = item_display_name(item)[:100]
        quantity = item.quantity or 1
        if amount % quantity == 0:
            items.append({'name': name, 'count': quantity, 'word': '件', 'price': amount // quantity, 'amount': amount})
        else:
            items.append({'name': f'{name}（{quantity}件）', 'count': 1, 'word': '式', 'price': amount, 'amount': amount})
    shipping = _money_int(order.shipping_fee)
    if shipping > 0:
        items.append({'name': '運費', 'count': 1, 'word': '式', 'price': shipping, 'amount': shipping})

    # 防呆：品項加總跟訂單金額對不上時（例如舊資料四捨五入），差額補一列，綠界要求兩者相等
    diff = _money_int(order.total_amount) - sum(row['amount'] for row in items)
    if diff:
        items.append({'name': '金額調整', 'count': 1, 'word': '式', 'price': diff, 'amount': diff})
    return items


def issue_b2c_sales_invoice(order):
    """消費者付款成功後開銷售發票：綠界載具、寄到消費者信箱，不列印、不捐贈。"""
    email = (order.user.email if order.user else '') or ''
    items = order_invoice_items(order)
    data = {
        'RelateNumber': f'SO{str(order.order_id).replace("-", "")[:28]}',
        'CustomerEmail': email,
        'CustomerName': (order.user.name if order.user else '')[:60],
        'Print': '0',
        'Donation': '0',
        'CarrierType': '1',
        'CarrierNum': '',
        'TaxType': '1',
        'SalesAmount': _money_int(order.total_amount),
        'InvType': '07',
        'vat': '1',
        'Items': [
            {
                'ItemSeq': index,
                'ItemName': row['name'],
                'ItemCount': row['count'],
                'ItemWord': row['word'],
                'ItemPrice': row['price'],
                'ItemTaxType': '1',
                'ItemAmount': row['amount'],
            }
            for index, row in enumerate(items, start=1)
        ],
    }
    return _call('/B2CInvoice/Issue', data)


def issue_b2c_allowance(order, amount, item_name='退貨退款'):
    """退款時對原銷售發票開折讓（一般開立折讓），以 email 通知消費者。"""
    amount = _money_int(amount)
    email = (order.user.email if order.user else '') or ''
    data = {
        'InvoiceNo': order.invoice_number,
        'InvoiceDate': order.invoice_date.strftime('%Y-%m-%d'),
        'AllowanceNotify': 'E' if email else 'N',
        'CustomerName': (order.user.name if order.user else '')[:60],
        'NotifyMail': email,
        'AllowanceAmount': amount,
        'Items': [{
            'ItemSeq': 1,
            'ItemName': item_name,
            'ItemCount': 1,
            'ItemWord': '式',
            'ItemPrice': amount,
            'ItemTaxType': '1',
            'ItemAmount': amount,
        }],
    }
    return _call('/B2CInvoice/Allowance', data)


def split_tax_inclusive(total):
    """含稅金額拆成 (未稅, 稅額)，稅額四捨五入到元。"""
    total = Decimal(str(total)).quantize(Decimal('1'), rounding=ROUND_HALF_UP)
    sales = (total / (1 + TAX_RATE)).quantize(Decimal('1'), rounding=ROUND_HALF_UP)
    return sales, total - sales


def issue_b2b_fee_invoice(relate_number, buyer_tax_id, total_amount, item_name='退貨期間物流與金流手續費'):
    """手續費發票（B2B）：開給廠商，金額是這期月結單扣的手續費合計（含稅）。"""
    sales, tax = split_tax_inclusive(total_amount)
    data = {
        'RelateNumber': relate_number,
        'CustomerIdentifier': buyer_tax_id,
        'InvType': '07',
        'TaxType': 1,
        'SalesAmount': int(sales),
        'TaxAmount': int(tax),
        'TotalAmount': int(sales + tax),
        'InvoiceRemark': '手續費',
        'Items': [{
            'ItemSeq': 1,
            'ItemName': item_name,
            'ItemCount': 1,
            'ItemWord': '式',
            'ItemPrice': int(sales),
            'ItemAmount': int(sales),
            'ItemTax': int(tax),
        }],
    }
    return _call('/B2BInvoice/Issue', data)
