"""
搶購壓測跑完後，檢查搶購商品有沒有被超賣（步驟見 loadtest/README.md）：

    python loadtest/check_oversell.py

只讀 config.loadtest_settings 的本機資料庫。
"""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'backend'))
os.environ['DJANGO_SETTINGS_MODULE'] = 'config.loadtest_settings'

import django  # noqa: E402

django.setup()

from django.db.models import Sum  # noqa: E402

from api.management.commands.seed_loadtest import HOT_PRODUCT_NAME, VENDOR_ID  # noqa: E402
from api.models import OrderItem, Product  # noqa: E402

hot_stock = int(sys.argv[1]) if len(sys.argv) > 1 else 50
product = Product.objects.get(vendor_id=VENDOR_ID, product_name=HOT_PRODUCT_NAME)
sold = OrderItem.objects.filter(product=product).aggregate(total=Sum('quantity'))['total'] or 0
orders = OrderItem.objects.filter(product=product).values('order_id').distinct().count()

print(f'原始庫存：{hot_stock}')
print(f'成立訂單：{orders} 筆，共賣出 {sold} 件')
print(f'目前庫存：{product.stock}')
if sold > hot_stock:
    print(f'超賣 {sold - hot_stock} 件')
    sys.exit(1)
print('沒有超賣')
