"""
平台寄出的所有信件。版型（logo、驗證碼框、按鈕、底部小字）在 api/email_layout.py，這裡只放各封信的內容。

寄信失敗一律往上拋，要不要吞掉由呼叫端決定：
- 驗證碼信（註冊、忘記密碼、變更 Email、管理員登入）是拿到驗證碼的唯一管道，失敗要讓使用者知道
- 通知信（審核通過、發票、逾期提醒等）失敗不該讓原本的流程跟著失敗，呼叫端自己包 try/except
"""
import logging
from urllib.parse import quote

from django.conf import settings
from django.utils import timezone

from api.email_layout import send_branded_mail

logger = logging.getLogger(__name__)

CODE_TTL_TEXT = '驗證碼 10 分鐘內有效。'
DO_NOT_SHARE_CODE = '請不要把驗證碼告訴任何人，ShareBuy 的人員不會向您索取驗證碼。'


def email_link(path, action, email):
    """
    驗證碼信件裡的連結：打開頁面就直接跳到輸入驗證碼那一步，信箱也先帶好（前端見 frontend/src/emailLink.js）。
    action 是 verify（註冊驗證）、reset（忘記密碼）或 email-change（變更 Email）。

    信箱放在 # 後面：瀏覽器不會把 # 之後的部分送到伺服器，GA 記錄的網址也不含這段，
    個資不會出現在存取紀錄或分析資料裡。連結不帶驗證碼，驗證碼還是要使用者自己輸入。
    """
    return f"{site_url(path)}#{action}={quote(email, safe='@')}"


def site_url(path='/'):
    return f"{settings.FRONTEND_BASE_URL.rstrip('/')}{path}"


def _user_name(user):
    return user.display_name or user.name


def _vendor_name(vendor):
    return vendor.contact_name or vendor.company_name


# ---------- 註冊驗證 ----------

def send_email_verification_email(user, code):
    """註冊時寄送信箱驗證碼。寄信失敗要讓呼叫端知道（不然帳號會卡在永遠無法驗證）。"""
    send_branded_mail(
        subject="【ShareBuy】請驗證您的 Email",
        to=[user.email],
        greeting=f"{_user_name(user)} 您好，",
        intro=["感謝您註冊 ShareBuy！請輸入下面的驗證碼，完成信箱驗證。"],
        code=code,
        code_label="註冊驗證碼",
        button=("回到 ShareBuy 輸入驗證碼", email_link('/login', 'verify', user.email)),
        outro=[CODE_TTL_TEXT],
        note="如果您沒有註冊 ShareBuy 帳號，請忽略這封信。",
    )


def send_vendor_email_verification_email(vendor, code):
    """廠商註冊時寄送信箱驗證碼。寄信失敗要讓呼叫端知道（不然帳號會卡在永遠無法驗證）。"""
    send_branded_mail(
        subject="【ShareBuy】請驗證您的廠商帳號 Email",
        to=[vendor.email],
        greeting=f"{_vendor_name(vendor)} 您好，",
        intro=["感謝您申請成為 ShareBuy 合作廠商！請輸入下面的驗證碼，完成信箱驗證。"],
        code=code,
        code_label="廠商註冊驗證碼",
        button=("回到 ShareBuy 輸入驗證碼", email_link('/vendor-login', 'verify', vendor.email)),
        outro=[CODE_TTL_TEXT],
        note="如果您沒有申請 ShareBuy 廠商帳號，請忽略這封信。",
    )


# ---------- 忘記密碼 ----------

def send_password_reset_email(user, code):
    """忘記密碼的驗證碼。這封信是拿到驗證碼的唯一管道，寄信失敗要讓呼叫端知道。"""
    send_branded_mail(
        subject="【ShareBuy】密碼重設驗證碼",
        to=[user.email],
        greeting=f"{_user_name(user)} 您好，",
        intro=["我們收到重設密碼的申請，請輸入下面的驗證碼並設定新密碼。"],
        code=code,
        code_label="密碼重設驗證碼",
        button=("回到 ShareBuy 重設密碼", email_link('/login', 'reset', user.email)),
        outro=[CODE_TTL_TEXT],
        note=f"如果您沒有申請重設密碼，請忽略這封信，您的密碼不會被變更。{DO_NOT_SHARE_CODE}",
    )


def send_vendor_password_reset_email(vendor, code):
    """廠商忘記密碼的驗證碼。這封信是拿到驗證碼的唯一管道，寄信失敗要讓呼叫端知道。"""
    send_branded_mail(
        subject="【ShareBuy】廠商帳號密碼重設驗證碼",
        to=[vendor.email],
        greeting=f"{_vendor_name(vendor)} 您好，",
        intro=["我們收到廠商帳號重設密碼的申請，請輸入下面的驗證碼並設定新密碼。"],
        code=code,
        code_label="密碼重設驗證碼",
        button=("回到 ShareBuy 重設密碼", email_link('/vendor-login', 'reset', vendor.email)),
        outro=[CODE_TTL_TEXT],
        note=f"如果您沒有申請重設密碼，請忽略這封信，您的密碼不會被變更。{DO_NOT_SHARE_CODE}",
    )


def send_admin_password_reset_email(admin, code):
    """管理員忘記密碼的驗證碼。這封信是拿到驗證碼的唯一管道，寄信失敗要讓呼叫端知道。"""
    send_branded_mail(
        subject="【ShareBuy 管理後台】密碼重設驗證碼",
        to=[admin.email],
        greeting=f"{admin.name or admin.email} 您好，",
        intro=["我們收到管理後台重設密碼的申請，請輸入下面的驗證碼並設定新密碼。"],
        code=code,
        code_label="密碼重設驗證碼",
        button=("回到管理後台重設密碼", email_link('/admin-login', 'reset', admin.email)),
        outro=["驗證碼 10 分鐘內有效，輸入錯誤 5 次也會失效。"],
        note="如果您沒有申請重設密碼，請忽略這封信，您的密碼不會被變更，並建議通知其他管理員留意帳號安全。",
    )


def send_admin_login_code_email(admin, code, ip_address, login_time):
    """
    管理員登入的第二步驗證碼。附上登入的 IP 和時間，收到不是自己操作的信時，管理員才知道密碼已經外洩。
    寄信失敗要讓呼叫端知道，否則管理員永遠等不到驗證碼。
    """
    send_branded_mail(
        subject="【ShareBuy 管理後台】登入驗證碼",
        to=[admin.email],
        greeting=f"{admin.name or admin.email} 您好，",
        intro=["您正在登入 ShareBuy 管理後台，請輸入下面的驗證碼完成登入。"],
        code=code,
        code_label="登入驗證碼",
        details=[("登入時間", login_time), ("登入 IP", ip_address or "未知")],
        outro=["驗證碼 10 分鐘內有效，輸入錯誤 5 次也會失效。"],
        note=(
            "如果這不是您本人的登入，代表您的密碼可能已經外洩：請不要把驗證碼告訴任何人，"
            "並立即到登入頁用「忘記密碼」重設密碼，同時通知超級管理員。"
        ),
    )


# ---------- 帳號安全通知 ----------

def _mask_email(email):
    name, _, domain = email.partition('@')
    return f'{name[:2]}***@{domain}'


def send_email_change_code_email(name, new_email, code, settings_path):
    """
    變更 Email 的驗證碼，寄到新信箱。收不到就不會變更，寄信失敗要讓呼叫端知道。
    settings_path 是輸入驗證碼的頁面：一般使用者 /profile、廠商 /vendor/settings。
    """
    send_branded_mail(
        subject="【ShareBuy】請驗證您的新 Email",
        to=[new_email],
        greeting=f"{name} 您好，",
        intro=["您正在把 ShareBuy 帳號的 Email 變更為這個信箱，請輸入下面的驗證碼完成變更。"],
        code=code,
        code_label="變更 Email 驗證碼",
        button=("回到 ShareBuy 輸入驗證碼", email_link(settings_path, 'email-change', new_email)),
        outro=["驗證碼 10 分鐘內有效，輸入後才會完成變更（需要先登入）。"],
        note="如果您沒有申請變更 Email，請忽略這封信，帳號 Email 不會被變更。",
    )


def send_email_changed_email(name, old_email, new_email):
    """Email 被變更時通知新舊信箱。舊信箱只看得到部分新信箱，避免個資外洩給舊信箱現在的持有人。"""
    changed_at = timezone.localtime().strftime("%Y-%m-%d %H:%M")
    subject = "【ShareBuy】您的帳號 Email 已變更"
    send_branded_mail(
        subject=subject,
        to=[old_email],
        greeting=f"{name} 您好，",
        intro=["您的 ShareBuy 帳號 Email 已經變更，之後忘記密碼的驗證碼會寄到新信箱。"],
        details=[("變更時間", changed_at), ("新的 Email", _mask_email(new_email))],
        note="如果這不是您本人的操作，您的帳號可能已被盜用，請立即聯絡客服。",
    )
    send_branded_mail(
        subject=subject,
        to=[new_email],
        greeting=f"{name} 您好，",
        intro=[f"這個信箱已於 {changed_at} 設定為您 ShareBuy 帳號的 Email。"],
        note="如果這不是您本人的操作，請聯絡客服。",
    )


def send_bank_account_changed_email(name, recipients, bank_code, masked_account):
    """銀行帳戶被變更時通知本人，帳號只放末五碼。"""
    send_branded_mail(
        subject="【ShareBuy】您的收款銀行帳戶已變更",
        to=recipients,
        greeting=f"{name} 您好，",
        intro=["您的收款銀行帳戶已經變更，之後的款項會匯入這個帳戶。"],
        details=[
            ("變更時間", timezone.localtime().strftime("%Y-%m-%d %H:%M")),
            ("銀行代碼", bank_code),
            ("帳戶號碼", masked_account),
        ],
        note="如果這不是您本人的操作，請立即修改密碼並聯絡客服，避免款項匯入他人帳戶。",
    )


def send_account_deleted_email(name, email):
    """帳號刪除後寄到原信箱確認，被盜用時本人才知道。"""
    send_branded_mail(
        subject="【ShareBuy】您的帳號已刪除",
        to=[email],
        greeting=f"{name} 您好，",
        intro=[
            "您的帳號已依您的申請刪除，聯絡資料、收件地址和個人資料上的銀行帳戶都已清除，也無法再登入。",
            "訂單、發票、分潤與撥款紀錄會依法令保留，保留期間不會用於其他用途。",
        ],
        note="如果這不是您本人的操作，請立即聯絡客服。",
    )


# ---------- 審核與營運通知（寄信失敗不影響原本的流程，呼叫端要自己包 try/except） ----------

def send_koc_approval_email(user):
    """KOC 身份審核通過後寄送通知信。"""
    send_branded_mail(
        subject="您的 KOC 申請已通過確認！",
        to=[user.email],
        greeting=f"{_user_name(user)} 您好，",
        intro=[
            "恭喜您！您申請成為 KOC 的資格確認已經通過。",
            "請重新登入帳號，即可開始使用 KOC 專屬功能（接案、撰寫文案、查看分潤等）。",
        ],
        button=("登入 ShareBuy", site_url('/login')),
    )


def send_vendor_approval_email(vendor):
    """廠商審核通過後寄送通知信。"""
    send_branded_mail(
        subject="您的廠商申請已通過確認！",
        to=[vendor.email],
        greeting=f"{_vendor_name(vendor)} 您好，",
        intro=[
            f"恭喜！{vendor.company_name} 申請成為廠商的資格確認已經通過。",
            "請重新登入帳號，即可開始使用廠商專屬功能（建立代言活動、確認 KOC 合作申請、查看成效分析等）。",
        ],
        button=("登入廠商後台", site_url('/vendor-login')),
    )


def send_invoice_notification_email(order):
    """平台開立銷售發票後，寄信通知消費者（綠界也會寄電子發票通知到同一個信箱）。"""
    user = order.user
    send_branded_mail(
        subject="您的訂單發票已開立",
        to=[user.email],
        greeting=f"{_user_name(user)} 您好，",
        intro=["您的訂單電子發票已由 ShareBuy 開立完成，存在綠界電子發票載具。"],
        details=[("訂單編號", order.order_id), ("發票號碼", order.invoice_number)],
        outro=["請妥善保存此發票號碼，作為報稅或退換貨之憑證。"],
    )


def send_tax_form_rejected_email(user, amount, reject_reason):
    """勞務報酬單被退回時通知 KOC。"""
    send_branded_mail(
        subject=f"【ShareBuy】您申報的勞務報酬單被退回（NT$ {amount:,}）",
        to=[user.email],
        greeting=f"{_user_name(user)} 您好，",
        intro=["您申報的勞務報酬單經審核後需要修正，請登入平台重新上傳勞務報酬單檔案。"],
        details=[("申報金額", f"NT$ {amount:,}"), ("退回原因", reject_reason)],
        button=("登入 ShareBuy", site_url('/login')),
    )


def send_publishing_overdue_email(mission, days):
    """
    任務進入 publishing（待提交作品連結以開始推廣）階段已超過指定天數、KOC 仍未提交時寄信提醒，
    並告知過期未完成將被記錄違規次數。
    """
    koc_user = mission.koc.user
    campaign_name = (
        mission.application.campaign.name
        if mission.application and mission.application.campaign else ''
    )
    send_branded_mail(
        subject="提醒：您有作品連結尚未提交",
        to=[koc_user.email],
        greeting=f"{_user_name(koc_user)} 您好，",
        intro=[f"您參與的案件「{campaign_name}」已超過 {days} 天未提交作品連結，尚無法開始推廣。"],
        button=("登入 ShareBuy 提交連結", site_url('/login')),
        outro=[
            "請盡快完成貼文並回到平台提交連結。若任務最終逾期未完成，將會被記錄一次違規次數，"
            "累計達到上限將導致帳號被暫停接案資格。"
        ],
    )


def send_return_problem_report_email(return_request, recipients):
    """廠商確認收到退貨、但回報商品有問題時，通知平台客服到後台判斷要退款還是拒絕。"""
    send_branded_mail(
        subject=f"【退貨待判斷】訂單 {return_request.order_id} 廠商回報商品有問題",
        to=list(recipients),
        greeting="平台客服您好，",
        intro=["有一筆退貨廠商已確認收到，但回報商品有問題，需要到後台判斷要退款或不予退款。"],
        details=[
            ("訂單編號", return_request.order_id),
            ("廠商說明", return_request.received_note or "（沒有說明）"),
            ("附上照片", f"{len(return_request.received_photo_urls or [])} 張"),
        ],
        outro=["請到平台後台「退貨」頁的「廠商回報有問題」查看說明與照片。"],
        signature="ShareBuy 系統通知",
    )
