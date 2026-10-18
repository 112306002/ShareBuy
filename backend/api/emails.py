import logging

from django.conf import settings
from django.core.mail import send_mail

logger = logging.getLogger(__name__)


def send_koc_approval_email(user):
    """
    KOC 身份審核通過後寄送通知信。

    寄信失敗不應該讓審核流程跟著失敗或卡住 API 回應，
    呼叫端要自己包 try/except，這裡只負責寄信本身。
    """
    subject = "您的 KOC 申請已通過審核！"
    message = (
        f"{user.display_name or user.name} 您好，\n\n"
        "恭喜您！您申請成為 KOC 的審核已經通過。\n"
        "請重新登入帳號，即可開始使用 KOC 專屬功能（接案、撰寫文案、查看分潤等）。\n\n"
        "KOC Platform 團隊"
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
        "KOC Platform 團隊"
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
    subject = "您的廠商申請已通過審核！"
    message = (
        f"{vendor.contact_name or vendor.company_name} 您好，\n\n"
        f"恭喜！{vendor.company_name} 申請成為廠商的審核已經通過。\n"
        "請重新登入帳號，即可開始使用廠商專屬功能（建立代言活動、審核 KOC 文案、查看成效分析等）。\n\n"
        "KOC Platform 團隊"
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
    subject = "【KOC Platform】請驗證您的 Email"
    message = (
        f"{user.display_name or user.name} 您好，\n\n"
        f"您的註冊驗證碼為：{code}\n\n"
        "此驗證碼將於 10 分鐘後失效，請盡快完成信箱驗證。\n"
        "如果這不是您本人的操作，請忽略此信。\n\n"
        "KOC Platform 團隊"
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
    subject = "【KOC Platform】請驗證您的廠商帳號 Email"
    message = (
        f"{vendor.contact_name or vendor.company_name} 您好，\n\n"
        f"您的廠商註冊驗證碼為：{code}\n\n"
        "此驗證碼將於 10 分鐘後失效，請盡快完成信箱驗證。\n"
        "如果這不是您本人的操作，請忽略此信。\n\n"
        "KOC Platform 團隊"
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
    subject = "【KOC Platform】廠商帳號密碼重設驗證碼"
    message = (
        f"{vendor.contact_name or vendor.company_name} 您好，\n\n"
        f"您的廠商帳號密碼重設驗證碼為：{code}\n\n"
        "此驗證碼將於 10 分鐘後失效，請盡快完成密碼重設。\n"
        "如果這不是您本人的操作，請忽略此信，您的密碼不會被變更。\n\n"
        "KOC Platform 團隊"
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
    subject = "【KOC Platform】密碼重設驗證碼"
    message = (
        f"{user.display_name or user.name} 您好，\n\n"
        f"您的密碼重設驗證碼為：{code}\n\n"
        "此驗證碼將於 10 分鐘後失效，請盡快完成密碼重設。\n"
        "如果這不是您本人的操作，請忽略此信，您的密碼不會被變更。\n\n"
        "KOC Platform 團隊"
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
    subject = f"【KOC Platform】您申報的勞務報酬單被退回（NT$ {amount:,}）"
    message = (
        f"{user.display_name or user.name} 您好，\n\n"
        f"您申報金額 NT$ {amount:,} 的勞務報酬單經審核後需要修正：\n\n"
        f"退回原因：{reject_reason}\n\n"
        "請登入平台重新上傳連結。\n\n"
        "KOC Platform 團隊"
    )

    send_mail(
        subject=subject,
        message=message,
        from_email=settings.DEFAULT_FROM_EMAIL,
        recipient_list=[user.email],
        fail_silently=False,
    )


def send_application_auto_rejected_email(application):
    """
    廠商超過 7 天未審核 KOC 的代言活動申請，系統自動取消後寄信通知 KOC。
    """
    koc_user = application.koc.user
    campaign_name = application.campaign.name

    subject = "您的代言活動申請已自動取消"
    message = (
        f"{koc_user.display_name or koc_user.name} 您好，\n\n"
        f"您申請的代言活動「{campaign_name}」，因超過平台規定的 7 天審核期限，"
        "廠商尚未完成審核，系統已自動將此申請取消。\n\n"
        "歡迎您重新尋找其他合作機會。\n\n"
        "KOC Platform 團隊"
    )

    send_mail(
        subject=subject,
        message=message,
        from_email=settings.DEFAULT_FROM_EMAIL,
        recipient_list=[koc_user.email],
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
        "KOC Platform 團隊"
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
    subject = "【KOC Platform 管理後台】密碼重設驗證碼"
    message = (
        f"{admin.name or admin.email} 您好，\n\n"
        f"您的管理後台密碼重設驗證碼為：{code}\n\n"
        "此驗證碼將於 10 分鐘後失效，輸入錯誤 5 次也會失效。\n"
        "如果這不是您本人的操作，請忽略此信，您的密碼不會被變更，"
        "並建議通知其他管理員留意帳號安全。\n\n"
        "KOC Platform 團隊"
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
