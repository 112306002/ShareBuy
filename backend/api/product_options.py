"""
商品的多張照片與選項（例如水壺的粉色／藍色／黑色）。

- 照片：Product.image_urls 存所有照片（最多 MAX_PRODUCT_IMAGES 張），第一張同時寫進
  Product.image_url 當封面，商品卡片、購物車、訂單這些只用封面的地方都不用改。
- 選項：Product.option_label 是選項名稱（例如「顏色」），每個選項是一筆 ProductOption，
  各自記庫存、價格跟商品共用。有選項的商品 Product.stock = 選項庫存加總（快取），
  商品列表、售完判斷照舊看 stock；下單時選項跟商品的庫存一起扣（見 constants.deduct_stock_for_lines）。
- 兩層選項：Product.option_label2 是第二層名稱（例如「尺寸」），每筆 ProductOption 是一種組合，
  value1／value2 是兩層各自的值，name 是「粉色 / M」。下游（購物車、訂單、物流、ERP）只看 option_id 與 name。
- 選項售價（選填）：ProductOption.price 有值就是這個選項的售價，沒填用商品售價（selling_price）。
  優惠碼照原本的規則套在實際售價上。選項售價不一樣的商品，活動折扣只能用百分比
  （has_varied_option_prices）：固定金額折完可能讓三入比三個一入還貴。
- 選項成本價（選填）：ProductOption.cost_price 只有平台上架人員能設定（parse_option_costs／apply_option_costs，
  平台端的商品新增／修改才會呼叫），沒填用商品的成本價（option_or_product_cost）。
- 選項照片（選填）：ProductOption.image_url 是這個選項對應的商品照片，商品頁選到選項就跳到這張。
  照片跟著第一層選項走：兩層選項時同一個 value1 的組合要是同一張（parse_options 檢查）。
  只能選商品自己的照片；照片被刪掉後，對應的選項照片在存檔（apply_options）與輸出（serialize_options）時都會清掉。

- 買多優惠（選填）：Product.quantity_prices 是「買 N 件起每件 X 元」的級距，同一筆訂單同商品不同選項的件數合計，
  超過最高級就用最高級的單價。這是促銷，優惠碼照原本的規則再折在這個單價上。
  第一版只開放給選項同價的商品（validate_quantity_prices）。

廠商與平台上架人員新增／修改商品時共用這裡的解析與寫入（vendor._vendor_product_create_impl /
_vendor_product_update_impl，平台端的 admin_product_create / update 也是呼叫它們）。
"""
from api.models import ProductBundleItem, ProductOption
from api.vendor_serializers import ECPAY_GOODS_NAME_FORBIDDEN_PATTERN

MAX_PRODUCT_IMAGES = 9
# 兩層選項時是組合數（例如 6 色 × 8 尺寸 = 48）
MAX_PRODUCT_OPTIONS = 60
OPTION_NAME_MAX_LENGTH = 30
OPTION_LABEL_MAX_LENGTH = 20
MAX_QUANTITY_PRICES = 5
# 兩層組合名稱「值1 / 值2」的分隔；組合後的名稱也要在 OPTION_NAME_MAX_LENGTH 以內（訂單 option_name 欄位長度）
COMBINATION_SEPARATOR = ' / '


class ProductOptionError(ValueError):
    """訊息可以直接顯示給使用者。"""


def parse_image_urls(data):
    """回傳照片網址清單；請求沒帶 image_urls 回傳 None（不更動）。"""
    if 'image_urls' not in data:
        return None
    raw = data.get('image_urls')
    if raw in (None, ''):
        return []
    if not isinstance(raw, list):
        raise ProductOptionError('image_urls 必須是照片網址的陣列')
    urls = []
    for url in raw:
        url = str(url or '').strip()
        if url and url not in urls:
            urls.append(url[:500])
    if len(urls) > MAX_PRODUCT_IMAGES:
        raise ProductOptionError(f'商品照片最多 {MAX_PRODUCT_IMAGES} 張')
    return urls


def combination_name(value1, value2=None):
    return f'{value1}{COMBINATION_SEPARATOR}{value2}' if value2 else value1


def _parse_label(data, key, example):
    label = str(data.get(key) or '').strip()
    if not label:
        raise ProductOptionError(f'請填寫選項名稱，例如「{example}」')
    if len(label) > OPTION_LABEL_MAX_LENGTH:
        raise ProductOptionError(f'選項名稱最多 {OPTION_LABEL_MAX_LENGTH} 個字')
    return label


def _parse_value(raw_value, empty_message):
    value = str(raw_value or '').strip()
    if not value:
        raise ProductOptionError(empty_message)
    if len(value) > OPTION_NAME_MAX_LENGTH:
        raise ProductOptionError(f'選項「{value}」太長，最多 {OPTION_NAME_MAX_LENGTH} 個字')
    # 選項會跟商品名稱一起出現在物流單上，跟商品名稱一樣不能有綠界物流不接受的符號
    if ECPAY_GOODS_NAME_FORBIDDEN_PATTERN.search(value):
        raise ProductOptionError(f'選項「{value}」不可包含 ^ \' ` ! @ # % & * + \\ " < > | _ [ ] 等特殊符號')
    return value


def parse_options(data):
    """
    回傳 (第一層名稱, [{option_id, name, value1, value2, stock, vendor_sku}, ...], 第二層名稱或 None)；
    請求沒帶 options 回傳 None（不更動）。options 是空陣列代表拿掉選項，商品改回單一庫存。
    有 option_label2 就是兩層選項：每一列要有 value1、value2（一種組合）；
    只有一層時每列帶 value1（舊的呼叫方式帶 name 也可以）。
    """
    if 'options' not in data:
        return None
    raw = data.get('options') or []
    if not isinstance(raw, list):
        raise ProductOptionError('options 必須是陣列')
    if not raw:
        return None, [], None
    if len(raw) > MAX_PRODUCT_OPTIONS:
        raise ProductOptionError(f'商品選項（組合）最多 {MAX_PRODUCT_OPTIONS} 個')

    label = _parse_label(data, 'option_label', '顏色')
    two_level = bool(str(data.get('option_label2') or '').strip())
    label2 = _parse_label(data, 'option_label2', '尺寸') if two_level else None
    if two_level and label2 == label:
        raise ProductOptionError('兩層選項的名稱不能一樣')

    options, names = [], set()
    images_by_value1 = {}
    for row in raw:
        if not isinstance(row, dict):
            raise ProductOptionError('選項格式錯誤')
        value1 = _parse_value(row.get('value1') or row.get('name'), f'每個選項都要填{label}')
        value2 = _parse_value(row.get('value2'), f'每個組合都要填{label2}') if two_level else None
        name = combination_name(value1, value2)
        if len(name) > OPTION_NAME_MAX_LENGTH:
            raise ProductOptionError(f'組合「{name}」太長，兩層選項加起來最多 {OPTION_NAME_MAX_LENGTH - len(COMBINATION_SEPARATOR)} 個字')
        if name in names:
            raise ProductOptionError(f'選項「{name}」重複了')
        names.add(name)
        try:
            stock = int(row.get('stock'))
        except (TypeError, ValueError):
            raise ProductOptionError(f'選項「{name}」的庫存要填數字')
        if stock < 0:
            raise ProductOptionError(f'選項「{name}」的庫存不能是負數')
        price = row.get('price')
        if price in (None, ''):
            price = None
        else:
            try:
                price = int(price)
            except (TypeError, ValueError):
                raise ProductOptionError(f'選項「{name}」的售價要填整數')
            if price <= 0:
                raise ProductOptionError(f'選項「{name}」的售價要大於 0')
        image_url = str(row.get('image_url') or '').strip()[:500] or None
        if images_by_value1.setdefault(value1, image_url) != image_url:
            raise ProductOptionError(f'{label}「{value1}」的組合要用同一張照片')
        options.append({
            'option_id': row.get('option_id') or None,
            'name': name,
            'value1': value1,
            'value2': value2,
            'price': price,
            'stock': stock,
            'vendor_sku': (str(row.get('vendor_sku') or '').strip() or None),
            'image_url': image_url,
        })
    return label, options, label2


def apply_images(product, urls):
    product.image_urls = urls
    product.image_url = urls[0] if urls else None
    product.save(update_fields=['image_urls', 'image_url'])


def apply_options(product, label, options, label2=None):
    """
    依送來的清單同步選項：帶 option_id 的更新、沒帶的新增、清單裡沒有的停用（保留給舊訂單查名稱）。
    有選項時 product.stock 改成選項庫存加總。label2 有值代表兩層選項（每一列是一種組合）。
    """
    if options and product.is_bundle:
        raise ProductOptionError('組合商品不能設定選項')
    if options and ProductBundleItem.objects.filter(component=product).exists():
        raise ProductOptionError('這個商品已經放在組合商品裡，不能設定選項（組合不知道要扣哪個選項的庫存）')

    existing = {option.option_id: option for option in ProductOption.objects.filter(product=product)}
    # 照片要先存好（apply_images 在這之前呼叫）；不是這個商品的照片就不記
    product_images = set(product_image_urls(product))
    kept_ids = set()
    for index, row in enumerate(options):
        option = existing.get(_int_or_none(row['option_id']))
        if option is None:
            option = ProductOption(product=product)
        option.name = row['name']
        option.value1 = row.get('value1') or row['name']
        option.value2 = row.get('value2') or None
        option.price = row.get('price')
        option.stock = row['stock']
        option.vendor_sku = row['vendor_sku']
        image_url = row.get('image_url')
        option.image_url = image_url if image_url in product_images else None
        option.sort_order = index
        option.is_active = True
        option.save()
        kept_ids.add(option.option_id)

    ProductOption.objects.filter(product=product).exclude(option_id__in=kept_ids).update(is_active=False)

    product.option_label = label if options else None
    product.option_label2 = label2 if options and label2 else None
    update_fields = ['option_label', 'option_label2']
    if options:
        product.stock = sum(row['stock'] for row in options)
        update_fields.append('stock')
    product.save(update_fields=update_fields)


def _int_or_none(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def active_options(product):
    return [option for option in product.options.all() if option.is_active]


def serialize_options(product, include_sku=False):
    rows = []
    product_images = set(product_image_urls(product))
    for option in active_options(product):
        row = {
            'option_id': option.option_id,
            'name': option.name,
            # 兩層選項時商品頁用 value1／value2 組出兩排按鈕；舊資料沒有 value1 時退回 name
            'value1': option.value1 or option.name,
            'value2': option.value2 or None,
            # 實際售價（選項沒填就是商品售價）；price_override 是選項自己設定的售價，編輯畫面用
            'price': selling_price(product, option),
            'price_override': option.price,
            'stock': option.stock,
            # 選項對應的商品照片；照片後來被刪掉的不回傳
            'image_url': option.image_url if option.image_url in product_images else None,
        }
        if include_sku:
            # 廠商端、平台端的商品列表才帶料號與成本價（消費者看不到）
            row['vendor_sku'] = option.vendor_sku
            row['cost_price'] = float(option.cost_price) if option.cost_price is not None else None
        rows.append(row)
    return rows


def parse_option_costs(data):
    """
    平台端上架時各選項的成本價：回傳 {選項名稱: Decimal 或 None}，請求沒帶 options 回傳 None。
    選項名稱跟 parse_options 一樣由 value1／value2 組成；空白代表用商品的成本價。
    """
    from decimal import Decimal, InvalidOperation

    if 'options' not in data or not isinstance(data.get('options'), list):
        return None
    two_level = bool(str(data.get('option_label2') or '').strip())
    costs = {}
    for row in data.get('options') or []:
        if not isinstance(row, dict):
            continue
        value1 = str(row.get('value1') or row.get('name') or '').strip()
        value2 = str(row.get('value2') or '').strip() if two_level else None
        name = combination_name(value1, value2)
        raw = row.get('cost_price')
        if raw in (None, ''):
            costs[name] = None
            continue
        try:
            cost = Decimal(str(raw)).quantize(Decimal('0.01'))
        except (InvalidOperation, ValueError):
            raise ProductOptionError(f'選項「{name}」的成本價要填數字')
        if cost < 0:
            raise ProductOptionError(f'選項「{name}」的成本價不能是負數')
        costs[name] = cost
    return costs


def apply_option_costs(product, costs):
    """把平台填的各選項成本價存進去（選項已經由 apply_options 建好）。"""
    for option in active_options(product):
        cost = costs.get(option.name)
        if option.cost_price != cost:
            option.cost_price = cost
            option.save(update_fields=['cost_price'])


def option_or_product_cost(product, option=None):
    """品項的單件成本價：選項有自己的成本價就用選項的，否則用商品的（都沒有回傳 None）。"""
    if option is not None and option.cost_price is not None:
        return option.cost_price
    return product.cost_price if product else None


def selling_price(product, option=None):
    """消費者實際要付的單價（優惠碼折扣前）：選項有自己的售價就用選項的，否則用商品的特價／原價。"""
    if option is not None and option.price:
        return option.price
    return product.discounted_price or product.price


def price_range(product):
    """
    商品的售價範圍 (最低, 最高)：選項有不同售價或有買多優惠時列表顯示「NT$590 起」，都沒有時兩個值一樣。
    買多優惠的最低價是最高級距的單價。
    """
    prices = [selling_price(product, option) for option in active_options(product)] or [selling_price(product)]
    prices += [tier['unit_price'] for tier in product.quantity_prices or []]
    return min(prices), max(prices)


def parse_quantity_prices(data):
    """回傳依件數排序的買多優惠級距；請求沒帶 quantity_prices 回傳 None（不更動）。"""
    if 'quantity_prices' not in data:
        return None
    raw = data.get('quantity_prices') or []
    if not isinstance(raw, list):
        raise ProductOptionError('quantity_prices 必須是陣列')
    if len(raw) > MAX_QUANTITY_PRICES:
        raise ProductOptionError(f'買多優惠最多 {MAX_QUANTITY_PRICES} 個級距')
    tiers = {}
    for row in raw:
        try:
            min_quantity, unit_price = int(row['min_quantity']), int(row['unit_price'])
        except (KeyError, TypeError, ValueError):
            raise ProductOptionError('買多優惠的件數和單價都要填整數')
        if min_quantity < 2:
            raise ProductOptionError('買多優惠的件數要 2 件以上')
        if unit_price <= 0:
            raise ProductOptionError('買多優惠的單價要大於 0')
        if min_quantity in tiers:
            raise ProductOptionError(f'買多優惠的 {min_quantity} 件重複了')
        tiers[min_quantity] = unit_price
    result = [{'min_quantity': quantity, 'unit_price': tiers[quantity]} for quantity in sorted(tiers)]
    for lower, higher in zip(result, result[1:]):
        if higher['unit_price'] >= lower['unit_price']:
            raise ProductOptionError('買多優惠要件數越多單價越低')
    return result


def validate_quantity_prices(product):
    """商品、選項都寫入後才檢查（改售價也可能讓原本的級距不成立）；要在交易內呼叫，有錯才能整筆復原。"""
    if not product.quantity_prices:
        return
    if product.is_bundle:
        raise ProductOptionError('組合商品不能設定買多優惠')
    if has_varied_option_prices(product):
        raise ProductOptionError('選項售價不同的商品不能設定買多優惠')
    option = ProductOption.objects.filter(product=product, is_active=True).first()
    base_price = selling_price(product, option)
    if product.quantity_prices[0]['unit_price'] >= base_price:
        raise ProductOptionError(f'買多優惠的單價要低於售價 {base_price} 元')


def quantity_unit_price(product, total_quantity, option=None):
    """買 total_quantity 件時的單價（優惠碼折扣前）：達到買多優惠級距就用級距的單價。"""
    price = selling_price(product, option)
    for tier in product.quantity_prices or []:
        if total_quantity >= tier['min_quantity']:
            price = tier['unit_price']
    return price


def has_varied_option_prices(product):
    """選項的實際售價是否不只一種。直接查資料庫，才看得到同一個 request 剛寫入的選項。"""
    options = ProductOption.objects.filter(product=product, is_active=True)
    return len({selling_price(product, option) for option in options}) > 1


def product_image_urls(product):
    """商品頁輪播用：image_urls 沒資料的舊商品退回只有封面。"""
    if product.image_urls:
        return list(product.image_urls)
    return [product.image_url] if product.image_url else []


def option_image_url(product, option=None):
    """購物車這類一個品項一張圖的地方：選項有指定照片（而且還是商品的照片）就用它，否則用封面。"""
    if option is not None and option.image_url and option.image_url in product_image_urls(product):
        return option.image_url
    return product.image_url


def item_display_name(item):
    """訂單品項的顯示名稱：有選項的寫成「商品（選項）」；發票、金流、物流單、匯出報表用。"""
    name = item.product.product_name if item.product else '商品'
    return f'{name}（{item.option_name}）' if getattr(item, 'option_name', None) else name


def item_vendor_sku(item):
    """廠商 ERP 料號：選項有自己的料號就用選項的，沒有用商品的。"""
    option = getattr(item, 'option', None) if getattr(item, 'option_id', None) else None
    if option and option.vendor_sku:
        return option.vendor_sku
    return item.product.vendor_sku if item.product else None
