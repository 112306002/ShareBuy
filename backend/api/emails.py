import logging
from urllib.parse import quote

from django.conf import settings
from django.core.mail import send_mail
from django.utils import timezone

logger = logging.getLogger(__name__)


def email_link(path, action, email):
    """
    驗證碼信件裡的連結：打開頁面就直接跳到輸入驗證碼那一步，信箱也先帶好（前端見 frontend/src/emailLink.js）。
    action 是 verify（註冊驗證）、reset（忘記密碼）或 email-change（變更 Email）。

    信箱放在 # 後面：瀏覽器不會把 # 之後的部分送到伺服器，GA 記錄的網址也不含這段，
    個資不會出現在存取紀錄或分析資料裡。連結不帶驗證碼，驗證碼還是要使用者自己輸入。
    """
    return f"{settings.FRONTEND_BASE_URL.rstrip('/')}{path}#{action}={quote(email, safe='@')}"


def send_koc_approval_email(user):
    """
    KOC 身份審核通過後寄送通知信。

    寄信失敗不應該讓審核流程跟著失敗或卡住 API 回應，
    呼叫端要自己包 try/except，這裡只負責寄信本身。
    """
    subject = "您的 KOC 申請已通過確認！"
    message = (
        f"{user.display_name or user.name} 您好，\n\n"
        "恭喜您！您申請成為 KOC 的資格確認已經通過。\n"
        "請重新登入帳號，即可開始使用 KOC 專屬功能（接案、撰寫文案、查看分潤等）。\n\n"
        "ShareBuy 團隊"
    )

    send_mail(
        subject=subject,
        message=message,
        from_email=settings.DEFAULT_FROM_EMAIL,
        recipient_list=[user.email],
        fail_silently=False,
    )


def send_invoice_notification_email(order):
    """
    平台開立銷售發票後，寄信通知消費者（綠界也會寄電子發票通知到同一個信箱）。

    寄信失敗不應該讓開發票流程跟著失敗或卡住 API 回應，
    呼叫端要自己包 try/except，這裡只負責寄信本身。
    """
    user = order.user
    subject = "您的訂單發票已開立"
    message = (
        f"{user.display_name or user.name} 您好，\n\n"
        f"您的訂單（訂單編號：{order.order_id}）電子發票已由 ShareBuy 開立完成，存在綠界電子發票載具。\n"
        f"發票號碼：{order.invoice_number}\n\n"
        "請妥善保存此發票號碼，作為報稅或退換貨之憑證。\n\n"
        "ShareBuy 團隊"
    )

    send_mail(
        subject=subject,
        message=message,
        from_email=settings.DEFAULT_FROM_EMAIL,
        recipient_list=[user.email],
        fail_silently=False,
    )


def send_vendor_approval_email(vendor):
    """
    廠商審核通過後寄送通知信。

    寄信失敗不應該讓審核流程跟著失敗或卡住 API 回應，
    呼叫端要自己包 try/except，這裡只負責寄信本身。
    """
    subject = "您的廠商申請已通過確認！"
    message = (
        f"{vendor.contact_name or vendor.company_name} 您好，\n\n"
        f"恭喜！{vendor.company_name} 申請成為廠商的資格確認已經通過。\n"
        "請重新登入帳號，即可開始使用廠商專屬功能（建立代言活動、確認 KOC 合作申請、查看成效分析等）。\n\n"
        "ShareBuy 團隊"
    )

    send_mail(
        subject=subject,
        message=message,
        from_email=settings.DEFAULT_FROM_EMAIL,
        recipient_list=[vendor.email],
        fail_silently=False,
    )


def send_email_verification_email(user, code):
    """
    註冊時寄送信箱驗證碼，確認這個 Email 真的存在、使用者收得到信。

    這封信是驗證流程的必要環節，寄信失敗要讓呼叫端知道並回報錯誤，
    不能悄悄吞掉（不然帳號就卡在「永遠無法驗證」的狀態）。
    """
    subject = "【ShareBuy】請驗證您的 Email"
    message = (
        f"{user.display_name or user.name} 您好，\n\n"
        f"您的註冊驗證碼為：{code}\n\n"
        "請點下面的連結回到 ShareBuy 輸入驗證碼：\n"
        f"{email_link('/login', 'verify', user.email)}\n\n"
        "此驗證碼將於 10 分鐘後失效，請盡快完成信箱驗證。\n"
        "如果這不是您本人的操作，請忽略此信。\n\n"
        "ShareBuy 團隊"
    )

    send_mail(
        subject=subject,
        message=message,
        from_email=settings.DEFAULT_FROM_EMAIL,
        recipient_list=[user.email],
        fail_silently=False,
    )


def send_vendor_email_verification_email(vendor, code):
    """
    廠商註冊時寄送信箱驗證碼，確認這個 Email 真的存在、廠商收得到信。
    跟 send_email_verification_email 對消費者/KOC 做的事一樣，只是收件對象是 Vendor。

    這封信是驗證流程的必要環節，寄信失敗要讓呼叫端知道並回報錯誤，
    不能悄悄吞掉（不然帳號就卡在「永遠無法驗證」的狀態）。
    """
    subject = "【ShareBuy】請驗證您的廠商帳號 Email"
    message = (
        f"{vendor.contact_name or vendor.company_name} 您好，\n\n"
        f"您的廠商註冊驗證碼為：{code}\n\n"
        "請點下面的連結回到 ShareBuy 輸入驗證碼：\n"
        f"{email_link('/vendor-login', 'verify', vendor.email)}\n\n"
        "此驗證碼將於 10 分鐘後失效，請盡快完成信箱驗證。\n"
        "如果這不是您本人的操作，請忽略此信。\n\n"
        "ShareBuy 團隊"
    )

    send_mail(
        subject=subject,
        message=message,
        from_email=settings.DEFAULT_FROM_EMAIL,
        recipient_list=[vendor.email],
        fail_silently=False,
    )


def send_vendor_password_reset_email(vendor, code):
    """
    廠商忘記密碼流程寄送驗證碼，跟 send_password_reset_email 對消費者/KOC 做的事一樣。
    這封信是廠商拿到驗證碼的唯一管道，寄信失敗要讓呼叫端知道並回報錯誤，不能悄悄吞掉。
    """
    subject = "【ShareBuy】廠商帳號密碼重設驗證碼"
    message = (
        f"{vendor.contact_name or vendor.company_name} 您好，\n\n"
        f"您的廠商帳號密碼重設驗證碼為：{code}\n\n"
        "請點下面的連結回到 ShareBuy 輸入驗證碼並設定新密碼：\n"
        f"{email_link('/vendor-login', 'reset', vendor.email)}\n\n"
        "此驗證碼將於 10 分鐘後失效，請盡快完成密碼重設。\n"
        "如果這不是您本人的操作，請忽略此信，您的密碼不會被變更。\n\n"
        "ShareBuy 團隊"
    )

    send_mail(
        subject=subject,
        message=message,
        from_email=settings.DEFAULT_FROM_EMAIL,
        recipient_list=[vendor.email],
        fail_silently=False,
    )


def send_password_reset_email(user, code):
    """
    忘記密碼流程寄送驗證碼。

    跟審核通知信不一樣：這封信「就是」使用者拿到驗證碼的唯一管道，
    寄信失敗必須讓呼叫端知道並回報錯誤，不能悄悄吞掉。
    """
    subject = "【ShareBuy】密碼重設驗證碼"
    message = (
        f"{user.display_name or user.name} 您好，\n\n"
        f"您的密碼重設驗證碼為：{code}\n\n"
        "請點下面的連結回到 ShareBuy 輸入驗證碼並設定新密碼：\n"
        f"{email_link('/login', 'reset', user.email)}\n\n"
        "此驗證碼將於 10 分鐘後失效，請盡快完成密碼重設。\n"
        "如果這不是您本人的操作，請忽略此信，您的密碼不會被變更。\n\n"
        "ShareBuy 團隊"
    )

    send_mail(
        subject=subject,
        message=message,
        from_email=settings.DEFAULT_FROM_EMAIL,
        recipient_list=[user.email],
        fail_silently=False,
    )


def send_tax_form_rejected_email(user, amount, reject_reason):
    """
    勞務報酬單被退回時通知 KOC。

    寄信失敗不應該讓審核流程跟著失敗或卡住 API 回應，
    呼叫端要自己包 try/except，這裡只負責寄信本身。
    """
    subject = f"【ShareBuy】您申報的勞務報酬單被退回（NT$ {amount:,}）"
    message = (
        f"{user.display_name or user.name} 您好，\n\n"
        f"您申報金額 NT$ {amount:,} 的勞務報酬單經審核後需要修正：\n\n"
        f"退回原因：{reject_reason}\n\n"
        "請登入平台重新上傳勞務報酬單檔案。\n\n"
        "ShareBuy 團隊"
    )

    send_mail(
        subject=subject,
        message=message,
        from_email=settings.DEFAULT_FROM_EMAIL,
        recipient_list=[user.email],
        fail_silently=False,
    )


def send_publishing_overdue_email(mission, days):
    """
    任務進入 publishing（待提交作品連結以開始推廣）階段已超過指定天數、
    KOC 仍未提交時寄信提醒，並告知過期未完成將被記錄違規次數。

    寄信失敗不應該讓 lazy-write 的逾期檢查跟著失敗，呼叫端要自己包
    try/except，這裡只負責寄信本身。
    """
    koc_user = mission.koc.user
    campaign_name = (
        mission.application.campaign.name
        if mission.application and mission.application.campaign else ''
    )

    subject = "提醒：您有作品連結尚未提交"
    message = (
        f"{koc_user.display_name or koc_user.name} 您好，\n\n"
        f"您參與的案件「{campaign_name}」已超過 {days} 天未提交作品連結，"
        "尚無法開始推廣。\n\n"
        "請盡快完成貼文並回到平台提交連結，若任務最終逾期未完成，"
        "將會被記錄一次違規次數，累計達到上限將導致帳號被暫停接案資格。\n\n"
        "ShareBuy 團隊"
    )

    send_mail(
        subject=subject,
        message=message,
        from_email=settings.DEFAULT_FROM_EMAIL,
        recipient_list=[koc_user.email],
        fail_silently=False,
    )


def send_admin_password_reset_email(admin, code):
    """
    平台管理員忘記密碼流程寄送驗證碼。

    跟一般使用者的 send_password_reset_email 一樣，這封信是拿到驗證碼的唯一管道，
    寄信失敗必須讓呼叫端知道並回報錯誤，不能悄悄吞掉。
    """
    subject = "【ShareBuy 管理後台】密碼重設驗證碼"
    message = (
        f"{admin.name or admin.email} 您好，\n\n"
        f"您的管理後台密碼重設驗證碼為：{code}\n\n"
        "請點下面的連結回到管理後台輸入驗證碼並設定新密碼：\n"
        f"{email_link('/admin-login', 'reset', admin.email)}\n\n"
        "此驗證碼將於 10 分鐘後失效，輸入錯誤 5 次也會失效。\n"
        "如果這不是您本人的操作，請忽略此信，您的密碼不會被變更，"
        "並建議通知其他管理員留意帳號安全。\n\n"
        "ShareBuy 團隊"
    )

    send_mail(
        subject=subject,
        message=message,
        from_email=settings.DEFAULT_FROM_EMAIL,
        recipient_list=[admin.email],
        fail_silently=False,
    )

def send_admin_login_code_email(admin, code, ip_address, login_time):
    """
    平台管理員登入的第二步驗證碼。附上登入的 IP 和時間，
    收到不是自己操作的信時，管理員才知道密碼已經外洩。

    寄信失敗必須讓呼叫端知道（fail_silently=False），否則管理員永遠等不到驗證碼。
    """
    subject = "【ShareBuy 管理後台】登入驗證碼"
    message = (
        f"{admin.name or admin.email} 您好，\n\n"
        f"您的管理後台登入驗證碼為：{code}\n\n"
        f"登入時間：{login_time}\n"
        f"登入 IP：{ip_address or '未知'}\n\n"
        "此驗證碼將於 10 分鐘後失效，輸入錯誤 5 次也會失效。\n\n"
        "如果這不是您本人的登入，代表您的密碼可能已經外洩：請不要把驗證碼告訴任何人，"
        "並立即到登入頁用「忘記密碼」重設密碼，同時通知超級管理員。\n\n"
        "ShareBuy 團隊"
    )

    send_mail(
        subject=subject,
        message=message,
        from_email=settings.DEFAULT_FROM_EMAIL,
        recipient_list=[admin.email],
        fail_silently=False,
    )


def send_return_problem_report_email(return_request, recipients):
    """
    廠商確認收到退貨、但回報商品有問題時，通知平台客服到後台判斷要退款還是拒絕。
    寄信失敗不影響廠商的收貨回報，呼叫端要自己包 try/except。
    """
    photo_count = len(return_request.received_photo_urls or [])
    subject = f"【退貨待判斷】訂單 {return_request.order_id} 廠商回報商品有問題"
    message = (
        "平台客服您好，\n\n"
        f"訂單 {return_request.order_id} 的退貨，廠商已確認收到，但回報商品有問題：\n\n"
        f"{return_request.received_note or '（沒有說明）'}\n\n"
        f"附上照片：{photo_count} 張\n\n"
        "請到平台後台「退貨」頁的「廠商回報有問題」查看說明與照片，判斷要退款或不予退款。\n\n"
        "ShareBuy 系統通知"
    )
    send_mail(
        subject=subject,
        message=message,
        from_email=settings.DEFAULT_FROM_EMAIL,
        recipient_list=list(recipients),
        fail_silently=False,
    )


def _mask_email(email):
    name, _, domain = email.partition('@')
    return f'{name[:2]}***@{domain}'


def send_email_change_code_email(name, new_email, code, settings_path):
    """
    變更 Email 的驗證碼，寄到新信箱。收不到就不會變更，寄信失敗要讓呼叫端知道。
    settings_path 是輸入驗證碼的頁面：一般使用者 /profile、廠商 /vendor/settings。
    """
    send_mail(
        subject="【ShareBuy】請驗證您的新 Email",
        message=(
            f"{name} 您好，\n\n"
            f"您正在把帳號 Email 變更為這個信箱，驗證碼為：{code}\n\n"
            "請點下面的連結回到 ShareBuy 輸入驗證碼（需要先登入）：\n"
            f"{email_link(settings_path, 'email-change', new_email)}\n\n"
            "此驗證碼將於 10 分鐘後失效，輸入後才會完成變更。\n"
            "如果這不是您本人的操作，請忽略此信，帳號 Email 不會被變更。\n\n"
            "ShareBuy 團隊"
        ),
        from_email=settings.DEFAULT_FROM_EMAIL,
        recipient_list=[new_email],
        fail_silently=False,
    )


def send_email_changed_email(name, old_email, new_email):
    """Email 被變更時通知新舊信箱。舊信箱只看得到部分新信箱，避免個資外洩給舊信箱現在的持有人。"""
    changed_at = timezone.localtime().strftime("%Y-%m-%d %H:%M")
    subject = "【ShareBuy】您的帳號 Email 已變更"
    send_mail(
        subject=subject,
        message=(
            f"{name} 您好，\n\n"
            f"您的帳號 Email 已於 {changed_at} 變更為 {_mask_email(new_email)}，之後忘記密碼的驗證碼會寄到新信箱。\n"
            "如果這不是您本人的操作，您的帳號可能已被盜用，請立即聯絡客服。\n\n"
            "ShareBuy 團隊"
        ),
        from_email=settings.DEFAULT_FROM_EMAIL,
        recipient_list=[old_email],
        fail_silently=False,
    )
    send_mail(
        subject=subject,
        message=(
            f"{name} 您好，\n\n"
            f"這個信箱已於 {changed_at} 設定為您帳號的 Email。\n"
            "如果這不是您本人的操作，請聯絡客服。\n\n"
            "ShareBuy 團隊"
        ),
        from_email=settings.DEFAULT_FROM_EMAIL,
        recipient_list=[new_email],
        fail_silently=False,
    )


def send_bank_account_changed_email(name, recipients, bank_code, masked_account):
    """銀行帳戶被變更時通知本人，帳號只放末五碼。"""
    subject = "【ShareBuy】您的收款銀行帳戶已變更"
    changed_at = timezone.localtime().strftime("%Y-%m-%d %H:%M")
    message = (
        f"{name} 您好，\n\n"
        f"您的收款銀行帳戶已於 {changed_at} 變更為：\n"
        f"銀行代碼：{bank_code}\n"
        f"帳戶號碼：{masked_account}\n\n"
        "之後的款項會匯入這個帳戶。\n"
        "如果這不是您本人的操作，請立即修改密碼並聯絡客服，避免款項匯入他人帳戶。\n\n"
        "ShareBuy 團隊"
    )

    send_mail(
        subject=subject,
        message=message,
        from_email=settings.DEFAULT_FROM_EMAIL,
        recipient_list=recipients,
        fail_silently=False,
    )


def send_account_deleted_email(name, email):
    """帳號刪除後寄到原信箱確認，被盜用時本人才知道。"""
    subject = "【ShareBuy】您的帳號已刪除"
    message = (
        f"{name} 您好，\n\n"
        "您的帳號已依您的申請刪除，聯絡資料、收件地址和個人資料上的銀行帳戶都已清除，也無法再登入。\n"
        "訂單、發票、分潤與撥款紀錄會依法令保留，保留期間不會用於其他用途。\n\n"
        "如果這不是您本人的操作，請立即聯絡客服。\n\n"
        "ShareBuy 團隊"
    )

    send_mail(
        subject=subject,
        message=message,
        from_email=settings.DEFAULT_FROM_EMAIL,
        recipient_list=[email],
        fail_silently=False,
    )
