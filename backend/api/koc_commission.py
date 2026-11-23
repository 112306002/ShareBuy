"""
KOC 月結分潤。分潤方式是「活動」的設定（Campaigns.commission_mode）。
廠商、平台建立活動時二選一（resolve_commission_choice）：
- 照平台預設（commission_setting='platform'）：存平台的累進制（platform_commission_setting，
  級距見 constants.KOC_COMMISSION_TIERS：第 1–10 件 3%、第 11–50 件 5%、第 51 件起 7%）。
- 自行設定（commission_setting='custom'）：存 fixed，整個活動固定一個分潤率，
  範圍見 constants.KOC_CUSTOM_COMMISSION_MIN_PERCENT / MAX_PERCENT。
活動一旦有 KOC 接案，分潤設定就鎖定不能再改（已接案的 KOC 是看這個條件接的）。
platform_tier 只是相容先前建立的活動。

1. fixed（自行設定）：每筆分潤都用同一個分潤率。
2. progressive（照平台預設）：
   每一段件數各用各的分潤率，例如本月賣 18 件：前 10 件算 3%、後 8 件算 5%，
   前 10 件不會被回頭調高。
   - 哪幾件算前面：照分潤建立（＝訂單完成）的先後順序。
   - 一筆訂單跨過門檻就拆開算，例如已賣 8 件、下一筆買 4 件：2 件 3%、2 件 5%。
   - 當月內退貨讓件數減少時，後面的訂單往前遞補，當月還沒結算的分潤會重算。
3. platform_tier（舊活動）：沒有存分潤設定的活動，現在一律改用平台累進制計算。

三種方式共用的規則：
- 以「任務」為單位：每個任務（一位 KOC 接的一個廠商活動，對應一組優惠碼）每個月
  透過優惠碼售出的「活動商品件數」各自計算，同一位 KOC 的不同任務不會合併件數。
- 月份以訂單完成日（台灣時間）為準，每個月獨立計算，不會累計到下個月。
- 月份結束後該月鎖定：下個月才發生的退貨只會扣那一筆的分潤，不會回頭改動上個月其他訂單。
- 只有還在 pending（待結算）的分潤會被調整；已轉成可提領／已撥款的不動。

重要：分潤解凍時機是「訂單完成時立即解凍」（見 platform.calculate_order_commission）。
KOC 分潤全部由平台負擔，不向廠商收取任何加碼。Earnings 建立時就直接是
withdrawable、直接計入 KocWallet.balance_available，不會先進 pending。
因此上面「調整還在 pending 的分潤」這件事在正常流程下不會再發生——
整月重算／退貨往前遞補都只會找到 0 筆 pending 分潤可動，不會回頭調整
已經解凍（甚至可能已經被提領）的分潤金額。這裡的函式保留原樣只是為了
相容舊資料（修改這段邏輯之前建立、至今仍是 pending 狀態的分潤）。

舊資料（commission_month 為 null，固定 5% 時期建立）不參與計算。
"""

from datetime import date
from decimal import Decimal, ROUND_HALF_UP

from django.utils import timezone

from api.models import Earnings, KocWallet, Transactions

COMMISSION_TIER_NAMES = ['一般', '中等量', '大量']


def _tiers():
    # 在函式內 import：api.views 套件初始化時會載入 platform，platform 又載入本模組，
    # 放在模組頂層會造成循環 import
    from api.views.constants import KOC_COMMISSION_TIERS
    return KOC_COMMISSION_TIERS


MODE_PLATFORM_TIER = 'platform_tier'
MODE_FIXED = 'fixed'
MODE_PROGRESSIVE = 'progressive'


SETTING_PLATFORM = 'platform'
SETTING_CUSTOM = 'custom'


def platform_commission_setting():
    """
    「照平台預設」的分潤設定 (commission_mode, commission_tiers)，可以直接存進 Campaigns：
    累進制，級距來自 constants.KOC_COMMISSION_TIERS（存建立當時的級距，之後平台改級距不影響這個活動）。
    """
    return MODE_PROGRESSIVE, [[upper, format_commission_rate(Decimal(str(rate)))] for upper, rate in _tiers()]


def custom_commission_setting(rate):
    """「自行設定」的分潤設定：固定一個分潤率 → (MODE_FIXED, [[None, '8.5']])。"""
    return MODE_FIXED, [[None, format_commission_rate(rate)]]


def custom_commission_limits():
    """自行設定分潤率的範圍（%）：(最小, 最大)。"""
    from api.views.constants import KOC_CUSTOM_COMMISSION_MIN_PERCENT, KOC_CUSTOM_COMMISSION_MAX_PERCENT
    return Decimal(str(KOC_CUSTOM_COMMISSION_MIN_PERCENT)), Decimal(str(KOC_CUSTOM_COMMISSION_MAX_PERCENT))


class CommissionChoiceError(ValueError):
    """分潤設定的輸入不合法；訊息可以直接顯示給使用者。"""


def resolve_commission_choice(raw_setting, raw_rate):
    """
    把建立／編輯活動表單送來的分潤選擇轉成 (commission_mode, commission_tiers)。
    raw_setting：'platform'（照平台預設）或 'custom'（自行設定）；沒送（None／空字串）回傳 None，
    代表這次請求沒有指定分潤（舊前端），由呼叫端決定沿用原設定或用平台預設。
    raw_rate：自行設定時的分潤率（%），最多兩位小數。
    不合法時丟 CommissionChoiceError。
    """
    setting = str(raw_setting or '').strip().lower()
    if not setting:
        return None
    if setting == SETTING_PLATFORM:
        return platform_commission_setting()
    if setting != SETTING_CUSTOM:
        raise CommissionChoiceError('分潤設定只能選「照平台預設」或「自行設定」')

    if raw_rate is None or str(raw_rate).strip() == '':
        raise CommissionChoiceError('請填寫自行設定的分潤比例')
    try:
        rate = Decimal(str(raw_rate).strip())
    except (ArithmeticError, ValueError):
        raise CommissionChoiceError('分潤比例必須是數字')
    if not rate.is_finite():
        raise CommissionChoiceError('分潤比例必須是數字')
    if rate != rate.quantize(Decimal('0.01')):
        raise CommissionChoiceError('分潤比例最多到小數點後兩位')

    minimum, maximum = custom_commission_limits()
    if rate < minimum or rate > maximum:
        raise CommissionChoiceError(
            f'自行設定的分潤比例要在 {format_commission_rate(minimum)}%–{format_commission_rate(maximum)}% 之間'
        )
    return custom_commission_setting(rate)


def commission_setting_of(campaign):
    """活動目前是「自行設定」還是「照平台預設」：有存固定分潤率的是 custom，其餘都算 platform。"""
    mode = getattr(campaign, 'commission_mode', None)
    tiers = getattr(campaign, 'commission_tiers', None) or []
    return SETTING_CUSTOM if mode == MODE_FIXED and tiers else SETTING_PLATFORM


def same_commission_choice(campaign, mode, tiers):
    """
    新選的分潤設定跟活動目前的是否相同。
    兩邊都是「照平台預設」就算相同（舊活動存的是當時的級距，不因為重新存檔被換成現在的級距）；
    自行設定則要分潤率一樣。
    """
    new_setting = SETTING_CUSTOM if mode == MODE_FIXED else SETTING_PLATFORM
    if commission_setting_of(campaign) != new_setting:
        return False
    if new_setting == SETTING_PLATFORM:
        return True
    current_rate = Decimal(str(campaign.commission_tiers[0][1]))
    return current_rate == Decimal(str(tiers[0][1]))


def get_commission_plan(campaign):
    """
    活動的分潤方式：{"mode": ..., "tiers": [(件數上限 或 None, Decimal 分潤率), ...]}。
    活動有存分潤設定就照存的算（建立當時的平台級距）；沒有設定時用目前的平台累進制。
    """
    mode = getattr(campaign, 'commission_mode', None) or MODE_PLATFORM_TIER
    raw_tiers = getattr(campaign, 'commission_tiers', None) or []

    if mode in (MODE_FIXED, MODE_PROGRESSIVE) and raw_tiers:
        tiers = [
            (int(upper) if upper is not None else None, Decimal(str(rate)))
            for upper, rate in raw_tiers
        ]
        if mode == MODE_FIXED:
            tiers = [(None, tiers[0][1])]
        return {"mode": mode, "tiers": tiers}

    return {
        "mode": MODE_PROGRESSIVE,
        "tiers": [(upper, Decimal(str(rate))) for upper, rate in _tiers()],
    }


def mission_commission_plan(mission):
    campaign = mission.application.campaign if mission and mission.application else None
    return get_commission_plan(campaign)


def tier_index_for(quantity, tiers):
    """件數落在第幾層（0 起算）。"""
    for index, (upper_limit, _rate) in enumerate(tiers):
        if upper_limit is None or quantity <= upper_limit:
            return index
    return len(tiers) - 1


def get_tier_index(quantity):
    """平台統一級距（舊活動）下，當月件數對應的級距索引（0 = 一般）。"""
    return tier_index_for(quantity, _tiers())


def get_tier_rate(quantity):
    """平台統一級距（舊活動）下，當月件數對應的分潤率（%）。"""
    return Decimal(str(_tiers()[get_tier_index(quantity)][1]))


def format_commission_rate(rate):
    """10.00 → '10'、2.50 → '2.5'（Decimal.normalize 會把 10 變成 '1E+1'，不能直接用）。"""
    value = Decimal(str(rate))
    if value == value.to_integral_value():
        return str(int(value))
    return format(value.normalize(), 'f')


def commission_amount_for(base, rate):
    """分潤金額＝計算基礎 × 分潤率，四捨五入到整數元。"""
    raw = Decimal(str(base)) * Decimal(str(rate)) / Decimal('100')
    return int(raw.quantize(Decimal('1'), rounding=ROUND_HALF_UP))


def progressive_amount(base, quantity, start_quantity, tiers):
    """
    累進制下一筆分潤的金額。
    base：這筆的計算基礎（活動商品小計）；quantity：這筆的件數；
    start_quantity：同任務同月排在這筆之前已經算過幾件。
    這筆佔第 start_quantity+1 到 start_quantity+quantity 件，每件的基礎＝base ÷ quantity，
    落在哪一層就用那一層的分潤率，加總後四捨五入到整數元。
    """
    base = Decimal(str(base))
    if quantity <= 0:
        # 理論上不會發生（沒有件數就不會有分潤）；保險起見用下一件所在的那一層
        rate = tiers[tier_index_for(start_quantity + 1, tiers)][1]
        return commission_amount_for(base, rate)

    per_unit = base / Decimal(quantity)
    raw = sum(
        (per_unit * Decimal(units) * rate / Decimal('100')
         for rate, units in progressive_segments(quantity, start_quantity, tiers)),
        Decimal('0'),
    )
    return int(raw.quantize(Decimal('1'), rounding=ROUND_HALF_UP))


def progressive_segments(quantity, start_quantity, tiers):
    """
    累進制下一筆分潤佔到哪幾層：[(分潤率, 件數), ...]。
    這筆佔第 start_quantity+1 到 start_quantity+quantity 件，例如已賣 8 件、這筆 4 件 → [(3%, 2), (5%, 2)]。
    progressive_amount 算金額、分潤詳情顯示級距都用這裡，兩邊才會一致。
    """
    first_unit = start_quantity + 1
    last_unit = start_quantity + quantity
    segments = []
    lower = 1
    for upper_limit, rate in tiers:
        upper = upper_limit if upper_limit is not None else last_unit
        units = min(last_unit, upper) - max(first_unit, lower) + 1
        if units > 0:
            segments.append((rate, units))
        if upper_limit is None or upper_limit >= last_unit:
            break
        lower = upper_limit + 1
    return segments


def effective_rate(amount, base):
    """分潤金額換算回來的實際分潤率（%，兩位小數）。累進制跨層的訂單會是兩層之間的數字。"""
    base = Decimal(str(base))
    if base <= 0:
        return Decimal('0.00')
    return (Decimal(amount) * Decimal('100') / base).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)


def quote_new_earning(mission, month, base, quantity):
    """
    新訂單完成、要建立分潤時用：回傳 (分潤率, 分潤金額)。
    新的這筆排在同任務同月所有分潤的最後面。
    """
    plan = mission_commission_plan(mission)
    tiers = plan["tiers"]
    month_quantity = get_month_quantity(mission, month)

    if plan["mode"] == MODE_PROGRESSIVE:
        amount = progressive_amount(base, quantity, month_quantity, tiers)
        return effective_rate(amount, base), amount

    if plan["mode"] == MODE_FIXED:
        rate = tiers[0][1]
    else:
        # 平台統一級距：用「當月目前件數 + 這筆件數」決定整月的分潤率
        rate = tiers[tier_index_for(month_quantity + quantity, tiers)][1]
    return rate, commission_amount_for(base, rate)


def commission_month_of(moment=None):
    """時間點所屬的分潤月份（台灣時間該月 1 號）。"""
    local_day = timezone.localdate(moment) if moment else timezone.localdate()
    return date(local_day.year, local_day.month, 1)


def is_month_open(month):
    """月份還沒結束才能重算級距；月底後鎖定。"""
    return month == commission_month_of()


def get_month_quantity(mission, month):
    """任務某月份目前的有效件數（已取消的分潤不算）。"""
    quantities = (
        Earnings.objects
        .filter(kocmission=mission, commission_month=month)
        .exclude(status='cancelled')
        .values_list('item_quantity', flat=True)
    )
    return sum(quantity or 0 for quantity in quantities)


def recalculate_mission_month(mission, month):
    """
    依任務某月份目前的件數，重算該任務該月所有 pending 分潤：
    - 平台統一級距（舊活動）：整月調整到件數對應的級距。
    - 固定：全部用同一個分潤率（正常情況不會有變動）。
    - 階層式累進：照分潤建立的先後順序，每筆依自己佔到的件數區間重算。
    必須在 transaction.atomic() 裡呼叫。月份已結束時不做任何事（鎖定）。
    回傳套用的分潤率（累進制回傳目前件數所在那一層的分潤率）；月份已鎖定時回傳 None。
    """
    if not mission or not month or not is_month_open(month):
        return None

    earnings = list(
        Earnings.objects
        .select_for_update()
        .select_related('kocmission__application__campaign')
        .filter(kocmission=mission, commission_month=month)
        .exclude(status='cancelled')
        .order_by('earnings_id')
    )
    plan = mission_commission_plan(mission)
    tiers = plan["tiers"]
    total_quantity = sum(earning.item_quantity or 0 for earning in earnings)
    current_rate = tiers[tier_index_for(total_quantity, tiers)][1]

    # 先算出每筆應該是多少：{earnings_id: (分潤率, 金額)}
    targets = {}
    if plan["mode"] == MODE_PROGRESSIVE:
        running_quantity = 0
        for earning in earnings:
            quantity = earning.item_quantity or 0
            if earning.commission_base is not None:
                amount = progressive_amount(earning.commission_base, quantity, running_quantity, tiers)
                targets[earning.earnings_id] = (effective_rate(amount, earning.commission_base), amount)
            # 已經不是 pending 的分潤金額不會動，但它佔掉的件數還是要算進去
            running_quantity += quantity
    else:
        rate = tiers[0][1] if plan["mode"] == MODE_FIXED else current_rate
        for earning in earnings:
            if earning.commission_base is not None:
                targets[earning.earnings_id] = (rate, commission_amount_for(earning.commission_base, rate))

    wallet = None
    for earning in earnings:
        if earning.status != 'pending' or earning.earnings_id not in targets:
            continue
        rate, new_amount = targets[earning.earnings_id]
        old_rate = earning.commission_rate
        rate_unchanged = old_rate is not None and Decimal(str(old_rate)) == rate
        # 分潤率一樣時，固定／平台級距不用再動；累進制還要看金額（同樣的實際分潤率金額也一定一樣，
        # 這裡一併比對金額是保險）
        if rate_unchanged and (plan["mode"] != MODE_PROGRESSIVE or earning.amount == new_amount):
            continue

        delta = new_amount - earning.amount

        # original_amount 是「部分退款前」的金額，跟著分潤率等比例調整
        if earning.original_amount is not None and old_rate:
            earning.original_amount = int(
                (Decimal(earning.original_amount) * rate / Decimal(str(old_rate)))
                .quantize(Decimal('1'), rounding=ROUND_HALF_UP)
            )
        earning.amount = new_amount
        earning.commission_rate = rate
        earning.save(update_fields=['amount', 'original_amount', 'commission_rate'])

        if delta:
            if wallet is None:
                wallet, _ = KocWallet.objects.select_for_update().get_or_create(koc=mission.koc)
            wallet.balance_frozen = max(0, wallet.balance_frozen + delta)
            Transactions.objects.create(
                koc_wallet=wallet,
                type='commission_tier_adjustment',
                amount=delta,
                reference_type='earning',
                reference_id=str(earning.earnings_id),
            )


    if wallet is not None:
        wallet.save(update_fields=['balance_frozen', 'updated_at'])

    return current_rate


def describe_commission_plan(plan):
    """
    把分潤方式整理成畫面用的級距清單：
    [{"name": "第 1 層", "min_quantity": 1, "max_quantity": 10, "rate": "3"}, ...]
    """
    tiers = plan["tiers"]
    tier_list = []
    lower = 1
    for index, (upper_limit, rate) in enumerate(tiers):
        if plan["mode"] == MODE_FIXED:
            name = "固定分潤"
        elif plan["mode"] == MODE_PLATFORM_TIER and index < len(COMMISSION_TIER_NAMES):
            name = COMMISSION_TIER_NAMES[index]
        else:
            name = f"第 {index + 1} 層"
        tier_list.append({
            "name": name,
            "min_quantity": lower,
            "max_quantity": upper_limit,
            "rate": format_commission_rate(rate),
        })
        lower = (upper_limit or 0) + 1
    return tier_list


def commission_label(plan):
    """一句話說明分潤方式：「固定 5%」「累進制 3%–7%」「平台級距 3%–10%」。"""
    rates = [format_commission_rate(rate) for _upper, rate in plan["tiers"]]
    if plan["mode"] == MODE_FIXED:
        return f"固定 {rates[0]}%"
    prefix = "累進制" if plan["mode"] == MODE_PROGRESSIVE else "平台級距"
    if rates[0] == rates[-1]:
        return f"{prefix} {rates[0]}%"
    return f"{prefix} {rates[0]}%–{rates[-1]}%"


def campaign_commission_summary(campaign):
    """
    活動的分潤設定（廠商後台、KOC 接案頁顯示用）：
    {"mode": ..., "label": "累進制 3%–7%", "base_rate": "3", "tiers": [...]}
    base_rate 是第一層的分潤率（固定制就是那個分潤率）。
    """
    plan = get_commission_plan(campaign)
    setting = commission_setting_of(campaign)
    return {
        "mode": plan["mode"],
        # platform 照平台預設／custom 自行設定（建立活動表單帶回用）
        "setting": setting,
        "custom_rate": format_commission_rate(plan["tiers"][0][1]) if setting == SETTING_CUSTOM else None,
        "label": commission_label(plan),
        "base_rate": format_commission_rate(plan["tiers"][0][1]),
        "tiers": describe_commission_plan(plan),
    }


def platform_commission_summary():
    """
    目前平台分潤規則的顯示資料（格式同 campaign_commission_summary），給建立活動的表單顯示；
    另外附上自行設定分潤率的範圍 custom_min_rate / custom_max_rate。
    """
    summary = campaign_commission_summary(None)
    minimum, maximum = custom_commission_limits()
    summary["custom_min_rate"] = format_commission_rate(minimum)
    summary["custom_max_rate"] = format_commission_rate(maximum)
    return summary


def get_mission_tier_progress(mission, month=None):
    """
    任務當月的分潤進度（KOC 任務頁顯示用）：
    {
      "mode": "progressive",          # platform_tier（整月套用）、fixed（固定）、progressive（累進）
      "month": "2026-10",
      "quantity": 本月已計入的件數,
      "tier_index": 0, "tier_name": "第 1 層", "rate": "3",   # 目前件數所在的那一層
      "next_tier": {"name": "第 2 層", "rate": "5", "min_quantity": 11, "remaining": 3} 或 None,
      "tiers": [{"name": "第 1 層", "min_quantity": 1, "max_quantity": 10, "rate": "3"}, ...],
      "month_amount": 本月這個任務目前的分潤合計（元）,
    }
    rate 是目前件數所在那一層的分潤率：舊活動代表整月套用的分潤率，
    累進制代表最後售出那一件適用的分潤率。
    """
    month = month or commission_month_of()
    plan = mission_commission_plan(mission)
    tier_list = describe_commission_plan(plan)

    month_earnings = list(
        Earnings.objects
        .filter(kocmission=mission, commission_month=month)
        .exclude(status='cancelled')
        .values_list('item_quantity', 'amount')
    )
    quantity = sum(item_quantity or 0 for item_quantity, _amount in month_earnings)
    month_amount = sum(amount or 0 for _item_quantity, amount in month_earnings)
    tier_index = tier_index_for(quantity, plan["tiers"])

    next_tier = None
    if tier_index + 1 < len(tier_list):
        upcoming = tier_list[tier_index + 1]
        next_tier = {
            "name": upcoming["name"],
            "rate": upcoming["rate"],
            "min_quantity": upcoming["min_quantity"],
            "remaining": max(0, upcoming["min_quantity"] - quantity),
        }

    return {
        "mode": plan["mode"],
        "month": month.strftime("%Y-%m"),
        "quantity": quantity,
        "tier_index": tier_index,
        "tier_name": tier_list[tier_index]["name"],
        "rate": tier_list[tier_index]["rate"],
        "next_tier": next_tier,
        "tiers": tier_list,
        "month_amount": month_amount,
    }


def earnings_rate_breakdown(earnings):
    """
    分潤詳情顯示用：每筆分潤實際套用的級距，取代「金額 ÷ 基礎」倒推的比例
    （跨層的訂單會倒推出兩層中間的數字，四捨五入也會出現 3.03% 這種小數）。

    回傳 {earnings_id: {"segments": [{"rate": "3", "quantity": 2}, ...],
                        "first_unit": 9 或 None, "last_unit": 12 或 None} 或 None}。
    - 累進制：照建立當下的件數位置（commission_start_quantity）拆層；舊資料沒有記錄時，
      用同任務同月、排在前面且沒取消的分潤件數重建，重建結果跟實際發放的金額對不上就回 None
      （例如前面的訂單後來退貨取消），讓前端改顯示原本存的分潤率，不顯示錯的級距。
    - 固定／舊活動的平台級距：整筆同一個分潤率，直接用存的分潤率。
    - 舊資料（固定 5% 時期，沒有 commission_month）回 None。
    earnings 需要 select_related('kocmission__application__campaign')。
    """
    result = {}
    needs_rebuild = {
        (earning.kocmission_id, earning.commission_month)
        for earning in earnings
        if earning.commission_start_quantity is None and earning.commission_month and earning.kocmission_id
    }
    # 舊資料重建件數位置：同任務同月所有沒取消的分潤，依建立順序
    month_rows = {}
    if needs_rebuild:
        mission_ids = {mission_id for mission_id, _month in needs_rebuild}
        for row in (
            Earnings.objects
            .filter(kocmission_id__in=mission_ids, commission_month__isnull=False)
            .exclude(status='cancelled')
            .order_by('earnings_id')
            .values('earnings_id', 'kocmission_id', 'commission_month', 'item_quantity')
        ):
            key = (row['kocmission_id'], row['commission_month'])
            if key in needs_rebuild:
                month_rows.setdefault(key, []).append(row)

    for earning in earnings:
        quantity = earning.item_quantity or 0
        if not earning.commission_month or quantity <= 0 or earning.commission_rate is None:
            result[earning.earnings_id] = None
            continue

        plan = mission_commission_plan(earning.kocmission)
        if plan["mode"] != MODE_PROGRESSIVE:
            result[earning.earnings_id] = {
                "segments": [{"rate": format_commission_rate(earning.commission_rate), "quantity": quantity}],
                "first_unit": None,
                "last_unit": None,
            }
            continue

        start = earning.commission_start_quantity
        rebuilt = start is None
        if rebuilt:
            start = 0
            for row in month_rows.get((earning.kocmission_id, earning.commission_month), []):
                if row['earnings_id'] >= earning.earnings_id:
                    break
                start += row['item_quantity'] or 0

        tiers = plan["tiers"]
        if rebuilt and earning.commission_base is not None:
            paid = earning.original_amount if earning.original_amount is not None else earning.amount
            if progressive_amount(earning.commission_base, quantity, start, tiers) != paid:
                result[earning.earnings_id] = None
                continue

        result[earning.earnings_id] = {
            "segments": [
                {"rate": format_commission_rate(rate), "quantity": units}
                for rate, units in progressive_segments(quantity, start, tiers)
            ],
            "first_unit": start + 1,
            "last_unit": start + quantity,
        }
    return result