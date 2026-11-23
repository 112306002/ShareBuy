# Application.status: 資料庫字串 <-> API 對外 integer
APPLICATION_STATUS_CODE_MAP = {
    'pending': 0,
    'approved': 1,
    'rejected': 2,
}
APPLICATION_STATUS_REVERSE_MAP = {v: k for k, v in APPLICATION_STATUS_CODE_MAP.items()}

# KOCMissionNew.stage: 資料庫字串 <-> API 對外 integer
STAGE_CODE_MAP = {
    'writing': 0,
    'reviewing': 1,
    'publishing': 2,
    'promoting': 3,
    'completed': 4,
}

# 勞務報酬單「勞務內容」統一寫法：一張單現在可能同時涵蓋好幾個不同案件、甚至不同
# 廠商的分潤加總，不會再逐筆寫案件/廠商名稱。
REMUNERATION_SERVICE_CONTENT = '社群行銷推廣服務酬勞'

# 已結束（stage='completed'）的任務，案件截止日超過這麼多天後，任務詳情跟聊天室
# 就不再顯示（軟隱藏，只是查詢時濾掉，不會真的刪除 KOCMissionNew/ChatRoom/Message
# 資料本身）。不分正常結案／過期／KOC 自己取消，一律套用同一個天數。
MISSION_HISTORY_VISIBLE_DAYS = 90


# 廠商送出的活動：優惠碼折扣由平台出，要平台設定折扣才上線；這段期間佔用商品檔期，但 KOC、消費者都看不到
CAMPAIGN_PENDING_DISCOUNT = 'pending_discount'


def exclude_hidden_missions(queryset):
    """
    套用在 KOCMissionNew 的 QuerySet 上，濾掉「已結束超過
    MISSION_HISTORY_VISIBLE_DAYS 天」的任務，用在任務列表這種一次抓多筆的地方。
    只影響 stage='completed' 的任務，其餘階段的任務不受影響、一律照樣顯示。
    """
    from django.utils import timezone
    from datetime import timedelta

    cutoff = timezone.now() - timedelta(days=MISSION_HISTORY_VISIBLE_DAYS)
    return queryset.exclude(
        stage='completed',
        application__campaign__end_date__lt=cutoff,
    )


def is_mission_hidden(mission):
    """
    套用在單一一筆 KOCMissionNew 物件上（例如任務詳情、聊天室），判斷這筆任務是否
    已經過了顯示期限。傳入的 mission 需要 select_related('application__campaign')
    過，否則這裡會多一次查詢。
    """
    if mission.stage != 'completed':
        return False

    campaign = mission.application.campaign
    if not campaign or not campaign.end_date:
        return False

    from django.utils import timezone
    from datetime import timedelta

    return timezone.now() > campaign.end_date + timedelta(days=MISSION_HISTORY_VISIBLE_DAYS)


# KocLinkClickDaily 的保留天數：終身總點擊數已經存在 CouponNew.click_count，
# 這張表只是給戰報近期走勢圖用的每日拆分，而前端目前最長只會查 30 天
# （period='month'），90 天已經是 3 倍安全邊界，超過的舊資料由
# cleanup_click_history 這支排程指令定期清掉，避免資料表無限膨脹。
CLICK_DAILY_RETENTION_DAYS = 90

# 戰報短連結（koc_link_redirect）點擊計數要濾掉的機器人 User-Agent 關鍵字：
# KOC 一把連結貼到社群平台，這些平台會立刻自己打一次連結去產生預覽圖，
# 跟真人點擊無關，照算的話會系統性灌水點擊數、拉低 EPC。這只是「盡量準」
# 的簡單過濾，不是安全機制，不用追求完整涵蓋所有爬蟲。
CLICK_BOT_USER_AGENT_MARKERS = (
    'facebookexternalhit', 'twitterbot', 'slackbot', 'telegrambot',
    'linebot', 'whatsapp', 'discordbot', 'googlebot', 'bingbot',
)


def is_probably_bot_click(user_agent):
    """判斷這次短連結點擊的 User-Agent 是不是社群平台的預覽圖機器人。"""
    if not user_agent:
        return False
    ua_lower = user_agent.lower()
    return any(marker in ua_lower for marker in CLICK_BOT_USER_AGENT_MARKERS)

# KOC 提領：跨行轉帳銀行會收取的手續費，這筆錢不是平台賺的，只是告知用（實際扣款
# 是銀行端處理，平台這邊的錢包/撥款金額不會扣掉這 15 元）。
CROSS_BANK_TRANSFER_FEE = 15
# 最低提領金額：至少要比手續費多 1 元，確保扣完手續費後 KOC 還會實際收到錢。
MIN_PAYOUT_AMOUNT = CROSS_BANK_TRANSFER_FEE + 1

# KOC 違規（自己取消任務、或放著任務過期沒完成該做的事）：距離上次停權以來的
# 違規次數達到這個門檻就會被停權。是「距離上次停權以來」的次數，不是終身次數
# ——每次觸發停權會歸零重新算，見 record_koc_violation。
MAX_VIOLATION_COUNT = 5
# 停權天數，約 3 個月。
SUSPENSION_DURATION_DAYS = 90

# KOC 任務進入「待交文案」(writing) 或「待交作品連結」(publishing) 階段後，
# 超過這麼多天還沒交件，就發一次逾期提醒通知（見 sync_submission_deadline_reminders）。
SUBMISSION_REMINDER_DAYS = 7


def sync_expired_koc_suspensions():
    """
    Lazy-write：把已經過了 suspended_until 的 KOC 自動解除停權。
    跟 sync_expired_promoting_missions 一樣是冪等、無參數，可以在任何會讀取/
    檢查 KOC.is_suspended 的地方最前面呼叫。
    """
    from django.utils import timezone
    from api.models import KOC

    return KOC.objects.filter(
        is_suspended=True,
        suspended_until__lt=timezone.now(),
    ).update(is_suspended=False, suspended_until=None)


# 退貨還沒有結果的狀態：退款完成（refunded）、被拒絕（rejected）、取消（cancelled）以外都算
ACTIVE_RETURN_STATUSES = ('requested', 'approved', 'disputed', 'returning', 'received', 'refunding')


def _missions_with_active_koc_return(missions):
    """
    回傳「KOC 把申請任務用的訂單拿去退貨、退貨還在進行中」的任務 id。

    任務要等退款完成才會被終止（platform.close_missions_for_koc_return），退貨期間
    任務還開著；如果這段期間活動剛好到期，不能當成 KOC 逾期未完成而記違規。
    比對規則跟 close_missions_for_koc_return 一致：整張訂單退貨都算，
    單一品項退貨只有退的是這個活動的商品才算。
    """
    from api.models import CampaignProduct, ReturnRequest

    missions = [m for m in missions if m.application and m.application.order_id]
    if not missions:
        return set()

    returns = list(
        ReturnRequest.objects.filter(
            order_id__in={m.application.order_id for m in missions},
            status__in=ACTIVE_RETURN_STATUSES,
        ).select_related('order_item')
    )
    if not returns:
        return set()

    campaign_product_ids = {}
    for campaign_id, product_id in CampaignProduct.objects.filter(
        campaign_id__in={m.application.campaign_id for m in missions}
    ).values_list('campaign_id', 'product_id'):
        campaign_product_ids.setdefault(campaign_id, set()).add(product_id)

    result = set()
    for mission in missions:
        application = mission.application
        for return_request in returns:
            if return_request.order_id != application.order_id:
                continue
            # 退貨要是 KOC 本人的訂單（跟 close_missions_for_koc_return 一樣用訂單的買家比對）
            if mission.koc and return_request.user_id != mission.koc.user_id:
                continue
            if (
                not return_request.order_item_id
                or return_request.order_item.product_id in campaign_product_ids.get(application.campaign_id, set())
            ):
                result.add(mission.kocmission_id)
                break
    return result


def record_koc_violation(koc):
    """
    記一次 KOC 違規：任務被放到過期還沒完成該做的事
    （見下面 sync_expired_promoting_missions）時呼叫。

    total_violation_count 終身累計、只加不減，給廠商審核接案申請時參考；
    violation_count_since_suspension 距離上次觸發停權以來的次數，達到
    MAX_VIOLATION_COUNT 就停權 SUSPENSION_DURATION_DAYS 天並歸零重新起算。

    回傳 (suspended: bool, suspended_until: datetime | None)。
    """
    from django.utils import timezone
    from datetime import timedelta

    koc.total_violation_count = koc.total_violation_count + 1
    koc.violation_count_since_suspension = koc.violation_count_since_suspension + 1

    suspended = False
    suspended_until = None
    update_fields = ['total_violation_count', 'violation_count_since_suspension']

    if koc.violation_count_since_suspension >= MAX_VIOLATION_COUNT:
        suspended_until = timezone.now() + timedelta(days=SUSPENSION_DURATION_DAYS)
        koc.is_suspended = True
        koc.suspended_until = suspended_until
        koc.violation_count_since_suspension = 0
        update_fields += ['is_suspended', 'suspended_until']
        suspended = True

    koc.save(update_fields=update_fields)
    return suspended, suspended_until


# sync_expired_promoting_missions 的節流：過期與否是依「日期」判斷，結果一天才會變一次，
# 但它被很多 view 在最前面呼叫（聊天室每幾秒輪詢一次也會經過），每次都要對遠端資料庫
# 做好幾次查詢與更新。同一個程序在這段時間內只實際執行一次，其餘直接跳過。
SYNC_EXPIRED_MIN_INTERVAL_SECONDS = 60
_last_sync_expired_at = 0.0


def sync_expired_promoting_missions(force=False):
    """節流版入口：實際邏輯在 _sync_expired_promoting_missions。force=True 可強制立刻執行。"""
    import sys
    import time
    global _last_sync_expired_at

    # 跑測試時不節流，測試才能立刻看到同步結果
    throttled = not force and 'test' not in sys.argv[1:2]
    now = time.monotonic()
    if throttled and now - _last_sync_expired_at < SYNC_EXPIRED_MIN_INTERVAL_SECONDS:
        return None
    _last_sync_expired_at = now
    return _sync_expired_promoting_missions()


def _sync_expired_promoting_missions():
    """
    Lazy-write：
    1. 把 stage='promoting' 且所屬 Campaign.end_date 已過期的任務，
       轉成 stage='completed'（正常跑完整個推廣期，算「已結案」，
       end_reason 留空）。
    1b. 把還卡在 writing/reviewing/publishing（還沒進入 promoting，
       代表任務根本沒能正式推廣）、但所屬 Campaign.end_date 已過期的
       任務，同樣轉成 stage='completed'，但標記 end_reason='expired'
       （算「已取消」，跟正常跑完整個推廣期的情況要分開），同時記一次
       KOC 違規（見 record_koc_violation）——沒交文案/連結、放到過期，
       跟 KOC 自己主動取消一樣，都算沒履行任務。
       申請任務用的訂單正在退貨中的任務先跳過，等退貨有結果再判斷
       （見 _missions_with_active_koc_return）：退款完成會改成「KOC 退貨終止」
       不記違規；退貨被拒絕或取消，下次呼叫時才照常算逾期。
    （推廣中的任務和優惠碼都要等推廣期結束，也就是 end_date + promo_days 之後才結案／過期；
     end_date 只是申請截止日。）
    2. 把所屬 Campaign 推廣期已結束、狀態仍是 'active' 的優惠碼，
       改成 'expired'。這一步跟任務目前的 stage 無關（不論任務是
       promoting 還是早已 completed，只要活動過期、優惠碼還 active
       就會被抓到），避免補不到「任務在這次修正上線前就已經轉成
       completed，但優惠碼當初沒被連動改掉」的舊資料。
    3. 把 end_date（申請截止日）已過、狀態仍是 'active' 的活動本身，
       改成 'closed'。這個原本漏掉了——Campaigns.status 全專案只有
       vendor_campaign_update 這一個地方會寫入（廠商自己手動改的時候），
       沒有任何地方會在報名截止後自動把它從 'active' 轉走，導致廠商
       後台的活動卡片在到期後仍然一直顯示「招募中」。用 'closed' 而不是
       'expired'，是因為 Campaigns.jsx 的 Badge 元件已經有 'closed' 這個
       key（顯示「已結案 (已失效)」），沒有 'expired' 這個 key——沒對上
       的話會直接落到預設分支，畫面顯示英文字 "expired"。跟上面兩項用
       同一個日期精度（只比較「日」，不比較時分秒），避免同一支函式對
       「過期」的定義不一致。
    4. 任務因為過期被記違規／觸發停權時，發站內通知告知 KOC
       （見下面 record_koc_violation 呼叫處）。

    冪等、無參數，可在任何會讀取/顯示 mission.stage、coupon.status 或
    campaign.status 的 view 最前面呼叫，重複呼叫是安全的（update 影響
    0 筆時是 no-op）。
    """
    from django.utils import timezone
    from datetime import timedelta
    from api.models import KOCMissionNew, CouponNew, Campaigns
    from api.notifications import create_notification

    today = timezone.localdate()

    def promo_ended(campaign):
        # end_date 是申請截止日，推廣期要再加 promo_days 才結束
        return today > (campaign.end_date + timedelta(days=campaign.promo_days or 0)).date()

    # end_date__lt=today 只是粗篩，SQL 做不到「加上每筆活動各自的 promo_days」，要逐筆再判斷
    finished_mission_ids = [
        mission.kocmission_id
        for mission in KOCMissionNew.objects.filter(
            stage='promoting', application__campaign__end_date__date__lt=today,
        ).select_related('application__campaign')
        if promo_ended(mission.application.campaign)
    ]
    updated_missions = KOCMissionNew.objects.filter(kocmission_id__in=finished_mission_ids).update(stage='completed')

    # 這批要逐筆處理（不能像上面用 bulk update），因為每筆任務屬於不同 KOC，
    # 違規次數要分別累加到各自的 KOC 帳號上。
    # end_date__lt=today 只是粗篩（SQL 做不到「加上每筆活動各自的 promo_days」），
    # 真正要不要算過期，要再加上 promo_days 寬限期才能跟 get_mission_list 的
    # is_expired 判斷一致——否則寬限期內的任務會被這裡提早結案、提早記違規。
    stuck_mission_candidates = list(
        KOCMissionNew.objects.filter(
            stage__in=['writing', 'reviewing', 'publishing'],
            application__campaign__end_date__date__lt=today
        ).select_related('koc__user', 'application__campaign')
    )
    stuck_missions = [
        mission for mission in stuck_mission_candidates
        if promo_ended(mission.application.campaign)
    ]

    returning_mission_ids = _missions_with_active_koc_return(stuck_missions)
    stuck_missions = [m for m in stuck_missions if m.kocmission_id not in returning_mission_ids]

    for mission in stuck_missions:
        mission.stage = 'completed'
        mission.end_reason = 'expired'
        mission.save(update_fields=['stage', 'end_reason'])

        if mission.koc:
            suspended, suspended_until = record_koc_violation(mission.koc)

            campaign_name = (
                mission.application.campaign.name
                if mission.application and mission.application.campaign else ''
            )
            if suspended:
                create_notification(
                    user=mission.koc.user,
                    category='koc',
                    title='帳號已被停權',
                    body=(
                        f'案件「{campaign_name}」因逾期未完成任務被記一次違規，'
                        f'違規次數已達上限，帳號已被停權至 {suspended_until.strftime("%Y-%m-%d")}，'
                        '停權期間將無法申請新的接案。'
                    ),
                    reference_type='koc_home',
                )
            else:
                create_notification(
                    user=mission.koc.user,
                    category='koc',
                    title='任務逾期，已記一次違規',
                    body=f'案件「{campaign_name}」因逾期未完成任務（推廣期截止前未交件），已被記一次違規。',
                    reference_type='koc_home',
                )

    updated_stuck_missions = len(stuck_missions)

    expired_coupon_ids = [
        coupon.coupon_id
        for coupon in CouponNew.objects.filter(
            status='active', kocmission__application__campaign__end_date__date__lt=today,
        ).select_related('kocmission__application__campaign')
        if promo_ended(coupon.kocmission.application.campaign)
    ]
    updated_coupons = CouponNew.objects.filter(coupon_id__in=expired_coupon_ids).update(status='expired')

    updated_campaigns = Campaigns.objects.filter(
        status__in=['active', CAMPAIGN_PENDING_DISCOUNT],
        end_date__date__lt=today
    ).update(status='closed')

    sync_submission_deadline_reminders()

    return {
        'missions_completed': updated_missions,
        'missions_expired': updated_stuck_missions,
        'coupons_expired': updated_coupons,
        'campaigns_closed': updated_campaigns
    }


def sync_submission_deadline_reminders():
    """
    Lazy-write：任務進入 writing（待交文案）或 publishing（待交作品連結）階段
    時，會設定 submission_deadline_at = 進入當下 + SUBMISSION_REMINDER_DAYS 天
    （見 vendor.py 建立任務／審核退回／文案審核通過的地方）。這裡檢查有沒有
    任務已經過了這個時間點、卻還停在同一個階段沒交件，發一次逾期提醒通知
    （publishing 階段額外寄一封提醒信，見 send_publishing_overdue_email）。

    submission_reminder_sent 確保同一次停留期間只提醒一次；重新進入
    writing/publishing（例如審核退回）會把它歸零，所以下一輪逾期還是會再提醒。
    跟 sync_expired_promoting_missions 的「過期」是兩件事——那邊是整個推廣期
    已經結束，這裡只是同一階段內拖太久沒交件。

    冪等、無參數，目前掛在 sync_expired_promoting_missions 結尾一起呼叫。
    """
    from django.utils import timezone
    from api.models import KOCMissionNew
    from api.notifications import create_notification
    from api.emails import send_publishing_overdue_email

    overdue_missions = list(
        KOCMissionNew.objects.filter(
            stage__in=['writing', 'publishing'],
            submission_deadline_at__lt=timezone.now(),
            submission_reminder_sent=False,
        ).select_related('koc__user', 'application__campaign')
    )

    for mission in overdue_missions:
        if not mission.koc:
            continue

        item_label = '文案' if mission.stage == 'writing' else '作品連結'
        campaign_name = (
            mission.application.campaign.name
            if mission.application and mission.application.campaign else ''
        )

        create_notification(
            user=mission.koc.user,
            category='koc',
            title=f'{item_label}逾期提醒',
            body=(
                f'案件「{campaign_name}」已超過 {SUBMISSION_REMINDER_DAYS} 天未提交'
                f'{item_label}，請盡快完成，以免任務過期被記違規。'
            ),
            reference_type='koc_home',
        )

        # publishing（待提交作品連結以開始推廣）階段逾期額外寄信提醒，
        # writing（待交文案）階段沿用站內通知即可，不寄信。
        if mission.stage == 'publishing':
            try:
                send_publishing_overdue_email(mission, SUBMISSION_REMINDER_DAYS)
            except Exception:
                pass

        mission.submission_reminder_sent = True
        mission.save(update_fields=['submission_reminder_sent'])

    return len(overdue_missions)


# ──────────────────────────────────────────────
# 庫存（含組合商品）
# ──────────────────────────────────────────────
#
# 組合商品（Product.is_bundle=True）本身沒有實體庫存：
# - 扣庫存 / 加回庫存一律展開成「組成商品 × 數量」去動組成商品的 stock
# - 組合自己的 stock 欄位只是快取的「目前可售組數」
#   = min(組成商品 stock // 所需數量)，任一組成商品下架則為 0。
#   商城列表、商品頁、加入購物車讀的都是 product.stock，所以這個快取要在
#   組成商品庫存或狀態變動後呼叫 resync_bundle_stock() 更新。
#
# 有選項的商品（ProductOption）：每個選項各自記庫存，product.stock 是選項庫存加總。
# 下單／取消時選項跟商品的庫存一起扣、一起加回，兩邊維持一致。
# 有選項的商品不能放進組合商品（組合不知道要扣哪個選項）。
# lines 裡每一筆可以是 (Product, 數量) 或 (Product, 數量, option_id)。


def _line_parts(line):
    product, quantity = line[0], line[1]
    option_id = line[2] if len(line) > 2 else None
    return product, quantity, option_id


def expand_option_demand(lines):
    """回傳 {option_id: 需要的總數量}，只算有選項的品項。"""
    demand = {}
    for line in lines:
        _product, quantity, option_id = _line_parts(line)
        if option_id:
            demand[option_id] = demand.get(option_id, 0) + quantity
    return demand


def expand_stock_demand(lines):
    """
    lines: [(Product, 數量), ...]
    回傳 {實體商品 product_id: 需要的總數量}，組合商品會展開成組成商品。
    同一張訂單裡「組合」和「組合裡的單品」同時出現時，需求會加總在一起。
    """
    from api.models import ProductBundleItem

    lines = [_line_parts(line)[:2] for line in lines]
    bundle_ids = [product.product_id for product, _ in lines if product.is_bundle]
    components = {}

    if bundle_ids:
        for bundle_item in ProductBundleItem.objects.filter(bundle_id__in=bundle_ids):
            components.setdefault(bundle_item.bundle_id, []).append(
                (bundle_item.component_id, bundle_item.quantity)
            )

    demand = {}

    for product, quantity in lines:
        if product.is_bundle:
            for component_id, per_bundle in components.get(product.product_id, []):
                demand[component_id] = demand.get(component_id, 0) + per_bundle * quantity
        else:
            demand[product.product_id] = demand.get(product.product_id, 0) + quantity

    return demand


def find_stock_shortage(lines):
    """回傳庫存不足的實體商品名稱清單（有選項的寫成「商品（選項）」）；都夠的話回傳空清單。"""
    from api.models import Product, ProductOption

    demand = expand_stock_demand(lines)
    option_demand = expand_option_demand(lines)

    shortages = [
        product.product_name
        for product in Product.objects.filter(product_id__in=list(demand))
        if product.stock < demand[product.product_id]
    ]
    shortages += [
        f'{option.product.product_name}（{option.name}）'
        for option in ProductOption.objects.filter(option_id__in=list(option_demand)).select_related('product')
        if not option.is_active or option.stock < option_demand[option.option_id]
    ]
    return shortages


def resync_bundle_stock(component_ids=None, bundle_ids=None):
    """
    重新計算組合商品的可售組數並寫回 bundle.stock。
    component_ids：這些商品的庫存/狀態變了 → 更新所有用到它們的組合
    bundle_ids：直接指定要更新的組合
    """
    from api.models import Product, ProductBundleItem

    target_ids = set(bundle_ids or [])

    if component_ids:
        target_ids |= set(
            ProductBundleItem.objects
            .filter(component_id__in=list(component_ids))
            .values_list('bundle_id', flat=True)
        )

    if not target_ids:
        return

    items_by_bundle = {}

    for bundle_item in (
        ProductBundleItem.objects
        .filter(bundle_id__in=target_ids)
        .select_related('component')
    ):
        items_by_bundle.setdefault(bundle_item.bundle_id, []).append(bundle_item)

    for bundle_id in target_ids:
        bundle_items = items_by_bundle.get(bundle_id, [])

        if not bundle_items:
            available = 0
        else:
            available = min(
                (
                    bundle_item.component.stock // bundle_item.quantity
                    if bundle_item.component.status == 'active'
                    else 0
                )
                for bundle_item in bundle_items
            )

        Product.objects.filter(product_id=bundle_id).update(stock=max(available, 0))


class StockShortageError(Exception):
    """扣庫存時發現庫存不夠。shortages 是不足的商品名稱，格式同 find_stock_shortage。"""

    def __init__(self, shortages):
        super().__init__('、'.join(shortages))
        self.shortages = shortages


def deduct_stock_for_lines(lines):
    """
    下單扣庫存（要在 transaction.atomic() 裡呼叫）。
    lines: [(Product, 數量), ...]；組合商品會展開扣組成商品，再更新受影響組合的可售組數。

    下單前的 find_stock_shortage 沒有上鎖，同時搶最後幾件時可能都通過檢查；
    這裡鎖住商品後再確認一次，不夠就丟 StockShortageError，讓整筆訂單的交易回滾，
    不會超賣（壓測重現過：庫存 50 件被下了 52 筆）。
    """
    from api.models import Product

    from api.models import ProductOption

    demand = expand_stock_demand(lines)
    option_demand = expand_option_demand(lines)

    if not demand:
        return

    # 依主鍵順序上鎖，兩筆訂單同時買到相同的幾個商品時不會互相等待而死結
    products = list(
        Product.objects.select_for_update().filter(product_id__in=list(demand)).order_by('product_id')
    )
    options = list(
        ProductOption.objects.select_for_update().filter(option_id__in=list(option_demand))
        .select_related('product').order_by('option_id')
    )

    shortages = [p.product_name for p in products if p.stock < demand[p.product_id]]
    shortages += [
        f'{option.product.product_name}（{option.name}）'
        for option in options
        if option.stock < option_demand[option.option_id]
    ]
    if shortages:
        raise StockShortageError(shortages)

    for product in products:
        product.stock -= demand[product.product_id]
        product.save(update_fields=['stock'])

    for option in options:
        option.stock -= option_demand[option.option_id]
        option.save(update_fields=['stock'])

    resync_bundle_stock(component_ids=demand.keys())


def restore_order_stock(order):
    """
    訂單取消時（不論是消費者直接取消還是廠商核准取消申請）把商品庫存加回去，
    對稱於 consumer.create_order 下單當下扣庫存的邏輯；組合商品加回組成商品。
    """
    from api.models import OrderItem, Product, ProductOption

    items = OrderItem.objects.filter(order=order).select_related('product')
    lines = [(item.product, item.quantity, item.option_id) for item in items if item.product]
    demand = expand_stock_demand(lines)
    option_demand = expand_option_demand(lines)

    if not demand:
        return

    for product in Product.objects.select_for_update().filter(product_id__in=list(demand)):
        product.stock = product.stock + demand[product.product_id]
        product.save(update_fields=['stock'])

    for option in ProductOption.objects.select_for_update().filter(option_id__in=list(option_demand)):
        option.stock = option.stock + option_demand[option.option_id]
        option.save(update_fields=['stock'])

    resync_bundle_stock(component_ids=demand.keys())


# Submissions.status: 資料庫字串 <-> API 對外 integer
SUBMISSION_STATUS_CODE_MAP = {
    'pending': 0,
    'revising': 1,
    'approved': 2,
}

# Submissions.submission_type: API 傳入的 0/1 <-> 資料庫字串
SUBMISSION_TYPE_MAP = {
    '0': 'text',
    '1': 'link',
}

# CouponNew.status: 資料庫字串 <-> API 對外 integer
COUPON_STATUS_CODE_MAP = {
    'inactive': 0,   # 未啟用
    'active': 1,     # 啟用中
    'expired': 2,    # 已過期
}
# KOC 不再提交文案給廠商審核：任務核准後直接進入 publishing，只需要交作品連結。
# writing / reviewing 兩個階段已停用（STAGE_CODE_MAP 保留代碼只為相容舊資料）。
STAGE_ALLOWED_SUBMISSION_TYPE = {
    'publishing': 'link',  # 待發佈階段，只能交連結
}

EARNINGS_STATUS_CHOICES_MAP = {
    'pending': 'pending',
    'withdrawable': 'withdrawable',
    'transferred': 'transferred',  # 補上：原本漏掉，跟 STATUS_CODE_MAP 一樣少了這個 key
    'cancelled': 'cancelled',      # 新增：退貨退款收回分潤用
}

# Earnings.status: 資料庫字串 <-> API 對外 integer
# 原本這裡沒有 'pending' 對應的 code，是遺漏，不是刻意的——pending 是
# calculate_order_commission 建立分潤時的預設狀態，缺少對應碼會讓任何
# 依賴這個 map 轉 code 的地方在分潤剛建立、還沒結算前就出錯或回傳空值。
EARNINGS_STATUS_CODE_MAP = {
    'pending': 2,        # 補上：待確認（分潤剛建立，鑑賞期/活動效期都還沒過）
    'withdrawable': 0,   # 可提領(待轉帳)
    'transferred': 1,    # 已撥款(已轉帳)
    'cancelled': 3,       # 新增：因退貨退款被取消
}

# ==============================================================================
# ShareBuy 新制結算比例
# ==============================================================================
# KOC 分潤：平台統一的累進制（計算邏輯見 api/koc_commission.py），廠商不能自訂。
# 以任務為單位：每個任務（KOC 接的一個廠商活動）每個月「透過優惠碼售出的活動商品件數」
# 從第 1 件開始累計，每一段件數各用各的分潤率（累進計算）：
#   第 1–10 件 3%、第 11–50 件 5%、第 51 件起 7%
# 每個月獨立計算，月份以訂單完成日（台灣時間）為準。
# KOC 分潤全部由平台從「售價 − 成本價」的差價利潤裡支出，不向廠商收取。
# 建立活動時會把這組級距存進 Campaigns.commission_tiers，之後調整這裡只影響新活動。
# 格式：(件數上限, 分潤率%)，上限 None 代表沒有上限；必須依上限由小到大排列。
KOC_COMMISSION_TIERS = [
    (10, 3),
    (50, 5),
    (None, 7),
]

# 第一層的分潤率，僅供舊畫面顯示用。
KOC_COMMISSION_RATE_PERCENT = KOC_COMMISSION_TIERS[0][1]

# 建立活動時選「自行設定分潤」可以填的分潤率範圍（%，最多兩位小數）。
# 自行設定的活動整個活動固定用這一個分潤率（commission_mode='fixed'），不分級距。
KOC_CUSTOM_COMMISSION_MIN_PERCENT = 1
KOC_CUSTOM_COMMISSION_MAX_PERCENT = 50

# 消費者可以申請退貨退款的期限（天數），從 Order.delivered_at 起算。
# 廠商貨款（VendorReceivable）在這段期間內維持 pending；期限結束且沒有未完成退貨案件後，
# 才能轉為 eligible 並納入貨款月結。
RETURN_REQUEST_WINDOW_DAYS = 7

# ReturnRequest.status: 資料庫字串 <-> API 對外 integer
RETURN_REQUEST_STATUS_CODE_MAP = {
    'requested': 0,
    'approved': 1,
    'rejected': 2,
    'disputed': 3,
    'returning': 4,
    'received': 5,
    'refunding': 6,
    'refunded': 7,
    'cancelled': 8,
}

# ReturnRequest.reason: 資料庫字串 <-> API 對外 integer
RETURN_REQUEST_REASON_CODE_MAP = {
    'defective': 0,
    'mismatched': 1,
    'wrong_size': 2,
    'no_longer_needed': 3,
    'other': 4,
}


def is_return_window_open(order):
    """
    Order 是否還在可申請退貨的期限內。

    刻意不看 order.order_status（'completed' 在退貨期間內本來就會是
    'completed'，不能拿來判斷），只看 delivered_at 有沒有設、有沒有超過
    RETURN_REQUEST_WINDOW_DAYS。呼叫端另外還要自己檢查這張訂單是否已經
    有一筆非 rejected/cancelled 的 ReturnRequest 在處理中，避免重複申請
    ——這支只回答「時間上有沒有過期」，不管重複申請的問題。
    """
    from datetime import timedelta
    from django.utils import timezone

    if not order.delivered_at:
        return False

    deadline = order.delivered_at + timedelta(days=RETURN_REQUEST_WINDOW_DAYS)
    return timezone.now() <= deadline


# 退貨申請還沒走到「這件事已經有結論」的狀態集合。只要訂單還卡在這些狀態，
# 對應的廠商貨款不能納入月結。
# 這樣可避免退貨仍在處理時就先完成平台／KOC 結算。
# 'rejected'（廠商拒絕退貨,沒有進一步爭議）、'refunded'（已經退款完成，
# 對應分潤應該已經在退款流程裡被收回/取消了）、'cancelled'（消費者自己
# 撤回申請）三個才算有結論，不在這個集合裡。
UNRESOLVED_RETURN_STATUSES = {
    'requested', 'approved', 'disputed', 'returning', 'received', 'refunding',
}


def has_unresolved_return_request(order):
    """
    這張訂單是否有還在處理中、尚未有結論的退貨申請。

    給廠商貨款月結資格判斷使用。即使時間上的退貨期限已經過了，
    只要這張訂單還有一筆退貨申請卡在中間狀態，就不能放行結算。
    """
    from api.models import ReturnRequest

    return ReturnRequest.objects.filter(
        order=order,
        status__in=UNRESOLVED_RETURN_STATUSES
    ).exists()


def is_order_auto_completable(order):
    """
    訂單是否已符合「送達滿 RETURN_REQUEST_WINDOW_DAYS 後自動完成」條件。

    這支只負責判斷，不直接修改 Order，也不處理分潤；
    真正完成訂單時必須走跟手動完成相同的 KOC Earnings / VendorReceivable 流程。
    """
    from datetime import timedelta
    from django.utils import timezone

    if not order:
        return False

    if order.order_status in ('completed', 'cancelled'):
        return False

    if order.payment_status not in ('paid', 'completed'):
        return False

    if order.shipping_status != 'delivered' or not order.delivered_at:
        return False

    if has_unresolved_return_request(order):
        return False

    deadline = order.delivered_at + timedelta(days=RETURN_REQUEST_WINDOW_DAYS)
    return timezone.now() > deadline

# User.role: 資料庫字串 <-> API 對外 integer
ROLE_CODE_MAP = {
    'vendor': 0,
    'koc': 1,
    'consumer': 2,
}
# ==============================================================================
# 商品分類
# 固定的 7 個大分類，廠商建立/編輯商品時只能從這裡面選一個、消費者端用來篩選、
# 瀏覽商品。前後端要顯示同一份清單：後端用這份清單做驗證，consumer.py 額外開了
# 一支 GET /product/categories 把這份清單原封不動吐給前端，前端不用自己另外
# 寫一份、以後要增減分類也只要改這裡一個地方。
# ==============================================================================
PRODUCT_CATEGORY_CHOICES = [
    ('clothing', '服飾鞋包與配件'),
    ('beauty', '美妝保健與母嬰'),
    ('food', '飲食'),
    ('household', '生活百貨'),
    ('electronics', '3C 電子與家電'),
    ('custom', '客製化'),
    ('culture', '文創、娛樂與其他'),
]
PRODUCT_CATEGORY_CODES = {code for code, _ in PRODUCT_CATEGORY_CHOICES}

# ==============================================================================
# KOC AI 文案檢測：免責條款（KOC 第一次使用前必須同意，見 models.AiCheckConsent）
# ==============================================================================
# 條款內容有任何修改時，一定要同時更新版本號，所有 KOC 下次使用前會被要求重新同意。
AI_CHECK_TERMS_VERSION = '2026-10-08'
AI_CHECK_TERMS_TITLE = 'AI 文案檢測使用條款'
AI_CHECK_TERMS = [
    '本功能由 AI 與規則比對自動產生檢測結果，僅供您撰寫文案時參考，不構成任何法律意見，'
    '亦不保證文案符合《食品安全衛生管理法》《化粧品衛生安全管理法》《藥事法》《醫療器材管理法》等相關法規。',
    '檢測結果可能有遺漏或誤判，「未檢出問題」不代表文案沒有違法風險。'
    '文案是否合法應由您自行判斷，必要時請諮詢專業法律人士。',
    '您發佈的內容由您自行負責。因文案內容所生之任何法律責任、行政裁罰或第三人求償，'
    '均由您自行承擔，本平台及合作廠商不負任何責任。',
    '您送出檢測的文案會傳送至 AI 服務（可能包含第三方服務，例如 Google Gemini）進行分析。'
    '本平台不會保存檢測的文案與結果，也不會提供給廠商。',
]

# ==============================================================================
# KOC 申請推廣任務：《分享夥伴推廣任務申請暨內容責任確認條款》
# （每次申請任務都要勾選同意，見 models.MissionApplyTermsConsent、koc.apply_mission）
# ==============================================================================
# 條款內容（含重點提醒、勾選文字）有任何修改時，一定要同時更新版本號：
# 前端拿到的版本跟後端不同時，申請會被擋下（409）並請 KOC 重新確認。
# 每筆同意紀錄另外存條款內容的 SHA-256（MISSION_APPLY_TERMS_HASH），
# 就算忘了改版本號，日後也查得出當時同意的是哪一份文字。
MISSION_APPLY_TERMS_VERSION = '1.1'
MISSION_APPLY_TERMS_TITLE = 'ShareBuy 分享夥伴推廣任務申請暨內容責任確認條款'

# 申請視窗上方的重點提醒（完整條款收合在下方）
MISSION_APPLY_TERMS_SUMMARY = [
    '廠商對其提供之商品資訊及廣告素材負責。',
    '分享夥伴須自行確認發布內容真實、合法，並以清楚易辨識的方式揭露合作或分潤關係。',
    'AI 文案檢測僅供輔助參考，不代表平台保證內容合法。',
    '須於活動期限內發布並提交作品連結，且維持內容公開可查閱。',
    '活動可能經平台核准提前結束；結束後優惠碼立即失效，結束前成立的訂單仍計算分潤。',
]

# 申請時必須全部勾選的確認項目
MISSION_APPLY_TERMS_ACKS = [
    '我了解須對自行發布的推廣內容依法負責。',
    '我已閱讀並同意完整的分享任務申請條款。',
]

MISSION_APPLY_TERMS_PREAMBLE = [
    '本《ShareBuy 分享夥伴推廣任務申請暨內容責任確認條款》（以下簡稱「本條款」）適用於使用者透過 '
    'ShareBuy 平台（以下簡稱「本平台」）申請參與推廣任務之行為。',
    '申請人（以下稱「分享夥伴」）於申請前應詳閱本條款，確認理解並同意後，始得提交任務申請。',
]

MISSION_APPLY_TERMS = [
    {
        'title': '第一條 任務申請與參與資格',
        'items': [
            '分享夥伴須完成平台規定之身分及資格審核，並符合各推廣活動之申請條件。',
            '分享夥伴須先購買指定商品，並於訂單完成後，始得申請該商品之推廣任務。',
            '推廣任務依廠商設定採人工審核或平台自動審核。人工審核期限為72小時，逾期未處理之申請由系統自動通過。',
            '申請通過後，本平台將依活動設定提供專屬優惠碼、推廣連結及相關任務資訊。',
        ],
    },
    {
        'title': '第二條 廣告文案與素材使用',
        'items': [
            '推廣活動之商品資訊、廣告文案、圖片及其他推廣素材由合作廠商提供，廠商應對其提供內容之真實性、'
            '正確性、合法性及授權權利負責。',
            '分享夥伴得參考廠商提供之素材，自行撰寫、編輯及發布推廣內容，惟不得擅自增加無事實依據之商品功效、'
            '使用效果或其他宣傳主張。',
            '分享夥伴應自行確認最終發布內容之正確性及合法性，不得因使用廠商提供之素材而免除自身依法應負之責任。',
            '廠商提供素材中如有疑似不實、誤導或違法內容，分享夥伴應停止使用相關內容，並得向平台反映。',
        ],
    },
    {
        'title': '第三條 推廣內容與法律責任',
        'items': [
            '分享夥伴應以真實使用經驗為基礎進行分享，不得發布虛偽不實、引人錯誤、誇大宣傳或侵害第三人權利之內容。',
            '分享夥伴發布涉及商品推薦、優惠碼、推廣連結或其他具有商業合作性質之內容時，應依相關法令及發布平台規範，'
            '以清楚且易於辨識之方式揭露合作或分潤關係。',
            '分享夥伴應自行確認發布之文字、圖片、影片及其他素材未侵害他人著作權、商標權、肖像權及其他合法權益。',
            '分享夥伴因自行撰寫、修改或發布之內容違反法令或侵害第三人權益時，應依其實際行為及可歸責事由承擔相關法律責任。',
            '廠商仍應對其提供之商品資訊、廣告素材及依法應負之廣告主責任負責，不因分享夥伴同意本條款而免除。',
        ],
    },
    {
        'title': '第四條 平台服務與責任範圍',
        'items': [
            '本平台主要提供推廣活動媒合、任務管理、優惠碼、推廣連結及成效追蹤等技術服務。',
            '本平台不負責逐篇預先審核分享夥伴自行發布之推廣內容，亦不保證廠商提供之素材或分享夥伴發布之內容完全正確、合法。',
            '平台提供之 AI 文案檢測僅供輔助參考，檢測結果不構成法律意見、廣告審核通過或內容合法性之保證。',
            '如平台發現推廣內容涉嫌違反法令、侵害第三人權益或違反本平台規範，得要求相關人員說明、修正、移除內容，'
            '或依情節暫停相關推廣任務。',
            '本條款不排除或限制本平台、廠商及分享夥伴依法不得免除之責任，各方應依實際行為及可歸責事由承擔相應責任。',
        ],
    },
    {
        'title': '第五條 任務履行與作品提交',
        'items': [
            '分享夥伴應於推廣活動規定期限內完成內容發布，並透過本平台提交正確且可供查閱之作品連結。',
            '推廣內容應符合活動要求及本條款規範，分享夥伴不得提交虛假、無效或與任務無關之作品連結。',
            '分享夥伴應依活動規定維持推廣內容之公開或可查閱狀態，不得無故刪除或隱藏。',
            '未於期限內完成任務或違反活動規範者，本平台得依違規情節記錄違規情形，並依相關合作條款處理。',
        ],
    },
    {
        'title': '第六條 推廣成效與分潤',
        'items': [
            '本平台依專屬優惠碼、推廣連結及符合條件之有效訂單記錄推廣成效。',
            '分享夥伴之分潤依平台公告之計算規則，以同一推廣任務每月完成之有效銷售件數進行累進制分段計算。',
            '分潤金額應以平台最終確認之有效交易資料為準，取消、退貨、退款或其他不符合認列條件之訂單，不計入有效分潤。',
            '分享夥伴應依平台規定完成必要之勞務報酬單申報及相關資料確認，經平台審核後，由平台依批次撥款作業辦理。',
            '分享夥伴不得以不實交易、虛假訂單、濫用優惠碼或其他不正當方式取得分潤。',
        ],
    },
    {
        'title': '第七條 活動提前結束',
        'items': [
            '推廣活動得因廠商申請並經本平台審核核准，或由本平台依實際情況，於原定期間屆滿前提前結束。',
            '活動提前結束時，本平台將通知分享夥伴；該活動之專屬優惠碼及推廣連結自結束時起失效，'
            '尚未結案之推廣任務將移至已結案，不因此記錄違規。',
            '提前結束前已成立之有效訂單，仍依第六條規定計算分潤；提前結束後成立之訂單，不計算分潤。',
            '提前結束之活動不適用原定推廣期，惟如經本平台重新上架，相關推廣任務得依原定期間恢復。',
        ],
    },
    {
        'title': '第八條 違規處理與爭議申訴',
        'items': [
            '分享夥伴如違反本條款、推廣活動規範或相關法令，平台得視情節要求改善、暫停任務或限制後續接案資格。',
            '涉及不實廣告、智慧財產權侵害、消費爭議或其他法律問題時，平台得要求分享夥伴及廠商提供必要說明與證明資料。',
            '分享夥伴對於違規認定或任務處理結果有異議時，得透過平台客服提出申訴，由平台依相關資料進行查核。',
            '因推廣內容產生之爭議，應依各方實際行為、契約約定及相關法令認定責任。',
        ],
    },
    {
        'title': '第九條 條款確認與效力',
        'items': [
            '分享夥伴應於每次申請推廣任務前，確認已閱讀並同意本條款及該次活動之推廣要求。',
            '分享夥伴完成線上勾選並提交申請後，即表示同意遵守本條款。',
            '平台應保存本次申請所適用之條款版本、同意時間及相關紀錄，以供後續查詢。',
            '本條款與平台其他合作條款共同適用；如涉及個別活動之特殊規定，應以合法且經分享夥伴明確同意之約定為準。',
        ],
    },
]


# ==============================================================================
# 廠商送出活動時要同意的《活動合作條款》。內容有任何修改都要更新版本號，
# 已送出的活動會記錄當時同意的版本（Campaigns.vendor_terms_version）。
# ==============================================================================
VENDOR_CAMPAIGN_TERMS_VERSION = '1.0'
VENDOR_CAMPAIGN_TERMS_TITLE = 'ShareBuy 推廣活動合作條款'
VENDOR_CAMPAIGN_TERMS = [
    '活動經平台設定優惠碼折扣後上線；上線後，分享夥伴（KOC）可依活動設定申請推廣任務。',
    '廠商不得自行下架或提前結束活動。如需於原定期間屆滿前結束，應填寫理由向平台提出申請，'
    '經平台審核核准後始生效；平台將通知已接案之分享夥伴。',
    '活動提前結束後，專屬優惠碼及推廣連結即時失效；提前結束前已成立之訂單，'
    '廠商仍應依約出貨並履行售後服務，平台仍依原約定支付該等訂單之貨款，分享夥伴之分潤亦照常計算。',
    '提前結束之活動不適用原定推廣期。如經平台重新上架，相關推廣任務得依原定期間恢復。',
    '平台得因活動內容涉嫌違反法令、侵害第三人權益或違反平台規範，逕行下架或結束活動。',
]


def _mission_apply_terms_hash():
    import hashlib
    import json
    payload = {
        'version': MISSION_APPLY_TERMS_VERSION,
        'title': MISSION_APPLY_TERMS_TITLE,
        'summary': MISSION_APPLY_TERMS_SUMMARY,
        'acks': MISSION_APPLY_TERMS_ACKS,
        'preamble': MISSION_APPLY_TERMS_PREAMBLE,
        'sections': MISSION_APPLY_TERMS,
    }
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(',', ':'))
    return hashlib.sha256(raw.encode('utf-8')).hexdigest()


MISSION_APPLY_TERMS_HASH = _mission_apply_terms_hash()