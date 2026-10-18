"""
商品的多張照片與選項（例如水壺的粉色／藍色／黑色）。

- 照片：Product.image_urls 存所有照片（最多 MAX_PRODUCT_IMAGES 張），第一張同時寫進
  Product.image_url 當封面，商品卡片、購物車、訂單這些只用封面的地方都不用改。
- 選項：Product.option_label 是選項名稱（例如「顏色」），每個選項是一筆 ProductOption，
  各自記庫存、價格跟商品共用。有選項的商品 Product.stock = 選項庫存加總（快取），
  商品列表、售完判斷照舊看 stock；下單時選項跟商品的庫存一起扣（見 constants.deduct_stock_for_lines）。

廠商與平台上架人員新增／修改商品時共用這裡的解析與寫入（vendor._vendor_product_create_impl /
_vendor_product_update_impl，平台端的 admin_product_create / update 也是呼叫它們）。
"""
from api.models import ProductBundleItem, ProductOption
from api.vendor_serializers import ECPAY_GOODS_NAME_FORBIDDEN_PATTERN

MAX_PRODUCT_IMAGES = 9
MAX_PRODUCT_OPTIONS = 20
OPTION_NAME_MAX_LENGTH = 30
OPTION_LABEL_MAX_LENGTH = 20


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


def parse_options(data):
    """
    回傳 (選項名稱, [{option_id, name, stock, vendor_sku}, ...])；請求沒帶 options 回傳 None（不更動）。
    options 是空陣列代表拿掉選項，商品改回單一庫存。
    """
    if 'options' not in data:
        return None
    raw = data.get('options') or []
    if not isinstance(raw, list):
        raise ProductOptionError('options 必須是陣列')
    if not raw:
        return None, []
    if len(raw) > MAX_PRODUCT_OPTIONS:
        raise ProductOptionError(f'商品選項最多 {MAX_PRODUCT_OPTIONS} 個')

    label = str(data.get('option_label') or '').strip()
    if not label:
        raise ProductOptionError('請填寫選項名稱，例如「顏色」')
    if len(label) > OPTION_LABEL_MAX_LENGTH:
        raise ProductOptionError(f'選項名稱最多 {OPTION_LABEL_MAX_LENGTH} 個字')

    options, names = [], set()
    for row in raw:
        if not isinstance(row, dict):
            raise ProductOptionError('選項格式錯誤')
        name = str(row.get('name') or '').strip()
        if not name:
            raise ProductOptionError('每個選項都要填名稱')
        if len(name) > OPTION_NAME_MAX_LENGTH:
            raise ProductOptionError(f'選項「{name}」太長，最多 {OPTION_NAME_MAX_LENGTH} 個字')
        # 選項會跟商品名稱一起出現在物流單上，跟商品名稱一樣不能有綠界物流不接受的符號
        if ECPAY_GOODS_NAME_FORBIDDEN_PATTERN.search(name):
            raise ProductOptionError(f'選項「{name}」不可包含 ^ \' ` ! @ # % & * + \\ " < > | _ [ ] 等特殊符號')
        if name in names:
            raise ProductOptionError(f'選項「{name}」重複了')
        names.add(name)
        try:
            stock = int(row.get('stock'))
        except (TypeError, ValueError):
            raise ProductOptionError(f'選項「{name}」的庫存要填數字')
        if stock < 0:
            raise ProductOptionError(f'選項「{name}」的庫存不能是負數')
        options.append({
            'option_id': row.get('option_id') or None,
            'name': name,
            'stock': stock,
            'vendor_sku': (str(row.get('vendor_sku') or '').strip() or None),
        })
    return label, options


def apply_images(product, urls):
    product.image_urls = urls
    product.image_url = urls[0] if urls else None
    product.save(update_fields=['image_urls', 'image_url'])


def apply_options(product, label, options):
    """
    依送來的清單同步選項：帶 option_id 的更新、沒帶的新增、清單裡沒有的停用（保留給舊訂單查名稱）。
    有選項時 product.stock 改成選項庫存加總。
    """
    if options and product.is_bundle:
        raise ProductOptionError('組合商品不能設定選項')
    if options and ProductBundleItem.objects.filter(component=product).exists():
        raise ProductOptionError('這個商品已經放在組合商品裡，不能設定選項（組合不知道要扣哪個選項的庫存）')

    existing = {option.option_id: option for option in ProductOption.objects.filter(product=product)}
    kept_ids = set()
    for index, row in enumerate(options):
        option = existing.get(_int_or_none(row['option_id']))
        if option is None:
            option = ProductOption(product=product)
        option.name = row['name']
        option.stock = row['stock']
        option.vendor_sku = row['vendor_sku']
        option.sort_order = index
        option.is_active = True
        option.save()
        kept_ids.add(option.option_id)

    ProductOption.objects.filter(product=product).exclude(option_id__in=kept_ids).update(is_active=False)

    product.option_label = label if options else None
    update_fields = ['option_label']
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
    for option in active_options(product):
        row = {'option_id': option.option_id, 'name': option.name, 'stock': option.stock}
        if include_sku:
            row['vendor_sku'] = option.vendor_sku
        rows.append(row)
    return rows


def product_image_urls(product):
    """商品頁輪播用：image_urls 沒資料的舊商品退回只有封面。"""
    if product.image_urls:
        return list(product.image_urls)
    return [product.image_url] if product.image_url else []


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
