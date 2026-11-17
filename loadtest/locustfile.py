"""
ShareBuy 壓力測試情境（步驟見 loadtest/README.md）。

只能打本機用 config.loadtest_settings 啟動的後端，資料由 seed_loadtest 建立。

兩種使用者：
- Shopper：模擬一般流量。逛商品列表、看商品頁、點 KOC 推廣連結、登入後加入購物車、偶爾下單
- HotSaleBuyer：模擬搶購。所有人同時搶庫存只有 50 件的商品，用來檢查會不會超賣
  （只在指定 --tags hotsale 或用 HotSaleBuyer 類別時跑）
"""
import itertools
import random
import threading

from locust import HttpUser, between, tag, task

PASSWORD = 'loadtest-pass-123'
CONSUMER_COUNT = 500
KOC_COUNT = 20
HOT_PRODUCT_NAME = '壓測搶購商品'

# 每個虛擬使用者登入不同的消費者帳號
_account_numbers = itertools.cycle(range(1, CONSUMER_COUNT + 1))
_account_lock = threading.Lock()


def _next_email():
    with _account_lock:
        return f'lt{next(_account_numbers):04d}@loadtest.local'


ORDER_BODY = {
    'recipient': '壓測者',
    'recipient_phone': '0900000000',
    'recipient_address': '台北市文山區指南路二段64號',
    'recipient_city': '台北市',
    'recipient_district': '文山區',
    'recipient_postal_code': '116',
    'shipping_method': 'home',
}


class _LoggedInUser(HttpUser):
    abstract = True

    def on_start(self):
        res = self.client.post('/api/user/login', json={'email': _next_email(), 'password': PASSWORD}, name='登入')
        data = res.json()
        self.user_id = data['userId']
        self.client.headers['Authorization'] = f"Bearer {data['token']}"
        products = self.client.get('/api/consumer/products', name='商品列表').json()
        self.product_ids = [p['Product_id'] for p in products if p['Product_name'] != HOT_PRODUCT_NAME]
        self.hot_product_id = next(p['Product_id'] for p in products if p['Product_name'] == HOT_PRODUCT_NAME)

    def place_order(self, product_id, name):
        body = {**ORDER_BODY, 'User_id': self.user_id, 'items': [{'Product_id': product_id, 'Quantity': 1}]}
        with self.client.post('/api/consumer/order/create', json=body, name=name, catch_response=True) as res:
            # 庫存不足是預期中的拒絕，不算系統錯誤
            if res.status_code == 400 and '庫存' in res.text:
                res.success()


class Shopper(_LoggedInUser):
    wait_time = between(1, 3)

    @tag('browse')
    @task(10)
    def browse_list(self):
        self.client.get('/api/consumer/products', name='商品列表')

    @tag('browse')
    @task(8)
    def view_detail(self):
        self.client.get(f'/api/consumer/product/detail?Product_id={random.choice(self.product_ids)}', name='商品頁')

    @tag('browse')
    @task(5)
    def click_koc_link(self):
        code = f'LT-KOC-{random.randint(1, KOC_COUNT):04d}'
        self.client.get(f'/api/link/{code}', name='KOC 推廣連結', headers={'User-Agent': 'Mozilla/5.0 (loadtest)'})

    @tag('cart')
    @task(3)
    def add_to_cart(self):
        cart = self.client.post('/api/consumer/cart/create', json={'User_id': self.user_id}, name='取得購物車').json()
        self.client.post('/api/consumer/cart/item/add', json={
            'User_id': self.user_id, 'Cart_id': cart['Cart_id'],
            'Product_id': random.choice(self.product_ids), 'Quantity': 1,
        }, name='加入購物車')

    @tag('order')
    @task(1)
    def order(self):
        self.place_order(random.choice(self.product_ids), '下單')


class HotSaleBuyer(_LoggedInUser):
    """搶購：每個人不停下單同一個商品，直到庫存用完。跑完用 check_oversell.py 檢查有沒有超賣。"""
    wait_time = between(0, 0.2)

    @tag('hotsale')
    @task
    def grab(self):
        self.place_order(self.hot_product_id, '搶購下單')
