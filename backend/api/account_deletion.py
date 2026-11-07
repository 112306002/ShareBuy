"""消費者、KOC 刪除自己的帳號。

不能真的刪 User：訂單、分潤、撥款都掛在 User 底下（on_delete=CASCADE），一刪會連會計紀錄一起消失。
所以是「去識別化」：聯絡資料、登入資料、收件地址、個人資料上的銀行帳號清掉，帳號不能再登入，
交易紀錄留著但對不到本人。

保留的東西（保存期限要等會計師確認後另外處理）：
- 訂單、發票、分潤、撥款、勞報單（含檔案和當時的收款帳戶）
- 客服、訂單的對話內容（可能是爭議的證據）
- 有分潤或撥款紀錄的 KOC 會留本名：勞報單和扣繳申報要對得到人

有進行中的交易不能刪，否則退款、撥款會找不到人（見 deletion_blockers）。
"""
from django.contrib.auth.hashers import make_password
from django.db import transaction
from django.utils import timezone

from api.coupon_usage import UNPAID_PAYMENT_STATUSES
from api.models import (
    KOC, AccountDeletionLog, Address, Application, Cart, CouponNew, Earnings, EmailVerificationCode, InquiryRoom, KocWallet,
    KOCMissionNew, LoginHistory, Notification, Order, PasswordResetCode, Payouts, RemunerationForm, ReturnRequest,
    UnclaimedPackage, User, Wishlist,
)

DELETED_NAME = '已刪除帳號'
FINISHED_ORDER_STATUSES = ('completed', 'cancelled')
OPEN_RETURN_STATUSES = ('requested', 'approved', 'disputed', 'returning', 'received', 'refunding')


def _koc_of(user):
    return KOC.objects.filter(user=user).first()


def deletion_blockers(user):
    """回傳還不能刪除帳號的原因（給使用者看的文字），空的代表可以刪"""
    blockers = []
    # 未付款的訂單不會出貨也沒有款項，放著不影響
    if (
        Order.objects.filter(user=user)
        .exclude(order_status__in=FINISHED_ORDER_STATUSES)
        .exclude(payment_status__in=UNPAID_PAYMENT_STATUSES)
        .exists()
    ):
        blockers.append('還有進行中的訂單，請等訂單完成或取消')
    if ReturnRequest.objects.filter(order__user=user, status__in=OPEN_RETURN_STATUSES).exists():
        blockers.append('還有處理中的退貨，請等退貨完成')
    if UnclaimedPackage.objects.filter(user=user, refund_status='refunding').exists():
        blockers.append('還有未取包裹的退款在處理中')

    koc = _koc_of(user)
    if koc:
        if KOCMissionNew.objects.filter(koc=koc).exclude(stage='completed').exists():
            blockers.append('還有進行中的推廣任務，請等任務結案')
        if Earnings.objects.filter(user=user, status__in=('pending', 'withdrawable')).exists():
            blockers.append('還有尚未撥款的分潤，請等撥款完成')
        if Payouts.objects.filter(koc=user, status='pending').exists():
            blockers.append('還有處理中的撥款')
        if RemunerationForm.objects.filter(koc=koc, status__in=('pending_review', 'rejected')).exists():
            blockers.append('還有審核中或被退回的勞務報酬單')
        wallet = KocWallet.objects.filter(koc=koc).first()
        if wallet and (wallet.balance_available or wallet.balance_frozen):
            blockers.append('錢包還有餘額，請等撥款完成')
    return blockers


def has_financial_records(user):
    return (
        Earnings.objects.filter(user=user).exists()
        or Payouts.objects.filter(koc=user).exists()
        or RemunerationForm.objects.filter(koc__user=user).exists()
    )


def anonymize_account(user):
    """呼叫前要先確認 deletion_blockers 是空的；這個動作無法復原"""
    now = timezone.now()
    keep_name = has_financial_records(user)

    user.name = user.name if keep_name else DELETED_NAME
    user.display_name = ''
    # email 有 unique 限制不能留空。.invalid 保證寄不到任何人，原信箱之後可以重新註冊
    user.email = f'deleted-{user.user_id}@deleted.invalid'
    user.phone = ''
    # 無法登入；登入 token 綁密碼，舊 token 也一起失效
    user.password = make_password(None)
    user.password_updated_at = now
    user.is_verified = False
    user.deleted_at = now
    user.save()

    # 訂單的 address 是 SET_NULL，刪地址不會影響訂單
    Address.objects.filter(user=user).delete()
    for model in (
        Cart, Wishlist, LoginHistory, PasswordResetCode, EmailVerificationCode, Notification, InquiryRoom,
    ):
        model.objects.filter(user=user).delete()

    koc = _koc_of(user)
    if koc:
        for field in ('fb_account', 'fb_url', 'ig_account', 'ig_url', 'threads_account', 'threads_url',
                      'bank_number', 'bank_account'):
            setattr(koc, field, '')
        koc.address = None
        koc.save()
        CouponNew.objects.filter(kocmission__koc=koc).update(status='disabled', deactivated_at=now)
        Application.objects.filter(koc=koc, status='pending').update(status='cancelled')

    AccountDeletionLog.objects.create(
        user_id=user.user_id, role=user.role, financial_records_kept=keep_name, deleted_at=now,
    )
    return keep_name


def delete_account(user_id):
    """鎖住帳號再檢查一次，避免檢查完到刪除之間又多了新訂單。回傳 (blockers, 本名是否保留)"""
    with transaction.atomic():
        user = User.objects.select_for_update().get(user_id=user_id)
        blockers = deletion_blockers(user)
        if blockers:
            return blockers, False
        return [], anonymize_account(user)
