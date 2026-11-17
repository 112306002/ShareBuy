"""
建立壓力測試用的假資料（步驟見 loadtest/README.md）：

    python manage.py seed_loadtest --settings=config.loadtest_settings

只能搭配 config.loadtest_settings 使用，其他設定（尤其是正式環境）會直接拒絕執行。
建立的資料：
- 1 家廠商、1 個進行中的活動，活動底下 --products 個商品（庫存充足）
- 1 個「搶購商品」，庫存只有 --hot-stock 件，用來檢查併發下單會不會超賣
- --kocs 位 KOC，每位有一組推廣優惠碼（LT-KOC-0001 ...）
- --consumers 位消費者帳號（lt0001@loadtest.local ...，密碼都是 LOADTEST_PASSWORD）
重複執行會先刪掉上一次建立的壓測資料再重建。
"""
from datetime import timedelta

from django.conf import settings
from django.contrib.auth.hashers import make_password
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from api.models import (
    KOC, Application, CampaignProduct, Campaigns, Cart, CouponNew, KOCMissionNew, Product, User, Vendor,
)

LOADTEST_PASSWORD = 'loadtest-pass-123'
VENDOR_ID = 'VLOAD1'
CONSUMER_EMAIL = 'lt{:04d}@loadtest.local'
KOC_EMAIL = 'ltkoc{:04d}@loadtest.local'
PROMO_CODE = 'LT-KOC-{:04d}'
HOT_PRODUCT_NAME = '壓測搶購商品'


class Command(BaseCommand):
    help = '建立壓力測試用的假資料（只能在 config.loadtest_settings 下執行）'

    def add_arguments(self, parser):
        parser.add_argument('--products', type=int, default=200)
        parser.add_argument('--kocs', type=int, default=20)
        parser.add_argument('--consumers', type=int, default=500)
        parser.add_argument('--hot-stock', type=int, default=50)

    def handle(self, *args, **options):
        if settings.SETTINGS_MODULE != 'config.loadtest_settings':
            raise CommandError('只能搭配 --settings=config.loadtest_settings 執行，避免把假資料寫進正式資料庫')

        with transaction.atomic():
            self._clear()
            self._seed(options)

        self.stdout.write(self.style.SUCCESS(
            f"完成：商品 {options['products']} 個 + 搶購商品 1 個（庫存 {options['hot_stock']}）、"
            f"KOC {options['kocs']} 位、消費者 {options['consumers']} 位"
        ))

    def _clear(self):
        # 訂單、購物車等跟著使用者和商品一起刪掉（外鍵 CASCADE）
        User.objects.filter(email__endswith='@loadtest.local').delete()
        Campaigns.objects.filter(vendor_id=VENDOR_ID).delete()
        Product.objects.filter(vendor_id=VENDOR_ID).delete()
        Vendor.objects.filter(vendor_id=VENDOR_ID).delete()

    def _seed(self, options):
        vendor = Vendor.objects.create(
            vendor_id=VENDOR_ID, company_name='壓測廠商', contact_name='壓測', email='vendor@loadtest.local',
            password=make_password(LOADTEST_PASSWORD), tax_id='00000000', status='approved',
        )
        now = timezone.now()
        campaign = Campaigns.objects.create(
            vendor=vendor, name='壓測活動', reward_type='commission', budget=0, status='active',
            start_date=now - timedelta(days=1), end_date=now + timedelta(days=30),
        )

        # MySQL 的 bulk_create 不會回填主鍵，後面要關聯活動，所以逐筆建立
        products = [
            Product.objects.create(
                vendor_id=VENDOR_ID, product_name=f'壓測商品 {i:03d}', price=500 + i, cost_price=300,
                stock=100000, status='active', category='壓測',
            )
            for i in range(1, options['products'] + 1)
        ]
        products.append(Product.objects.create(
            vendor_id=VENDOR_ID, product_name=HOT_PRODUCT_NAME, price=999, cost_price=500,
            stock=options['hot_stock'], status='active', category='壓測',
        ))
        CampaignProduct.objects.bulk_create([
            CampaignProduct(campaign=campaign, product=p, discount_type='percentage', discount_value=10)
            for p in products
        ])

        # 雜湊很花時間，所有帳號共用同一組密碼雜湊
        password_hash = make_password(LOADTEST_PASSWORD)
        for i in range(1, options['kocs'] + 1):
            user = User.objects.create(
                role='1', name=f'壓測KOC{i}', email=KOC_EMAIL.format(i), password=password_hash, phone='0900000000',
            )
            koc = KOC.objects.create(user=user, approval_status='approved')
            application = Application.objects.create(koc=koc, campaign=campaign, status='approved')
            mission = KOCMissionNew.objects.create(application=application, koc=koc, stage='promoting')
            CouponNew.objects.create(kocmission=mission, promotion_code=PROMO_CODE.format(i), status='active')

        for i in range(1, options['consumers'] + 1):
            user = User.objects.create(
                role='2', name=f'壓測消費者{i}', email=CONSUMER_EMAIL.format(i),
                password=password_hash, phone='0900000000', is_verified=True,
            )
            Cart.objects.create(user=user, status='active')
