"""
定期執行的排程腳本：把已送達超過 7 天（RETURN_REQUEST_WINDOW_DAYS）、消費者卻還沒按下
「確認收貨」的訂單自動標記為完成——完成時才會建立 KOC 分潤（Earnings）與廠商貨款
（VendorReceivable），這是這兩筆帳唯一的觸發點。

這個同步平常是「順便」執行的：消費者打開「我的訂單」頁面、或平台財務人員操作月結／
KOC 撥款相關功能時都會順便跑一次（見 api/views/consumer/orders.py 的
sync_auto_completed_orders、api/views/platform/vendor_finance.py 的
_complete_due_orders）。但這只是盡力而為，不是保證——如果消費者從此不再打開訂單頁面，
平台也剛好沒有操作到那些功能，訂單會一直卡著不完成，KOC 分潤也就一直不會建立。
這支指令提供一個不依賴使用者行為的保底排程，確保訂單不會卡住太久。

用法：
    python manage.py complete_due_orders            # 正式執行
    python manage.py complete_due_orders --dry-run   # 只列出符合條件的筆數，不實際完成

建議搭配 Render Cron Jobs（或其他排程工具）每天執行一次。
"""

from datetime import timedelta

from django.core.management.base import BaseCommand
from django.utils import timezone

from api.models import Order
from api.views.constants import RETURN_REQUEST_WINDOW_DAYS, is_order_auto_completable


class Command(BaseCommand):
    help = "把送達滿 7 天、消費者還沒確認收貨的訂單自動完成（建立 KOC 分潤與廠商貨款）"

    def add_arguments(self, parser):
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="只列出符合條件的訂單，不實際完成",
        )

    def handle(self, *args, **options):
        dry_run = options["dry_run"]
        cutoff = timezone.now() - timedelta(days=RETURN_REQUEST_WINDOW_DAYS)

        candidates = (
            Order.objects
            .filter(
                shipping_status='delivered',
                delivered_at__isnull=False,
                delivered_at__lt=cutoff,
                payment_status__in=['paid', 'completed'],
            )
            .exclude(order_status__in=['completed', 'cancelled'])
            .order_by('delivered_at')
        )

        eligible = [order for order in candidates if is_order_auto_completable(order)]
        self.stdout.write(f"共 {len(eligible)} 筆訂單送達超過 {RETURN_REQUEST_WINDOW_DAYS} 天、符合自動完成條件")

        if dry_run:
            self.stdout.write(self.style.WARNING("── DRY RUN，不會完成訂單 ──"))
            for order in eligible:
                self.stdout.write(
                    f"  order_id={order.order_id} user_id={order.user_id} "
                    f"delivered_at={order.delivered_at}"
                )
            return

        # 實際執行走跟「我的訂單」頁面、平台財務操作完全同一套邏輯（不重複寫一份），
        # force=True 繞過節流，確保這次排程一定會真的跑。
        from api.views.consumer.orders import sync_auto_completed_orders

        completed_count = sync_auto_completed_orders(force=True)

        self.stdout.write(self.style.SUCCESS("── 執行結果 ──"))
        self.stdout.write(f"已自動完成：{completed_count} 筆")
