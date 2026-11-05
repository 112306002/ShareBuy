"""
一次性補跑腳本：補發「活動到期前下單、到期後才完成」而漏掉的 KOC 分潤。

以前訂單完成時優惠碼已經過期就不算分潤，現在改成會算（見 calculate_order_commission），
這支把舊訂單補上。依訂單完成時間先後處理，累進級距才排得對；金額算在訂單完成的月份。

安全性：
    已經算過分潤的訂單會跳過，可以重複執行。已全額退款的不補，單品項退款只算沒退的件數。
    只會處理過期的優惠碼，被停用的（平台終止、KOC 退貨等）不會補。

用法：
    python manage.py backfill_expired_coupon_commissions --dry-run    # 試算，不寫入
    python manage.py backfill_expired_coupon_commissions              # 正式入帳到 KOC 錢包
"""

from django.core.management.base import BaseCommand
from django.db import transaction

from api.models import CouponNew, Earnings, Order
from api.views.platform import calculate_order_commission


class Command(BaseCommand):
    help = '補發活動到期後才完成的訂單漏掉的 KOC 分潤（--dry-run 只試算）'

    def add_arguments(self, parser):
        parser.add_argument('--dry-run', action='store_true', help='只試算金額，不寫入資料庫')

    def handle(self, *args, **options):
        codes = CouponNew.objects.filter(status='expired').values_list('promotion_code', flat=True)
        orders = (
            Order.objects
            .filter(order_status='completed', promotion_code__in=codes)
            .exclude(order_id__in=Earnings.objects.filter(order__isnull=False).values('order_id'))
            .order_by('completed_at', 'created_at')
        )

        created = total = 0
        # 試算也真的跑一次再整批復原，前面的訂單才會影響後面的累進級距
        with transaction.atomic():
            for order in orders:
                try:
                    result = calculate_order_commission(order)
                except ValueError as error:
                    self.stderr.write(f'訂單 {order.order_id} 略過：{error}')
                    continue
                if result['created']:
                    created += 1
                    total += result['commission_amount']
                    self.stdout.write(f"訂單 {order.order_id}：NT$ {result['commission_amount']}")
            if options['dry_run']:
                transaction.set_rollback(True)

        action = '會補發' if options['dry_run'] else '已補發'
        self.stdout.write(f'{action} {created} 筆，共 NT$ {total}')
