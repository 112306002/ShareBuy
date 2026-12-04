from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models, transaction
from decimal import Decimal
import uuid

from api.encrypted_fields import EncryptedCharField
from api.shipping_fee import SHIPPING_FEE_PAYER_CHOICES

# ==============================================================================
# 1. User / KOC / Campaigns / Order / OrderItem
# ==============================================================================

class User(models.Model):
    user_id = models.CharField(max_length=50, unique=True, primary_key=True)
    role = models.CharField(max_length=20)
    name = models.CharField(max_length=100)
    display_name = models.CharField(max_length=100, blank=True, default='', db_column='display_name') 
    email = models.EmailField(unique=True)
    password = models.CharField(max_length=128)
    phone = models.CharField(max_length=20)
    created_at = models.DateTimeField(auto_now_add=True)
    password_updated_at = models.DateTimeField(null=True, blank=True, db_column='password_updated_at')
    # 預設 True 是為了不影響這個欄位加進來之前就已經存在的帳號；
    # 新註冊的帳號會在 user_signup 裡明確設成 False，寄出驗證碼後才會被翻成 True
    is_verified = models.BooleanField(default=True, db_column='is_verified')
    # 登入 token 帶著這個版本號，加 1 就讓所有舊 token 失效（例如 Email 變更後，見 api/auth_tokens.py）
    token_version = models.PositiveIntegerField(default=0, db_column='token_version')
    # 使用者刪除帳號的時間（去識別化，見 api/account_deletion.py），null 代表帳號正常
    deleted_at = models.DateTimeField(null=True, blank=True, db_column='deleted_at')

    class Meta:
        db_table = 'User'

    def save(self, *args, **kwargs):
        if not self.user_id:
            with transaction.atomic():
                # 只看 U+數字 格式的編號，避免 demo 資料（如 UDEMO1）排在最後導致 int() 失敗
                last_user = (
                    User.objects.select_for_update()
                    .filter(user_id__regex=r'^U[0-9]+$')
                    .order_by('-user_id')
                    .first()
                )
                if last_user:
                    next_num = int(last_user.user_id[1:]) + 1
                else:
                    next_num = 1
                self.user_id = f"U{next_num:05d}"
        super().save(*args, **kwargs)

    def __str__(self):
        return f"[{self.role}] {self.name}"


class EmailChangeRequest(models.Model):
    """
    變更 Email 的申請：驗證碼寄到新信箱，輸入正確後才真的變更（見 api/account_security.py），
    避免打錯字後忘記密碼的驗證碼寄到別人的信箱。user 和 vendor 只會有一個。
    """
    request_id = models.AutoField(primary_key=True)
    user = models.ForeignKey(User, on_delete=models.CASCADE, null=True, blank=True, related_name='email_change_requests')
    vendor = models.ForeignKey('Vendor', on_delete=models.CASCADE, null=True, blank=True, related_name='email_change_requests')
    new_email = models.EmailField(max_length=255)
    code = models.CharField(max_length=64)  # 只存雜湊，見 api/verification_codes.py
    failed_attempts = models.PositiveSmallIntegerField(default=0)
    expires_at = models.DateTimeField()
    used_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'Email_Change_Request'

    def __str__(self):
        return f"EmailChangeRequest {self.request_id}"


class AccountDeletionLog(models.Model):
    """帳號刪除紀錄，證明有處理當事人的刪除請求。不存任何個資，user_id 也不是外鍵"""
    log_id = models.AutoField(primary_key=True)
    user_id = models.CharField(max_length=50)
    role = models.CharField(max_length=20)
    # 這個帳號有分潤或撥款紀錄，本名和勞報單依法保留
    financial_records_kept = models.BooleanField(default=False)
    deleted_at = models.DateTimeField()

    class Meta:
        db_table = 'Account_Deletion_Log'

    def __str__(self):
        return f"AccountDeletionLog for {self.user_id}"


class PasswordResetCode(models.Model):
    """忘記密碼流程用的驗證碼，寄到使用者信箱後憑碼重設密碼"""
    reset_id = models.AutoField(primary_key=True)
    user = models.ForeignKey(User, on_delete=models.CASCADE, db_column='user_id', related_name='password_reset_codes')
    code = models.CharField(max_length=64)  # 只存雜湊，見 api/verification_codes.py
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()
    is_used = models.BooleanField(default=False)

    class Meta:
        db_table = 'PasswordResetCode'

    def __str__(self):
        return f"PasswordResetCode for {self.user_id}"


class EmailVerificationCode(models.Model):
    """註冊時驗證信箱真的存在用的驗證碼"""
    verification_id = models.AutoField(primary_key=True)
    user = models.ForeignKey(User, on_delete=models.CASCADE, db_column='user_id', related_name='email_verification_codes')
    code = models.CharField(max_length=64)  # 只存雜湊，見 api/verification_codes.py
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()
    is_used = models.BooleanField(default=False)

    class Meta:
        db_table = 'EmailVerificationCode'

    def __str__(self):
        return f"EmailVerificationCode for {self.user_id}"


class KOC(models.Model):
    APPROVAL_STATUS_CHOICES = [
        ('pending', '待確認'),
        ('approved', '已通過'),
        ('rejected', '已拒絕'),
    ]

    koc_id = models.CharField(max_length=50, unique=True, primary_key=True)
    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name='koc_profile')
    fb_account = models.CharField(max_length=100, blank=True, default='', db_column='fb_account')
    fb_url = models.CharField(max_length=300, blank=True, default='', db_column='fb_url')
    ig_account = models.CharField(max_length=100, blank=True, default='', db_column='ig_account')
    ig_url = models.CharField(max_length=300, blank=True, default='', db_column='ig_url')
    threads_account = models.CharField(max_length=100, blank=True, default='', db_column='threads_account')
    threads_url = models.CharField(max_length=300, blank=True, default='', db_column='threads_url')
    bank_number = models.CharField(max_length=50, blank=True, default='', db_column='bank_number')
    bank_account = EncryptedCharField(max_length=50, blank=True, default='', db_column='bank_account')
    address = models.TextField(blank=True, null=True)
    approval_status = models.CharField(
        max_length=50,
        choices=APPROVAL_STATUS_CHOICES,
        default='pending',
        db_column='approval_status'
    )
    reject_reason = models.TextField(blank=True, null=True, db_column='reject_reason')
    is_suspended = models.BooleanField(default=False, db_column='is_suspended')  # 新增
    # 停權到期時間：只有 is_suspended=True 時才有意義。到期後由
    # sync_expired_koc_suspensions() 自動解除（lazy-write，不用排程）。
    suspended_until = models.DateTimeField(null=True, blank=True, db_column='suspended_until')
    # 終身累計違規次數（自己取消任務 + 任務放到過期沒完成，兩種都算），只會增加
    # 不會歸零，給廠商審核接案申請時參考這個 KOC 過去的紀錄，跟下面「距離上次
    # 停權以來的次數」是分開的兩件事。
    total_violation_count = models.IntegerField(default=0, db_column='total_violation_count')
    # 距離「上一次觸發停權」以來的違規次數：每次觸發停權就會歸零重新算，
    # 決定下一次要再違規幾次才會又被停權（見 record_koc_violation）。
    violation_count_since_suspension = models.IntegerField(default=0, db_column='violation_count_since_suspension')
    # 上次打開「已結案」分頁的時間：首頁的已結案徽章數字只算這之後才結案的任務，
    # 不是歷史結案總數（看過就不會一直留著舊的數字）。null 代表從沒看過，全部都算新的。
    completed_tasks_seen_at = models.DateTimeField(null=True, blank=True, db_column='completed_tasks_seen_at')
    # 推廣代號：組進專屬優惠碼 SB-<活動縮寫>-<代號>-<隨機碼>（見 api/promo_codes.py），
    # 一律存大寫。沒設的話優惠碼這段用隨機 3 碼。
    promo_handle = models.CharField(max_length=10, unique=True, null=True, blank=True, db_column='promo_handle')

    class Meta:
        db_table = 'Koc'

    def save(self, *args, **kwargs):
        if not self.koc_id:
            with transaction.atomic():
                # 只看 KOC+數字 格式的編號，避免 demo 資料排在最後導致 int() 失敗
                last_koc = (
                    KOC.objects.select_for_update()
                    .filter(koc_id__regex=r'^KOC[0-9]+$')
                    .order_by('-koc_id')
                    .first()
                )
                if last_koc:
                    next_num = int(last_koc.koc_id[3:]) + 1
                else:
                    next_num = 1
                self.koc_id = f"KOC{next_num:05d}"
        super().save(*args, **kwargs)

    def __str__(self):
        return f"KOC: {self.user.name}"


class Campaigns(models.Model):
    """代言活動表"""
    campaign_id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    vendor = models.ForeignKey('Vendor', on_delete=models.CASCADE, db_column='vendor_id', related_name='campaigns')
    name = models.CharField(max_length=255)
    description = models.TextField(blank=True, null=True)
    # 已停用：折扣由平台出，活動預算不再設定也不顯示；欄位保留舊資料
    budget = models.DecimalField(max_digits=10, decimal_places=2, default=0.00)
    reward_type = models.CharField(max_length=100)
    promo_days = models.IntegerField(default=7, db_column='promo_days')
    # 活動縮寫（2–6 個英文字母，存大寫），組進 KOC 專屬優惠碼，例如 SB-TEA-AMY-3X；空字串代表不用
    code_prefix = models.CharField(max_length=6, blank=True, default='', db_column='code_prefix')
    start_date = models.DateTimeField()
    end_date = models.DateTimeField()
    status = models.CharField(max_length=50, default='active')

    # 招募人數上限：null 代表不限制人數。KOC 申請通過（Application.status='approved'）
    # 累計人數達到上限時，前台要顯示「已額滿」，不能再申請。
    recruit_limit = models.IntegerField(null=True, blank=True, db_column='recruit_limit')

    # KOC 接案申請由誰審核（平台私下跟廠商確認後，由上架人員在平台端設定）：
    #   vendor   廠商自己審核（廠商端「審核管理」可以通過或拒絕）
    #   platform 交給平台：KOC 一申請就自動通過（名額滿了就不能申請），廠商端只能看、不能拒絕
    REVIEW_MODE_CHOICES = [
        ('vendor', '廠商確認'),
        ('platform', '平台自動加入'),
    ]
    review_mode = models.CharField(max_length=10, choices=REVIEW_MODE_CHOICES, default='vendor', db_column='review_mode')

    # 廠商提供給 KOC 的制式推廣文案（KOC 發文時可參考或直接引用）；
    # 商品簡介則沿用 Product.description，跟商城商品頁同一份。
    promo_copy = models.TextField(blank=True, default='', db_column='promo_copy')
    # 廠商勾選「直接使用商品簡介」時為 True：不另外寫推廣文案，KOC 任務頁改顯示活動商品的簡介
    # （文字與說明圖／PDF，讀當下的 Product.description／description_files，商品簡介改了會跟著變）
    promo_copy_from_description = models.BooleanField(default=False, db_column='promo_copy_from_description')
    # 推廣文案的附件（廠商另外提供給 KOC 的素材圖、PDF）：[{url, name, kind, size}]，
    # 格式與驗證同商品簡介附件（api/product_description_files.py）；勾選直接使用商品簡介時不使用
    promo_copy_files = models.JSONField(default=list, blank=True, db_column='promo_copy_files')

    # KOC 分潤方式（計算邏輯見 api/koc_commission.py）。廠商、平台建立活動時二選一：
    # 照平台預設 → 寫入平台累進制（progressive，3%／5%／7%）；自行設定 → 寫入 fixed（一個固定 %）。
    # 有 KOC 接案後鎖定不能改。改的只是註解，欄位沒變，不需要 migration。
    #   platform_tier 舊活動：平台統一級距，整月套用同一個分潤率（constants.KOC_COMMISSION_TIERS）
    #   fixed         自行設定：固定一個分潤率
    #   progressive   照平台預設：階層式累進，每一段件數各用各的分潤率
    # 預設 platform_tier 是為了讓這個欄位加進來之前就存在的活動維持原本的算法；
    # 新建立的活動一律由 vendor_campaign_create 明確寫入 fixed 或 progressive。
    COMMISSION_MODE_CHOICES = [
        ('platform_tier', '平台統一級距（舊活動）'),
        ('fixed', '固定分潤'),
        ('progressive', '階層式累進分潤'),
    ]
    commission_mode = models.CharField(
        max_length=20, choices=COMMISSION_MODE_CHOICES, default='platform_tier', db_column='commission_mode'
    )
    # 廠商自訂的級距：[[件數上限, 分潤率%], ...]，最後一層的上限是 null（沒有上限）。
    # fixed 只有一層 [[null, 分潤率]]；platform_tier 不使用這個欄位（留空）。
    commission_tiers = models.JSONField(default=list, blank=True, db_column='commission_tiers')
    # 廠商送出活動時同意的《活動合作條款》版本與時間（見 constants.VENDOR_CAMPAIGN_TERMS）
    vendor_terms_version = models.CharField(max_length=20, blank=True, default='', db_column='vendor_terms_version')
    vendor_terms_agreed_at = models.DateTimeField(null=True, blank=True, db_column='vendor_terms_agreed_at')

    class Meta:
        db_table = 'Campaigns'

    def __str__(self):
        return self.name

class CampaignProduct(models.Model):
    """活動與商品的交叉關聯表"""

    DISCOUNT_TYPE_CHOICES = [
        ('percentage', '百分比折扣'),
        ('fixed', '直接折價'),
    ]

    campaign_product_id = models.AutoField(
        primary_key=True,
        db_column='campaign_product_id'
    )

    campaign = models.ForeignKey(
        'Campaigns',
        on_delete=models.CASCADE,
        db_column='campaign_id',
        related_name='campaign_products'
    )

    product = models.ForeignKey(
        'Product',
        on_delete=models.CASCADE,
        db_column='product_id',
        related_name='product_campaigns'
    )

    # percentage：百分比折扣
    # fixed：直接折價
    discount_type = models.CharField(
        max_length=20,
        choices=DISCOUNT_TYPE_CHOICES,
        default='percentage',
        db_column='discount_type'
    )

    # percentage 時代表百分比，例如 15 = 折價 15%
    # fixed 時代表金額，例如 150 = 直接折 150 元
    discount_value = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=0,
        db_column='discount_value'
    )

    # KOC 分潤比例，例如 20 = 20%
    koc_commission_rate = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=0,
        db_column='koc_commission_rate'
    )

    class Meta:
        db_table = 'Campaign_Product'
        unique_together = ('campaign', 'product')

    def __str__(self):
        return (
            f"Campaign: {self.campaign_id} "
            f"- Product: {self.product_id}"
        )

class Order(models.Model):
    """訂單主表"""
    order_id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(User, on_delete=models.CASCADE, db_column='user_id')
    guest = models.ForeignKey('Guest', on_delete=models.SET_NULL, db_column='guest_id', null=True, blank=True, related_name='orders')
    address = models.ForeignKey('Address', on_delete=models.SET_NULL, db_column='address_id', null=True, blank=True, related_name='orders')
    promotion_code = models.CharField(max_length=50, blank=True, null=True)
    total_amount = models.DecimalField(max_digits=10, decimal_places=2)
    # total_amount 已內含運費，這個欄位只是額外記錄運費是多少，方便日後拆分顯示/對帳
    shipping_fee = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    # 下單當下運費由誰付（廠商設定的快照，見 api/shipping_fee.py）：vendor 代表消費者免運、
    # 廠商自己安排物流，不能用平台的綠界物流開單；之後廠商改設定不影響這張訂單
    shipping_fee_payer = models.CharField(
        max_length=10, choices=SHIPPING_FEE_PAYER_CHOICES, default='consumer', db_column='shipping_fee_payer',
    )
    order_status = models.CharField(max_length=50, default='pending')
    payment_status = models.CharField(max_length=50, default='unpaid')
    shipping_status = models.CharField(max_length=50, default='unshipped')
    created_at = models.DateTimeField(auto_now_add=True)
    # 訂單本身、物流（ShipmentInfo）或退貨（ReturnRequest）有任何存檔都會更新（見 api/signals.py），
    # 廠商 ERP 用 updated_since 增量同步就是看這個欄位。舊訂單是 null，查詢時退回用 created_at。
    updated_at = models.DateTimeField(null=True, blank=True, db_index=True, db_column='updated_at')
    # 出貨狀態變成 'delivered' 的當下寫入（vendor.py），作為退貨期限與廠商鑑賞期的起算點。
    # 注意：這是廠商標記送達的時間，不是消費者確認收貨的時間，兩者可能不同——
    # 退貨期限一定要用這個欄位算，不能等消費者確認收貨才起算。
    delivered_at = models.DateTimeField(null=True, blank=True, db_column='delivered_at')
    # 廠商拒絕消費者「備貨中」取消申請時寫入，用來擋消費者對同一筆訂單重複申請取消。
    # 拒絕後 order_status 會退回 pending 繼續原本流程，所以不能只靠 order_status 判斷，
    # 需要這個獨立欄位記住「這筆訂單已經被拒絕過一次」。
    cancel_rejected_at = models.DateTimeField(null=True, blank=True, db_column='cancel_rejected_at')
    # 買家申請取消訂單時填寫的原因（不管是待出貨直接取消，還是備貨中送出申請）
    cancel_reason = models.TextField(null=True, blank=True, db_column='cancel_reason')

    # 銷售發票：平台是賣方，消費者付款成功後由平台用綠界開 B2C 電子發票
    # （見 api/ecpay_invoice.py），以綠界載具寄到消費者信箱。退款時另開折讓。
    # invoice_uploaded_at 是舊制（廠商自己開發票再回填）留下的欄位，新訂單記發票開立時間。
    invoice_number = models.CharField(max_length=20, blank=True, null=True, db_column='invoice_number')
    invoice_uploaded_at = models.DateTimeField(null=True, blank=True, db_column='invoice_uploaded_at')
    invoice_date = models.DateTimeField(null=True, blank=True, db_column='invoice_date')
    invoice_random_number = models.CharField(max_length=4, blank=True, null=True, db_column='invoice_random_number')
    # issued 已開立／failed 開立失敗（客服或財務可以重開）；null 代表還沒開（未付款或舊訂單）
    invoice_status = models.CharField(max_length=20, blank=True, null=True, db_column='invoice_status')
    invoice_error = models.TextField(blank=True, null=True, db_column='invoice_error')

    # order_status 第一次變成 'completed'（消費者確認收貨，見 consumer.py 的
    # update_order_status）的當下寫入，純粹作稽核/報表用，不作為退貨期限依據。
    completed_at = models.DateTimeField(null=True, blank=True, db_column='completed_at')

    class Meta:
        db_table = 'Order'

    def __str__(self):
        return f"Order {self.order_id} by {self.user_id}"


class OrderItem(models.Model):
    """訂單明細表"""
    order_item_id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name='items', db_column='order_id')
    product = models.ForeignKey('Product', on_delete=models.CASCADE, db_column='product_id',related_name='order_items')
    quantity = models.IntegerField(default=1)
    unit_price = models.DecimalField(max_digits=10, decimal_places=2)
    subtotal = models.DecimalField(max_digits=10, decimal_places=2)
    apply_status = models.IntegerField(default=0)
    # 訂單完成、建立廠商貨款（VendorReceivable）當下的商品成本價快照（單件）。
    # 之後平台調整 Product.cost_price 不會影響已經賣出的訂單；
    # null 代表當時商品還沒設定成本價，貨款會停在「待設定成本價」。
    unit_cost = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True, db_column='unit_cost')
    # 下單時選的商品選項；option_name 是當下的選項名稱快照（之後商品改名或拿掉選項，訂單上照舊顯示）
    option = models.ForeignKey('ProductOption', on_delete=models.SET_NULL, null=True, blank=True,
                               related_name='order_items', db_column='option_id')
    option_name = models.CharField(max_length=30, blank=True, null=True, db_column='option_name')

    class Meta:
        db_table = 'OrderItem'

    def __str__(self):
        return f"Item {self.product_id} in Order {self.order.order_id}"


# ==============================================================================
# 2. Application / KOC_Misson / Submissions / Coupon
# ==============================================================================

class Application(models.Model):
    application_id = models.AutoField(primary_key=True, db_column='application_id')
    koc = models.ForeignKey('KOC', on_delete=models.CASCADE, db_column='koc_id', null=True, blank=True)
    order = models.ForeignKey(
        'Order',                      # 指向你的 Order 模型類別名稱
        on_delete=models.CASCADE,     # 當訂單被刪除時，連帶刪除這筆申請（或用 on_delete=models.PROTECT 限制刪除）
        db_column='order_id',         # 明確指定資料庫實體資料表的欄位名稱為 order_id
        related_name='applications',  # 反向查詢名稱
        null=True,
        blank=True
    )
    campaign = models.ForeignKey(Campaigns, on_delete=models.CASCADE, db_column='campaign_id',related_name='applications')
    status = models.CharField(max_length=50, db_column='status', default='pending')
    reject_reason = models.TextField(blank=True, null=True, db_column='reject_reason')
    created_at = models.DateTimeField(auto_now_add=True, db_column='created_at', null=True)

    class Meta:
        db_table = 'Application'

    def __str__(self):
        return f"Application {self.application_id} by KOC {self.koc_id}"


class KOCMissionNew(models.Model):
    """KOC 任務表（優化版：全面小寫規範 + 減少 JOIN 效能優化）"""

    END_REASON_CHOICES = [
        ('expired', '已過期'),
        ('cancelled', 'KOC取消'),  # 舊資料殘留；KOC 已不能再自行取消任務，新資料不會再產生這個值
        ('admin_closed', '平台終止'),  # 管理員強制結案（見 platform.admin_force_close_mission）
        ('koc_returned', 'KOC退貨終止'),  # KOC 退掉申請任務用的訂單（見 platform.close_missions_for_koc_return）
        ('campaign_delisted', '活動已下架'),  # 所屬活動被廠商/平台下架（見 vendor._delist_campaign_missions）
        ('product_delisted', '商品已下架'),  # 所屬活動推廣的商品被下架（見 vendor._delist_missions_for_product）
    ]

    kocmission_id = models.AutoField(primary_key=True, db_column='kocmission_id')

    # 1. 依然保留與申請表的關聯（為了追蹤當初是哪一次申請通過的）
    application = models.ForeignKey('Application',  on_delete=models.CASCADE, db_column='application_id')

    # 🌟 2. 冗餘欄位：直接綁定 KOC（對應 KOC 表），方便網紅打開 App 看任務清單時，不需要 JOIN Application 表！
    koc = models.ForeignKey('KOC', on_delete=models.CASCADE, db_column='koc_id', db_index=True, null=True, blank=True)
    stage = models.CharField(max_length=50, db_column='stage')
    # 只有 stage='completed' 時才有意義：null/blank 代表案件正常跑完（已結案）；
    # 'expired' 代表推廣期滿前沒完成該做的事就被系統自動結案（已取消）；
    # 'cancelled' 代表 KOC 自己主動取消任務（也算已取消）；
    # 'admin_closed' 代表平台管理員強制結案（例如違規、廠商要求終止）；
    # 'koc_returned' 代表 KOC 把申請任務時買的商品退貨，任務終止、分潤不發。
    end_reason = models.CharField(
        max_length=20, choices=END_REASON_CHOICES, blank=True, null=True, db_column='end_reason'
    )

    # 任務進入 writing（待交文案）或 publishing（待交作品連結）時設定為當下時間
    # + SUBMISSION_REMINDER_DAYS 天，用來判斷是否該發「逾期未交件」提醒通知
    # （見 constants.sync_submission_deadline_reminders）。每次重新進入這兩個
    # 階段（建立任務、審核退回）都會重設，離開這兩個階段後就不會再被用到。
    submission_deadline_at = models.DateTimeField(null=True, blank=True, db_column='submission_deadline_at')
    # 本次停留在 writing/publishing 期間，是否已經發過逾期提醒，避免重複通知。
    # 重新進入這兩個階段時會歸零。
    submission_reminder_sent = models.BooleanField(default=False, db_column='submission_reminder_sent')

    # 貼文連結逾期追蹤：文案審核通過、進入 publishing 階段時記錄時間，
    # 7 天內沒提交貼文連結（stage 還沒推進到 promoting）就算失信；
    # missed_publishing_deadline 一旦被設為 True 就永久保留（即使後來補交了），
    # 作為 KOC 過往失信次數統計的依據。
    publishing_started_at = models.DateTimeField(null=True, blank=True, db_column='publishing_started_at')
    missed_publishing_deadline = models.BooleanField(default=False, db_column='missed_publishing_deadline')

    # 活動被下架前的階段快照：只在 end_reason='campaign_delisted' 時有值。
    # 重新上架時，如果活動還沒真的過期（含 promo_days 寬限期），把 stage 復原成這裡存的值；
    # 真的過期的話就不恢復，維持 completed。恢復後這個欄位會清空。
    stage_before_delist = models.CharField(max_length=50, null=True, blank=True, db_column='stage_before_delist')

    # 這筆任務最後一次被更動的時間，每次 save() 都會自動更新。目前用來判斷任務是
    # 「什麼時候」結案的（跟 KOC.completed_tasks_seen_at 比較，算首頁已結案徽章的未讀數）。
    updated_at = models.DateTimeField(auto_now=True, db_column='updated_at')

    class Meta:
        db_table = 'Koc_Mission'

    def __str__(self):
        return f"Mission {self.kocmission_id} for KOC {self.koc_id} (Stage: {self.stage})"


class RemunerationForm(models.Model):
    """
    勞務報酬單（勞報單）：不再綁定單一案件，而是 KOC 每次申報時，把「目前所有還沒
    申報過的分潤」加總成一筆金額，開一張勞報單。KOC 下載固定範本簽署後，把檔案直接
    上傳到平台（存在 R2 私有空間，每次提交一筆 RemunerationFormFile，退回前的版本也留著）。
    cloud_link_url 是舊流程（KOC 貼自己雲端硬碟的公開連結）留下的資料，新的單不會再寫入。
    這筆申報實際涵蓋了哪幾筆分潤，記在 Earnings.remuneration_form（見該欄位註解）。
    """
    STATUS_CHOICES = [
        ('pending_review', '待審核'),
        ('approved', '審核通過'),
        ('rejected', '已退回'),
    ]

    form_id = models.AutoField(primary_key=True)
    koc = models.ForeignKey(
        KOC,
        on_delete=models.CASCADE,
        related_name='remuneration_forms',
        db_column='koc_id'
    )
    # 這張勞報單涵蓋的分潤加總金額（= 建立當下所有 Earnings.remuneration_form 剛好
    # 被指到這張單的加總，之後不會因為新的分潤產生而變動）
    amount = models.IntegerField(db_column='amount')
    # 提交這張單當下 KOC 輸入的收款銀行代碼／帳號快照：每次申報都要求重新輸入
    # （而不是直接沿用 KOC.bank_number/bank_account），因為核准後這筆錢就是匯去
    # 這裡記的帳戶，不希望財務核准後、KOC 才悄悄改掉個人資料的帳戶卻沒人發現。
    # 舊資料（這個欄位上線前就存在的單）會是空字串，不代表沒有銀行資料，只是
    # 當時還沒收集。
    bank_code = models.CharField(max_length=20, blank=True, default='', db_column='bank_code')
    bank_account = EncryptedCharField(max_length=50, blank=True, default='', db_column='bank_account')
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='pending_review', db_column='status')
    cloud_link_url = models.URLField(max_length=500, blank=True, default='', db_column='cloud_link_url')
    submitted_at = models.DateTimeField(db_column='submitted_at')
    reviewed_at = models.DateTimeField(null=True, blank=True, db_column='reviewed_at')
    # 對應 Admins.admin_id，不是外鍵（跟其他 admin_id 欄位一樣走鬆散關聯）
    reviewed_by_admin_id = models.CharField(max_length=50, blank=True, null=True, db_column='reviewed_by_admin_id')
    reject_reason = models.TextField(blank=True, null=True, db_column='reject_reason')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'RemunerationForm'

    def __str__(self):
        return f"RemunerationForm {self.form_id} for KOC {self.koc_id} ({self.status})"


class RemunerationFormFile(models.Model):
    """
    勞報單的一次提交：KOC 每次送出（含被退回後重新提交）都新增一筆，舊的不覆蓋，
    才查得到當時審核的是哪一份檔案、為什麼被退回。

    檔案放在 R2 私有空間（r2_storage.upload_private_bytes），這裡只存 object key；
    勞報單有身分證字號、地址、銀行帳號，一律由後端驗權限後代為讀取，不給公開網址。
    sha256 用來確認讀回來的檔案跟當初上傳的是同一份。
    """
    REVIEW_STATUS_CHOICES = RemunerationForm.STATUS_CHOICES

    file_id = models.AutoField(primary_key=True)
    form = models.ForeignKey(
        RemunerationForm,
        on_delete=models.CASCADE,
        db_column='form_id',
        related_name='files',
    )
    file_key = models.CharField(max_length=300)
    file_name = models.CharField(max_length=255)
    content_type = models.CharField(max_length=100)
    size = models.PositiveIntegerField()
    sha256 = models.CharField(max_length=64)
    # 提交當下的申報金額：退回後重新提交可能併入新分潤，金額會跟上一次不同
    amount = models.IntegerField()
    submitted_at = models.DateTimeField(auto_now_add=True)
    # 這次提交的審核結果（勞報單本身的狀態看 RemunerationForm.status）
    review_status = models.CharField(max_length=20, choices=REVIEW_STATUS_CHOICES, default='pending_review')
    reject_reason = models.TextField(blank=True, null=True)
    reviewed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = 'Remuneration_Form_File'
        ordering = ['-file_id']

    def __str__(self):
        return f"RemunerationFormFile {self.file_id} form={self.form_id}"


class UnclaimedPackage(models.Model):
    """
    買家超商包裹逾期未取的紀錄（一張訂單一筆），用來限制常常不取貨的買家，規則見 api/unclaimed_packages.py：
    - 貨到付款：60 天內 2 次以上 → 暫停貨到付款，最後一筆不成立日起 30 天自動恢復
    - 已付款（刷卡）：180 天內 3 次以上 → 暫停超商取貨（可改宅配），最後一筆起 30 天自動恢復
    unclaimed_at 是訂單不成立日（綠界回報包裹逾期退回物流中心的時間）。

    已付款的未取訂單由客服退款（見 unclaimed_packages.refund_unclaimed）：退給買家「已付金額－去程運費」，
    包裹退回廠商的運費與退款金流手續費記成廠商貨款扣款；訂單改成取消，不會再完成、也不會產生分潤與貨款。
    """
    PAYMENT_METHOD_CHOICES = [('cod', '貨到付款'), ('prepaid', '已付款')]
    SOURCE_CHOICES = [('logistics', '綠界物流通知'), ('admin', '平台手動登記')]
    REFUND_STATUS_CHOICES = [
        ('none', '未退款'),
        ('refunding', '待人工退款'),
        ('refunded', '已退款'),
    ]

    record_id = models.AutoField(primary_key=True)
    user = models.ForeignKey(User, on_delete=models.CASCADE, db_column='user_id', related_name='unclaimed_packages')
    order = models.OneToOneField(Order, on_delete=models.CASCADE, db_column='order_id', related_name='unclaimed_package')
    payment_method = models.CharField(max_length=10, choices=PAYMENT_METHOD_CHOICES)
    unclaimed_at = models.DateTimeField(db_index=True)
    source = models.CharField(max_length=10, choices=SOURCE_CHOICES, default='logistics')
    logistics_code = models.CharField(max_length=10, blank=True, default='')
    # 客服備註（手動登記的原因、例外說明）與登記的管理員
    note = models.TextField(blank=True, default='')
    recorded_by = models.ForeignKey(
        'Admins', on_delete=models.SET_NULL, null=True, blank=True, related_name='+', db_column='recorded_by'
    )
    # 退款（已付款訂單才會有）
    refund_status = models.CharField(max_length=10, choices=REFUND_STATUS_CHOICES, default='none')
    refund_amount = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    # 從退款扣掉的去程運費（買家負擔）
    shipping_fee_deducted = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    refund_method = models.CharField(max_length=10, blank=True, default='')
    refund_error = models.TextField(blank=True, default='')
    ecpay_refund_trade_no = models.CharField(max_length=50, blank=True, default='')
    refunded_at = models.DateTimeField(null=True, blank=True)
    refunded_by = models.ForeignKey(
        'Admins', on_delete=models.SET_NULL, null=True, blank=True, related_name='+', db_column='refunded_by'
    )
    invoice_allowance_no = models.CharField(max_length=20, blank=True, default='')
    invoice_allowance_error = models.TextField(blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'Unclaimed_Package'

    def __str__(self):
        return f"UnclaimedPackage order={self.order_id} {self.payment_method}"


class Submissions(models.Model):
    SUBMISSION_TYPE_CHOICES = [
        ('text', '文案'),
        ('link', '作品連結'),
    ]
    STATUS_CHOICES = [
        ('draft', '草稿'),
        ('pending', '審核中'),
        ('revising', '修改中'),
        ('approved', '審核通過'),
    ]
    submission_id = models.AutoField(primary_key=True, db_column='submission_id')
    kocmission = models.ForeignKey(KOCMissionNew, on_delete=models.CASCADE, db_column='kocmisson_id')
    submission_type = models.CharField(
        max_length=50,
        choices=SUBMISSION_TYPE_CHOICES,
        db_column='submission_type'
    )
    content_url = models.CharField(max_length=500, blank=True, null=True, db_column='content_url')
    text_content = models.TextField(blank=True, null=True, db_column='text_content')
    status = models.CharField(
        max_length=50,
        choices=STATUS_CHOICES,
        default='pending',
        db_column='status'
    )
    ai_result = models.JSONField(blank=True, null=True, db_column='ai_result')
    vendor_feedback = models.TextField(blank=True, null=True, db_column='vendor_feedback')
    submitted_time = models.DateTimeField(blank=True, null=True, db_column='submitted_time')
    reviewed_time = models.DateTimeField(blank=True, null=True, db_column='reviewed_time')

    # 文案被廠商退回（status='revising'）時，記錄修改期限（退回時間 + 3天），
    # 到期時若還沒重新提交，寄第二封提醒信；revising_reminder_sent 避免重複寄信。
    revising_deadline = models.DateTimeField(blank=True, null=True, db_column='revising_deadline')
    revising_reminder_sent = models.BooleanField(default=False, db_column='revising_reminder_sent')

    class Meta:
        db_table = 'Submissions'

    def __str__(self):
        return f"Submission {self.submission_id}"


class CouponNew(models.Model):
    STATUS_CHOICES = [
        ('inactive', '未啟用'),
        ('active', '啟用中'),
        ('expired', '已過期'),
        ('disabled', '已停用'),
    ]

    coupon_id = models.AutoField(
        primary_key=True,
        db_column='coupon_id'
    )

    kocmission = models.ForeignKey(
        KOCMissionNew,
        on_delete=models.CASCADE,
        db_column='kocmisson_id'
    )

    promotion_code = models.CharField(
        max_length=100,
        unique=True,
        db_column='promotion_code'
    )

    status = models.CharField(
        max_length=50,
        choices=STATUS_CHOICES,
        default='inactive',
        db_column='status'
    )

    usage_count = models.IntegerField(
        default=0,
        db_column='usage_count'
    )

    # 這組優惠碼的短連結（見 koc_link_redirect）被點擊的終身累積次數，
    # 是戰報 EPC 的分母來源。只存一個累加欄位、不逐筆記錄，資料量固定不會膨脹；
    # 近期走勢圖需要的每日拆分另外存在 KocLinkClickDaily。
    click_count = models.IntegerField(
        default=0,
        db_column='click_count'
    )

    # 最後一次被停用（不再是 active）的時間。平台強制終止任務時，終止前下的訂單
    # 仍要給分潤，要靠這個時間判斷訂單是終止前還是終止後下的（見 calculate_order_commission）
    deactivated_at = models.DateTimeField(null=True, blank=True, db_column='deactivated_at')

    class Meta:
        db_table = 'Coupon'

    def __str__(self):
        return self.promotion_code


class KocLinkClickDaily(models.Model):
    """
    KOC 短連結點擊的每日聚合計數，只用來畫戰報的近期走勢圖（比照
    get_analytics_detail 的 chart_data 用日期分組的做法）。終身總點擊數
    已經有 CouponNew.click_count 頂著，所以這張表只保留近期資料即可，
    定期由 cleanup_click_history 這支管理指令清掉超過
    CLICK_DAILY_RETENTION_DAYS 天的舊資料，避免無限膨脹。
    """
    click_id = models.AutoField(primary_key=True, db_column='click_id')
    coupon = models.ForeignKey(
        CouponNew,
        on_delete=models.CASCADE,
        db_column='coupon_id',
        related_name='daily_clicks'
    )
    click_date = models.DateField(db_column='click_date')
    click_count = models.IntegerField(default=0, db_column='click_count')

    class Meta:
        db_table = 'Koc_Link_Click_Daily'
        unique_together = ('coupon', 'click_date')

    def __str__(self):
        return f"{self.coupon_id} {self.click_date} x{self.click_count}"


# ==============================================================================
# 3. 金流模組 ── KocWallet / VendorWallet / Transactions(合併)
# ==============================================================================
class BaseWallet(models.Model):
    balance_available = models.IntegerField(default=0)
    balance_frozen = models.IntegerField(default=0)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True
class KocWallet(BaseWallet):
    """KOC 網紅個人錢包"""
    koc = models.OneToOneField(KOC, on_delete=models.CASCADE, related_name='wallet', db_column='koc_id')

    class Meta:
        db_table = 'Koc_Wallet'

    def __str__(self):
        return f"KocWallet for {self.koc_id}"


class VendorWallet(BaseWallet):
    """Vendor 廠商企業錢包"""
    vendor = models.OneToOneField('Vendor', on_delete=models.CASCADE, related_name='wallet', db_column='vendor_id')

    class Meta:
        db_table = 'Vendor_Wallet'

    def __str__(self):
        return f"VendorWallet for {self.vendor_id}"


class Transactions(models.Model):
    """統一資金交易流水帳總表"""
    transaction_id = models.AutoField(primary_key=True)

    # 多型關聯：每筆交易只會用到其中一個欄位（koc_wallet 或 vendor_wallet），另一個留空
    # 用哪個欄位有值，就代表這筆交易屬於哪種錢包類型
    koc_wallet = models.ForeignKey(
        KocWallet, on_delete=models.CASCADE, null=True, blank=True,
        related_name='transactions', db_column='koc_wallet_id'
    )
    vendor_wallet = models.ForeignKey(
        VendorWallet, on_delete=models.CASCADE, null=True, blank=True,
        related_name='transactions', db_column='vendor_wallet_id'
    )

    # 金流種類，例如：'deposit'(儲值), 'withdraw'(提領), 'reward'(分潤), 'order_income'(廠商訂單入帳),
    # 'settle'(凍結轉可提領), 'pay'(付活動費)
    type = models.CharField(max_length=50) 
    # 交易金額（withdraw/order_income/settle 都是「入帳或出帳的實際金額」）
    amount = models.IntegerField()

    # 只有 type='order_income' 才會填：入帳前的原始小計與扣掉的手續費/分潤，
    # 純粹是為了明細頁能顯示分解，不參與餘額計算（餘額只認 amount）
    gross_amount = models.IntegerField(null=True, blank=True)
    fee_amount = models.IntegerField(null=True, blank=True)

    # fee_amount 的呈現用分項拆解（純粹是給廠商看的明細說明，跟 VendorInvoice
    # 的 platform_service_fee / koc_commission_display 是同一套設計思路）：
    # platform_fee_display 對應「平台服務費」，koc_commission_fee_display
    # 對應「KOC 分潤（含處理費）」，兩者加總等於 fee_amount。
    platform_fee_display = models.IntegerField(null=True, blank=True)
    koc_commission_fee_display = models.IntegerField(null=True, blank=True)

    # 關聯業務軌跡（例如：reference_type='order', reference_id='訂單UUID'）
    reference_type = models.CharField(max_length=50, blank=True, null=True)
    reference_id = models.CharField(max_length=100, blank=True, null=True)
    
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'Transactions'
        constraints = [
            # 確保每筆交易「恰好」對應一種錢包：koc_wallet 和 vendor_wallet 不會同時有值，也不會同時都空
            models.CheckConstraint(
                condition=(
                    models.Q(koc_wallet__isnull=False, vendor_wallet__isnull=True) |
                    models.Q(koc_wallet__isnull=True, vendor_wallet__isnull=False)
                ),
                name='transactions_exactly_one_wallet'
            )
        ]

    @property
    def wallet_type(self):
        """方便顯示用：依哪個欄位有值，回傳 'koc' 或 'vendor'"""
        if self.koc_wallet_id:
            return 'koc'
        if self.vendor_wallet_id:
            return 'vendor'
        return None

    def __str__(self):
        return f"[{(self.wallet_type or '').upper()}] Trans {self.transaction_id}: {self.type} ({self.amount})"


# ==============================================================================
# 4. 其他電商與基本模組
# ==============================================================================

class Product(models.Model):
    product_id = models.AutoField(primary_key=True)
    vendor_id = models.CharField(max_length=100, db_column='vendor_id')
    product_name = models.CharField(max_length=200)
    description = models.TextField(blank=True, null=True)
    # 售價由平台決定（平台以成本價向廠商進貨、自己定價賣給消費者），廠商不能設定，見 api/vendor_pricing.py。
    # 廠商新增的商品還沒定價時，這裡先放廠商的建議售價，狀態是 pending_price（商城看不到）。
    price = models.IntegerField()
    discounted_price = models.IntegerField(blank=True, null=True)
    # 廠商填的建議售價，只給平台定價參考
    suggested_price = models.IntegerField(null=True, blank=True, db_column='suggested_price')
    stock = models.IntegerField(default=0)
    # 每筆訂單這個商品最少要買幾件（不同選項合併計算），廠商和平台都可以設定；
    # 下單時由 consumer.checkout.create_order 檢查，見 api/min_order_quantity.py
    min_order_quantity = models.PositiveIntegerField(
        default=1, validators=[MinValueValidator(1), MaxValueValidator(99)], db_column='min_order_quantity',
    )
    # 平台跟廠商談好的收貨成本價（單件，元）。ShareBuy 代收消費者貨款後，
    # 依「成本價 × 件數」月結撥款給廠商；由平台端「商品成本價」設定，
    # 還沒設定（null）的商品賣出後，貨款會停在「待設定成本價」不進月結。
    cost_price = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True, db_column='cost_price')
    # 廠商自己 ERP 裡的料號，讓廠商串接 ERP 時對得上庫存；由上架人員填，廠商可以改
    vendor_sku = models.CharField(max_length=64, blank=True, null=True, db_column='vendor_sku')
    category = models.CharField(max_length=100, blank=True, null=True)
    # 封面圖（商品卡片、購物車、訂單用）；固定是 image_urls 的第一張
    image_url = models.CharField(max_length=500, blank=True, null=True)
    # 商品頁輪播的所有照片網址（最多 MAX_PRODUCT_IMAGES 張，第一張是封面）
    image_urls = models.JSONField(default=list, blank=True, db_column='image_urls')
    # 買多優惠（促銷，跟優惠碼無關）：[{"min_quantity": 2, "unit_price": 900}, ...]，見 product_options.py
    quantity_prices = models.JSONField(default=list, blank=True, db_column='quantity_prices')
    # 商品簡介的附件（廠商提供的商品說明圖、型錄 PDF），跟文字簡介 description 一起顯示在
    # 商城商品頁：[{url, name, kind: image|pdf, size}]，見 api/product_description_files.py
    description_files = models.JSONField(default=list, blank=True, db_column='description_files')
    status = models.CharField(max_length=50)
    # 商品選項的名稱（例如「顏色」）；有選項時每個選項各自記庫存（ProductOption），
    # 這裡的 stock 是所有選項庫存的加總快取，商品列表、售完判斷照舊看 stock
    option_label = models.CharField(max_length=20, blank=True, null=True, db_column='option_label')
    # 第二層選項的名稱（例如「尺寸」）；有值代表兩層選項，每個 ProductOption 是一種組合（顏色 × 尺寸）
    option_label2 = models.CharField(max_length=20, blank=True, null=True, db_column='option_label2')

    # 組合商品：本身不記實體庫存，stock 是由組成商品換算出來的「可售組數」快取值
    # （見 constants.resync_bundle_stock），組成內容記在 ProductBundleItem。
    is_bundle = models.BooleanField(default=False, db_column='is_bundle')

    AD_CATEGORY_CHOICES = [
        ('food', '食品'),
        ('cosmetic', '化粧品'),
        ('medical_device', '醫療器材'),
        ('drug', '藥品'),
        ('other', '其他'),
    ]
    ad_category = models.CharField(
        max_length=20,
        choices=AD_CATEGORY_CHOICES,
        default='other',
        db_column='ad_category'
    )

    # 七天鑑賞期退貨規則：預設可退，廠商可選擇這個商品不適用七天鑑賞期，
    # 但依消保法規定，選「不可退」時必須指定屬於法定例外情況的哪一種原因。
    NON_RETURNABLE_REASON_CHOICES = [
        ('perishable', '易腐敗、保存期限較短，或退貨時將逾期'),
        ('customized', '客製化商品、服務'),
        ('periodical', '報紙、期刊或雜誌'),
        ('opened_media', '經拆封的影音商品或電腦軟體'),
        ('digital_content', '經消費者同意而提供的非有形媒介數位內容或提供即完成的線上服務'),
        ('opened_hygiene', '已拆封的個人衛生用品'),
        ('air_transport', '國際航空客運服務'),
    ]
    is_returnable = models.BooleanField(default=True, db_column='is_returnable')
    non_returnable_reason = models.CharField(
        max_length=30,
        choices=NON_RETURNABLE_REASON_CHOICES,
        blank=True,
        null=True,
        db_column='non_returnable_reason'
    )

    class Meta:
        db_table = 'Product'

    def __str__(self):
        return self.product_name


class ProductBundleItem(models.Model):
    """
    組合商品的組成明細：一列 = 組合裡的一種商品 + 需要幾個。
    例：「防曬組」= 防曬乳 x2 + 卸妝油 x1 → 兩列。
    """

    bundle_item_id = models.AutoField(primary_key=True, db_column='bundle_item_id')

    bundle = models.ForeignKey(
        Product,
        on_delete=models.CASCADE,
        db_column='bundle_product_id',
        related_name='bundle_items'
    )

    # PROTECT：被組合用到的商品不能直接刪掉，避免組合內容憑空少一項
    component = models.ForeignKey(
        Product,
        on_delete=models.PROTECT,
        db_column='component_product_id',
        related_name='used_in_bundles'
    )

    quantity = models.PositiveIntegerField(default=1, db_column='quantity')

    class Meta:
        db_table = 'Product_Bundle_Item'
        unique_together = ('bundle', 'component')

    def __str__(self):
        return f"Bundle {self.bundle_id}: {self.component_id} x{self.quantity}"


class Cart(models.Model):
    cart_id = models.AutoField(primary_key=True)
    user = models.ForeignKey(User, on_delete=models.CASCADE, db_column='user_id')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    status = models.CharField(max_length=50)

    class Meta:
        db_table = 'Cart'

    def __str__(self):
        return f"Cart {self.cart_id}"


class ProductOption(models.Model):
    """
    商品選項（例如水壺的粉色／藍色／黑色）：每個選項各自記庫存，價格跟商品共用。
    商品編輯時拿掉的選項不刪除、改成 is_active=False，已經下過單的訂單仍查得到選項名稱。

    兩層選項（商品有 option_label2）時，每一筆是一種組合：value1 是第一層（例如粉色）、value2 是第二層
    （例如 M），name 是組合後的顯示名稱「粉色 / M」。購物車、訂單、發票、物流、ERP 都只用 option_id 與 name，
    不用分辨是一層還是兩層。只有一層時 value1 = name、value2 是空的。
    """
    option_id = models.AutoField(primary_key=True)
    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name='options', db_column='product_id')
    name = models.CharField(max_length=30)
    value1 = models.CharField(max_length=30, blank=True, null=True, db_column='value1')
    value2 = models.CharField(max_length=30, blank=True, null=True, db_column='value2')
    # 這個選項的售價（選填）：沒填就用商品的售價（discounted_price 或 price）
    price = models.IntegerField(null=True, blank=True, db_column='price')
    # 這個選項的收貨成本價（選填，平台上架人員設定）：沒填就用商品的成本價
    cost_price = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True, db_column='cost_price')
    stock = models.IntegerField(default=0)
    # 廠商 ERP 裡這個選項的料號（選填）；ERP 訂單 API 會優先帶這個，沒有才帶商品的料號
    vendor_sku = models.CharField(max_length=64, blank=True, null=True, db_column='vendor_sku')
    # 這個選項對應的商品照片（選填，必須是 Product.image_urls 其中一張）：商品頁選到這個選項就跳到這張。
    # 照片跟著第一層選項走，兩層選項時同一個 value1 的組合都是同一張（見 api/product_options.py）
    image_url = models.CharField(max_length=500, blank=True, null=True, db_column='image_url')
    sort_order = models.IntegerField(default=0)
    is_active = models.BooleanField(default=True)

    class Meta:
        db_table = 'ProductOption'
        ordering = ['sort_order', 'option_id']

    def __str__(self):
        return f"{self.product_id}:{self.name}"


class CartItem(models.Model):
    cart_item_id = models.AutoField(primary_key=True)
    cart = models.ForeignKey(Cart, on_delete=models.CASCADE, db_column='cart_id')
    product = models.ForeignKey(Product, on_delete=models.CASCADE, db_column='product_id')
    # 有選項的商品，同一個商品不同選項是不同的購物車品項
    option = models.ForeignKey(ProductOption, on_delete=models.SET_NULL, null=True, blank=True, db_column='option_id')
    quantity = models.IntegerField(default=1)
    unit_price = models.IntegerField()
    subtotal = models.IntegerField()

    class Meta:
        db_table = 'CartItem'

    def __str__(self):
        return f"CartItem {self.cart_item_id}"


class Wishlist(models.Model):
    wishlist_id = models.AutoField(primary_key=True)
    user = models.ForeignKey(User, on_delete=models.CASCADE, db_column='user_id')
    product = models.ForeignKey(Product, on_delete=models.CASCADE, db_column='product_id')

    class Meta:
        db_table = 'Wishlist'
        constraints = [
            models.UniqueConstraint(fields=['user', 'product'], name='unique_wishlist_user_product')
        ]

    def __str__(self):
        return f"Wishlist {self.wishlist_id}"


class Guest(models.Model):
    guest_id = models.AutoField(primary_key=True)

    class Meta:
        db_table = 'Guest'

    def __str__(self):
        return f"Guest {self.guest_id}"


class Address(models.Model):
    address_id = models.AutoField(primary_key=True)
    user = models.ForeignKey(User, on_delete=models.CASCADE, db_column='user_id')
    recipient_name = models.CharField(max_length=100, blank=True, null=True)
    phone = models.CharField(max_length=20, blank=True, null=True)
    city = models.CharField(max_length=100, blank=True, null=True)
    district = models.CharField(max_length=100, blank=True, null=True)
    detail_address = models.CharField(max_length=300, blank=True, null=True)
    postal_code = models.CharField(max_length=20, blank=True, null=True)
    is_default = models.BooleanField(default=False)

    class Meta:
        db_table = 'Address'

    def __str__(self):
        return f"Address {self.address_id}"


class Payment(models.Model):
    payment_id = models.AutoField(primary_key=True)
    order = models.ForeignKey(Order, on_delete=models.CASCADE, db_column='order_id')
    payment_method = models.CharField(max_length=50, blank=True, null=True)
    payment_status = models.CharField(max_length=50, blank=True, null=True)
    transaction_id = models.CharField(max_length=100, blank=True, null=True)
    promotion_code = models.CharField(max_length=100, blank=True, null=True)

    class Meta:
        db_table = 'Payment'

    def __str__(self):
        return f"Payment {self.payment_id}"


class Admins(models.Model):
    admin_id = models.AutoField(primary_key=True)
    name = models.CharField(max_length=200)
    email = models.EmailField(max_length=255)
    password = models.CharField(max_length=255)
    role = models.CharField(max_length=50)
    status = models.CharField(max_length=50)
    last_login_at = models.DateTimeField(blank=True, null=True)
    password_updated_at = models.DateTimeField(null=True, blank=True, db_column='password_updated_at')

    class Meta:
        db_table = 'Admins'

    def __str__(self):
        return self.name


class AdminPasswordResetCode(models.Model):
    """平台管理員忘記密碼流程用的驗證碼；錯誤次數達上限就作廢"""
    reset_id = models.AutoField(primary_key=True)
    admin = models.ForeignKey(Admins, on_delete=models.CASCADE, db_column='admin_id', related_name='password_reset_codes')
    code = models.CharField(max_length=64)  # 只存雜湊，見 api/verification_codes.py
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()
    is_used = models.BooleanField(default=False)
    failed_attempts = models.PositiveSmallIntegerField(default=0)

    class Meta:
        db_table = 'AdminPasswordResetCode'

    def __str__(self):
        return f"AdminPasswordResetCode for admin {self.admin_id}"


class AdminLoginChallenge(models.Model):
    """平台管理員登入的第二步：密碼正確後寄 email 驗證碼，輸入正確才發登入 token（見 api/admin_mfa.py）。

    challenge 是密碼驗證通過後發給前端的一次性憑證，第二步要帶著它，才能把「密碼正確」和
    「驗證碼正確」綁在同一次登入。challenge 和驗證碼都只存雜湊。
    """
    challenge_id = models.AutoField(primary_key=True)
    admin = models.ForeignKey(Admins, on_delete=models.CASCADE, db_column='admin_id', related_name='login_challenges')
    token_hash = models.CharField(max_length=64, unique=True)
    code = models.CharField(max_length=64)  # 只存雜湊，見 api/verification_codes.py
    created_at = models.DateTimeField(auto_now_add=True)
    code_sent_at = models.DateTimeField()
    expires_at = models.DateTimeField()
    failed_attempts = models.PositiveSmallIntegerField(default=0)
    resend_count = models.PositiveSmallIntegerField(default=0)
    is_used = models.BooleanField(default=False)

    class Meta:
        db_table = 'Admin_Login_Challenge'

    def __str__(self):
        return f"AdminLoginChallenge for admin {self.admin_id}"


class AdminLoginHistory(models.Model):
    """平台管理員登入紀錄，給「登入與安全性」頁面顯示最近登入的裝置與 IP"""
    log_id = models.AutoField(primary_key=True)
    admin = models.ForeignKey(Admins, on_delete=models.CASCADE, db_column='admin_id', related_name='login_history')
    ip_address = models.CharField(max_length=50, blank=True, default='')
    user_agent = models.CharField(max_length=255, blank=True, default='')
    login_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'Admin_Login_History'
        ordering = ['-login_at']

    def __str__(self):
        return f"admin {self.admin_id} - {self.login_at}"


class Vendor(models.Model):
    STATUS_CHOICES = [
        ('pending', '待確認'),
        ('approved', '已通過'),
        ('rejected', '已拒絕'),
    ]

    vendor_id = models.CharField(max_length=6, unique=True, primary_key=True)
    company_name = models.CharField(max_length=200)
    contact_name = models.CharField(max_length=200)
    email = models.EmailField(max_length=255)
    password = models.CharField(max_length=255)
    tax_id = models.CharField(max_length=50, db_column='tax_id')
    sender_name = models.CharField(max_length=50, blank=True, null=True)
    sender_phone = models.CharField(max_length=20, blank=True, null=True)
    sender_postal_code = models.CharField(max_length=10, blank=True, null=True)
    sender_city = models.CharField(max_length=50, blank=True, null=True)
    sender_district = models.CharField(max_length=50, blank=True, null=True)
    sender_address = models.CharField(max_length=255, blank=True, null=True)
    # 7-ELEVEN 退貨收件門市：消費者的退貨用交貨便（C2C）直接寄到這間店，廠商自己去取。
    # 取件人姓名要符合綠界規定（中文 2～5 字或英文 4～10 字母），手機 09 開頭 10 碼。
    return_store_id = models.CharField(max_length=20, blank=True, null=True)
    return_store_name = models.CharField(max_length=100, blank=True, null=True)
    return_store_address = models.CharField(max_length=255, blank=True, null=True)
    return_receiver_name = models.CharField(max_length=50, blank=True, null=True)
    return_receiver_phone = models.CharField(max_length=20, blank=True, null=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='pending', db_column='status',)
    # 出貨運費由誰付，以廠商為單位、廠商和平台都可以設定（見 api/shipping_fee.py）
    shipping_fee_payer = models.CharField(
        max_length=10, choices=SHIPPING_FEE_PAYER_CHOICES, default='consumer', db_column='shipping_fee_payer',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    # 預設 True 是為了不影響這個欄位加進來之前就已經存在的廠商帳號；
    # 新註冊的廠商會在 vendor_register 裡明確設成 False，寄出驗證碼後才會被翻成 True。
    # 跟 status（審核中/已通過/已拒絕，代表平台審核廠商資格）是兩件事：
    # is_verified 只代表「這個信箱真的存在、廠商收得到信」，審核通過與否是另一條流程。
    is_verified = models.BooleanField(default=True, db_column='is_verified')
    # 登入 token 帶著這個版本號，加 1 就讓所有舊 token 失效（見 api/auth_tokens.py）
    token_version = models.PositiveIntegerField(default=0, db_column='token_version')
    # 上次更新密碼的時間（後台「登入與安全性」顯示用）；從沒改過密碼為空
    password_updated_at = models.DateTimeField(null=True, blank=True, db_column='password_updated_at')

    # 金流：撥款銀行帳戶
    bank_code = models.CharField(max_length=10, blank=True, default='', db_column='bank_code')
    bank_account = EncryptedCharField(max_length=50, blank=True, default='', db_column='bank_account')
    bank_account_name = models.CharField(max_length=100, blank=True, default='', db_column='bank_account_name')

    # 金流：平台抽成比例（每個廠商可談不同費率，單位：百分比，例如 5.00 代表 5%）
    platform_fee_rate = models.DecimalField(
        max_digits=5, decimal_places=2, default=Decimal('0.00'),
        db_column='platform_fee_rate'
    )

    # 廠商審核逾期提醒：記錄上次寄提醒信時，對應那批待審文案「最早提交時間」是哪一筆，
    # 避免同一批文案在還沒審完之前被每天重複提醒；換了新的一批（最早提交時間不同了）
    # 才會再寄一次。
    last_review_reminder_batch_time = models.DateTimeField(
        null=True, blank=True, db_column='last_review_reminder_batch_time'
    )

    class Meta:
        db_table = 'Vendor'

    def save(self, *args, **kwargs):
        if not self.vendor_id:
            with transaction.atomic():
                last_vendor = (
                    Vendor.objects
                    .select_for_update()
                    # 只看 V+數字 格式的編號，demo 資料（如 VDEMO1）字串排序會排在
                    # V00012 之後，被當成最後一筆拿去 int() 就會整個註冊失敗
                    .filter(vendor_id__regex=r'^V[0-9]+$')
                    .order_by('-vendor_id')
                    .first()
                )

                if last_vendor:
                    next_num = int(last_vendor.vendor_id[1:]) + 1
                else:
                    next_num = 1

                self.vendor_id = f"V{next_num:05d}"

        super().save(*args, **kwargs)

    def __str__(self):
        return self.company_name



class VendorInvoice(models.Model):
    """
    【已停用】服務費制度已取消（改為平台依成本價月結撥款給廠商），
    這張表只保留舊紀錄，程式不再寫入或讀取。

    平台開給廠商的 B2B 電子發票紀錄（平台服務費/抽成）。
    每次廠商結算完成後，依 platform_fee_rate 計算服務費金額，
    呼叫綠界 B2B 電子發票 API 開立，並把結果存下來。
    """
    STATUS_CHOICES = [
        ('pending', '待開立'),
        ('issued', '開立成功'),
        ('failed', '開立失敗'),
    ]

    invoice_id = models.AutoField(primary_key=True)
    vendor = models.ForeignKey(Vendor, on_delete=models.CASCADE, db_column='vendor_id', related_name='invoices')
    settlement = models.ForeignKey(
        'VendorSettlement',
        on_delete=models.SET_NULL,
        db_column='settlement_id',
        related_name='invoices',
        null=True,
        blank=True
    )
    relate_number = models.CharField(max_length=20, unique=True, db_column='relate_number')
    settlement_amount = models.DecimalField(max_digits=12, decimal_places=2, db_column='settlement_amount')
    service_fee = models.DecimalField(max_digits=12, decimal_places=2, db_column='service_fee')

    # service_fee 的呈現用分項拆解（純粹是給廠商看的明細說明，不是真實的兩筆金流）：
    # platform_service_fee 對應「平台服務費」那一行，koc_commission_display 對應
    # 「KOC 分潤（含處理費）」那一行，兩者加總會等於 service_fee。實際上平台只收
    # service_fee 這一筆錢，不會真的把 koc_commission_display 轉給 KOC——KOC 真正
    # 拿到的分潤是另一套 koc_commission_rate 機制算的，兩者無關。
    platform_service_fee = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True, db_column='platform_service_fee')
    koc_commission_display = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True, db_column='koc_commission_display')

    tax_amount = models.DecimalField(max_digits=12, decimal_places=2, db_column='tax_amount')
    total_amount = models.DecimalField(max_digits=12, decimal_places=2, db_column='total_amount')
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='pending', db_column='status')
    invoice_number = models.CharField(max_length=20, blank=True, null=True, db_column='invoice_number')
    error_message = models.TextField(blank=True, null=True, db_column='error_message')
    created_at = models.DateTimeField(auto_now_add=True, db_column='created_at')

    class Meta:
        db_table = 'Vendor_Invoice'

    def __str__(self):
        return f"Invoice {self.invoice_id} for {self.vendor_id} ({self.status})"


# ==============================================================================
# Vendor 貨款應收 / 平台撥款
#
# 金流 A：
# Consumer -> ShareBuy（平台代收）
# ShareBuy -> Vendor（貨款 100% 撥付）
#
# 這一組 Model 只處理「平台欠 Vendor 的貨款」，與下面的
# VendorSettlement（Vendor -> ShareBuy 的 15% 平台服務費）完全分開。
# ==============================================================================


class VendorReceivable(models.Model):
    """
    平台代收後，應撥付給 Vendor 的貨款。

    一張 Order 若有多個 Vendor，會依 Vendor 各建立一筆。
    goods_amount = Σ 品項件數 × 成本價（OrderItem.unit_cost），不是消費者付的售價。

    amount_due = goods_amount + shipping_amount + adjustment_amount
    """

    STATUS_CHOICES = [
        ('pending', '等待撥款資格'),
        ('cost_missing', '待設定成本價'),
        ('eligible', '可納入月結'),
        ('included', '已納入月結'),
        ('payout_pending', '月結撥款處理中'),
        ('partially_paid', '部分撥款'),
        ('paid', '已全額撥款'),
        ('refunded', '已退款'),
        ('cancelled', '已取消'),
        ('adjusted', '已調整'),
    ]

    receivable_id = models.AutoField(primary_key=True)

    vendor = models.ForeignKey(
        'Vendor',
        on_delete=models.PROTECT,
        db_column='vendor_id',
        related_name='receivables'
    )

    order = models.ForeignKey(
        'Order',
        on_delete=models.PROTECT,
        db_column='order_id',
        related_name='vendor_receivables'
    )

    # 所屬貨款月結批次。
    # 訂單剛完成／仍在退貨風險期時為 NULL；
    # 符合資格後，由次月月結程序納入 VendorPayoutBatch。
    payout_batch = models.ForeignKey(
        'VendorPayoutBatch',
        on_delete=models.SET_NULL,
        db_column='payout_batch_id',
        related_name='receivables',
        null=True,
        blank=True
    )

    # 此 Vendor 在這張訂單中的商品成本價合計（件數 × 成本價）。
    goods_amount = models.DecimalField(
        max_digits=14,
        decimal_places=2,
        default=Decimal('0.00'),
        db_column='goods_amount'
    )

    # 若未來採「運費一併撥給 Vendor」，可記錄分攤後的運費。
    # 目前先保留欄位，預設 0，不影響貨款流程。
    shipping_amount = models.DecimalField(
        max_digits=14,
        decimal_places=2,
        default=Decimal('0.00'),
        db_column='shipping_amount'
    )

    # 退款、補款或人工調整。可為負數。
    adjustment_amount = models.DecimalField(
        max_digits=14,
        decimal_places=2,
        default=Decimal('0.00'),
        db_column='adjustment_amount'
    )

    # 平台實際應撥付金額。
    amount_due = models.DecimalField(
        max_digits=14,
        decimal_places=2,
        default=Decimal('0.00'),
        db_column='amount_due'
    )

    status = models.CharField(
        max_length=30,
        choices=STATUS_CHOICES,
        default='pending',
        db_column='status'
    )

    # 退貨/退款風險期結束後才可撥款。
    eligible_at = models.DateTimeField(
        null=True,
        blank=True,
        db_column='eligible_at'
    )

    paid_at = models.DateTimeField(
        null=True,
        blank=True,
        db_column='paid_at'
    )

    created_at = models.DateTimeField(auto_now_add=True, db_column='created_at')
    updated_at = models.DateTimeField(auto_now=True, db_column='updated_at')

    class Meta:
        db_table = 'Vendor_Receivable'
        constraints = [
            models.UniqueConstraint(
                fields=['vendor', 'order'],
                name='uniq_vendor_order_receivable'
            )
        ]
        indexes = [
            models.Index(
                fields=['vendor', 'status'],
                name='idx_vr_vendor_status'
            ),
            models.Index(
                fields=['status', 'eligible_at'],
                name='idx_vr_status_eligible'
            ),
            models.Index(
                fields=['payout_batch', 'status'],
                name='idx_vr_batch_status'
            ),
        ]

    @property
    def amount_paid(self):
        """
        相容舊單筆撥款與新月結制。

        舊資料：
            沿用 VendorReceivablePayout confirmed 金額。

        新月結：
            所屬 VendorPayoutBatch 狀態為 paid 時，
            視為此筆貨款已全額撥付。
        """
        legacy_paid = sum(
            payout.amount
            for payout in self.payouts.filter(status='confirmed')
        )

        if legacy_paid > 0:
            return min(self.amount_due, legacy_paid)

        if self.payout_batch_id and self.payout_batch.status == 'paid':
            return self.amount_due

        return Decimal('0.00')

    @property
    def outstanding_amount(self):
        return max(
            Decimal('0.00'),
            self.amount_due - self.amount_paid
        )

    def __str__(self):
        return (
            f"VendorReceivable {self.receivable_id} "
            f"order={self.order_id} vendor={self.vendor_id}"
        )


class VendorReceivablePayout(models.Model):
    """
    舊制單筆貨款撥款紀錄（保留相容既有資料）。

    月結制上線後，新貨款不再逐筆建立此紀錄，
    改由 VendorPayoutBatch 處理。
    """

    STATUS_CHOICES = [
        ('pending', '待確認'),
        ('confirmed', '已確認撥款'),
        ('failed', '撥款失敗'),
        ('cancelled', '已取消'),
    ]

    PAYOUT_METHOD_CHOICES = [
        ('bank_transfer', '銀行轉帳'),
        ('manual', '人工撥款'),
        ('other', '其他'),
    ]

    payout_id = models.AutoField(primary_key=True)

    receivable = models.ForeignKey(
        VendorReceivable,
        on_delete=models.PROTECT,
        db_column='receivable_id',
        related_name='payouts'
    )

    amount = models.DecimalField(
        max_digits=14,
        decimal_places=2,
        default=Decimal('0.00'),
        db_column='amount'
    )

    payout_method = models.CharField(
        max_length=30,
        choices=PAYOUT_METHOD_CHOICES,
        default='bank_transfer',
        db_column='payout_method'
    )

    # 留存當次撥款目的帳戶的最低必要稽核資訊。
    destination_bank_code = models.CharField(
        max_length=20,
        null=True,
        blank=True,
        db_column='destination_bank_code'
    )
    destination_account_last4 = models.CharField(
        max_length=4,
        null=True,
        blank=True,
        db_column='destination_account_last4'
    )
    destination_account_name = models.CharField(
        max_length=100,
        null=True,
        blank=True,
        db_column='destination_account_name'
    )

    transaction_reference = models.CharField(
        max_length=100,
        null=True,
        blank=True,
        db_column='transaction_reference'
    )

    status = models.CharField(
        max_length=30,
        choices=STATUS_CHOICES,
        default='pending',
        db_column='status'
    )

    payout_at = models.DateTimeField(
        null=True,
        blank=True,
        db_column='payout_at'
    )

    confirmed_by = models.ForeignKey(
        'Admins',
        on_delete=models.SET_NULL,
        db_column='confirmed_by_admin_id',
        related_name='confirmed_vendor_receivable_payouts',
        null=True,
        blank=True
    )

    confirmed_at = models.DateTimeField(
        null=True,
        blank=True,
        db_column='confirmed_at'
    )

    note = models.TextField(
        null=True,
        blank=True,
        db_column='note'
    )

    created_at = models.DateTimeField(auto_now_add=True, db_column='created_at')
    updated_at = models.DateTimeField(auto_now=True, db_column='updated_at')

    class Meta:
        db_table = 'Vendor_Receivable_Payout'
        indexes = [
            models.Index(
                fields=['receivable', 'status'],
                name='idx_vrp_recv_status'
            )
        ]

    def __str__(self):
        return (
            f"VendorReceivablePayout {self.payout_id} "
            f"receivable={self.receivable_id} {self.status}"
        )



# ==============================================================================
# Vendor 貨款月結批次
#
# 金流 A（月結制）：
# Consumer -> ShareBuy（平台代收）
# ShareBuy -> Vendor（每月彙整後一次撥付）
#
# VendorReceivable 仍保留「每個 Vendor / 每張 Order」的貨款明細；
# VendorPayoutBatch 則把某月份取得結算資格的多筆明細彙整成一張貨款月結單。
#
# 月結月份以 eligible_at 落在哪一個月份為準，而不是單純看 Order 建立月份。
# 例如：
#   9/28 訂單完成、10/5 才取得撥款資格 -> 納入 10 月結算，而不是 9 月。
# ==============================================================================


class VendorPayoutBatch(models.Model):
    """
    ShareBuy 應撥給 Vendor 的貨款月結單。

    每個 Vendor 在同一結算期間最多一張。
    月結單直接保存本期應撥金額、收款帳戶快照與實際匯款結果，
    不另外建立 Payment 子表，讓畢專流程保持簡單。

    注意：
    - 這裡是 ShareBuy -> Vendor 的貨款，金額是本期各訂單的成本價合計。
    - 舊制 Vendor -> ShareBuy 的 15% 服務費（VendorSettlement）已停用，資料表僅保留舊紀錄。
    """

    STATUS_CHOICES = [
        ('draft', '月結建立中'),
        ('ready', '待撥款'),
        ('paid', '已完成撥款'),
        ('failed', '撥款失敗'),
        ('cancelled', '已取消'),
        ('adjusted', '已調整'),
    ]

    BATCH_TYPE_CHOICES = [
        ('regular', '正式月結'),
        ('supplemental', '補結算'),
    ]

    PAYOUT_METHOD_CHOICES = [
        ('bank_transfer', '銀行轉帳'),
        ('manual', '人工撥款'),
        ('other', '其他'),
    ]

    batch_id = models.AutoField(primary_key=True)

    vendor = models.ForeignKey(
        'Vendor',
        on_delete=models.PROTECT,
        db_column='vendor_id',
        related_name='payout_batches'
    )

    period_start = models.DateField(db_column='period_start')
    period_end = models.DateField(db_column='period_end')

    batch_type = models.CharField(
        max_length=20,
        choices=BATCH_TYPE_CHOICES,
        default='regular',
        db_column='batch_type'
    )

    sequence = models.PositiveIntegerField(
        default=1,
        db_column='sequence'
    )

    goods_amount = models.DecimalField(
        max_digits=14,
        decimal_places=2,
        default=Decimal('0.00'),
        db_column='goods_amount'
    )

    shipping_amount = models.DecimalField(
        max_digits=14,
        decimal_places=2,
        default=Decimal('0.00'),
        db_column='shipping_amount'
    )

    adjustment_amount = models.DecimalField(
        max_digits=14,
        decimal_places=2,
        default=Decimal('0.00'),
        db_column='adjustment_amount'
    )

    # ShareBuy 本期應實際撥給 Vendor 的總額。
    # 不扣除 15% 平台服務費。
    amount_due = models.DecimalField(
        max_digits=14,
        decimal_places=2,
        default=Decimal('0.00'),
        db_column='amount_due'
    )

    status = models.CharField(
        max_length=30,
        choices=STATUS_CHOICES,
        default='draft',
        db_column='status'
    )

    payout_method = models.CharField(
        max_length=30,
        choices=PAYOUT_METHOD_CHOICES,
        default='bank_transfer',
        db_column='payout_method'
    )

    # 建立月結單時保存 Vendor 當下銀行帳戶快照。
    destination_bank_code = models.CharField(
        max_length=20,
        null=True,
        blank=True,
        db_column='destination_bank_code'
    )

    # 2026-11 之前產生的月結單只有末四碼
    destination_account_last5 = models.CharField(
        max_length=5,
        null=True,
        blank=True,
        db_column='destination_account_last5'
    )

    destination_account_name = models.CharField(
        max_length=100,
        null=True,
        blank=True,
        db_column='destination_account_name'
    )

    transaction_reference = models.CharField(
        max_length=100,
        null=True,
        blank=True,
        db_column='transaction_reference'
    )

    scheduled_payout_date = models.DateField(
        null=True,
        blank=True,
        db_column='scheduled_payout_date'
    )

    paid_at = models.DateTimeField(
        null=True,
        blank=True,
        db_column='paid_at'
    )

    confirmed_by = models.ForeignKey(
        'Admins',
        on_delete=models.SET_NULL,
        db_column='confirmed_by_admin_id',
        related_name='confirmed_vendor_payout_batches',
        null=True,
        blank=True
    )

    note = models.TextField(
        null=True,
        blank=True,
        db_column='note'
    )

    created_at = models.DateTimeField(
        auto_now_add=True,
        db_column='created_at'
    )

    updated_at = models.DateTimeField(
        auto_now=True,
        db_column='updated_at'
    )

    class Meta:
        db_table = 'Vendor_Payout_Batch'
        constraints = [
            models.UniqueConstraint(
                fields=['vendor', 'period_start', 'period_end', 'batch_type', 'sequence'],
                name='uniq_vendor_payout_period_type_seq'
            )
        ]
        indexes = [
            models.Index(
                fields=['vendor', 'status'],
                name='idx_vpb_vendor_status'
            ),
            models.Index(
                fields=['period_start', 'period_end'],
                name='idx_vpb_period'
            ),
        ]

    @property
    def amount_paid(self):
        return self.amount_due if self.status == 'paid' else Decimal('0.00')

    @property
    def outstanding_amount(self):
        return Decimal('0.00') if self.status == 'paid' else self.amount_due

    def __str__(self):
        return (
            f"VendorPayoutBatch {self.batch_id} "
            f"{self.vendor_id} "
            f"{self.period_start}~{self.period_end}"
        )


# ==============================================================================
# Vendor 新制結算
#
# 金流 B：
# Vendor -> ShareBuy：依有效成交額支付 15% 平台服務費。
# 其中實際 KOC 分潤由 Earnings 計算，通常為 5%。
#
# 注意：平台 -> Vendor 的 100% 商品款撥付由上方 VendorReceivable /
# VendorReceivablePayout 負責；兩條金流不可互相抵銷或混為同一筆。
#
# 舊 VendorWallet / VendorPayouts 暫時只保留舊資料相容。
# ==============================================================================


class VendorPayoutAdjustment(models.Model):
    """
    廠商貨款的調整項（扣款），在產生下一張貨款月結單時一併扣除。

    - return_clawback：已經撥款後才退貨，退貨商品的成本價要從之後的貨款扣回
    - return_shipping_fee：退貨期間的物流運費；買家逾期未取、包裹退回廠商的運費也記這種（unclaimed_package 有值）
    - payment_fee：退款時不會退還的金流手續費（退貨、買家逾期未取的退款都會記）

    手續費類（return_shipping_fee、payment_fee）在扣款的那張月結單產生時，
    合計開一張 B2B 發票給廠商（VendorFeeInvoice）。amount 一律記正數，代表要扣多少。
    """

    TYPE_CHOICES = [
        ('return_clawback', '退貨扣回貨款'),
        ('return_shipping_fee', '退貨運費'),
        ('payment_fee', '金流手續費'),
    ]
    FEE_TYPES = ('return_shipping_fee', 'payment_fee')

    adjustment_id = models.AutoField(primary_key=True)
    vendor = models.ForeignKey('Vendor', on_delete=models.PROTECT, db_column='vendor_id', related_name='payout_adjustments')
    adjustment_type = models.CharField(max_length=30, choices=TYPE_CHOICES, db_column='adjustment_type')
    amount = models.DecimalField(max_digits=14, decimal_places=2, db_column='amount')
    return_request = models.ForeignKey(
        'ReturnRequest', on_delete=models.SET_NULL, db_column='return_id',
        related_name='payout_adjustments', null=True, blank=True,
    )
    # 買家逾期未取貨、包裹退回廠商的運費（跟 return_request 擇一）
    unclaimed_package = models.ForeignKey(
        'UnclaimedPackage', on_delete=models.SET_NULL, db_column='unclaimed_package_id',
        null=True, blank=True, related_name='vendor_adjustments'
    )
    note = models.CharField(max_length=255, blank=True, default='', db_column='note')
    # 已經在哪一張月結單扣除；null 代表還沒扣，等下一次產生月結單
    applied_batch = models.ForeignKey(
        'VendorPayoutBatch', on_delete=models.SET_NULL, db_column='applied_batch_id',
        related_name='adjustments', null=True, blank=True,
    )
    created_at = models.DateTimeField(auto_now_add=True, db_column='created_at')

    class Meta:
        db_table = 'Vendor_Payout_Adjustment'
        indexes = [models.Index(fields=['vendor', 'applied_batch'], name='idx_vpa_vendor_batch')]

    def __str__(self):
        return f"Adjustment {self.adjustment_id} {self.adjustment_type} {self.amount}"


class VendorFeeInvoice(models.Model):
    """平台開給廠商的手續費 B2B 發票：一張貨款月結單扣了多少手續費，就開一張。"""

    STATUS_CHOICES = [('issued', '已開立'), ('failed', '開立失敗')]

    fee_invoice_id = models.AutoField(primary_key=True)
    vendor = models.ForeignKey('Vendor', on_delete=models.PROTECT, db_column='vendor_id', related_name='fee_invoices')
    batch = models.OneToOneField(
        'VendorPayoutBatch', on_delete=models.PROTECT, db_column='batch_id', related_name='fee_invoice',
    )
    relate_number = models.CharField(max_length=50, unique=True, db_column='relate_number')
    total_amount = models.DecimalField(max_digits=14, decimal_places=2, db_column='total_amount')
    sales_amount = models.DecimalField(max_digits=14, decimal_places=2, db_column='sales_amount')
    tax_amount = models.DecimalField(max_digits=14, decimal_places=2, db_column='tax_amount')
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, db_column='status')
    invoice_number = models.CharField(max_length=20, blank=True, null=True, db_column='invoice_number')
    error_message = models.TextField(blank=True, null=True, db_column='error_message')
    created_at = models.DateTimeField(auto_now_add=True, db_column='created_at')
    updated_at = models.DateTimeField(auto_now=True, db_column='updated_at')

    class Meta:
        db_table = 'Vendor_Fee_Invoice'

    def __str__(self):
        return f"FeeInvoice {self.fee_invoice_id} batch={self.batch_id} {self.status}"


class VendorSettlement(models.Model):
    """
    【已停用】服務費制度已取消（改為平台依成本價月結撥款給廠商），
    這張表只保留舊紀錄，程式不再寫入或讀取。

    廠商週期結算單。

    一張結算單代表某 Vendor 在一段期間內應支付給 ShareBuy 的平台服務費。

    例如：
        本期有效成交額：100,000
        結算費率：15%
        應繳金額：15,000

    koc_amount：
        本期實際產生的 KOC 分潤總額。

    platform_amount：
        amount_due - koc_amount

    因此有 KOC 歸因的訂單通常會接近：
        10% 平台 + 5% KOC

    沒有產生 KOC Earnings 的訂單則不硬塞一筆不存在的 KOC 分潤。
    """

    STATUS_CHOICES = [
        ('draft', '結算中'),
        ('awaiting_payment', '待繳款'),
        ('partially_paid', '部分繳款'),
        ('paid', '已繳清'),
        ('overdue', '已逾期'),
        ('cancelled', '已取消'),
    ]

    SETTLEMENT_TYPE_CHOICES = [
        ('regular', '正式月結'),
        ('supplemental', '補結算'),
    ]

    settlement_id = models.AutoField(primary_key=True)

    vendor = models.ForeignKey(
        'Vendor',
        on_delete=models.PROTECT,
        db_column='vendor_id',
        related_name='settlements'
    )

    period_start = models.DateField(db_column='period_start')
    period_end = models.DateField(db_column='period_end')

    settlement_type = models.CharField(
        max_length=20,
        choices=SETTLEMENT_TYPE_CHOICES,
        default='regular',
        db_column='settlement_type'
    )

    sequence = models.PositiveIntegerField(
        default=1,
        db_column='sequence'
    )

    # 本期納入結算的有效商品成交額，不含運費。
    gross_sales = models.DecimalField(
        max_digits=14,
        decimal_places=2,
        default=Decimal('0.00'),
        db_column='gross_sales'
    )

    # 退款、人工調帳等造成的增減，可為負數。
    adjustment_amount = models.DecimalField(
        max_digits=14,
        decimal_places=2,
        default=Decimal('0.00'),
        db_column='adjustment_amount'
    )

    # Vendor 應支付給 ShareBuy 的總比例。
    settlement_rate = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=Decimal('15.00'),
        db_column='settlement_rate'
    )

    # Vendor 本期實際應支付金額。
    amount_due = models.DecimalField(
        max_digits=14,
        decimal_places=2,
        default=Decimal('0.00'),
        db_column='amount_due'
    )

    # 本期真正產生的 KOC Earnings 加總。
    koc_amount = models.DecimalField(
        max_digits=14,
        decimal_places=2,
        default=Decimal('0.00'),
        db_column='koc_amount'
    )

    # 本期廠商加碼的 KOC 分潤加總（已包含在 amount_due 裡，另外存一份給月結單拆開顯示）：
    # amount_due = 15% 服務費 + koc_bonus_amount。
    koc_bonus_amount = models.DecimalField(
        max_digits=14,
        decimal_places=2,
        default=Decimal('0.00'),
        db_column='koc_bonus_amount'
    )

    # 平台最終保留的服務收入：amount_due - koc_amount。
    platform_amount = models.DecimalField(
        max_digits=14,
        decimal_places=2,
        default=Decimal('0.00'),
        db_column='platform_amount'
    )

    status = models.CharField(
        max_length=30,
        choices=STATUS_CHOICES,
        default='draft',
        db_column='status'
    )

    due_date = models.DateField(
        null=True,
        blank=True,
        db_column='due_date'
    )

    paid_at = models.DateTimeField(
        null=True,
        blank=True,
        db_column='paid_at'
    )

    created_at = models.DateTimeField(auto_now_add=True, db_column='created_at')
    updated_at = models.DateTimeField(auto_now=True, db_column='updated_at')

    class Meta:
        db_table = 'Vendor_Settlement'
        constraints = [
            models.UniqueConstraint(
                fields=['vendor', 'period_start', 'period_end', 'settlement_type', 'sequence'],
                name='uniq_vendor_settle_period_type_seq'
            )
        ]
        indexes = [
            models.Index(
                fields=['vendor', 'status'],
                name='idx_vendor_settle_status'
            ),
            models.Index(
                fields=['period_start', 'period_end'],
                name='idx_vendor_settle_period'
            ),
        ]

    @property
    def amount_paid(self):
        """已確認收款的金額。"""
        return sum(
            payment.amount
            for payment in self.payments.filter(status='confirmed')
        )

    @property
    def outstanding_amount(self):
        """尚未繳清金額。"""
        return max(
            Decimal('0.00'),
            self.amount_due - self.amount_paid
        )

    def __str__(self):
        return (
            f"VendorSettlement {self.settlement_id} "
            f"{self.vendor_id} "
            f"{self.period_start}~{self.period_end}"
        )


class VendorSettlementItem(models.Model):
    """
    【已停用】服務費制度已取消（改為平台依成本價月結撥款給廠商），
    這張表只保留舊紀錄，程式不再寫入或讀取。

    Vendor 結算明細。

    一張 Order 如果涉及多個 Vendor，
    每個 Vendor 各有自己一筆 VendorSettlementItem。

    訂單完成時先建立 item，但此時可以尚未加入月結單：
        settlement = NULL
        status = pending

    等退貨期限結束、且沒有未完成退貨案件後，
    才可以變成 eligible，再被月結批次納入 VendorSettlement。
    """

    STATUS_CHOICES = [
        ('pending', '等待結算資格'),
        ('eligible', '可納入結算'),
        ('included', '已納入結算'),
        ('refunded', '已退款'),
        ('cancelled', '已取消'),
        ('adjusted', '已調整'),
    ]

    settlement_item_id = models.AutoField(primary_key=True)

    settlement = models.ForeignKey(
        VendorSettlement,
        on_delete=models.SET_NULL,
        db_column='settlement_id',
        related_name='items',
        null=True,
        blank=True
    )

    vendor = models.ForeignKey(
        'Vendor',
        on_delete=models.PROTECT,
        db_column='vendor_id',
        related_name='settlement_items'
    )

    order = models.ForeignKey(
        'Order',
        on_delete=models.PROTECT,
        db_column='order_id',
        related_name='vendor_settlement_items'
    )

    # 此 Vendor 在這張訂單中的商品成交額，不含運費。
    sales_amount = models.DecimalField(
        max_digits=14,
        decimal_places=2,
        default=Decimal('0.00'),
        db_column='sales_amount'
    )

    settlement_rate = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=Decimal('15.00'),
        db_column='settlement_rate'
    )

    # 廠商這張訂單應繳的金額：sales_amount × 15% ＋ koc_bonus_amount（廠商加碼的 KOC 分潤）。
    # 舊活動沒有加碼，就是 sales_amount × 15%。
    settlement_amount = models.DecimalField(
        max_digits=14,
        decimal_places=2,
        default=Decimal('0.00'),
        db_column='settlement_amount'
    )

    # 這張訂單真正建立出來的 KOC Earnings。
    koc_amount = models.DecimalField(
        max_digits=14,
        decimal_places=2,
        default=Decimal('0.00'),
        db_column='koc_amount'
    )

    # 廠商加碼的 KOC 分潤：koc_amount 超過平台基本額度（分潤基礎 × 3%）的部分，
    # 已經包含在 settlement_amount 裡，這裡另外存一份給月結單拆開顯示。
    # 只有廠商自訂分潤（固定／階層式）的活動才會有；舊活動是 0。見 koc_commission.vendor_bonus_for。
    koc_bonus_amount = models.DecimalField(
        max_digits=14,
        decimal_places=2,
        default=Decimal('0.00'),
        db_column='koc_bonus_amount'
    )

    # settlement_amount - koc_amount。
    platform_amount = models.DecimalField(
        max_digits=14,
        decimal_places=2,
        default=Decimal('0.00'),
        db_column='platform_amount'
    )

    status = models.CharField(
        max_length=30,
        choices=STATUS_CHOICES,
        default='pending',
        db_column='status'
    )

    # 這筆訂單最早什麼時候可以進月結。
    eligible_at = models.DateTimeField(
        null=True,
        blank=True,
        db_column='eligible_at'
    )

    created_at = models.DateTimeField(auto_now_add=True, db_column='created_at')
    updated_at = models.DateTimeField(auto_now=True, db_column='updated_at')

    class Meta:
        db_table = 'Vendor_Settlement_Item'
        constraints = [
            models.UniqueConstraint(
                fields=['vendor', 'order'],
                name='uniq_vendor_order_settle'
            )
        ]
        indexes = [
            models.Index(
                fields=['vendor', 'status'],
                name='idx_vsi_vendor_status'
            ),
            models.Index(
                fields=['status', 'eligible_at'],
                name='idx_vsi_status_eligible'
            ),
        ]

    def __str__(self):
        return (
            f"VendorSettlementItem {self.settlement_item_id} "
            f"order={self.order_id} vendor={self.vendor_id}"
        )


class VendorSettlementPayment(models.Model):
    """
    【已停用】服務費制度已取消（改為平台依成本價月結撥款給廠商），
    這張表只保留舊紀錄，程式不再寫入或讀取。

    Vendor 實際付款給 ShareBuy 的紀錄。

    新制度不是平台撥款給 Vendor，而是 Vendor 需要繳平台結算款。
    """

    STATUS_CHOICES = [
        ('pending', '待確認'),
        ('confirmed', '已確認'),
        ('rejected', '已退回'),
        ('failed', '入帳失敗'),
        ('cancelled', '已取消'),
    ]

    PAYMENT_METHOD_CHOICES = [
        ('bank_transfer', '銀行轉帳'),
        ('manual', '人工入帳'),
        ('other', '其他'),
    ]

    payment_id = models.AutoField(primary_key=True)

    settlement = models.ForeignKey(
        VendorSettlement,
        on_delete=models.PROTECT,
        db_column='settlement_id',
        related_name='payments'
    )

    amount = models.DecimalField(
        max_digits=14,
        decimal_places=2,
        db_column='amount'
    )

    payment_method = models.CharField(
        max_length=30,
        choices=PAYMENT_METHOD_CHOICES,
        default='bank_transfer',
        db_column='payment_method'
    )

    reference_no = models.CharField(
        max_length=100,
        null=True,
        blank=True,
        db_column='reference_no'
    )

    status = models.CharField(
        max_length=30,
        choices=STATUS_CHOICES,
        default='pending',
        db_column='status'
    )

    paid_at = models.DateTimeField(
        null=True,
        blank=True,
        db_column='paid_at'
    )

    confirmed_by = models.ForeignKey(
        'Admins',
        on_delete=models.SET_NULL,
        db_column='confirmed_by_admin_id',
        related_name='confirmed_vendor_settlement_payments',
        null=True,
        blank=True
    )

    confirmed_at = models.DateTimeField(
        null=True,
        blank=True,
        db_column='confirmed_at'
    )

    note = models.TextField(
        null=True,
        blank=True,
        db_column='note'
    )

    created_at = models.DateTimeField(auto_now_add=True, db_column='created_at')
    updated_at = models.DateTimeField(auto_now=True, db_column='updated_at')

    class Meta:
        db_table = 'Vendor_Settlement_Payment'
        indexes = [
            models.Index(
                fields=['settlement', 'status'],
                name='idx_vsp_settle_status'
            )
        ]

    def __str__(self):
        return (
            f"VendorSettlementPayment {self.payment_id} "
            f"settlement={self.settlement_id}"
        )


class VendorEmailVerificationCode(models.Model):
    """廠商註冊時驗證信箱真的存在用的驗證碼，結構跟 EmailVerificationCode 對消費者/KOC 做的事一樣，
    只是掛在 Vendor 底下——Vendor 是完全獨立的登入實體（不是 User），沒辦法共用同一張表。"""
    verification_id = models.AutoField(primary_key=True)
    vendor = models.ForeignKey(Vendor, on_delete=models.CASCADE, db_column='vendor_id', related_name='email_verification_codes')
    code = models.CharField(max_length=64)  # 只存雜湊，見 api/verification_codes.py
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()
    is_used = models.BooleanField(default=False)

    class Meta:
        db_table = 'VendorEmailVerificationCode'

    def __str__(self):
        return f"VendorEmailVerificationCode for {self.vendor_id}"


class VendorLoginHistory(models.Model):
    """廠商登入記錄，後台「登入與安全性」顯示用。跟消費者/KOC 的 LoginHistory 同樣結構，只是掛在 Vendor 底下。"""
    log_id = models.AutoField(primary_key=True)
    vendor = models.ForeignKey(Vendor, on_delete=models.CASCADE, db_column='vendor_id', related_name='login_history')
    ip_address = models.CharField(max_length=50, blank=True, null=True)
    user_agent = models.CharField(max_length=255, blank=True, null=True)
    login_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'Vendor_Login_History'
        ordering = ['-login_at']

    def __str__(self):
        return f"{self.vendor_id} - {self.login_at}"


class VendorPasswordResetCode(models.Model):
    """廠商忘記密碼流程用的驗證碼，寄到廠商信箱後憑碼重設密碼。
    結構跟消費者/KOC 用的 PasswordResetCode 一樣，只是掛在 Vendor 底下（Vendor 不是 User，沒辦法共用同一張表）。"""
    reset_id = models.AutoField(primary_key=True)
    vendor = models.ForeignKey(Vendor, on_delete=models.CASCADE, db_column='vendor_id', related_name='password_reset_codes')
    code = models.CharField(max_length=64)  # 只存雜湊，見 api/verification_codes.py
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()
    is_used = models.BooleanField(default=False)

    class Meta:
        db_table = 'VendorPasswordResetCode'

    def __str__(self):
        return f"VendorPasswordResetCode for {self.vendor_id}"


class CampaignParticipants(models.Model):
    participants_id = models.AutoField(primary_key=True)
    campaign = models.ForeignKey(Campaigns, on_delete=models.CASCADE, db_column='campaign_id')
    koc = models.ForeignKey(User, on_delete=models.CASCADE, db_column='koc_id')
    coupon = models.ForeignKey(CouponNew, on_delete=models.SET_NULL, db_column='coupon_id', null=True, blank=True, related_name='campaign_participants')
    status = models.CharField(max_length=50)

    class Meta:
        db_table = 'Campaign_Participants'

    def __str__(self):
        return f"CampaignParticipants {self.participants_id}"


class Payouts(models.Model):
    payout_id = models.AutoField(primary_key=True)
    koc = models.ForeignKey(User, on_delete=models.CASCADE, db_column='koc_id')
    # amount：實際會匯入 KOC 銀行帳戶的淨額（財務對帳/CSV 匯出用的就是這個欄位）。
    amount = models.IntegerField()
    # 產生這筆撥款當下，從這位 KOC 最近一張「審核通過」的勞報單
    # （RemunerationForm.bank_code/bank_account）複製過來的收款帳戶快照。
    # 之後 KOC 改個人資料或補交新的勞報單都不會回頭影響這筆已經產生的撥款。
    # 舊資料（這個欄位上線前就產生的撥款）會是空字串。
    bank_code = models.CharField(max_length=20, blank=True, default='')
    bank_account = EncryptedCharField(max_length=50, blank=True, default='')
    # 這筆撥款的銀行帳戶快照是從哪一張勞報單複製來的，財務核對撥款時可以直接
    # 開啟當初那張勞報單的檔案；null 代表產生撥款當下找不到審核通過的勞報單
    # （理論上不該發生，或是這個欄位上線前就已產生的舊撥款）。
    remuneration_form = models.ForeignKey(
        'RemunerationForm',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='payouts',
    )
    payout_date = models.DateField()
    status = models.CharField(max_length=50)

    class Meta:
        db_table = 'Payouts'

    def __str__(self):
        return f"Payout {self.payout_id}"


class VendorPayouts(models.Model):
    """廠商撥款申請紀錄（比照 Payouts，但主體是 Vendor 而不是 User）"""
    payout_id = models.AutoField(primary_key=True)
    vendor = models.ForeignKey('Vendor', on_delete=models.CASCADE, db_column='vendor_id')
    amount = models.IntegerField()
    payout_date = models.DateField()
    status = models.CharField(max_length=50, default='pending')

    class Meta:
        db_table = 'Vendor_Payouts'

    def __str__(self):
        return f"VendorPayout {self.payout_id}"


class Earnings(models.Model):
    STATUS_CHOICES = [
        ('pending', '待定'),
        ('withdrawable', '可提領'),
        ('transferred', '已轉帳'),
        ('cancelled', '已取消'),  # 新增：訂單退貨退款後，這筆分潤被全額收回
    ]

    earnings_id = models.AutoField(primary_key=True)
    user = models.ForeignKey(User, on_delete=models.CASCADE, db_column='user_id')
    kocmission = models.ForeignKey(
        KOCMissionNew,
        on_delete=models.CASCADE,
        db_column='kocmission_id',
        null=True,
        blank=True,
        related_name='earnings'
    )
    order = models.ForeignKey(
        'Order',
        on_delete=models.SET_NULL,
        db_column='order_id',
        null=True,
        blank=True,
        related_name='earnings'
    )
    # amount：目前生效的分潤金額。部分退款時會被往下調整，全額退款/取消時維持
    # 原值不變，改用 status='cancelled' 表示「這筆金額不算數了」，
    # 這樣才留得住「本來算出多少錢」的紀錄，不會因為改成 0 而失去稽核軌跡。
    amount = models.IntegerField()
    # original_amount：第一次計算出來、從未被退款調整過的原始金額。
    # 舊資料沒有這個值，view 層讀取時如果是 None 就以 amount 當作 original_amount。
    original_amount = models.IntegerField(null=True, blank=True)
    # 階梯式月結分潤（見 api/koc_commission.py）。舊資料這四個欄位都是 null，
    # 代表是固定 5% 時期建立的分潤，不參與級距重算。
    # commission_base：計算基礎＝活動商品折扣後小計（扣掉部分退款）
    # item_quantity：這張訂單的活動商品件數，加總後決定當月級距
    # commission_rate：目前套用的分潤率（%）
    # commission_month：歸屬月份（訂單完成日所在月份的 1 號，台灣時間）
    commission_base = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    item_quantity = models.IntegerField(null=True, blank=True)
    commission_rate = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True)
    commission_month = models.DateField(null=True, blank=True, db_index=True)
    # 建立當下，同任務同月排在這筆之前已經算過幾件（這筆佔第 +1 到 +item_quantity 件）。
    # 累進制用來顯示這筆跨了哪幾層（見 koc_commission.earnings_rate_breakdown）；舊資料是 null
    commission_start_quantity = models.IntegerField(null=True, blank=True)
    status = models.CharField(max_length=50, choices=STATUS_CHOICES, default='pending')
    # 這筆分潤有沒有被納入某一張已申報的勞務報酬單。KOC 每次申報時會把當下所有還是
    # null 的分潤一次加總開單，開單後這裡就會指到那張單，之後不會再被算進下一張。
    remuneration_form = models.ForeignKey(
        RemunerationForm,
        on_delete=models.SET_NULL,
        db_column='remuneration_form_id',
        null=True,
        blank=True,
        related_name='earnings'
    )
    created_at = models.DateTimeField(auto_now_add=True)
    # 因為哪一筆退貨申請被取消/調整，退貨爭議追查用；正常分潤這欄是空的
    cancelled_by_return_request = models.ForeignKey(
        'ReturnRequest',
        on_delete=models.SET_NULL,
        db_column='cancelled_by_return_request_id',
        null=True,
        blank=True,
        related_name='cancelled_earnings'
    )

    class Meta:
        db_table = 'Earnings'

    def save(self, *args, **kwargs):
        # 新建立時自動把 original_amount 補成跟 amount 一樣，之後 amount 被
        # 退款邏輯調整時 original_amount 才不會跟著變動——呼叫端不需要每次
        # 都手動記得帶這個欄位。
        if self.original_amount is None:
            self.original_amount = self.amount
        super().save(*args, **kwargs)

    def __str__(self):
        return f"Earnings {self.earnings_id}"


class ServiceTickets(models.Model):
    ticket_id = models.AutoField(primary_key=True)
    admin_id = models.ForeignKey(Admins, on_delete=models.SET_NULL, db_column='admin_id', null=True, blank=True)
    koc_id = models.ForeignKey(User, on_delete=models.SET_NULL, db_column='koc_id', related_name='tickets_as_koc', null=True, blank=True)
    consumer_id = models.ForeignKey(User, on_delete=models.SET_NULL, db_column='consumer_id', related_name='tickets_as_consumer', null=True, blank=True)
    vendor_id = models.ForeignKey(Vendor, on_delete=models.SET_NULL, db_column='vendor_id', null=True, blank=True)
    order_id = models.ForeignKey(Order, on_delete=models.SET_NULL, db_column='order_id', null=True, blank=True)
    category = models.CharField(max_length=100)
    description = models.TextField(blank=True, null=True)
    status = models.CharField(max_length=50)
    resolution_note = models.TextField(blank=True, null=True)
    created_at = models.DateTimeField(auto_now_add=True)
    update_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'Service_Tickets'

    def __str__(self):
        return f"Ticket {self.ticket_id}"


class AdminAuditLogs(models.Model):
    log_id = models.AutoField(primary_key=True)
    admin_id = models.ForeignKey(Admins, on_delete=models.CASCADE, db_column='admin_id')
    action_type = models.CharField(max_length=100)
    submission_id = models.CharField(max_length=100, blank=True, null=True)
    tasks_id = models.CharField(max_length=100, blank=True, null=True)
    koc = models.ForeignKey('KOC', on_delete=models.SET_NULL, db_column='koc_id', null=True, blank=True, related_name='audit_logs')
    vendor = models.ForeignKey(Vendor, on_delete=models.SET_NULL, db_column='vendor_id', null=True, blank=True, related_name='audit_logs')
    action_reason = models.TextField(blank=True, null=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'Admin_Audit_Logs'

    def __str__(self):
        return f"AuditLog {self.log_id}"


class PayoutSignature(models.Model):
    """
    財務管理員（finance / super_admin）確認撥款時留下的電子簽核紀錄。

    比照電子簽章的做法，一筆簽核同時保存：
    - 簽署人身分快照（姓名／信箱／角色），之後管理員改名或被刪除也查得到當時是誰簽的
    - 簽署當下的撥款內容快照（金額、收款人、帳戶、交易編號……）
    - 簽名圖（PNG 存在 R2，這裡只記 object key 跟圖檔 SHA-256）與簽署聲明文字
    - 驗證方式（簽署前重新輸入密碼）、IP、User-Agent、時間
    - record_hash：把上面全部內容做 SHA-256，之後任何欄位被改動都能驗出來

    紀錄建立後不可修改、不可刪除（save / delete 都會擋）。
    """

    PAYOUT_TYPE_CHOICES = [
        ('vendor_payout_batch', '廠商貨款月結'),
        ('koc_payout', 'KOC 分潤撥款'),
    ]

    signature_id = models.AutoField(primary_key=True)
    admin = models.ForeignKey(
        Admins,
        on_delete=models.PROTECT,
        db_column='admin_id',
        related_name='payout_signatures'
    )
    signer_name = models.CharField(max_length=200)
    signer_email = models.EmailField(max_length=255)
    signer_role = models.CharField(max_length=50)

    payout_type = models.CharField(max_length=30, choices=PAYOUT_TYPE_CHOICES)
    # 對應 VendorPayoutBatch.batch_id 或 Payouts.payout_id，依 payout_type 而定，不是外鍵
    payout_ref_id = models.CharField(max_length=50)
    # 簽核的動作：completed（確認已匯款）/ failed / cancelled
    action = models.CharField(max_length=20)
    amount = models.DecimalField(max_digits=14, decimal_places=2)
    payee_name = models.CharField(max_length=200, blank=True, default='')
    payload = models.JSONField()

    statement = models.TextField()
    # 簽名圖放在 R2 且不組公開網址，查看時由後端讀出再回給前端
    signature_image_key = models.CharField(max_length=255)
    signature_image_sha256 = models.CharField(max_length=64)
    auth_method = models.CharField(max_length=30, default='password')

    ip_address = models.CharField(max_length=50, blank=True, default='')
    user_agent = models.CharField(max_length=255, blank=True, default='')
    signed_at = models.DateTimeField()
    record_hash = models.CharField(max_length=64)

    class Meta:
        db_table = 'Payout_Signature'
        ordering = ['-signed_at']
        indexes = [
            models.Index(fields=['payout_type', 'payout_ref_id'], name='idx_psig_payout'),
        ]

    def save(self, *args, **kwargs):
        if self.pk and PayoutSignature.objects.filter(pk=self.pk).exists():
            raise ValueError('撥款簽核紀錄建立後不可修改')
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValueError('撥款簽核紀錄不可刪除')

    def __str__(self):
        return f"PayoutSignature {self.signature_id} {self.payout_type}#{self.payout_ref_id}"

# ==============================================================================
# 5. 聊天室
# ==============================================================================

class ChatRoom(models.Model):
    room_id = models.AutoField(primary_key=True)
    kocmission = models.OneToOneField(
        KOCMissionNew,
        on_delete=models.CASCADE,
        related_name='chat_room',
        db_column='kocmission_id'
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'ChatRoom'

    def __str__(self):
        return f"ChatRoom {self.room_id} for Mission {self.kocmission_id}"
    
class Message(models.Model):
    SENDER_ROLE_CHOICES = [
        ('koc', 'KOC'),
        ('vendor', '廠商'),
    ]

    message_id = models.AutoField(primary_key=True)
    room = models.ForeignKey(
        ChatRoom,
        on_delete=models.CASCADE,
        related_name='messages',
        db_column='room_id'
    )
    sender_role = models.CharField(
        max_length=20,
        choices=SENDER_ROLE_CHOICES,
        db_column='sender_role'
    )
    sender_id = models.CharField(max_length=50, db_column='sender_id')
    content = models.TextField(db_column='content')
    is_read = models.BooleanField(default=False, db_column='is_read')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'Message'
        ordering = ['created_at']  # 依時間排序，最舊的在最上面


class SupportChatRoom(models.Model):
    """
    客服聊天室：廠商或消費者（含 KOC，因為 KOC 也是 User）跟平台客服的對話串。
    跟 ChatRoom（廠商-KOC 針對特定任務的聊天室）是分開的兩件事，不共用。
    每個廠商/消費者只會有一間持續使用的客服聊天室，不是每次諮詢都開新的一間。
    """
    PARTICIPANT_TYPE_CHOICES = [
        ('vendor', '廠商'),
        ('user', '消費者'),  # 涵蓋一般消費者跟 KOC，兩者都是 User，客服端不再細分
    ]

    room_id = models.AutoField(primary_key=True)
    participant_type = models.CharField(max_length=20, choices=PARTICIPANT_TYPE_CHOICES, db_column='participant_type')
    # 對應 Vendor.vendor_id 或 User.user_id，依 participant_type 而定，不是外鍵
    participant_id = models.CharField(max_length=50, db_column='participant_id')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'SupportChatRoom'
        unique_together = ('participant_type', 'participant_id')

    def __str__(self):
        return f"SupportChatRoom {self.room_id} ({self.participant_type}:{self.participant_id})"


class SupportMessage(models.Model):
    SENDER_ROLE_CHOICES = [
        ('vendor', '廠商'),
        ('user', '消費者'),
        ('admin', '客服'),
    ]

    message_id = models.AutoField(primary_key=True)
    room = models.ForeignKey(
        SupportChatRoom,
        on_delete=models.CASCADE,
        related_name='messages',
        db_column='room_id'
    )
    sender_role = models.CharField(max_length=20, choices=SENDER_ROLE_CHOICES, db_column='sender_role')
    # 對應 Vendor.vendor_id / User.user_id / Admins.admin_id，依 sender_role 而定，不是外鍵
    sender_id = models.CharField(max_length=50, db_column='sender_id')
    content = models.TextField(db_column='content')
    # 對方是否已讀（vendor/user 發的訊息看客服有沒有讀；admin 發的訊息看廠商/消費者有沒有讀）
    is_read = models.BooleanField(default=False, db_column='is_read')
    created_at = models.DateTimeField(auto_now_add=True)

    # 問題主題（選填）：這則訊息在問哪個任務／活動／訂單，客服端可以點開看詳細資料。
    # KOC 對任務有疑問改找客服（不再有廠商-KOC 任務聊天室），廠商可以選任務或活動，消費者可以選訂單。
    # 一則訊息只會有一種主題；沒有主題就是「一般問題」。畫面依主題分成對話分頁，客服回覆也帶那個分頁的主題
    # （見 api/support_topics.py 的 build_threads）。
    TOPIC_TYPE_CHOICES = [
        ('mission', '任務'),
        ('campaign', '活動'),
        ('order', '訂單'),
    ]
    topic_type = models.CharField(max_length=10, choices=TOPIC_TYPE_CHOICES, blank=True, null=True, db_column='topic_type')
    kocmission = models.ForeignKey('KOCMissionNew', on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='support_messages', db_column='kocmission_id')
    campaign = models.ForeignKey('Campaigns', on_delete=models.SET_NULL, null=True, blank=True,
                                 related_name='support_messages', db_column='campaign_id')
    order = models.ForeignKey('Order', on_delete=models.SET_NULL, null=True, blank=True,
                              related_name='support_messages', db_column='order_id')

    class Meta:
        db_table = 'SupportMessage'
        ordering = ['created_at']


class OrderChatRoom(models.Model):
    """
    消費者針對某張訂單跟廠商溝通的聊天室，跟 SupportChatRoom（找平台客服）是分開的兩件事：
    這裡是買家跟賣家兩邊直接對話，一張訂單固定一間聊天室。
    """
    room_id = models.AutoField(primary_key=True)
    order = models.OneToOneField(
        Order,
        on_delete=models.CASCADE,
        related_name='chat_room',
        db_column='order_id'
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'OrderChatRoom'

    def __str__(self):
        return f"OrderChatRoom {self.room_id} for Order {self.order_id}"


class OrderMessage(models.Model):
    SENDER_ROLE_CHOICES = [
        ('user', '消費者'),
        ('vendor', '廠商'),
    ]

    message_id = models.AutoField(primary_key=True)
    room = models.ForeignKey(
        OrderChatRoom,
        on_delete=models.CASCADE,
        related_name='messages',
        db_column='room_id'
    )
    sender_role = models.CharField(max_length=20, choices=SENDER_ROLE_CHOICES, db_column='sender_role')
    # 對應 User.user_id 或 Vendor.vendor_id，依 sender_role 而定，不是外鍵
    sender_id = models.CharField(max_length=50, db_column='sender_id')
    content = models.TextField(db_column='content')
    # 對方是否已讀（user 發的訊息看廠商有沒有讀；vendor 發的訊息看消費者有沒有讀）
    is_read = models.BooleanField(default=False, db_column='is_read')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'OrderMessage'
        ordering = ['created_at']


class LoginHistory(models.Model):
    log_id = models.AutoField(primary_key=True)
    user = models.ForeignKey(User, on_delete=models.CASCADE, db_column='user_id', related_name='login_history')
    ip_address = models.CharField(max_length=50, blank=True, null=True)
    user_agent = models.CharField(max_length=255, blank=True, null=True)
    login_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'Login_History'
        ordering = ['-login_at']

    def __str__(self):
        return f"{self.user_id} - {self.login_at}"

class ShipmentInfo(models.Model):
    shipment_id = models.AutoField(primary_key=True)

    order = models.OneToOneField(
        Order,
        on_delete=models.CASCADE,
        related_name='shipment_info',
        db_column='order_id'
    )

    provider = models.CharField(
        max_length=20,
        default='ecpay'
    )

    logistics_type = models.CharField(
        max_length=20,
        default='CVS'
    )

    logistics_sub_type = models.CharField(
        max_length=30,
        default='UNIMARTC2C'
    )

    store_id = models.CharField(
        max_length=20,
        blank=True,
        null=True
    )

    store_name = models.CharField(
        max_length=100,
        blank=True,
        null=True
    )

    store_address = models.CharField(
        max_length=255,
        blank=True,
        null=True
    )

    merchant_trade_no = models.CharField(
        max_length=20,
        unique=True,
        blank=True,
        null=True
    )

    ecpay_logistics_id = models.CharField(
        max_length=50,
        blank=True,
        null=True
    )

    cvs_payment_no = models.CharField(
        max_length=20,
        blank=True,
        null=True
    )

    cvs_validation_no = models.CharField(
        max_length=20,
        blank=True,
        null=True
    )

    booking_note = models.CharField(
        max_length=50,
        blank=True,
        null=True
    )

    # 出貨回填：廠商自行寄送（不透過綠界建立物流單）時填的物流商與物流單號。
    # 跟上面綠界那組欄位分開存，查詢綠界物流時不會被覆蓋；兩組可以同時有值。
    carrier = models.CharField(
        max_length=30,
        blank=True,
        null=True
    )

    tracking_number = models.CharField(
        max_length=50,
        blank=True,
        null=True
    )

    # 訂單第一次轉成「已出貨」的時間（報表與匯出用），之後不覆蓋
    shipped_at = models.DateTimeField(
        blank=True,
        null=True
    )

    shipping_status = models.CharField(
        max_length=30,
        default='pending'
    )

    created_at = models.DateTimeField(
        auto_now_add=True
    )

    updated_at = models.DateTimeField(
        auto_now=True
    )

    class Meta:
        db_table = 'Shipment_Info'

    def __str__(self):
        return f"Shipment {self.shipment_id} - Order {self.order_id}"


class Notification(models.Model):
    """
    站內通知：系統/廠商/平台做了某件跟這個使用者有關的事，推播一則訊息給他看，
    跟 ChatRoom/SupportChatRoom/OrderChatRoom 那種「雙方對話」的 Message 不是同一件事
    （通知是單向的、沒有回覆）。

    收件人是 user 或 vendor 兩者之一，never both：user 用於消費者/KOC（都是 User
    model 的帳號），vendor 用於廠商——Vendor 是完全獨立的帳號系統，不是 User 的子類，
    所以沒辦法共用同一個外鍵，只能兩個外鍵並存、各自 nullable，由建立時只填其中一個
    來決定這則通知是要給誰看。category 沿用同一份選項，同樣的 category 字串在 user
    收件跟 vendor 收件兩邊分開用，例如 'koc' 對 KOC 使用者代表「我的接案」相關通知，
    對廠商則代表「有 KOC 申請/投稿」需要處理，語意不會混淆，因為查詢時一定會先用
    user_id 或 vendor_id 篩過。
    """
    CATEGORY_CHOICES = [
        ('order', '訂單'),
        ('koc', 'KOC接案'),
        ('return', '退貨'),
        ('payout', '撥款'),
        ('product', '商品'),
    ]

    notification_id = models.AutoField(primary_key=True)
    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name='notifications',
        db_column='user_id',
        null=True,
        blank=True,
    )
    vendor = models.ForeignKey(
        Vendor,
        on_delete=models.CASCADE,
        related_name='notifications',
        db_column='vendor_id',
        null=True,
        blank=True,
    )
    category = models.CharField(max_length=20, choices=CATEGORY_CHOICES, db_column='category')
    title = models.CharField(max_length=200, db_column='title')
    body = models.TextField(blank=True, default='', db_column='body')
    # 點擊這則通知要導去哪裡：reference_type 決定前端怎麼解讀 reference_id，
    # 例如 'order'（訂單詳情）、'order_chat'（訂單聊天室）、'koc_home'（接案管理）、
    # 'tax_form_records'（勞報單紀錄）。不是外鍵，純粹給前端導頁用。
    reference_type = models.CharField(max_length=50, blank=True, null=True, db_column='reference_type')
    reference_id = models.CharField(max_length=100, blank=True, null=True, db_column='reference_id')
    is_read = models.BooleanField(default=False, db_column='is_read')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'Notification'
        ordering = ['-created_at']

    def __str__(self):
        recipient = f"user={self.user_id}" if self.user_id else f"vendor={self.vendor_id}"
        return f"Notification {self.notification_id} ({self.category}) for {recipient}"


# ==============================================================================
# 6. 退貨退款模組
# ==============================================================================

class ReturnRequest(models.Model):
    """消費者退貨退款申請。

    獨立於 Order 之外，不把退貨狀態塞進 Order.order_status——
    Order.order_status='completed' 現在的語意是「消費者已確認收貨」
    （見 consumer.py 的 update_order_status），退貨期間內訂單仍然是
    'completed'，能不能申請退貨完全由 ReturnRequest 能不能新建來判斷
    （檢查 Order.delivered_at + RETURN_REQUEST_WINDOW_DAYS），不靠
    order_status 的值。

    v1 先做整張訂單層級退貨（order_item 留空）；要支援單一品項退貨時，
    再把 order_item 改成必填，並在 view 層驗證該品項屬於這張 order、
    重新計算 requested_amount 只算該品項的 subtotal。
    """

    REASON_CHOICES = [
        ('defective', '商品瑕疵'),
        ('mismatched', '商品與描述不符'),
        ('wrong_size', '尺寸不合'),
        ('no_longer_needed', '不符合需求'),
        ('other', '其他'),
    ]

    STATUS_CHOICES = [
        ('requested', '申請中'),
        ('approved', '已同意'),
        ('rejected', '已拒絕'),
        ('disputed', '爭議中'),      # 廠商拒絕、消費者不服，進入 Admin 判定
        ('returning', '商品退回中'),
        ('received', '廠商已收貨'),
        ('refunding', '退款處理中'),
        ('refunded', '退款完成'),
        ('cancelled', '消費者自行取消申請'),
    ]

    return_id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    order = models.ForeignKey(
        Order,
        on_delete=models.CASCADE,
        db_column='order_id',
        related_name='return_requests'
    )
    order_item = models.ForeignKey(
        OrderItem,
        on_delete=models.CASCADE,
        db_column='order_item_id',
        null=True,
        blank=True,
        related_name='return_requests'
    )
    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        db_column='user_id',
        related_name='return_requests'
    )

    # 退貨數量：只有單品項退貨（order_item 有值）時才有意義；
    # 整張訂單退貨（order_item 為 null）時這個欄位不使用，保持 null。
    quantity = models.IntegerField(null=True, blank=True, db_column='quantity')

    reason = models.CharField(max_length=50, choices=REASON_CHOICES)
    description = models.TextField(blank=True, null=True)

    status = models.CharField(max_length=50, choices=STATUS_CHOICES, default='requested')

    # 消費者端：寄出退貨商品前，上傳打包過程的照片/影片證明（外觀完好、配件齊全），
    # 1~5 張，存 URL 陣列。
    packing_proof_urls = models.JSONField(default=list, blank=True, db_column='packing_proof_urls')
    packing_proof_uploaded_at = models.DateTimeField(null=True, blank=True, db_column='packing_proof_uploaded_at')

    # 廠商端：確認收到退回商品後，如果認為商品有問題（例如故意寄壞的、缺配件），
    # 要在 vendor_dispute_deadline 之前提出爭議佐證，逾期視為放棄爭議。
    vendor_dispute_photo_urls = models.JSONField(default=list, blank=True, db_column='vendor_dispute_photo_urls')
    vendor_dispute_description = models.TextField(blank=True, null=True, db_column='vendor_dispute_description')
    vendor_dispute_deadline = models.DateTimeField(null=True, blank=True, db_column='vendor_dispute_deadline')

    # 消費者申請當下要求退的金額（前端算好帶進來，或後端依 order/order_item
    # 的 subtotal 算）。refunded_amount 才是實際退款完成的金額，兩者可能因為
    # 廠商/Admin 判定成部分退款而不同。
    requested_amount = models.DecimalField(max_digits=10, decimal_places=2)
    refunded_amount = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)

    vendor_note = models.TextField(blank=True, null=True)
    admin_note = models.TextField(blank=True, null=True)

    # 只有走到 Admin 爭議判定（status='disputed' 之後）才會有值
    admin = models.ForeignKey(
        'Admins',
        on_delete=models.SET_NULL,
        db_column='admin_id',
        null=True,
        blank=True,
        related_name='return_disputes'
    )

    # 綠界退款/退貨 API 回傳的交易編號，財務對帳用；退款是否真的透過金流商
    # 退成功，要看這個欄位有沒有值，不能只看 status='refunded'
    ecpay_refund_trade_no = models.CharField(max_length=50, blank=True, null=True)

    # 自動退貨流程（商品 is_returnable=True 且訂單為 7-ELEVEN 取貨）：
    # 申請當下直接呼叫綠界產生逆物流退貨編號，消費者拿這組編號去超商 ibon 操作。
    # return_ship_deadline 是 7 天寄件期限，超過沒寄出就視為這組編號失效
    # （return_ship_expired=True），但只要訂單還在鑑賞期內，消費者可以重新申請、
    # 重新產生一組新的退貨編號。
    ecpay_return_trade_no = models.CharField(max_length=30, blank=True, null=True, db_column='ecpay_return_trade_no')
    ecpay_return_order_no = models.CharField(max_length=30, blank=True, null=True, db_column='ecpay_return_order_no')
    return_ship_deadline = models.DateTimeField(null=True, blank=True, db_column='return_ship_deadline')
    return_ship_expired = models.BooleanField(default=False, db_column='return_ship_expired')

    # ── 平台處理退貨（新制）──
    # 退貨寄回方式：home 黑貓宅配逆物流、直接寄回廠商倉庫；
    # cvs 7-ELEVEN 交貨便（C2C），消費者寄到廠商選的門市（Vendor.return_store_*）
    RETURN_METHOD_CHOICES = [('home', '宅配寄回廠商'), ('cvs', '7-ELEVEN 寄到廠商門市')]
    # 7-ELEVEN 退貨交貨便：綠界物流編號（狀態通知用它對應）與 ibon 寄件驗證碼；
    # 寄貨編號存在 ecpay_return_order_no，綠界訂單編號存在 ecpay_return_trade_no
    return_logistics_id = models.CharField(max_length=30, blank=True, null=True, db_column='return_logistics_id')
    return_cvs_validation_no = models.CharField(max_length=20, blank=True, null=True, db_column='return_cvs_validation_no')
    return_method = models.CharField(max_length=10, choices=RETURN_METHOD_CHOICES, blank=True, null=True, db_column='return_method')
    # 逆物流異常：建立逆物流失敗，或綠界通知寄件失敗／遺失等狀況，客服要處理（可重試建立）
    return_logistics_error = models.TextField(blank=True, null=True, db_column='return_logistics_error')
    # 綠界最近一次通知（或查詢）的逆物流狀態代碼與說明，見 platform_returns.RETURN_SHIPPED_CODES
    return_logistics_status = models.CharField(max_length=10, blank=True, null=True, db_column='return_logistics_status')
    return_logistics_status_msg = models.CharField(max_length=200, blank=True, null=True, db_column='return_logistics_status_msg')
    return_logistics_status_at = models.DateTimeField(null=True, blank=True, db_column='return_logistics_status_at')
    # 廠商驗收期限：綠界通知退貨送到廠商（黑貓配完、7-ELEVEN 廠商已取件）後 2 個工作天，
    # 逾期沒確認，系統視為商品正常（見 platform_returns.auto_accept_overdue_inspection）
    vendor_inspection_deadline = models.DateTimeField(null=True, blank=True, db_column='vendor_inspection_deadline')
    # 收到退貨的人回報的商品狀況（現在兩種寄回方式都是廠商收貨；platform 保留給舊資料）
    RECEIVED_BY_CHOICES = [('vendor', '廠商'), ('platform', '平台客服'), ('system', '系統（廠商逾期未驗收）')]
    CONDITION_CHOICES = [('ok', '商品正常'), ('problem', '商品有問題')]
    received_by = models.CharField(max_length=10, choices=RECEIVED_BY_CHOICES, blank=True, null=True, db_column='received_by')
    received_condition = models.CharField(max_length=10, choices=CONDITION_CHOICES, blank=True, null=True, db_column='received_condition')
    received_note = models.TextField(blank=True, null=True, db_column='received_note')
    received_photo_urls = models.JSONField(default=list, blank=True, db_column='received_photo_urls')
    # 退款方式：auto 綠界退刷 API 自動退款；manual 客服到綠界後台人工退款後回填
    refund_method = models.CharField(max_length=10, blank=True, null=True, db_column='refund_method')
    refund_error = models.TextField(blank=True, null=True, db_column='refund_error')
    # 銷售發票折讓（退款時平台對原發票開折讓單）
    invoice_allowance_no = models.CharField(max_length=20, blank=True, null=True, db_column='invoice_allowance_no')
    invoice_allowance_error = models.TextField(blank=True, null=True, db_column='invoice_allowance_error')

    requested_at = models.DateTimeField(auto_now_add=True)
    approved_at = models.DateTimeField(null=True, blank=True)
    rejected_at = models.DateTimeField(null=True, blank=True)
    returned_at = models.DateTimeField(null=True, blank=True)   # 廠商確認收到退回商品
    refunded_at = models.DateTimeField(null=True, blank=True)
    # 取消申請：消費者在寄出前自行取消（consumer），或超過寄件期限沒寄出、由排程自動取消（system）
    CANCELLED_BY_CHOICES = [('consumer', '消費者'), ('system', '系統（逾期未寄出）')]
    cancelled_at = models.DateTimeField(null=True, blank=True, db_column='cancelled_at')
    cancelled_by = models.CharField(max_length=10, choices=CANCELLED_BY_CHOICES, blank=True, null=True, db_column='cancelled_by')
    cancel_reason = models.TextField(blank=True, null=True, db_column='cancel_reason')

    class Meta:
        db_table = 'Return_Request'
        indexes = [
            models.Index(fields=['order', 'status']),
        ]

    def __str__(self):
        return f"ReturnRequest {self.return_id} for Order {self.order_id} ({self.status})"

class AiCheckConsent(models.Model):
    """
    KOC 使用「AI 文案檢測」前同意免責條款的紀錄（條款內容見
    constants.AI_CHECK_TERMS）。

    同一位使用者對同一版條款只需同意一次；條款改版（AI_CHECK_TERMS_VERSION
    變更）後要重新同意。紀錄保留同意當下的 IP 與瀏覽器資訊，日後有爭議時
    可以證明是哪個帳號、何時、同意了哪一版內容。
    """
    consent_id = models.AutoField(primary_key=True, db_column='consent_id')
    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        db_column='user_id',
        related_name='ai_check_consents'
    )
    terms_version = models.CharField(max_length=20, db_column='terms_version')
    agreed_at = models.DateTimeField(auto_now_add=True, db_column='agreed_at')
    ip_address = models.GenericIPAddressField(null=True, blank=True, db_column='ip_address')
    user_agent = models.CharField(max_length=500, blank=True, default='', db_column='user_agent')

    class Meta:
        db_table = 'Ai_Check_Consent'
        unique_together = ('user', 'terms_version')

    def __str__(self):
        return f"AiCheckConsent user={self.user_id} v{self.terms_version}"


class MissionApplyTermsConsent(models.Model):
    """
    KOC 申請推廣任務時同意《分享夥伴推廣任務申請暨內容責任確認條款》的紀錄
    （條款內容見 constants.MISSION_APPLY_TERMS）。

    跟 AiCheckConsent 不同，這份條款每次申請都要重新勾選，所以一筆申請一筆紀錄，
    在 koc.apply_mission 裡跟 Application 同一個 transaction 建立。
    content_hash 是同意當下條款全文的 SHA-256，用來證明 KOC 看到的是哪一份文字。

    退件的申請 KOC 可以自行移除（koc.remove_application 會刪掉 Application），
    同意紀錄要留著當證據，所以 application 用 SET_NULL，另外記下活動與訂單編號。
    """
    consent_id = models.AutoField(primary_key=True, db_column='consent_id')
    user = models.ForeignKey(
        User, on_delete=models.CASCADE, db_column='user_id', related_name='mission_apply_terms_consents'
    )
    application = models.ForeignKey(
        'Application', on_delete=models.SET_NULL, null=True, blank=True,
        db_column='application_id', related_name='terms_consents'
    )
    campaign_id_snapshot = models.CharField(max_length=50, blank=True, default='', db_column='campaign_id')
    order_id_snapshot = models.CharField(max_length=50, blank=True, default='', db_column='order_id')
    terms_version = models.CharField(max_length=20, db_column='terms_version')
    content_hash = models.CharField(max_length=64, db_column='content_hash')
    agreed_at = models.DateTimeField(auto_now_add=True, db_column='agreed_at')
    ip_address = models.GenericIPAddressField(null=True, blank=True, db_column='ip_address')
    user_agent = models.CharField(max_length=500, blank=True, default='', db_column='user_agent')

    class Meta:
        db_table = 'Mission_Apply_Terms_Consent'
        ordering = ['-agreed_at']
        indexes = [models.Index(fields=['user', 'terms_version'])]

    def __str__(self):
        return f"MissionApplyTermsConsent user={self.user_id} app={self.application_id} v{self.terms_version}"


class InquiryRoom(models.Model):
    """
    消費者與廠商的對話：每位消費者跟每家廠商只有一個對話。
    不用先下單，從廠商頁或商品頁就能發起；從訂單頁傳的訊息也存在這裡
    （訊息上用 InquiryMessage.order 標記是在講哪張訂單），不再依訂單拆成不同聊天室。
    舊的 OrderChatRoom / OrderMessage 資料已由 migration 0064 搬過來，資料表保留不再使用。
    """
    room_id = models.AutoField(primary_key=True)
    user = models.ForeignKey(User, on_delete=models.CASCADE, db_column='user_id', related_name='inquiry_rooms')
    vendor = models.ForeignKey(Vendor, on_delete=models.CASCADE, db_column='vendor_id', related_name='inquiry_rooms')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'Inquiry_Room'
        unique_together = ('user', 'vendor')

    def __str__(self):
        return f"InquiryRoom {self.room_id} user={self.user_id} vendor={self.vendor_id}"


class InquiryMessage(models.Model):
    SENDER_ROLE_CHOICES = [
        ('user', '消費者'),
        ('vendor', '廠商'),
    ]

    message_id = models.AutoField(primary_key=True)
    room = models.ForeignKey(InquiryRoom, on_delete=models.CASCADE, db_column='room_id', related_name='messages')
    # 從商品頁發起詢問時，第一則訊息附上詢問的是哪個商品（從廠商頁發起則為空）
    product = models.ForeignKey(
        Product, on_delete=models.SET_NULL, db_column='product_id', null=True, blank=True, related_name='inquiry_messages'
    )
    # 從訂單頁傳的訊息標記是在講哪張訂單（從廠商頁、商品頁發起則為空）
    order = models.ForeignKey(
        Order, on_delete=models.SET_NULL, db_column='order_id', null=True, blank=True, related_name='inquiry_messages'
    )
    sender_role = models.CharField(max_length=20, choices=SENDER_ROLE_CHOICES, db_column='sender_role')
    sender_id = models.CharField(max_length=50, db_column='sender_id')
    content = models.TextField(db_column='content')
    is_read = models.BooleanField(default=False, db_column='is_read')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'Inquiry_Message'
        ordering = ['created_at', 'message_id']

    def __str__(self):
        return f"InquiryMessage {self.message_id} in room {self.room_id}"

class VendorApiKey(models.Model):
    """
    廠商 ERP 串接用的 API 金鑰（見 api/erp_api.py）。
    完整金鑰只在建立當下顯示一次，資料庫只存 SHA-256 雜湊；prefix 是金鑰開頭幾碼，
    讓廠商在列表上認得是哪一把。撤銷後立刻失效，不能復原，要用就重新產生一把。
    """
    key_id = models.AutoField(primary_key=True)
    vendor = models.ForeignKey(Vendor, on_delete=models.CASCADE, related_name='api_keys', db_column='vendor_id')
    name = models.CharField(max_length=50)
    prefix = models.CharField(max_length=16)
    key_hash = models.CharField(max_length=64, unique=True)
    created_at = models.DateTimeField(auto_now_add=True)
    last_used_at = models.DateTimeField(null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = 'VendorApiKey'
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.vendor_id} {self.prefix}…"


class CampaignEndRequest(models.Model):
    """
    廠商申請提前結束活動。廠商不能自己下架（會直接影響 KOC 的收入），要填理由送平台審核；
    核准後活動下架，優惠碼停用，提前結束前下的訂單照常給分潤（見 api/views/campaign_end.py）。
    同一個活動同時間只能有一筆 pending 申請。
    """
    STATUS_CHOICES = [
        ('pending', '待確認'),
        ('approved', '已核准'),
        ('rejected', '已退回'),
    ]

    request_id = models.AutoField(primary_key=True)
    campaign = models.ForeignKey(
        'Campaigns', on_delete=models.CASCADE, related_name='end_requests', db_column='campaign_id'
    )
    vendor = models.ForeignKey(
        Vendor, on_delete=models.CASCADE, related_name='campaign_end_requests', db_column='vendor_id'
    )
    reason = models.TextField()
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='pending', db_index=True)
    review_note = models.TextField(blank=True, default='')
    reviewed_by = models.ForeignKey(
        Admins, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='campaign_end_reviews', db_column='reviewed_by'
    )
    reviewed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'Campaign_End_Request'
        ordering = ['-created_at']

    def __str__(self):
        return f"CampaignEndRequest {self.request_id} ({self.status}) campaign={self.campaign_id}"


class CouponDisableRequest(models.Model):
    """
    廠商申請停用 KOC 優惠碼。廠商不能直接停用（等於單方面終止跟 KOC 的合作），
    要填停用理由送平台審核；審核員核准後優惠碼才會改成 disabled，退回則維持啟用。
    同一張優惠碼同時間只能有一筆 pending 申請（view 層檢查）。
    """
    STATUS_CHOICES = [
        ('pending', '待確認'),
        ('approved', '已核准'),
        ('rejected', '已退回'),
    ]

    request_id = models.AutoField(primary_key=True)
    coupon = models.ForeignKey(
        CouponNew, on_delete=models.CASCADE, related_name='disable_requests', db_column='coupon_id'
    )
    vendor = models.ForeignKey(
        Vendor, on_delete=models.CASCADE, related_name='coupon_disable_requests', db_column='vendor_id'
    )
    reason = models.TextField()
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='pending', db_index=True)
    review_note = models.TextField(blank=True, default='')
    reviewed_by = models.ForeignKey(
        Admins, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='coupon_disable_reviews', db_column='reviewed_by'
    )
    reviewed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'Coupon_Disable_Request'
        ordering = ['-created_at']

    def __str__(self):
        return f"CouponDisableRequest {self.request_id} ({self.status}) coupon={self.coupon_id}"