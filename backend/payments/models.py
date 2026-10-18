from django.db import models


class PaymentTransaction(models.Model):
    """
    商品訂單付款交易紀錄（綠界 ECPay AIO 金流）。
    建立付款時先產生一筆本紀錄並帶 merchant_trade_no 送給 ECPay 當訂單編號，
    之後綠界打 ReturnURL 回來時憑 merchant_trade_no 找回這筆、寫入 ecpay_trade_no 與 raw_response、更新 status。
    """

    STATUS_PENDING = "pending"
    STATUS_PAID = "paid"
    STATUS_FAILED = "failed"
    # 訂單取消時如果這筆已經付款成功，目前系統還沒有自動退款（DoAction 只能在
    # ECPay 正式環境跑，測試帳號無法驗證），先標成「待退款」讓廠商/客服知道
    # 要去綠界後台手動處理，之後正式帳號申請下來、DoAction 串好了再改成自動退款。
    STATUS_REFUND_PENDING = "refund_pending"
    # 退款完成：綠界退刷成功，或客服到綠界後台人工退款後回填；累計退款金額達到付款金額才算
    STATUS_REFUNDED = "refunded"
    # 部分退款：單品項退貨退了一部分，累計退款金額還沒到付款金額
    STATUS_PARTIALLY_REFUNDED = "partially_refunded"

    STATUS_CHOICES = [
        (STATUS_PENDING, "待付款"),
        (STATUS_PAID, "付款成功"),
        (STATUS_FAILED, "付款失敗"),
        (STATUS_REFUND_PENDING, "待退款"),
        (STATUS_PARTIALLY_REFUNDED, "部分退款"),
        (STATUS_REFUNDED, "已退款"),
    ]
    # 曾經付款成功的狀態（之後可能退過款）：挑訂單該顯示哪筆付款紀錄時優先挑這些
    SETTLED_STATUSES = (STATUS_PAID, STATUS_REFUND_PENDING, STATUS_PARTIALLY_REFUNDED, STATUS_REFUNDED)

    payment_transaction_id = models.BigAutoField(primary_key=True)

    order = models.ForeignKey(
        "api.Order", on_delete=models.PROTECT,
        db_column="order_id", related_name="payment_transactions"
    )

    # 對應綠界參數 MerchantTradeNo：我方產生、送給綠界當訂單編號，最長 20 碼英數字，同一組不可重複送單
    merchant_trade_no = models.CharField(max_length=20, unique=True, db_column="merchant_trade_no")

    # 付款金額（新台幣）
    amount = models.DecimalField(max_digits=10, decimal_places=2)

    # 對應綠界回傳參數 TradeNo：綠界端的交易序號，付款結果確定前為空
    ecpay_trade_no = models.CharField(max_length=20, blank=True, null=True, db_column="ecpay_trade_no")

    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=STATUS_PENDING, db_column="status")

    # 累計已退款金額（綠界退刷成功或客服人工退款回填時累加），對帳用
    refunded_amount = models.DecimalField(max_digits=10, decimal_places=2, default=0, db_column="refunded_amount")

    # 綠界 ReturnURL / OrderResultURL 回傳的原始 payload，留底供對帳、除錯
    raw_response = models.JSONField(blank=True, null=True, db_column="raw_response")

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "PaymentTransaction"

    def __str__(self):
        return f"[{self.status}] {self.merchant_trade_no}"
