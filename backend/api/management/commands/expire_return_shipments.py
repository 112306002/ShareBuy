"""
定期執行的排程腳本：檢查已經建立逆物流（7-ELEVEN 交貨便或黑貓到府收件）、
但已經超過 7 天寄件期限（return_ship_deadline 已過）仍未寄出（狀態還停在
approved，沒有進入 returning 之後的階段）的退貨申請，自動取消申請
（status='cancelled'、cancelled_by='system'，並標記 return_ship_expired=True）。

7-ELEVEN 退貨取消前會先向綠界查詢交貨便狀態：消費者其實寄了、只是綠界通知沒送到的，
會改成「商品退回中」，不取消。宅配退貨查不到退貨的物流狀態（沿用原訂單物流編號），
如果黑貓其實收件了而被取消，廠商收到後仍可在後台確認收貨（platform_returns.can_confirm_after_auto_cancel）。

取消後這筆不再算「處理中」：訂單的廠商貨款可以照常月結、廠商後台不會一直顯示
「等待確認收貨」；消費者只要訂單還在鑑賞期內（create_return_request 的期限檢查），
可以重新申請退貨，重新走一次自動流程、產生新的寄件資料。

同一支排程也處理廠商驗收逾期：退貨送到廠商後（綠界通知黑貓配完、7-ELEVEN 廠商已取件）
超過驗收期限（vendor_inspection_deadline，2 個工作天）還沒確認收貨的，系統視為商品正常並直接退款
（沒開綠界自動退款時停在「待人工退款」；platform_returns.auto_accept_overdue_inspection）。

用法：
    python manage.py expire_return_shipments             # 正式執行
    python manage.py expire_return_shipments --dry-run    # 只列出符合條件的筆數，不實際取消

建議搭配 Render Cron Jobs（或其他排程工具）每小時執行一次。沒有設排程時，
廠商退貨頁、平台退貨頁、客服工作台、消費者退貨列表被打開時也會順便處理
（platform_returns.maybe_run_return_deadlines，每 10 分鐘最多一次、每次最多 20 筆）。
"""

from django.core.management.base import BaseCommand
from django.utils import timezone

from api.models import ReturnRequest
from api.platform_returns import run_return_deadlines


class Command(BaseCommand):
    help = "自動取消超過 7 天寄件期限仍未寄出的退貨申請；廠商驗收逾期的退貨視為商品正常"

    def add_arguments(self, parser):
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="只列出符合條件的退貨申請，不實際取消",
        )

    def handle(self, *args, **options):
        dry_run = options["dry_run"]
        now = timezone.now()

        overdue = ReturnRequest.objects.filter(
            return_ship_deadline__isnull=False,
            return_ship_deadline__lte=now,
            status="approved",
        )

        total = overdue.count()
        self.stdout.write(f"共 {total} 筆退貨超過 7 天寄件期限未寄出")

        inspection_overdue = ReturnRequest.objects.filter(
            status="returning",
            vendor_inspection_deadline__isnull=False,
            vendor_inspection_deadline__lte=now,
        )
        self.stdout.write(f"共 {inspection_overdue.count()} 筆退貨廠商超過驗收期限未回報")

        if dry_run:
            self.stdout.write(self.style.WARNING("── DRY RUN，不會取消 ──"))
            for r in overdue:
                self.stdout.write(
                    f"  return_id={r.return_id} "
                    f"return_method={r.return_method} "
                    f"return_ship_deadline={r.return_ship_deadline}"
                )
            return

        # 排程不限筆數，一次處理完；跟打開頁面時順便處理的是同一套邏輯
        counts = run_return_deadlines(limit=None, log=self.stdout.write)

        self.stdout.write(self.style.SUCCESS("── 執行結果 ──"))
        self.stdout.write(f"已自動取消：{counts['cancelled']} 筆")
        self.stdout.write(f"查詢後確認已寄出（不取消）：{counts['shipped']} 筆")
        self.stdout.write(f"驗收逾期、視為商品正常並退款：{counts['refunded']} 筆")
